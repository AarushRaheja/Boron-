#!/usr/bin/env bash
# Two tests somebody else can run on their own Kaggle account, with nothing to fill in. Everything ends up in one zip file.
#   1. Does the 9B get more rules right when it reasons before it answers? (kaggle_ceiling.sh)
#   2. Does a model from another family get the same rules right? The first one that starts and can write a line of Python is used.
# Both have a time limit, so the notebook ends and its files are saved whatever happens.
#   bash slm/swarm/kaggle_friend.sh <folder>
set -uo pipefail
cd "$(dirname "$0")/../.."
out=$1/boron-results small=Intel/Qwen3.5-9B-int4-AutoRound
think_limit=${THINK_LIMIT:-5h} other_limit=${OTHER_LIMIT:-3h}
mkdir -p "$out"/{gpu0,gpu1,other}
say() { echo "$(date +%H:%M) $*" | tee -a "$out/progress.txt"; }

pack() {
  for log in /tmp/serve-*.log; do [ -f "$log" ] && tail -n 200 "$log" > "$out/$(basename "$log")"; done
  (cd "$1" && python3 -m zipfile -c boron-results.zip boron-results) && say "DONE. Send back this one file: boron-results.zip"
}
trap 'pack "$(dirname "$out")"' EXIT

git log -1 --format='code %H' | tee "$out/progress.txt"
nvidia-smi --query-gpu=name --format=csv,noheader | tee -a "$out/progress.txt"
[ "$(nvidia-smi -L | wc -l)" -ge 2 ] || { say "STOPPED: this needs two GPUs. Choose the accelerator 'GPU T4 x2' and run it again."; exit 1; }
say "setting up, about ten minutes"
bash slm/swarm/kaggle.sh > "$out/setup.log" 2>&1 || { say "STOPPED: the setup failed"; tail -n 20 "$out/setup.log"; exit 1; }

say "test 1 of 2: the 9B model, with and without reasoning first"
(setsid /tmp/serve 0 8001 $small --max-model-len 16384 && timeout "$think_limit" bash slm/swarm/kaggle_ceiling.sh "$out/gpu0" 8001 $small 0 2000) > "$out/gpu0.log" 2>&1 & a=$!
(setsid /tmp/serve 1 8002 $small --max-model-len 16384 && timeout "$think_limit" bash slm/swarm/kaggle_ceiling.sh "$out/gpu1" 8002 $small 1000) > "$out/gpu1.log" 2>&1 & b=$!
wait $a; say "first GPU finished with code $? (124 means the time limit)"; wait $b; say "second GPU finished with code $?"
cut -c1-250 "$out/gpu0.log" "$out/gpu1.log" | grep endpoints
pkill -f 'port 800'; sleep 30

answers() {  # a model can load and still write nonsense in half precision, which these GPUs need
  curl -s localhost:8003/v1/chat/completions -H 'content-type: application/json' -d '{"model": "'"$1"'", "temperature": 0, "max_tokens": 200,
    "chat_template_kwargs": {"enable_thinking": false}, "messages": [{"role": "system", "content": "You write Python."},
    {"role": "user", "content": "Write a function add(a, b) that returns the sum of a and b. Only code."}]}' | tee -a "$out/other.log" | grep -q 'return a + b'
}
say "test 2 of 2: a model from another family"
while read -r model flags; do
  say "trying $model"
  # shellcheck disable=SC2086
  if setsid /tmp/serve 0,1 8003 "$model" --tensor-parallel-size 2 --max-num-seqs 16 $flags >> "$out/other.log" 2>&1 < /dev/null && answers "$model"; then
    say "$model works"
    echo "mono width=1 repairs=3 tests=none" | BRIEFS=fresh timeout "$other_limit" bash slm/swarm/kaggle_arms.sh 8003 "$model" "$out/other/other.jsonl" 0 1000 2000 >> "$out/other.log" 2>&1
    say "finished with code $?"; cut -c1-250 "$out/other.log" | grep endpoints
    break
  fi
  say "$model did not work here"; cp /tmp/serve-8003.log "$out/failed-$(basename "$model").log"; pkill -f 'port 8003'; sleep 30
done <<'M'
google/gemma-4-31B-it-qat-w4a16-ct --limit-mm-per-prompt {"image":0,"video":0}
google/gemma-4-12B-it-qat-w4a16-ct --limit-mm-per-prompt {"image":0,"video":0,"audio":0}
stelterlab/Mistral-Small-24B-Instruct-2501-AWQ
M
