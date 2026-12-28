#!/usr/bin/env bash
# Two cheap changes, one at a time and then together, for the swarm and for one agent, with the plan given:
#   db=accepts    the database also takes price__gte=5 and order_by="-day", which models write by habit
#   db=told       and the workers are told so
#   restart=true  a repair starts over from the rule and one fact, without the code that failed
# "fresh" are the 20 apps whose failures led to these changes, "new" the 8 whose failures nobody has read.
#   bash slm/swarm/kaggle_cheap.sh <results folder> <port> <model> [seed...]
# SETS=new scores only that set, so two servers can share the work.
set -uo pipefail
cd "$(dirname "$0")/../.."
out=$1 port=$2 model=$3; shift 3
arms=()
for who in "swarm level=board together=true drafts=3 width=1 repairs=3 tests=none" "mono width=1 repairs=3 tests=none"; do
  for what in "" " db=accepts" " db=told" " restart=true" " db=told restart=true"; do arms+=("$who$what"); done
done
for set in ${SETS:-fresh new}; do
  printf '%s\n' "${arms[@]}" | BRIEFS=$set bash slm/swarm/kaggle_arms.sh "$port" "$model" "$out/cheap-$set.jsonl" ${@:-0 1000 2000}
done
