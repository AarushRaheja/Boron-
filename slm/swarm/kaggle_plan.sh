#!/usr/bin/env bash
# From the brief alone: who should plan? The workers' own model, or the small trained manager.
#   bash slm/swarm/kaggle_plan.sh <worker port> <worker> <manager port> <manager> <results file> [seed...]
set -uo pipefail
cd "$(dirname "$0")/../.."
export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH
unset PYTHONPATH
port=$1 worker=$2 mport=$3 manager=$4 out=$5; shift 5
s="swarm level=board together=true drafts=3 width=1 repairs=3"
own=() small=()
for n in "${@:-0}"; do
  own+=(--arm "$s plan=model tests=model seed=$n")
  small+=(--arm "$s plan=model tests=model manager=trained seed=$n" --arm "$s plan=model manager=trained seed=$n")
done
bench() { python -m slm.swarm bench "$@" --worker "$worker" --url "http://localhost:$port" --briefs "${BRIEFS:-dev}" --parallel 32 --projects 8 --out "$out"; }
bench "${own[@]}"
bench "${small[@]}" --manager "$manager" --manager-url "http://localhost:$mport"
