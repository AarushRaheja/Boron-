"""Finish saved runs with worked examples: find the rules that fail one, then take another model's version or let a model repair them.

    python -m slm.swarm.bench.finish RUN.jsonl OUT.jsonl --cases cases.jsonl [--other OTHER.jsonl [--pool]] [--fixer NAME --url URL] [--tries 3] [--steps steps.jsonl]

A worked example is a small situation with the right answer, written from the brief alone. The hidden tests only score the result, nothing here sees them.
Every rule keeps the version that gets the most examples right, and the first one when they tie, so code that passes is never touched.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from collections import Counter
from pathlib import Path

from slm.swarm.bench.core import Brief, grade
from slm.swarm.bench.examples import check
from slm.swarm.bench.fresh_more import FRESH
from slm.swarm.bench.new import NEW, SAID
from slm.swarm.bench.twin import judge_cases, load
from slm.swarm.model import Ledger, Model
from slm.swarm.sandbox import Sandbox
from slm.swarm.scaffold import project_files
from slm.swarm.spec import BackendPlan
from slm.swarm.worker import BadCode, extract, instructions, whole_prompt


def by_app(file: str) -> dict[str, dict[str, list[dict]]]:
    out: dict[str, dict[str, list[dict]]] = {}
    for x in Path(file).read_text().splitlines():
        if x.strip():
            c = json.loads(x)
            out.setdefault(c["app"], {}).setdefault(c["fn"], []).append(c)
    return out


async def finish(box: Sandbox, brief: Brief, row: dict, others: list[dict], cases: dict[str, list[dict]], fixer: Model | None, tries: int,
                 steps: dict[str, list[str]], ledger: Ledger, solver: Model | None = None) -> dict:
    plan = BackendPlan.model_validate(row["plan"]) if row.get("plan") else brief.plan()  # an app that planned itself keeps its own plan
    lines, code = brief.lines(), dict(row["code"])
    key = (re.findall(r"seed=(\d+)", row["arm"]) or ["0"])[0]
    cases = {fn: [c for c in some if c.get("key", key) == key] for fn, some in cases.items() if fn in {o.fn for o in plan.operations}}
    cases = {fn: some for fn, some in cases.items() if some}
    how: dict[str, str] = {}

    async def judge(src: dict[str, str], only: list[str]) -> tuple[dict[str, int], dict[str, list[str]]]:
        facts: dict[str, list[str]] = {}
        got = await judge_cases(box, plan, project_files(plan, src, True), {fn: cases[fn] for fn in only}, facts)
        return {fn: sum(v is not False for v in got[fn]) if got[fn] else -1 for fn in only}, facts

    score, facts = await judge(code, list(cases))
    disputed = [fn for fn in cases if score[fn] < len(cases[fn])]
    row = row | {"disputed": disputed, "dropped": 0}
    if solver and disputed:  # an example that the code fails must be confirmed by a fresh working, or it goes
        single = await judge_cases(box, plan, project_files(plan, code, True), {fn: cases[fn] for fn in disputed})
        doubtful = [(fn, i) for fn in disputed for i, ok in enumerate(single[fn]) if ok is False]
        votes = await asyncio.gather(*[check(solver, plan, lines, plan.op(fn), cases[fn][i], ledger) for fn, i in doubtful])
        gone = {x for x, n in zip(doubtful, votes, strict=True) if n == 0}
        row["dropped"] = len(gone)
        cases = {fn: [c for i, c in enumerate(some) if (fn, i) not in gone] for fn, some in cases.items()}
        cases = {fn: some for fn, some in cases.items() if some}
        score, facts = await judge(code, list(cases))
    open_ = [fn for fn in cases if score[fn] < len(cases[fn])]
    row = row | {"flagged": list(open_)}
    for other in others:
        if not open_:
            break
        theirs, _ = await judge(code | {fn: other["code"][fn] for fn in open_ if fn in other["code"]}, open_)
        for fn in list(open_):
            if fn in other["code"] and theirs[fn] > score[fn]:
                code[fn], score[fn], how[fn] = other["code"][fn], theirs[fn], "another version"
        open_ = [fn for fn in open_ if score[fn] < len(cases[fn])]
        if open_:
            _, facts = await judge(code, open_)
    for n in range(tries if fixer else 0):
        if not open_:
            break

        async def ask(fn: str, n: int = n) -> tuple[str, str | None]:
            op = plan.op(fn)
            small = plan.model_copy(update={"operations": [op]})
            shown = "\n".join(f"- {f}" for f in facts.get(fn, [])[:2]) or "- the code could not be run"
            # the first try repairs, later ones start over without the wrong code in view
            old = f"Your last version:\n```python\n{code.get(fn, '# missing')}\n```\n\n" if n == 0 else ""
            prompt = (f"{whole_prompt(small, lines, {fn: steps[fn]} if fn in steps else None)}\n\n{old}Worked examples that {'it' if n == 0 else 'an earlier try'} gets wrong:\n{shown}\n\n"
                      "Read the rule again, find what was missed, and write the whole corrected function. It must hold for every situation, not only these examples.")
            r = await fixer.ask(instructions("told"), prompt, seed=int((re.findall(r"seed=(\d+)", row["arm"]) or [0])[0]) + 500 + n, temperature=0.0 if n == 0 else 0.7, max_tokens=3000)
            ledger.add("finish", fn, fixer.name, r)
            try:
                return fn, extract(op, r.text)
            except BadCode:
                return fn, None

        new = {fn: src for fn, src in await asyncio.gather(*[ask(fn) for fn in open_]) if src}
        for fn, src in new.items():  # one at a time: a broken file must not hide the others
            got, why = await judge(code | {fn: src}, [fn])
            if got[fn] > score[fn]:
                code[fn], score[fn], facts[fn], how[fn] = src, got[fn], why.get(fn, []), f"repair {n + 1}"
        open_ = [fn for fn in open_ if score[fn] < len(cases[fn])]
    g = await grade(box, brief, project_files(plan, code, True))
    return row | {"code": code, "how": how, "open_after": open_, "before": row["strong"], "strong": g.strong, "units": g.units, "works": g.works,
                  "finish_in": ledger.total("tok_in"), "finish_out": ledger.total("tok_out"), "finish_calls": len(ledger.calls)}


async def main(v: argparse.Namespace) -> None:
    briefs = {b.id: b for b in FRESH + NEW + SAID}
    a, cases = load(v.run, v.arm), by_app(v.cases)
    pool = [load(f, "") for f in v.other]
    steps = {(r["app"], r["fn"]): r["steps"] for r in map(json.loads, Path(v.steps).read_text().splitlines())} if v.steps else {}
    fixer, gate, total = Model(v.fixer, v.url) if v.fixer else None, asyncio.Semaphore(v.parallel), Counter()
    solver = Model(v.solver, v.solver_url or v.url) if v.solver else None
    out = Path(v.out)
    seen = {(r["brief"], r["key"]) for r in map(json.loads, out.read_text().splitlines())} if out.exists() else set()
    rows = [json.loads(x) for x in out.read_text().splitlines()] if out.exists() else []

    def versions(key: tuple[str, str]) -> list[dict]:
        """The other model's version of the same round, or with --pool every saved version of this app."""
        return [r for some in pool for k, r in some.items() if k[0] == key[0] and (v.pool or k[1] == key[1])]

    async with Sandbox() as box:
        async def one(key: tuple[str, str]) -> None:
            async with gate:
                r = await finish(box, briefs[key[0]], a[key], versions(key), cases.get(key[0], {}), fixer, v.tries,
                                 {fn: s for (app, fn), s in steps.items() if app == key[0]}, Ledger(), solver)
            r |= {"key": key[1], "finish": f"fixer={v.fixer or None} tries={v.tries} other={bool(v.other)} steps={bool(v.steps)}"}
            rows.append(r)
            with out.open("a") as f:
                f.write(json.dumps(r, default=str) + "\n")

        await asyncio.gather(*[one(k) for k in sorted(a) if k not in seen])
    for r in rows:
        before, after = r["before"], r["strong"]
        total["rules"] += len(after)
        total["right before"] += sum(not x for x in before.values())
        total["right after"] += sum(not x for x in after.values())
        total["whole apps after"] += r["works"] and not any(after.values())
        total["examples dropped"] += r["dropped"]
        total["disputed though right"] += sum(not before[fn] for fn in r["disputed"])
        total["disputed"] += len(r["disputed"])
        total["flagged"] += len(r["flagged"])
        total["flagged though right"] += sum(not before[fn] for fn in r["flagged"])
        total["broken by it"] += sum(not before[fn] and bool(after[fn]) for fn in after)
        total["still failing an example"] += len(r["open_after"])
        total["extra tokens out"] += r["finish_out"]
        for fn, x in r["how"].items():
            total[f"settled by {x}"] += 1
            print(r["brief"], fn, x, "right" if not after[fn] else f"still wrong: {str(after[fn])[:150]}")
    print(json.dumps(dict(sorted(total.items())), indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("run"), ap.add_argument("out"), ap.add_argument("--cases", required=True), ap.add_argument("--other", action="append", default=[]), ap.add_argument("--pool", action="store_true"), ap.add_argument("--arm", default="")
    ap.add_argument("--fixer", default=""), ap.add_argument("--url", default=None), ap.add_argument("--tries", type=int, default=3), ap.add_argument("--steps", default="")
    ap.add_argument("--parallel", type=int, default=4)
    ap.add_argument("--solver", default="", help="works out again every example that the code fails"), ap.add_argument("--solver-url", default="")
    asyncio.run(main(ap.parse_args()))
