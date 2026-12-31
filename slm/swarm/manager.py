"""The manager SLM: brief in, checked plan out. Plans are short plain lines, half the tokens of JSON. And the tester, which writes cases without seeing any code."""

from __future__ import annotations

import asyncio
import contextlib
import json
import re

from pydantic import ValidationError

from slm.swarm.board import rule_text, table_line
from slm.swarm.model import Ledger, Model
from slm.swarm.reader import as_rules_say, belongs_to, line_of, named_by_routes, named_in, read_brief, sent_part, settle, singular, singular_of, told_field
from slm.swarm.spec import FIELD_PATTERN, BackendPlan, Example, Field, Operation, plural

PLAN_SYSTEM = """You turn a numbered brief for a backend into a plan. Write the plan and nothing else, in this format:

thing <name>                      one for every thing the brief describes, singular, snake_case
  <field> <type> [options]        one line per field. Never id, owner_id or created_at.
do <thing> <name> <one|all> <line number>      for POST /api/<things>/{id}/<name>; "all" when the path has no {id}
ask <thing> <name> <one|all> <line number>     for GET /api/<things>/{id}/<name>; "all" when the path has no {id}
calc <name> <thing> <one|all> <line number>    for a shared calculation, with the thing it is about
  <input> <type> [options]        under do, ask and calc: what follows "takes" in that line of the brief

Types: text, int (whole number), number, bool (true or false), date, enum(a,b,c) (one of), ref(thing) (the id of a thing).
Options: required, unique, readonly (set by the system), default X (starts as X), min N (at least), max N (at most).
An input that is an id is int. Plain create, list and delete need no line.
A thing that belongs to another, or is made for, by or at it, has a ref(thing) field named after it. What is needed or always given is required, also \
when one sentence says so for several fields. What the system keeps, sets or changes is readonly, and only that.
Fields and inputs have the names that the later lines use for them: `full` if a later line says "a full room answers 409", `litres` if it adds up the \
litres. An input is what the caller sends. What a line looks up in a record or changes itself is no input.

Example brief:
1. A bike rental.
2. Bike: name (text, required); daily (whole number, at least 0, starts as 0); free (true or false, starts as true, set by the system).
3. A rental is for one bike, which must be given. Its size is small or large, small if nobody says. The system keeps the cost, a whole number that is 0 at first.
4. Shared calculation rent_price takes days (whole number, required). Returns daily times days for the bike.
5. POST /api/bikes/{id}/rent is sent the days, 1 or more. If the bike is not free answer 409. Create a rental with cost from rent_price.
6. GET /api/bikes/busy. List the bikes that are not free.
Example plan:
thing bike
  name text required
  daily int default 0 min 0
  free bool default true readonly
thing rental
  bike ref(bike) required
  size enum(small,large) default small
  cost int default 0 readonly
calc rent_price bike one 4
  days int required
do bike rent one 5
  days int required min 1
ask bike busy all 6"""


CALC = re.compile(r"[Ss]hared calculation (?:called |named )?(\w+)(?=[ :.,(])(?! for\b.*\bcalled\b)")
PLAN_SHORT = "You turn a numbered brief for a backend into a plan."


class PlanFailed(RuntimeError):
    pass


def parse_plan(text: str, brief: list[str], lenient: bool = False) -> dict:
    """The plan's lines as data. Raises ValueError that quotes the line it can't read, or leaves that line out when `lenient`."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    things: list[dict] = []
    ops: list[dict] = []
    fields: list[str] | None = None
    for raw in text.splitlines():
        line = re.sub(r"\b(default|min|max)=", r"\1 ", raw.strip().strip("`").strip())
        word = line.split(" ")
        if word[0] == "thing" and len(word) == 2:
            things.append({"name": word[1], "fields": []})
            fields = things[-1]["fields"]
        elif word[0] in ("do", "ask", "calc") and len(word) == 5 and word[3] in ("one", "all") and word[4].isdigit():
            name, entity = (word[1], word[2]) if word[0] == "calc" else (word[2], word[1])
            ops.append({"name": name, "kind": {"do": "action", "ask": "query", "calc": "helper"}[word[0]], "entity": entity,
                        "on": word[3], "lines": [int(word[4])], "inputs": []})
            fields = ops[-1]["inputs"]
        elif re.fullmatch(FIELD_PATTERN, line) and fields is not None:
            fields.append(line)
        elif word[0] == "thing":
            fields = []  # a title, not a table: names have one word
        elif not lenient and line and (raw.startswith("  ") or word[0] in ("thing", "do", "ask", "calc")):
            raise ValueError(f"can't read this line of the plan: {line[:120]}")
    things = [t for t in things if t["fields"]]
    if not things:
        raise ValueError("the plan has no things")
    return {"name": _title(brief), "entities": things, "operations": ops}


def plan_text(plan: BackendPlan) -> str:
    """The plan in the format the manager writes."""
    out = []
    for e in plan.entities:
        out += [f"thing {e.name}", *(f"  {f}" for f in e.fields)]
    for o in plan.operations:
        head = f"calc {o.name} {o.entity}" if o.kind == "helper" else f"{'do' if o.kind == 'action' else 'ask'} {o.entity} {o.name}"
        out += [f"{head} {o.on} {o.lines[0]}", *(f"  {f}" for f in o.inputs)]
    return "\n".join(out)


def numbered(brief: list[str]) -> str:
    return "\n".join(f"{i}. {x}" for i, x in enumerate(brief, 1))


def plan_prompt(brief: list[str]) -> str:
    return f"Brief:\n{numbered(brief)}"


def open_heads(brief: list[str]) -> list[str]:
    """The operations that code found in lines told in other words, as lines of a plan that wait for their inputs."""
    got = read_brief(brief)
    heads = [(c["lines"][0], f"{'do' if c['kind'] == 'action' else 'ask'} {singular_of(c['things'])} {c['name']} {c['on']} {c['lines'][0]}") for c in got.open]
    heads += [(i, f"calc {m.group(1)} <thing> one {i}") for i in got.unread if (m := CALC.search(brief[i - 1]))]
    return [x for _, x in sorted(heads)]


def open_lines(brief: list[str]) -> str:
    """With the operations written out, the manager has no reason to make up others."""
    got = read_brief(brief)
    if not got.calls and not got.open:
        return ""
    if not (heads := open_heads(brief)):
        return "\n\nWrite only the things. The operations are known already."
    return "\n\nWrite the things first. After them come these operations and no others, each followed by what its caller sends:\n" + "\n".join(heads)


async def add_open(model: Model, raw: dict, brief: list[str], ledger: Ledger, system: str) -> dict:
    """Asks again for the operations the manager skipped, and only for those: without them nobody knows what they take."""
    have = {(o["kind"], o["name"]) for o in raw["operations"]}
    kinds = {"do": "action", "ask": "query", "calc": "helper"}
    skipped = [h for h in open_heads(brief) if (kinds[(w := h.split(" "))[0]], w[1] if w[0] == "calc" else w[2]) not in have]
    if skipped:
        r = await model.ask(system, f"{plan_prompt(brief)}\n\nWrite only these operations, each followed by what its caller sends:\n" + "\n".join(skipped), max_tokens=400)
        ledger.add("plan", "", model.name, r)
        with contextlib.suppress(ValueError):
            text = "thing x\n  x text\n" + "\n".join(x for x in r.text.splitlines() if not x.startswith("thing"))
            raw["operations"] += [o for o in parse_plan(text, brief, lenient=True)["operations"] if (o["kind"], o["name"]) not in have]
    return raw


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


def missed_things(raw: dict, brief: list[str]) -> dict[str, str]:
    """Tables the brief describes ("Order item: qty (...)") that the plan left out, with their line."""
    have = {e["name"] for e in raw["entities"]}
    named = {m.group(1).lower().replace(" ", "_"): x for x in brief if (m := re.match(r"([A-Z]\w*(?: \w+){0,2}): \w+ \(", x))}
    return {k: v for k, v in named.items() if k not in have}


async def add_missed(model: Model, raw: dict, brief: list[str], ledger: Ledger, system: str) -> dict:
    """A small manager sometimes skips a table. It is asked for that line alone, which costs a fraction of a new plan.
    Only that table is taken from the answer: with so little to go on, the model likes to invent others."""
    missed = missed_things(raw, brief)
    asked = await asyncio.gather(*(model.ask(system, plan_prompt([brief[0], x]), max_tokens=300) for x in missed.values()))
    for name, r in zip(missed, asked, strict=True):
        ledger.add("plan", "", model.name, r)
        own = re.search(rf"^thing {name}\n(?:[ \t]+.*(?:\n|\Z))+", r.text, re.MULTILINE)
        with contextlib.suppress(ValueError):
            raw["entities"] += parse_plan(own.group() if own else "", brief)["entities"]
    return raw


def _as_told(field: str, line: str, names: list[str], sent: bool = False) -> str:
    """A field from a line in other words. What the system keeps can't be sent, and what has no value to start from and isn't called optional
    has to be sent. Small models forget to write either down, or write it on the wrong field. An input is `sent` by definition."""
    said = told_field(line, field.split(" ")[0], names)
    if said == "readonly" and not sent:
        return field if " readonly" in field else field.replace(" required", "") + " readonly"
    if said in ("optional", "sent") or sent:
        field = field.replace(" readonly", "")
    if said == "optional":
        return field.replace(" required", "")
    return field if re.search(r" (?:readonly|required|default)\b", field) or " bool" in field and not sent else f"{field} required"


def _in_url(line: str, inputs: list[str], fields: list[str]) -> list[str]:
    """What the URL in a line names (`/sailings?port=&day=`) and the manager left out. A field of the same name says the type."""
    query = re.search(r"/api/\S*?\?([\w=&{}]+)", line)
    names = [x.split("=")[0] for x in query[1].split("&")] if query else []
    types = {f.split(" ")[0]: f.split(" ")[1] for f in fields if " ref(" not in f}
    return [_as_told(f"{n} {types.get(n, 'text')}", line, [], sent=True) for n in dict.fromkeys(names) if re.fullmatch(r"[a-z]\w*", n) and n not in _names(inputs)]


def _inputs(op: dict, line: str, things: list[dict]) -> list[str]:
    """What an operation takes, without what the manager only read in its rule: a field of the thing a calculation is about, or another thing, unless the line
    speaks of its id. An input without limits has those of the field with the same name: whoever sends a length sends one the table can hold."""
    own = {n for t in things if t["name"] == op["entity"] for n in _names(t["fields"])}
    names, out = {t["name"] for t in things}, []
    said = sent_part(line) if op["kind"] != "helper" else line
    for f in op["inputs"]:
        name, typ, *rest = f.split(" ")
        if name not in line and len(short := own & set(name.split("_"))) == 1:
            name = short.pop()  # `new_grams`, where the line says "the new grams" and the record has `grams`
        f = " ".join([name, typ, *rest])
        if op["kind"] == "helper" and name in own or name in names and not re.search(rf"\b(?:id|{name}_id)\b", re.sub(r"\{id\}", "", line)):
            continue
        if not re.search(rf"\b{name.replace('_', '[ _]')}\b", said, re.IGNORECASE):
            continue
        same = {" ".join(re.findall(r" (?:min|max) -?\d+", x)) for t in things for x in t["fields"] if x.split(" ")[:2] == [name, typ]}
        out.append(f + ("" if re.search(r" (?:min|max) ", f) or len(same) != 1 else same.pop().replace("  ", " ")))
    return out


def _turned(fields: list[str], line: str, brief: list[str]) -> list[str]:
    """`closed` where the manager wrote `open bool default true`, if the line says that it may be closed and the rules speak of closed ones."""
    rules, out = " ".join(x for x in brief if "/api/" in x or "hared calculation" in x), []
    for f in fields:
        name, *rest = f.split(" ")
        if rest[0] == "bool" and " default true" in f and not re.search(rf"\b{name}\b", rules):
            other = [x for x in re.findall(r"\b(?:may|can|could) be (\w+)", line) if x not in _names(fields) and re.search(rf"\b{x}\b", rules)]
            f = f.replace(name, other[0], 1).replace(" default true", " default false") if len(other) == 1 else f
        out.append(f)
    return out


def _names(fields: list[str]) -> list[str]:
    return [f.split(" ")[0] for f in fields]


def _renamed(fields: list[str], brief: list[str], others: set[str], line: str) -> list[str]:
    """Fields under the names the rules use. A name that another field or thing has already is not given twice."""
    out: list[str] = []
    for f in fields:
        name, rest = f.split(" ", 1)
        mine = set(_names(fields)) - {name}
        if "_" in name and not re.search(rf"\b{name.replace('_', '[ _]')}\b", " ".join(brief), re.IGNORECASE) and mine & set(name.split("_")):
            continue  # `old_grams` next to `grams`, in a brief that has no old grams
        name = as_rules_say(name, brief, others | mine | set(_names(out)))
        if rest.startswith("int") and not re.search(rf"\b{name.replace('_', '[ _]')}\b", " ".join(brief), re.IGNORECASE):  # `duration` for "lasts a number of weeks"
            many = {x for x in re.findall(r"\b(?:number of|many) (\w+)", line) if x not in mine | others | set(_names(out))}
            name = many.pop() if len(many) == 1 else name
        out.append(f"{name} {rest}")
    return out


def with_read(raw: dict, brief: list[str]) -> dict:
    """What code read in the brief wins over what the manager wrote about the same line or thing. A route told in other words is certain too:
    the manager only says what it takes. When the brief spells out its routes, any other operation was made up."""
    got = read_brief(brief)
    new = named_by_routes(got, [e["name"] for e in raw["entities"]])
    for e in raw["entities"]:
        e["name"] = new.get(e["name"], e["name"])
        e["fields"] = [re.sub(r"\bref\((\w+)\)", lambda m: f"ref({new.get(m.group(1), m.group(1))})", f) for f in e["fields"]]
    for o in raw["operations"]:
        o["entity"] = new.get(o["entity"], o["entity"])
    for e in raw["entities"]:
        others = {n for x in raw["entities"] if x is not e for n in [x["name"], *_names(x["fields"])]}
        e["fields"] = _renamed(e["fields"], brief, others, line_of(e["name"], brief, got.unread))
    for o in raw["operations"]:
        line = brief[min(max(o["lines"][0], 1), len(brief)) - 1]
        o["inputs"] = _renamed(o["inputs"], [line], {e["name"] for e in raw["entities"]}, line)
    for e in raw["entities"]:
        sent = set(_names([f for o in raw["operations"] if o["entity"] == e["name"] for f in o["inputs"]])) - set(_names(e["fields"]))
        for x in sent:  # "its weight in grams", and a rule that is sent the new grams
            e["fields"] = [re.sub(rf"^{f.split(' ')[0]} ", f"{x} ", f) if re.search(rf"\b{f.split(' ')[0]} in {x}\b", line_of(e["name"], brief, got.unread)) else f for f in e["fields"]]
    for e in raw["entities"]:
        if line := line_of(e["name"], brief, got.unread):
            fields = [f for f in e["fields"] if " ref(" in f or named_in(line, f.split(" ")[0])] or e["fields"]
            others = [x["name"] for x in raw["entities"] if x is not e and f"ref({e['name']})" not in " ".join(x["fields"])] + list(got.things)
            fields = _turned(fields, line, brief)
            linked = " ".join(fields)
            e["fields"] = [_as_told(f, line, _names(fields)) for f in fields] + [
                f"{x} ref({x}) required" for x in dict.fromkeys(belongs_to(line, others)) if f"ref({x})" not in linked and not re.search(rf"(?:^| ){x} ", linked)]
    ops, _ = settle(got, brief, tuple(e["name"] for e in raw["entities"]))
    raw["entities"] = [{"name": n, "fields": f} for n, f in got.things.items()] + [e for e in raw["entities"] if singular(e["name"], list(got.things)) not in got.things]
    done = {o["lines"][0] for o in ops}
    names = {o["name"] for o in ops if o["kind"] == "helper"}
    mine = [o for o in raw["operations"] if not (o["kind"] == "helper" and o["name"] in names)]
    things = [e["name"] for e in raw["entities"]]
    told = []
    for c in got.open:
        same = [o for o in mine if o["kind"] != "helper" and o["name"] in (c["name"], f"{o['entity']}_{c['name']}")] or \
               [o for o in mine if o["kind"] != "helper" and o["lines"] == c["lines"]]
        entity, line = singular(c["things"], things), brief[c["lines"][0] - 1]
        # the record in the URL is not sent a second time, and no input is a list, so none is called what a table is called
        inputs = [_as_told(f, line, [], sent=True) for f in (same[0]["inputs"] if same else []) 
                  if f.split(" ")[0] not in [*map(plural, things), *([entity, f"{entity}_id"] if c["on"] == "one" else [])]]
        inputs += _in_url(line, inputs, next((e["fields"] for e in raw["entities"] if e["name"] == entity), []))
        told.append({k: v for k, v in c.items() if k != "things"} | {"entity": entity, "inputs": inputs})
    for o in mine:
        if o["kind"] == "helper" and 1 <= o["lines"][0] <= len(brief):
            o["inputs"] = [_as_told(f, brief[o["lines"][0] - 1], [], sent=True) for f in o["inputs"]]
    left = [o for o in mine if o["kind"] == "helper" and re.search(rf"calculation\b.*\b{o['name']}\b", brief[min(max(o["lines"][0], 1), len(brief)) - 1])] if got.calls or got.open else \
           [o for o in mine if not done & set(o["lines"])]
    for o in told + left:
        o["inputs"] = _inputs(o, brief[min(max(o["lines"][0], 1), len(brief)) - 1], raw["entities"])
    raw["operations"] = ops + told + left
    return raw


async def make_plan(model: Model, brief: list[str], ledger: Ledger, *, tries: int = 3, trained: bool = False, backup: Model | None = None,
                    read: bool = True) -> BackendPlan:
    """Read what the brief states outright. If that is not all of it, ask the manager, check, and ask again with the exact problems. The best
    valid plan wins if none covers every route. `backup` is asked when the manager leaves something out."""
    if read:
        ops, whole = settle(read_brief(brief), brief)
        if whole:
            with contextlib.suppress(ValidationError):
                plan = tidy(BackendPlan.model_validate(repair(with_read({"name": _title(brief), "entities": [], "operations": []}, brief))), brief)
                if not missed_routes(plan, brief):
                    return plan
    best, problems = None, "no answer"
    for who, short in ((model, trained), *([(backup, False)] if backup and (trained or backup is not model) else [])):
        prompt, system = plan_prompt(brief) + (open_lines(brief) if read and not short else ""), PLAN_SHORT if short else PLAN_SYSTEM
        say = prompt
        for n in range(tries):
            r = await who.ask(system, say, seed=n, temperature=0.0 if n == 0 else 0.3, max_tokens=2000)
            ledger.add("plan", "", who.name, r)
            try:
                raw = await add_missed(who, parse_plan(r.text, brief, lenient=n == tries - 1 and best is None), brief, ledger, system)
                if read and not short:
                    raw = await add_open(who, raw, brief, ledger, system)
                plan = tidy(BackendPlan.model_validate(repair(with_read(raw, brief) if read else raw)), brief)
                gaps = missed_routes(plan, brief)
                if best is None or len(gaps) < best[0]:
                    best = (len(gaps), plan)
                if not gaps:
                    return plan
                problems = "; ".join(gaps[:4])
            except ValidationError as e:
                problems = "; ".join(x["msg"].removeprefix("Value error, ") for x in e.errors()[:3])
            except ValueError as e:
                problems = str(e)
            say = f"{prompt}\n\nYour last plan had problems: {problems}\nLast plan:\n{r.text[:4000]}\n\nWrite the corrected plan."
    if best is None:
        raise PlanFailed(problems)
    return best[1]


def _title(brief: list[str]) -> str:
    return brief[0][:60].strip(" .") or "backend"


def _once(fields: list[str]) -> list[str]:
    """The first line about each field: a field that is listed twice is one field."""
    return list({f.split(" ")[0]: f for f in reversed(fields)}.values())[::-1]


def repair(raw: dict) -> dict:
    """Slips that have exactly one sensible reading are fixed here instead of costing another model call."""
    for e in raw.get("entities", []):
        # an empty default is no default, and a link can't have one the brief could mean
        e["fields"] = [re.sub(r" default (null|None|none)\b", "", f) for f in e.get("fields", [])]
        e["fields"] = [re.sub(r" default \S+", "", f) if " ref(" in f else f for f in e["fields"]]
        e["fields"] = _once([f for f in e.get("fields", []) if f.split(" ")[0] not in ("id", "owner_id", "created_at")])
    names = [e.get("name", "") for e in raw.get("entities", [])]
    for e in raw.get("entities", []):
        e["fields"] = [re.sub(r"\bref\((\w+)\)", lambda m: f"ref({singular(m.group(1), names)})", f) for f in e["fields"]]
    helpers = {o.get("name") for o in raw.get("operations", []) if o.get("kind") == "helper"}
    for o in raw.get("operations", []):
        o["entity"] = singular(o.get("entity", ""), names)
        o["uses"] = [u for u in dict.fromkeys(o.get("uses", [])) if u in helpers and u != o.get("name")]
        prefix = f"{o.get('entity')}_"
        if o.get("kind") != "helper" and o.get("name", "").startswith(prefix):
            o["name"] = o["name"][len(prefix):]
        # ref(x) as an input would reject a missing id with 422 before the rule can answer
        o["inputs"] = [re.sub(r"ref\([a-z0-9_]+\)", "int", f) for f in _once(o.get("inputs", [])) if f.split(" ")[0] != "id"]
    return raw


ROUTE = r"\b(?:GET|POST|PATCH|DELETE) /api/"


def _stated(field: str, thing: str, brief: list[str]) -> str:
    """A field the brief says is set by the system can't be sent by a client, whatever the plan says."""
    name = field.split(" ")[0]
    line = next((x for x in brief if re.match(rf"{thing.replace('_', ' ')}: ", x, re.IGNORECASE)), "")
    said = re.search(rf"(?:[:;] ){name} \(([^()]*(?:\([^()]*\)[^()]*)*)\)", line)
    if said and "set by the system" in said.group(1) and " readonly" not in field:
        return field.replace(" required", "") + " readonly"
    return field


def _as_stated(o: Operation, brief: list[str]) -> Operation:
    """The same operation as POST or GET, with or without {id}, whichever the brief spells out."""
    text = " ".join(brief)
    kinds = ["query", "action"] if o.kind == "query" else ["action", "query"]
    ways = [o.model_copy(update={"kind": k, "on": on}) for on in (o.on, "all" if o.on == "one" else "one") for k in kinds]
    return next((x for x in ways if re.search(rf"{x.method} {re.escape(x.path())}(?![\w/])", text)), o)


def tidy(plan: BackendPlan, brief: list[str]) -> BackendPlan:
    """Facts the brief states outright are taken from the brief: an operation's route and the line it is on, whether it takes anything,
    the helpers it names, and which fields the system sets. A helper that stands for a line with a route of its own was made up."""
    ops, free = [], set(read_brief(brief).unread)  # lines told in other words may name what they take anywhere but in the answer
    for o in plan.operations:
        if o.kind == "helper":
            at = [i for i, x in enumerate(brief, 1) if re.search(rf"Shared calculation {o.name}\b", x)] or [i for i in o.lines if 1 <= i <= len(brief)]
            if at and re.search(ROUTE, brief[at[0] - 1]):
                continue
        else:
            o = _as_stated(o, brief)
            at = [i for i, x in enumerate(brief, 1) if re.search(rf"{o.method} {re.escape(o.path())}(?![\w/])", x)] or \
                 [i for i in o.lines if 1 <= i <= len(brief)]
        lines = at[:1] or [1]
        text = brief[lines[0] - 1]
        named = re.search(ROUTE + "|Shared calculation ", text)
        said, after = (re.sub(r"\{[^{}]*\}", "", text), "") if lines[0] in free else (text, r"\btakes\b.*")
        inputs = [f for f in o.inputs if re.search(rf"{after}\b{f.split(' ')[0].replace('_', '[ _]')}\b", said)] if named else o.inputs
        ops.append(o.model_copy(update={"lines": lines, "inputs": inputs}))
    helpers = {o.name for o in ops if o.kind == "helper"}
    ops = [o.model_copy(update={"uses": sorted([h for h in helpers if h != o.fn and re.search(rf"\b{h}\b", brief[o.lines[0] - 1])]
                                               or [u for u in o.uses if u in helpers])[:4]}) for o in ops]
    try:
        return BackendPlan(name=plan.name, operations=ops,
                           entities=[e.model_copy(update={"fields": [_stated(f, e.name, brief) for f in e.fields]}) for e in plan.entities])
    except ValidationError:
        return plan


# --- the tester -----------------------------------------------------------------

TEST_SYSTEM = """You write test cases for one rule of a backend: one where it succeeds and one for each error the rule names, at \
most 5. Write the cases and nothing else, in this format:

case <status>                       200 when it succeeds, otherwise the number in the rule
  row <field>=<value>, ...          the record in the URL
  with <thing> <field>=<value>, ... another record that exists; repeat the line for more
  send <field>=<value>, ...         the request
  get <field>=<value>, ...          what the answer must contain; only values you are certain of
  then <field>=<value>, ...         the record in the URL afterwards

Leave out lines you don't need, and links between records: they are filled in for you. The record in the URL has id 1. Other \
records count up from 1 in the order listed, from 2 if they are the same kind as the one in the URL. Only use fields that are \
listed. Keep numbers small. The result of a shared calculation is "get value=...". When the \
answer is a list, "get rows=2, name=a" means two rows and a first row with name a.

Example rule: POST /api/bikes/{id}/rent takes days (whole number). If the bike is not free answer 409. Set free to false,
create a rental with cost = days times daily, and return the rental.
case 200
  row free=true, daily=10
  send days=3
  get cost=30
  then free=false
case 409
  row free=false, daily=10
  send days=3
  then free=false"""


TEST_SHORT = "You write test cases for one rule of a backend: one where it succeeds and one for each error the rule names."


def test_prompt(plan: BackendPlan, op: Operation, brief: list[str]) -> str:
    return ("Tables:\n" + "\n".join(table_line(plan, e.name) for e in plan.entities)
            + "\n\n" + "".join(f"{u}: {rule_text(plan.op(u), brief)}\n" for u in op.uses) + f"Rule: {rule_text(op, brief)}\n"
            + (f"The record in the URL is a {op.entity}." if op.on == "one" else "There is no record in the URL, so use no row or then."))


async def write_examples(model: Model, plan: BackendPlan, op: Operation, brief: list[str], ledger: Ledger, trained: bool = False,
                         backup: Model | None = None, complete: bool = False) -> list[Example]:
    """Cases for one operation. Anything the plan or the rule contradicts is thrown out by code. If that leaves no case where the
    rule succeeds, the backup model is asked too: without one, code that does nothing useful would pass.
    With `complete` it is also asked for every error the rule names that has no case yet."""
    rule, out = rule_text(op, brief), []
    named = list(dict.fromkeys(re.findall(r"\b4\d\d\b", rule))) if complete else []
    for m, short in ((model, trained), *([(backup, False)] if backup and (trained or backup is not model) else [])):
        gone = [s for s in named if not any(str(ex.status) == s for ex in out)] if out else []
        want = f"\n\nWrite only these cases: {', '.join(['200'] * (not any(ex.status < 300 for ex in out)) + gone)}." if gone else ""
        r = await m.ask(TEST_SHORT if short else TEST_SYSTEM, test_prompt(plan, op, brief) + want, max_tokens=600)
        ledger.add("test", op.fn, m.name, r)
        out += [ex for ex in parse_cases(r.text, plan, op) if sound(plan, op, ex, rule) and ex not in out]
        if any(ex.status < 300 for ex in out) and all(any(str(ex.status) == s for ex in out) for s in named):
            break
    return out


def parse_cases(text: str, plan: BackendPlan | None = None, op: Operation | None = None) -> list[Example]:
    """Reads what it can. A case with a line that makes no sense is skipped, not guessed at."""
    raw: list[dict | None] = []
    for line in text.splitlines():
        word, _, rest = line.strip().strip("`").partition(" ")
        if word == "case":
            raw.append({"status": int(rest), "rows": [], "related": []} if rest.strip().isdigit() else None)
        elif not raw or raw[-1] is None or not word:
            continue
        elif word in ("row", "send", "get", "then"):
            values = _pairs(rest)
            if values is None:
                raw[-1] = None
            elif word == "row":
                raw[-1]["rows"].append(values)
            else:
                raw[-1][{"send": "input", "get": "returns", "then": "after"}[word]] = values
        elif word == "with":
            name, _, rest = rest.partition(" ")
            values = _pairs(rest)
            if values is None:
                raw[-1] = None
            else:
                raw[-1]["related"].append({"entity": name, "values": values})
    out = []
    for x in filter(None, raw):
        rows = x.pop("rows")
        if plan and op:
            _place(plan, op, x, rows)
        elif rows:
            x["row"] = rows[-1]
        with contextlib.suppress(ValidationError):
            out.append(Example.model_validate(x))
    return out[:5]


def _place(plan: BackendPlan, op: Operation, x: dict, rows: list[dict]) -> None:
    """Models write every record as a `row`. Its fields say which table it is from, so only the one that fits the URL stays there."""
    fields = {e.name: {f.name for f in e.parsed()} for e in plan.entities}
    moved = []
    for values in rows:
        values.pop("id", None)
        fits = [n for n in fields if set(values) <= fields[n]]
        if op.on == "one" and "row" not in x and (op.entity in fits or not fits):
            x["row"] = values
        elif len(fits) == 1:
            moved.append({"entity": fits[0], "values": values})
        else:
            x.setdefault("row", values)
    x["related"] = moved + x["related"]
    if not set(x.get("after", {})) <= fields[op.entity]:  # it describes some other record, so it says nothing about this one
        del x["after"]
    x["input"] = {k: v for k, v in x.get("input", {}).items() if k in {p.name for p in op.params()}}


def cases_text(cases: list[Example]) -> str:
    """Cases in the format the tester writes."""
    out = []
    for x in cases:
        out.append(f"case {x.status}")
        lines = [("row", x.row), *((f"with {r.entity}", r.values) for r in x.related), ("send", x.input), ("get", x.returns), ("then", x.after)]
        for word, values in lines:
            if values or word.startswith("with "):
                out.append(f"  {word} " + ", ".join(f"{k}={v if isinstance(v, str) else json.dumps(v)}" for k, v in values.items()))
    return "\n".join(x.rstrip() for x in out)


def _pairs(text: str) -> dict | None:
    out = {}
    for part in filter(None, re.split(r",\s*(?=[a-z_][a-z0-9_]*=)", text.strip().rstrip(","))):
        k, eq, v = part.partition("=")
        if not eq or not re.fullmatch(r"[a-z_][a-z0-9_]*", k.strip()):
            return None
        v = v.strip()
        try:
            out[k.strip()] = json.loads(v)
        except ValueError:
            out[k.strip()] = None if v in ("None", "none") else v.strip("'\"")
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
    if ex.status >= 300:  # an error undoes everything, so there is nothing else to check
        ex.returns, ex.after = {}, {}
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
