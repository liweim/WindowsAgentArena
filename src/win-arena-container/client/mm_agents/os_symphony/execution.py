"""Execution evidence for Symphony; never infer GUI intent from a return code."""
from contextlib import contextmanager


class ActionCompilationError(RuntimeError):
    pass


def action_entry(step, action, response, screenshot):
    error = response.get("compilation_error")
    action_dict = response.get("action_dict") or {}
    tool_failed = (action_dict.get("args") or {}).get("result") is False
    failed = bool(error) or tool_failed
    return dict(
        step_num=step, action=action, response=response, screenshot_file=screenshot,
        intended_action=response.get("plan_code") or response.get("plan", action),
        compiled_action=None if error else action,
        compilation_status="failed" if error else "compiled",
        actual_execution=dict(action=None, status="not_executed", controller_results=[]),
        error=(dict(stage="compilation", detail=error) if error else
               dict(stage="tool_execution", detail="Subagent reported failure") if tool_failed else None),
        tool_execution=dict(action=action_dict,
                            code_agent_output=response.get("code_agent_output"),
                            search_agent_output=response.get("search_agent_output")),
        observed_state_change=dict(status="unknown", method="screenshot_pixels"),
        code_execution_success=False, execution_success=False if failed else None,
        intended_action_success=False if failed else None,
        verification_status="failed" if failed else "unverified",
    )


def state_change(before, after):
    """Pixel changes are observation evidence, not proof of the requested effect."""
    if not before or not after:
        return dict(status="unknown", method="screenshot_pixels")
    try:
        from PIL import Image, ImageChops
        import io
        with Image.open(io.BytesIO(before)) as first, Image.open(io.BytesIO(after)) as second:
            first, second = first.convert("RGB"), second.convert("RGB")
            changed = first.size != second.size or ImageChops.difference(first, second).getbbox() is not None
        return dict(status="changed" if changed else "unchanged", method="screenshot_pixels")
    except Exception as exc:
        return dict(status="unknown", method="screenshot_pixels", error=repr(exc))


@contextmanager
def capture_controller(env, entry):
    """Retain results that DesktopEnv.step otherwise discards, and reject failures."""
    controller = env.controller
    saved = []
    # Only the Python interfaces used by Symphony; do not change shared env code.
    names = ("execute_python_command", "execute_python_windows_command")
    try:
        for name in names:
            original = getattr(controller, name, None)
            if original is None:
                continue
            had_local = name in vars(controller)
            local_value = vars(controller).get(name)

            def checked(code, *args, _original=original, **kwargs):
                record = dict(action=code, status="running", result=None)
                entry["actual_execution"]["controller_results"].append(record)
                try:
                    result = _original(code, *args, **kwargs)
                    record["result"] = result
                    if not isinstance(result, dict):
                        raise RuntimeError("Controller returned no structured execution result")
                    return_code = result.get("returncode", result.get("return_code"))
                    if (result.get("status") in {"error", "failed", "failure"}
                            or (result.get("error") and return_code is None)
                            or (return_code is not None and return_code != 0)):
                        raise RuntimeError(f"Controller execution failed: {result!r}")
                    # /execute_windows reports explicit status; /execute also
                    # supplies returncode. Its "error" field is stderr, which
                    # can contain warnings even when the process exits zero.
                    confirmed = return_code == 0 or result.get("status") == "success"
                    record["status"] = "succeeded" if confirmed else "unknown"
                    return result
                except Exception as exc:
                    record.update(status="failed", error=repr(exc))
                    raise

            setattr(controller, name, checked)
            saved.append((name, original, had_local, local_value))
        yield
    finally:
        for name, original, had_local, local_value in reversed(saved):
            if had_local:
                setattr(controller, name, local_value)
            else:
                delattr(controller, name)


def execute_action(env, action, response, entry, obs, pause):
    before = obs.get("screenshot")
    if response.get("compilation_error"):
        # Older workers may still return a fallback sleep. Never execute it.
        if action is not None:
            entry["fallback_action"] = action
        raise ActionCompilationError(response["compilation_error"])
    entry["actual_execution"].update(action=action, status="running")
    try:
        if not isinstance(action, str) or not action.strip():
            raise TypeError("Expected a nonempty Python action string or DONE/FAIL/WAIT")
        with capture_controller(env, entry):
            next_obs, reward, done, info = env.step(action, pause)
        results = entry["actual_execution"]["controller_results"]
        code_ok = action in {"DONE", "FAIL", "WAIT"} or (bool(results) and all(
            result["status"] == "succeeded" for result in results))
        entry["actual_execution"]["status"] = "succeeded" if code_ok else "unknown"
        entry.update(code_execution_success=code_ok, reward=reward, done=done, info=info)
        entry["observed_state_change"] = state_change(before, next_obs.get("screenshot"))
        # GUI effect remains unverified, even when pixels changed and code exited 0.
        # Task success remains exclusively the responsibility of env.evaluate().
        return next_obs, reward, done, info
    except Exception as exc:
        results = entry["actual_execution"]["controller_results"]
        code_ok = bool(results) and all(result["status"] == "succeeded" for result in results)
        entry["actual_execution"]["status"] = "succeeded" if code_ok else "failed"
        entry.update(error=dict(stage="post_execution" if code_ok else "execution", detail=repr(exc)),
                     code_execution_success=code_ok)
        if not code_ok:
            entry.update(execution_success=False, intended_action_success=False,
                         verification_status="failed")
        try:
            after = env._get_obs().get("screenshot")
            entry["observed_state_change"] = state_change(before, after)
        except Exception as observation_error:
            entry["observed_state_change"]["error"] = repr(observation_error)
        raise


def record_task_failure(directory, example, error, traceback_text):
    """Preserve an executor failure as unevaluated, rather than a scored task."""
    import json
    from pathlib import Path
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    result = directory / "result.txt"
    if result.exists():
        result.unlink()
    (directory / "err_reason.txt").write_text(
        f"Fatal error: {error}\n\n{traceback_text}", encoding="utf-8")
    path = directory / "execution_log.json"
    log = json.loads(path.read_text()) if path.exists() else {"task_config": example}
    log.setdefault("statistics", {})["score"] = None
    log.update(evaluation=None, error=repr(error), task_status="execution_error")
    path.write_text(json.dumps(log, indent=2, ensure_ascii=False), encoding="utf-8")
