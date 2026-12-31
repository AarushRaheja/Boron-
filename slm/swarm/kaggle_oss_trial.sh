#!/usr/bin/env bash
# Can gpt-oss-20B be trained on a free T4, how fast, and can the adapter be served? About an hour, one committed run.
#   1. GPU 0: 20 minutes of training on practice rules. GPU 1: how long a row may be before memory runs out.
#   2. The adapter in llama.cpp on GPU 0, the plain model on GPU 1. The rows teach answering without reasoning, so a served adapter shows at once.
#   3. Both write the 20 studied apps from the brief once: does the whole chain work, and what does this small training do to the score?
#   bash slm/swarm/kaggle_oss_trial.sh <results folder>
set -uo pipefail
cd "$(dirname "$0")/../.."
out=$1; mkdir -p "$out"
say() { echo "$(date +%H:%M) $*" | tee -a "$out/progress.txt"; }
finish() { for log in /tmp/oss-*.log /tmp/llama-build.log; do [ -f "$log" ] && tail -n 200 "$log" > "$out/$(basename "$log")"; done; nvidia-smi --query-gpu=memory.used --format=csv; df -h /tmp | tail -n 1; say end; }
git log -1 --format='code %H' | tee -a "$out/progress.txt"
[ "$(nvidia-smi -L | wc -l)" -ge 2 ] || { say "STOPPED: this needs the accelerator 'GPU T4 x2'"; exit 1; }
trap finish EXIT
bash slm/swarm/kaggle.sh > "$out/setup.log" 2>&1 || { say "STOPPED: the setup failed"; tail -n 20 "$out/setup.log"; exit 1; }
say "set up"
export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH; unset PYTHONPATH
bash slm/swarm/kaggle_oss_setup.sh > "$out/oss-setup.log" 2>&1 & setup=$!
python -m slm.swarm train-data --rules 1500 --start 900000 --check 0 --out "$out/rows.jsonl" || say "no practice rules"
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
until grep -q "^torch" "$out/oss-setup.log"; do kill -0 $setup 2>/dev/null || break; sleep 5; done
CUDA_VISIBLE_DEVICES=0 timeout 45m /tmp/unsloth/bin/python slm/swarm/train/oss.py "$out/rows.jsonl" "$out/adapter" --minutes 20 > "$out/train.log" 2>&1 & train=$!
until grep -q "^loaded" "$out/train.log" 2>/dev/null || ! kill -0 $train 2>/dev/null; do sleep 5; done
grep "^loaded" "$out/train.log"
for len in 4096 3072; do
  CUDA_VISIBLE_DEVICES=1 timeout 20m /tmp/unsloth/bin/python slm/swarm/train/oss.py "$out/long.jsonl" "$out/long-$len" --max-len $len --steps 4 --longest > "$out/long-$len.log" 2>&1
  say "rows up to $len tokens: $?"; grep -E "^TRAINED|OutOfMemory" "$out/long-$len.log" | tail -n 1 | cut -c1-700
  grep -q "^TRAINED" "$out/long-$len.log" && break
done
wait $train; say "training: $?"
grep -E "rows,|^TRAINED" "$out/train.log" || tail -n 30 "$out/train.log"
wait $setup; say "llama.cpp and weights: $?"; grep -vi warning "$out/oss-setup.log" | tail -n 12
/tmp/ossserve 1 8101 & plain=$!
/tmp/ossserve 0 8100 "$out/adapter"; served=$?
wait $plain
for port in 8101 8100; do
  echo "== $port"; curl -s -m 300 localhost:$port/v1/chat/completions -H 'content-type: application/json' -d '{"model": "x", "reasoning_effort": "low", "temperature": 0, "max_tokens": 400,
    "messages": [{"role": "system", "content": "You write Python."}, {"role": "user", "content": "Write a function add(a, b) that returns the sum of a and b. Only code."}]}' | cut -c1-900; echo
done
[ $served = 0 ] || { say "the adapter was not served"; exit 1; }
alone="mono width=1 repairs=3 tests=none db=told max_tokens=1500 plan=model planner=worker temp=1.0 top_p=1.0 seed=0"
pids=()
for who in "8101 plain" "8100 trained"; do
  set -- $who
  SLM_BODY='{"reasoning_effort":"low"}' SLM_ROOM=800 timeout 25m python -m slm.swarm bench --arm "$alone" --worker "gpt-oss-$2" --manager "gpt-oss-$2" --url http://localhost:$1 --manager-url http://localhost:$1 \
    --briefs fresh --parallel 4 --projects 4 --out "$out/$2.jsonl" > "$out/bench-$2.log" 2>&1 & pids+=($!)
done; wait "${pids[@]}"
for f in plain trained; do echo "== $f"; python -m slm.swarm report "$out/$f.jsonl" 2>/dev/null; done | tee "$out/summary.txt"
python -m slm.swarm.bench.bits "$out"/{plain,trained}.jsonl 2>/dev/null
