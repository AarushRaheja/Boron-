#!/usr/bin/env bash
# One complete Boron: a training, then every system that uses it, in one committed run. The add-ons never have to be passed on to anyone.
#   bash slm/swarm/kaggle_full.sh T1|T2|T3|T4 <results folder> [system ...]
# With HAVE=/kaggle/input nothing is trained: the add-ons of an earlier run (its folder `adapters`, attached as a dataset at any depth) are used.
set -uo pipefail
cd "$(dirname "$0")/../.."
t=$1 root=$2; shift 2
case $t in T1) todo="small team27" ;; T2) todo="small lean evolving team" ;; T3) todo="small team27" ;; T4) todo="evolving team" ;; *) echo "T1, T2, T3 or T4"; exit 1 ;; esac
began=$SECONDS
case $t in T1) need="coder" ;; T2) need="coder tester" ;; T3) need="action list amount" ;; T4) need="prefer" ;; esac
if [ -n "${HAVE:-}" ]; then
  for name in $need; do
    found=$(find -L "$HAVE" -path "*/$name/adapter_model.safetensors" | head -n 2)
    [ "$(grep -c . <<< "$found")" = 1 ] || { echo "STOPPED: $name has to be there exactly once under $HAVE, found: ${found:-nothing}"; exit 1; }
    mkdir -p "$root/adapters/$name" && cp "$(dirname "$found")"/*.* "$root/adapters/$name/" && chmod -R u+w "$root/adapters/$name" || exit 1
  done
  { NO_VLLM=1 bash slm/swarm/kaggle.sh && bash slm/swarm/kaggle_oss_setup.sh; } > "$root/setup-have.log" 2>&1 || { echo "STOPPED: the setup failed"; tail -n 25 "$root/setup-have.log"; exit 1; }
else
  bash slm/swarm/kaggle_train.sh "$t" "$root" || { echo "STOPPED: the training $t did not finish"; exit 1; }
fi
sum=() dir=$root/adapters
for pair in lead=coder lead=prefer tester=tester action=action list=list amount=amount; do [ -d "$dir/${pair#*=}" ] && sum+=("${pair%%=*}=$dir/${pair#*=}"); done
[ ${#sum[@]} -gt 0 ] || { echo "STOPPED: the training $t left no add-on"; exit 1; }
# Kaggle ends a run after 12 hours. What is left after the training goes to the systems, with half an hour to pack.
ZIP=$t ADAPTERS="${sum[*]}" LIMIT_MIN=${LIMIT_MIN:-$((690 - (SECONDS - began) / 60))} bash slm/swarm/kaggle_systems.sh "$root" ${*:-$todo}
