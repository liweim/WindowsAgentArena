#!/bin/bash

set -e

cd "$(dirname "$0")"
LOG_FILE="$(pwd)/nohup_localloop_additional_api.out"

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
    --agent localloop \
    --additional-api \
    --model qwen3.8-27b \
    --thinking_token_budget 2048 \
    --global_planner_model qwen3.8-27b \
    --visual_grounder_model qwen3.8-27b \
    --state_manager_model qwen3.8-27b \
    --max_steps 50 \
    --som-origin oss \
    --a11y-backend uia \
    --clean-results false \
    --num-workers 8 \
    --result-dir /localloop/projects/WindowsAgentArena/results/localloop_qwen3.8-27b_additional_api \
    --json-name evaluation_examples_windows/test_small.json \
    --remove-container true \
    "$@" >"$LOG_FILE" 2>&1 < /dev/null &

runner_pid=$!
echo "Started localloop task run (PID: $runner_pid)"
echo "Logs: tail -f $LOG_FILE"
