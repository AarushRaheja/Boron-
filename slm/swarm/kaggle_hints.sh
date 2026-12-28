#!/usr/bin/env bash
# Hints from the bigger model for the rules the 9B gets wrong with every seed, then the 9B tries again. Run it while the bigger model is on :8003.
#   bash slm/swarm/kaggle_hints.sh <results folder>
set -uo pipefail
[ -n "${GO:-}" ] || { echo "on hold: the hidden tests accept some wrong code, and this test relies on them. GO=1 runs it anyway"; exit 3; }
cd "$(dirname "$0")/../.."
export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH
unset PYTHONPATH
out=$1 small=Intel/Qwen3.5-9B-int4-AutoRound at=http://localhost:8003
big=$(curl -sf $at/v1/models | python -c "import json, sys; print(json.load(sys.stdin)['data'][0]['id'])") || { echo "no bigger model on :8003"; exit 1; }
echo "hints by $big"; date
python -m slm.swarm.bench.hints ask "$out/cheap-fresh.jsonl" "swarm level=board together=true drafts=3 width=1 repairs=3 tests=none" "$big" $at "$out/hints.jsonl" || exit 1
date; pkill -f 'port 8003'; sleep 30
setsid /tmp/serve 1 8001 $small; date
python -m slm.swarm.bench.hints retry "$out/hints.jsonl" $small http://localhost:8001 "$out/retries.jsonl"; date
