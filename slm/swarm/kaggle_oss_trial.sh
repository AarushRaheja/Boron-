#!/usr/bin/env bash
# Can gpt-oss-20B be trained on a free T4, how fast, and can the add-on be served? About 45 minutes, one committed run.
#   1. GPU 0: ten minutes of training on practice rules. GPU 1: how long a row may be before memory runs out.
#   2. The add-on in llama.cpp on GPU 0, the plain model on GPU 1. The rows teach answering without reasoning, so a served add-on shows at once.
#   3. Requests that switch the add-on on and off, as the full systems do.
#   4. Both write the same practice apps for ten minutes: how fast is the collection in kaggle_pool.sh?
#   bash slm/swarm/kaggle_oss_trial.sh <results folder>      QUICK=1 leaves out the long rows and trains for four minutes, to test only the serving
set -uo pipefail
cd "$(dirname "$0")/../.."
out=$1; mkdir -p "$out"
say() { echo "$(date +%H:%M) $*" | tee -a "$out/progress.txt"; }
finish() { for log in /tmp/oss-*.log; do [ -f "$log" ] && tail -n 200 "$log" > "$out/$(basename "$log")"; done; say end; }
git log -1 --format='code %H' | tee -a "$out/progress.txt"
[ "$(nvidia-smi -L | wc -l)" -ge 2 ] || { say "STOPPED: this needs the accelerator 'GPU T4 x2'"; exit 1; }
trap finish EXIT
NO_VLLM=1 bash slm/swarm/kaggle.sh > "$out/setup.log" 2>&1 || { say "STOPPED: the setup failed"; tail -n 20 "$out/setup.log"; exit 1; }
export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH; unset PYTHONPATH
bash slm/swarm/kaggle_oss_setup.sh > "$out/oss-setup.log" 2>&1; code=$?
say "llama.cpp, weights and Unsloth: $code"; tail -n 8 "$out/oss-setup.log"; [ $code = 0 ] || exit 1
python -m slm.swarm train-data --rules 1500 --start 900000 --check 0 --out "$out/rows.jsonl" || exit 1
python - "$out" <<'P'
import json, sys
from pathlib import Path
rows = [json.loads(x) for x in Path(sys.argv[1], "rows.jsonl").read_text().splitlines()]
long = []
for i in range(40):  # one long question each, up to about 6,000 tokens
    m = [dict(x) for x in rows[i]["messages"]]
    m[1]["content"] = "\n\n".join(r["messages"][1]["content"] for r in rows[i:i + 2 + i // 5])
    long.append({"messages": m})
Path(sys.argv[1], "long.jsonl").write_text("".join(json.dumps(x) + "\n" for x in long))
P
CUDA_VISIBLE_DEVICES=0 timeout 45m /tmp/unsloth/bin/python slm/swarm/train/oss.py "$out/rows.jsonl" "$out/adapter" --minutes "$([ -n "${QUICK:-}" ] && echo 4 || echo 10)" > "$out/train.log" 2>&1 & train=$!
until grep -q "^loaded" "$out/train.log" 2>/dev/null || ! kill -0 $train 2>/dev/null; do sleep 5; done  # the download, once
grep "^loaded" "$out/train.log"
[ -n "${QUICK:-}" ] && { /tmp/ossserve 1 8101 || exit 1; say "the plain model is served"; }
for len in 4096 3072; do
  [ -n "${QUICK:-}" ] && break
  CUDA_VISIBLE_DEVICES=1 timeout 15m /tmp/unsloth/bin/python slm/swarm/train/oss.py "$out/long.jsonl" "$out/long-$len" --max-len $len --steps 3 --longest > "$out/long-$len.log" 2>&1
  say "rows up to $len tokens: $?"; grep -E "^TRAINED|OutOfMemory" "$out/long-$len.log" | tail -n 1 | cut -c1-700
  grep -q "^TRAINED" "$out/long-$len.log" && break
done
wait $train; code=$?; say "training: $code"
grep -E "rows,|^TRAINED" "$out/train.log" || tail -n 30 "$out/train.log" | cut -c1-600
{ [ -n "${QUICK:-}" ] || /tmp/ossserve 1 8101; } & plain=$!
/tmp/ossserve 0 8100 "$out/adapter"; served=$?
wait $plain || exit 1
[ $served = 0 ] || say "the add-on was not served"
ask() {  # <port> <more of the body>
  curl -s -m 300 localhost:$1/v1/chat/completions -H 'content-type: application/json' -d '{"model": "x", "reasoning_effort": "low", "temperature": 0, "max_tokens": 400'"$2"',
    "messages": [{"role": "system", "content": "You write Python."}, {"role": "user", "content": "Write a function paid(rows) that adds up the amount of every row whose state is not refunded. Only code."}]}' |
    python -c "import json, sys; m = json.load(sys.stdin)['choices'][0]['message']; print('reasoning:', len(m.get('reasoning_content') or ''), 'letters. answer:', (m['content'] or '')[:300].replace(chr(10), ' / '))"
}
echo "plain model"; ask 8101 ""
if [ $served = 0 ]; then
  echo "add-on, not named"; ask 8100 ""; echo "add-on at 1"; ask 8100 ', "lora": [{"id": 0, "scale": 1.0}]'; echo "add-on at 0"; ask 8100 ', "lora": [{"id": 0, "scale": 0.0}]'
fi
pids=()
for port in 8100 8101; do
  SLM_BODY='{"reasoning_effort":"low"}' SLM_ROOM=800 timeout 10m python -m slm.swarm.train.pool solve "$out/pool-$port.jsonl" gpt-oss http://localhost:$port --apps 400 --start 1002000 --tries 1 --more 0 --parallel 4 > "$out/pool-$port.log" 2>&1 & pids+=($!)
done; wait "${pids[@]}"
SLM_BODY='{"reasoning_effort":"low"}' SLM_ROOM=800 timeout 5m python -m slm.swarm.train.pool test "$out/pool-8101.jsonl" gpt-oss http://localhost:8101 "$out/tests.jsonl" --parallel 4 > "$out/tests.log" 2>&1
for port in 8100 8101; do echo "== $port (8100 has the add-on)"; python -m slm.swarm.train.pool score "$out/pool-$port.jsonl"; tail -n 4 "$out/pool-$port.log" | cut -c1-400; done
tail -n 4 "$out/tests.log" | cut -c1-500; wc -l "$out/tests.jsonl"
