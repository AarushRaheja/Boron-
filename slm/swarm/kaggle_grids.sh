#!/usr/bin/env bash
# The swarm-size and communication experiments on the dev briefs, for one trained worker next to its untrained base.
#   bash slm/swarm/kaggle_grids.sh <gpu> <port> <base served by vLLM> <worker LoRA folder> <results file>
set -uo pipefail
cd "$(dirname "$0")/../.."
export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH
unset PYTHONPATH
gpu=$1 port=$2 base=$3 lora=$4 out=$5 name=$(basename "$4")
curl -sf "localhost:$port/health" >/dev/null || /tmp/serve "$gpu" "$port" "$base" --enable-lora --max-lora-rank 32 --lora-modules "$name=$lora" || exit 1
bench() { python -m slm.swarm bench "$@" --url "http://localhost:$port" --parallel 32 --projects 8 --out "$out"; }
bench --arm "swarm width=1 level=board repairs=0" --arm "swarm width=4 level=board repairs=1" --worker "$name" --knobs trained=true
bench --grid alone --worker "$base"
bench --grid communication --grid retry --worker "$name" --knobs trained=true
bench --arm "swarm width=4 level=board repairs=1 seed=0" --arm "swarm width=4 level=board repairs=1 seed=1000" \
  --arm "swarm width=4 level=board repairs=1 seed=2000" --grid together --worker "$base"
python -m slm.swarm report "$out"
