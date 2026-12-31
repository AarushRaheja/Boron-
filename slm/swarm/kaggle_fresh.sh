#!/usr/bin/env bash
# The one scoring of the frozen settings on the new held-out apps. OLD is a clone from before the free checks, for the "before" row.
#   bash slm/swarm/kaggle_fresh.sh <results folder> <old clone>
set -uo pipefail
cd "$(dirname "$0")/../.."
export MANAGER=manager MANAGER_URL=http://localhost:8000
worker=Intel/Qwen3.5-9B-int4-AutoRound
grep -E '^mono.*tests=none$' slm/swarm/fresh_arms.txt | BRIEFS=dev,valid,heldout bash slm/swarm/kaggle_arms.sh 8001 $worker "$1/tuning-mono.jsonl" 0 1000
export BRIEFS=fresh
bash slm/swarm/kaggle_arms.sh 8001 $worker "$1/fresh.jsonl" 0 1000 2000 < slm/swarm/fresh_arms.txt
# a plan without any rule asked for 0 tokens and stopped the whole run, there too
sed -i 's/cfg.max_tokens \* len(plan.operations)/cfg.max_tokens * max(1, len(plan.operations))/' "$2/slm/swarm/engine.py"
echo "swarm level=board together=true drafts=3 width=1 repairs=3 plan=model tests=model manager=trained" |
  bash "$2/slm/swarm/kaggle_arms.sh" 8001 $worker "$1/fresh-before.jsonl" 0 1000 2000

export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH
unset PYTHONPATH
swarm="swarm level=board together=true drafts=3 width=1 repairs=3 tests=none"
for given in "" " plan=model manager=trained"; do
  for width in 1 4; do
    echo "swarm against a single agent, width=$width$given"
    python -m slm.swarm compare "$1/fresh.jsonl" "$swarm$given" "mono width=$width repairs=3 tests=none$given"
  done
done
echo "gym"
python -m slm.swarm build slm/swarm/examples/gym.txt --out /tmp/gym --worker $worker --url http://localhost:8001 --manager manager --manager-url $MANAGER_URL --manager-trained
python slm/swarm/examples/try_gym.py /tmp/gym
