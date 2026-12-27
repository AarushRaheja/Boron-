# Status

Last updated 2026-12-27, with the backend swarm scored on 20 new briefs. Update this file in the PR that changes the
picture.

## Works today

- **Backend swarm** (`slm/swarm`, [how it works](SWARM.md), [results](results/2026-12-27-swarm-without-tests.md)): a short brief becomes a FastAPI and
  Postgres backend. On 20 new briefs, from the brief alone, an untrained 9B with the trained 1.5B manager gets 88 of 180 endpoints and 11 of 60
  apps right. The same model as a single agent gets 84 and 10, which is a tie.
- **Pipeline end to end, no model needed.** `uv run slm run --project 0` plans with the gold plan,
  dispatches 13 tasks over 5 dependency levels to oracle specialists, and the integrator passes every
  seam check (18 files written).
- **Tests.** `uv run pytest`: 493 pass, 21 skip on Linux. Two pieces are macOS-only and skipped there:
  `evaluation/tests/test_grading.py` (`sandbox-exec`) and one spend test that writes to `/private/tmp`.
- **Three ways to watch it:** web workbench (`uv run slm ui`), Textual workbench (`uv run slm code`),
  terminal monitor (`cd tui && cargo run --release`). The `tui` monitor was checked against real
  `slm run` traces and real `slm.arch` result rows.
- **Evaluation harness** (`evaluation/`): private benchmark tasks, controls, sandboxed grading, Modal
  spend limit ($20.85 counted from 2026-11-01).

## Not done yet

- **Swarm:** most apps from a new brief still have a wrong endpoint, and the swarm has no proven lead over a single agent. About 17 of 60 endpoints
  pass every check and are wrong. Four of the 20 apps fail because the plan breaks. A fix is in (`slm/swarm/reader.py`, code reads the brief first) but not scored yet. Tests written by small models did not help and are off. Workers run untrained: training
  on our answers made them worse on new briefs, and training on their own passing answers is built but untried.

- **No trained specialists for the web-project task.** The repo's own checklist (README) still has
  data, adapters, manager SFT and results unchecked. L4 added a free-GPU training loop
  (`slm/train/backprop.py`, `notebooks/train_free.ipynb`), but no adapter registry is in the repo.
- **No committed results.** `docs/LAYERS.md` points at `docs/ARCHITECTURE_RESULTS.md`, which was never
  committed. The code refers to recorded `slm.arch` runs (local `qwen3.5:4b` via Ollama), but none of
  their `out/arch` results are in the repo.
- **The headline comparison is open:** manager + specialists vs single generalist vs monolith on
  deliverable pass rate and latency (`PLAN.md`, H1-H3).

## Known caveats (from docs/LAYERS.md)

- Gold artifacts are templates with the entity name swapped in, so specialist training gates will look
  better than the model is.
