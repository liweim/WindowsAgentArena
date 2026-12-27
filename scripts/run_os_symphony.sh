#!/bin/bash
# Foreground launcher: failures propagate to the caller and logs remain visible.
set -euo pipefail
cd "$(dirname "$0")"

# Search shares the existing Windows VM through a private browser profile.
# No Linux VM, search service, token, or cloud API keys are needed in this mode.
exec bash ./run.sh \
    --mode dev \
    --skip-build true \
    --connect false \
    --start-client true \
    --agent os_symphony_fix \
    --model qwen3.8-27b \
    --symphony-grounder-model gta1-7b \
    --symphony-search-mode windows \
    --max-steps 50 \
    --max-tokens 4096 \
    --result-dir /client/results/os_symphony_fix \
    --json-name evaluation_examples_windows/test_one.json \
    --clean-results false \
    --num-workers 1 \
    --remove-container true \
    "$@"
