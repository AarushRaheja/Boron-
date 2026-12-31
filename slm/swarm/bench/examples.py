"""A model writes worked examples (and steps) from the brief alone, so that no big cloud model is needed.

    python -m slm.swarm.bench.examples cases.jsonl --model NAME --url URL [--briefs fresh] [--count 3] [--steps steps.jsonl] [--only app.fn,app.fn] [--thinking 3000]

Small models get answers wrong, so `check` works a disputed example out again without seeing the first answer. `finish --solver` does that for every example
that the code fails, and drops the ones nobody else confirms.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from pathlib import Path
from typing import Any

from slm.swarm.bench.core import Brief
from slm.swarm.bench.fresh_more import FRESH
from slm.swarm.bench.new import NEW, SAID
from slm.swarm.bench.sealed import load
from slm.swarm.bench.twin import case_text, matches
from slm.swarm.model import Ledger, Model
from slm.swarm.spec import BackendPlan, Operation
from slm.swarm.worker import whole_prompt

SETS = {"fresh": FRESH, "new": NEW, "said": SAID, "sealed": load(), "sealed_said": load(told=True)}
WRITER = """You write worked examples that test one rule of a small backend. You never write the backend's code. You work every answer out from the rule's own words, \
step by step, and check it twice, because a wrong example does more harm than none."""
FORMAT = """Write exactly {count} worked examples for this rule. Aim each one at a different mistake that a careless programmer would make: a limit's exact edge, a row that must \
not count, a result in the wrong order (put the rows in the tables in another order than the answer), rows with nothing to count, a refusal that must win over another.
Each example is one JSON object on one line, all of them in one ```json block:
{{"tables": {{"garages": [{{"id": 1, "name": "B", "spaces": 1}}, {{"id": 2, "name": "A", "spaces": 5}}], "stays": []}}, "id": 1, "input": {{"hour": 4}}, "status": 200, "answer": {{"left": 4}}, "after": {{}}}}
- tables: all rows that exist before the call, ids 1, 2, 3 in order, with every field the rule reads. Dates are "2026-01-31".
- id: the id in the URL, or null when it has none. input: the values that are sent.
- Every input keeps to its type and limits, those are checked before the rule runs.
- status: 200, or the error number the rule gives. answer: the exact answer (a whole list in order; for a returned row only the fields that matter), null after an error. It has the shape the rule asks for: when the \
rule says one {{shop, sold}} for each shop, the answer is a list like [{{"shop": 1, "sold": 0}}], never one object with the shops as keys.
- after: stored rows that must have changed, by table, with their id and the changed fields, or {{}}."""
SOLVE = """Work out what the rule above gives in this situation. {situation}
Apply the rule word by word, in its own order. Then end with one line: ANSWER {{"status": 200, "answer": ...}} with the exact answer as JSON (null after an error)."""
STEPS = """Explain this rule to a junior programmer as at most 10 short numbered steps, in the order the code must do them. Say what a hurried reader misses: which check comes \
first, whether a limit includes its edge, which rows count, every sort key with its direction, what breaks a tie, when to round, what an empty list gives. Plain words, no code."""


def _rule(plan: BackendPlan, op: Operation, lines: list[str]) -> str:
    text = whole_prompt(plan.model_copy(update={"operations": [op]}), lines).replace("Write every function below, one after the other, in one code block.", "The rule:")
    return re.sub(r"\n+async def .*$", "", text, flags=re.DOTALL)


def _objects(text: str) -> list[dict]:
    """Every JSON object in the reply that looks like an example, whether they came as lines, as a list or spread out."""
    out, at, dec = [], 0, json.JSONDecoder()
    while (at := text.find("{", at)) >= 0:
        try:
            got, end = dec.raw_decode(text, at)
        except ValueError:
            at += 1
            continue
        if isinstance(got, dict) and "tables" in got and "status" in got:
            out.append(got)
        at = end
    return out


def sound(plan: BackendPlan, op: Operation, c: dict) -> bool:
    """Can this example be set up at all?"""
    tables = {e.table: {f.name for f in e.parsed()} | {"id"} for e in plan.entities}
    if not isinstance(c.get("tables"), dict) or not isinstance(c["status"], int) or not isinstance(c.get("input") or {}, dict):
        return False
    for t, rows in c["tables"].items():
        if t not in tables or not isinstance(rows, list) or not all(isinstance(r, dict) and isinstance(r.get("id"), int) and r.keys() <= tables[t] for r in rows):
            return False
    sent, known = c.get("input") or {}, {p.name: p for p in op.params()}
    if not sent.keys() <= known.keys() or any(isinstance(v, int | float) and not isinstance(v, bool) and ((known[k].min is not None and v < known[k].min) or (known[k].max is not None and v > known[k].max))
                                              for k, v in sent.items()) or any(p.required and sent.get(k) is None for k, p in known.items()):
        return False  # stopped before the rule runs, so it says nothing about the rule
    if op.on == "one" and not any(r["id"] == c.get("id") for r in c["tables"].get(plan.entity(op.entity).table, [])):
        return False
    if not isinstance(c.get("after") or {}, dict) or not all(t in tables and isinstance(rows, list) and all(isinstance(r, dict) and "id" in r for r in rows) for t, rows in (c.get("after") or {}).items()):
        c["after"] = {}
    if isinstance(c.get("answer"), dict):  # a returned row is the row afterwards, small models often copy the one before
        for r in [r for rows in (c.get("after") or {}).values() for r in rows]:
            if r["id"] == c["answer"].get("id"):
                c["answer"] |= {k: v for k, v in r.items() if k in c["answer"]}
    return c["status"] >= 300 or c.get("answer") is not None


async def write(model: Model, app: str, plan: BackendPlan, lines: list[str], op: Operation, count: int, ledger: Ledger, seed: int = 0, tokens: int = 4000) -> list[dict]:
    r = await model.ask(WRITER, f"{_rule(plan, op, lines)}\n\n{FORMAT.format(count=count)}", seed=seed, temperature=0.0 if not seed else 0.7, max_tokens=tokens)
    ledger.add("examples", op.fn, model.name, r)
    return [{"app": app, "fn": op.fn, "tables": c["tables"], "id": c.get("id"), "input": c.get("input") or {}, "status": c["status"], "answer": c.get("answer"),
             "after": c.get("after") or {}} for c in _objects(r.text) if sound(plan, op, c)][:count]


async def check(model: Model, plan: BackendPlan, lines: list[str], op: Operation, case: dict, ledger: Ledger, solves: int = 2) -> int:
    """How many fresh workings agree with the example's own answer."""
    async def one(seed: int) -> bool:
        r = await model.ask(WRITER, f"{_rule(plan, op, lines)}\n\n{SOLVE.format(situation=case_text(plan, op, case))}", seed=900 + seed, temperature=0.7, max_tokens=3000)
        ledger.add("solve", op.fn, model.name, r)
        found: Any = None
        for m in re.finditer(r"ANSWER\W*(?=\{)", r.text):
            try:
                found = json.JSONDecoder().raw_decode(r.text, m.end())[0]
            except ValueError:
                continue
        if not isinstance(found, dict) or found.get("status") != case["status"]:
            return False
        return case["status"] >= 300 or matches(case["answer"], found.get("answer"))

    return sum(await asyncio.gather(*[one(i) for i in range(solves)]))


async def main(v: argparse.Namespace) -> None:
    model, ledger, only = Model(v.model, v.url, parallel=v.parallel).thinking(v.thinking) if v.thinking else Model(v.model, v.url, parallel=v.parallel), Ledger(), set(filter(None, v.only.split(",")))
    out, steps = Path(v.out), Path(v.steps) if v.steps else None
    have = {(r["app"], r["fn"]) for r in map(json.loads, out.read_text().splitlines())} if out.exists() else set()

    async def one(b: Brief, op: Operation) -> None:
        for seed in range(3):
            if got := await write(model, b.id, b.plan(), b.lines(), op, v.count, ledger, seed):
                break
        with out.open("a") as f:
            f.writelines(json.dumps(c) + "\n" for c in got)
        if steps:
            r = await model.ask(WRITER, f"{_rule(b.plan(), op, b.lines())}\n\n{STEPS}", max_tokens=2500)
            ledger.add("steps", op.fn, model.name, r)
            some = [re.sub(r"^\s*\d+[.)]\s*", "", x).strip() for x in r.text.splitlines() if re.match(r"\s*\d+[.)]\s", x)]
            with steps.open("a") as f:
                f.write(json.dumps({"app": b.id, "fn": op.fn, "steps": some[:12]}) + "\n")
        print(f"{b.id} {op.fn}: {len(got)} examples", flush=True)

    todo = [(b, op) for b in SETS[v.briefs] for op in b.plan().operations if (b.id, op.fn) not in have and (not only or f"{b.id}.{op.fn}" in only)]
    await asyncio.gather(*[one(b, op) for b, op in todo])
    print(json.dumps({"rules": len(todo), "tokens in": ledger.total("tok_in"), "tokens out": ledger.total("tok_out")}))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out"), ap.add_argument("--model", required=True), ap.add_argument("--url", default=None), ap.add_argument("--briefs", default="fresh", choices=SETS)
    ap.add_argument("--count", type=int, default=3), ap.add_argument("--steps", default=""), ap.add_argument("--only", default=""), ap.add_argument("--thinking", type=int, default=0)
    ap.add_argument("--parallel", type=int, default=4)
    asyncio.run(main(ap.parse_args()))
