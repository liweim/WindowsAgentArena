#!/usr/bin/env python3
"""Analyze CondiGUI result directories and JEV routing behavior.

Examples:
    python paper/analyze.py
    python paper/analyze.py results/condigui_qwen3.8-27b_2
    python paper/analyze.py RESULTS --baseline BASELINE
    python paper/analyze.py RESULTS --baseline BASELINE --json
    python paper/analyze.py --comparable
    python paper/analyze.py --available
    python paper/analyze.py --available --write-joint-figure
    python paper/analyze.py --human-validation
    python paper/analyze.py --bootstrap
    python paper/analyze.py --failure-review-complement

The API-routing labels are behavioral proxies: an API candidate is positive when
the planner actually emits that method in the action list following the JEV
decision.  This measures routing alignment, not semantic ground-truth utility.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from collections import Counter
from copy import deepcopy
from itertools import combinations
from pathlib import Path
from typing import Any, Iterable


REPO_ROOT = Path(__file__).resolve().parents[1]
BENCHMARK_ROOT = (
    REPO_ROOT / "src" / "win-arena-container" / "client" / "evaluation_examples_windows"
)
DEFAULT_RESULT = REPO_ROOT / "results" / "condigui_qwen3.8-27b_2"
DEFAULT_BASELINE = REPO_ROOT / "results" / "condigui_qwen3.8-27b"
COMPARABLE_RUNS = {
    "Agent S3": "agents3_qwen3.8-27b",
    "CoAct-1": "coact_qwen3.8-27b",
    "HiSA": "hisa_qwen3.8-27b",
    "LocalLoop": "localloop_qwen3.8-27b",
    "CondiGUI": "condigui_qwen3.8-27b",
}
SECOND_RUNS = {
    label: f"{directory}_2" for label, directory in COMPARABLE_RUNS.items()
}
SUBSET_ABLATIONS = {
    "w/o additional APIs": "condigui_qwen3.8-27b_wo_additional_api",
    "w/o preservation monitoring": "condigui_qwen3.8-27b_wo_preservation_monitoring",
    "w/o condition-level verification": "condigui_qwen3.8-27b_wo_verification",
}
EXPLICIT_RUN = "condigui_qwen3.8-27b_explicit"
BOOTSTRAP_COMPARISONS = {
    **{label: directory for label, directory in COMPARABLE_RUNS.items() if label != "CondiGUI"},
    "w/o subtask decomposition": "condigui_qwen3.8-27b_wo_subtask",
    "w/o JEV API routing": "condigui_qwen3.8-27b_wo_jev_api",
    "w/o JEV memory filtering": "condigui_qwen3.8-27b_wo_jev_memory",
    "w/o global fact memory": "condigui_qwen3.8-27b_wo_global_facts",
}
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
TASK_ID_RE = re.compile(r"\[Example ID\]:\s*(\S+)")
API_SCORE_RE = re.compile(
    r"\[jev_api_scores\] subgoal=(.*?) threshold=([0-9.]+) scores=(\{[^\n]+\})"
)
API_SELECTED_RE = re.compile(r"\[jev_api\] selected=([^\n]+)")
ACTIONS_RE = re.compile(r'"actions"\s*:\s*\[([\s\S]*?)\]')
STEP_RE = re.compile(r"Step (\d+)/\d+")
MEMORY_RE = re.compile(
    r"\[jev_memory\] selected=A(\d+) start_step=(\d+) p=([^\s]+)"
)


def safe_number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def nested(data: dict[str, Any], *keys: str, default: Any = 0) -> Any:
    current: Any = data
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            return default
        current = current[key]
    return current


def percentile(values: Iterable[float], fraction: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = math.floor((len(ordered) - 1) * fraction)
    return ordered[index]


def mean(values: Iterable[float]) -> float:
    items = list(values)
    return sum(items) / len(items) if items else 0.0


def load_tasks(result_dir: Path) -> dict[str, dict[str, Any]]:
    tasks: dict[str, dict[str, Any]] = {}
    for path in sorted(result_dir.glob("*/*/execution_log.json")):
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
        task_id = str(nested(data, "task_config", "id", default=path.parent.name))
        data["__path"] = str(path)
        tasks[task_id] = data
    if not tasks:
        raise FileNotFoundError(f"No execution_log.json files found under {result_dir}")
    return tasks


def load_summary(result_dir: Path) -> dict[str, Any]:
    path = result_dir / "summary.json"
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as handle:
        return json.load(handle).get("summary", {})


def latest_debug_logs(result_dir: Path) -> dict[str, tuple[Path, str]]:
    """Return the newest debug log for each explicit Example ID."""
    selected: dict[str, tuple[Path, str]] = {}
    for path in sorted((result_dir / "logs").glob("debug-*.log")):
        text = ANSI_RE.sub("", path.read_text(encoding="utf-8", errors="replace"))
        match = TASK_ID_RE.search(text)
        if match:
            selected[match.group(1)] = (path, text)
    return selected


def aggregate_run(
    result_dir: Path, tasks: dict[str, dict[str, Any]], summary: dict[str, Any]
) -> dict[str, Any]:
    stats = [task.get("statistics", {}) for task in tasks.values()]
    scores = [safe_number(item.get("score")) for item in stats]
    steps = [safe_number(item.get("total_steps")) for item in stats]
    execution = [safe_number(item.get("execution_time")) for item in stats]
    planner_seconds = [
        safe_number(nested(item, "latency", "global_planner_seconds")) for item in stats
    ]
    memory_seconds = [
        safe_number(nested(item, "latency", "jev_memory_seconds")) for item in stats
    ]
    api_seconds = [
        safe_number(nested(item, "latency", "jev_api_seconds")) for item in stats
    ]
    jev_seconds = [a + b for a, b in zip(memory_seconds, api_seconds)]

    score_counts = Counter(scores)
    total_execution = sum(execution)
    total_planner_seconds = sum(planner_seconds)
    total_jev_seconds = sum(jev_seconds)
    planner_prompt = sum(
        safe_number(nested(item, "model_usage", "global_planner", "prompt_tokens"))
        for item in stats
    )
    planner_completion = sum(
        safe_number(nested(item, "model_usage", "global_planner", "completion_tokens"))
        for item in stats
    )
    jev_prompt = sum(
        safe_number(nested(item, "model_usage", "jev", "prompt_tokens"))
        for item in stats
    )
    jev_requests = sum(
        safe_number(nested(item, "model_usage", "jev", "request_count"))
        for item in stats
    )

    return {
        "path": str(result_dir),
        "tasks": len(tasks),
        "task_outcome_percent": safe_number(summary.get("task_outcome"), mean(scores) * 100),
        "success_rate_percent": safe_number(summary.get("success_rate"), mean(scores) * 100),
        "access_requirement_percent": safe_number(summary.get("access_requirement")),
        "mean_execution_score": mean(scores),
        "full_successes": sum(score == 1.0 for score in scores),
        "zero_scores": sum(score == 0.0 for score in scores),
        "score_distribution": [
            {"score": score, "count": score_counts[score]} for score in sorted(score_counts)
        ],
        "steps": int(sum(steps)),
        "mean_steps": mean(steps),
        "cua_steps": int(sum(safe_number(item.get("cua_steps")) for item in stats)),
        "api_steps": int(sum(safe_number(item.get("api_steps")) for item in stats)),
        "code_steps": int(sum(safe_number(item.get("coding_steps")) for item in stats)),
        "execution_seconds": total_execution,
        "mean_execution_seconds": mean(execution),
        "prompt_tokens": int(sum(safe_number(item.get("prompt_tokens")) for item in stats)),
        "completion_tokens": int(sum(safe_number(item.get("completion_tokens")) for item in stats)),
        "planner_prompt_tokens": int(planner_prompt),
        "planner_completion_tokens": int(planner_completion),
        "planner_total_tokens": int(planner_prompt + planner_completion),
        "jev_prompt_tokens": int(jev_prompt),
        "jev_requests": int(jev_requests),
        "planner_seconds": total_planner_seconds,
        "jev_memory_seconds": sum(memory_seconds),
        "jev_api_seconds": sum(api_seconds),
        "jev_total_seconds": total_jev_seconds,
        "jev_mean_seconds_per_task": mean(jev_seconds),
        "jev_p50_seconds_per_task": percentile(jev_seconds, 0.50),
        "jev_p90_seconds_per_task": percentile(jev_seconds, 0.90),
        "jev_p95_seconds_per_task": percentile(jev_seconds, 0.95),
        "jev_max_seconds_per_task": max(jev_seconds, default=0.0),
        "jev_mean_seconds_per_request": (
            total_jev_seconds / jev_requests if jev_requests else 0.0
        ),
        "jev_share_execution_percent": (
            total_jev_seconds / total_execution * 100 if total_execution else 0.0
        ),
        "jev_share_planner_percent": (
            total_jev_seconds / total_planner_seconds * 100
            if total_planner_seconds
            else 0.0
        ),
    }


def auroc(score_labels: list[tuple[float, bool]]) -> float | None:
    """Compute AUROC with average ranks for tied scores."""
    positives = sum(label for _, label in score_labels)
    negatives = len(score_labels) - positives
    if not positives or not negatives:
        return None
    ordered = sorted(score_labels, key=lambda item: item[0])
    positive_rank_sum = 0.0
    index = 0
    while index < len(ordered):
        end = index + 1
        while end < len(ordered) and ordered[end][0] == ordered[index][0]:
            end += 1
        average_rank = ((index + 1) + end) / 2
        positive_rank_sum += average_rank * sum(label for _, label in ordered[index:end])
        index = end
    return (
        positive_rank_sum - positives * (positives + 1) / 2
    ) / (positives * negatives)


def classification_metrics(
    score_labels: list[tuple[float, bool]], threshold: float
) -> dict[str, Any]:
    tp = sum(score >= threshold and label for score, label in score_labels)
    fp = sum(score >= threshold and not label for score, label in score_labels)
    fn = sum(score < threshold and label for score, label in score_labels)
    tn = sum(score < threshold and not label for score, label in score_labels)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    specificity = tn / (tn + fp) if tn + fp else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "threshold": threshold,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": precision,
        "recall": recall,
        "specificity": specificity,
        "balanced_accuracy": (recall + specificity) / 2,
        "f1": f1,
        "selected": tp + fp,
        "selection_rate": (tp + fp) / len(score_labels) if score_labels else 0.0,
    }


def parse_jev_logs(
    result_dir: Path,
    task_ids: set[str],
    requested_thresholds: list[float],
) -> dict[str, Any]:
    logs = latest_debug_logs(result_dir)
    api_events: list[dict[str, Any]] = []
    memory_events: list[dict[str, Any]] = []
    fallbacks = Counter()
    observed_thresholds = Counter()

    for task_id, (_, text) in logs.items():
        if task_id not in task_ids:
            continue
        fallbacks["api"] += text.count("[jev_fallback] api")
        fallbacks["memory"] += text.count("[jev_fallback] memory")
        matches = list(API_SCORE_RE.finditer(text))
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            segment = text[match.end() : end]
            scores = json.loads(match.group(3))
            threshold = float(match.group(2))
            observed_thresholds[threshold] += 1
            selected_match = API_SELECTED_RE.search(segment)
            selected_text = selected_match.group(1).strip() if selected_match else "NONE"
            selected = [] if selected_text == "NONE" else selected_text.split(",")
            action_arrays = ACTIONS_RE.findall(segment)
            immediate_actions = action_arrays[0] if action_arrays else ""
            used = [
                name
                for name in scores
                if re.search(re.escape(name) + r"\s*\(", immediate_actions)
            ]
            api_events.append(
                {
                    "task": task_id,
                    "subgoal": match.group(1),
                    "threshold": threshold,
                    "scores": scores,
                    "selected": selected,
                    "used": used,
                }
            )

        current_step: int | None = None
        for line in text.splitlines():
            step_match = STEP_RE.search(line)
            if step_match:
                current_step = int(step_match.group(1))
            memory_match = MEMORY_RE.search(line)
            if memory_match:
                start_step = int(memory_match.group(2))
                memory_events.append(
                    {
                        "task": task_id,
                        "decision_step": current_step,
                        "anchor": int(memory_match.group(1)),
                        "start_step": start_step,
                        "omitted_prior_steps": max(0, start_step - 1),
                        "confidence": float(memory_match.group(3)),
                    }
                )

    score_labels = [
        (float(score), name in event["used"])
        for event in api_events
        for name, score in event["scores"].items()
    ]
    thresholds = sorted(set(requested_thresholds) | set(observed_thresholds))
    threshold_metrics = [classification_metrics(score_labels, value) for value in thresholds]
    grid = [classification_metrics(score_labels, value / 100) for value in range(1, 100)]
    actual_selected = sum(len(event["selected"]) for event in api_events)
    actual_used = sum(len(event["used"]) for event in api_events)
    actual_tp = sum(
        len(set(event["selected"]) & set(event["used"])) for event in api_events
    )
    false_negatives = [
        {
            "task": event["task"],
            "subgoal": event["subgoal"],
            "method": method,
            "score": event["scores"][method],
        }
        for event in api_events
        for method in sorted(set(event["used"]) - set(event["selected"]))
    ]
    memory_confidences = [event["confidence"] for event in memory_events]
    omitted_steps = [event["omitted_prior_steps"] for event in memory_events]

    return {
        "matched_debug_logs": len(set(logs) & task_ids),
        "api_events": len(api_events),
        "candidate_instances": len(score_labels),
        "actual_selected_instances": actual_selected,
        "actual_selection_rate": actual_selected / len(score_labels) if score_labels else 0.0,
        "none_events": sum(not event["selected"] for event in api_events),
        "multi_select_events": sum(len(event["selected"]) > 1 for event in api_events),
        "planner_api_uses": actual_used,
        "actual_tp": actual_tp,
        "actual_fp": actual_selected - actual_tp,
        "actual_fn": actual_used - actual_tp,
        "auroc": auroc(score_labels),
        "observed_thresholds": dict(sorted(observed_thresholds.items())),
        "threshold_metrics": threshold_metrics,
        "best_f1_on_0.01_grid": max(grid, key=lambda item: item["f1"]) if grid else {},
        "best_balanced_accuracy_on_0.01_grid": (
            max(grid, key=lambda item: item["balanced_accuracy"]) if grid else {}
        ),
        "false_negatives": false_negatives,
        "api_fallbacks": fallbacks["api"],
        "memory_events": len(memory_events),
        "memory_mean_confidence": mean(memory_confidences),
        "memory_median_confidence": percentile(memory_confidences, 0.50),
        "memory_mean_omitted_prior_steps": mean(omitted_steps),
        "memory_total_omitted_prior_steps": int(sum(omitted_steps)),
        "memory_fallbacks": fallbacks["memory"],
    }


def exact_mcnemar_p(improved: int, regressed: int) -> float:
    discordant = improved + regressed
    if not discordant:
        return 1.0
    tail = min(improved, regressed)
    probability = sum(math.comb(discordant, value) for value in range(tail + 1))
    return min(1.0, 2 * probability / (2**discordant))


def compare_runs(
    baseline_tasks: dict[str, dict[str, Any]], current_tasks: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    shared = sorted(set(baseline_tasks) & set(current_tasks))
    rows = []
    for task_id in shared:
        old_stats = baseline_tasks[task_id].get("statistics", {})
        new_stats = current_tasks[task_id].get("statistics", {})
        old_score = safe_number(old_stats.get("score"))
        new_score = safe_number(new_stats.get("score"))
        rows.append(
            {
                "task": task_id,
                "baseline_score": old_score,
                "current_score": new_score,
                "delta": new_score - old_score,
                "baseline_steps": int(safe_number(old_stats.get("total_steps"))),
                "current_steps": int(safe_number(new_stats.get("total_steps"))),
            }
        )
    improved = [row for row in rows if row["delta"] > 0]
    regressed = [row for row in rows if row["delta"] < 0]
    pass_gains = sum(
        row["baseline_score"] != 1.0 and row["current_score"] == 1.0 for row in rows
    )
    pass_losses = sum(
        row["baseline_score"] == 1.0 and row["current_score"] != 1.0 for row in rows
    )
    return {
        "shared_tasks": len(shared),
        "mean_score_delta": mean(row["delta"] for row in rows),
        "improved_count": len(improved),
        "regressed_count": len(regressed),
        "unchanged_count": len(rows) - len(improved) - len(regressed),
        "pass_gains": pass_gains,
        "pass_losses": pass_losses,
        "mcnemar_exact_p": exact_mcnemar_p(pass_gains, pass_losses),
        "improved": improved,
        "regressed": regressed,
    }


def percentage_delta(current: float, baseline: float) -> float:
    return (current / baseline - 1) * 100 if baseline else 0.0


def print_run(title: str, run: dict[str, Any], jev: dict[str, Any]) -> None:
    print(f"\n{title}")
    print("=" * len(title))
    print(f"Directory: {run['path']}")
    print(
        f"Tasks: {run['tasks']} | task outcome: {run['task_outcome_percent']:.2f}% | "
        f"success: {run['success_rate_percent']:.2f}% | full/zero: "
        f"{run['full_successes']}/{run['zero_scores']}"
    )
    print(
        f"Steps: {run['steps']} ({run['mean_steps']:.2f}/task) | "
        f"API steps: {run['api_steps']} | execution: {run['execution_seconds']:.2f}s"
    )
    print(
        f"Planner tokens: {run['planner_total_tokens']:,} "
        f"({run['planner_prompt_tokens']:,} prompt + "
        f"{run['planner_completion_tokens']:,} completion)"
    )
    print(
        f"JEV: {run['jev_requests']} requests, {run['jev_prompt_tokens']:,} prompt tokens, "
        f"{run['jev_total_seconds']:.2f}s total ({run['jev_api_seconds']:.2f}s API + "
        f"{run['jev_memory_seconds']:.2f}s memory)"
    )
    print(
        f"JEV latency/task: mean={run['jev_mean_seconds_per_task']:.2f}s, "
        f"p50={run['jev_p50_seconds_per_task']:.2f}s, "
        f"p90={run['jev_p90_seconds_per_task']:.2f}s, "
        f"p95={run['jev_p95_seconds_per_task']:.2f}s, "
        f"max={run['jev_max_seconds_per_task']:.2f}s"
    )
    print(
        f"JEV share: {run['jev_share_execution_percent']:.3f}% of execution time; "
        f"{run['jev_share_planner_percent']:.3f}% of planner time; "
        f"{run['jev_mean_seconds_per_request']:.3f}s/request"
    )

    print("\nJEV API routing")
    print(
        f"Matched logs/events: {jev['matched_debug_logs']}/{jev['api_events']} | "
        f"candidate instances: {jev['candidate_instances']:,} | "
        f"selected: {jev['actual_selected_instances']:,} "
        f"({jev['actual_selection_rate'] * 100:.2f}%)"
    )
    print(
        f"Planner API uses: {jev['planner_api_uses']} | TP/FP/FN: "
        f"{jev['actual_tp']}/{jev['actual_fp']}/{jev['actual_fn']} | "
        f"AUROC: {jev['auroc']:.4f}" if jev["auroc"] is not None else "AUROC: n/a"
    )
    for metrics in jev["threshold_metrics"]:
        print(
            f"  threshold={metrics['threshold']:.2f}: "
            f"precision={metrics['precision'] * 100:.2f}%, "
            f"recall={metrics['recall'] * 100:.2f}%, "
            f"balanced_acc={metrics['balanced_accuracy'] * 100:.2f}%, "
            f"selected={metrics['selected']} ({metrics['selection_rate'] * 100:.2f}%)"
        )
    best = jev["best_balanced_accuracy_on_0.01_grid"]
    if best:
        print(
            f"  best balanced-accuracy threshold on 0.01 grid: {best['threshold']:.2f} "
            f"(recall={best['recall'] * 100:.2f}%, "
            f"balanced_acc={best['balanced_accuracy'] * 100:.2f}%)"
        )
    print(
        f"Memory JEV: {jev['memory_events']} decisions, "
        f"mean confidence={jev['memory_mean_confidence']:.3f}, "
        f"mean omitted prior steps={jev['memory_mean_omitted_prior_steps']:.2f}, "
        f"fallbacks={jev['memory_fallbacks']}"
    )
    if jev["false_negatives"]:
        print("False negatives:")
        for item in jev["false_negatives"]:
            print(
                f"  {item['task']}: {item['method']} score={item['score']:.4f} "
                f"subgoal={item['subgoal']}"
            )


def print_comparison(
    baseline: dict[str, Any], current: dict[str, Any], paired: dict[str, Any]
) -> None:
    print("\nPaired comparison")
    print("=================")
    fields = [
        ("task outcome", "task_outcome_percent", "pp"),
        ("full successes", "full_successes", "count"),
        ("steps", "steps", "relative"),
        ("execution seconds", "execution_seconds", "relative"),
        ("planner prompt tokens", "planner_prompt_tokens", "relative"),
        ("planner completion tokens", "planner_completion_tokens", "relative"),
        ("JEV prompt tokens", "jev_prompt_tokens", "relative"),
        ("JEV requests", "jev_requests", "relative"),
        ("JEV seconds", "jev_total_seconds", "relative"),
    ]
    for label, key, kind in fields:
        old = baseline[key]
        new = current[key]
        if kind == "pp":
            delta = f"{new - old:+.2f} pp"
        elif kind == "count":
            delta = f"{int(new - old):+d}"
        else:
            delta = f"{percentage_delta(new, old):+.2f}%"
        print(f"{label:27s} {old:>12,.2f} -> {new:>12,.2f}  ({delta})")
    print(
        f"Task transitions: improved={paired['improved_count']}, "
        f"regressed={paired['regressed_count']}, unchanged={paired['unchanged_count']}"
    )
    print(
        f"Full-pass transitions: gain={paired['pass_gains']}, loss={paired['pass_losses']}, "
        f"exact McNemar p={paired['mcnemar_exact_p']:.4f}"
    )
    if paired["improved"]:
        print("Improved tasks:")
        for row in paired["improved"]:
            print(
                f"  {row['task']}: {row['baseline_score']:.4f} -> "
                f"{row['current_score']:.4f}; steps "
                f"{row['baseline_steps']} -> {row['current_steps']}"
            )
    if paired["regressed"]:
        print("Regressed tasks:")
        for row in paired["regressed"]:
            print(
                f"  {row['task']}: {row['baseline_score']:.4f} -> "
                f"{row['current_score']:.4f}; steps "
                f"{row['baseline_steps']} -> {row['current_steps']}"
            )


def parse_thresholds(raw: str) -> list[float]:
    values = []
    for item in raw.split(","):
        value = float(item.strip())
        if not 0 <= value <= 1:
            raise argparse.ArgumentTypeError("thresholds must be within [0, 1]")
        values.append(value)
    return values


def resolve_path(raw: str | Path) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else REPO_ROOT / path


def canonical_tasks() -> dict[str, dict[str, Any]]:
    canonical = {}
    for path in (BENCHMARK_ROOT / "examples").glob("*/*.json"):
        task = json.loads(path.read_text(encoding="utf-8"))
        task_id = task["id"]
        if task_id in canonical:
            raise ValueError(f"Duplicate canonical task ID: {task_id}")
        canonical[task_id] = task
    if not canonical:
        raise ValueError("No canonical benchmark tasks")
    return canonical


def benchmark_outcomes(
    comparable: bool = True, run_specs: dict[str, str] | None = None
) -> dict[str, Any]:
    """Evaluate current benchmark tasks, optionally restricted to common task IDs."""
    canonical = canonical_tasks()
    runs = {
        name: {
            task_id: log for task_id, log in load_tasks(REPO_ROOT / "results" / directory).items()
            if task_id in canonical
        }
        for name, directory in (run_specs or COMPARABLE_RUNS).items()
    }
    common = sorted(set.intersection(*(set(tasks) for tasks in runs.values())))
    if not common:
        raise ValueError("Baseline runs have no common current tasks")
    need_ids = {task_id: tuple(task["need_ids"]) for task_id, task in canonical.items()}
    workflows = {task_id: task["category"] for task_id, task in canonical.items()}

    output: dict[str, Any] = {
        "scope": "common" if comparable else "available",
        "common_task_count": len(common),
        "available_tasks": {name: len(tasks) for name, tasks in runs.items()},
        "methods": {},
    }
    all_needs = sorted({need for labels in need_ids.values() for need in labels})
    all_workflows = sorted(set(workflows.values()))
    for name, tasks in runs.items():
        selected = common if comparable else sorted(tasks)
        outcomes = {}
        for task_id in selected:
            log = tasks[task_id]
            ev = log["evaluation"]
            steps = int(log["statistics"]["total_steps"])
            task = int(float(ev["task_outcome"]) == 1.0 and steps <= 50)
            handoff = int(float(ev["access_requirement"]) == 1.0 and steps <= 50)
            full = int(float(ev["success_rate"]) == 1.0 and steps <= 50)
            if full != task * handoff:
                raise ValueError(f"Joint score mismatch: {name}, {task_id}")
            outcomes[task_id] = (task, handoff, full)
        joint = {
            f"T={t},H={h}": sum(outcomes[i][:2] == (t, h) for i in selected)
            for t, h in ((0, 0), (0, 1), (1, 0), (1, 1))
        }
        completed = sum(outcomes[i][0] for i in selected)
        handoff_success = sum(outcomes[i][1] for i in selected)
        full_success = sum(outcomes[i][2] for i in selected)
        n = len(selected)
        needs = {}
        for need in all_needs:
            ids = [i for i in selected if need in need_ids[i]]
            successes = sum(outcomes[i][2] for i in ids)
            group_completed = sum(outcomes[i][0] for i in ids)
            handoff = sum(outcomes[i][1] for i in ids)
            n_group = len(ids)
            needs[need] = {
                "n": n_group, "success": successes,
                "success_rate_percent": 100 * successes / n_group if ids else None,
                "TSR_percent": 100 * group_completed / n_group if ids else None,
                "HSR_percent": 100 * handoff / n_group if ids else None,
                "HG_percent_points": 100 * (group_completed - successes) / n_group if ids else None,
                "CHR_percent": 100 * successes / group_completed if group_completed else None,
                "mean_tokens_k": mean(
                    (float(tasks[i]["statistics"].get("prompt_tokens", 0))
                     + float(tasks[i]["statistics"].get("completion_tokens", 0))) / 1000
                    for i in ids
                ) if ids else None,
                "mean_steps": mean(
                    int(tasks[i]["statistics"]["total_steps"]) for i in ids
                ) if ids else None,
            }
        workflow = {}
        for category in all_workflows:
            ids = [i for i in selected if workflows[i] == category]
            successes = sum(outcomes[i][2] for i in ids)
            workflow[category] = {
                "n": len(ids), "success": successes,
                "success_rate_percent": 100 * successes / len(ids) if ids else None,
            }
        output["methods"][name] = {
            "n": n,
            "joint_counts": joint,
            "task_success_count": completed,
            "handoff_success_count": handoff_success,
            "full_success_count": full_success,
            "TSR_percent": 100 * completed / n,
            "HSR_percent": 100 * handoff_success / n,
            "SR_percent": 100 * full_success / n,
            "HG_percent_points": 100 * (completed - full_success) / n,
            "CHR_percent": 100 * full_success / completed if completed else None,
            "mean_steps": mean(int(tasks[i]["statistics"]["total_steps"]) for i in selected),
            "needs": needs,
            "workflows": workflow,
        }
    return output


def available_run_means() -> dict[str, Any]:
    """Average run-level rates, retaining raw counts in ``run_details``."""
    first = benchmark_outcomes(comparable=False)
    second = benchmark_outcomes(comparable=False, run_specs=SECOND_RUNS)
    first["scope"] = "available run means"
    first["run_details"] = {}
    for name, row in first["methods"].items():
        other = second["methods"].get(name)
        first["run_details"][name] = [deepcopy(row)] + ([deepcopy(other)] if other else [])
        runs = [row, other] if other else [row]
        nrun = len(runs)
        row["run_count"] = nrun
        row["run_sizes"] = [item["n"] for item in runs]
        row["joint_percent"] = {
            key: sum(100 * item["joint_counts"][key] / item["n"] for item in runs) / nrun
            for key in row["joint_counts"]
        }
        for metric in ("TSR_percent", "HSR_percent", "SR_percent", "HG_percent_points",
                       "CHR_percent", "mean_steps"):
            values = [item[metric] for item in runs if item[metric] is not None]
            row[metric] = sum(values) / len(values) if values else None
        for breakdown in ("needs", "workflows"):
            for group, item in row[breakdown].items():
                metrics = ("success_rate_percent",)
                if breakdown == "needs":
                    metrics += ("TSR_percent", "HSR_percent", "HG_percent_points",
                                "CHR_percent", "mean_tokens_k", "mean_steps")
                for metric in metrics:
                    values = [
                        run[breakdown][group][metric] for run in runs
                        if run[breakdown][group][metric] is not None
                    ]
                    item[metric] = sum(values) / len(values) if values else None
                    if metric == "success_rate_percent":
                        item["runs_with_group"] = len(values)
    return first


def paired_bootstrap_sr(
    iterations: int = 20_000, seed: int = 42, backbone: str = "qwen3.8-27b"
) -> dict[str, Any]:
    """Compare means and bootstrap intervals using each run's evaluated tasks.

    Resample the union of evaluated task IDs and retain every available outcome
    for each sampled ID across methods and runs. Give available runs equal weight.
    """
    import numpy as np

    reference = "CondiGUI"
    explicit = "CondiGUI (explicit instructions)"
    augmented_baseline = "LocalLoop + Audio/PDF APIs"
    directories = {
        reference: COMPARABLE_RUNS[reference],
        **BOOTSTRAP_COMPARISONS,
        **SUBSET_ABLATIONS,
        explicit: EXPLICIT_RUN,
        augmented_baseline: "localloop_qwen3.8-27b_additional_api",
    }
    standard_backbone = backbone == "qwen3.8-27b"
    if not standard_backbone:
        directories = {
            label: directory.replace("qwen3.8-27b", backbone)
            for label, directory in COMPARABLE_RUNS.items()
        }
    canonical = canonical_tasks()
    score_columns = (
        ("success_rate", 50),
        ("success_rate", 15),
        ("task_outcome", 50),
        ("access_requirement", 50),
    )
    logs = {}
    for label, name in directories.items():
        runs = []
        for suffix in ("", "_2"):
            directory = REPO_ROOT / "results" / (name + suffix)
            try:
                run_logs = load_tasks(directory)
            except FileNotFoundError:
                run_logs = {}
            tasks = {task_id: log for task_id, log in run_logs.items() if task_id in canonical}
            # Some evaluated failures have a result.txt but no execution log.
            for task_id in set(canonical) - set(tasks):
                result_path = directory / canonical[task_id]["user_group"] / task_id / "result.txt"
                if not result_path.is_file():
                    continue
                if float(result_path.read_text()) != 0.0:
                    raise ValueError(f"Missing execution log for {label}, {task_id}")
                tasks[task_id] = {
                    "statistics": {"total_steps": 0},
                    "evaluation": {key: 0.0 for key, _ in score_columns},
                    "__path": str(result_path.with_name("execution_log.json")),
                }
            if tasks:
                runs.append(tasks)
        if not runs:
            raise ValueError(f"No evaluated tasks for {label}")
        logs[label] = runs

    def path_order(task_id: str) -> tuple[str, str]:
        return (canonical[task_id]["user_group"], task_id)

    task_ids = sorted(
        {task_id for runs in logs.values() for tasks in runs for task_id in tasks},
        key=path_order,
    )
    rng = np.random.default_rng(seed)
    sampled = rng.integers(0, len(task_ids), size=(iterations, len(task_ids)))
    full_index = {task_id: index for index, task_id in enumerate(task_ids)}

    def scores(tasks: dict[str, dict[str, Any]], ids: list[str]) -> np.ndarray:
        rows = []
        for task_id in ids:
            log = tasks[task_id]
            steps = int(log["statistics"].get("total_steps", 0))
            if Path(log["__path"]).with_name("err_reason.txt").exists():
                rows.append([0.0] * len(score_columns))
                continue
            rows.append([
                100 * float(log["evaluation"][key]) * (steps <= budget)
                for key, budget in score_columns
            ])
        return np.asarray(rows, dtype=float)

    def resampled_means(values: np.ndarray, ids: list[str]) -> np.ndarray:
        if ids == task_ids:
            return values[sampled].mean(axis=1)
        indices = np.asarray([full_index[task_id] for task_id in ids])
        full = np.zeros((len(task_ids), values.shape[1]))
        full[indices] = values
        available = np.zeros(len(task_ids), dtype=bool)
        available[indices] = True
        counts = available[sampled].sum(axis=1)[:, None]
        totals = full[sampled].sum(axis=1)
        return np.divide(
            totals, counts, out=np.full_like(totals, np.nan), where=counts > 0
        )

    means = {}
    boot = {}
    for label, runs in logs.items():
        run_means = []
        run_boot = []
        for tasks in runs:
            ids = sorted(tasks, key=path_order)
            values = scores(tasks, ids)
            run_means.append(values.mean(axis=0))
            run_boot.append(resampled_means(values, ids))
        means[label] = np.mean(run_means, axis=0)
        boot[label] = np.mean(run_boot, axis=0)

    def sr_comparison(method: str, baseline: str) -> dict[str, Any]:
        estimate = means[method] - means[baseline]
        bounds = np.nanquantile(boot[method] - boot[baseline], (0.025, 0.975), axis=0)
        return {
            budget: {
                "gain_pp": float(estimate[index]),
                "ci_95_pp": bounds[:, index].tolist(),
            }
            for index, budget in enumerate(("50_step", "15_step"))
        }

    result: dict[str, Any] = {"iterations": iterations, "seed": seed, "comparisons": {}}
    for label in directories:
        if label in (reference, augmented_baseline):
            continue
        result["comparisons"][label] = sr_comparison(reference, label)
    if not standard_backbone:
        return result
    result["matched_tool_comparisons"] = {
        "with additional APIs": sr_comparison(reference, augmented_baseline),
        "without additional APIs": sr_comparison("w/o additional APIs", "LocalLoop"),
    }
    instruction_bounds = np.nanquantile(boot[explicit] - boot[reference], (0.025, 0.975), axis=0)
    result["instruction_comparison"] = {
        metric: {
            "standard_percent": float(means[reference][index]),
            "explicit_percent": float(means[explicit][index]),
            "gain_pp": float(means[explicit][index] - means[reference][index]),
            "ci_95_pp": instruction_bounds[:, index].tolist(),
        }
        for index, metric in ((0, "SR"), (2, "TSR"), (3, "HSR"))
    }
    return result


def print_benchmark_outcomes(data: dict[str, Any]) -> None:
    print(f"Scope: {data['scope']}")
    if data["scope"] == "available run means":
        print("Run-level means across both runs. Missing groups use available runs.")
    print("\nJoint outcome rates and handoff metrics (%, 50-step budget):")
    print("Method       00    01    10    11    TSR   HSR   SR    HG    CHR")
    for name, row in data["methods"].items():
        joint = row.get("joint_percent") or {
            key: 100 * count / row["n"] for key, count in row["joint_counts"].items()
        }
        print(
            f"{name:12s} "
            f"{joint['T=0,H=0']:4.1f}  {joint['T=0,H=1']:4.1f}  "
            f"{joint['T=1,H=0']:4.1f}  {joint['T=1,H=1']:4.1f}  "
            f"{row['TSR_percent']:4.1f}  {row['HSR_percent']:4.1f}  "
            f"{row['SR_percent']:4.1f}  {row['HG_percent_points']:4.1f}  "
            f"{row['CHR_percent']:5.1f}"
        )
    for breakdown in ("needs", "workflows"):
        print(f"\n{breakdown.capitalize()} (SR %):")
        print("Group    " + "  ".join(f"{name:>10s}" for name in data["methods"]))
        first = next(iter(data["methods"].values()))[breakdown]
        for group in first:
            cells = []
            for row in data["methods"].values():
                item = row[breakdown][group]
                rate = item["success_rate_percent"]
                cells.append(f"{rate:.1f}" if rate is not None else "--")
            print(f"{group:8s} " + "  ".join(f"{cell:>10s}" for cell in cells))


FAILURE_FACTORS = ("COVER", "ACQUIRE", "DELIVER", "PRESERVE", "VERIFY")
VALIDATION_LABELS = (*FAILURE_FACTORS, "OTHER", "ANY")
ANNOTATION_FIELDS = ("id", "labels", "note")
LabelSet = frozenset[str]


def _csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def annotation_manifest(directory: Path) -> dict[str, dict[str, str]]:
    """Index the full evaluation sample by stable trajectory ID."""
    rows = _csv_rows(directory / "delivery_failure_manifest.csv")
    manifest = {row["id"]: row for row in rows}
    runs = {(row["task_id"], row["method"], row["run"]) for row in rows}
    if not rows or "" in manifest or len(manifest) != len(rows) or len(runs) != len(rows):
        raise ValueError("Empty manifest, missing ID, or duplicate trajectory")
    for key, row in manifest.items():
        if row["T"] not in ("0", "1") or row["H"] not in ("0", "1") or (
            row["F"] != str(int(row["T"]) * int(row["H"]))
        ):
            raise ValueError(f"Invalid manifest outcomes for {key}")
    return manifest


def failure_review_complement(iterations: int = 20_000, seed: int = 42) -> dict[str, Any]:
    """Evaluate the common first-run tasks outside the failure-analysis sample."""
    import numpy as np

    canonical = canonical_tasks()
    reviewed = {row["task_id"] for row in annotation_manifest(Path(__file__).parent).values()}
    if not reviewed <= set(canonical):
        raise ValueError("Failure-review manifest contains noncanonical task IDs")
    complement = set(canonical) - reviewed
    if not complement:
        raise ValueError("No tasks outside the failure-review sample")

    runs = {
        label: {
            task_id: log for task_id, log in
            load_tasks(REPO_ROOT / "results" / directory).items()
            if task_id in complement
        }
        for label, directory in COMPARABLE_RUNS.items()
    }
    task_ids = sorted(
        set.intersection(*(set(tasks) for tasks in runs.values())),
        key=lambda task_id: (canonical[task_id]["user_group"], task_id),
    )
    if not task_ids:
        raise ValueError("No common first-run tasks outside the failure-review sample")
    sampled = np.random.default_rng(seed).integers(
        0, len(task_ids), size=(iterations, len(task_ids))
    )

    metrics = ("SR", "TSR", "HSR")
    score_keys = ("success_rate", "task_outcome", "access_requirement")
    scores = {}
    methods = {}
    for label, tasks in runs.items():
        values = np.asarray([
            [
                100 * float(tasks[task_id]["evaluation"][metric])
                * (int(tasks[task_id]["statistics"]["total_steps"]) <= 50)
                * (not Path(tasks[task_id]["__path"]).with_name("err_reason.txt").exists())
                for metric in score_keys
            ]
            for task_id in task_ids
        ])
        scores[label] = values
        methods[label] = {
            "n": len(task_ids),
            **{metric: float(value) for metric, value in zip(metrics, values.mean(axis=0))},
        }

    comparisons = {}
    for label, values in scores.items():
        if label == "CondiGUI":
            continue
        difference = scores["CondiGUI"][:, 0] - values[:, 0]
        comparisons[label] = {
            "gain_pp": float(difference.mean()),
            "ci_95_pp": np.quantile(difference[sampled].mean(axis=1), (0.025, 0.975)).tolist(),
        }

    return {
        "reviewed_tasks": len(reviewed),
        "remaining_tasks": len(complement),
        "evaluated_task_count": len(task_ids),
        "methods": methods,
        "comparisons": comparisons,
    }


def read_ratings(
    path: Path, manifest: dict[str, dict[str, str]]
) -> tuple[dict[str, LabelSet | None], int]:
    """Require exactly one rating per failed trajectory, regardless of row order."""
    ratings: dict[str, LabelSet | None] = {}
    mixed_other = 0
    failures = {key for key, row in manifest.items() if row["F"] == "0"}
    for row in _csv_rows(path):
        key = row["id"]
        if key in ratings or key not in failures:
            raise ValueError(f"{path.name}: duplicate or unexpected failure {key}")
        tags = frozenset(t.strip() for t in row["labels"].split(";") if t.strip())
        if not tags.isdisjoint(FAILURE_FACTORS) and "OTHER" in tags:
            # Preserve the raw annotation but count OTHER only when no named factor applies.
            mixed_other += 1
            tags = tags - {"OTHER"}
        if tags == {"PENDING"}:
            ratings[key] = None
        elif tags == {"OTHER"} or (tags and tags.issubset(FAILURE_FACTORS)):
            ratings[key] = tags
        else:
            raise ValueError(f"{path.name}: invalid labels {row['labels']!r} for {key}")
    missing = failures - ratings.keys()
    if missing:
        raise ValueError(f"{path.name}: missing {len(missing)} failures, including {min(missing)}")
    return ratings, mixed_other


def _positive(tags: LabelSet, label: str) -> bool:
    return not tags.isdisjoint(FAILURE_FACTORS) if label == "ANY" else label in tags


def _agreement_pair(pairs: list[tuple[LabelSet, LabelSet]]) -> dict:
    """The first annotator is the reference for directional precision and recall."""
    n = len(pairs)
    if not n:
        raise ValueError("No jointly rated trajectories")
    metrics = {}
    for label in VALIDATION_LABELS:
        cells = Counter((_positive(a, label), _positive(b, label)) for a, b in pairs)
        tp, tn = cells[True, True], cells[False, False]
        fp, fn = cells[False, True], cells[True, False]
        a_pos, b_pos = tp + fn, tp + fp
        expected = a_pos * b_pos + (n - a_pos) * (n - b_pos)
        metrics[label] = dict(
            tp=tp, tn=tn, fp=fp, fn=fn, agreement=(tp + tn) / n,
            precision=tp / b_pos if b_pos else None,
            recall=tp / a_pos if a_pos else None,
            f1=2 * tp / (a_pos + b_pos) if a_pos + b_pos else None,
            kappa=((tp + tn) * n - expected) / (n * n - expected)
            if expected != n * n else None,
        )
    kappas = [metrics[k]["kappa"] for k in VALIDATION_LABELS[:-1] if metrics[k]["kappa"] is not None]
    return dict(n=n, exact=mean(a == b for a, b in pairs),
                jaccard=mean(len(a & b) / len(a | b) for a, b in pairs),
                macro_kappa=mean(kappas) if kappas else None, labels=metrics)


def human_validation(directory: Path = Path(__file__).resolve().parent) -> dict:
    """Pairwise available cases and three-rater complete cases on failed runs only."""
    manifest = annotation_manifest(directory)
    keys = [k for k, row in manifest.items() if row["F"] == "0"]
    ratings, coverage = {}, {}
    for i in ("1", "2", "3"):
        r, mixed = read_ratings(directory / f"delivery_failure_annotations_{i}.csv", manifest)
        ratings[i] = r
        completed = [v for v in r.values() if v is not None]
        coverage[i] = dict(completed=len(completed), pending=len(keys) - len(completed),
                           mixed_other=mixed, positives={
                               label: sum(_positive(v, label) for v in completed)
                               for label in VALIDATION_LABELS})
    common = [k for k in keys if all(r[k] is not None for r in ratings.values())]
    if not common:
        raise ValueError("No trajectories rated by all three annotators")
    pairwise, matched = {}, {}
    for i, j in combinations(ratings, 2):
        a, b = ratings[i], ratings[j]
        available = [k for k in keys if a[k] is not None and b[k] is not None]
        stats = _agreement_pair([(a[k], b[k]) for k in available])
        stats["by_method"] = {
            m: _agreement_pair([(a[k], b[k]) for k in available if manifest[k]["method"] == m])
            for m in sorted({manifest[k]["method"] for k in available})
        }
        pairwise[f"{i}-{j}"] = stats
        matched[f"{i}-{j}"] = _agreement_pair([(a[k], b[k]) for k in common])

    triples = [tuple(r[k] for r in ratings.values()) for k in common]
    labels = {}
    for label in VALIDATION_LABELS:
        votes = [sum(_positive(tags, label) for tags in triple) for triple in triples]
        # With three raters, a split vote has exactly one agreeing pair out of three.
        unanimous = mean(v in (0, 3) for v in votes)
        observed = (1 + 2 * unanimous) / 3
        p = sum(votes) / (3 * len(votes))
        expected = p ** 2 + (1 - p) ** 2
        positives = {i: sum(_positive(r[k], label) for k in common)
                     for i, r in ratings.items()}
        labels[label] = dict(positives=positives, unanimous=unanimous, agreement=observed,
                             fleiss_kappa=(observed - expected) / (1 - expected)
                             if expected < 1 else None)
    three = dict(n=len(common), exact=mean(a == b == c for a, b, c in triples),
                 mean_pairwise_jaccard=mean(v["jaccard"] for v in matched.values()),
                 labels=labels)
    return dict(failures=len(keys), coverage=coverage, pairwise=pairwise,
                common_pairs=matched, three_raters=three)


def print_human_validation(data: dict) -> None:
    def fmt(value, percent=True):
        if value is None:
            return "NA"
        return f"{100 * value:.1f}" if percent else f"{value:.3f}"

    print(f"Failed trajectories: {data['failures']} (PENDING excluded from agreement)")
    print("Rater", "Done", "Pending", "Mixed_OTHER", *VALIDATION_LABELS, sep="\t")
    for name, r in data["coverage"].items():
        print(name, r["completed"], r["pending"], r["mixed_other"], *r["positives"].values(), sep="\t")
    for subset in ("pairwise", "common_pairs"):
        print(f"\n{subset} (%)")
        print("Pair\tN\tExact\tJaccard\tANY_AGR\tANY_F1\tANY_K\tMacro_K")
        for name, s in data[subset].items():
            v = s["labels"]["ANY"]
            print(name, s["n"], fmt(s["exact"]), fmt(s["jaccard"]), fmt(v["agreement"]),
                  fmt(v["f1"]), fmt(v["kappa"], False), fmt(s["macro_kappa"], False), sep="\t")
    print("\nPairwise metrics (%, first rater as reference, K = Cohen's kappa)")
    print("Pair\tLabel\tAgreement\tP\tR\tF1\tK")
    for name, s in data["pairwise"].items():
        for label, v in s["labels"].items():
            print(name, label, fmt(v["agreement"]), fmt(v["precision"]), fmt(v["recall"]),
                  fmt(v["f1"]), fmt(v["kappa"], False), sep="\t")
    s = data["three_raters"]
    print(f"\nAll three: n={s['n']}, exact={fmt(s['exact'])}%, "
          f"mean pairwise Jaccard={fmt(s['mean_pairwise_jaccard'])}%")
    print("Label\tN1\tN2\tN3\tUnanimous%\tMean pair agreement%\tFleiss K")
    for label, v in s["labels"].items():
        print(label, *v["positives"].values(), fmt(v["unanimous"]), fmt(v["agreement"]), fmt(v["fleiss_kappa"], False), sep="\t")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "result_dir",
        nargs="?",
        default=str(DEFAULT_RESULT),
        help="Result directory to analyze (default: latest qwen3.8-27b_2 run)",
    )
    parser.add_argument(
        "--baseline",
        default=str(DEFAULT_BASELINE),
        help="Optional baseline result directory; pass an empty string to disable",
    )
    parser.add_argument(
        "--thresholds",
        type=parse_thresholds,
        default=parse_thresholds("0.08,0.10,0.20,0.30,0.40,0.50,0.60"),
        help="Comma-separated thresholds to report",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON instead of text")
    parser.add_argument(
        "--comparable", action="store_true",
        help="Report baselines and CondiGUI on their common first-run task subset",
    )
    parser.add_argument(
        "--available", action="store_true",
        help="Report available results, averaging completed second runs where present",
    )
    parser.add_argument(
        "--write-joint-figure", action="store_true",
        help="Write the joint outcome figure for the paper (requires --available)",
    )
    parser.add_argument(
        "--bootstrap", action="store_true",
        help="Recompute bootstrap intervals for the paper's method and instruction comparisons",
    )
    parser.add_argument(
        "--backbone", default="qwen3.8-27b",
        choices=("qwen3.8-27b", "qwen3.5-9b", "gemma-4-4b"),
        help="Planning backbone for --bootstrap",
    )
    parser.add_argument("--human-validation", action="store_true",
                        help="Report agreement across the three delivery failure annotations")
    parser.add_argument("--failure-review-complement", action="store_true",
                        help="Evaluate tasks outside the delivery failure review sample")
    args = parser.parse_args()

    if sum((args.comparable, args.available, args.bootstrap, args.human_validation,
            args.failure_review_complement)) > 1:
        parser.error("Choose one analysis mode")
    if args.write_joint_figure and not args.available:
        parser.error("--write-joint-figure requires --available")
    if args.failure_review_complement:
        print(json.dumps(failure_review_complement(), indent=2, allow_nan=False))
        return 0
    if args.human_validation:
        validation = human_validation()
        if args.json:
            print(json.dumps(validation, indent=2, allow_nan=False))
        else:
            print_human_validation(validation)
        return 0
    if args.bootstrap:
        bootstrap = paired_bootstrap_sr(backbone=args.backbone)
        if args.json:
            json.dump(bootstrap, sys.stdout, indent=2, ensure_ascii=False)
            print()
        else:
            print("CondiGUI SR gain (percentage points; 95% task bootstrap CI):")
            for label, comparison in bootstrap["comparisons"].items():
                values = comparison["50_step"]
                low, high = values["ci_95_pp"]
                print(f"{label:28s} {values['gain_pp']:5.1f} [{low:5.1f}, {high:5.1f}]")
            if "matched_tool_comparisons" in bootstrap:
                print("\nMatched-tool SR gains over LocalLoop (percentage points; 95% task bootstrap CI):")
                for label, comparison in bootstrap["matched_tool_comparisons"].items():
                    values = comparison["50_step"]
                    low, high = values["ci_95_pp"]
                    print(f"{label:28s} {values['gain_pp']:5.1f} [{low:5.1f}, {high:5.1f}]")
            if "instruction_comparison" in bootstrap:
                print("\nExplicit minus standard instructions (percentage points; 95% task bootstrap CI):")
            for metric, values in bootstrap.get("instruction_comparison", {}).items():
                low, high = values["ci_95_pp"]
                print(f"{metric:28s} {values['gain_pp']:5.1f} [{low:5.1f}, {high:5.1f}]")
        return 0
    if args.comparable or args.available:
        outcome_data = (
            benchmark_outcomes(comparable=True)
            if args.comparable else available_run_means()
        )
        if args.write_joint_figure:
            from plot import plot_joint_outcomes
            plot_joint_outcomes(outcome_data)
        if args.json:
            json.dump(outcome_data, sys.stdout, indent=2, ensure_ascii=False)
            print()
        else:
            print_benchmark_outcomes(outcome_data)
        return 0

    result_dir = resolve_path(args.result_dir)
    current_tasks = load_tasks(result_dir)
    current_run = aggregate_run(result_dir, current_tasks, load_summary(result_dir))
    current_jev = parse_jev_logs(result_dir, set(current_tasks), args.thresholds)
    output: dict[str, Any] = {"current": current_run, "current_jev": current_jev}

    baseline_run = None
    baseline_jev = None
    paired = None
    if args.baseline:
        baseline_dir = resolve_path(args.baseline)
        baseline_tasks = load_tasks(baseline_dir)
        baseline_run = aggregate_run(
            baseline_dir, baseline_tasks, load_summary(baseline_dir)
        )
        baseline_jev = parse_jev_logs(baseline_dir, set(baseline_tasks), args.thresholds)
        paired = compare_runs(baseline_tasks, current_tasks)
        output.update(
            {
                "baseline": baseline_run,
                "baseline_jev": baseline_jev,
                "paired": paired,
            }
        )

    if args.json:
        json.dump(output, sys.stdout, indent=2, ensure_ascii=False)
        print()
    else:
        if baseline_run is not None and baseline_jev is not None:
            print_run("Baseline run", baseline_run, baseline_jev)
        print_run("Current run", current_run, current_jev)
        if baseline_run is not None and paired is not None:
            print_comparison(baseline_run, current_run, paired)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
