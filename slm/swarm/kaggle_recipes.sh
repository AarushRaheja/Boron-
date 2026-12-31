#!/usr/bin/env bash
# Compares worker adapters, at full and at half strength, with and without the untrained model behind them, on the validation briefs.
#   bash slm/swarm/kaggle_recipes.sh <gpu> <port> <base served by vLLM> <results file> <adapter folder>...
set -uo pipefail
cd "$(dirname "$0")/../.."
export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH
unset PYTHONPATH
gpu=$1 port=$2 base=$3 out=$4; shift 4
modules=() names=()
for a in "$@"; do
  n=$(basename "$a"); half=/tmp/half-$n
  rm -rf "$half"; cp -r "$a" "$half"
  python - "$half/adapter_config.json" <<'P'
import json, sys
c = json.load(open(sys.argv[1])); c["lora_alpha"] /= 2; open(sys.argv[1], "w").write(json.dumps(c))
P
  modules+=("$n=$a" "$n-half=$half"); names+=("$n" "$n-half")
done
pkill -f "vllm serve.*--port $port"; sleep 12
/tmp/serve "$gpu" "$port" "$base" --enable-lora --max-lora-rank 32 --lora-modules "${modules[@]}" || exit 1
bench() { python -m slm.swarm bench "$@" --url "http://localhost:$port" --briefs "${BRIEFS:-valid}" --parallel 32 --projects 8 --out "$out"; }
s="width=1 level=board repairs=3"
bench --arm "swarm $s seed=0" --arm "swarm $s seed=1000" --arm "mono width=1 repairs=1 seed=0" --arm "mono width=4 repairs=1 seed=0" --worker "$base"
for n in "${names[@]}"; do
  bench --arm "swarm $s seed=0 trained=true" --arm "swarm $s seed=0" --worker "$n"
  bench --arm "swarm width=1 level=board repairs=1 seed=0 trained=true escalate=base" --worker "$n" --bigger "$base"
  bench --arm "swarm $s seed=0 escalate=$n" --worker "$base" --bigger "$n"
done
python -m slm.swarm report "$out"
