#!/usr/bin/env bash
# Every scoring still open, one after the other, in the background: the notebook stays free to read results while it runs. Runs that were cut short go on.
# Needs a session where kaggle.sh has already run.
#   setsid nohup bash slm/swarm/kaggle_rest.sh <results folder> <manager adapter> > /dev/null 2>&1 < /dev/null &
set -uo pipefail
cd "$(dirname "$0")/../.."
out=$1 adapter=$2 small=Intel/Qwen3.5-9B-int4-AutoRound
say() { echo "$(date +%H:%M) $*" >> "$out/rest.log"; }
say "$(git log --oneline -1)"
setsid /tmp/serve 0 8000 Qwen/Qwen2.5-Coder-1.5B-Instruct --enable-lora --max-lora-rank 32 --lora-modules "manager=$adapter" > "$out/serve0.log" 2>&1 &
setsid /tmp/serve 1 8001 $small > "$out/serve1.log" 2>&1; say "worker server: $?"
bash slm/swarm/kaggle_unseen.sh "$out" said seen > "$out/unseen.log" 2>&1; say "unseen done"
pkill -f 'port 8000'; sleep 20
setsid /tmp/serve 0 8002 $small > "$out/serve2.log" 2>&1; say "second server: $?"
SETS=new bash slm/swarm/kaggle_cheap.sh "$out" 8002 $small > "$out/cheap-new.log" 2>&1 & new=$!
SETS=fresh bash slm/swarm/kaggle_cheap.sh "$out" 8001 $small > "$out/cheap-fresh.log" 2>&1; say "cheap fresh done"
wait $new; say "cheap new done"
pkill -f 'port 800'; sleep 30
bash slm/swarm/kaggle_bigger.sh "$out" RedHatAI/Qwen3.8-27B-INT4 Qwen/Qwen3.5-27B-GPTQ-Int4 > "$out/bigger.log" 2>&1; say "bigger: $?"
bash slm/swarm/kaggle_hints.sh "$out" > "$out/hints.log" 2>&1; say "hints: $?"
