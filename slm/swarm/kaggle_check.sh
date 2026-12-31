#!/usr/bin/env bash
# Ten minutes at the start of the long run (kaggle_pool.sh calls it after the setup): does every kind of training and the serving of its add-on work on these GPUs?
#   bash slm/swarm/kaggle_check.sh <results folder>      code 1 when the run would be for nothing. A failure of only the right-against-wrong training leaves /tmp/no-prefer
set -uo pipefail
cd "$(dirname "$0")/../.."
root=$1 out=$1/check; mkdir -p "$out" /tmp/check
say() { echo "$(date +%H:%M) $*" | tee -a "$root/CHECK.txt"; }
clean() { [ ${#served[@]} -gt 0 ] && kill $(pgrep -f 'llama-server.*--port 810[01]') 2>/dev/null; sleep 5; rm -rf ~/.cache/huggingface/hub/models--unsloth--*; }  # the 27B needs that room next
served=(); trap clean EXIT
python -m slm.swarm train-data --rules 300 --start 900000 --check 0 --out /tmp/check/all.jsonl > "$out/rows.log" 2>&1 || { say "CHECK FAILED: no practice rows"; tail -n 5 "$out/rows.log"; exit 1; }
python - <<'P'
import json
rows = [json.loads(x) for x in open("/tmp/check/all.jsonl")]
def big(i, n=4):  # as long as a whole app
    m = [dict(x) for x in rows[i]["messages"]]
    for k in (1, 2):
        m[k]["content"] = "\n\n".join(r["messages"][k]["content"] for r in rows[i:i + n])
    return m
with open("/tmp/check/coder.jsonl", "w") as f:
    f.writelines(json.dumps({"messages": big(i), "thinking": "Read the rules, then write each one."}) + "\n" for i in range(12))
with open("/tmp/check/pairs.jsonl", "w") as f:
    for i in range(20, 28):
        m, other = big(i), big(i + 40)
        f.write(json.dumps({"prompt": m[:2], "chosen": m[2], "rejected": other[2], "chosen_thinking": "Read the rules.", "rejected_thinking": "Guess."}) + "\n")
P
train() { CUDA_VISIBLE_DEVICES=$1 timeout 25m /tmp/unsloth/bin/python slm/swarm/train/oss.py "/tmp/check/$2.jsonl" "/tmp/check/$2" --max-len 4096 --steps 2 "${@:3}" > "$out/$2.log" 2>&1; }
train 0 coder --in-order & a=$!
until grep -q "^loaded" "$out/coder.log" 2>/dev/null || ! kill -0 $a 2>/dev/null; do sleep 3; done  # the download, once
train 1 pairs --pairs --lr 5e-5; wait $a
works() {  # <gpu> <name>: the add-on converts, is served and answers
  grep "^TRAINED" "$out/$2.log" | cut -c1-500
  [ -f "/tmp/check/$2/adapter_model.safetensors" ] || { say "the training of $2 failed:"; tail -n 20 "$out/$2.log" | cut -c1-400 | tee -a "$root/CHECK.txt"; return 1; }
  served+=("$2"); /tmp/ossserve "$1" "810$1" "/tmp/check/$2" > "$out/serve-$2.log" 2>&1 || { say "the add-on $2 was not served:"; tail -n 20 "$out/serve-$2.log" | cut -c1-400 | tee -a "$root/CHECK.txt"; return 1; }
  curl -s -m 300 "localhost:810$1/v1/chat/completions" -H 'content-type: application/json' -d '{"model": "x", "reasoning_effort": "low", "max_tokens": 200, "lora": [{"id": 0, "scale": 1.0}], "messages": [{"role": "user", "content": "Write a Python function that adds two numbers."}]}' > "$out/answer-$2.json"
  grep -q '"completion_tokens"' "$out/answer-$2.json" || { say "the add-on $2 gave no answer:"; head -c 400 "$out/answer-$2.json" | tee -a "$root/CHECK.txt"; return 1; }
}
works 0 coder || { say "CHECK FAILED: the run stops here, so that no hours are lost. Please send the file CHECK.txt"; exit 1; }
if works 1 pairs; then say "CHECK PASSED: all kinds of training work, the long run starts now"
else touch /tmp/no-prefer; say "CHECK PASSED IN PART: one of the six trainings can't run and is left out, the long run starts now. Please send the file CHECK.txt later"; fi
