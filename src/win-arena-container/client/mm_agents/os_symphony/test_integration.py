"""Offline contract tests; no VM, model server, or vendor installation required."""

import argparse
import contextlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import Mock, patch

from mm_agents.cli import parse_agent_args
from mm_agents.os_symphony import local_engine, main, runtime
from mm_agents.os_symphony import install_upstream
from mm_agents.os_symphony.preflight import check_models
from mm_agents.os_symphony.search_env import RemoteSearchEnv, create_server


def args_for_task(**overrides):
    values = dict(max_steps=3, symphony_reset_wait=0, symphony_evaluation_wait=0,
                  sleep_after_execution=0, record=False, symphony_search_mode="windows")
    values.update(overrides)
    return argparse.Namespace(**values)


class CliTests(unittest.TestCase):
    def parse(self, extra=None):
        with patch.dict("os.environ", {"MM_AGENTS_EXTRA_ARGS": ""}):
            return parse_agent_args(["--agent", "os-symphony", "--symphony-search-url",
                                     "http://localhost:8766", "--symphony-search-token-file",
                                     "token"] + (extra or []))

    def test_alias_and_local_defaults(self):
        args = self.parse()
        self.assertEqual(args.agent_name, "os_symphony")
        self.assertEqual(args.model, "qwen3.8-27b")
        self.assertEqual(args.observation_type, "screenshot")
        self.assertEqual(args.max_tokens, 4096)
        self.assertEqual(args.symphony_search_mode, "windows")

    def test_windows_default_needs_no_service_flags(self):
        with patch.dict("os.environ", {"MM_AGENTS_EXTRA_ARGS": ""}):
            args = parse_agent_args(["--agent", "os_symphony"])
        self.assertEqual(args.symphony_search_mode, "windows")
        self.assertIsNone(args.symphony_search_url)
        self.assertIsNone(args.symphony_search_token_file)

    def test_linux_mode_still_requires_service_configuration(self):
        with patch.dict("os.environ", {"MM_AGENTS_EXTRA_ARGS": ""}), \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parse_agent_args(["--agent", "os_symphony", "--symphony-search-mode", "linux"])

    def test_invalid_budgets_and_cloud_model(self):
        for extra in (["--max-steps", "0"], ["--model", "gpt-5"],
                      ["--symphony-reset-wait", "-1"]):
            with self.subTest(extra=extra), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    self.parse(extra)

    def test_options_do_not_leak_to_other_agents(self):
        with patch.dict("os.environ", {"MM_AGENTS_EXTRA_ARGS": ""}):
            args = parse_agent_args(["--agent", "navi"])
            self.assertEqual(args.model, "gpt-4-vision-preview")
            self.assertFalse(hasattr(args, "symphony_search_url"))


class InstallTests(unittest.TestCase):
    def test_clean_offline_install_records_commit_and_license(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, target = root / "source", root / "integration"
            target.mkdir()
            for name in ("agents/os_symphony.py", "agents/os_aci.py", "core/mllm.py",
                         "utils/process_context.py", "tool/all_tool_config.yaml"):
                path = source / "mm_agents/os_symphony" / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("# source fixture\n")
            (source / "LICENSE").write_text("license fixture\n")
            subprocess.run(["git", "init", "-q", str(source)], check=True)
            subprocess.run(["git", "-C", str(source), "add", "."], check=True)
            subprocess.run(["git", "-C", str(source), "-c", "user.name=Test",
                            "-c", "user.email=test@local", "commit", "-qm", "fixture"], check=True)
            with patch.object(install_upstream, "PACKAGE", target), \
                    contextlib.redirect_stdout(io.StringIO()):
                install_upstream.install(source=str(source))
                manifest = json.loads((target / "_vendor/SOURCE.json").read_text())
                self.assertEqual(len(manifest["commit"]), 40)
                self.assertEqual((target / "_vendor/LICENSE").read_text(), "license fixture\n")
                self.assertTrue((target / "_vendor/os_symphony/core/mllm.py").is_file())
                with self.assertRaises(FileExistsError):
                    install_upstream.install(source=str(source))

    def test_missing_upstream_fails_before_task_reset(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(runtime, "PACKAGE", Path(directory)):
            with self.assertRaisesRegex(RuntimeError, "Install upstream first"):
                runtime.load_upstream()


class EngineTests(unittest.TestCase):
    def setUp(self):
        local_engine.LocalEngine.instances.clear()

    def test_normalization_preserves_images_and_input(self):
        messages = [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,YQ=="}},
            {"type": "text", "text": "Where?"}]}]
        converted = local_engine.normalize_messages(messages)
        self.assertEqual(converted[0]["content"][0]["type"], "input_image")
        self.assertEqual(converted[0]["content"][1]["text"], "Where?")
        self.assertEqual(messages[0]["content"][0]["type"], "image_url")

    def test_only_local_endpoints(self):
        for url in ("https://api.openai.com/v1", "http://8.8.8.8/v1", "file:///tmp/model"):
            with self.assertRaises(ValueError):
                local_engine.validate_local_url(url)
        for url in ("http://localhost:30000/v1", "http://host.docker.internal:1235/v1",
                    "http://192.168.1.4:30000/v1"):
            self.assertEqual(local_engine.validate_local_url(url), url)

    def llm_module(self):
        module = types.ModuleType("mm_agents.os_symphony_fix.llm")
        module.MODEL_CONFIGS = {name: types.SimpleNamespace(client_class="LocalLLM")
                                for name in ("qwen3.8-27b", "gta1-7b")}
        client = Mock()
        client.client.base_url = "http://localhost:30000/v1"
        client.model_type, client.top_p, client.top_k, client.seed = "qwen", 0.95, 20, 42
        client.get_usage_stats.return_value = types.SimpleNamespace(
            prompt_tokens=11, completion_tokens=7, image_count=2)
        response = types.SimpleNamespace(choices=[types.SimpleNamespace(
            message=types.SimpleNamespace(content="<think>hidden</think>DONE"))])
        client._create_chat_completion.return_value = response
        module.LocalLLM = Mock(return_value=client)
        return module, client

    def test_qwen_dispatch_limits_and_usage(self):
        module, client = self.llm_module()
        with patch.dict(sys.modules, {"mm_agents.os_symphony_fix.llm": module}):
            engine = local_engine.LocalEngine("qwen3.8-27b", agent_name="coder", max_tokens=300)
            self.assertEqual(engine.generate([{"role": "user", "content": "hi"}],
                                             max_new_tokens=999), "DONE")
        request = client._create_chat_completion.call_args.kwargs
        self.assertEqual(request["max_tokens"], 300)
        self.assertFalse(request["extra_body"]["chat_template_kwargs"]["enable_thinking"])
        self.assertEqual(local_engine.LocalEngine.usage()["coder"]["prompt_tokens"], 11)

    def test_grounder_alias_and_cloud_refusal(self):
        module, _ = self.llm_module()
        with patch.dict(sys.modules, {"mm_agents.os_symphony_fix.llm": module}):
            local_engine.LocalEngine("ui-tars-1.5-7b", backend_model="gta1-7b")
            self.assertEqual(module.LocalLLM.call_args.args[0], "gta1-7b")
            with self.assertRaises(ValueError):
                local_engine.LocalEngine("gpt-5")
        with self.assertRaises(ValueError):
            local_engine.local_engine_module().LMMEngineAnthropic()


class TaskTests(unittest.TestCase):
    def test_all_language_roles_are_qwen_and_grounder_is_local_gta1(self):
        aci_module = types.ModuleType("mm_agents.os_symphony_fix.agents.os_aci")
        agent_module = types.ModuleType("mm_agents.os_symphony_fix.agents.os_symphony")
        aci_module.OSACI = Mock()
        agent_module.OSSymphony = Mock()
        args = argparse.Namespace(model="qwen3.8-27b", temperature=0.1, max_tokens=4096,
                                  seed=42, top_p=0.95, top_k=20, symphony_memory_images=8,
                                  symphony_coder_budget=20, symphony_search_budget=20,
                                  symphony_grounder_model="gta1-7b",
                                  symphony_search_mode="windows",
                                  symphony_grounding_space="normalized", screen_width=1920,
                                  screen_height=1080, max_trajectory_length=8)
        with patch.dict(sys.modules, {aci_module.__name__: aci_module,
                                     agent_module.__name__: agent_module}):
            runtime.build_agent(Mock(), Mock(), args)
        aci = aci_module.OSACI.call_args.kwargs
        for role in ("ocr", "coder", "searcher"):
            self.assertEqual(aci["engine_params_for_" + role]["model"], "qwen3.8-27b")
        for params in agent_module.OSSymphony.call_args.args[:2]:
            self.assertEqual(params["model"], "qwen3.8-27b")
        grounder = aci["engine_params_for_grounder"]
        self.assertEqual(grounder["backend_model"], "gta1-7b")
        self.assertEqual(grounder["grounding_width"], 1000)
        self.assertFalse(grounder["grounding_smart_resize"])
        self.assertTrue(agent_module.OSSymphony.call_args.kwargs["enable_reflection"])

        from unittest.mock import MagicMock
        llm_module = types.ModuleType("mm_agents.os_symphony_fix.llm")
        llm_module.SingleCallGroundingAdapter = Mock()
        llm_module.SingleCallGroundingAdapter.return_value.ground_point.return_value = (320, 240)
        pil_module = types.ModuleType("PIL")
        pil_module.Image = MagicMock()
        screenshot = pil_module.Image.open.return_value.__enter__.return_value
        screenshot.size = (1920, 1080)
        with patch.dict(sys.modules, {"mm_agents.os_symphony_fix.llm": llm_module, "PIL": pil_module}):
            coords = aci_module.OSACI.return_value.grounder_agent.generate_coords(
                "Save button", {"screenshot": b"image"})
        self.assertEqual(coords, [320, 240])
        llm_module.SingleCallGroundingAdapter.return_value.ground_point.assert_called_once_with(
            "Save button", screenshot.convert.return_value)


    def run_mock_task(self, directory, *, fail=False, record=False):
        env = Mock()
        env._get_obs.return_value = {"screenshot": b"initial"}
        env.last_evaluation = {"task_outcome": 1.0}
        env.evaluate.return_value = 1.0
        env.step.return_value = ({"screenshot": b"next"}, 0, True, {})
        if fail:
            env.step.side_effect = RuntimeError("VM disconnected")
        agent = Mock()
        agent.predict.return_value = ({"plan": "finish"}, ["DONE"])
        process_context = types.ModuleType("mm_agents.os_symphony_fix.utils.process_context")
        process_context.set_current_result_dir = Mock()
        patches = [patch.object(main, "check", return_value=({"commit": "test"}, Mock())),
                   patch.object(main, "build_agent", return_value=agent),
                   patch.dict(sys.modules, {process_context.__name__: process_context})]
        with contextlib.ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            if fail:
                with self.assertRaisesRegex(RuntimeError, "VM disconnected"):
                    main.run_task(env, {"instruction": "Test"}, args_for_task(record=record), directory)
            else:
                score = main.run_task(env, {"instruction": "Test"}, args_for_task(record=record), directory)
                self.assertEqual(score, 1.0)
        return env, agent

    def test_task_score_and_artifacts(self):
        with tempfile.TemporaryDirectory() as directory:
            env, agent = self.run_mock_task(directory)
            agent.reset.assert_called_once_with(result_dir=directory)
            agent.predict.assert_called_once_with("Test", {"screenshot": b"initial"}, False)
            self.assertEqual((Path(directory) / "result.txt").read_text(), "1.0\n")
            log = json.loads((Path(directory) / "execution_log.json").read_text())
            self.assertTrue(log["action_logs"][0]["code_execution_success"])
            self.assertIsNone(log["action_logs"][0]["intended_action_success"])
            self.assertEqual((Path(directory) / "step_1.png").read_bytes(), b"initial")
            env.evaluate.assert_called_once()

    def test_failure_preserves_logs_and_stops_recording(self):
        with tempfile.TemporaryDirectory() as directory:
            env, _ = self.run_mock_task(directory, fail=True, record=True)
            env.controller.end_recording.assert_called_once()
            env.evaluate.assert_not_called()
            log = json.loads((Path(directory) / "execution_log.json").read_text())
            self.assertIn("VM disconnected", log["error"])
            self.assertFalse(log["action_logs"][0]["execution_success"])
            self.assertIsNone(log["statistics"]["score"])
            self.assertIsNone(log["evaluation"])
            self.assertFalse((Path(directory) / "result.txt").exists())

    def test_final_turn_is_marked(self):
        env = Mock()
        env._get_obs.return_value = {"screenshot": b"png"}
        env.step.return_value = ({"screenshot": b"png"}, 0, False, {})
        env.evaluate.return_value = 0
        agent = Mock()
        agent.predict.return_value = ({}, ["WAIT"])
        context = types.ModuleType("mm_agents.os_symphony_fix.utils.process_context")
        context.set_current_result_dir = Mock()
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(main, "check", return_value=({}, Mock())), \
                patch.object(main, "build_agent", return_value=agent), \
                patch.dict(sys.modules, {context.__name__: context}):
            main.run_task(env, {"instruction": "Test"}, args_for_task(), directory)
        self.assertEqual([call.args[2] for call in agent.predict.call_args_list], [False, False, True])

    def test_windows_coder_rejects_bash_and_preserves_python(self):
        controller = Mock()
        controller.run_python_script.return_value = {"status": "success", "output": "ok"}
        adapter = runtime.WindowsController(controller)
        self.assertEqual(adapter.run_python_script("print(1)")["output"], "ok")
        self.assertIn("Python", adapter.run_bash_script("ls")["error"])
        controller.run_bash_script.assert_not_called()


class SearchTests(unittest.TestCase):
    def test_served_model_id_validation_without_sockets(self):
        opener = Mock()
        opener.open.return_value.__enter__ = Mock(return_value=io.BytesIO(
            b'{"data": [{"id": "qwen3.8-27b"}]}'))
        opener.open.return_value.__exit__ = Mock(return_value=False)
        with patch("urllib.request.build_opener", return_value=opener):
            with self.assertRaisesRegex(ValueError, "expected"):
                check_models("http://localhost:30000/v1", "wrong-model")

    def test_http_contract_without_network_sockets(self):
        """Exercise real handlers/client encoding even in socket-restricted sandboxes."""
        env = Mock()
        env._get_obs.return_value = {"screenshot": b"linux"}
        env.step.return_value = ({"screenshot": b"after"}, 0, False, {})
        with patch("http.server.HTTPServer", side_effect=lambda address, handler: handler):
            handler_class = create_server(env, "127.0.0.1", 0, "token")

        class InMemoryTransport:
            def open(self, req, timeout):
                from urllib.parse import urlsplit
                handler = object.__new__(handler_class)
                handler.path = urlsplit(req.full_url).path
                handler.headers = {"Authorization": req.get_header("Authorization"),
                                   "Content-Length": str(len(req.data or b""))}
                handler.rfile = io.BytesIO(req.data or b"")
                result = {}
                handler.reply = lambda status, payload: result.update(status=status, payload=payload)
                if req.data is None:
                    handler.do_GET()
                else:
                    handler.do_POST()
                if result["status"] != 200:
                    raise RuntimeError(result)
                return io.BytesIO(json.dumps(result["payload"]).encode())

        remote = RemoteSearchEnv("http://localhost:8766", "token")
        remote.opener = InMemoryTransport()
        self.assertEqual(remote.call("/health")["protocol"], 1)
        remote.start()
        remote.start()
        env.start.assert_called_once()
        remote.reset({"id": "searcher", "proxy": True})
        self.assertEqual(remote._get_obs()["screenshot"], b"linux")
        self.assertEqual(remote.step("click", 0)[0]["screenshot"], b"after")
        self.assertFalse(env.reset.call_args.kwargs["task_config"]["proxy"])

    def test_authenticated_linux_service_roundtrip(self):
        env = Mock()
        env._get_obs.return_value = {"screenshot": b"linux"}
        env.step.return_value = ({"screenshot": b"after"}, 0, False, {"ok": True})
        try:
            server = create_server(env, "127.0.0.1", 0, "test-token")
        except PermissionError:
            self.skipTest("Sandbox does not allow loopback sockets")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}"
        try:
            remote = RemoteSearchEnv(url, "test-token")
            self.assertEqual(remote.call("/health")["platform"], "linux")
            remote.start()
            remote.start()
            env.start.assert_called_once()
            remote.reset({"id": "searcher", "proxy": True})
            self.assertFalse(env.reset.call_args.kwargs["task_config"]["proxy"])
            self.assertEqual(remote._get_obs()["screenshot"], b"linux")
            self.assertEqual(remote.step("click", 0)[0]["screenshot"], b"after")
            from urllib.error import HTTPError
            with self.assertRaises(HTTPError) as error:
                RemoteSearchEnv(url, "wrong").call("/health")
            self.assertEqual(error.exception.code, 401)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


class WindowsSearchTests(unittest.TestCase):
    def test_private_browser_does_not_reset_the_task(self):
        from mm_agents.os_symphony.windows_search import WindowsSearchEnv
        env = Mock()
        search = WindowsSearchEnv(env)
        search.guest = Mock(side_effect=[{"previous": 123, "profile": "C:/Temp/private-profile"}, {"ok": True}])
        search.start()
        search.reset({"config": [{"type": "chrome_open_tabs", "parameters": {
            "urls_to_open": ["https://duckduckgo.com/?q=chart"]}}]})
        env.start.assert_not_called()
        env.reset.assert_not_called()
        launch = search.guest.call_args.args[0]
        self.assertIn("--user-data-dir=", launch)
        self.assertNotIn("socat", launch)
        compile(launch, "windows_launch", "exec")

    def test_search_actions_do_not_consume_task_steps(self):
        from mm_agents.os_symphony.windows_search import WindowsSearchEnv, WIN32
        env = Mock()
        env._get_obs.return_value = {"screenshot": b"browser"}
        search = WindowsSearchEnv(env)
        search.profile = "C:/Temp/private-profile"
        search.guest = Mock(return_value={"ok": True})
        obs, _, done, _ = search.step("import pyautogui; pyautogui.click(10, 20)", 0)
        self.assertEqual(obs["screenshot"], b"browser")
        self.assertFalse(done)
        env.step.assert_not_called()
        env.reset.assert_not_called()
        for call in search.guest.call_args_list:
            compile(WIN32 + call.args[0], "windows_action", "exec")
        with self.assertRaises(ValueError):
            search.step("DONE", 0)

    def test_restore_on_both_success_and_failure(self):
        from mm_agents.os_symphony.windows_search import adapt_searcher
        for failure in (False, True):
            with self.subTest(failure=failure):
                searcher, env = Mock(), Mock()
                if failure:
                    searcher.search.side_effect = RuntimeError("search failed")
                else:
                    searcher.search.return_value = {"final_answer": "tutorial"}
                adapt_searcher(searcher, env)
                if failure:
                    with self.assertRaises(RuntimeError):
                        searcher.search("query", main_obs={})
                else:
                    self.assertEqual(searcher.search("query", main_obs={})["final_answer"], "tutorial")
                env.close.assert_called_once()

    def test_typing_uses_windows_input_without_changing_clipboard(self):
        from mm_agents.os_symphony.windows_search import windows_type_code
        code = windows_type_code("Find a café's settings\n", True, True)
        compile(code, "windows_typing", "exec")
        self.assertIn("SendInput", code)
        self.assertNotIn("apt-get", code)
        self.assertNotIn("pyperclip", code)

    def test_cleanup_targets_only_private_profile_and_restores_focus(self):
        from mm_agents.os_symphony.windows_search import WindowsSearchEnv, WIN32
        search = WindowsSearchEnv(Mock())
        search.profile, search.previous_window = "C:/Temp/private-profile", 123
        search.guest = Mock(return_value={"ok": True})
        search.close()
        code = search.guest.call_args.args[0]
        self.assertIn("profile_processes(profile)", code)
        self.assertIn("focus(previous, maximize=maximized)", code)
        self.assertNotIn("taskkill", code)
        compile(WIN32 + code, "windows_cleanup", "exec")
        self.assertIsNone(search.profile)

    def test_models_preflight_rejects_wrong_served_id(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                body = json.dumps({"data": [{"id": "qwen3.8-27b"}]}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

        try:
            server = HTTPServer(("127.0.0.1", 0), Handler)
        except PermissionError:
            self.skipTest("Sandbox does not allow loopback sockets")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/v1"
            self.assertEqual(check_models(url, "qwen3.8-27b"), ["qwen3.8-27b"])
            with self.assertRaisesRegex(ValueError, "expected"):
                check_models(url, "wrong")
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
