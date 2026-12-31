#!/usr/bin/env bash
# Any arms, one per line on standard input, for one served model. Every arm runs once for each seed.
# MANAGER and MANAGER_URL name the model for arms with plan=model or tests=model, BRIEFS the briefs.
#   bash slm/swarm/kaggle_arms.sh <port> <model> <results file> [seed...] < arms.txt
set -uo pipefail
cd "$(dirname "$0")/../.."
export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH
unset PYTHONPATH
port=$1 model=$2 out=$3; shift 3
for at in "http://localhost:$port" "${MANAGER_URL:-http://localhost:$port}"; do until curl -sf "$at/health" >/dev/null; do sleep 5; done; done
mapfile -t lines
arms=()
for s in "${@:-0}"; do for a in "${lines[@]}"; do [ -n "$a" ] && arms+=(--arm "$a seed=$s"); done; done
python -m slm.swarm bench "${arms[@]}" --worker "$model" --manager "${MANAGER:-$model}" --manager-url "${MANAGER_URL:-http://localhost:$port}" --url "http://localhost:$port" --briefs "${BRIEFS:-valid}" --parallel 32 --projects 8 --out "$out"
