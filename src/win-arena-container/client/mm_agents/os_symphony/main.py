"""OS-Symphony task lifecycle using Arena's existing Windows environment."""

import json
import logging
from pathlib import Path
import time

from .execution import action_entry, execute_action
from .local_engine import LocalEngine
from .preflight import check
from .runtime import build_agent
from .windows_search import WindowsSearchEnv

logger = logging.getLogger("desktopenv.os_symphony")


def run_task(env, example, args, example_result_dir):
    """Run one task; save partial logs even if inference or execution fails."""
    save_dir = Path(example_result_dir)
    save_dir.mkdir(parents=True, exist_ok=True)
    logs, score, failure, recording, source = [], None, "", False, {}
    started = time.monotonic()
    steps = 0
    search_env = None
    # Every new task gets its own clients and accounting; no cross-task RMA state.
    LocalEngine.instances.clear()
    try:
        source, search_env = check(args)
        if args.symphony_search_mode == "windows":
            search_env = WindowsSearchEnv(env)
        agent = build_agent(env, search_env, args)
        from mm_agents.os_symphony_fix.utils.process_context import set_current_result_dir
        set_current_result_dir(str(save_dir))
        agent.reset(result_dir=str(save_dir))
        env.reset(task_config=example)
        time.sleep(args.symphony_reset_wait)
        if getattr(args, "symphony_search_smoke", False):
            # Exercise real guest window handling before relying on model-driven search.
            try:
                search_env.reset({"config": [{"type": "chrome_open_tabs", "parameters": {
                    "urls_to_open": ["https://duckduckgo.com/"]}}]})
                (save_dir / "windows_search_smoke.png").write_bytes(search_env._get_obs()["screenshot"])
            finally:
                search_env.close()
        obs = env._get_obs()
        if args.record:
            env.controller.start_recording()
            recording = True
        done = False
        for step in range(args.max_steps):
            steps = step + 1
            screenshot = f"step_{step + 1}.png"
            (save_dir / screenshot).write_bytes(obs["screenshot"])
            response, actions = agent.predict(example["instruction"], obs,
                                              step == args.max_steps - 1)
            if not actions or not isinstance(response, dict):
                raise RuntimeError("OS-Symphony must return an info dict and nonempty action list")
            for action in actions:
                entry = action_entry(step + 1, action, response, screenshot)
                logs.append(entry)
                try:
                    obs, reward, done, info = execute_action(
                        env, action, response, entry, obs, args.sleep_after_execution)
                finally:
                    with (save_dir / "traj.jsonl").open("a", encoding="utf-8") as stream:
                        stream.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
                logger.info("Turn %d: %s", step + 1, action)
                if done:
                    break
            if done:
                break
        time.sleep(args.symphony_evaluation_wait)
        score = float(env.evaluate())
        (save_dir / "result.txt").write_text(f"{score}\n", encoding="utf-8")
        return score
    except Exception as exc:
        failure = repr(exc)
        logger.exception("OS-Symphony task failed")
        raise
    finally:
        if isinstance(search_env, WindowsSearchEnv):
            try:
                search_env.close()
            except Exception:
                logger.exception("Failed to restore the Windows task after search")
        if recording:
            try:
                env.controller.end_recording(str(save_dir / "recording.mp4"))
            except Exception:
                logger.exception("Failed to stop recording")
        usage = LocalEngine.usage()
        statistics = dict(score=score, harness_steps=steps, total_steps=steps,
                          cua_steps=0, api_steps=0, coding_steps=0, other_steps=steps,
                          execution_time=time.monotonic() - started, model_usage=usage,
                          total_cost=0.0)
        for field in ("prompt_tokens", "completion_tokens", "image_count"):
            statistics[field] = sum(role[field] for role in usage.values())
        # The task score is unknown on an infrastructure error; do not fabricate one.
        log = dict(task_config=example, action_logs=logs, statistics=statistics,
                   search_mode=args.symphony_search_mode,
                   upstream=source, error=failure,
                   evaluation=getattr(env, "last_evaluation", None) if score is not None else None,
                   step_budget_note="harness_steps counts outer turns; coder/search have independent budgets")
        (save_dir / "execution_log.json").write_text(
            json.dumps(log, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
