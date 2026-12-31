#!/usr/bin/env bash
# gpt-oss-20B from the brief alone on the 20 studied apps, on one T4, with the 9B under the same settings on the other. From nothing to saved results in one
# committed run. gpt-oss runs in Ollama because vLLM needs a newer GPU for it. It always reasons, here as little as it can.
#   bash slm/swarm/kaggle_oss.sh <results folder>
set -uo pipefail
cd "$(dirname "$0")/../.."
out=$1 small=Intel/Qwen3.5-9B-int4-AutoRound big=gpt-oss:20b at=http://localhost:11500
mkdir -p "$out"
say() { echo "$(date +%H:%M) $*" | tee -a "$out/progress.txt"; }
finish() {
  for log in /tmp/serve-*.log /tmp/ollama.log; do [ -f "$log" ] && tail -n 200 "$log" > "$out/$(basename "$log")"; done
  for f in oss nine; do [ -s "$out/$f.jsonl" ] && { echo "== $f"; python -m slm.swarm report "$out/$f.jsonl"; }; done 2>/dev/null | tee "$out/summary.txt"
  python -m slm.swarm.bench.bits $(ls "$out"/{oss,nine}.jsonl 2>/dev/null) 2>/dev/null
  say "end"
}

git log -1 --format='code %H' | tee -a "$out/progress.txt"
[ "$(nvidia-smi -L | wc -l)" -ge 2 ] || { say "STOPPED: this needs the accelerator 'GPU T4 x2'"; exit 1; }
{ bash slm/swarm/kaggle.sh && apt-get install -y -qq zstd pciutils && curl -fsSL https://ollama.com/install.sh | sh; } > "$out/setup.log" 2>&1 ||
  { say "STOPPED: the setup failed"; tail -n 20 "$out/setup.log"; exit 1; }
export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH; unset PYTHONPATH
trap finish EXIT
CUDA_VISIBLE_DEVICES=0 OLLAMA_HOST=127.0.0.1:11500 OLLAMA_NUM_PARALLEL=4 OLLAMA_CONTEXT_LENGTH=8192 OLLAMA_KEEP_ALIVE=-1 OLLAMA_FLASH_ATTENTION=1 \
  OLLAMA_MODELS=/tmp/ollama setsid ollama serve > /tmp/ollama.log 2>&1 < /dev/null &
setsid /tmp/serve 1 8002 $small > "$out/gpu1.log" 2>&1 &
until curl -sf $at/api/version > /dev/null; do sleep 1; done
OLLAMA_HOST=127.0.0.1:11500 timeout 40m ollama pull $big > "$out/pull.log" 2>&1 || { say "STOPPED: $big could not be fetched"; exit 1; }
curl -s -m 900 $at/v1/chat/completions -H 'content-type: application/json' -d '{"model": "'$big'", "reasoning_effort": "low", "temperature": 0, "max_tokens": 600,
  "messages": [{"role": "user", "content": "Write a Python function add(a, b) that returns the sum of a and b. Only code."}]}' | tee "$out/check.json" | grep -q 'return a + b' ||
  { say "STOPPED: $big gave no usable answer"; cat "$out/check.json"; exit 1; }
say "$big answers, $(curl -s $at/api/ps | grep -o '"size_vram":[0-9]*')"

alone="tests=none db=told max_tokens=1500 plan=model planner=worker"
mono="mono width=1 repairs=3 $alone" swarm="swarm level=board together=true drafts=3 width=1 repairs=3 $alone"
seeds() { for s in 0 1000 2000; do args+=(--arm "$1 seed=$s"); done; }
score() { python -m slm.swarm bench "${args[@]}" --worker "$1" --manager "$1" --url "$2" --manager-url "$2" --briefs fresh --parallel "$3" --projects "$3" --out "$4"; }
# the first try is at temperature 0, so the rounds may hardly differ: the second line draws every answer with the settings its makers recommend
args=(); seeds "$mono"; seeds "$mono temp=1.0 top_p=1.0"; seeds "$swarm"
SLM_BODY='{"reasoning_effort":"low"}' SLM_ROOM=800 score $big $at 4 "$out/oss.jsonl" > "$out/oss.log" 2>&1 & a=$!
# what the filters and the clean restart do for the 9B, with the first line as it was scored before
args=(); seeds "${mono/ db=told/}"; seeds "$mono"; seeds "$mono restart=true"; seeds "$swarm"; seeds "$swarm restart=true"
( for _ in $(seq 240); do curl -sf localhost:8002/health > /dev/null && break; sleep 5; done
  score $small http://localhost:8002 8 "$out/nine.jsonl" ) > "$out/nine.log" 2>&1 & b=$!
( sleep $((${LIMIT_MIN:-300} * 60)); say "time limit"; pkill -f 'slm.swarm bench' ) & t=$!
wait $a; say "$big: $?"
wait $b; say "9B: $?"
pkill -P $t; kill $t 2>/dev/null
