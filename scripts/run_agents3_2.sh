#!/bin/bash

set -e

cd "$(dirname "$0")"
LOG_FILE="$(pwd)/nohup_agents3_2.out"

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
    --agent agents3 \
    --model gemma-4-4b \
    --thinking_token_budget 2048 \
    --ground_model uitars-1.5-7b \
    --provider_name docker \
    --headless \
    --screen_width 1280 \
    --screen_height 800 \
    --grounding_width 1280 \
    --grounding_height 800 \
    --max_steps 50 \
    --som-origin oss \
    --a11y-backend uia \
    --clean-results false \
    --num-workers 4 \
    --result-dir /localloop/projects/WindowsAgentArena/results/agents3_gemma-4-4b_2 \
    --json-name evaluation_examples_windows/test_all.json \
    --remove-container true \
    "$@" >"$LOG_FILE" 2>&1 < /dev/null &

runner_pid=$!
echo "Started agents3 task run (PID: $runner_pid)"
echo "Logs: tail -f $LOG_FILE"
