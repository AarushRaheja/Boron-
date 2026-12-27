# The backend swarm

`slm/swarm` turns a short brief into a running FastAPI and Postgres backend, using only small models. A manager plans, workers
write one function each, and code decides what is kept by running it.

```
brief ─► reader (plain code) ─► manager, only for lines told in free words ─► plan
                                                                               │
          scaffold (plain code: tables, sign-in, create/read/update/delete, per-user isolation)
                     │
                     ├─► tester (off by default): test cases for each rule, written before any code exists
                     │
                     └─► board ◄──► workers: one function per rule, side by side
                                      │
                                      └─► sandbox: the real app on a real Postgres ─► keep, retry or hand to a bigger model
```

## Who does what

| Part | Model? | Job | File |
|---|---|---|---|
| Reader | no | Reads what the brief states outright, for no tokens. A brief in the usual format needs no manager. | `reader.py` |
| Manager | yes | Plans the lines told in free words. What the reader found always wins. Code checks the plan and sends back the exact problem. | `manager.py` |
| Tester | yes, off | A few cases per rule. Cases that contradict the plan or the rule are thrown out by code. Costs five times the tokens and gains nothing with models this small. | `manager.py` |
| Referee | yes, off | When code misses a case a model wrote, other workers work the case out again before any code is changed. | `referee.py` |
| Scaffold | no | Everything that is the same in every backend. It costs no tokens and is never wrong in a new way. | `scaffold.py`, `runtime/` |
| Workers | yes | One async function per rule, against a five-method `db`. | `worker.py` |
| Board | no | What workers share: tables, signatures, code that passed, errors others hit. | `board.py` |
| Engine | no | Starts whatever is ready, adds workers after a failure, stops when a check passes. | `engine.py` |
| Sandbox | no | Boots each candidate with its own database and no network, and answers with facts. | `sandbox.py`, `checks.py` |

The reader is new and **has no end-to-end score yet**. The published results used the trained 1.5B manager on every brief. On the five tuning
briefs in free words (`bench/told.py`), the 9B worker model planned every table and route, with 2 of 5 plans exactly right, and the 1.5B
manager got none exactly right. So `slm swarm build` lets the worker model plan unless `--manager` names another. `kaggle_unseen.sh` scores
the reader on eight apps it wasn't built on (`bench/new.py`), each in the usual format and in free words.

## How the workers work together

1. **Drafts.** One worker drafts every rule in one call. If anything fails, `drafts` - 1 more workers do the same at the same time (3 in
   all by default). Rules that share a context are cheaper and better in one call than in one call each.
2. **Pick.** The best version of each rule is kept, whoever wrote it. A project can end up with code from three drafts.
3. **Specialists.** A rule that no draft got right goes to a single worker with only that rule, then to `repairs` rounds that show the
   code and what running it did ("With order {...}: expected total = 30, got 0").
4. **Backup.** With `bigger` set, only what is still failing goes to the larger model.

Passing code is never overwritten. Before writing, a worker restates every condition of a rule as a comment (`notes`). That is thrown away
afterwards, but it is what stops most misreadings.

They don't chat. They leave finished work and errors on the board, and each prompt is built from it. `level` sets how much:

| level | a worker reads |
|---|---|
| `none` | its rule and its own table |
| `contract` | every table, and the signatures and rules of the shared calculations it may call |
| `board` | plus the code of those calculations once it passed, and errors other workers hit |
| `chat` | plus everyone's current code and a teammate's review of its draft |

## What counts as passing

The cases given, if there are any, plus 24 probes (`probes.py`): situations made up from the plan, half of them random and half one small step away from a
case. Nobody knows the right answer to a probe, but code may not crash on it, and if the rule says `{shop, spent}` the answer has to have
those keys. A name that comes back as a number is an id, and a change the rule asks for ("Take price from credits") that the code never
writes is a mistake too. Before probes, 157 of 242 wrong endpoints had passed every check the swarm had, and nothing ever tried to fix them.

Reading the rule and the code side by side finds more, also without a model:

- the rule names an error more often than the code raises it (two cases of 409, one `Fail(409)`)
- the answer has a value from before the update that changed it
- the whole record where the rule says "the task's id", a list where it describes one answer, or another record than "return the habit"
- `isinstance(x, dict)` on a column, which hides a crash by skipping the work

None of this can tell that a number is wrong. So try the endpoints whose numbers matter.

`solve`, `doubt`, `agree` and `judge` go further. `solve` is the referee. `doubt` changes one detail of finished code at a time, such as `<` to
`<=`, and asks a worker which line the rule means (`doubt.py`). `agree` and `judge` compare what different workers' code does on the probes. All are off: see the results.

Mistakes that have one possible fix are fixed by code, not by another call: a missing `await`, `today = today()`, a returned row that is out
of date, and anything in the plan that contradicts what the brief says outright.

## Use it

```
uv sync                                   # needs Postgres 14 or newer installed; it starts its own temporary server
llama-server -m model.gguf --port 8080    # or vLLM, Ollama, OpenRouter: anything OpenAI-compatible
uv run slm swarm build slm/swarm/examples/gym.txt --out out/gym --worker my-model
uv run slm swarm bench --briefs valid --arm "swarm level=board together=true drafts=3 width=1 repairs=3" --worker my-model
uv run slm swarm report out/swarm/results.jsonl --mean
```

`--manager manager --manager-url ... --manager-trained` puts the trained small manager in front. A brief is one statement per line: what it
is, each thing with its fields, and each rule. The corrections to a plan rely on that form. Say which
keys an answer has, as in `return {name, spent}`: with "return the names" the workers and the tests guess differently.

`build` prints `ran` or `FAIL` for each rule: `ran` passed every check above. With `--tests` the manager writes test cases too, and `ok` means
code also passed those.
`python slm/swarm/examples/try_gym.py out/gym` uses the built gym over HTTP.

## Train it

`slm swarm train-data` composes practice rules at random from small parts, in 35 domains that don't appear in the benchmark. Each
part is a sentence and the code that does it. Every solution is run on random situations first, and what it answered becomes the
checks. With `--model`, the model's own failures on those rules become repair examples. `--manager` makes plan and test-case
examples instead. `slm swarm train` trains a LoRA on one free Kaggle T4; `slm/swarm/kaggle.sh` sets the notebook up.

`--own` teaches a model its own passing answers instead of ours. It is built and tested but no model was trained with it yet. The two rounds
that learned from our answers made workers worse on new briefs, so workers run untrained. The manager's training did carry over.

## The benchmark

41 briefs (`bench/dev.py`, `valid.py`, `heldout.py`, `fresh.py`, `fresh_more.py`), all for tuning now. A project
works only if every operation passes its hidden tests and the basic endpoints, sign-in and isolation tests pass too. The reference code
passes all 41; an empty project passes no operation. Workers see a few public cases or none, never the hidden tests. The last 20 were scored once,
with settings frozen on the 21, and their failures were read afterwards. Write new briefs before the next claim.
`slm swarm compare` says how sure a difference between two arms is.

Results: [2026-12-27, without written tests](results/2026-12-27-swarm-without-tests.md) and [2026-12-26, how many workers and how much talk](results/2026-12-26-backend-swarm.md). The `kaggle*.sh` scripts reproduce them on Kaggle.
