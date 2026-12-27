"""Regression tests for native GTA1 coordinates and fatal runner status."""
import ast
import datetime
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import traceback
import types
import unittest
from unittest.mock import Mock

from PIL import Image
from mm_agents.cli import parse_agent_args
from .llm import LocalLLM, SingleCallGroundingAdapter


class GroundingTests(unittest.TestCase):
    def client(self, raw):
        client = LocalLLM.__new__(LocalLLM)
        client.__dict__.update(model_name='gta1-7b', model_type='gta1',
            max_pixels=16384*28*28, min_pixels=100*28*28, image_factor=28,
            max_ratio=200, temperature=0, top_p=.95, top_k=20, seed=42)
        response=types.SimpleNamespace(choices=[types.SimpleNamespace(
            message=types.SimpleNamespace(content=raw))])
        client._create_chat_completion = Mock(return_value=response)
        client._update_usage_stats = Mock()
        return client

    def test_reported_point_1036_is_valid_in_native_image_space(self):
        client = self.client('(1036,73)')
        point = SingleCallGroundingAdapter(client).ground_point('Chrome menu', Image.new('RGB',(1280,800)))
        trace=client.last_gta1_trace
        rw,rh=trace['resized_size']
        self.assertEqual(point,(int(1036*1280/rw),int(73*800/rh)))
        self.assertEqual(trace['coordinate_space'],'gta1_resized_pixels')
        messages=client._create_chat_completion.call_args.args[0]
        self.assertIn(f'width {rw}',messages[0]['content'])
        self.assertNotIn('0-to-1000',str(messages))
        self.assertEqual(messages[1]['content'][0]['text'],'Chrome menu')

    def test_points_below_1000_also_use_pixels_not_normalized_guess(self):
        client=self.client('(500,200)')
        point=SingleCallGroundingAdapter(client).ground_point('target',Image.new('RGB',(1920,1080)))
        rw,rh=client.last_gta1_trace['resized_size']
        self.assertEqual(point,(int(500*1920/rw),int(200*1080/rh)))
        self.assertNotEqual(point,(960,216))

    def test_malformed_and_out_of_bounds_points_raise_without_origin_fallback(self):
        for raw in ['nonsense','(99999,73)','(-1,73)','(100,9000)','(1,2) (3,4)']:
            client=self.client(raw)
            with self.subTest(raw=raw),self.assertRaises(ValueError):
                SingleCallGroundingAdapter(client).ground_point('target',Image.new('RGB',(1280,800)))
            self.assertIn('error',client.last_gta1_trace)
            self.assertNotIn('mapped_point',client.last_gta1_trace)

    def test_zero_coordinate_is_valid_when_explicit(self):
        self.assertEqual(SingleCallGroundingAdapter(self.client('(0,0)')).ground_point(
            'target',Image.new('RGB',(1280,800))),(0,0))

    def test_transport_error_propagates(self):
        client=self.client('(0,0)')
        client._create_chat_completion.side_effect=RuntimeError('context length exceeded')
        with self.assertRaisesRegex(RuntimeError,'context length'):
            SingleCallGroundingAdapter(client).ground_point('target',Image.new('RGB',(1280,800)))
        self.assertIn('error',client.last_gta1_trace)

    def test_non_gta1_contract_is_unchanged(self):
        client=Mock(model_type='uitars')
        from .llm import ArenaGroundingAdapter
        from unittest.mock import patch
        with patch.object(ArenaGroundingAdapter,'ground_point',return_value=(10,20)) as original:
            self.assertEqual(SingleCallGroundingAdapter(client).ground_point('target',object()),(10,20))
        original.assert_called_once()


class RunnerTests(unittest.TestCase):
    def runner(self, directory, fail, name='os_symphony_fix'):
        # Run the entire real task-loop function without importing VM startup code.
        path=Path(__file__).resolve().parents[2]/'run.py'
        node=next(n for n in ast.parse(path.read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='test')
        env=Mock()
        def run_framework(env,example,args,result_dir,scores):
            if fail:
                raise RuntimeError('grounding failure')
            scores.append(0.0)
            return 0.0
        namespace=dict(os=os,json=json,logging=logging,sys=sys,traceback=traceback,
            logger=Mock(),root_logger=Mock(),formatter=logging.Formatter(),datetime_str='test',
            _log_now=datetime.datetime.now,FRAMEWORK_AGENT_NAMES={name},STEP_AGENT_NAMES=set(),
            DesktopEnv=Mock(return_value=env),tqdm=lambda value,**kw:value,
            ensure_server_ready_or_restart=lambda ip:True,run_framework_example=run_framework)
        exec(compile(ast.Module(body=[node],type_ignores=[]),str(path),'exec'),namespace)
        args=parse_agent_args(['--agent',name])
        args.result_dir=str(Path(directory)/'results')
        args.test_config_base_dir=str(Path(directory)/'config')
        args.diff_lvl='normal'
        config=Path(args.test_config_base_dir)/'examples/visual/task.json'
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({'instruction':'zoom'}))
        return lambda:namespace['test'](args,{'visual':['task']}),env,Path(args.result_dir)/'visual/task'

    def test_failure_exits_nonzero_and_keeps_score_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            run,env,result=self.runner(directory,True)
            # Previous results must not survive as a misleading completed score.
            result.mkdir(parents=True)
            (result/'result.txt').write_text('1.0')
            (result/'execution_log.json').write_text(json.dumps({
                'statistics':{'score':None,'harness_steps':2},'action_logs':[{'error':'grounding'}]}))
            with self.assertRaises(SystemExit) as raised:
                run()
            self.assertEqual(raised.exception.code,1)
            env.close.assert_called_once()
            log=json.loads((result/'execution_log.json').read_text())
            self.assertIsNone(log['statistics']['score'])
            self.assertIsNone(log['evaluation'])
            self.assertEqual(log['task_status'],'execution_error')
            self.assertEqual(log['action_logs'],[{'error':'grounding'}])
            self.assertTrue((result/'err_reason.txt').exists())
            self.assertFalse((result/'result.txt').exists())
            self.assertIn('grounding failure',(result/'traj.jsonl').read_text())

    def test_error_before_agent_log_creation_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            run,env,result=self.runner(directory,True)
            with self.assertRaises(SystemExit):run()
            log=json.loads((result/'execution_log.json').read_text())
            self.assertIsNone(log['statistics']['score'])
            self.assertIn('grounding failure',log['error'])

    def test_evaluated_zero_score_still_exits_normally(self):
        with tempfile.TemporaryDirectory() as directory:
            run,env,result=self.runner(directory,False)
            run()
            env.close.assert_called_once()
            self.assertFalse((result/'err_reason.txt').exists())

    def test_original_agent_error_behavior_is_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            run,env,result=self.runner(directory,True,'os_symphony')
            with self.assertRaises(SystemExit):run()
            self.assertEqual((result/'result.txt').read_text(),'0.0')


if __name__=='__main__':
    unittest.main()
