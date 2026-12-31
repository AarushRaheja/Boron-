#!/usr/bin/env bash
# Does a bigger model get the rules right that the 9B gets wrong in every run? Plan given, one agent, the 20 apps whose failures were already read.
# It takes both T4s, so the other servers have to be stopped first. The first model that starts is used.
#   bash slm/swarm/kaggle_bigger.sh <results folder> <model>...
set -uo pipefail
cd "$(dirname "$0")/../.."
out=$1; shift
answers() {  # a model can load and still write nonsense in half precision, which these GPUs need
  curl -s localhost:8003/v1/chat/completions -H 'content-type: application/json' -d '{"model": "'"$1"'", "temperature": 0, "max_tokens": 200,
    "chat_template_kwargs": {"enable_thinking": false}, "messages": [{"role": "system", "content": "You write Python."},
    {"role": "user", "content": "Write a function add(a, b) that returns the sum of a and b. Only code."}]}' | grep -q 'return a + b'
}
for model in "$@"; do
  echo "$model"; date
  images=(); [[ $model == *Qwen* ]] && images=(--limit-mm-per-prompt '{"image":0,"video":0}')
  if setsid /tmp/serve 0,1 8003 "$model" --tensor-parallel-size 2 --max-model-len 12288 --max-num-seqs 16 --kv-cache-dtype float16 "${images[@]}" && answers "$model"; then
    date
    mono="mono width=1 repairs=3 tests=none"
    printf '%s\n' "$mono" | BRIEFS=fresh bash slm/swarm/kaggle_arms.sh 8003 "$model" "$out/bigger.jsonl" 0 1000 2000; date
    [[ $model == *Qwen* ]] && printf '%s\n' "$mono think=4096 temp=1.0 top_p=0.95 top_k=20" | BRIEFS=fresh bash slm/swarm/kaggle_arms.sh 8003 "$model" "$out/bigger.jsonl" 0; date
    exit 0
  fi
  pkill -f 'port 8003'; sleep 20
done
exit 1
