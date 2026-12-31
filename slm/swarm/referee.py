"""Settles who is wrong when code misses a test case that a model wrote: the code or the case.

Small models get the situation of a case right far more often than its expected values. Showing a worker a wrong expectation makes it break
code that was right, so a missed case is worked out again first, by workers that see neither the code nor what the case expected. If most of
them arrive at what the case says, the case stands. If most arrive at something else, the case gets their answer. Otherwise it is dropped.
Only cases that code misses are looked at, so a project whose first draft passes pays nothing.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import Counter

from slm.swarm.board import rule_text, table_line
from slm.swarm.checks import Report, score
from slm.swarm.manager import _pairs, cases_text, sound
from slm.swarm.model import Ledger, Model
from slm.swarm.spec import BackendPlan, Example, Operation

SOLVE_SYSTEM = """You are given one rule of a backend and one situation. Work out what the rule says must happen. Go through the \
conditions of the rule in their order, one short line each, with the numbers of this situation. The first error that applies ends it. \
Then finish with the result in exactly this format and nothing after it:

result <status>                    200 when it succeeds, otherwise the number in the rule
  get <field>=<value>, ...         the values asked for in the answer
  then <field>=<value>, ...        the values asked for in the record afterwards

Leave get and then out when the result is an error or nothing is asked. "row" is the record in the URL, it has id 1. Each "with" line is \
another record that exists; records of a kind count up from 1 in the order listed, from 2 if they are the same kind as the one in the \
URL. "send" is the request. When the answer is a list, rows is how many items it has and the other values are those of its first item."""


def solve_prompt(plan: BackendPlan, op: Operation, brief: list[str], ex: Example) -> str:
    bare = ex.model_copy(update={"returns": {}, "after": {}})
    ask = [f"{w} {', '.join(v)}" for w, v in (("get:", ex.returns), ("then:", ex.after)) if v]
    return ("Tables:\n" + "\n".join(table_line(plan, e.name) for e in plan.entities)
            + "\n\n" + "".join(f"{u}: {rule_text(plan.op(u), brief)}\n" for u in op.uses) + f"Rule: {rule_text(op, brief)}\n"
            + (f"The record in the URL is a {op.entity}.\n" if op.on == "one" else "")
            + "\nSituation:\n" + ("\n".join(cases_text([bare]).splitlines()[1:]) or "  nothing is stored and nothing is sent")
            + (f"\n\nIf it succeeds, asked for: {'; '.join(ask)}" if ask else ""))


def read_result(text: str, ex: Example) -> Example | None:
    """The case as this worker would have written it, or None when it gave no usable result."""
    found = list(re.finditer(r"^\W*result\W+(\d{3})\b", text, re.MULTILINE))
    if not found:
        return None
    status, told = int(found[-1].group(1)), {"get": {}, "then": {}}
    for line in text[found[-1].end():].splitlines():
        word, _, rest = line.strip().strip("`").partition(" ")
        if word.rstrip(":") in told:
            told[word.rstrip(":")] = _pairs(rest) or {}
    if status >= 300:
        return ex.model_copy(update={"status": status, "returns": {}, "after": {}})
    returns, after = ({k: told[w][k] for k in want if k in told[w]} for w, want in (("get", ex.returns), ("then", ex.after)))
    if len(returns) < len(ex.returns) and ex.returns:
        return None
    return ex.model_copy(update={"status": 200, "returns": returns, "after": after})


def _key(ex: Example) -> str:
    def plain(v: object) -> object:
        return round(v, 2) if isinstance(v, (int, float)) and not isinstance(v, bool) else v

    if ex.status >= 300:
        return str(ex.status)
    return json.dumps([*({k: plain(v) for k, v in d.items()} for d in (ex.returns, ex.after))],
                      sort_keys=True, default=str)


class Referee:
    def __init__(self, model: Model, plan: BackendPlan, brief: list[str], examples: dict[str, list[Example]], ledger: Ledger,
                 votes: int, seed: int = 0):
        self.model, self.plan, self.brief, self.examples, self.ledger = model, plan, brief, examples, ledger
        self.votes, self.seed = votes, seed
        self.settled: dict[str, set[int]] = {}  # the cases already looked at, by identity
        self.kept: list[Example] = []  # holds a reference, so an identity is never reused
        self.verdicts: Counter = Counter()

    async def settle(self, op: Operation, best: Report, reports: list[Report]) -> int:
        """Looks at the cases `best` misses and scores every report again. Returns the output tokens that had to be waited for."""
        cases = self.examples.get(op.fn, [])
        done = self.settled.setdefault(op.fn, set())
        if best.broken or len(best.outcomes) != len(cases):
            return 0
        todo = [i for i, o in enumerate(best.outcomes) if not o.ok and not o.crashed and id(cases[i]) not in done]
        if not todo:
            return 0
        answers = await asyncio.gather(*[self._solve(op, cases[i]) for i in todo])
        new: list[Example | None] = list(cases)
        for i, (ex, _) in zip(todo, answers, strict=True):
            new[i] = ex
            if ex:
                done.add(id(ex))
                self.kept.append(ex)
        for rep in reports:
            if len(rep.outcomes) == len(cases):
                rep.outcomes = [score(op, x, o.seen) if x is not old and o.seen else o
                                for x, old, o in zip(new, cases, rep.outcomes, strict=True) if x]
        self.examples[op.fn] = [x for x in new if x]
        return max(tok for _, tok in answers)

    async def _solve(self, op: Operation, ex: Example) -> tuple[Example | None, int]:
        prompt = solve_prompt(self.plan, op, self.brief, ex)
        got = await asyncio.gather(*[self.model.ask(SOLVE_SYSTEM, prompt, seed=self.seed + n, temperature=0.7 if n else 0.0, max_tokens=500)
                                     for n in range(self.votes)])
        for r in got:
            self.ledger.add("solve", op.fn, self.model.name, r)
        rule = rule_text(op, self.brief)
        read = [x for r in got if (x := read_result(r.text, ex)) and sound(self.plan, op, x, rule)]
        votes = Counter(_key(x) for x in read)
        tok = max(r.tok_out for r in got)
        key, n = votes.most_common(1)[0] if votes else ("", 0)
        if n and votes[_key(ex)] == n:
            self.verdicts["stands"] += 1
            return ex, tok
        if n * 2 > len(got):
            self.verdicts["corrected"] += 1
            return next(x for x in read if _key(x) == key), tok
        self.verdicts["dropped"] += 1
        return None, tok
