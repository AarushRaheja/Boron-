"""How a benchmark item is defined, rendered and graded.

A brief states every rule the hidden tests check. The swarm is given the brief text and, in the arms that isolate the
workers, the reference plan and its public examples. It is never given the reference code or the hidden tests.
"""

from __future__ import annotations

import datetime
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import asyncpg
import httpx

from slm.swarm.checks import _to_db, same
from slm.swarm.sandbox import App, AppBroken, Sandbox
from slm.swarm.scaffold import project_files, q
from slm.swarm.spec import BackendPlan, Entity, Example, Operation, Related, plural

HOUSE_RULES = """House rules for every backend:
- Python, FastAPI and Postgres (asyncpg). The database URL is in the environment variable DATABASE_URL.
- Sign-up: POST /auth/signup with {"email", "password"} answers 201 with {"token"}. Every /api route needs the header
  "Authorization: Bearer <token>" and answers 401 without a valid one. Users are in table app_users (id, email, ...).
- Each thing is stored in a table named by its plural, with exactly the fields listed, plus id (BIGSERIAL),
  owner_id (the user) and created_at. Fields set by the system can't be sent by the client (422).
- Every thing has POST /api/<plural> (201), GET /api/<plural>, GET, PATCH and DELETE /api/<plural>/{id}.
  Invalid input is 422, a missing id is 404, and one user's records are invisible to other users (404).
- Dates are JSON strings like "2026-01-31". Answers never contain owner_id."""


@dataclass
class Op:
    name: str
    kind: str
    entity: str
    on: str
    rule: str
    gold: str
    ex: list[Example]
    test: Callable[[T], Awaitable[None]]
    inputs: list[str] = field(default_factory=list)
    uses: list[str] = field(default_factory=list)


@dataclass
class Brief:
    id: str
    split: str
    intro: str
    entities: dict[str, list[str]]
    ops: list[Op]
    said: list[str] = field(default_factory=list)  # the same brief in free words, one line each for the title, every thing and every operation

    def lines(self) -> list[str]:
        """The numbered lines the manager and the workers point at."""
        if self.said:
            return list(self.said)
        out = [self.intro]
        for name, fields in self.entities.items():
            out.append(f"{name.replace('_', ' ').capitalize()}: " + "; ".join(_english(f) for f in fields) + ".")
        for op in self.ops:
            path = Operation(name=op.name, kind=op.kind, entity=op.entity, on=op.on, lines=[1]).path()
            head = f"{'GET' if op.kind == 'query' else 'POST'} {path}" if path else f"Shared calculation {op.name}"
            takes = f" takes {'; '.join(_english(f) for f in op.inputs)}." if op.inputs else "."
            out.append(f"{head}{takes} {op.rule}")
        return out

    def text(self) -> str:
        return "\n".join(f"{i}. {line}" for i, line in enumerate(self.lines(), 1))

    def plan(self) -> BackendPlan:
        """The reference plan: what a perfect manager would produce."""
        base = 2 + len(self.entities)
        return BackendPlan(
            name=self.id.replace("_", " "),
            entities=[Entity(name=n, fields=f) for n, f in self.entities.items()],
            operations=[Operation(name=o.name, kind=o.kind, entity=o.entity, on=o.on, inputs=o.inputs, uses=o.uses,
                                  lines=[base + i]) for i, o in enumerate(self.ops)])

    def examples(self) -> dict[str, list[Example]]:
        plan = self.plan()
        return {p.fn: list(o.ex) for p, o in zip(plan.operations, self.ops, strict=True)}

    def gold(self) -> dict[str, str]:
        plan = self.plan()
        return {p.fn: o.gold.strip() for p, o in zip(plan.operations, self.ops, strict=True)}


def _english(line: str) -> str:
    from slm.swarm.spec import Field

    f = Field.parse(line)
    t = {"text": "text", "int": "whole number", "number": "number", "bool": "true or false", "date": "date",
         "enum": "one of " + ", ".join(f.values), "ref": f"the id of a {(f.ref or '').replace('_', ' ')}"}[f.type]
    bits = [t]
    if f.required:
        bits.append("required")
    if f.unique:
        bits.append("unique per user")
    if f.min is not None:
        bits.append(f"at least {f.min}")
    if f.max is not None:
        bits.append(f"at most {f.max}")
    if f.default is not None:
        bits.append(f"starts as {str(f.default).lower() if isinstance(f.default, bool) else f.default}")
    if f.readonly:
        bits.append("set by the system")
    return f"{f.name} ({', '.join(bits)})"


def E(row: dict | None = None, *related: tuple[str, dict], input: dict | None = None, status: int = 200,
      returns: dict | None = None, after: dict | None = None) -> Example:
    return Example(row=row or {}, related=[Related(entity=n, values=v) for n, v in related], input=input or {},
                   status=status, returns=returns or {}, after=after or {})


# --- grading ------------------------------------------------------------------


class Miss(AssertionError):
    pass


class Names:
    """What an app calls the things and fields of the reference plan, when the brief doesn't settle a name: `birth_date` for `born`. Without a plan every
    name has to be exact. Only names are forgiven. A pair must have the same type, values and start value, and either share a word or be the only two left."""

    def __init__(self, want: BackendPlan, got: BackendPlan | None = None):
        self.table = {e.name: e.table for e in want.entities}
        self.field: dict[str, dict[str, str]] = {e.name: {} for e in want.entities}
        self.sent: dict[str, dict[str, str]] = {}
        if got is None:
            return
        have = {e.name: e for e in got.entities}
        same = {e.name: e.name for e in want.entities if e.name in have}
        lost, extra = [e.name for e in want.entities if e.name not in have], [n for n in have if n not in same]
        if len(lost) == len(extra) == 1:
            same[lost[0]] = extra[0]
        for e in want.entities:
            if e.name in same:
                self.table[e.name] = have[same[e.name]].table
                self.field[e.name] = self._pair(e.parsed(), have[same[e.name]].parsed(), same)
        theirs = {(o.kind, o.name): o for o in got.operations}
        for o in want.operations:
            if other := theirs.get((o.kind, o.name)):
                self.sent[o.fn] = self._pair(o.params(), other.params(), same)

    @staticmethod
    def _pair(want: list, got: list, things: dict[str, str]) -> dict[str, str]:
        names = {f.name for f in want} & {f.name for f in got}
        lost, extra = [f for f in want if f.name not in names], [f for f in got if f.name not in names]

        def alike(a, b) -> bool:
            return (a.type, set(a.values), a.default, things.get(a.ref, a.ref)) == (b.type, set(b.values), b.default, b.ref)

        def related(a, b) -> bool:
            return bool({w[:4] for w in a.name.split("_")} & {w[:4] for w in b.name.split("_")})

        out: dict[str, str] = {}
        for close in (related, lambda a, b: True):
            for a in [f for f in lost if f.name not in out]:
                left = [b for b in extra if b.name not in out.values() and alike(a, b)]
                rivals = [f for f in lost if f.name not in out and alike(f, a)]
                fit = [b for b in left if close(a, b)]
                if len(fit) == 1 and (close is related and sum(related(f, fit[0]) for f in rivals) == 1 or len(rivals) == len(left) == 1):
                    out[a.name] = fit[0].name
        return out

    def back(self, answer: Any) -> Any:
        """An answer with the names the test knows. One it already knows is left alone."""
        if isinstance(answer, list):
            return [self.back(x) for x in answer]
        if not isinstance(answer, dict):
            return answer
        out = {k: self.back(v) for k, v in answer.items()}
        for known in (*self.field.values(), *self.sent.values()):
            for want, got in known.items():
                if got in answer:
                    out.setdefault(want, out[got])
        return out


class T:
    """What a hidden test uses: seed rows, call the API, look at the database."""

    def __init__(self, app: App, plan: BackendPlan, me: tuple, other: tuple, names: Names | None = None):
        self.app, self.plan, self.me, self.other, self.names = app, plan, me, other, names or Names(plan)

    async def new(self, entity: str, _owner: int | None = None, **values: Any) -> int:
        from slm.swarm.checks import _filler

        e = self.plan.entity(entity)
        fields = {f.name: f for f in e.parsed()}
        for f in fields.values():
            if f.name not in values and f.type != "ref" and (f.required or f.default is not None):
                values[f.name] = _filler(f, id(values) % 100000)
        called = self.names.field[entity]
        cols = {"owner_id": _owner or self.me[1], **{called.get(k, k): _to_db(fields[k], v) for k, v in values.items()}}
        marks = ", ".join(f"${i + 1}" for i in range(len(cols)))
        return await self.app.admin.fetchval(
            f"INSERT INTO {q(self.names.table[entity])} ({', '.join(q(k) for k in cols)}) VALUES ({marks}) RETURNING id", *cols.values())

    async def row(self, entity: str, id: int) -> dict:
        r = await self.app.admin.fetchrow(f"SELECT * FROM {self.names.table[entity]} WHERE id = $1", id)
        if r is None:
            raise Miss(f"{entity} {id} is gone")
        return self.names.back(dict(r))

    async def rows(self, entity: str) -> list[dict]:
        return [self.names.back(dict(r)) for r in await self.app.admin.fetch(f"SELECT * FROM {self.names.table[entity]} ORDER BY id")]

    async def call(self, method: str, path: str, body: dict | None = None, who: tuple | None = None) -> tuple[int, Any]:
        headers = (who or self.me)[0]
        kw = {"params": body} if method == "GET" else {} if body is None else {"json": body}
        try:
            r = await self.app.http.request(method, path, headers=headers, **kw)
        except httpx.HTTPError as e:
            raise Miss(f"{method} {path}: {type(e).__name__}") from None
        try:
            return r.status_code, self.names.back(r.json()) if r.content else None
        except ValueError:
            return r.status_code, r.text

    async def run(self, op: str, id: int | None = None, status: int = 200, who: tuple | None = None, **body: Any) -> Any:
        """Call an operation by its function name and insist on the status. A helper is called through its own hook."""
        o = self.plan.op(op)
        body = {self.names.sent.get(o.fn, {}).get(k, k): v for k, v in body.items()}
        table = self.names.table[o.entity]
        if o.kind == "helper":
            if not (self.app.scaffolded):
                return None
            got, answer = await self.call("POST", f"/__helper__/{o.fn}", {
                "table": table if o.on == "one" else None, "id": id, "input": body,
                "fields": {self.names.sent.get(o.fn, {}).get(p.name, p.name): p.meta() for p in o.params()}}, who)
            answer = answer.get("value") if got == 200 else answer
        else:
            got, answer = await self.call(o.method, o.path().replace("{id}", str(id)), body, who)
        if (got >= 300 or got < 200) if status == 200 else got != status:
            raise Miss(f"{op}: expected {status}, got {got} {str(answer)[:160]}")
        return answer


def eq(got: Any, want: Any, what: str = "") -> None:
    if isinstance(want, dict) and isinstance(got, dict):
        for k, v in want.items():
            if k not in got:
                raise Miss(f"{what} has no {k}: {str(got)[:160]}")
            eq(got[k], v, f"{what}.{k}")
    elif isinstance(want, list) and isinstance(got, list):
        if len(want) != len(got):
            raise Miss(f"{what}: expected {len(want)} items, got {len(got)}")
        for i, (g, w) in enumerate(zip(got, want, strict=True)):
            eq(g, w, f"{what}[{i}]")
    elif isinstance(got, datetime.date) and isinstance(want, str):
        eq(got.isoformat(), want, what)
    elif not same(want, got):
        raise Miss(f"{what}: expected {want!r}, got {got!r}")


async def _crud(t: T, entity: str) -> None:
    """The ordinary endpoints: create, read, change, list, delete, bad input, sign-in and isolation."""
    from slm.swarm.checks import _filler

    e, called = t.plan.entity(entity), t.names.field[entity]
    base = f"/api/{t.names.table[entity]}"
    body = {}
    for f in e.parsed():
        if f.readonly:
            continue
        if f.type == "ref":
            if f.required:
                body[f.name] = await _with_parents(t, f.ref)
        elif f.required:
            v = _filler(f, 7)
            body[f.name] = v.isoformat() if isinstance(v, datetime.date) else v
    sent = {called.get(k, k): v for k, v in body.items()}
    s, row = await t.call("POST", base, sent)
    if s != 201 or not isinstance(row, dict) or "id" not in row:
        raise Miss(f"POST {base}: {s} {str(row)[:160]}")
    eq(row, body, f"POST {base}")
    if "owner_id" in row:
        raise Miss("owner_id leaked")
    one = f"{base}/{row['id']}"
    s, got = await t.call("GET", one)
    eq((s, got.get("id") if isinstance(got, dict) else None), (200, row["id"]), f"GET {one}")
    s, got = await t.call("GET", base)
    if s != 200 or not isinstance(got, list) or row["id"] not in [x.get("id") for x in got]:
        raise Miss(f"GET {base}: {s}")
    for method, path, change in (("GET", one, None), ("PATCH", one, {}), ("DELETE", one, None)):
        s, _ = await t.call(method, path, change, who=t.other)
        eq(s, 404, f"{method} {path} as another user")
    s, got = await t.call("GET", base, who=t.other)
    if s != 200 or got != []:
        raise Miss(f"another user can list {base}")
    s, _ = await t.call("GET", base, who=({}, None))
    eq(s, 401, f"GET {base} signed out")
    required = next((f for f in e.parsed() if f.required and not f.readonly), None)
    if required:
        s, _ = await t.call("POST", base, {k: v for k, v in sent.items() if k != called.get(required.name, required.name)})
        eq(s, 422, f"POST {base} without {required.name}")
    locked = next((f for f in e.parsed() if f.readonly and f.type != "ref"), None)
    if locked:
        v = _filler(locked, 1)
        s, _ = await t.call("PATCH", one, {called.get(locked.name, locked.name): v.isoformat() if isinstance(v, datetime.date) else v})
        eq(s, 422, f"PATCH {one} with system field {locked.name}")
    s, _ = await t.call("DELETE", one)
    eq(s, 204, f"DELETE {one}")
    s, _ = await t.call("GET", one)
    eq(s, 404, f"GET {one} after delete")


async def _with_parents(t: T, entity: str) -> int:
    links = {f.name: await _with_parents(t, f.ref) for f in t.plan.entity(entity).parsed() if f.ref and f.required}
    return await t.new(entity, **links)


@dataclass
class Grade:
    """`units` maps each operation to "" or its first failure; `base` does the same for the ordinary endpoints."""

    units: dict[str, str]
    base: dict[str, str]
    broken: str = ""
    strong: dict[str, str] = field(default_factory=dict)  # the same with the second tests of stronger.py on top

    @property
    def works(self) -> bool:
        return not self.broken and not any(self.units.values()) and not any(self.base.values())

    @property
    def works_strong(self) -> bool:
        return self.works and not any(self.strong.values())

    @property
    def unit_rate(self) -> float:
        return sum(not v for v in self.units.values()) / max(1, len(self.units))


async def grade(box: Sandbox, brief: Brief, files: dict[str, str], own: BackendPlan | None = None) -> Grade:
    """Hidden tests. Each one starts from empty tables, so one broken rule can't fail another rule's test. With the app's `own` plan, names that the
    brief left open may differ (see Names). Say so beside such a score, and give it for every arm."""
    from slm.swarm.bench.stronger import more

    plan, second = brief.plan(), more(brief)
    units = {o.fn: "not reached" for o in plan.operations}
    strong = dict(units)
    base = {e.name: "not reached" for e in plan.entities}
    names = Names(plan, own)
    tables = ", ".join(q(x) for x in names.table.values())
    try:
        async with box.app(files) as app:
            app.scaffolded = "src/operations/__init__.py" in files
            me, other = await app.sign_up(), await app.sign_up()
            t = T(app, plan, me, other, names)

            async def one(store: dict, key: str, test: Callable) -> None:
                try:
                    await app.admin.execute(f"TRUNCATE {tables} RESTART IDENTITY CASCADE")
                    await test()
                    store[key] = ""
                except Miss as e:
                    store[key] = str(e) or "failed"
                except (asyncpg.PostgresError, asyncpg.InterfaceError, KeyError, TypeError, ValueError, AttributeError,
                        IndexError) as e:
                    store[key] = f"{type(e).__name__}: {e}"

            for e in plan.entities:
                await one(base, e.name, lambda e=e: _crud(t, e.name))
            for o, src in zip(plan.operations, brief.ops, strict=True):
                async def both(o=o, src=src) -> None:
                    if o.kind != "helper":
                        path = o.path().replace("{id}", "1")
                        s, _ = await t.call(o.method, path, {}, who=({}, None))
                        eq(s, 401, f"{o.fn} signed out")
                    await src.test(t)
                await one(units, o.fn, both)
                strong[o.fn] = units[o.fn]
                if not units[o.fn] and o.fn in second:
                    await one(strong, o.fn, lambda f=second[o.fn]: f(t))
    except AppBroken as e:
        return Grade(units, base, str(e), strong)
    return Grade(units, base, strong=strong)


def reference_files(brief: Brief) -> dict[str, str]:
    return project_files(brief.plan(), brief.gold())
