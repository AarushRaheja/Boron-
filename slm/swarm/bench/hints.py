"""Can the workers' model get a rule right that it gets wrong every time, if a bigger model gives it a short hint? If it can't, training it on its own
hinted answers has nothing to learn from.

    python -m slm.swarm.bench.hints ask RESULTS "ARM" MODEL URL hints.jsonl     the bigger model reads each failed try and writes a hint
    python -m slm.swarm.bench.hints retry hints.jsonl MODEL URL retries.jsonl   the small model tries again: blind, with the test's result, with the hint too

The rules are those that fail with every seed of ARM. All three ways get the same number of tries. The hint may not hold code or the test's numbers: one that
does is asked for again and otherwise left out. The bigger model never sees our solution.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

from slm.swarm.bench.core import Brief, grade
from slm.swarm.bench.fresh_more import FRESH
from slm.swarm.board import Board, rule_text, table_line
from slm.swarm.engine import NOTES
from slm.swarm.model import Model
from slm.swarm.sandbox import Sandbox
from slm.swarm.scaffold import project_files
from slm.swarm.spec import Operation
from slm.swarm.worker import SYSTEM, BadCode, extract, retry_prompt, task_prompt

TRIES = 8
HINT_SYSTEM = """A junior programmer wrote a function for one rule of a backend, and a test failed. Find the one misunderstanding that caused it and give a \
hint that lets them correct it themselves: one or two short sentences about what the rule means or what the code overlooks. Do not write code, do not name \
the lines to write, and do not repeat values from the test."""
WAYS = ("blind", "result", "hint")


def _result(row: dict, fn: str) -> str:
    """What the hidden tests said, with the second ones where a run was scored with them."""
    return row.get("strong", row["units"])[fn]


def always_wrong(rows: list[dict], arm: str) -> list[tuple[Brief, Operation, str, str]]:
    """(brief, operation, failed code, what the hidden test said) of every rule that no seed of the arm got right."""
    rows = [r for r in rows if r["arm"].rpartition(" seed=")[0] == arm]
    out = []
    for b in FRESH:
        mine = [r for r in rows if r["brief"] == b.id]
        for op in b.plan().operations if mine else ():
            if all(_result(r, op.fn) for r in mine):
                tried = next((r for r in mine if (r.get("code") or {}).get(op.fn)), None)
                if tried:
                    out.append((b, op, tried["code"][op.fn], _result(tried, op.fn)))
    return out


def leaks(hint: str, rule: str, result: str) -> str:
    """Why a hint gives too much away, or nothing."""
    if re.search(r"```|\bawait\b|\bdb\.|\w\[|\w\(\w*\)|\breturn \{|[<>=!]=|\w = \w|\bkey=|\blambda\b", hint):
        return "code"
    values = set(re.findall(r"\d+(?:\.\d+)?|'[^']{2,}'", result.partition("expected ")[2])) - set(re.findall(r"\d+(?:\.\d+)?", rule))
    told = {v for v in values if v.strip("'") and re.search(rf"(?<![\w.]){re.escape(v.strip(chr(39)))}(?![\w.])", hint)}
    return f"values from the test: {', '.join(sorted(told))}" if told else "too long" if len(hint.split()) > 70 else ""


async def ask(file: str, arm: str, name: str, url: str, out: str) -> None:
    model = Model(name, url, parallel=8)
    found = always_wrong([json.loads(x) for x in Path(file).read_text().splitlines()], arm)

    async def one(b: Brief, op: Operation, code: str, result: str) -> dict:
        plan, rule = b.plan(), rule_text(op, b.lines())
        prompt = ("Tables:\n" + "\n".join(table_line(plan, e.name) for e in plan.entities) + f"\n\nRule: {rule}\n\nTheir function:\n```python\n{code}\n```\n\n"
                  f"The test said: {result[:400]}")
        refused = []
        for n in range(4):
            r = await model.ask(HINT_SYSTEM, prompt, seed=n, temperature=0.7 if n else 0.0, max_tokens=160)
            why = leaks(r.text, rule, result)
            if not why:
                return {"brief": b.id, "fn": op.fn, "code": code, "result": result, "hint": r.text.strip(), "refused": refused}
            refused.append([why, r.text.strip()])
        return {"brief": b.id, "fn": op.fn, "code": code, "result": result, "hint": "", "refused": refused}

    rows = await asyncio.gather(*[one(*x) for x in found])
    Path(out).write_text("".join(json.dumps(r) + "\n" for r in rows))
    for r in rows:
        print(f"{r['brief']} {r['fn']}: {r['hint'] or 'NO HINT'}" + "".join(f"\n    refused ({why}): {text[:300]}" for why, text in r["refused"]))


def retry(base: str, way: str, row: dict) -> str:
    if way == "blind":
        return base
    facts = [row["result"][:400]] + ([f"A colleague's hint: {row['hint']}"] if way == "hint" and row["hint"] else [])
    return retry_prompt(base, row["code"], facts)


async def again(file: str, name: str, url: str, out: str) -> None:
    model, briefs = Model(name, url, parallel=16), {b.id: b for b in FRESH}
    rows, gate = [json.loads(x) for x in Path(file).read_text().splitlines()], asyncio.Semaphore(6)
    async with Sandbox() as box:
        async def one(row: dict, way: str, n: int) -> tuple[str, str]:
            b = briefs[row["brief"]]
            plan, gold = b.plan(), b.gold()
            op = plan.op(row["fn"])
            board = Board(plan)
            for u in op.uses:  # the calculations it calls are right, so only this rule is tested
                board.publish(plan.op(u), gold[u], True)
            r = await model.ask(SYSTEM, retry(task_prompt("board", board, op, b.lines()) + NOTES, way, row), seed=500 + n, temperature=0.7, max_tokens=900)
            try:
                code = extract(op, r.text)
            except BadCode as e:
                return str(e), r.text
            async with gate:
                return (await grade(box, b, project_files(plan, {**gold, op.fn: code}))).strong[op.fn], code

        async def rule(row: dict) -> dict:
            got = {way: list(await asyncio.gather(*[one(row, way, n) for n in range(TRIES)])) for way in WAYS}
            return row | {"right": {w: sum(not bad for bad, _ in g) for w, g in got.items()}, "said": got}

        done = await asyncio.gather(*[rule(r) for r in rows])
    Path(out).write_text("".join(json.dumps(r) + "\n" for r in done))
    print(f"right answers out of {TRIES} tries: {', '.join(WAYS)}")
    for r in done:
        print(f"{r['brief']} {r['fn']}: {', '.join(str(r['right'][w]) for w in WAYS)}" + ("" if r["hint"] else "   (no hint)"))
    for w in WAYS:
        print(f"{w}: {sum(r['right'][w] for r in done)} of {TRIES * len(done)} tries, {sum(r['right'][w] > 0 for r in done)} of {len(done)} rules at least once, "
              f"{sum(r['right'][w] * 2 >= TRIES for r in done)} at least half the time")


if __name__ == "__main__":
    asyncio.run({"ask": ask, "retry": again}[sys.argv[1]](*sys.argv[2:]))
