#!/usr/bin/env bash
# The one scoring of planning that reads the brief in code first: on 8 apps nobody looked at while it was built, each told in the usual format
# (new) and in free words (said), and on the 20 apps whose failures it was built from (fresh). Run it once, with settings frozen.
#   bash slm/swarm/kaggle_unseen.sh <results folder>
set -uo pipefail
cd "$(dirname "$0")/../.."
export MANAGER=manager MANAGER_URL=http://localhost:8000
worker=Intel/Qwen3.5-9B-int4-AutoRound
swarm="swarm level=board together=true drafts=3 width=1 repairs=3 tests=none"
mono="mono width=1 repairs=3 tests=none"
before="plan=model manager=trained read=false" after="plan=model planner=worker"
for set in new said; do
  bash slm/swarm/kaggle_plans.sh $set > "$1/plans-$set.txt" 2>&1
  printf '%s\n' "$swarm $before" "$swarm $after" "$mono $after" "$swarm" | BRIEFS=$set bash slm/swarm/kaggle_arms.sh 8001 $worker "$1/$set.jsonl" 0 1000 2000
done
printf '%s\n' "$swarm $before" "$swarm $after" "$mono $after" | BRIEFS=fresh bash slm/swarm/kaggle_arms.sh 8001 $worker "$1/seen.jsonl" 0 1000 2000

export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH
unset PYTHONPATH
for set in new said seen; do
  echo "$set: after against before"; python -m slm.swarm compare "$1/$set.jsonl" "$swarm $after" "$swarm $before"
  echo "$set: swarm against single agent"; python -m slm.swarm compare "$1/$set.jsonl" "$swarm $after" "$mono $after"
done
