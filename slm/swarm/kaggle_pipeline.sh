#!/usr/bin/env bash
# The whole pipeline from the brief alone: the trained 1.5B manager on :8000 plans, the trained 7B or 1.5B worker writes.
#   bash slm/swarm/kaggle_pipeline.sh <1.5B manager> <1.5B worker> <7B worker> <dev|heldout> <results file> [knobs of the chosen swarm]
set -uo pipefail
cd "$(dirname "$0")/../.."
export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH
unset PYTHONPATH
manager=$1 small=$2 large=$3 briefs=$4 out=$5 best=${6:-"width=1 level=board repairs=3"}
bench() { python -m slm.swarm bench "$@" --manager "$manager" --manager-url http://localhost:8000 --briefs "$briefs" --parallel 32 --projects 8 --out "$out"; }
arms=()
for s in 0 1000 2000; do
  for x in "" "plan=model" "tests=model" "plan=model tests=model"; do arms+=(--arm "swarm $best $x seed=$s"); done
done
knobs="trained=true manager=trained"
bench "${arms[@]}" --worker "$large" --url http://localhost:8001 --knobs "$knobs"
bench "${arms[@]}" --worker "$small" --url http://localhost:8000 --bigger "$large" --bigger-url http://localhost:8001 --knobs "$knobs escalate=7b"
bench "${arms[@]}" --worker "$small" --url http://localhost:8000 --knobs "$knobs"
python -m slm.swarm report --mean "$out"
