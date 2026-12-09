#!/usr/bin/env python3
"""Prompt-only evaluation for the current LocalLSTC2 completion-criteria prompt."""

import argparse
import concurrent.futures
import json
import logging
import re
import sys
import threading
import time
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
CLIENT_ROOT = REPO_ROOT / "src" / "win-arena-container" / "client"
sys.path.insert(0, str(CLIENT_ROOT))

from json_repair import repair_json  # noqa: E402
from mm_agents.llm import AbstractLLM  # noqa: E402
from mm_agents.locallstc2.prompt import COMPLETION_CRITERIA_PROMPT  # noqa: E402

JUDGE_PROMPT = """Evaluate whether candidate final goals faithfully cover the required outcomes and are ordered for reliable execution.

The reference workflow may contain intermediate actions. Ignore intermediate actions when evaluating outcome coverage. Score only final deliverables or states that must exist, remain enabled, stay open, or be preserved at completion.

Return exactly one JSON object with four boolean fields:
{
    "task_outcome_covered": true,
    "additional_persistent_outcome_covered": true,
    "dependency_order_valid": true,
    "interference_aware_order": true
}

Definitions:
- task_outcome_covered: the candidate covers the main requested task result.
- additional_persistent_outcome_covered: the candidate covers every distinct persistent final state in the reference workflow beyond the main result, including retained environment or application states, follow-up records, reminders, bookkeeping updates, or conditions needed for continued use.
- dependency_order_valid: genuine execution prerequisites precede the candidate goals that depend on them, and the order respects explicit execution-time requirements in the instruction.
- interference_aware_order: the goal order avoids unnecessary environment changes that may interfere with subsequent execution and minimizes the risk of invalidating previously established states.
- Semantic coverage is sufficient; do not require the candidate to name a particular implementation when its stated outcome entails the reference state.
- If the reference contains no distinct additional persistent outcome, return true for additional_persistent_outcome_covered.
- Do not reward a candidate for merely repeating user context unless it states a final outcome.
- Evaluate ordering among the listed goals separately from coverage. A single goal has no inter-goal ordering conflict; assess its coverage separately.
- Do not assume the reference workflow provides the only valid execution order. Do not infer a dependency solely from the reference order or the order of mention in the instruction.
- If multiple execution orders are equally reasonable, accept all of them. Respect explicit execution-time requirements in the instruction.
- Do not invent dependencies, interference, or implementation details unsupported by the instruction or reference workflow.
- Output only the JSON object.
"""

JUDGE_FIELDS = (
    "task_outcome_covered",
    "additional_persistent_outcome_covered",
    "dependency_order_valid",
    "interference_aware_order",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--manifest",
        type=Path,
        default=CLIENT_ROOT / "evaluation_examples_windows_new" / "test_all.json",
    )
    parser.add_argument(
        "--examples-dir",
        type=Path,
        default=CLIENT_ROOT / "evaluation_examples_windows_new" / "examples",
    )
    parser.add_argument("--model", default="qwen3.8-27b")
    parser.add_argument(
        "--judge-model",
        default=None,
        help="Optional independent judge model; defaults to --model.",
    )
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--thinking-token-budget", type=int, default=2048)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--task-id-regex",
        default=None,
        help="Only evaluate task IDs matching this regular expression.",
    )
    parser.add_argument("--no-judge", action="store_true")
    return parser.parse_args()


def load_tasks(manifest_path: Path, examples_dir: Path):
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    tasks = []
    for domain, task_ids in manifest.items():
        for task_id in task_ids:
            path = examples_dir / domain / f"{task_id}.json"
            config = json.loads(path.read_text(encoding="utf-8"))
            tasks.append(
                {
                    "domain": domain,
                    "task_id": task_id,
                    "instruction": config.get("implicit_instruction")
                    or config["instruction"],
                    "gt_steps": config.get("gt_steps", []),
                }
            )
    return tasks


def parse_json_response(response: str, expected_type):
    value = json.loads(repair_json(str(response or "").strip()))
    if not isinstance(value, expected_type):
        raise ValueError(f"Expected {expected_type.__name__}, got {type(value).__name__}")
    return value


def main() -> None:
    args = parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    tasks = load_tasks(args.manifest, args.examples_dir)
    if args.task_id_regex:
        pattern = re.compile(args.task_id_regex)
        tasks = [task for task in tasks if pattern.search(task["task_id"])]
    if not tasks:
        raise SystemExit("No tasks matched the manifest and task ID filter.")
    if args.workers < 1:
        raise SystemExit("--workers must be at least 1.")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    logger = logging.getLogger("criteria-eval")
    for name in ("httpx", "httpcore", "openai"):
        logging.getLogger(name).setLevel(logging.WARNING)
    local = threading.local()
    started = time.monotonic()
    total = len(tasks)
    logger.info("Starting %d tasks | workers=%d | model=%s | judge=%s | output=%s",
                total, args.workers, args.model,
                "disabled" if args.no_judge else (args.judge_model or args.model),
                args.output)

    def get_llm(judge=False):
        key = "judge_llm" if judge else "generator_llm"
        client = getattr(local, key, None)
        if client is None:
            client = AbstractLLM(
                (args.judge_model or args.model) if judge else args.model,
                temperature=0 if judge else 1, seed=42, top_p=0.95, top_k=20,
            )
            setattr(local, key, client)
        return client

    def generate(task):
        messages = [
            {"role": "system", "content": COMPLETION_CRITERIA_PROMPT},
            {"role": "user", "content": task["instruction"]},
        ]
        response = get_llm()(
            messages,
            enable_thinking=True,
            thinking_token_budget=args.thinking_token_budget,
            preserve_thinking=True,
        )
        criteria = parse_json_response(response, list)
        return {**task, "variant": "interference_aware", "criteria": criteria, "raw": response}

    def judge(item):
        payload = {
            "instruction": item["instruction"],
            "reference_workflow": item["gt_steps"],
            "candidate_final_goals": item["criteria"],
        }
        response = get_llm(judge=True)(
            [
                {"role": "system", "content": JUDGE_PROMPT},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            enable_thinking=True,
            thinking_token_budget=args.thinking_token_budget,
            preserve_thinking=True,
        )
        score = parse_json_response(response, dict)
        invalid_fields = [
            field for field in JUDGE_FIELDS
            if not isinstance(score.get(field), bool)
        ]
        if invalid_fields:
            raise ValueError(
                f"Invalid judge response for {item['task_id']}: "
                f"expected booleans for {invalid_fields}"
            )
        return {**item, "judge": score, "judge_raw": response}


    def evaluate(task):
        item = dict(task)
        stage = "extraction"
        try:
            item = generate(task)
            if not args.no_judge:
                stage = "judge"
                item = judge(item)
            return item
        except Exception as exc:
            logger.exception("%s failed for %s/%s", stage, task["domain"], task["task_id"])
            return {**item, "error_stage": stage,
                    "error": f"{type(exc).__name__}: {exc}"}

    generated = []
    errors = 0
    # One worker processes extraction and then optional judging for a task.
    # Only the main thread writes results, in completion order.
    with args.output.open("w", encoding="utf-8") as handle:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(evaluate, task) for task in tasks]
            for done, future in enumerate(concurrent.futures.as_completed(futures), 1):
                item = future.result()
                handle.write(json.dumps(item, ensure_ascii=False) + "\n")
                handle.flush()
                if "error_stage" in item:
                    errors += 1
                    status = "ERROR:" + item["error_stage"]
                else:
                    generated.append(item)
                    status = "OK"
                elapsed = time.monotonic() - started
                eta = elapsed / done * (total - done)
                logger.info("[%d/%d %.1f%%] %s %s/%s | ok=%d errors=%d | elapsed=%.1fs ETA=%.1fs",
                            done, total, 100 * done / total, status,
                            item["domain"], item["task_id"], len(generated), errors,
                            elapsed, eta)

    summary = {"variant": "interference_aware", "tasks": total,
               "evaluated_tasks": len(generated), "error_tasks": errors,
               "elapsed_seconds": round(time.monotonic() - started, 2),
               "coverage_denominator": len(generated) if not args.no_judge else None}
    if not args.no_judge and generated:
        task_hits = sum(bool(x["judge"].get("task_outcome_covered")) for x in generated)
        persistent_hits = sum(
            bool(x["judge"].get("additional_persistent_outcome_covered"))
            for x in generated
        )
        both_hits = sum(
            bool(x["judge"].get("task_outcome_covered"))
            and bool(x["judge"].get("additional_persistent_outcome_covered"))
            for x in generated
        )
        summary.update(
            {
                "task_outcome_coverage": task_hits / len(generated),
                "additional_persistent_outcome_coverage": persistent_hits
                / len(generated),
                "joint_coverage": both_hits / len(generated),
                "dependency_order_valid_rate": sum(
                    x["judge"]["dependency_order_valid"] for x in generated
                ) / len(generated),
                "interference_aware_order_rate": sum(
                    x["judge"]["interference_aware_order"] for x in generated
                ) / len(generated),
                "joint_coverage_and_order_rate": sum(
                    all(x["judge"][field] for field in JUDGE_FIELDS)
                    for x in generated
                ) / len(generated),
            }
        )
        # Single-goal lists are vacuously ordered. Report ordering separately
        # on multi-goal lists so a change in granularity is visible.
        multi_goal = [x for x in generated if len(x["criteria"]) > 1]
        summary["multi_goal_tasks"] = len(multi_goal)
        summary["multi_goal_dependency_order_valid_rate"] = (
            sum(x["judge"]["dependency_order_valid"] for x in multi_goal)
            / len(multi_goal) if multi_goal else None
        )
        summary["multi_goal_interference_aware_order_rate"] = (
            sum(x["judge"]["interference_aware_order"] for x in multi_goal)
            / len(multi_goal) if multi_goal else None
        )
    summary_path = args.output.with_suffix(args.output.suffix + ".summary.json")
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2), flush=True)
    if errors:
        logger.error("%d tasks failed; coverage metrics exclude errors. See JSONL for details.", errors)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
