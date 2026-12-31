#!/usr/bin/env bash
# One real training of gpt-oss-20B on two T4s, and its score on practice apps nobody trained on, next to the plain model.
#   bash slm/swarm/kaggle_train.sh T1|T2|T3|T4 <results folder>
#   T1 the coder    T2 the coder and the tester    T3 three specialists    T4 right against wrong answers
# The rows come from slm/swarm/train/rows (kaggle_pool.sh collects them, `pool rows` writes them) or from the folder in ROWS.
# Leaves <results folder>/adapters/<coder, tester, action, list, amount, prefer>, and ends with a code other than 0 when one of them is missing.
set -uo pipefail
cd "$(dirname "$0")/../.."
t=$1 out=$2 rows=/tmp/rows; mkdir -p "$out/adapters" $rows
say() { echo "$(date +%H:%M) $*" | tee -a "$out/progress-$t.txt"; }
git log -1 --format='code %H' | tee -a "$out/progress-$t.txt"
[ "$(nvidia-smi -L | wc -l)" -ge 2 ] || { say "STOPPED: this needs the accelerator 'GPU T4 x2'"; exit 1; }
case $t in  # what each GPU trains, one after the other
  T1) zero="coder" one="" ;; T2) zero="coder" one="tester" ;; T3) zero="action" one="list amount" ;; T4) zero="prefer" one="" ;; *) say "T1, T2, T3 or T4"; exit 1 ;;
esac
cp "${ROWS:-slm/swarm/train/rows}"/*.jsonl* $rows/ && gunzip -f $rows/*.gz 2>/dev/null
for name in $zero $one; do [ -s "$rows/${name/prefer/pairs}.jsonl" ] || { say "STOPPED: no rows for $name"; exit 1; }; done
NO_VLLM=1 bash slm/swarm/kaggle.sh > "$out/setup.log" 2>&1 || { say "STOPPED: the setup failed"; tail -n 20 "$out/setup.log"; exit 1; }
export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH; unset PYTHONPATH
bash slm/swarm/kaggle_oss_setup.sh > "$out/oss-setup.log" 2>&1 || { say "STOPPED: no llama.cpp or weights"; tail -n 25 "$out/oss-setup.log"; exit 1; }
say "set up"

train() {  # <gpu> <name ...>
  local gpu=$1 name how; shift
  local most=$((${TRAIN_MIN:-150} / $#))  # minutes for each add-on, so that three hours hold the whole training and the systems get the rest
  for name; do
    how="--in-order --epochs ${EPOCHS:-2}"; [ "$name" = prefer ] && how="--pairs --lr 5e-5 --rows 300"  # a pair costs as much as three rows
    CUDA_VISIBLE_DEVICES=$gpu /tmp/unsloth/bin/python slm/swarm/train/oss.py "$rows/${name/prefer/pairs}.jsonl" "$out/adapters/$name" --max-len "${MAX_LEN:-4096}" \
      --minutes $most $how > "$out/train-$name.log" 2>&1
    say "$name: code $?"; grep -E "rows,|^TRAINED" "$out/train-$name.log" | cut -c1-700
    [ -f "$out/adapters/$name/adapter_model.safetensors" ] || { tail -n 25 "$out/train-$name.log" | cut -c1-500; return 1; }
  done
}
train 0 $zero & a=$!
until grep -q "^loaded" "$out/train-${zero%% *}.log" 2>/dev/null || ! kill -0 $a 2>/dev/null; do sleep 5; done  # the download, once
bad=0; [ -z "$one" ] || train 1 $one || bad=1
wait $a || bad=1
[ $bad = 0 ] || { say "STOPPED: a training failed"; exit 1; }

# Before and after, on held-back apps. The specialists have their own prompt, so the full systems score them.
pool() { SLM_BODY='{"reasoning_effort":"low"}' SLM_ROOM=800 timeout "$1m" python -m slm.swarm.train.pool "${@:2}" --parallel 4; }
if [ "$t" != T3 ]; then
  /tmp/ossserve 0 8100 "$out/adapters/$zero" & a=$!
  /tmp/ossserve 1 8101; plain=$?
  wait $a || { say "STOPPED: the add-on was not served"; exit 1; }
  if [ $plain = 0 ]; then
    pool 20 solve "$out/held-$zero.jsonl" gpt-oss http://localhost:8100 --apps 60 --start 1000000 --tries 1 --more 0 > "$out/held.log" 2>&1 & a=$!
    pool 20 solve "$out/held-plain.jsonl" gpt-oss http://localhost:8101 --apps 60 --start 1000000 --tries 1 --more 0 > "$out/held-plain.log" 2>&1; wait $a
    say "held-back apps, both on the ones both finished"; python -m slm.swarm.train.pool compare "$out/held-plain.jsonl" "$out/held-$zero.jsonl" | tee -a "$out/progress-$t.txt"
    if [ "$t" = T2 ]; then
      pkill -f "port 8100"; sleep 8
      /tmp/ossserve 0 8100 "$out/adapters/tester" || { say "STOPPED: the tester was not served"; exit 1; }
      pool 10 test "$out/held-plain.jsonl" gpt-oss http://localhost:8100 "$out/held-tests-tester.jsonl" --tries 1 > "$out/tests.log" 2>&1 & a=$!
      pool 10 test "$out/held-plain.jsonl" gpt-oss http://localhost:8101 "$out/held-tests-plain.jsonl" --tries 1 > "$out/tests-plain.log" 2>&1; wait $a
      say "the tester, then the plain model:"; tail -qn 1 "$out/tests.log" "$out/tests-plain.log" | tee -a "$out/progress-$t.txt"
    fi
  fi
  pkill -f llama-server; sleep 8
fi
say "$t is trained"
