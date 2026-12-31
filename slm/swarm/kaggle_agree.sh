#!/usr/bin/env bash
# What probes, agreement and the judge are worth, for one served model. Baselines get the same probes.
#   bash slm/swarm/kaggle_agree.sh <port> <model> <results file> [seed...]
set -uo pipefail
cd "$(dirname "$0")/../.."
export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH
unset PYTHONPATH
port=$1 model=$2 out=$3; shift 3
arms=()
for s in "${@:-0}"; do
  for a in "swarm width=1 level=board repairs=3 probe=0" "swarm width=1 level=board repairs=3" "mono width=1 repairs=3" \
           "swarm width=2 level=board repairs=3 agree=2 judge=true" "swarm width=3 level=board repairs=3 agree=2" \
           "swarm width=3 level=board repairs=3 agree=2 judge=true" "swarm width=5 level=board repairs=3 agree=3" \
           "swarm width=8 level=board repairs=3 agree=4" "mono width=4 repairs=3"; do
    arms+=(--arm "$a seed=$s")
  done
done
python -m slm.swarm bench "${arms[@]}" --worker "$model" --url "http://localhost:$port" --briefs "${BRIEFS:-valid}" --parallel 32 --projects 8 --out "$out"
