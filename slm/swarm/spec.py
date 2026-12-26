"""The contract every agent works from: entities, operations, and executable examples.

The manager writes a `BackendPlan`. Two choices keep it short enough for a small model to get right:
  - a field is one compact line (`"qty int required min 1"`), checked by `Field.parse`;
  - an operation points at the brief's numbered lines instead of copying them, so the worker reads the
    customer's own words and the manager can't paraphrase a rule wrongly.
Everything else (paths, table names, SQL types, function signatures) is computed here by code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, model_validator
from pydantic import Field as PField

SLUG = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
TYPES = ("text", "int", "number", "bool", "date", "enum", "ref")
RESERVED = {"id", "owner_id", "created_at"}
FIELD_PATTERN = (r"^[a-z][a-z0-9_]* (text|int|number|bool|date|enum\([a-z0-9_]+(,[a-z0-9_]+)*\)|ref\([a-z][a-z0-9_]*\))"
                 r"( required| unique| readonly| default [A-Za-z0-9_.-]+| min -?[0-9]+| max -?[0-9]+)*$")
SQL_TYPE = {"text": "TEXT", "int": "BIGINT", "number": "DOUBLE PRECISION", "bool": "BOOLEAN", "date": "DATE",
            "enum": "TEXT", "ref": "BIGINT"}


def plural(name: str) -> str:
    if re.search(r"[^aeiou]y$", name):
        return name[:-1] + "ies"
    return name + ("es" if name.endswith(("s", "x", "ch", "sh")) else "s")


@dataclass(frozen=True)
class Field:
    name: str
    type: str
    required: bool = False
    unique: bool = False
    readonly: bool = False
    default: Any = None
    min: int | None = None
    max: int | None = None
    values: tuple[str, ...] = ()
    ref: str | None = None

    @classmethod
    def parse(cls, line: str) -> Field:
        line = " ".join(line.split())
        if not re.match(FIELD_PATTERN, line):
            raise ValueError(f"field {line!r} must look like 'name type [required] [unique] [readonly] [default X] "
                             f"[min N] [max N]' with type one of text, int, number, bool, date, enum(a,b), ref(entity)")
        name, typ, *rest = line.split(" ")
        kw: dict[str, Any] = {}
        if typ.startswith("enum("):
            kw["values"], typ = tuple(typ[5:-1].split(",")), "enum"
        elif typ.startswith("ref("):
            kw["ref"], typ = typ[4:-1], "ref"
        i = 0
        while i < len(rest):
            if rest[i] in ("required", "unique", "readonly"):
                kw[rest[i]] = True
                i += 1
            else:
                kw[rest[i]] = rest[i + 1]
                i += 2
        for k in ("min", "max"):
            if k in kw:
                kw[k] = int(kw[k])
        if "default" in kw:
            kw["default"] = _coerce(name, typ, kw["default"], kw.get("values", ()))
        return cls(name=name, type=typ, **kw)

    def meta(self) -> dict:
        """What the generated project stores about this field (only what differs from the default)."""
        out: dict[str, Any] = {"type": self.type}
        for k in ("required", "unique", "readonly", "default", "min", "max", "ref"):
            v = getattr(self, k)
            if v not in (None, False):
                out[k] = v
        if self.default is False:
            out["default"] = False
        if self.values:
            out["values"] = list(self.values)
        return out

    def describe(self) -> str:
        t = {"enum": "one of " + "|".join(self.values), "ref": f"id of a {self.ref}"}.get(self.type, self.type)
        opt = "" if self.required or self.default is not None else ", may be None"
        return f"{self.name} ({t}{opt})"


def _coerce(name: str, typ: str, raw: str, values: tuple[str, ...]) -> Any:
    try:
        if typ == "int":
            return int(raw)
        if typ == "number":
            return float(raw)
    except ValueError:
        raise ValueError(f"field {name}: default {raw!r} is not a {typ}") from None
    if typ == "bool":
        if raw not in ("true", "false"):
            raise ValueError(f"field {name}: default must be true or false")
        return raw == "true"
    if typ == "enum" and raw not in values:
        raise ValueError(f"field {name}: default {raw!r} is not one of {values}")
    if typ in ("ref", "date"):
        raise ValueError(f"field {name}: a {typ} can't have a default")
    return raw


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


FieldLine = PField(description="name type [required] [unique] [readonly] [default X] [min N] [max N]")


class Entity(Strict):
    name: str = PField(description="singular snake_case, e.g. order")
    fields: list[str] = PField(min_length=1, max_length=14)

    def parsed(self) -> list[Field]:
        return [Field.parse(f) for f in self.fields]

    @property
    def table(self) -> str:
        return plural(self.name)


class Operation(Strict):
    """One business rule beyond plain create/read/update/delete. One worker writes one operation."""

    name: str = PField(description="the last part of the URL, or the helper function's name")
    kind: Literal["action", "query", "helper"] = PField(
        description="action = POST that changes data, query = GET that only reads, helper = shared function with no URL")
    entity: str = PField(description="the entity whose URL it lives under")
    on: Literal["one", "all"] = PField(description="one = /things/{id}/name, all = /things/name")
    inputs: list[str] = PField(default=[], max_length=8, description="request fields, same format as entity fields")
    lines: list[int] = PField(min_length=1, max_length=8, description="numbers of the brief lines that state the rule")
    uses: list[str] = PField(default=[], max_length=4, description="helper names this rule should call")

    @property
    def fn(self) -> str:
        return self.name if self.kind == "helper" else f"{self.entity}_{self.name}"

    @property
    def method(self) -> str:
        return "GET" if self.kind == "query" else "POST"

    def params(self) -> list[Field]:
        return [Field.parse(f) for f in self.inputs]

    def path(self) -> str | None:
        if self.kind == "helper":
            return None
        base = f"/api/{plural(self.entity)}"
        return f"{base}/{{id}}/{self.name}" if self.on == "one" else f"{base}/{self.name}"

    def signature(self) -> str:
        args = ["db"]
        if self.on == "one":
            args.append(self.entity)
        args += [p.name for p in self.params()]
        return f"async def {self.fn}({', '.join(args)})"


class BackendPlan(Strict):
    name: str
    entities: list[Entity] = PField(min_length=1, max_length=8)
    operations: list[Operation] = PField(max_length=16)

    @model_validator(mode="after")
    def _valid(self) -> BackendPlan:
        problems: list[str] = []
        names = [e.name for e in self.entities]
        for n in {x for x in names if names.count(x) > 1}:
            problems.append(f"entity {n} is defined twice")
        for e in self.entities:
            if not SLUG.match(e.name) or e.name in ("user", "session"):
                problems.append(f"entity name {e.name!r} must be a singular snake_case word other than user or session")
            problems += _field_problems(f"entity {e.name}", e.fields, names)
        order = {op.fn: i for i, op in enumerate(self.operations)}
        helpers = {op.fn for op in self.operations if op.kind == "helper"}
        if len(order) != len(self.operations):
            problems.append("two operations have the same name on the same entity")
        for op in self.operations:
            where = f"operation {op.name}"
            if not SLUG.match(op.name):
                problems.append(f"{where}: name must be snake_case")
            if op.entity not in names:
                problems.append(f"{where}: unknown entity {op.entity!r}; use one of {names}")
            problems += _field_problems(where, op.inputs, names)
            for u in op.uses:
                if u not in helpers or u == op.fn:
                    problems.append(f"{where}: uses {u!r}, which is not a helper; helpers are {sorted(helpers)}")
        if not problems:
            self._acyclic(problems)
        if problems:
            raise ValueError("; ".join(problems[:6]))
        return self

    def _acyclic(self, problems: list[str]) -> None:
        by = {op.fn: op for op in self.operations}
        state: dict[str, int] = {}

        def visit(fn: str) -> None:
            if state.get(fn) == 1:
                problems.append(f"helper {fn} depends on itself")
            if fn in state:
                return
            state[fn] = 1
            for u in by[fn].uses:
                visit(u)
            state[fn] = 2

        for fn in by:
            visit(fn)

    def entity(self, name: str) -> Entity:
        return next(e for e in self.entities if e.name == name)

    def op(self, fn: str) -> Operation:
        return next(o for o in self.operations if o.fn == fn)

    def meta(self) -> dict[str, dict]:
        return {e.table: {"entity": e.name, "fields": {f.name: f.meta() for f in e.parsed()}} for e in self.entities}


def _field_problems(where: str, lines: list[str], entities: list[str]) -> list[str]:
    out, seen = [], set()
    for line in lines:
        try:
            f = Field.parse(line)
        except ValueError as e:
            out.append(f"{where}: {e}")
            continue
        if f.name in RESERVED:
            out.append(f"{where}: {f.name} is added automatically, remove it")
        if f.name in seen:
            out.append(f"{where}: field {f.name} is listed twice")
        if f.ref and f.ref not in entities:
            out.append(f"{where}: ref({f.ref}) is not an entity; use one of {entities}")
        seen.add(f.name)
    return out


# --- executable examples -----------------------------------------------------


Scalar = str | int | float | bool | None


class Related(Strict):
    entity: str
    values: dict[str, Scalar]


class Example(Strict):
    """One concrete case for one operation. `row` is the record the URL points at. Links between rows are
    filled in by code, so a case only states the values that matter."""

    row: dict[str, Scalar] = PField(default={}, description="field values of the record before the call")
    related: list[Related] = PField(default=[], max_length=8, description="other records that exist before the call")
    input: dict[str, Scalar] = PField(default={}, description="request fields")
    status: int = PField(description="200 when it succeeds, else the error status from the rule")
    returns: dict[str, Scalar] = PField(default={}, description="fields the answer must have")
    after: dict[str, Scalar] = PField(default={}, description="field values of the record after the call")


class ExampleSet(Strict):
    examples: list[Example] = PField(min_length=1, max_length=5)
