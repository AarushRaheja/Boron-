"""One question for every rule where two models' versions behave differently, answered the way a careful user would.

    python -m slm.swarm.bench.questions LEAD.jsonl OTHER.jsonl questions.jsonl

The question is the smallest made-up situation that tells the two versions apart. Our reference code plays the user, so the answers are the best case. They
come out as worked examples, and `finish` then picks the version that fits or has the code repaired.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime
import json
from pathlib import Path

from slm.swarm.bench.fresh_more import FRESH
from slm.swarm.bench.twin import SITUATIONS, behave, load
from slm.swarm.board import rule_text
from slm.swarm.checks import BadExample, Dropped, Probe, call, describe_case, seed
from slm.swarm.probes import make_probes
from slm.swarm.sandbox import AppBroken, Sandbox
from slm.swarm.scaffold import project_files, q
from slm.swarm.spec import BackendPlan


async def ask(box: Sandbox, brief, plan: BackendPlan, a: dict, b: dict, only: set[str] | None = None) -> list[dict]:
    lines = brief.lines()
    probes = [Probe(op, rule_text(op, lines), make_probes(plan, op, rule_text(op, lines), [], SITUATIONS)) for op in plan.operations if only is None or op.fn in only]
    x, y = [await behave(box, plan, project_files(plan, r["code"], True), probes) for r in (a, b)]
    out = []
    try:
        async with box.app(project_files(plan, brief.gold(), True)) as app:
            headers, owner = await app.sign_up()
            for p in probes:
                fn = p.op.fn
                differ = [i for i, (m, n) in enumerate(zip(x[fn], y[fn], strict=False)) if m != n]
                if not differ:
                    continue
                ex = min((p.cases[i] for i in differ), key=lambda c: len(describe_case(p.op, c)))
                try:
                    await seed(app, plan, p.op, ex, owner)
                    names = {e.table: [f.name for f in e.parsed()] for e in plan.entities}
                    tables = {t: [{k: v.isoformat() if isinstance(v, datetime.date) else float(v) if type(v).__name__ == "Decimal" else v for k, v in dict(r).items() if k in {"id", *cols}}
                                  for r in await app.admin.fetch(f"SELECT * FROM {q(t)} ORDER BY id")] for t, cols in names.items()}
                    status, body = await call(app, plan, p.op, ex, headers, owner)
                except (BadExample, Dropped):
                    continue
                if isinstance(body, dict):
                    body = {k: v for k, v in body.items() if k not in ("created_at", "owner_id")}
                out.append({"app": brief.id, "fn": fn, "tables": tables, "id": 1 if p.op.on == "one" else None, "input": ex.input, "status": status if status >= 300 else 200,
                            "answer": body if status < 300 else None, "after": {}})
    except AppBroken:
        pass
    return out


async def main(v: argparse.Namespace) -> None:
    briefs, a, b, gate = {x.id: x for x in FRESH}, load(v.lead, ""), load(v.other, ""), asyncio.Semaphore(3)
    async with Sandbox() as box:
        async def one(key: tuple[str, str]) -> list[dict]:
            async with gate:
                brief, row = briefs[key[0]], a[key]
                plan = BackendPlan.model_validate(row["plan"]) if row.get("plan") else brief.plan()
                return [c | {"key": key[1]} for c in await ask(box, brief, plan, row, b[key])]

        got = await asyncio.gather(*[one(k) for k in sorted(set(a) & set(b))])
    Path(v.out).write_text("".join(json.dumps(c, default=str) + "\n" for some in got for c in some))
    print(json.dumps({"apps": len(got), "questions": sum(map(len, got))}))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("lead"), ap.add_argument("other"), ap.add_argument("out")
    asyncio.run(main(ap.parse_args()))
