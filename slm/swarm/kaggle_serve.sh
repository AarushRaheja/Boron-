#!/usr/bin/env bash
# Everything a scoring session needs: setup, the trained 1.5B manager on :8000 and the untrained 9B workers on :8001.
#   bash slm/swarm/kaggle_serve.sh <manager adapter>
set -uo pipefail
cd "$(dirname "$0")/../.."
bash slm/swarm/kaggle.sh || exit 1
setsid /tmp/serve 0 8000 Qwen/Qwen2.5-Coder-1.5B-Instruct --enable-lora --max-lora-rank 32 --lora-modules "manager=$1" &
setsid /tmp/serve 1 8001 Intel/Qwen3.5-9B-int4-AutoRound &
wait
