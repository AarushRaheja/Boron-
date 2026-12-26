# Status

Last updated 2026-12-26, with the backend swarm. Update this file in the PR that changes the
picture.

## Works today

- **Backend swarm** (`slm/swarm`, [how it works](SWARM.md), [results](results/2026-12-26-backend-swarm.md)): a short brief becomes a FastAPI and
  Postgres backend. On held-out briefs an untrained 9B gets 56 of 63 endpoints and 12 of 18 apps when given the plan and test cases, against
  51 and 9 for the same model as a single agent. From the brief alone, with the trained 1.5B manager: 47 of 63 and 8 of 18.

- **Pipeline end to end, no model needed.** `uv run slm run --project 0` plans with the gold plan,
  dispatches 13 tasks over 5 dependency levels to oracle specialists, and the integrator passes every
  seam check (18 files written).
- **Tests.** `uv run pytest`: 377 pass, 18 skip in Linux CI. Two pieces are macOS-only and skipped there:
  `evaluation/tests/test_grading.py` (`sandbox-exec`) and one spend test that writes to `/private/tmp`.
- **Three ways to watch it:** web workbench (`uv run slm ui`), Textual workbench (`uv run slm code`),
  terminal monitor (`cd tui && cargo run --release`). The `tui` monitor was checked against real
  `slm run` traces and real `slm.arch` result rows.
- **Evaluation harness** (`evaluation/`): private benchmark tasks, controls, sandboxed grading, Modal
  spend limit ($20.85 counted from 2026-11-01).

## Not done yet

- **Swarm:** the tests a small model writes are the weakest link (12 of 18 apps with our cases, 8 with its own). Workers run untrained: training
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
