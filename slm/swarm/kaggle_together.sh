#!/usr/bin/env bash
# Generalists draft the whole project at the same time, the best version of each operation is kept, single workers do what is left.
#   bash slm/swarm/kaggle_together.sh <port> <model> <results file> [seed...]
set -uo pipefail
cd "$(dirname "$0")/../.."
export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH
unset PYTHONPATH
port=$1 model=$2 out=$3; shift 3
arms=()
for s in "${@:-0}"; do
  for a in "width=1 repairs=3" "drafts=2 width=1 repairs=3" "drafts=4 width=1 repairs=3" "drafts=6 width=1 repairs=3" \
           "drafts=3 width=3 repairs=3 agree=2" "drafts=4 width=4 repairs=3 agree=2 judge=true"; do
    arms+=(--arm "swarm level=board together=true $a seed=$s")
  done
done
python -m slm.swarm bench "${arms[@]}" --worker "$model" --url "http://localhost:$port" --briefs "${BRIEFS:-valid}" --parallel 32 --projects 8 --out "$out"
