#!/usr/bin/env bash
# What training and serving gpt-oss-20B on two T4s needs, next to kaggle.sh: a venv with Unsloth, llama.cpp built for the T4, and the weights to serve.
# Leaves /tmp/unsloth (venv), /tmp/llama (llama.cpp), /tmp/gptoss.gguf and the command `ossserve <gpu> <port> [adapter folder]`.
set -uo pipefail
uv venv -q /tmp/unsloth --python 3.12
uv pip install -q --python /tmp/unsloth/bin/python unsloth || exit 1
uv pip install -q --python /tmp/unsloth/bin/python --upgrade --no-deps "transformers==4.57.6" "tokenizers>=0.22.0,<=0.23.0" "trl==0.22.2" "torchao>=0.16.0" || exit 1
uv pip install -q --python /tmp/unsloth/bin/python gguf mistral_common sentencepiece
/tmp/unsloth/bin/python -c "import torch, transformers, trl, peft; print('torch', torch.__version__, 'transformers', transformers.__version__, 'trl', trl.__version__, 'peft', peft.__version__)"
( /tmp/unsloth/bin/python -c "
from huggingface_hub import hf_hub_download as get
import os
os.symlink(get('ggml-org/gpt-oss-20b-GGUF', 'gpt-oss-20b-mxfp4.gguf'), '/tmp/gptoss.gguf')"; echo "weights: $?" ) & weights=$!
export PATH=/usr/local/cuda/bin:$PATH
command -v nvcc || { echo "no nvcc, installing"; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq nvidia-cuda-toolkit > /dev/null; }
nvcc --version | tail -n 2
[ -d /tmp/llama ] || git clone -q --depth 1 https://github.com/ggml-org/llama.cpp /tmp/llama
git -C /tmp/llama log -1 --format='llama.cpp %h %cd'
( cmake -S /tmp/llama -B /tmp/llama/build -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=75 -DCMAKE_BUILD_TYPE=Release -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF &&
  cmake --build /tmp/llama/build --target llama-server -j 4 ) > /tmp/llama-build.log 2>&1 || { echo "llama.cpp did not build"; tail -n 25 /tmp/llama-build.log; }
cat > /tmp/ossserve <<'S'
#!/usr/bin/env bash
gpu=$1 port=$2 adapter=${3:-}; extra=()
if [ -n "$adapter" ]; then
  [ -f "$adapter/adapter.gguf" ] || /tmp/unsloth/bin/python /tmp/llama/convert_lora_to_gguf.py --base-model-id unsloth/gpt-oss-20b --outfile "$adapter/adapter.gguf" "$adapter" > "$adapter/convert.log" 2>&1 ||
    { echo "the adapter did not convert"; tail -n 15 "$adapter/convert.log"; exit 1; }
  extra=(--lora "$adapter/adapter.gguf")
fi
CUDA_VISIBLE_DEVICES=$gpu setsid nohup /tmp/llama/build/bin/llama-server -m /tmp/gptoss.gguf --port "$port" -ngl 99 -c 32768 -np 4 --jinja "${extra[@]}" > "/tmp/oss-$port.log" 2>&1 < /dev/null & pid=$!
for _ in $(seq 120); do curl -sf "localhost:$port/health" > /dev/null && { echo "gpt-oss ready on $port $adapter"; exit 0; }; kill -0 $pid 2>/dev/null || break; sleep 5; done
echo "gpt-oss did not start on $port"; tail -n 25 "/tmp/oss-$port.log"; exit 1
S
chmod +x /tmp/ossserve
wait $weights
