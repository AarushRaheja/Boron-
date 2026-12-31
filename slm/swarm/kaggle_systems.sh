#!/usr/bin/env bash
# Complete systems, from the brief to the finished app, with gpt-oss-20B as it comes. One committed run on two T4s, everything ends up in one zip.
#   bash slm/swarm/kaggle_systems.sh <results folder> [system ...]
# With ADAPTERS="lead=/path tester=/path action=/path list=/path amount=/path" (any of them) gpt-oss runs in llama.cpp with those trained add-ons, and
# kaggle_oss_setup.sh must have run. One server holds all of them and every request names its own. LLAMA=1 does the same without any add-on, for a fair
# "before". NAME is the folder for the results, SEED the round.
# Ollama keeps one or two models in memory and swaps them by itself. Systems run one after the other, so a time limit costs the last ones only.
set -uo pipefail
cd "$(dirname "$0")/../.."; . slm/swarm/again.sh
root=$1; shift; out=$root/${NAME:-boron-systems}; mkdir -p "$out"; todo=${*:-lean small evolving team team27}
install_ollama() { fetch https://ollama.com/install.sh /tmp/ollama.sh && timeout 20m sh /tmp/ollama.sh && command -v ollama; }
at=http://127.0.0.1:11500 limit=$((SECONDS + ${LIMIT_MIN:-480} * 60))
say() { echo "$(date +%H:%M) $*" | tee -a "$out/progress.txt"; }
finish() { tail -n 400 /tmp/ollama.log > "$out/ollama.log" 2>/dev/null; (cd "$root" && python3 -m zipfile -c "${ZIP:-boron-systems}.zip" "${NAME:-boron-systems}") && say "DONE. The one file to send back: ${ZIP:-boron-systems}.zip"; }
trap finish EXIT
git log -1 --format='code %H' | tee "$out/progress.txt"
if [ -z "${SKIP_SETUP:-}" ]; then
  [ "$(nvidia-smi -L | wc -l)" -ge 2 ] || { say "STOPPED: choose the accelerator 'GPU T4 x2' and run it again"; exit 1; }
  say "setting up, about five minutes"
  { export DEBIAN_FRONTEND=noninteractive
    again packages postgresql zstd pciutils; service postgresql stop || true
    again pip install -q uv && { [ -x /tmp/swarm/bin/python ] || again uv venv -q /tmp/swarm --clear --python 3.13; } && again uv pip install -q --python /tmp/swarm/bin/python -e . fastapi uvicorn asyncpg
    command -v ollama || again install_ollama; } > "$out/setup.log" 2>&1
  command -v ollama > /dev/null || { say "STOPPED: Ollama did not install"; tail -n 20 "$out/setup.log"; exit 1; }
  export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH; unset PYTHONPATH
fi
python -m slm.swarm bench --arm reference --briefs fresh --out "$out/controls.jsonl" 2>&1 | grep endpoints | cut -c1-200 | tee -a "$out/progress.txt"
grep -q "endpoints 60/60" "$out/progress.txt" || { say "STOPPED: the correct answers do not pass here, so no score could be trusted"; exit 1; }

export OLLAMA_HOST=127.0.0.1:11500
OLLAMA_NUM_PARALLEL=4 OLLAMA_CONTEXT_LENGTH=10240 OLLAMA_KEEP_ALIVE=-1 OLLAMA_MAX_LOADED_MODELS=2 OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 OLLAMA_MODELS=/tmp/ollama \
  setsid ollama serve > /tmp/ollama.log 2>&1 < /dev/null &
for _ in $(seq 60); do curl -sf $at/api/version > /dev/null && break; sleep 1; done
# The Small team's second coder. On the 20 studied apps Gemma was right 16 times out of 180 where gpt-oss was wrong, the 9B 2 times.
small=${SMALL_SECOND:-gemma12}
case $small in gemma12) small_tag=gemma4:12b ;; qwen9) small_tag=qwen3.5:9b ;; *) say "SMALL_SECOND is gemma12 or qwen9"; exit 1 ;; esac
say "second coder of the Small team: $small_tag"
# only what these systems use: the 27B also plays whoever ordered the app, and with trained add-ons gpt-oss comes from llama.cpp
[ -n "${ADAPTERS:-}" ] && LLAMA=1
want=; [ -n "${LLAMA:-}" ] || want=gpt-oss:20b
[[ " $todo " == *" small "* ]] && want="$want $small_tag"
[[ " $todo " =~ \ (small|team|team27)\  ]] && want="$want qwen3.8:27b-q4_K_M"
[[ " $todo " == *" team "* ]] && want="$want mistral-small:24b-instruct-2501-q4_K_M"
for m in $want; do
  say "fetching $m"; TRIES=4 again timeout 40m ollama pull "$m" > /tmp/pull.log 2>&1 < /dev/null || { say "$m could not be fetched"; [ "$m" = gpt-oss:20b ] && exit 1; }
done
if [ "$small" = gemma12 ] && [[ " $todo " == *" small "* ]]; then
  if timeout 10m curl -sf $at/v1/chat/completions -H 'Content-Type: application/json' -d '{"model":"gemma4:12b","reasoning_effort":"none","max_tokens":20,"messages":[{"role":"user","content":"Say yes."}]}' | grep -q '"content":"[^"]'; then
    say "Gemma answers"; ollama stop gemma4:12b
  else
    say "Gemma does not answer, the Small team goes on with the 9B. Compare it with untrained-a then, not with untrained-b"; small=qwen9; timeout 40m ollama pull qwen3.5:9b > /tmp/pull.log 2>&1 < /dev/null
  fi
fi
if [ -n "${LLAMA:-}" ]; then
  files= ids= n=0
  for a in ${ADAPTERS:-}; do
    dir=${a#*=}
    [ -f "$dir/adapter.gguf" ] || TRIES=3 again /tmp/unsloth/bin/python ${LLAMA_CONVERT:-/tmp/llama/convert_lora_to_gguf.py} --base-model-id unsloth/gpt-oss-20b --outfile "$dir/adapter.gguf" "$dir" > "$out/convert-${a%%=*}.log" 2>&1 ||
      { say "STOPPED: the add-on for ${a%%=*} did not convert"; tail -n 15 "$out/convert-${a%%=*}.log"; exit 1; }
    files="$files${files:+,}$dir/adapter.gguf"; ids="$ids ${a%%=*}=$n"; n=$((n + 1))
  done
  cat > /tmp/gptoss-start <<S
#!/usr/bin/env bash
curl -s $at/api/ps | grep -o '"name":"[^"]*"' | cut -d'"' -f4 | while read -r m; do OLLAMA_HOST=127.0.0.1:11500 ollama stop "\$m"; done
CUDA_VISIBLE_DEVICES=0 exec ${LLAMA_SERVER:-/tmp/llama/build/bin/llama-server} -m /tmp/gptoss.gguf --port 8100 -ngl 99 -c 32768 -np 4 --kv-unified --jinja ${files:+--lora $files --lora-init-without-apply} >> /tmp/oss-8100.log 2>&1
S
  chmod +x /tmp/gptoss-start
  hello='{"max_tokens":300,"messages":[{"role":"user","content":"Say yes."}]}'
  [ -z "$files" ] || hello='{"max_tokens":300,"messages":[{"role":"user","content":"Say yes."}],"lora":[{"id":0,"scale":1.0}]}'
  answers() {  # does it start, and does it answer with an add-on on?
    local ok=1; setsid /tmp/gptoss-start & local pid=$!
    for _ in $(seq 200); do curl -sf 127.0.0.1:8100/health > /dev/null && { ok=0; break; }; kill -0 $pid 2>/dev/null || break; sleep 3; done
    [ $ok = 0 ] && { timeout 5m curl -sf 127.0.0.1:8100/v1/chat/completions -H 'Content-Type: application/json' -d "$hello" | grep -q '"content"' || ok=1; }
    pkill -f "port 8100"; sleep 5; return $ok
  }
  answers || { say "gpt-oss did not answer, trying again with simpler settings"; tail -n 8 /tmp/oss-8100.log; sed -i 's/ --lora-init-without-apply//; s/ --kv-unified//; s/-c 32768/-c 24576/' /tmp/gptoss-start; answers; } ||
    { say "STOPPED: gpt-oss does not run with these add-ons"; tail -n 25 /tmp/oss-8100.log; exit 1; }
  export LORAS=$ids LLAMA; say "trained add-ons:$ids"
fi
# who plays which part: the lead does everything that is not named here. `person` is the test's stand-in for whoever ordered the app, not a part of the system.
models() {  # <second coder> <teacher> <system>
  python - "$1" "$2" > "$out/models-$3.json" <<'P'
import json, os, sys
at = "http://127.0.0.1:11500"
serve = {"gptoss": {"name": "gpt-oss:20b", "url": at, "sampling": {"reasoning_effort": "low"}}, "qwen9": {"name": "qwen3.5:9b", "url": at, "sampling": {"reasoning_effort": "none"}},
         "qwen27": {"name": "qwen3.8:27b-q4_K_M", "url": at, "sampling": {"reasoning_effort": "none"}}, "gemma12": {"name": "gemma4:12b", "url": at, "sampling": {"reasoning_effort": "none"}}, "mistral": {"name": "mistral-small:24b-instruct-2501-q4_K_M", "url": at}}
roles = {"lead": "gptoss", "person": "qwen27", "second": sys.argv[1], "teacher": sys.argv[2]}
if sys.argv[2] == "qwen27":
    roles |= {"manager": "qwen27", "judge": "qwen27"}
loras = dict(x.split("=") for x in os.environ.get("LORAS", "").split())
if os.environ.get("LLAMA"):
    # A 27B or a 24B needs the room gpt-oss sits in, so then the models take turns. The 9B and the 12B fit beside it.
    turns = sys.argv[1] not in ("qwen9", "gemma12") or sys.argv[2] == "qwen27"
    base = {"url": "http://127.0.0.1:8100", "start": "exec /tmp/gptoss-start"}
    def on(which): return {"reasoning_effort": "low"} | ({"lora": [{"id": int(n), "scale": float(r == which)} for r, n in loras.items()]} if loras else {})
    serve["gptoss"] = base | {"sampling": on("lead"), "group": "gptoss"}
    # planning, asking and judging were never trained, so they get gpt-oss as it comes
    serve["gptoss-plain"] = base | {"sampling": on(""), "group": "gptoss"}
    for r in ("interviewer", "planner", "planner_order", "planner_rows", "planner_values", "solver", "judge", "manager", "teacher"):
        if roles.get(r, "gptoss") == "gptoss":
            roles[r] = "gptoss-plain"
    for r in loras:
        if r != "lead":
            serve[f"gptoss-{r}"] = base | {"sampling": on(r), "group": "gptoss"}
            roles[r] = f"gptoss-{r}"
    for n in ("qwen9", "gemma12", "qwen27", "mistral"):
        if turns or n not in ("qwen9", "gemma12"):
            serve[n] |= {"start": "exec sleep infinity", "group": "ollama"}
print(json.dumps({"serve": serve, "roles": roles}))
P
}
for sys in alone lean small evolving; do models "$small" gptoss $sys; done
models mistral qwen27 team; models qwen27 qwen27 team27
export SLM_ROOM=800
for briefs in ${BRIEFS:-fresh said}; do
  for sys in $todo; do
    left=$((limit - SECONDS)); [ $left -gt 300 ] || { say "time limit, $sys on $briefs not started"; continue; }
    say "$sys on $briefs starts"
    timeout $left python -m slm.swarm.bench.pipeline "$sys" "$out/$sys-$briefs.jsonl" --models "$out/models-$sys.json" --briefs "$briefs" --only "${ONLY:-}" --parallel 4 --seed "${SEED:-0}" > "$out/$sys-$briefs.log" 2>&1 < /dev/null
    say "$sys on $briefs ended with code $? (0 is finished, 124 is the time limit)"
    sed -n '/^{/,$p' "$out/$sys-$briefs.log" | tee -a "$out/progress.txt"
    grep -E '^[a-z_]+ [01]{3} ' "$out/$sys-$briefs.log" | cut -d' ' -f1,2 | tr '\n' ' '; echo
  done
done
