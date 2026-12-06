#!/bin/bash

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPOSITORY_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
OSWORLD_ROOT="${REPOSITORY_ROOT}/OSWorld"
RUNNER="${OSWORLD_ROOT}/scripts/python/run_multienv_locallstc2.py"
LOG_FILE="${SCRIPT_DIR}/nohup_locallstc2_osworld.out"

cd "${OSWORLD_ROOT}"

nohup setsid env \
    PYTHONUNBUFFERED=1 \
    PARAKEET_ASR_URL=http://host.docker.internal:18765/v1/audio/transcriptions \
    "DECIDER_URL=${DECIDER_URL:-http://host.docker.internal:18766/v1/systemone}" \
    "LOCALLSTC_HOST_UID=$(id -u)" \
    "LOCALLSTC_HOST_GID=$(id -g)" \
    "${PYTHON:-python3}" "${RUNNER}" \
    --provider_name docker \
    --path_to_vm /home/weimingli/projects/ubuntu_osworld/Ubuntu.qcow2 \
    --headless \
    --global_planner_model qwen3.8-27b \
    --visual_grounder_model qwen3.8-27b \
    --state_manager_model qwen3.8-27b \
    --thinking_token_budget 2048 \
    --max_steps 50 \
    --num_envs 1 \
    --result_dir "${REPOSITORY_ROOT}/results/OSWorld/locallstc2_qwen3.8-27b" \
    --test_all_meta_path evaluation_examples/test_more.json \
    --test_config_base_dir evaluation_examples \
    "$@" >"$LOG_FILE" 2>&1 < /dev/null &

runner_pid=$!
echo "Started LocalLSTC2 OSWorld task run (PID: $runner_pid)"
echo "Logs: tail -f $LOG_FILE"
