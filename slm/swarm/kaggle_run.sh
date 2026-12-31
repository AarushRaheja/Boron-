#!/usr/bin/env bash
# One of Dhruv's six notebooks from start to end: bash slm/swarm/kaggle_run.sh <1 to 6> <results folder>
# Ends with a code other than 0, so that Kaggle shows the notebook as failed, only when there is nothing a later notebook could use.
set -uo pipefail
cd "$(dirname "$0")/../.."
n=$1 root=$2; mkdir -p "$root"
if [ "$n" = 1 ]; then
  bash slm/swarm/kaggle_one.sh "$root"
  (cd "$root" && mkdir -p results-1 && cp -r check CHECK.txt progress*.txt train*.log held-*.log rows/*.jsonl pool-7 results-1/ 2>/dev/null; python3 -m zipfile -c boron-1.zip results-1) 2>/dev/null
else
  bash slm/swarm/kaggle_relay.sh "$n" "$root"
fi
new=$(find "$root/adapters" "$root/adapters2" -name adapter_model.safetensors 2>/dev/null | wc -l)
scores=$(find "$root/results-$n" -name '*-*.jsonl' -size +0 2>/dev/null | wc -l)
if [ "$new" -gt 0 ] || { [ "$n" != 1 ] && [ "$scores" -gt 0 ]; }; then echo "DONE. The file to send back: boron-$n.zip"; exit 0; fi
echo "FAILED: this run made nothing that can be used. Send a screenshot of the lines above. Don't start the next notebook."; exit 1
