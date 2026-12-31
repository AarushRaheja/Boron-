# Backend swarm: what works, what doesn't

2026-12-26. Code: `slm/swarm`. How it works: [docs/SWARM.md](../SWARM.md). Spend: $0 (Kaggle, two free T4s).

> **Corrected 2026-12-27.** The single agent below was handicapped: a repair that returned only one function was wasted. With that fixed and
> 20 new briefs, the swarm is no better than a single agent. See [the new results](2026-12-27-swarm-without-tests.md).

**Short answer.** One worker drafts every rule of the project in one call, code runs the result, and single-rule workers only fix what
failed. With an untrained Qwen3.5-9B (4-bit, fits one T4) that gets 56 of 63 endpoints right on briefs it was not tuned on. The same model as
a single agent, with the same checks and retries, gets 51. More workers and more talking did not help.

## Held-out briefs

Six projects, 21 endpoints, three seeds. An app works only if every endpoint, sign-in, the basic routes and per-user isolation all pass.
Tokens are per project. "Longest chain" is output tokens that have to be waited for, a stand-in for time.

| Qwen3.5-9B, untrained | endpoints | working apps | tokens in | tokens out | longest chain |
|---|---|---|---|---|---|
| **Swarm, 1 draft then specialists** | **56/63** | **12/18** | **2,134** | **922** | **912** |
| Swarm, up to 3 drafts then specialists | 56/63 | 12/18 | 2,711 | 1,623 | 1,210 |
| Swarm, one worker per rule from the start | 46/63 | 6/18 | 5,048 | 1,229 | 635 |
| Single agent, up to 3 repairs | 51/63 | 9/18 | 3,130 | 1,227 | 1,227 |
| Single agent, best of 4, up to 3 repairs | 52/63 | 10/18 | 4,522 | 2,377 | 1,546 |
| One worker per rule, without the new checks | 43/63 | 3/18 | 4,627 | 861 | 500 |
| Single agent, without the new checks | 39/63 | 3/18 | 1,917 | 883 | 883 |

The rows above get the plan and a few test cases from us. With the trained 1.5B manager in front:

| | endpoints | working apps | tokens in | tokens out | longest chain |
|---|---|---|---|---|---|
| Manager writes the plan | 54/63 | 10/18 | 3,913 | 2,012 | 1,526 |
| **Manager writes the plan and the tests (nothing given)** | **47/63** | **8/18** | 9,333 | 3,970 | 2,374 |

So a plain brief became a fully working backend 8 times out of 18. Read that as the current level of the product, not 56/63.

How far to trust this:

- 63 endpoints is a small sample. 56 against 51 could be luck; 56 against 39 is not.
- This is the second time these briefs were scored. The first time, this afternoon, an untrained Qwen2.5-Coder-7B with the old engine got
  35/63 and 3/18 working apps. In between, one snippet from a held-out brief was seen while fixing the probes. Nothing was tuned on it.
- The model changed too (7B to 9B), so the jump from 35 is not all architecture. The last two rows of the first table show what the same
  9B does without the new checks.
- Kaggle containers can't start the network sandbox, so generated code ran without it there. CI runs with it.

## How many workers, and how much talking

- **One draft is enough.** Three parallel drafts score the same on held-out and use 76% more output tokens. They helped a little on the
  validation briefs (22 and 21 of 25 against 21 and 20), and they matter when a model writes the tests, because three readings can outvote a
  bad test.
- **One worker per rule is worse and dearer.** It reads 2.4 times the tokens and loses 10 endpoints. A rule is easier to get right
  next to the others. It has the shortest chain, so it is only the choice when nothing but speed counts.
- **Talking:** on the tuning briefs, workers that see only their own table (`none`) get 14 and 16 of 29. Tables, signatures and passed code
  (`board`) get 22 and 21. Free chat and reviews (`chat`) added 1 to 3 of 87 endpoints in an
  earlier grid with trained workers, for 60% more input tokens. The papers say the same: see the research report.
- **Voting and judging:** when several workers' code disagreed on made-up situations, a vote or a judge picked. It cost up to 4 times the
  tokens for 14 to 19 of 25, no better than without. The same model repeats the same misreading.

## What made the difference

1. **Probes.** Every model was stuck at 12 to 15 of 25. Of 242 wrong endpoints, 157 had passed every check, so nothing tried to fix them.
   Running each candidate on 24 made-up situations and calling a crash or a wrong shape a failure moved single workers from 14 and 13 to 15
   and 15, and whole answers got 17 and 17.
2. **Restating the rule first.** One comment line per condition before the code: 18 and 19 became 21 and 20 of 25, for fewer tokens.
3. **Drafting together.** See above.
4. **A small trained planner.** On the tuning briefs the 9B planning for itself gets 17 of 29; the trained 1.5B's plans get 27.

## What did not work

- **Training workers on our reference answers.** Better on the tuning briefs, worse on new ones: 22/63 held-out against 35/63 for the same
  model untrained. It learned the style of the training tasks. Workers run untrained now. `train-data --own`, which teaches a model its own passing
  answers, is built but was not used for training.
- **A bigger first model for planning.** See 4.

## What the demo found

A new brief, a climbing gym ([gym.txt](../../slm/swarm/examples/gym.txt)), broke things the benchmark never did. All are fixed and tested:

- A project with its own `session` was refused, because sign-in used that table name.
- The booking endpoint was reported ok with 0 checks, and it booked twice and never took the credits. Test cases with one kind of slip are
  repaired now, a second model is asked when none is left, forgotten changes are read from the code, and `build` names what nothing checked.
- A guest list returned member ids as names, and a refund added the price to the member's id. Both count as failures now.

With the fixes the app is built from its nine sentences in 15 seconds on the two T4s (17 calls, 12,313 tokens in, 4,428 out), and all 16 requests
of [a walkthrough](../../slm/swarm/examples/try_gym.py) behave as the brief says: book, pay, full, banned, cancel, refund, and another customer sees
nothing. `build` still printed FAIL for the guest list, because the test the model wrote for it was wrong, not the code. The brief was changed
once on the way, from "return the names" to "return {name}".

These fixes came after the held-out scoring, so the tables above don't include them. On the tuning briefs they change nothing, up or down (of 29,
two seeds): from the brief alone 25 and 25 with three drafts, 22 and 24 with one, which is why `build` uses three. With our test cases one draft
gets 26 and 25, three 25 and 26, the single agent 25 and 21, best of 4 24 and 26. On those easier briefs the swarm's lead is small.

## Reproduce

`slm/swarm/kaggle_arms.sh` with `final_arms.txt` (`BRIEFS=heldout`) for the tables, `dev_arms.txt` (`BRIEFS=dev`) for the tuning briefs.
