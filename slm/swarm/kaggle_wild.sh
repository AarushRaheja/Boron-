#!/usr/bin/env bash
# The one scoring of the planner that uses the rules' own names, on 6 apps in free words that nobody looked at while it was built. The version before it
# (b1e7956) runs on the same apps and seeds, and the plan given shows how much is left to planning. Run it once, with settings frozen.
#   bash slm/swarm/kaggle_wild.sh <results folder> <port>
set -uo pipefail
cd "$(dirname "$0")/../.."
here=$PWD out=$1 port=$2 worker=Intel/Qwen3.5-9B-int4-AutoRound
swarm="swarm level=board together=true drafts=3 width=1 repairs=3 tests=none"
mono="mono width=1 repairs=3 tests=none"
after="plan=model planner=worker"
rm -rf /tmp/planner-before && git clone -q "$here" /tmp/planner-before && git -C /tmp/planner-before checkout -q b1e7956
git log --oneline -1; date
printf '%s\n' "$swarm $after" "$mono $after" "$swarm" "$mono" | BRIEFS=wild bash slm/swarm/kaggle_arms.sh "$port" $worker "$out/wild.jsonl" 0 1000 2000
(cd /tmp/planner-before && printf '%s\n' "$swarm $after" "$mono $after" | BRIEFS=wild bash slm/swarm/kaggle_arms.sh "$port" $worker "$out/wild-before.jsonl" 0 1000 2000)
date
