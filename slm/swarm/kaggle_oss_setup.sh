#!/usr/bin/env bash
# What training and serving gpt-oss-20B on two T4s needs, next to kaggle.sh: a venv with Unsloth, llama.cpp, and the weights to serve.
# Leaves /tmp/unsloth (venv), /tmp/llama (llama.cpp), /tmp/gptoss.gguf and the command `ossserve <gpu> <port> [adapter folder]`; with SLOTS=12 it answers 12 questions at a time out of one shared memory, not 4.
set -uo pipefail
uv venv -q /tmp/unsloth --python 3.12
# one call for all of them: installed one after the other, they end up with versions that don't fit together
uv pip install -q --python /tmp/unsloth/bin/python "unsloth==2026.12.18" "transformers==4.57.6" "trl==0.22.2" "torchao>=0.16.0" gguf mistral_common sentencepiece || exit 1
/tmp/unsloth/bin/python -c "import torch, transformers, trl, peft; print('torch', torch.__version__, 'transformers', transformers.__version__, 'trl', trl.__version__, 'peft', peft.__version__)"
( /tmp/unsloth/bin/python -c "
from huggingface_hub import hf_hub_download as get
import os
os.symlink(get('ggml-org/gpt-oss-20b-GGUF', 'gpt-oss-20b-MXFP4.gguf'), '/tmp/gptoss.gguf')"; echo "weights: $?" ) & weights=$!
# llama.cpp ready-made: Ubuntu's compiler for the GPU is too old to build it
[ -d /tmp/llama ] || git clone -q --depth 1 https://github.com/ggml-org/llama.cpp /tmp/llama  # for convert_lora_to_gguf.py
mkdir -p /tmp/mm /tmp/llama/build/bin
curl -fsSL https://conda.anaconda.org/conda-forge/linux-64/micromamba-2.10.0-1.tar.bz2 | python3 -c "import sys, tarfile; tarfile.open(fileobj=sys.stdin.buffer, mode='r|bz2').extractall('/tmp/mm')"
CONDA_OVERRIDE_CUDA=12.9 /tmp/mm/bin/micromamba create -y -q -r /tmp/mm/root -p /tmp/lc -c conda-forge --override-channels 'llama.cpp=13842=cuda129*' 2>&1 | tail -n 5
printf '#!/usr/bin/env bash\nexec /tmp/lc/bin/llama-server --device CUDA0 "$@"\n' > /tmp/llama/build/bin/llama-server; chmod +x /tmp/llama/build/bin/llama-server
[ -x /tmp/lc/bin/llama-server ] || { echo "no llama.cpp"; exit 1; }
/tmp/lc/bin/llama-server --version 2>&1 | tail -n 3
cat > /tmp/ossserve <<'S'
#!/usr/bin/env bash
gpu=$1 port=$2 adapter=${3:-}; extra=(-np 4); [ -n "${SLOTS:-}" ] && extra=(-np "$SLOTS" --kv-unified)
if [ -n "$adapter" ]; then
  [ -f "$adapter/adapter.gguf" ] || /tmp/unsloth/bin/python /tmp/llama/convert_lora_to_gguf.py --base-model-id unsloth/gpt-oss-20b --outfile "$adapter/adapter.gguf" "$adapter" > "$adapter/convert.log" 2>&1 ||
    { echo "the adapter did not convert"; tail -n 15 "$adapter/convert.log"; exit 1; }
  extra+=(--lora "$adapter/adapter.gguf")
fi
CUDA_VISIBLE_DEVICES=$gpu setsid nohup /tmp/llama/build/bin/llama-server -m /tmp/gptoss.gguf --port "$port" -ngl 99 -c 32768 --jinja "${extra[@]}" > "/tmp/oss-$port.log" 2>&1 < /dev/null & pid=$!
for _ in $(seq 120); do curl -sf "localhost:$port/health" > /dev/null && { echo "gpt-oss ready on $port $adapter"; exit 0; }; kill -0 $pid 2>/dev/null || break; sleep 5; done
echo "gpt-oss did not start on $port"; tail -n 25 "/tmp/oss-$port.log"; exit 1
S
chmod +x /tmp/ossserve
wait $weights
[ -s /tmp/gptoss.gguf ] || { echo "the weights to serve did not arrive"; exit 1; }
