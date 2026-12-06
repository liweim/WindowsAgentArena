#!/bin/bash

set -e

cd "$(dirname "$0")"
LOG_FILE="$(pwd)/nohup_locallstc2_explicit.out"

nohup setsid env \
    PYTHONUNBUFFERED=1 \
    WINARENA_IMAGE_TAG=latest \
    PARAKEET_ASR_URL=http://host.docker.internal:18765/v1/audio/transcriptions \
    "DECIDER_URL=${DECIDER_URL:-http://host.docker.internal:18766/v1/systemone}" \
    "LOCALLSTC_HOST_UID=$(id -u)" \
    "LOCALLSTC_HOST_GID=$(id -g)" \
    ./run.sh \
    --mode dev \
    --skip-build true \
    --connect false \
    --start-client true \
    --agent locallstc2 \
    --model qwen3.8-27b \
    --global_planner_model qwen3.8-27b \
    --visual_grounder_model qwen3.8-27b \
    --state_manager_model qwen3.8-27b \
    --thinking_token_budget 2048 \
    --max_steps 50 \
    --som-origin oss \
    --a11y-backend uia \
    --clean-results false \
    --num-workers 8 \
    --explicit \
    --result-dir /locallstc/projects/WindowsAgentArena/results_new/locallstc2_qwen3.8-27b_explicit \
    --json-name evaluation_examples_windows_new/test_all.json \
    --remove-container true \
    "$@" >"$LOG_FILE" 2>&1 < /dev/null &

runner_pid=$!
echo "Started locallstc2 task run (PID: $runner_pid)"
echo "Logs: tail -f $LOG_FILE"
