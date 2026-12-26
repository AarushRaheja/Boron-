#!/usr/bin/env bash
# Trains a worker and a manager LoRA, side by side on two T4s, then scores them. Needs kaggle.sh first.
# TEACH=loras-worker: a second round, with repair examples from the adapter already being served on :8000. Use another START.
# Run it again after a failure: finished steps are kept.
# MANAGER_GPU=0 trains the manager after the worker, which leaves the second GPU free for something else.
#   nohup bash slm/swarm/kaggle_train.sh Qwen/Qwen2.5-Coder-1.5B-Instruct /kaggle/working/loras > /tmp/train.log 2>&1 &
set -uo pipefail
cd "$(dirname "$0")/../.."
export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH
unset PYTHONPATH
base=$1 out=$2 name=$(basename "$2") train="/tmp/vllm/bin/python -m slm.swarm train $1"
mkdir -p "$out"
say() { echo "[$(date +%H:%M:%S)] $*"; }

have() { [ -e "$1/adapter_model.safetensors" ]; }

if [ ! -e "$out/write.done" ]; then
  curl -sf localhost:8000/health >/dev/null || /tmp/serve 0 8000 "$base" || exit 1
  python -m slm.swarm train-data --rules "${RULES:-4000}" --start "${START:-0}" --check 800 \
    --model "${TEACH:-$base}" ${TEACH:+--trained} --url http://localhost:8000 --out "$out/write.jsonl" || exit 1
  touch "$out/write.done"; say "worker data ready"
fi
pkill -f "vllm serve.*--port 8000"; sleep 15
(have "$out/worker" || CUDA_VISIBLE_DEVICES=0 $train "$out/worker" --data "$out/write.jsonl" --minutes "${WORKER_MINUTES:-50}" > "$out/worker.log" 2>&1) & worker=$!
(have "$out/manager" && exit
  python -m slm.swarm train-data --manager --rules 3000 --start "${START:-0}" --check 1500 --out "$out/plan.jsonl" && say "manager data ready"
  if [ "${MANAGER_GPU:-1}" = 0 ]; then while kill -0 $worker 2>/dev/null; do sleep 5; done; fi
  CUDA_VISIBLE_DEVICES=${MANAGER_GPU:-1} $train "$out/manager" --data "$out/plan.jsonl" --minutes "${MANAGER_MINUTES:-40}" > "$out/manager.log" 2>&1) & manager=$!
wait $worker; have "$out/worker" || { tail -n 3 "$out/worker.log"; say "worker training failed"; exit 1; }
say "worker trained"
wait $manager; have "$out/manager" || { tail -n 3 "$out/manager.log"; say "manager training failed"; exit 1; }
say "manager trained"

/tmp/serve 0 8000 "$base" --enable-lora --max-lora-rank 32 --lora-modules "$name-worker=$out/worker" "$name-manager=$out/manager" || exit 1
bench() { python -m slm.swarm bench "$@" --worker $name-worker --manager $name-manager --url http://localhost:8000 --manager-url http://localhost:8000 \
  --parallel 32 --projects 8 --out "$out/dev.jsonl"; }
bench --arm "swarm width=1 level=board repairs=0" --arm "swarm width=4 level=board repairs=1" --arm "swarm width=8 level=board repairs=1" --knobs trained=true
bench --grid end-to-end --knobs "trained=true manager=trained"
say "done"
