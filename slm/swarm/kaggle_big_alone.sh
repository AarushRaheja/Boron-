#!/usr/bin/env bash
# The 27B from the brief alone: it plans and writes, under the settings gpt-oss-20B and the 9B had in kaggle_oss.sh. It takes both T4s.
# First the 20 studied apps, then the everyday wording and the 8 newer apps (all practice sets), last the swarm on the 20.
#   bash slm/swarm/kaggle_big_alone.sh <results folder>
set -uo pipefail
cd "$(dirname "$0")/../.."
out=$1 model=RedHatAI/Qwen3.8-27B-INT4
mkdir -p "$out"
say() { echo "$(date +%H:%M) $*" | tee -a "$out/progress.txt"; }
finish() {
  tail -n 200 /tmp/serve-8003.log > "$out/serve-8003.log" 2>/dev/null
  for f in fresh said new swarm; do [ -s "$out/big-$f.jsonl" ] && { echo "== $f"; python -m slm.swarm report "$out/big-$f.jsonl" --mean; }; done 2>/dev/null | tee "$out/summary.txt"
  python -m slm.swarm.bench.bits $(ls "$out"/big-*.jsonl 2>/dev/null) 2>/dev/null
  say "end"
}

git log -1 --format='code %H' | tee -a "$out/progress.txt"
[ "$(nvidia-smi -L | wc -l)" -ge 2 ] || { say "STOPPED: this needs the accelerator 'GPU T4 x2'"; exit 1; }
bash slm/swarm/kaggle.sh > "$out/setup.log" 2>&1 || { say "STOPPED: the setup failed"; tail -n 20 "$out/setup.log"; exit 1; }
export SLM_SANDBOX=off PATH=/tmp/swarm/bin:$PATH; unset PYTHONPATH
trap finish EXIT
setsid /tmp/serve 0,1 8003 $model --tensor-parallel-size 2 --max-model-len 12288 --max-num-seqs 16 --kv-cache-dtype float16 \
  --limit-mm-per-prompt '{"image":0,"video":0}' > "$out/gpu.log" 2>&1 || { say "STOPPED: $model did not start"; tail -n 20 "$out/gpu.log"; exit 1; }
say "$model answers"

alone="tests=none db=told max_tokens=1500 plan=model planner=worker"
ends=$((SECONDS + ${LIMIT_MIN:-150} * 60))
run() {  # <briefs> <name> <arm>
  printf '%s\n' "$3" | BRIEFS=$1 timeout $((ends - SECONDS > 1 ? ends - SECONDS : 1)) bash slm/swarm/kaggle_arms.sh 8003 $model "$out/big-$2.jsonl" 0 1000 2000 > "$out/$2.log" 2>&1
  say "$2: $?"
  [ -s "$out/big-$2.jsonl" ] && python -m slm.swarm report "$out/big-$2.jsonl" --mean 2>/dev/null
}
mono="mono width=1 repairs=3 $alone"
run fresh fresh "$mono"; run said said "$mono"; run new new "$mono"
run fresh swarm "swarm level=board together=true drafts=3 width=1 repairs=3 $alone"
