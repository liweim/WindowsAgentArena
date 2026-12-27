#!/bin/bash

set -e

cd "$(dirname "$0")"
LOG_FILE="$(pwd)/nohup_hisa_2.out"

nohup setsid env \
    PYTHONUNBUFFERED=1 \
    WINARENA_IMAGE_TAG=latest \
    "LOCALLOOP_HOST_UID=$(id -u)" \
    "LOCALLOOP_HOST_GID=$(id -g)" \
    ./run.sh \
    --mode dev \
    --skip-build true \
    --connect false \
    --start-client true \
    --agent hisa \
    --model qwen3.5-9b \
    --thinking_token_budget 2048 \
    --global_planner_model qwen3.5-9b \
    --visual_grounder_model gta1-7b \
    --state_manager_model qwen3.5-9b \
    --wo_pattern \
    --headless \
    --max_steps 50 \
    --bash_timeout 180 \
    --som-origin oss \
    --a11y-backend uia \
    --clean-results false \
    --num-workers 8 \
    --result-dir /localloop/projects/WindowsAgentArena/results/hisa_qwen3.5-9b \
    --json-name evaluation_examples_windows/test_small.json \
    --remove-container true \
    "$@" >"$LOG_FILE" 2>&1 < /dev/null &

runner_pid=$!
echo "Started hisa task run (PID: $runner_pid)"
echo "Logs: tail -f $LOG_FILE"
