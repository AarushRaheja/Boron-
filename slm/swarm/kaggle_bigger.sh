#!/usr/bin/env bash
# Does a bigger model get the rules right that the 9B gets wrong in every run? Plan given, one agent, the 20 apps whose failures were already read.
# It takes both T4s, so the other servers have to be stopped first. The first model that starts is used.
#   bash slm/swarm/kaggle_bigger.sh <results folder> <model>...
set -uo pipefail
cd "$(dirname "$0")/../.."
out=$1; shift
for model in "$@"; do
  echo "$model"; date
  if setsid /tmp/serve 0,1 8003 "$model" --tensor-parallel-size 2 --max-model-len 12288 --max-num-seqs 16 --limit-mm-per-prompt '{"image":0,"video":0}'; then
    date
    mono="mono width=1 repairs=3 tests=none"
    printf '%s\n' "$mono" | BRIEFS=fresh bash slm/swarm/kaggle_arms.sh 8003 "$model" "$out/bigger.jsonl" 0 1000 2000; date
    printf '%s\n' "$mono think=4096 temp=1.0 top_p=0.95 top_k=20" | BRIEFS=fresh bash slm/swarm/kaggle_arms.sh 8003 "$model" "$out/bigger.jsonl" 0; date
    exit 0
  fi
  pkill -f 'port 8003'; sleep 20
done
exit 1
