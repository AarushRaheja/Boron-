"""Twin build, played out on saved runs: two models wrote the same apps, which version of every rule is kept? No model is called.

    python -m slm.swarm.bench.twin LEAD.jsonl OTHER.jsonl [--arm TEXT] [--cases cases.jsonl] [--careful 0.84]

Both versions run on the same made-up situations. Where they behave alike there is nothing to choose. Where they differ, one situation that shows it is
the question for the person who ordered the app. Their answer is played by our reference code, so it is the best case; `--careful` is how often they
answer correctly. `cases` are worked examples written by a stronger model that saw only the briefs. The hidden tests only score the result.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
from collections import Counter
from pathlib import Path

from slm.swarm.bench.core import Brief, grade
from slm.swarm.bench.fresh_more import FRESH
from slm.swarm.board import rule_text
from slm.swarm.checks import Dropped, Probe, Report, _to_db, describe_case, _show, run_probe, same
from slm.swarm.probes import make_probes
from slm.swarm.sandbox import App, AppBroken, Sandbox
from slm.swarm.scaffold import project_files, q
from slm.swarm.spec import BackendPlan, Operation

SITUATIONS = 40  # enough to tell 15 of 18 known wrong versions from correct code, 300 find no more


async def behave(box: Sandbox, plan: BackendPlan, files: dict[str, str], probes: list[Probe]) -> dict[str, list[str]]:
    """What the code does in every situation, rule by rule. An app that doesn't start behaves in no way at all."""
    out: dict[str, list[str]] = {p.op.fn: [] for p in probes}
    try:
        async with box.app(files) as app:
            headers, owner = await app.sign_up()
            for p in probes:
                rep = Report()
                await run_probe(app, plan, p, rep, headers, owner)
                out[p.op.fn] = rep.probed
    except (AppBroken, Dropped):
        pass
    return out


def matches(want: object, got: object) -> bool:
    """A worked answer names the fields that matter. Lists must agree in length and order."""
    if isinstance(want, dict):
        return isinstance(got, dict) and all(k in got and matches(v, got[k]) for k, v in want.items())
    if isinstance(want, list):
        return isinstance(got, list) and len(want) == len(got) and all(matches(a, b) for a, b in zip(want, got, strict=True))
    return same(want, got)


async def run_case(app: App, plan: BackendPlan, op: Operation, case: dict, headers: dict, owner: int, facts: list[str] | None = None) -> bool | None:
    """Does the code give the worked answer? None when the case can't be set up. What went wrong is added to `facts`."""
    def wrong(why: str) -> bool:
        if facts is not None:
            facts.append(f"{case_text(plan, op, case)}\n  {why}")
        return False

    c, tables = app.admin, {e.table: e for e in plan.entities}
    await c.execute(f"TRUNCATE {', '.join(q(t) for t in tables)} RESTART IDENTITY CASCADE")
    try:
        async with c.transaction():
            await c.execute("SET LOCAL session_replication_role = replica")
            for table, rows in case["tables"].items():
                fields = {f.name: f for f in tables[table].parsed()}
                for row in rows:
                    full = {n: f.default for n, f in fields.items() if f.default is not None} | {k: v for k, v in row.items() if k != "id"}
                    cols = {"id": row["id"], "owner_id": owner} | {k: _to_db(fields[k], v) for k, v in full.items()}
                    await c.execute(f"INSERT INTO {q(table)} ({', '.join(q(k) for k in cols)}) VALUES ({', '.join(f'${i + 1}' for i in range(len(cols)))})", *cols.values())
                await c.execute(f"SELECT setval('\"{table}_id_seq\"', {max([r['id'] for r in rows], default=0) + 1}, false)")
    except Exception as e:  # whatever is wrong with a written case, it says nothing about the code
        case["bad"] = f"{type(e).__name__}: {e}"
        return None
    n, body = case.get("id"), case.get("input") or {}
    if op.kind == "helper":
        r = await app.http.post(f"/__helper__/{op.fn}", headers=headers, json={"table": plan.entity(op.entity).table if op.on == "one" else None, "id": n or 1, "input": body,
                                                                                "fields": {p.name: p.meta() for p in op.params()}})
    elif op.method == "GET":
        r = await app.http.get(op.path().replace("{id}", str(n)), headers=headers, params={k: str(v).lower() if isinstance(v, bool) else v for k, v in body.items()})
    else:
        r = await app.http.post(op.path().replace("{id}", str(n)), headers=headers, json=body)
    if case["status"] >= 300 or r.status_code >= 300:
        return r.status_code == case["status"] or wrong(f"should answer with status {case['status']}, your code answered {r.status_code} {r.text[:300]}")
    got = r.json()
    if op.kind == "helper":
        got = got["value"]
    if case.get("answer") is not None and not matches(case["answer"], got):
        return wrong(f"should return {json.dumps(case['answer'])}\n  your code returned {json.dumps(got, default=str)[:600]}")
    for table, rows in (case.get("after") or {}).items():
        for row in rows:
            have = await c.fetchrow(f"SELECT * FROM {q(table)} WHERE id = $1", row["id"])
            if have is None or not all(same(v, have.get(k)) for k, v in row.items()):
                return wrong(f"afterwards {table} should hold {json.dumps(row)}, it holds {_show({k: have.get(k) for k in row}) if have else 'no such row'}")
    return True


def case_text(plan: BackendPlan, op: Operation, case: dict) -> str:
    rows = "\n".join(f"  {t}: {json.dumps(r)}" for t, some in case["tables"].items() for r in some)
    on = f" on the {op.entity} with id {case['id']}" if case.get("id") is not None else ""
    return f"With these rows:\n{rows or '  (no rows)'}\n  and the call {op.fn}{on} with {json.dumps(case.get('input') or {})}"


async def judge_cases(box: Sandbox, plan: BackendPlan, files: dict[str, str], cases: dict[str, list[dict]],
                      facts: dict[str, list[str]] | None = None) -> dict[str, list[bool | None]]:
    out: dict[str, list[bool | None]] = {fn: [] for fn in cases}
    try:
        async with box.app(files) as app:
            headers, owner = await app.sign_up()
            for fn, some in cases.items():
                for case in some:
                    out[fn].append(await run_case(app, plan, plan.op(fn), case, headers, owner, facts.setdefault(fn, []) if facts is not None else None))
    except AppBroken:
        pass
    return out


def load(file: str, arm: str) -> dict[tuple[str, str], dict]:
    rows = [json.loads(x) for x in Path(file).read_text().splitlines()]
    return {(r["brief"], (re.findall(r"seed=(\d+)", r["arm"]) or ["0"])[0]): r for r in rows if arm in r["arm"] and r.get("code")}


async def play(a: dict, b: dict, cases: dict[str, dict[str, list[dict]]], careful: float, show: bool) -> dict:
    briefs, total, gate = {x.id: x for x in FRESH}, Counter(), asyncio.Semaphore(3)
    keys = sorted(set(a) & set(b))
    async with Sandbox() as box:
        async def app(key: tuple[str, str]) -> None:
            async with gate:
                await one(box, briefs[key[0]], key, a[key], b[key], cases.get(key[0], {}), careful, total, show)

        await asyncio.gather(*[app(k) for k in keys])
    return {"apps": len(keys), **dict(sorted(total.items()))}


async def one(box: Sandbox, brief: Brief, key: tuple[str, str], ra: dict, rb: dict, cases: dict[str, list[dict]], careful: float, total: Counter, show: bool) -> None:
    plan, lines, rnd = brief.plan(), brief.lines(), random.Random(str(key))
    probes = [Probe(op, rule_text(op, lines), make_probes(plan, op, rule_text(op, lines), [], SITUATIONS)) for op in plan.operations]
    codes = {"a": ra["code"], "b": rb["code"], "ref": brief.gold()}
    did = {k: await behave(box, plan, project_files(plan, c, True), probes) for k, c in codes.items()}
    passed = {k: await judge_cases(box, plan, project_files(plan, codes[k], True), cases) for k in codes} if cases else {}
    picks: dict[str, dict[str, str]] = {"lead": {}, "other": {}, "cases": {}, "you": {}, "cases, then you": {}, "best possible": {}}
    for p in probes:
        fn = p.op.fn
        x, y, true = did["a"][fn], did["b"][fn], did["ref"][fn]
        good = {"a": not ra["strong"][fn], "b": not rb["strong"][fn]}
        differ = [i for i, (m, n) in enumerate(zip(x, y, strict=False)) if m != n]
        alike = len(x) == len(y) and x and not differ
        total["rules"] += 1
        total["alike, " + {(True, True): "both right", (False, False): "both wrong"}.get((good["a"], good["b"]), "one right (missed)") if alike else
              "differ, " + ("both right" if all(good.values()) else "one right" if any(good.values()) else "both wrong")] += 1
        ask = "a"
        if differ:
            i = min(differ, key=lambda i: len(describe_case(p.op, p.cases[i])))
            total["questions"] += 1
            if show:
                print(f"{key[0]} {fn}: {describe_case(p.op, p.cases[i])[:300]}\n   A {x[i][:200]}\n   B {y[i][:200]}\n   should be {true[i][:200] if i < len(true) else '?'}")
            fits = {"a": x[i] == true[i], "b": y[i] == true[i]} if i < len(true) else {"a": False, "b": False}
            answer = "b" if fits["b"] and not fits["a"] else "a"
            if fits["a"] != fits["b"] and rnd.random() > careful:
                answer = "a" if answer == "b" else "b"
            ask = answer
            total["questions where neither fits"] += not any(fits.values())
        elif not x and y:
            ask = "b"
        won = "a"
        if cases:
            na, nb = (sum(v is True for v in passed[k].get(fn, [])) for k in "ab")
            won = "b" if nb > na else "a"
            total["cases the correct code fails"] += sum(v is False for v in passed["ref"].get(fn, []))
            total["cases"] += len(cases.get(fn, []))
            decided = na != nb
        for name, pick in (("lead", "a"), ("other", "b"), ("you", ask), ("best possible", "b" if good["b"] and not good["a"] else "a"),
                           *((("cases", won), ("cases, then you", won if decided else ask)) if cases else ())):
            picks[name][fn] = pick
    for name, pick in picks.items():
        if pick:
            code = {fn: codes[k][fn] for fn, k in pick.items() if fn in codes[k]}
            g = await grade(box, brief, project_files(plan, code, True))
            right = [not v for v in g.strong.values()]
            total[f"RIGHT {name}"] += sum(right)
            total[f"WHOLE APPS {name}"] += all(right) and g.works


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("lead"), ap.add_argument("other")
    ap.add_argument("--arm", default=""), ap.add_argument("--cases", default=""), ap.add_argument("--careful", type=float, default=1.0), ap.add_argument("--show", action="store_true")
    v = ap.parse_args()
    some: dict[str, dict[str, list[dict]]] = {}
    for line in Path(v.cases).read_text().splitlines() if v.cases else ():
        c = json.loads(line)
        some.setdefault(c["app"], {}).setdefault(c["fn"], []).append(c)
    print(json.dumps(asyncio.run(play(load(v.lead, v.arm), load(v.other, v.arm), some, v.careful, v.show)), indent=1))
