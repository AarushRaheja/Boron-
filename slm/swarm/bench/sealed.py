"""Test apps from outside that nobody on the project reads before the last score. The file named by SLM_SEALED has one app per line (see check_apps.py).

    SLM_SEALED=sealed-apps.jsonl python -m slm.swarm.bench.sealed        does the correct code pass its own tests here? Prints counts only.

`--briefs sealed` and `--briefs sealed_said` then work like any other set. Apps are called sealed01, sealed02 and so on, and a failed test only says that it failed.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from slm.swarm.bench.core import Brief, Miss, Op, T, eq, grade, reference_files
from slm.swarm.sandbox import Sandbox
from slm.swarm.scaffold import q


def hidden(fn: str, cases: list[dict]):
    async def test(t: T) -> None:
        c, tables = t.app.admin, {e.table: e for e in t.plan.entities}
        for n, case in enumerate(cases):
            await c.execute(f"TRUNCATE {', '.join(q(x) for x in t.names.table.values())} RESTART IDENTITY CASCADE")
            await c.execute("SET session_replication_role = replica")  # rows may point at each other in any order
            try:
                for table, rows in case["tables"].items():
                    e = tables[table]
                    start = {f.name: f.default for f in e.parsed() if f.default is not None}
                    for i, row in enumerate(sorted(rows, key=lambda r: r["id"]), 1):
                        if await t.new(e.name, **(start | {k: v for k, v in row.items() if k != "id"})) != row["id"] or row["id"] != i:
                            raise ValueError("ids must be 1, 2, 3")
            finally:
                await c.execute("SET session_replication_role = origin")
            try:
                got = await t.run(fn, case.get("id"), case["status"], **(case.get("input") or {}))
                if case["status"] < 300:
                    if case.get("answer") is not None:
                        eq(got, case["answer"])
                        if isinstance(case["answer"], list | dict) and type(got) is not type(case["answer"]):
                            raise Miss("another shape")
                    for table, rows in (case.get("after") or {}).items():
                        for row in rows:
                            eq(await t.row(tables[table].name, row["id"]), row)
            except Miss:
                raise Miss(f"failed test {n + 1}") from None

    return test


def load(told: bool = False) -> list[Brief]:
    if not os.environ.get("SLM_SEALED"):
        return []
    out = []
    for n, line in enumerate((x for x in Path(os.environ["SLM_SEALED"]).read_text().splitlines() if x.strip()), 1):
        a = json.loads(line)
        ops = [Op(o["name"], o["kind"], o["entity"], o["on"], o["rule"], o["code"], [], hidden(o["name"] if o["kind"] == "helper" else f"{o['entity']}_{o['name']}", o["cases"]),
                  inputs=o.get("inputs") or [], uses=o.get("uses") or []) for o in a["ops"]]
        out.append(Brief(f"sealed{n:02}" + "_said" * told, "sealed", a["intro"], a["entities"], ops, said=a["said"] if told else []))
    return out


async def main() -> None:
    briefs = load()
    async with Sandbox() as box:
        grades = [await grade(box, b, reference_files(b)) for b in briefs]
    print(json.dumps({"apps": len(briefs), "rules": sum(len(g.units) for g in grades), "correct code passes": sum(not x for g in grades for x in g.units.values()),
                      "apps with a problem": [b.id for b, g in zip(briefs, grades, strict=True) if not g.works]}))


if __name__ == "__main__":
    asyncio.run(main())
