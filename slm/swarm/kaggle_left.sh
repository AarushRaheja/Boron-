#!/usr/bin/env bash
# Every scoring still open, from nothing to saved results, in one committed run (Save & Run All), so no browser has to stay open.
#   1. a bigger model on the 20 studied apps (kaggle_bigger.sh), then its hints for the 9B on the rules it always gets wrong (kaggle_hints.sh)
#   2. the planner that uses the rules' own names, once, on 6 unseen apps (kaggle_wild.sh)
#   3. familiar database filters and clean restarts, on the 8 newer and the 20 studied apps (kaggle_cheap.sh)
# Parts 2 and 3 only run with "all" as the third argument.
# Each step has a time limit, so the notebook ends and what is done is saved. Files that are in the folder already are gone on with.
#   bash slm/swarm/kaggle_left.sh <results folder> <fresh.jsonl, the saved runs of 27 December> [all]
set -uo pipefail
cd "$(dirname "$0")/../.."
out=$1 old=$2 small=Intel/Qwen3.5-9B-int4-AutoRound
mkdir -p "$out"/{one,two}
say() { echo "$(date +%H:%M) $*" | tee -a "$out/progress.txt"; }
finish() {
  for log in /tmp/serve-*.log; do [ -f "$log" ] && tail -n 200 "$log" > "$out/$(basename "$log")"; done
  cat "$out"/{one,two}/cheap-fresh.jsonl > "$out/cheap-fresh.jsonl" 2>/dev/null
  export PATH=/tmp/swarm/bin:$PATH; unset PYTHONPATH
  for f in bigger strong-fresh wild wild-before cheap-new cheap-fresh; do [ -s "$out/$f.jsonl" ] && { echo "== $f"; python -m slm.swarm report "$out/$f.jsonl" --mean; }; done | tee "$out/summary.txt"
  for f in bigger strong-fresh wild wild-before cheap-new cheap-fresh; do [ -s "$out/$f.jsonl" ] && python -m slm.swarm.bench.table "$out/$f.jsonl"; done > "$out/endpoints.txt"
  python -m slm.swarm.bench.bits $(ls "$out"/bigger.jsonl "$(dirname "$old")"/{strong-fresh,mistral}.jsonl 2>/dev/null) 2>/dev/null
  [ -f "$out/hints.log" ] && tail -n 45 "$out/hints.log"
  say "end"
}

git log -1 --format='code %H' | tee -a "$out/progress.txt"
[ "$(nvidia-smi -L | wc -l)" -ge 2 ] || { say "STOPPED: this needs the accelerator 'GPU T4 x2'"; exit 1; }
[ -s "$old" ] || say "no saved runs at '$old', so there will be no hint test"
bash slm/swarm/kaggle.sh > "$out/setup.log" 2>&1 || { say "STOPPED: the setup failed"; tail -n 20 "$out/setup.log"; exit 1; }
trap finish EXIT
say "set up"

timeout 4h bash slm/swarm/kaggle_bigger.sh "$out" RedHatAI/Qwen3.8-27B-INT4 Qwen/Qwen3.5-27B-GPTQ-Int4 > "$out/bigger.log" 2>&1; say "bigger model: $?"
[ -s "$old" ] && timeout 90m bash slm/swarm/kaggle_hints.sh "$out" "$old" > "$out/hints.log" 2>&1; say "hints: $?"
[ "${3:-}" = all ] || exit 0
pkill -f 'port 800'; sleep 30

setsid /tmp/serve 0 8001 $small > "$out/gpu0.log" 2>&1 & a=$!
setsid /tmp/serve 1 8002 $small > "$out/gpu1.log" 2>&1 & b=$!
wait $a && wait $b || { say "STOPPED: the 9B did not start"; exit 1; }
say "two servers with the 9B"
timeout 80m bash slm/swarm/kaggle_wild.sh "$out" 8001 > "$out/wild.log" 2>&1 & a=$!
SETS=new timeout 80m bash slm/swarm/kaggle_cheap.sh "$out" 8002 $small > "$out/cheap-new.log" 2>&1 & b=$!
wait $a; say "unseen apps: $?"; wait $b; say "cheap fixes, 8 newer apps: $?"
left=$((10 * 3600 - SECONDS))  # Kaggle ends a run after 12 hours, or when the week's GPU hours are used up, and may then keep nothing
SETS=fresh timeout $left bash slm/swarm/kaggle_cheap.sh "$out/one" 8001 $small 0 > "$out/cheap-one.log" 2>&1 & a=$!
SETS=fresh timeout $left bash slm/swarm/kaggle_cheap.sh "$out/two" 8002 $small 1000 2000 > "$out/cheap-two.log" 2>&1 & b=$!
wait $a; say "cheap fixes, 20 studied apps, seed 0: $?"; wait $b; say "and the other two seeds: $?"
