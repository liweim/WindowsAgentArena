"""Offline execution contracts; exercise real method bodies with fake backends."""
import ast
import io
import json
from pathlib import Path
import tempfile
import types
import unittest
from typing import Optional, Dict, Any
from unittest.mock import Mock, patch

from . import execution, main

PACKAGE = Path(__file__).parent


def source_function(path, name, class_name=None):
    tree = ast.parse(path.read_text())
    if class_name:
        tree = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name)
    node = next(node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name)
    return node


def load_function(node, namespace):
    node.decorator_list = []
    tree = ast.Module(body=[node], type_ignores=[])
    exec(compile(ast.fix_missing_locations(tree), '<source method>', 'exec'), namespace)
    return namespace[node.name]


class RetryTests(unittest.TestCase):
    def setUp(self):
        path = PACKAGE.parent / 'llm.py'
        error_check = load_function(source_function(path, '_is_context_length_error', 'AbstractLLM'), {})
        self.sleep = Mock()
        namespace = dict(Optional=Optional, Dict=Dict, Any=Any,
                         time=types.SimpleNamespace(sleep=self.sleep),
                         AbstractLLM=types.SimpleNamespace(_is_context_length_error=error_check))
        self.call = load_function(source_function(PACKAGE / 'llm.py', '__call__', 'LocalLLM'), namespace)
        self.client = types.SimpleNamespace(model_name='uitars', model_type='uitars',
            temperature=0, top_p=.95, top_k=20, seed=42,
            _create_chat_completion=Mock(return_value='response'),
            _update_usage_stats=Mock(), _extract_response_content=Mock(return_value='(100,200)'))

    def test_raw_client_accepts_adapter_keyword_without_forwarding_it(self):
        self.assertEqual(self.call(self.client, [], max_retries=3), '(100,200)')
        self.assertNotIn('max_retries', self.client._create_chat_completion.call_args.kwargs)
        self.sleep.assert_not_called()

    def test_actual_grounding_adapter_calls_raw_local_client(self):
        adapter_call = load_function(source_function(PACKAGE.parent / 'llm.py',
            '__call__', 'SingleCallGroundingAdapter'),
            dict(Image=types.SimpleNamespace(Image=object), encode_image=lambda _: 'image'))
        raw = type('RawLocalClient', (), {'__call__': self.call})()
        raw.__dict__.update(vars(self.client))
        raw.client = types.SimpleNamespace()
        adapter = types.SimpleNamespace(llm=raw)
        self.assertEqual(adapter_call(adapter, 'Save button', object()), '(100,200)')
        self.client._create_chat_completion.assert_called_once()

    def test_transient_failure_keeps_three_attempts_and_backoff(self):
        self.client._create_chat_completion.side_effect = [RuntimeError('offline'), RuntimeError('busy'), 'ok']
        self.call(self.client, [], max_retries=3)
        self.assertEqual(self.client._create_chat_completion.call_count, 3)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [5, 10])
        self.client._update_usage_stats.assert_called_once()

    def test_exhaustion_propagates_original_error(self):
        self.client._create_chat_completion.side_effect = RuntimeError('offline')
        with self.assertRaisesRegex(RuntimeError, 'offline'):
            self.call(self.client, [], max_retries=3)
        self.assertEqual(self.client._create_chat_completion.call_count, 3)

    def test_default_single_attempt_and_context_limit(self):
        self.client._create_chat_completion.side_effect = RuntimeError('maximum context length')
        with self.assertRaises(RuntimeError):
            self.call(self.client, [], max_retries=3)
        self.assertEqual(self.client._create_chat_completion.call_count, 1)
        self.sleep.assert_not_called()
        self.client._create_chat_completion.reset_mock()
        with self.assertRaises(RuntimeError):
            self.call(self.client, [])
        self.assertEqual(self.client._create_chat_completion.call_count, 1)

    def test_invalid_attempt_count(self):
        for count in [0, -1, True, 1.5]:
            with self.subTest(count=count), self.assertRaises(ValueError):
                self.call(self.client, [], max_retries=count)


class CompilationTests(unittest.TestCase):
    def setUp(self):
        self.compile_action = load_function(source_function(
            PACKAGE / '_vendor/os_symphony/utils/common_utils.py', 'create_pyautogui_code'),
            dict(Dict=dict, Tuple=__import__('typing').Tuple))
        self.agent = Mock()

    def test_valid_action_and_control(self):
        for result in [('pyautogui.click(1,2)', {'function': 'click'}), 'DONE']:
            self.agent.click.return_value = result
            code, _ = self.compile_action(self.agent, 'agent.click()', {})
            self.assertEqual(code, result[0] if isinstance(result, tuple) else result)

    def test_bad_syntax_empty_and_invalid_compilation_results(self):
        for result in [None, '', ('', {}), ('pyautogui.click(', {}), ('x', {}, 'extra')]:
            self.agent.click.return_value = result
            with self.subTest(result=result), self.assertRaises((ValueError, SyntaxError)):
                self.compile_action(self.agent, 'agent.click()', {})

    def test_grounding_error_propagates(self):
        self.agent.click.side_effect = TypeError('max_retries')
        with self.assertRaisesRegex(TypeError, 'max_retries'):
            self.compile_action(self.agent, 'agent.click()', {})

    def test_worker_reports_error_and_never_generates_wait(self):
        node = source_function(PACKAGE / '_vendor/os_symphony/agents/worker.py', 'generate_next_action', 'Worker')
        # Execute the actual compilation/reporting tail independently of model prompts.
        index = next(i for i, stmt in enumerate(node.body) if isinstance(stmt, ast.Assign)
                     and any(isinstance(t, ast.Name) and t.id == 'plan_code' for t in stmt.targets))
        node.body = node.body[index:]
        namespace = dict(Dict=dict, List=list, Tuple=__import__('typing').Tuple,
            plan='click', reflection_info=None, parse_code_from_string=lambda _: 'agent.click()',
            create_pyautogui_code=Mock(side_effect=ValueError('grounding failed')),
            extract_coords_from_action_dict=Mock(), logger=Mock())
        generate = load_function(node, namespace)
        aci = Mock(spec=['wait'])
        worker = types.SimpleNamespace(os_aci=aci, action_dict_history=[], instruction='click',
            turn_count=0, coords_history=[], flush_messages=Mock())
        info, actions = generate(worker, 'click', {}, False)
        self.assertIn('grounding failed', info['compilation_error'])
        self.assertEqual(actions, [None])
        aci.wait.assert_not_called()


class ExecutionTests(unittest.TestCase):
    def make_env(self, result=None):
        class Controller:
            def execute_python_command(self, code):
                return result
        class Env:
            def __init__(self):
                self.controller = Controller()
                self.calls = []
            def step(self, code, pause):
                self.calls.append(code)
                self.controller.execute_python_command(code)
                return {'screenshot': b'after'}, 0, False, {}
            def _get_obs(self):
                return {'screenshot': b'after'}
        return Env()

    def execute(self, env, code='pyautogui.click(1,2)', response=None):
        response = response or {'plan_code': 'agent.click("save")'}
        entry = execution.action_entry(1, code, response, 'step_1.png')
        try:
            execution.execute_action(env, code, response, entry, {'screenshot': b'before'}, 0)
        except Exception:
            self.entry = entry
            raise
        return entry

    def test_code_success_does_not_verify_intended_effect(self):
        env = self.make_env({'status': 'success', 'returncode': 0})
        entry = self.execute(env)
        self.assertTrue(entry['code_execution_success'])
        self.assertIsNone(entry['execution_success'])
        self.assertIsNone(entry['intended_action_success'])
        self.assertEqual(entry['verification_status'], 'unverified')
        self.assertEqual(entry['actual_execution']['controller_results'][0]['status'], 'succeeded')
        self.assertNotIn('execute_python_command', vars(env.controller))

    def test_runtime_error_and_missing_result_cannot_succeed(self):
        for result in [None, {'status': 'error', 'error': 'click failed'},
                       {'status': 'success', 'returncode': 1, 'output': 'traceback'}]:
            with self.subTest(result=result), self.assertRaises(RuntimeError):
                self.execute(self.make_env(result))
            self.assertFalse(self.entry['execution_success'])
            self.assertEqual(self.entry['error']['stage'], 'execution')
            self.assertEqual(self.entry['actual_execution']['status'], 'failed')

    def test_windows_success_status_and_stderr_warning(self):
        for result in [{'status': 'success'},
                       {'status': 'success', 'returncode': 0, 'error': 'warning: deprecated'}]:
            entry = self.execute(self.make_env(result))
            self.assertTrue(entry['code_execution_success'])
            self.assertIsNone(entry['intended_action_success'])

    def test_observation_failure_preserves_successful_code_execution(self):
        env = self.make_env({'returncode': 0})
        original_step = env.step
        def step(code, pause):
            original_step(code, pause)
            raise RuntimeError('screenshot unavailable')
        env.step = step
        with self.assertRaisesRegex(RuntimeError, 'screenshot unavailable'):
            self.execute(env)
        self.assertTrue(self.entry['code_execution_success'])
        self.assertEqual(self.entry['actual_execution']['status'], 'succeeded')
        self.assertEqual(self.entry['error']['stage'], 'post_execution')
        self.assertIsNone(self.entry['intended_action_success'])

    def test_unconfirmed_controller_result_is_unknown(self):
        entry = self.execute(self.make_env({}))
        self.assertFalse(entry['code_execution_success'])
        self.assertEqual(entry['actual_execution']['status'], 'unknown')
        self.assertIsNone(entry['execution_success'])

    def test_fallback_sleep_not_executed_or_credited(self):
        env = self.make_env({'returncode': 0})
        with self.assertRaises(execution.ActionCompilationError):
            self.execute(env, 'import time; time.sleep(1)',
                         {'plan_code': 'agent.click("save")', 'compilation_error': 'bad click'})
        self.assertEqual(env.calls, [])
        self.assertEqual(self.entry['intended_action'], 'agent.click("save")')
        self.assertIsNone(self.entry['compiled_action'])
        self.assertEqual(self.entry['actual_execution']['status'], 'not_executed')
        self.assertFalse(self.entry['execution_success'])
        self.assertEqual(self.entry['error']['stage'], 'compilation')

    def test_subagent_failure_cannot_be_credited_by_successful_sleep(self):
        entry = self.execute(self.make_env({'returncode': 0}), 'import time; time.sleep(2.222)',
            {'plan_code': 'agent.call_code_agent("save")',
             'action_dict': {'function': 'call_code_agent', 'args': {'result': False}},
             'code_agent_output': {'completion_reason': 'budget_exceeded'}})
        self.assertTrue(entry['code_execution_success'])
        self.assertEqual(entry['actual_execution']['status'], 'succeeded')
        self.assertFalse(entry['execution_success'])
        self.assertFalse(entry['intended_action_success'])
        self.assertEqual(entry['error']['stage'], 'tool_execution')

    def test_explicit_sleep_can_execute_but_has_no_verified_gui_effect(self):
        entry = self.execute(self.make_env({'returncode': 0}), 'import time; time.sleep(1)')
        self.assertTrue(entry['code_execution_success'])
        self.assertIsNone(entry['execution_success'])

    def test_observation_compares_pixels_and_handles_missing_images(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest('Pillow unavailable')
        def png(color):
            buffer = io.BytesIO()
            Image.new('RGB', (2,2), color).save(buffer, format='PNG')
            return buffer.getvalue()
        black, white = png('black'), png('white')
        self.assertEqual(execution.state_change(black, white)['status'], 'changed')
        self.assertEqual(execution.state_change(black, black)['status'], 'unchanged')
        self.assertEqual(execution.state_change(None, black)['status'], 'unknown')

    def test_task_compilation_failure_persists_jsonl_and_skips_evaluation(self):
        from .test_integration import args_for_task
        import sys
        env, agent = Mock(), Mock()
        env._get_obs.return_value = {'screenshot': b'initial'}
        agent.predict.return_value = ({'plan_code': 'agent.click("save")',
                                       'compilation_error': 'grounding failed'}, [None])
        context = types.ModuleType('mm_agents.os_symphony_fix.utils.process_context')
        context.set_current_result_dir = Mock()
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(main, 'check', return_value=({}, Mock())), \
             patch.object(main, 'build_agent', return_value=agent), \
             patch.dict(sys.modules, {context.__name__: context}):
            with self.assertRaises(execution.ActionCompilationError):
                main.run_task(env, {'instruction': 'click'}, args_for_task(), directory)
            log = json.loads((Path(directory) / 'execution_log.json').read_text())
            line = json.loads((Path(directory) / 'traj.jsonl').read_text())
        self.assertEqual(line, log['action_logs'][0])
        self.assertEqual(line['error']['stage'], 'compilation')
        self.assertFalse(line['execution_success'])
        env.step.assert_not_called()
        env.evaluate.assert_not_called()


if __name__ == '__main__':
    unittest.main()
