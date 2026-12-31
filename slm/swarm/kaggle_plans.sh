#!/usr/bin/env bash
# Planning alone, four ways: the manager as before, with code reading the brief first, with the 9B as backup, and the 9B instead of the manager.
#   bash slm/swarm/kaggle_plans.sh <told|new|said|...> [--show]
set -uo pipefail
cd "$(dirname "$0")/../.."
export PATH=/tmp/swarm/bin:$PATH
unset PYTHONPATH
big=Intel/Qwen3.5-9B-int4-AutoRound a=http://localhost:8000 b=http://localhost:8001
for at in $a $b; do until curl -sf "$at/health" >/dev/null; do sleep 5; done; done
go() { echo "-- $1"; shift; python -m slm.swarm plans "$@"; }
go "manager alone (before)" --briefs "$1" --url $a --no-read "${@:2}"
go "code, then manager" --briefs "$1" --url $a "${@:2}"
go "code, then manager, then 9B" --briefs "$1" --url $a --backup $big --backup-url $b "${@:2}"
go "code, then 9B" --briefs "$1" --manager $big --url $b --no-trained "${@:2}"
