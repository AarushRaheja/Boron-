#!/usr/bin/env bash
# Joins what kaggle_pool.sh collected into the rows that the trainings read.
#   bash slm/swarm/train/merge.sh <folder with pool-1.zip, pool-2.zip ... or their unpacked folders, at any depth> <rows folder>
set -euo pipefail
from=$(realpath "$1") to=$(realpath -m "$2") all=$(mktemp -d)
cd "$(dirname "$0")/../../.."
find -L "$from" -type f -name 'pool-[0-9]*.zip' | while read -r z; do python3 -m zipfile -e "$z" "$(mktemp -d "$all/zip-XXXX")"; done
for kind in pool again tests; do  # the same part can be there twice, packed and unpacked: equal lines count once
  find -L "$from" "$all" -path "*pool-[0-9]*/$kind-[01].jsonl" -print0 | sort -z | xargs -0 -r cat | LC_ALL=C sort -u > "$all/$kind.jsonl"
  echo "$kind: $(wc -l < "$all/$kind.jsonl") apps"
done
[ -s "$all/pool.jsonl" ] || { echo "no parts under $from"; exit 1; }
"${PYTHON:-python}" -m slm.swarm.train.pool score "$all/pool.jsonl"
"${PYTHON:-python}" -m slm.swarm.train.pool rows "$all/pool.jsonl" "$all/again.jsonl" "$to" --tests "$all/tests.jsonl"
