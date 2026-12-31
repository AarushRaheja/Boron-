#!/usr/bin/env bash
# Hints from the bigger model for the rules the 9B gets wrong with every seed, then the 9B tries again. Run it while the bigger model is on :8003.
#   bash slm/swarm/kaggle_hints.sh <results folder> [runs of the 9B with the plan given]
set -uo pipefail
cd "$(dirname "$0")/../.."
export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH
unset PYTHONPATH
out=$1 small=Intel/Qwen3.5-9B-int4-AutoRound at=http://localhost:8003
big=$(curl -sf $at/v1/models | python -c "import json, sys; print(json.load(sys.stdin)['data'][0]['id'])") || { echo "no bigger model on :8003"; exit 1; }
echo "hints by $big"; date
python -m slm.swarm regrade "${2:-$out/cheap-fresh.jsonl}" "$out/strong-fresh.jsonl" || exit 1  # with the second hidden tests
python -m slm.swarm.bench.hints ask "$out/strong-fresh.jsonl" "swarm level=board together=true drafts=3 width=1 repairs=3 tests=none" "$big" $at "$out/hints.jsonl" || exit 1
date; pkill -f 'port 8003'; sleep 30
setsid /tmp/serve 1 8001 $small; date
python -m slm.swarm.bench.hints retry "$out/hints.jsonl" $small http://localhost:8001 "$out/retries.jsonl"; date
