#!/usr/bin/env bash
# Every scoring still open, from nothing to saved results, in one committed run (Save & Run All), so no browser has to stay open.
#   1. the planner that uses the rules' own names, once, on 6 unseen apps (kaggle_wild.sh)
#   2. familiar database filters and clean restarts, on the 8 newer and the 20 studied apps (kaggle_cheap.sh)
#   3. a bigger model on the 20 studied apps (kaggle_bigger.sh), then its hints for the 9B (kaggle_hints.sh)
# Each step has a time limit, so the notebook ends and what is done is saved. Files that are in the folder already are gone on with.
#   bash slm/swarm/kaggle_left.sh <results folder>
set -uo pipefail
cd "$(dirname "$0")/../.."
out=$1 small=Intel/Qwen3.5-9B-int4-AutoRound
mkdir -p "$out"
say() { echo "$(date +%H:%M) $*" | tee -a "$out/progress.txt"; }
logs() { for log in /tmp/serve-*.log; do [ -f "$log" ] && tail -n 200 "$log" > "$out/$(basename "$log")"; done; say "end"; }
trap logs EXIT

git log -1 --format='code %H' | tee -a "$out/progress.txt"
[ "$(nvidia-smi -L | wc -l)" -ge 2 ] || { say "STOPPED: this needs the accelerator 'GPU T4 x2'"; exit 1; }
bash slm/swarm/kaggle.sh > "$out/setup.log" 2>&1 || { say "STOPPED: the setup failed"; tail -n 20 "$out/setup.log"; exit 1; }
setsid /tmp/serve 0 8001 $small > "$out/gpu0.log" 2>&1 & a=$!
setsid /tmp/serve 1 8002 $small > "$out/gpu1.log" 2>&1 & b=$!
wait $a && wait $b || { say "STOPPED: the 9B did not start"; exit 1; }
say "two servers with the 9B"

timeout 90m bash slm/swarm/kaggle_wild.sh "$out" 8001 > "$out/wild.log" 2>&1 & a=$!
SETS=new timeout 90m bash slm/swarm/kaggle_cheap.sh "$out" 8002 $small > "$out/cheap-new.log" 2>&1 & b=$!
wait $a; say "unseen apps: $?"; wait $b; say "cheap fixes, 8 newer apps: $?"
mkdir -p "$out"/{one,two}
SETS=fresh timeout 3h bash slm/swarm/kaggle_cheap.sh "$out/one" 8001 $small 0 > "$out/cheap-one.log" 2>&1 & a=$!
SETS=fresh timeout 3h bash slm/swarm/kaggle_cheap.sh "$out/two" 8002 $small 1000 2000 > "$out/cheap-two.log" 2>&1 & b=$!
wait $a; say "cheap fixes, 20 studied apps, seed 0: $?"; wait $b; say "and the other two seeds: $?"
cat "$out"/{one,two}/cheap-fresh.jsonl > "$out/cheap-fresh.jsonl"
pkill -f 'port 800'; sleep 30

timeout 4h bash slm/swarm/kaggle_bigger.sh "$out" RedHatAI/Qwen3.8-27B-INT4 Qwen/Qwen3.5-27B-GPTQ-Int4 stelterlab/Mistral-Small-24B-Instruct-2501-AWQ > "$out/bigger.log" 2>&1; say "bigger model: $?"
timeout 2h bash slm/swarm/kaggle_hints.sh "$out" > "$out/hints.log" 2>&1; say "hints: $?"

export PATH=/tmp/swarm/bin:$PATH; unset PYTHONPATH
for f in wild wild-before cheap-new cheap-fresh bigger; do [ -f "$out/$f.jsonl" ] && { echo "== $f"; python -m slm.swarm report "$out/$f.jsonl" --mean; }; done | tee "$out/summary.txt"
tail -n 5 "$out/hints.log"
