# The backend swarm

`slm/swarm` turns a short brief into a running FastAPI and Postgres backend, using only small models. A manager plans, workers
write one function each, and code decides what is kept by running it.

```
brief ─► manager ─► plan ─► scaffold (plain code: tables, sign-in, create/read/update/delete, per-user isolation)
                     │
                     ├─► tester: test cases for each rule, written before any code exists
                     │
                     └─► board ◄──► workers: one function per rule, side by side
                                      │
                                      └─► sandbox: the real app on a real Postgres ─► keep, retry or hand to a bigger model
```

## Who does what

| Part | Model? | Job | File |
|---|---|---|---|
| Manager | yes | Brief to plan: things, fields, operations. Code checks the plan and sends back the exact problem. | `manager.py` |
| Tester | yes | A few cases per rule. Cases that contradict the plan or the rule are thrown out by code. | `manager.py` |
| Scaffold | no | Everything that is the same in every backend. It costs no tokens and is never wrong in a new way. | `scaffold.py`, `runtime/` |
| Workers | yes | One async function per rule, against a five-method `db`. | `worker.py` |
| Board | no | What workers share: tables, signatures, code that passed, errors others hit. | `board.py` |
| Engine | no | Starts whatever is ready, adds workers after a failure, stops when a check passes. | `engine.py` |
| Sandbox | no | Boots each candidate with its own database and no network, and answers with facts. | `sandbox.py`, `checks.py` |

## How workers communicate

They don't chat. They leave finished work and errors on the board, and each prompt is built from it. `level` sets how much:

| level | a worker reads |
|---|---|
| `none` | its rule and its own table |
| `contract` | every table, and the signatures and rules of the shared calculations it may call |
| `board` | plus the code of those calculations once it passed, and errors other workers hit |
| `chat` | plus everyone's current code and a teammate's review of its draft |

## What happens to one rule

1. One worker answers greedily. If every check passes, that is the only call.
2. If not, more workers try independently, up to `width` in all. The best result is kept; ties go to the behaviour most agree on.
3. Then `repairs` rounds show a worker the best code and what running it did ("With order {...}: expected total = 30, got 0").
4. With `bigger` set, only what is still failing goes to the larger model.

`together` starts with one call that drafts every function, and sends workers only to what failed. Passing code is never overwritten.

Mistakes that have one possible fix are fixed by code, not by another call: a missing `await`, `today = today()`, a returned row
that is out of date, a plan input called `id`.

## Use it

```
uv sync                                   # needs Postgres 14 or newer installed; it starts its own temporary server
llama-server -m model.gguf --port 8080    # or vLLM, Ollama, OpenRouter: anything OpenAI-compatible
uv run slm swarm build brief.txt --out out/shop
uv run slm swarm bench --grid communication --worker my-model
uv run slm swarm report out/swarm/results.jsonl
```

A brief is one statement per line: what it is, each thing with its fields, and each rule. See `slm/swarm/bench/dev.py` for eight.

## Train it

`slm swarm train-data` composes practice rules at random from small parts, in 35 domains that don't appear in the benchmark. Each
part is a sentence and the code that does it. Every solution is run on random situations first, and what it answered becomes the
checks. With `--model`, the model's own failures on those rules become repair examples. `--manager` makes plan and test-case
examples instead. `slm swarm train` trains a LoRA on one free Kaggle T4; `slm/swarm/kaggle.sh` sets the notebook up.

## The benchmark

Eight briefs for tuning (`bench/dev.py`) and six held out (`bench/heldout.py`). A project works only if every operation passes its
hidden tests and the basic endpoints, sign-in and isolation tests pass too. The reference code passes all 14; an empty project
passes no operation. Workers see a few public examples, never the hidden tests.
