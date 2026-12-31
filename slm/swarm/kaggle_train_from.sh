#!/usr/bin/env bash
# A training on the parts that notebooks of this same Kaggle account collected, without moving any file.
#   bash slm/swarm/kaggle_train_from.sh T1|T2|T3|T4 <results folder> <owner/notebook/versions/4> ...
# T2 falls back to T1 when the parts hold too few rows for a tester. The parts and the rows are left in the results folder.
set -uo pipefail
cd "$(dirname "$0")/../.."
export UV_VENV_CLEAR=1  # the setup runs twice
t=$1 out=$2; shift 2; mkdir -p "$out" /tmp/parts
python3 - "$@" <<'P' || { echo "STOPPED: a part could not be read"; exit 1; }
import os, sys
import kagglehub
for i, name in enumerate(sys.argv[1:]):
    path = kagglehub.notebook_output_download(name)
    print(name, path, sorted(os.listdir(path)))
    os.symlink(path, f"/tmp/parts/{i}")
P
NO_VLLM=1 bash slm/swarm/kaggle.sh > "$out/setup-first.log" 2>&1 || { echo "STOPPED: the setup failed"; tail -n 20 "$out/setup-first.log"; exit 1; }
( unset PYTHONPATH; PATH=/tmp/swarm/bin:$PATH bash slm/swarm/train/merge.sh /tmp/parts "$out/rows" ) || exit 1
[ "$t" = T2 ] && [ "$(wc -l < "$out/rows/tester.jsonl")" -lt "${TESTER_ROWS:-25}" ] && { echo "too few tester rows, so T1"; t=T1; }
ROWS=$out/rows bash slm/swarm/kaggle_train.sh "$t" "$out"; code=$?
(cd "$out" && python3 -m zipfile -c rows.zip rows)
exit $code
