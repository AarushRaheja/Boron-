"""The manager SLM: brief in, checked plan out. And the tester, which writes cases without seeing any code."""

from __future__ import annotations

import json
import re

from pydantic import ValidationError

from slm.swarm.board import rule_text, table_line
from slm.swarm.model import Ledger, Model
from slm.swarm.spec import FIELD_PATTERN, BackendPlan, Example, ExampleSet, Field, Operation

PLAN_SYSTEM = """You turn a numbered brief for a backend into a plan. Answer with JSON only, on one line.

entities: every thing the brief describes with a list of fields. name is singular snake_case. Each field is one string:
  name type [required] [unique] [readonly] [default X] [min N] [max N]
  type is text, int, number, bool, date, enum(a,b,c) or ref(entity). whole number = int, the id of a X = ref(X),
  one of a, b = enum(a,b), starts as X = default X, set by the system = readonly, at least N = min N.
  Never list id, owner_id or created_at.
operations: one for each line that starts with GET, POST or Shared calculation. Plain create, list and delete need none.
  GET /api/things/{id}/size          -> name size, kind query, entity thing, on one
  POST /api/things/{id}/paint        -> name paint, kind action, entity thing, on one
  GET /api/things/newest             -> name newest, kind query, entity thing, on all
  Shared calculation thing_weight    -> name thing_weight, kind helper, entity the one it is about, on one
  inputs: what follows "takes", in the field format above. An id taken as input is int.
  lines: the number of the brief line. uses: names of shared calculations that line mentions.

Example brief:
1. A bike rental.
2. Bike: name (text, required); daily (whole number, at least 0, starts as 0); free (true or false, starts as true, set by the system).
3. Rental: bike (the id of a bike, required); cost (whole number, starts as 0, set by the system).
4. Shared calculation rent_price takes days (whole number, required). Returns daily times days for the bike.
5. POST /api/bikes/{id}/rent takes days (whole number, required, at least 1). If the bike is not free answer 409. Create a rental with cost from rent_price.
Example answer:
{"name":"bike rental","entities":[{"name":"bike","fields":["name text required","daily int default 0 min 0",\
"free bool default true readonly"]},{"name":"rental","fields":["bike ref(bike) required","cost int default 0 readonly"]}],\
"operations":[{"name":"rent_price","kind":"helper","entity":"bike","on":"one","inputs":["days int required"],"lines":[4],"uses":[]},\
{"name":"rent","kind":"action","entity":"bike","on":"one","inputs":["days int required min 1"],"lines":[5],"uses":["rent_price"]}]}"""


class PlanFailed(RuntimeError):
    pass


def plan_schema() -> dict:
    """The JSON schema the server enforces while decoding: field lines can't be malformed."""
    s = {"type": "string", "pattern": FIELD_PATTERN}
    slug = {"type": "string", "pattern": "^[a-z][a-z0-9_]*$"}
    op = {"name": slug, "kind": {"enum": ["action", "query", "helper"]}, "entity": slug, "on": {"enum": ["one", "all"]},
          "inputs": {"type": "array", "items": s, "maxItems": 8},
          "lines": {"type": "array", "items": {"type": "integer"}, "minItems": 1, "maxItems": 4},
          "uses": {"type": "array", "items": slug, "maxItems": 4}}
    entity = {"name": slug, "fields": {"type": "array", "items": s, "minItems": 1, "maxItems": 14}}

    def obj(p: dict) -> dict:
        return {"type": "object", "properties": p, "required": list(p), "additionalProperties": False}

    return obj({"name": {"type": "string", "maxLength": 60},
                "entities": {"type": "array", "items": obj(entity), "minItems": 1, "maxItems": 8},
                "operations": {"type": "array", "items": obj(op), "maxItems": 16}})


def numbered(brief: list[str]) -> str:
    return "\n".join(f"{i}. {x}" for i, x in enumerate(brief, 1))


def split_brief(text: str) -> list[str]:
    """Accepts numbered lines, or plain text with one statement per line."""
    lines = [re.sub(r"^\s*(?:\d+[.)]|[-*])\s+", "", x).strip() for x in text.splitlines()]
    return [x for x in lines if x]


def missed_routes(plan: BackendPlan, brief: list[str]) -> list[str]:
    """Routes the brief spells out that the plan doesn't serve. Code can check this exactly, so it does."""
    have = {(o.method, o.path()) for o in plan.operations if o.path()}
    crud = {(m, f"/api/{e.table}{s}") for e in plan.entities for m, s in
            (("GET", ""), ("POST", ""), ("GET", "/{id}"), ("PATCH", "/{id}"), ("DELETE", "/{id}"))}
    out = []
    for i, line in enumerate(brief, 1):
        for m, p in re.findall(r"\b(GET|POST|PATCH|DELETE) (/api/[\w/{}]+)", line):
            if (m, p) not in have | crud:
                out.append(f"line {i} asks for {m} {p}, which no operation provides")
    helpers = {o.name for o in plan.operations if o.kind == "helper"}
    for i, line in enumerate(brief, 1):
        m = re.match(r"Shared calculation (\w+)", line)
        if m and m.group(1) not in helpers:
            out.append(f"line {i} defines {m.group(1)}, add it as a helper")
    return out


async def make_plan(model: Model, brief: list[str], ledger: Ledger, *, tries: int = 3) -> BackendPlan:
    """Ask, check, and ask again with the exact problems. The best valid plan wins if none covers every route."""
    prompt = f"Brief:\n{numbered(brief)}"
    say, best, problems = prompt, None, "no answer"
    for n in range(tries):
        r = await model.ask(PLAN_SYSTEM, say, seed=n, temperature=0.0 if n == 0 else 0.3, max_tokens=2500, schema=plan_schema())
        ledger.add("plan", "", model.name, r)
        try:
            plan = tidy(BackendPlan.model_validate(repair(json.loads(r.text))), brief)
            gaps = missed_routes(plan, brief)
            if best is None or len(gaps) < best[0]:
                best = (len(gaps), plan)
            if not gaps:
                return plan
            problems = "; ".join(gaps[:4])
        except json.JSONDecodeError:
            problems = "the JSON was cut off; keep it short"
        except ValidationError as e:
            problems = "; ".join(x["msg"].removeprefix("Value error, ") for x in e.errors()[:3])
        say = f"{prompt}\n\nYour last plan had problems: {problems}\nLast plan:\n{r.text[:4000]}\n\nWrite the corrected plan."
    if best is None:
        raise PlanFailed(problems)
    return best[1]


def repair(raw: dict) -> dict:
    """Slips that have exactly one sensible reading are fixed here instead of costing another model call."""
    for e in raw.get("entities", []):
        # an empty default is no default, and a link can't have one the brief could mean
        e["fields"] = [re.sub(r" default (null|None|none)\b", "", f) for f in e.get("fields", [])]
        e["fields"] = [re.sub(r" default \S+", "", f) if " ref(" in f else f for f in e["fields"]]
        e["fields"] = list(dict.fromkeys(f for f in e.get("fields", []) if f.split(" ")[0] not in ("id", "owner_id", "created_at")))
    helpers = {o.get("name") for o in raw.get("operations", []) if o.get("kind") == "helper"}
    for o in raw.get("operations", []):
        o["uses"] = [u for u in dict.fromkeys(o.get("uses", [])) if u in helpers and u != o.get("name")]
        prefix = f"{o.get('entity')}_"
        if o.get("kind") != "helper" and o.get("name", "").startswith(prefix):
            o["name"] = o["name"][len(prefix):]
        # ref(x) as an input would reject a missing id with 422 before the rule can answer
        o["inputs"] = [re.sub(r"ref\([a-z0-9_]+\)", "int", f) for f in o.get("inputs", []) if f.split(" ")[0] != "id"]
    return raw


def tidy(plan: BackendPlan, brief: list[str]) -> BackendPlan:
    """Facts the brief states outright are taken from the brief: the route on an operation's own line, and helpers it names."""
    helpers = {o.name for o in plan.operations if o.kind == "helper"}
    ops = []
    for o in plan.operations:
        lines = [i for i in o.lines if 1 <= i <= len(brief)] or [1]
        text = " ".join(brief[i - 1] for i in lines)
        uses = [h for h in helpers if h != o.fn and re.search(rf"\b{h}\b", text)] or o.uses
        ops.append(o.model_copy(update={"lines": lines, "uses": sorted(uses)[:4]}))
    try:
        return BackendPlan(name=plan.name, entities=plan.entities, operations=ops)
    except ValidationError:
        return plan


# --- the tester -----------------------------------------------------------------

TEST_SYSTEM = """You write test cases for one rule of a backend. Answer with JSON only: {"examples": [...]}.
Write one case where the rule succeeds and one for each error the rule names, at most 5.

row: field values of the record in the URL. related: other records that must exist, as {"entity", "values"}.
input: the request fields. status: 200 when it succeeds, otherwise the number in the rule.
returns: fields the answer must have, only values you are certain of. after: field values of the record in the URL afterwards.
Links between records are filled in for you. The record in the URL has id 1; other records of each kind count up from 1
in the order listed (from 2 if they are the same kind as the one in the URL). Only use fields that are listed.

Example rule: POST /api/bikes/{id}/rent takes days (whole number). If the bike is not free answer 409. Set free to false,
create a rental with cost = days times daily, and return the rental.
{"examples":[{"row":{"free":true,"daily":10},"related":[],"input":{"days":3},"status":200,"returns":{"cost":30},"after":{"free":false}},\
{"row":{"free":false,"daily":10},"related":[],"input":{"days":3},"status":409,"returns":{},"after":{"free":false}}]}"""


async def write_examples(model: Model, plan: BackendPlan, op: Operation, brief: list[str], ledger: Ledger) -> list[Example]:
    """Cases for one operation. Anything the plan or the rule contradicts is thrown out by code."""
    rule = rule_text(op, brief)
    notes = "This is a function, not a URL. Its result is in returns as {\"value\": result}.\n" if op.kind == "helper" else ""
    prompt = ("Tables:\n" + "\n".join(table_line(plan, e.name) for e in plan.entities)
              + "\n\n" + "".join(f"{u}: {rule_text(plan.op(u), brief)}\n" for u in op.uses)
              + f"Rule: {rule}\n{notes}" + (f"The record in the URL is a {op.entity}.\n" if op.on == "one" else "There is no record in the URL, so row is {}.\n"))
    r = await model.ask(TEST_SYSTEM, prompt, max_tokens=900, schema=ExampleSet.model_json_schema())
    ledger.add("test", op.fn, model.name, r)
    try:
        raw = json.loads(r.text).get("examples", [])
    except (json.JSONDecodeError, AttributeError):
        return []
    out = []
    for x in raw:
        try:
            ex = Example.model_validate(x)
        except ValidationError:
            continue
        if sound(plan, op, ex, rule):
            out.append(ex)
    return out


def sound(plan: BackendPlan, op: Operation, ex: Example, rule: str) -> bool:
    """A case is only usable if it fits the plan and its error status is one the rule names."""
    names = {e.name: {f.name: f for f in e.parsed()} for e in plan.entities}
    params = {p.name: p for p in op.params()}
    if ex.status >= 300 and str(ex.status) not in rule:
        return False
    if any(r.entity not in names or not set(r.values) <= set(names[r.entity]) for r in ex.related):
        return False
    if not set(ex.row) <= set(names[op.entity]) or not set(ex.after) <= set(names[op.entity]):
        return False
    if set(ex.input) - set(params) or any(p.required and p.name not in ex.input for p in params.values()):
        return False
    for fields, values in ((names[op.entity], ex.row), (params, ex.input), *((names[r.entity], r.values) for r in ex.related)):
        if any(not _fits(fields[k], v) for k, v in values.items()):
            return False
    if ex.status >= 300 and ex.returns:
        ex.returns = {}
    return True


def _fits(f: Field, v: object) -> bool:
    if v is None:
        return not f.required
    if f.type == "enum":
        return v in f.values
    if f.type in ("int", "ref", "number"):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return False
        return (f.min is None or v >= f.min) and (f.max is None or v <= f.max)
    if f.type == "bool":
        return isinstance(v, bool)
    if f.type == "date":
        return isinstance(v, str) and bool(re.fullmatch(r"\d{4}-\d\d-\d\d", v))
    return isinstance(v, str)
