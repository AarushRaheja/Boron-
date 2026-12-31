#!/usr/bin/env bash
# Complete systems, from the brief to the finished app, with gpt-oss-20B as it comes. One committed run on two T4s, everything ends up in one zip.
#   bash slm/swarm/kaggle_systems.sh <results folder> [system ...]
# Ollama keeps one or two models in memory and swaps them by itself. Systems run one after the other, so a time limit costs the last ones only.
set -uo pipefail
cd "$(dirname "$0")/../.."
root=$1; shift; out=$root/boron-systems; mkdir -p "$out"; todo=${*:-lean small evolving team team27}
at=http://127.0.0.1:11500 limit=$((SECONDS + ${LIMIT_MIN:-480} * 60))
say() { echo "$(date +%H:%M) $*" | tee -a "$out/progress.txt"; }
finish() { tail -n 400 /tmp/ollama.log > "$out/ollama.log" 2>/dev/null; (cd "$root" && python3 -m zipfile -c boron-systems.zip boron-systems) && say "DONE. The one file to send back: boron-systems.zip"; }
trap finish EXIT
git log -1 --format='code %H' | tee "$out/progress.txt"
if [ -z "${SKIP_SETUP:-}" ]; then
  [ "$(nvidia-smi -L | wc -l)" -ge 2 ] || { say "STOPPED: choose the accelerator 'GPU T4 x2' and run it again"; exit 1; }
  say "setting up, about five minutes"
  { export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq && apt-get install -y -qq postgresql zstd pciutils > /dev/null; service postgresql stop || true
    pip install -q uv && uv venv -q /tmp/swarm --python 3.13 && uv pip install -q --python /tmp/swarm/bin/python -e . fastapi uvicorn asyncpg
    curl -fsSL https://ollama.com/install.sh | sh; } > "$out/setup.log" 2>&1
  command -v ollama > /dev/null || { say "STOPPED: Ollama did not install"; tail -n 20 "$out/setup.log"; exit 1; }
  export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH; unset PYTHONPATH
fi
python -m slm.swarm bench --arm reference --briefs fresh --out "$out/controls.jsonl" 2>&1 | grep endpoints | cut -c1-200 | tee -a "$out/progress.txt"
grep -q "endpoints 60/60" "$out/progress.txt" || { say "STOPPED: the correct answers do not pass here, so no score could be trusted"; exit 1; }

export OLLAMA_HOST=127.0.0.1:11500
OLLAMA_NUM_PARALLEL=4 OLLAMA_CONTEXT_LENGTH=10240 OLLAMA_KEEP_ALIVE=-1 OLLAMA_MAX_LOADED_MODELS=2 OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 OLLAMA_MODELS=/tmp/ollama \
  setsid ollama serve > /tmp/ollama.log 2>&1 < /dev/null &
for _ in $(seq 60); do curl -sf $at/api/version > /dev/null && break; sleep 1; done
for m in gpt-oss:20b qwen3.5:9b qwen3.8:27b-q4_K_M mistral-small:24b-instruct-2501-q4_K_M; do
  say "fetching $m"; timeout 40m ollama pull "$m" > /tmp/pull.log 2>&1 < /dev/null || { say "$m could not be fetched"; [ "$m" = gpt-oss:20b ] && exit 1; }
done
# who plays which part: the lead does everything that is not named here. `person` is the test's stand-in for whoever ordered the app, not a part of the system.
models() {  # <second coder> <teacher> <system>
  python - "$1" "$2" > "$out/models-$3.json" <<'P'
import json, sys
at = "http://127.0.0.1:11500"
serve = {"gptoss": {"name": "gpt-oss:20b", "url": at, "sampling": {"reasoning_effort": "low"}}, "qwen9": {"name": "qwen3.5:9b", "url": at, "sampling": {"reasoning_effort": "none"}},
         "qwen27": {"name": "qwen3.8:27b-q4_K_M", "url": at, "sampling": {"reasoning_effort": "none"}}, "mistral": {"name": "mistral-small:24b-instruct-2501-q4_K_M", "url": at}}
roles = {"lead": "gptoss", "person": "qwen27", "second": sys.argv[1], "teacher": sys.argv[2]}
if sys.argv[2] == "qwen27":
    roles |= {"manager": "qwen27", "judge": "qwen27"}
print(json.dumps({"serve": serve, "roles": roles}))
P
}
models qwen9 gptoss lean; models qwen9 gptoss small; models qwen9 gptoss evolving; models mistral qwen27 team; models qwen27 qwen27 team27
export SLM_ROOM=800
for briefs in ${BRIEFS:-fresh said}; do
  for sys in $todo; do
    left=$((limit - SECONDS)); [ $left -gt 300 ] || { say "time limit, $sys on $briefs not started"; continue; }
    say "$sys on $briefs starts"
    timeout $left python -m slm.swarm.bench.pipeline "$sys" "$out/$sys-$briefs.jsonl" --models "$out/models-$sys.json" --briefs "$briefs" --only "${ONLY:-}" --parallel 4 > "$out/$sys-$briefs.log" 2>&1 < /dev/null
    say "$sys on $briefs ended with code $? (0 is finished, 124 is the time limit)"
    sed -n '/^{/,$p' "$out/$sys-$briefs.log" | tee -a "$out/progress.txt"
    grep -E '^[a-z_]+ [01]{3} ' "$out/$sys-$briefs.log" | cut -d' ' -f1,2 | tr '\n' ' '; echo
  done
done
