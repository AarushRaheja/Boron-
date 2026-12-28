#!/usr/bin/env bash
# What limits the code once the plan is right? The same rules with a worker that reasons before it answers, on the 20 apps that were already read
# (tuning, not held out). Needs a server with a longer context: serve 0 8000 <worker> --max-model-len 16384.
#   bash slm/swarm/kaggle_ceiling.sh <results folder> <port> <model> [seed...]
set -uo pipefail
cd "$(dirname "$0")/../.."
out=$1 port=$2 model=$3; shift 3
printf '%s\n' "swarm level=board together=true drafts=1 width=1 repairs=3 tests=none" "mono width=1 repairs=3 tests=none" \
  "mono width=1 repairs=3 tests=none think=6000" "swarm level=board together=true drafts=3 width=1 repairs=3 tests=none think=6000" |
  BRIEFS=fresh bash slm/swarm/kaggle_arms.sh "$port" "$model" "$out/ceiling.jsonl" "${@:-0}"
