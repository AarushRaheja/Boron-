#!/usr/bin/env bash
# The runs after the trainings, for someone who only presses Run. Each finds the earlier runs under /kaggle/input, skips what it can't do, and leaves one zip.
#   bash slm/swarm/kaggle_relay.sh 2 <results folder>    complete systems, first half        needs run 1 (kaggle_one.sh)
#   bash slm/swarm/kaggle_relay.sh 3 <results folder>    complete systems, second half       needs run 1
#   bash slm/swarm/kaggle_relay.sh 4 <results folder>    practice with the trained model, train again, test       needs runs 2 and 3
#   bash slm/swarm/kaggle_relay.sh 5 <results folder>    pick the winner, final exam, final add-ons to keep       needs run 4 and SLM_SEALED
#   bash slm/swarm/kaggle_relay.sh 6 <results folder>    the retrained model in the big systems, more rounds of the best       needs run 4, can run beside 5
# A job is <training>:<system>. `none` is gpt-oss without training on the same server, T1 to T4 as in kaggle_train.sh, R2 is the second round.
set -uo pipefail
cd "$(dirname "$0")/../.."
n=$1 root=$2 from=${FROM:-/kaggle/input}; out=$root/results-$n; mkdir -p "$out" /tmp/addons
case $n in 4) most=690 ;; 5) most=660 ;; 6) most=390 ;; *) most=570 ;; esac  # Kaggle stops a run after 12 hours, and runs 1 to 3 have to fit in one week's 30
end=$((SECONDS + ${TOTAL_MIN:-$most} * 60))
say() { echo "$(date +%H:%M) $*" | tee -a "$out/progress.txt"; }
finish() {
  python3 -c 'import sys; sys.path.insert(0, "."); from slm.swarm.bench.pick import main; main()' "$out" "$from" 2>/dev/null | tee "$out/scoreboard.txt"
  (cd "$root" && python3 -m zipfile -c "boron-$n.zip" "results-$n") && say "DONE. The file to send back: boron-$n.zip"
}
git log -1 --format='code %H' | tee "$out/progress.txt"
gpus=$(nvidia-smi -L 2>/dev/null | wc -l); [ "$gpus" -ge 2 ] || { say "STOPPED: choose the accelerator GPU T4 x2 and save again"; exit 1; }

have() {  # <adapters or adapters2> <name>: the add-on of an earlier run, copied to where it can be changed
  local to=/tmp/addons/$1/$2 at
  [ -s "$to/adapter_model.safetensors" ] && return
  at=$(find -L "$root" "$from" -path "*/$1/$2/adapter_model.safetensors" 2>/dev/null | head -n 1); [ -n "$at" ] || return 1
  mkdir -p "$to" && cp "$(dirname "$at")"/*.* "$to/" && chmod -R u+w "$to"
}
addons() {  # <training>: which add-on plays which part
  local a=adapters pairs pair got=()
  case $1 in
    none) return ;; T1) pairs="lead=coder" ;; T2) pairs="lead=coder tester=tester" ;; T3) pairs="action=action list=list amount=amount" ;; T4) pairs="lead=prefer" ;;
    R2) a=adapters2 pairs="lead=coder tester=tester action=action list=list amount=amount" ;; *) return 1 ;;
  esac
  for pair in $pairs; do
    if have $a "${pair#*=}"; then got+=("${pair%%=*}=/tmp/addons/$a/${pair#*=}"); elif [ "$1" != R2 ]; then return 1; fi
  done
  [ ${#got[@]} -gt 0 ] && echo "${got[*]}"
}
slower=100  # how long jobs take, in percent of what we expect
job() {  # <training>:<system> [round]
  local t=${1%%:*} sys=${1#*:} round=${2:-1} name min list left began
  name=$t-$sys; [ "$round" = 1 ] || name=$name-r$round
  [ -d "$out/$name" ] && return
  list=$(addons "$t") || { say "$name left out: the add-ons of $t are not there"; return; }
  case $sys in alone) min=20 ;; lean) min=45 ;; evolving) min=60 ;; small) min=90 ;; team) min=110 ;; *) min=130 ;; esac
  [ -n "${EXAM:-}" ] && min=$((min * 3 / 2))
  left=$(((end - SECONDS) / 60)); [ $left -ge $((min * slower / 100 + 12)) ] || { say "$name left out: $left minutes left, it needs about $((min * slower / 100))"; return; }
  if [ "$(df -BG --output=avail /tmp | tail -n 1 | tr -dc 0-9)" -lt 36 ]; then  # room for the 27B and a second coder
    say "clearing the disk"; for m in $(OLLAMA_HOST=127.0.0.1:11500 ollama ls 2>/dev/null | awk 'NR > 1 {print $1}'); do OLLAMA_HOST=127.0.0.1:11500 ollama rm "$m" > /dev/null 2>&1; done
  fi
  say "$name starts"; began=$SECONDS
  LLAMA=1 ADAPTERS=$list NAME=$name ZIP=part SKIP_SETUP=${ready:-} SEED=$(((round - 1) * 1000)) LIMIT_MIN=$((left - 5)) BRIEFS=${EXAM:-fresh said} \
    bash slm/swarm/kaggle_systems.sh "$out" "$sys" 2>&1 | grep -v 'DONE\.' | cut -c1-1500
  pkill -f llama-server; for m in $(OLLAMA_HOST=127.0.0.1:11500 ollama ps 2>/dev/null | awk 'NR > 1 {print $1}'); do OLLAMA_HOST=127.0.0.1:11500 ollama stop "$m"; done
  rm -f "$out/part.zip"; command -v ollama > /dev/null && [ -f "$out/$name/controls.jsonl" ] && ready=1; sleep 5
  if ls "$out/$name/$sys"-*.jsonl > /dev/null 2>&1; then
    left=$(((SECONDS - began) / 60 * 100 / min)); [ $left -gt $slower ] && slower=$left
  else
    say "$name gave no result"; tail -n 15 /tmp/oss-8100.log 2>/dev/null | cut -c1-300
  fi
  say "$name took $(((SECONDS - began) / 60)) minutes"
}
choose() { eval "$(python -m slm.swarm.bench.pick "$out" "$from" --env)"; say "best so far: $BEST, best without the 27B: $LAPTOP, best training: $TRAINED"; }
again() { local round pick; for round in $((n * 2 - 2)) $((n * 2 - 1)); do  # every run has its own round numbers, so all rounds count
   for pick in "$LAPTOP" "$BEST"; do [ $((end - SECONDS)) -gt 1500 ] && job "$pick" $round; done; done; }

carry() {  # what later runs need travels along, so that they need only the run right before them
  mkdir -p "$root/carried"
  find -L "$from" \( -path '*/adapters/*/*' -o -path '*/adapters2/*/*' -o -path '*/pool-[0-9]*/*-[01].jsonl' -o -path '*/results-[0-9]/*-*/*.jsonl' \) -type f 2>/dev/null | while read -r f; do
    to=$(sed -E 's#.*/((adapters2?|pool-[0-9]+|results-[0-9])/)#\1#' <<< "$f"); [ -e "$root/carried/$to" ] || { mkdir -p "$root/carried/$(dirname "$to")"; cp "$f" "$root/carried/$to"; }
  done
}
missed() {  # the ten chosen systems come first everywhere. One that had no time in an earlier run gets its turn here
  local s; for s in T1:team27 T3:team27 T2:team T4:team T2:small T1:small T3:small T2:evolving T2:lean T4:evolving; do
    [ -n "$(find -L "$from" -path "*/${s%%:*}-${s#*:}/${s#*:}-said.jsonl" -size +0 2>/dev/null | head -n 1)" ] || job "$s"
  done
}
trap finish EXIT
if [ "$n" != 1 ] && ! have adapters coder && ! have adapters action && ! have adapters prefer; then
  say "STOPPED: no trained model found. Add Input > Notebook Output > the notebook boron-1, then save again"; exit 1
fi
if [ "$n" = 4 ]; then  # first, because the setups of the training and of the systems share folders
  python3 -c 'import sys; sys.path.insert(0, "."); from slm.swarm.bench.pick import main; main()' "$from" --env > /tmp/best.env 2>/dev/null; . /tmp/best.env
  train="coder tester"; [ "${TRAINED:-T2}" = T3 ] && train="action list amount"
  say "second round of practice and training: $train"
  ROUND=2 TRAIN=$train timeout "${ROUND2_MIN:-420}m" bash slm/swarm/kaggle_one.sh "$root" 2>&1 | cut -c1-600
  pkill -f llama-server; pkill -f vllm; sleep 10; rm -rf /tmp/vllm ~/.cache/huggingface/hub/models--unsloth--* ~/.cache/uv; have adapters2 "${train%% *}" || say "the second round left no add-on, so this run repeats the best systems instead"
fi
carry
df -h /tmp | tail -n 1; say "setting up, about ten minutes"
{ export UV_VENV_CLEAR=1; NO_VLLM=1 bash slm/swarm/kaggle.sh && bash slm/swarm/kaggle_oss_setup.sh; } > "$out/setup.log" 2>&1 || { say "STOPPED: the setup failed"; tail -n 25 "$out/setup.log"; exit 1; }
unset UV_VENV_CLEAR; export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH; unset PYTHONPATH

case $n in
  2) for j in T2:small T1:team27 T2:lean T1:small T3:small T2:alone none:alone none:small; do job $j; done; choose; again ;;
  3) for j in T2:evolving T2:team T3:team27 T4:evolving T4:team T4:alone none:lean none:team; do job $j; done; choose; again ;;
  4) missed; choose; for j in "R2:${LAPTOP#*:}" "R2:${BEST#*:}" R2:alone R2:lean R2:small; do job "$j"; done; choose; again ;;
  6)
    missed; choose
    for s in evolving team team27; do [ -n "$(find -L "$from" -type d -path "*/results-4/R2-$s" 2>/dev/null | head -n 1)" ] && r=12 || r=1; job "R2:$s" $r; done
    choose; again ;;
  5)
    [ -s "${SLM_SEALED:-}" ] || { say "STOPPED: the exam apps are missing"; exit 1; }
    choose; final=$BEST; mkdir -p "$out/final"
    EXAM="sealed sealed_said"
    for j in "$LAPTOP" "$BEST" "none:${LAPTOP#*:}" none:alone "none:${BEST#*:}"; do job "$j"; done
    job "$LAPTOP" 2; job "$BEST" 2
    for t in "${LAPTOP%%:*}" "${BEST%%:*}"; do
      for a in $(addons "$t"); do mkdir -p "$out/final/$t" && cp "${a#*=}/adapter.gguf" "$out/final/$t/${a%%=*}.gguf" 2>/dev/null; done
    done
    echo "best: $final, best without the 27B: $LAPTOP. The files are add-ons for gpt-oss-20B in llama.cpp." | tee "$out/final/README.txt"
    ;;
esac
