#!/bin/bash

set -e

cd "$(dirname "$0")"
LOG_FILE="$(pwd)/nohup_prompt.out"

nohup setsid env \
    PYTHONUNBUFFERED=1 \
    WINARENA_IMAGE_TAG=latest \
    "LOCALLSTC_HOST_UID=$(id -u)" \
    "LOCALLSTC_HOST_GID=$(id -g)" \
    ./run.sh \
    --mode dev \
    --skip-build true \
    --connect false \
    --start-client true \
    --agent prompt \
    --model qwen3.8-27b \
    --thinking-token-budget 2048 \
    --enable-thinking true \
    --preserve-thinking false \
    --max-tokens 4096 \
    --max-steps 50 \
    --max-trajectory-length 3 \
    --screen-width 1280 \
    --screen-height 800 \
    --a11y-backend uia \
    --clean-results false \
    --num-workers 1 \
    --result-dir /locallstc/projects/WindowsAgentArena/results/prompt_qwen3.8-27b \
    --json-name evaluation_examples_windows/test_small.json \
    --remove-container true \
    "$@" >"$LOG_FILE" 2>&1 < /dev/null &

runner_pid=$!
echo "Started OSWorld PromptAgent run (PID: $runner_pid)"
echo "Logs: tail -f $LOG_FILE"
