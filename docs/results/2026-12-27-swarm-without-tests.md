# Without written tests, on 20 new briefs

2026-12-27. Code: `slm/swarm`. How it works: [docs/SWARM.md](../SWARM.md). Spend: $0 (Kaggle, two free T4s). All numbers are for Qwen3.5-9B
(4-bit, untrained) as the worker, with our trained 1.5B manager.

**Short answer.** The goal was more working apps from a brief alone. That did not happen: 11 of 60 on new apps, against 12 of 60 for the
version from the day before. What did change is the price: the same result for 43% of the input tokens and 51% of the output tokens. On these
apps the swarm is also **no better than a single agent** that gets the same checks. Yesterday's lead (56 against 51) does not hold up.

## The new briefs

20 projects, 60 endpoints, three seeds. Written for this, scored once with settings frozen beforehand. An app works only if every endpoint,
sign-in, the basic routes and per-user isolation all pass. Tokens are per project. "Longest chain" is output tokens that have to be waited for.

From the brief alone:

| | endpoints | working apps | tokens in | tokens out | longest chain |
|---|---|---|---|---|---|
| **Swarm, no written tests (now)** | **88/180** | **11/60** | **3,643** | **1,706** | **1,367** |
| Swarm, 1.5B manager writes tests (before) | 83/180 | 12/60 | 8,453 | 3,351 | 1,978 |
| Single agent, no written tests | 84/180 | 10/60 | 3,295 | 1,207 | 1,207 |
| Single agent, best of 4, no written tests | 86/180 | 10/60 | 4,448 | 2,168 | 1,499 |

With our plan given, but no test cases:

| | endpoints | working apps | tokens in | tokens out | longest chain |
|---|---|---|---|---|---|
| Swarm, up to 3 drafts | 115/180 | 14/60 | 4,150 | 1,955 | 1,529 |
| Swarm, 1 draft | 112/180 | 14/60 | 3,774 | 1,232 | 1,139 |
| Single agent | 114/180 | 16/60 | 3,438 | 1,333 | 1,333 |
| Single agent, best of 4 | 115/180 | 16/60 | 4,868 | 2,490 | 1,659 |

Swarm minus single agent, per run of 60 endpoints and 20 apps (`slm swarm compare`, 95% interval from resampling the briefs):

| | endpoints | working apps |
|---|---|---|
| Brief alone, against one agent | +1.3 (-2.0 to +5.0) | +0.3 (0.0 to +1.0) |
| Brief alone, against best of 4 | +0.7 (-1.3 to +3.0) | +0.3 (0.0 to +1.0) |
| Plan given, against one agent | +0.3 (-3.7 to +4.3) | -0.7 (-3.0 to +1.0) |
| Plan given, against best of 4 | 0.0 (-3.0 to +3.3) | -0.7 (-3.0 to +1.0) |

What this says:

- **The checks do not see the mistakes that are left.** In a run, 16 to 19 of the swarm's 60 endpoints passed every check and were still wrong.
- **Both halves lose.** Even with a correct plan a third of the endpoints are wrong. The manager's own plan costs another 27 of 180.
- **The tuning briefs flattered it.** The same settings get 67 and 64 of 75 there from the brief alone. The new checks were written while
  looking at those failures.

How far to trust it: our reference code passes every brief, but the same author wrote both. No version of this swarm has been scored on both sets
under equal terms, so don't compare 11/60 with yesterday's 8/18. The three seeds are close to being one run: with the plan given, 54 of
the 65 failures are the same 18 endpoints failing in all three.

## Why the new apps fail

Read after the scoring, so these 20 are tuning briefs from now on. Each failure was compared with its rule by hand and given one main cause. No
rule turned out to be unclear.

From the brief alone, 92 of 180 endpoints are wrong:

- **36 because the plan broke.** Four apps (blood bank, car charging, lost and found, raffle) lose all three endpoints in every run. The raffle
  plan says `raffles` where the table is `raffle`, the charging plan lists a field twice, the lost and found plan has no tables, and the
  blood bank plan mixes up a table and an endpoint. Asking the manager again, up to three tries, does not repair them.
- **56 because the code is wrong**, though the plan was fine.

With our plan given, 65 of 180 are wrong, all in the code:

| cause | endpoints | example |
|---|---|---|
| The rule is misread | 26 | "sheets of all waiting jobs before it" also counts the job itself |
| A step or condition is left out | 16 | works out the stamps that are left and never stores them |
| A database call or column that doesn't exist | 12 | `db.find("bags", expires__gte=day)` |
| The order asked for is ignored | 11 | "{name, last} by name" comes back in id order |

**Why more workers don't help:** 13 of the 60 endpoints failed in all 21 runs, for the swarm and the single agent alike, mostly with the same wrong
answer. It is one model making one mistake several times.

## What was tried on the 21 old briefs

75 endpoints, plan given. All old briefs, held-out ones included, were tuned on this time.

**Tests written by small models are no better than no tests** (seed 0; seed 1000 where it was run):

| tests | endpoints | working apps | tokens in | tokens out |
|---|---|---|---|---|
| ours | 64, 65 | 11, 11 | 3,041 | 1,564 |
| none | 60, 61 | 10, 11 | 1,780 | 1,094 |
| by the trained 1.5B | 57, 61 | 8, 10 | 9,663 | 3,868 |
| by the 1.5B, disputed cases worked out by 3 workers | 61 | 11 | 13,783 | 5,532 |
| by the 9B | 58 | 8 | 11,015 | 4,418 |
| by the 9B, disputed cases worked out by 3 workers, gaps filled | 60 | 10 | 13,228 | 5,637 |

Others found that tests can help once they are filtered by agreement ([DuET](https://arxiv.org/abs/2604.11514),
[ConVerTest](https://arxiv.org/abs/2602.10522), [CodeT](https://arxiv.org/abs/2207.10397)). Here the filtered versions only got back to where no
tests already was, for about seven times the input.

**Reading rule and code side by side** (missing error answers, stale values, a record in place of its id, a list in place of one answer)
costs no tokens. On these briefs it took "none" from 60 and 61 to 68 and 66. The new briefs show no clear gain in accuracy.

**Also tried, and off:**

- `doubt`: code flips one detail, such as `<` to `<=`, and a worker says which line the rule means. In two offline runs it fixed 2 of 5 and
  broke 1 of 124. In full runs 68 and 65, against 68 and 66 without, for over 50% more input.
- A worker reviewing finished code found 4 of 15 mistakes and raised 15 false alarms on 60 correct functions.

## Corrections and slips

- **The single agent was handicapped until today.** When it repaired one function and returned only that one, the reply was judged as if the rest
  of the app were gone, so partial repairs were wasted. That is fixed. Its 51/63 from 2026-12-26 may be too low.
- The first try at this scoring stopped on a plan with no operations, which asked the server for 0 tokens. Only that crash was fixed, in the
  old version too, and all rows were run again.
- One false alarm in a check was found by running our reference code for the new briefs, before the scoring. No model output was involved.
- Kaggle containers can't start the network sandbox, so generated code ran without it there. CI runs with it.

The climbing gym still builds from its brief: 5 calls, 4,699 tokens in and 2,740 out (17 calls, 12,313 and 4,428 before), and all 16 requests of the
[walkthrough](../../slm/swarm/examples/try_gym.py) behave.

## Next

1. **Never lose an app to a broken plan.** Fix a plural name or a repeated field in plain code, and ask only for the broken part again. With a
   correct plan those four apps get 28 of their 36 endpoints right, so this is worth up to 28 of 180. It is the largest single cause and the
   cheapest to fix.
2. **Three more free checks:** an input or worked-out value that is never used, a column or state the rule names that the code never does, and
   "by name" without any sorting. By reading, they would point at about 23 of the 65. Pointing at a mistake is not fixing it, so measure.
3. New held-out briefs before the next claim.

## Reproduce

`slm/swarm/kaggle_fresh.sh` with `fresh_arms.txt`, after `kaggle_serve.sh`. `slm swarm missed FILE` lists the failures per endpoint.
