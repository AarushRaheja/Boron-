#!/usr/bin/env bash
# What limits the code once the plan is right? The same rules, the plan given, one agent: the model as it runs today, with the sampling its card
# asks for, and reasoning before it answers. On the 20 apps whose failures were already read (diagnosis, not held out).
# Reasoning needs a server with a longer context: serve 0 8002 <model> --max-model-len 16384.
#   bash slm/swarm/kaggle_ceiling.sh <results folder> <port> <model> [seed...]
set -uo pipefail
cd "$(dirname "$0")/../.."
out=$1 port=$2 model=$3; shift 3
mono="mono width=1 repairs=3 tests=none"
printf '%s\n' "$mono" "$mono temp=0.7 top_p=0.8 top_k=20 presence=1.5" "$mono think=6000 temp=1.0 top_p=0.95 top_k=20 presence=1.5" |
  BRIEFS=fresh bash slm/swarm/kaggle_arms.sh "$port" "$model" "$out/ceiling.jsonl" ${@:-0 1000 2000}
