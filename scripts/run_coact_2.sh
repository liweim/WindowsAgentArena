#!/bin/bash

set -e

cd "$(dirname "$0")"
LOG_FILE="$(pwd)/nohup_coact_2.out"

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
    --agent coact \
    --model gemma-4-4b \
    --thinking_token_budget 2048 \
    --orchestrator_model gemma-4-4b \
    --coding_model gemma-4-4b \
    --summarizer_model gemma-4-4b \
    --cua_model uitars-1.5-7b \
    --orchestrator_max_steps 15 \
    --coding_max_steps 20 \
    --cua_max_steps 25 \
    --cut_off_steps 50 \
    --headless \
    --som-origin oss \
    --a11y-backend uia \
    --clean-results false \
    --num-workers 8 \
    --result-dir /localloop/projects/WindowsAgentArena/results/coact_gemma-4-4b_2 \
    --json-name evaluation_examples_windows/test_all.json \
    --remove-container true \
    "$@" >"$LOG_FILE" 2>&1 < /dev/null &

runner_pid=$!
echo "Started coact task run (PID: $runner_pid)"
echo "Logs: tail -f $LOG_FILE"
