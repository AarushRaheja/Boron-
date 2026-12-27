"""Runs executable examples against a live candidate and turns each miss into one plain fact.

A fact says what went in, what should have come out and what did, which is the feedback small models can use.
"""

from __future__ import annotations

import datetime
import json
from dataclasses import dataclass, field
from typing import Any

import asyncpg
import httpx

from slm.swarm.probes import answer_keys, id_as_text, one_answer, row_as_id, shape_miss, wrong_record
from slm.swarm.sandbox import App, AppBroken, Sandbox
from slm.swarm.scaffold import q
from slm.swarm.spec import BackendPlan, Example, Field, Operation


@dataclass
class Outcome:
    ok: bool
    fact: str = ""
    got: str = ""  # what the candidate did, for comparing candidates with each other
    crashed: bool = False
    seen: tuple[int, Any, dict | None] | None = None  # status, answer and the record afterwards, to score again if the case changes


@dataclass
class Report:
    outcomes: list[Outcome] = field(default_factory=list)
    broken: str = ""  # why the app didn't start at all
    misses: list[str] = field(default_factory=list)  # crashes and wrong shapes on probes
    probed: list[str] = field(default_factory=list)  # what the code did on each probe

    @property
    def passed(self) -> int:
        return sum(o.ok for o in self.outcomes)

    @property
    def ok(self) -> bool:
        return not self.broken and not self.misses and all(o.ok for o in self.outcomes)

    @property
    def crashes(self) -> int:
        return sum(o.crashed for o in self.outcomes)

    def facts(self) -> list[str]:
        return [self.broken] if self.broken else [o.fact for o in self.outcomes if not o.ok] + self.misses

    def behaviour(self) -> tuple[str, ...]:
        return (*(o.got for o in self.outcomes), *self.probed)


def _to_db(f: Field, v: Any) -> Any:
    if v is None:
        return None
    if f.type == "date" and isinstance(v, str):
        return datetime.date.fromisoformat(v)
    if f.type == "number":
        return float(v)
    if f.type in ("int", "ref"):
        return int(v)
    if f.type in ("text", "enum"):
        return str(v)
    return v


def _filler(f: Field, n: int) -> Any:
    if f.default is not None:
        return f.default
    low = f.min if f.min is not None else 1
    return {"text": f"{f.name} {n}", "enum": f.values[0] if f.values else None, "int": low, "number": float(low),
            "bool": False, "date": datetime.date.today()}.get(f.type)


class BadExample(ValueError):
    """The example itself can't be set up, so it says nothing about the code."""


async def seed(app: App, plan: BackendPlan, op: Operation, ex: Example, owner: int) -> None:
    """Insert the example's rows. The row under test is id 1 of its table; others follow in the order listed."""
    c = app.admin
    await c.execute(f"TRUNCATE {', '.join(q(e.table) for e in plan.entities)} RESTART IDENTITY CASCADE")
    names = {e.name for e in plan.entities}
    todo = ([(op.entity, ex.row)] if op.on == "one" else []) + [(r.entity, r.values) for r in ex.related]
    if op.on == "all" and ex.row:
        todo.insert(0, (op.entity, ex.row))
    count: dict[str, int] = {}
    rows: list[tuple[str, int, dict]] = []
    for name, values in todo:
        if name not in names:
            raise BadExample(f"no entity {name}")
        count[name] = count.get(name, 0) + 1
        rows.append((name, count[name], dict(values)))
    first = {}
    for name, i, _ in rows:
        first.setdefault(name, i)
    i = 0
    while i < len(rows):  # rows grow while we walk them: a required link to nothing creates its target
        name, id_, values = rows[i]
        i += 1
        fields = {f.name: f for f in plan.entity(name).parsed()}
        unknown = set(values) - set(fields)
        if unknown:
            raise BadExample(f"{name} has no field {sorted(unknown)[0]}")
        for f in fields.values():
            if f.name in values:
                continue
            if f.type != "ref":
                if f.required or f.default is not None:
                    values[f.name] = _filler(f, id_)
            elif f.ref in first and f.ref != name:
                values[f.name] = first[f.ref]
            elif f.required:
                count[f.ref] = count.get(f.ref, 0) + 1
                first.setdefault(f.ref, count[f.ref])
                rows.append((f.ref, count[f.ref], {}))
                values[f.name] = count[f.ref]
    try:
        async with c.transaction():
            await c.execute("SET LOCAL session_replication_role = replica")  # links may point at rows added later
            for name, id_, values in rows:
                e = plan.entity(name)
                fields = {f.name: f for f in e.parsed()}
                cols = {"id": id_, "owner_id": owner, **{k: _to_db(fields[k], v) for k, v in values.items()}}
                marks = ", ".join(f"${n + 1}" for n in range(len(cols)))
                await c.execute(f"INSERT INTO {q(e.table)} ({', '.join(q(k) for k in cols)}) VALUES ({marks})", *cols.values())
            for name, n in count.items():
                await c.execute(f"SELECT setval('\"{plan.entity(name).table}_id_seq\"', {n})")
    except (asyncpg.PostgresError, asyncpg.InterfaceError, ValueError, TypeError) as e:
        raise BadExample(f"{type(e).__name__}: {e}") from None


def same(want: Any, got: Any) -> bool:
    if isinstance(want, bool) or isinstance(got, bool):
        return want is got
    if isinstance(want, (int, float)) and isinstance(got, (int, float)):
        return abs(want - got) < 0.006
    if isinstance(got, (datetime.date, datetime.datetime)):
        return str(want) == got.isoformat()
    return want == got


def _show(v: Any, limit: int = 220) -> str:
    s = v if isinstance(v, str) else json.dumps(v, default=str)
    return s if len(s) <= limit else s[:limit] + "..."


def describe_case(op: Operation, ex: Example) -> str:
    parts = []
    if ex.row:
        parts.append(f"{op.entity} {_show(ex.row)}")
    parts += [f"{r.entity} {_show(r.values)}" for r in ex.related]
    parts.append(f"input {_show(ex.input)}" if ex.input else "no input")
    return "; ".join(parts)


class Dropped(RuntimeError):
    """The connection closed without an answer."""


async def call(app: App, plan: BackendPlan, op: Operation, ex: Example, headers: dict, owner: int) -> tuple[int, Any]:
    """Set the example up and make its request: status and answer. A helper's plain value comes back as {"value": x}."""
    await seed(app, plan, op, ex, owner)
    try:
        if op.kind == "helper":
            r = await app.http.post(f"/__helper__/{op.fn}", headers=headers, json={
                "table": plan.entity(op.entity).table if op.on == "one" else None, "id": 1, "input": ex.input,
                "fields": {p.name: p.meta() for p in op.params()}})
        elif op.method == "GET":
            r = await app.http.get(op.path().replace("{id}", "1"), headers=headers,
                                   params={k: str(v).lower() if isinstance(v, bool) else v for k, v in ex.input.items()})
        else:
            r = await app.http.post(op.path().replace("{id}", "1"), headers=headers, json=ex.input)
    except httpx.TimeoutException:
        return 500, {"crash": "TimeoutError: it never finished, is there an endless loop?"}
    except httpx.HTTPError as e:
        raise Dropped(type(e).__name__) from None
    try:
        body = r.json() if r.content else None
    except ValueError:
        body = r.text
    if op.kind == "helper" and r.status_code == 200 and not isinstance(body["value"], dict):
        return 200, body
    return r.status_code, body["value"] if op.kind == "helper" and r.status_code == 200 else body


def list_view(rows: list) -> dict:
    """How an example talks about a list: how many rows, and what is in the first one."""
    return {**(rows[0] if rows and isinstance(rows[0], dict) else {}), "rows": len(rows)}


async def run_example(app: App, plan: BackendPlan, op: Operation, ex: Example, headers: dict, owner: int) -> Outcome:
    status, body = await call(app, plan, op, ex, headers, owner)
    if isinstance(body, list) and ex.returns:
        body = list_view(body)
    case = describe_case(op, ex)
    if status == 500 and isinstance(body, dict) and "crash" in body:
        return Outcome(False, f"With {case}: it crashed with {body['crash']}", "crash", crashed=True)
    after = None
    if op.on == "one" or ex.after:
        row = await app.admin.fetchrow(f"SELECT * FROM {q(plan.entity(op.entity).table)} WHERE id = 1")
        after = dict(row) if row else None
    return score(op, ex, (status, body, after))


def score(op: Operation, ex: Example, seen: tuple[int, Any, dict | None]) -> Outcome:
    """Compare what the code did with what the case expects."""
    status, body, row = seen
    case = describe_case(op, ex)
    after = {k: (row or {}).get(k) for k in ex.after} if ex.after else None
    got = json.dumps([status, {k: body.get(k) for k in ex.returns} if isinstance(body, dict) else body, after],
                     default=str, sort_keys=True)

    def miss(why: str) -> Outcome:
        return Outcome(False, f"With {case}: {why}", got, seen=seen)

    ok_status = status < 300 if ex.status < 300 else status == ex.status
    if not ok_status:
        want = "success" if ex.status < 300 else f"status {ex.status}"
        return miss(f"expected {want}, got status {status} {_show(body)}")
    for k, v in ex.returns.items():
        if not isinstance(body, dict) or k not in body:
            return miss(f"the answer must have {k!r}, got {_show(body)}")
        if not same(v, body[k]):
            return miss(f"expected {k} = {_show(v)}, got {_show(body[k])}")
    for k, v in ex.after.items():
        if not same(v, after[k]):
            return miss(f"afterwards the {op.entity} should have {k} = {_show(v)}, it has {_show(after[k])}")
    return Outcome(True, "", got, seen=seen)


@dataclass
class Probe:
    """One operation and the made-up situations to run it on."""

    op: Operation
    rule: str
    cases: list[Example]


async def _state(app: App, plan: BackendPlan) -> dict:
    """Everything stored, without the columns no rule talks about."""
    return {e.table: [{k: v for k, v in dict(r).items() if k not in ("owner_id", "created_at")}
                      for r in await app.admin.fetch(f"SELECT * FROM {q(e.table)} ORDER BY id")] for e in plan.entities}


def _plain(v: Any) -> Any:
    """An answer without what differs from run to run."""
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items() if k != "created_at"}
    if isinstance(v, list):
        return [_plain(x) for x in v]
    return round(v, 2) if isinstance(v, float) else v


async def run_probe(app: App, plan: BackendPlan, probe: Probe, rep: Report, headers: dict, owner: int) -> None:
    keys, single, bad = answer_keys(probe.rule), one_answer(probe.op, probe.rule), {}
    for ex in probe.cases:
        try:
            status, body = await call(app, plan, probe.op, ex, headers, owner)
        except BadExample:
            rep.probed.append("skipped")
            continue
        why = ""
        if status == 500:
            why = f"it crashed with {body['crash']}" if isinstance(body, dict) and "crash" in body else ""
        elif status < 300:
            why = shape_miss(keys, body, single) or row_as_id(probe.rule, body) or wrong_record(plan, probe.rule, body) or id_as_text(plan, body)
        if why:  # one fact for each kind of trouble, told with the smallest situation that shows it
            text = f"With {describe_case(probe.op, ex)}: {why}"
            bad[why] = min(bad.get(why, text), text, key=len)
        done = [status, _plain(body) if status < 300 else None]
        if probe.op.kind != "query" and status < 300:
            done.append(await _state(app, plan))
        rep.probed.append(json.dumps(done, default=str, sort_keys=True))
    rep.misses += sorted(bad.values(), key=len)[:2]


async def check(box: Sandbox, files: dict[str, str], plan: BackendPlan,
                cases: list[tuple[Operation, Example]], probes: list[Probe] | None = None) -> Report:
    """Start the project and run every case. Cases that can't be set up are skipped, not counted against the code.
    A dropped connection can be the machine's fault, so the run is repeated once before the code is blamed."""
    try:
        return await _check(box, files, plan, cases, probes)
    except (Dropped, httpx.HTTPError):
        try:
            return await _check(box, files, plan, cases, probes)
        except (Dropped, httpx.HTTPError) as e:
            return Report(broken=f"the server died while answering: {e}")


async def _check(box: Sandbox, files: dict[str, str], plan: BackendPlan, cases: list[tuple[Operation, Example]],
                 probes: list[Probe] | None = None) -> Report:
    rep = Report()
    try:
        async with box.app(files) as app:
            headers, owner = await app.sign_up()
            for op, ex in cases:
                try:
                    rep.outcomes.append(await run_example(app, plan, op, ex, headers, owner))
                except BadExample:
                    rep.outcomes.append(Outcome(True, "", "skipped"))
            for p in probes or []:
                await run_probe(app, plan, p, rep, headers, owner)
    except AppBroken as e:
        rep.broken = str(e)
    return rep
