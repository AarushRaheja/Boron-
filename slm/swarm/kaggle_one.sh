#!/usr/bin/env bash
# From nothing to trained add-ons in one committed run on two T4s, with nobody in between: practice, rows, trainings, scores on apps never trained on.
#   bash slm/swarm/kaggle_one.sh <results folder>              about 8.5 hours. Leaves adapters/{coder,tester,action,list,amount,prefer} and pool-7
#   ROUND=2 bash slm/swarm/kaggle_one.sh <results folder>      about 6 hours. The trained coder of round 1 (its output attached, at any depth under
#     /kaggle/input, or the folder in OLD) practises on new apps, and TRAIN (coder tester) is trained again on old and new. Leaves adapters2/ and pool-8
# Every stage has a time limit and keeps what it has. A training that fails leaves the others alone. The code is 1 when an add-on is missing.
set -uo pipefail
cd "$(dirname "$0")/../.."
out=$1 round=${ROUND:-1} old=${OLD:-/kaggle/input} began=$SECONDS; mkdir -p "$out" /tmp/parts
if [ "$round" = 1 ]; then
  export SHARD=${SHARD:-7} SOLVE_MIN=${SOLVE_MIN:-150} TEST_MIN=${TEST_MIN:-45} HINT_MIN=${HINT_MIN:-15} RETRY_MIN=${RETRY_MIN:-30}
  to=$out/adapters all=${MAX_MIN:-560} train=${TRAIN_MIN:-190} todo=${TRAIN:-coder tester action list amount prefer}
else
  export SHARD=${SHARD:-8} SOLVE_MIN=${SOLVE_MIN:-75} TEST_MIN=${TEST_MIN:-20} HINT_MIN=${HINT_MIN:-8} RETRY_MIN=${RETRY_MIN:-20}
  to=$out/adapters2 all=${MAX_MIN:-380} train=${TRAIN_MIN:-180} todo=${TRAIN:-coder tester}
fi
say() { echo "$(date +%H:%M) $*" | tee -a "$out/progress-round$round.txt"; }
left() { echo $((all - (SECONDS - began) / 60)); }  # minutes
stop() { pkill -f llama-server; sleep 8; }
before=
if [ "$round" != 1 ]; then
  before=$(find -L "$old" -path '*/adapters/coder/adapter_model.safetensors' 2>/dev/null | head -n 1)
  if [ -n "$before" ]; then
    mkdir -p /tmp/student && cp "$(dirname "$before")"/*.* /tmp/student/ && chmod -R u+w /tmp/student && export STUDENT=/tmp/student
  else say "no coder of round 1 under $old, so the plain model practises"; fi
  ln -sfn "$old" /tmp/parts/old
fi

[ "$round" = 1 ] && export CHECK=${CHECK-1}  # ten minutes that show whether training and serving work, before the hours are spent
INSIDE=1 bash slm/swarm/kaggle_pool.sh "$out" || say "the practice stopped early, going on with what there is"
stop
[ ! -e /tmp/check-failed ] || { say "STOPPED: the check at the start failed, see CHECK.txt"; exit 1; }
[ ! -e /tmp/no-prefer ] || todo=${todo/ prefer/}
[ -x /tmp/swarm/bin/python ] && [ -x /tmp/unsloth/bin/python ] || { say "STOPPED: the setup failed"; exit 1; }
rm -rf ~/.cache/huggingface/hub/models--RedHatAI--Qwen3.8-27B-INT4  # room on the disk for the model that is trained
export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH SLOTS=${SLOTS:-12}; unset PYTHONPATH
ln -sfn "$(realpath "$out")" /tmp/parts/new
bash slm/swarm/train/merge.sh /tmp/parts "$out/rows" 2>&1 | tee -a "$out/progress-round$round.txt"
[ -s "$out/rows/coder.jsonl" ] || { say "STOPPED: no rows"; exit 1; }
df -h /tmp | tail -n 1

# Both GPUs take the next add-on from one list. The most needed come first, in case the time runs out.
until_=$((SECONDS + train * 60)); mkdir -p "$to" /tmp/taken
work() {  # <gpu>
  local name how cap rest
  for name in $todo; do
    mkdir "/tmp/taken/$round-$name" 2>/dev/null || continue
    [ -s "$out/rows/${name/prefer/pairs}.jsonl" ] || { say "$name: no rows"; continue; }
    rest=$(((until_ - SECONDS) / 60)); [ $rest -ge 8 ] || { say "$name: no time left"; continue; }
    case $name in coder) cap=170 ;; prefer) cap=80 ;; *) cap=45 ;; esac
    how="--in-order --epochs ${EPOCHS:-2}"; [ "$name" = prefer ] && how="--pairs --lr 5e-5 --rows 300"
    CUDA_VISIBLE_DEVICES=$1 timeout $((rest + 25))m /tmp/unsloth/bin/python slm/swarm/train/oss.py "$out/rows/${name/prefer/pairs}.jsonl" "$to/$name" \
      --max-len "${MAX_LEN:-4096}" --minutes $((rest < cap ? rest : cap)) $how > "$out/train$round-$name.log" 2>&1
    say "$name on GPU $1: code $?"; grep -E "rows,|^TRAINED" "$out/train$round-$name.log" | cut -c1-700
    [ -f "$to/$name/adapter_model.safetensors" ] || tail -n 25 "$out/train$round-$name.log" | cut -c1-500
  done
}
work 0 & a=$!
first=$out/train$round-${todo%% *}.log
until grep -q "^loaded" "$first" 2>/dev/null || ! kill -0 $a 2>/dev/null; do sleep 5; done  # the download, once
work 1; wait $a

# Scores on apps from number 1,000,000 on, which are never trained on. The specialists have their own prompt, so the full systems score them.
held() { SLM_BODY='{"reasoning_effort":"low"}' SLM_ROOM=800 timeout "${HELD_MIN:-25}m" python -m slm.swarm.train.pool "$@" --parallel "$SLOTS"; }
solve() { held solve "$out/held-$1.jsonl" gpt-oss "http://localhost:$2" --apps 150 --start 1000000 --tries 1 --more 0 > "$out/held-$1.log" 2>&1; }
against() { say "$2 against $1, on the apps both finished"; python -m slm.swarm.train.pool "${3:-compare}" "$out/held-$1.jsonl" "$out/held-$2.jsonl" 2>/dev/null | tee -a "$out/progress-round$round.txt"; }
new=coder; [ "$round" = 1 ] || new=coder2
if [ -f "$to/coder/adapter_model.safetensors" ] && [ "$(left)" -ge 35 ]; then
  /tmp/ossserve 0 8100 "$to/coder" & a=$!; /tmp/ossserve 1 8101; plain=$?
  if wait $a && [ $plain = 0 ]; then solve $new 8100 & a=$!; solve plain 8101; wait $a; against plain $new; fi
  if [ -n "${STUDENT:-}" ] && [ "$(left)" -ge 35 ]; then stop; /tmp/ossserve 0 8100 "$STUDENT" && solve coder 8100 && true; against coder $new; fi
  stop
fi
if [ -f "$to/tester/adapter_model.safetensors" ] && [ -s "$out/held-plain.jsonl" ] && [ "$(left)" -ge 35 ]; then
  /tmp/ossserve 0 8100 "$to/tester" & a=$!; /tmp/ossserve 1 8101; plain=$?
  if wait $a && [ $plain = 0 ]; then
    held test "$out/held-plain.jsonl" gpt-oss http://localhost:8100 "$out/held-tests-tester.jsonl" --tries 1 > "$out/held-tests-tester.log" 2>&1 & a=$!
    held test "$out/held-plain.jsonl" gpt-oss http://localhost:8101 "$out/held-tests-plain.jsonl" --tries 1 > "$out/held-tests-plain.log" 2>&1; wait $a
    against tests-plain tests-tester compare-tests
  fi
  stop
fi
if [ -f "$to/prefer/adapter_model.safetensors" ] && [ -s "$out/held-plain.jsonl" ] && [ "$(left)" -ge 35 ]; then
  /tmp/ossserve 0 8100 "$to/prefer" && solve prefer 8100; against plain prefer; stop
fi
bad=0; for name in $todo; do [ -f "$to/$name/adapter_model.safetensors" ] || { say "MISSING: $name"; bad=1; }; done
say "round $round is finished after $(((SECONDS - began) / 60)) minutes"
exit $bad
