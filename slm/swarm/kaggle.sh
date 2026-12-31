#!/usr/bin/env bash
# One-time setup on a Kaggle notebook (GPU T4 x2, internet on): Postgres, vLLM in its own venv, this package.
# Then: serve <gpu> <port> <model> [vLLM flags], and `python -m slm.swarm bench ...` against that port.
set -euo pipefail
cd "$(dirname "$0")/../.."; . slm/swarm/again.sh
export DEBIAN_FRONTEND=noninteractive
again packages postgresql & apt=$!
again pip install -q uv
[ -n "${NO_VLLM:-}" ] || { again uv venv -q /tmp/vllm --clear --python 3.12 && again uv pip install -q --python /tmp/vllm/bin/python vllm hf_transfer; } & vllm=$!  # NO_VLLM=1 saves eight minutes
again uv venv -q /tmp/swarm --clear --python 3.13 && again uv pip install -q --python /tmp/swarm/bin/python -e . fastapi uvicorn asyncpg & self=$!
wait $apt; wait $vllm; wait $self
[ -n "${NO_VLLM:-}" ] || again uv pip install -q --python /tmp/vllm/bin/python peft bitsandbytes typer httpx pydantic  # the same venv trains
service postgresql stop >/dev/null 2>&1 || true
[ -n "${NO_VLLM:-}" ] || /tmp/vllm/bin/python -c "import vllm; print('vllm', vllm.__version__)"
cat > /tmp/serve <<'S'
#!/usr/bin/env bash
gpu=$1 port=$2 model=$3; shift 3
CUDA_VISIBLE_DEVICES=$gpu nohup /tmp/vllm/bin/vllm serve "$model" --port "$port" --dtype half --max-model-len 8192 \
  --gpu-memory-utilization 0.92 --max-num-seqs 64 --enable-prefix-caching --enable-prompt-tokens-details "$@" > "/tmp/serve-$port.log" 2>&1 & pid=$!
for _ in $(seq 240); do curl -sf "localhost:$port/health" >/dev/null && { echo "$model ready on $port"; exit 0; }; kill -0 $pid 2>/dev/null || break; sleep 5; done
cp "/tmp/serve-$port.log" "/tmp/serve-failed-$(basename "$model").log"  # the next model writes to the same file
grep -v 'Traceback' "/tmp/serve-$port.log" | grep -E 'Error|error:|Exception|out of memory|not support' | cut -c1-600 | awk '!seen[$0]++' | head -n 20; tail -n 5 "/tmp/serve-$port.log"; exit 1
S
chmod +x /tmp/serve
# Kaggle's container allows no namespaces. The notebook VM is thrown away afterwards and holds nothing of ours.
export SLM_SANDBOX=off
/tmp/swarm/bin/python -m slm.swarm bench --arm reference --arm null --out /tmp/controls.jsonl
