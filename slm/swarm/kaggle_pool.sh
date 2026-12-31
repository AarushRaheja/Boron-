#!/usr/bin/env bash
# Collects what every trained gpt-oss-20B learns from: practice apps it tries itself, trusted cases that judge each rule, hints from the 27B, second tries.
# One committed run on two T4s, under two hours. Every stage has a time limit and keeps what it has, and the zip is written in any case.
#   SHARD=1 bash slm/swarm/kaggle_pool.sh <results folder>      SHARD 1, 2, 3 ...: every account makes other apps
set -uo pipefail
cd "$(dirname "$0")/../.."; . slm/swarm/again.sh
root=$1 shard=${SHARD:?which part, 1 to 9} teacher=RedHatAI/Qwen3.8-27B-INT4; out=$root/pool-$shard; mkdir -p "$out"
say() { echo "$(date +%H:%M) $*" | tee -a "$out/progress.txt"; }
finish() {
  for log in /tmp/oss-*.log /tmp/serve-8003.log; do [ -f "$log" ] && tail -n 200 "$log" > "$out/$(basename "$log")"; done
  for f in pool again; do for g in 0 1; do [ -s "$out/$f-$g.jsonl" ] && python -m slm.swarm.train.pool score "$out/$f-$g.jsonl"; done; done 2>/dev/null
  for g in 0 1; do echo "rows from GPU $g"; python -m slm.swarm.train.pool rows "$out/pool-$g.jsonl" "$out/again-$g.jsonl" "/tmp/rows-$g" --tests "$out/tests-$g.jsonl"; done 2>/dev/null
  (cd "$root" && python3 -m zipfile -c "pool-$shard.zip" "pool-$shard") && [ -z "${INSIDE:-}" ] && say "DONE. The one file to send back: pool-$shard.zip"
}
git log -1 --format='code %H' | tee -a "$out/progress.txt"
[ "$(nvidia-smi -L | wc -l)" -ge 2 ] || { say "STOPPED: this needs the accelerator 'GPU T4 x2'"; exit 1; }
trap finish EXIT
bash slm/swarm/kaggle.sh > "$out/setup.log" 2>&1 || { say "STOPPED: the setup failed"; tail -n 20 "$out/setup.log"; exit 1; }
export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH; unset PYTHONPATH
export SLOTS=${SLOTS:-12}  # questions a GPU answers at a time
bash slm/swarm/kaggle_oss_setup.sh > "$out/oss-setup.log" 2>&1 || { say "STOPPED: no llama.cpp or weights"; tail -n 25 "$out/oss-setup.log"; exit 1; }
say "set up"
[ -z "${CHECK:-}" ] || bash slm/swarm/kaggle_check.sh "$root" || { touch /tmp/check-failed; exit 1; }

both() {  # <minutes> <name> <command of pool.py, with -G for the GPU's number, FIRST for its first app and URL for its address>: one half on each GPU
  local pids=() g
  for g in 0 1; do
    SLM_BODY='{"reasoning_effort":"low"'"${MORE:-}"'}' SLM_ROOM=800 timeout "$1m" python -m slm.swarm.train.pool $(sed "s/-G/-$g/g; s/FIRST/$(((shard * 2 + g - 2) * 10000))/; s#URL#http://localhost:810$g#" <<< "$3") > "$out/$2-$g.log" 2>&1 & pids+=($!)
  done
  for g in 0 1; do wait "${pids[$g]}"; say "$2, GPU $g: code $? (0 is finished, 124 is the time limit)"; tail -n 3 "$out/$2-$g.log" | cut -c1-600; done
  wc -l "$out"/{pool,tests,again}-[01].jsonl 2>/dev/null | grep -v total  # apps so far
}
# STUDENT=<adapter folder, writable>: the model with that add-on solves and tries again, without it the add-on is off when it writes tests
[ -n "${STUDENT:-}" ] && off=',"lora":[{"id":0,"scale":0}]' || off=
students() { if [ -n "${STUDENT:-}" ]; then /tmp/ossserve 0 8100 "$STUDENT"; else /tmp/ossserve 0 8100; fi & local a=$!
  [ -z "${STUDENT:-}" ] || wait $a  # the first one converts the add-on for both
  /tmp/ossserve 1 8101 ${STUDENT:+"$STUDENT"} && { [ -n "${STUDENT:-}" ] || wait $a; } || { say "STOPPED: gpt-oss was not served"; exit 1; }; }
nobody() { pkill -f "$1"; for _ in $(seq 40); do [ "$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | sort -n | tail -n 1)" -lt 600 ] && return; sleep 3; done; say "a GPU did not empty"; }

students
both "${SOLVE_MIN:-45}" solve "solve $out/pool-G.jsonl gpt-oss URL --apps 1000 --start FIRST --tries 1 --more 3 --parallel $SLOTS"
MORE=$off; both "${TEST_MIN:-15}" tests "test $out/pool-G.jsonl gpt-oss URL $out/tests-G.jsonl --parallel $SLOTS"; MORE=
nobody llama-server
TRIES=4 again timeout 25m /tmp/vllm/bin/python -c "from huggingface_hub import snapshot_download as get; get('$teacher', ignore_patterns=['original/*', '*.pth', '*.gguf'])" > "$out/teacher-download.log" 2>&1 || say "the 27B did not download completely"
if setsid /tmp/serve 0,1 8003 $teacher --tensor-parallel-size 2 --max-model-len 12288 --max-num-seqs 16 --kv-cache-dtype float16 --limit-mm-per-prompt '{"image":0,"video":0}' > "$out/teacher.log" 2>&1; then
  say "the 27B answers"
  for g in 0 1; do timeout "${HINT_MIN:-8}m" python -m slm.swarm.train.pool hint "$out/pool-$g.jsonl" $teacher http://localhost:8003 "$out/hints-$g.jsonl" --parallel 16 2>&1 | tail -n 3; done
  nobody vllm; students
  both "${RETRY_MIN:-15}" retry "retry $out/pool-G.jsonl $out/hints-G.jsonl gpt-oss URL $out/again-G.jsonl --parallel $SLOTS"
else
  say "the 27B did not start, so there are no hints"; tail -n 20 "$out/teacher.log"
fi
