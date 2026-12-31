"""Situations made up from the plan alone, to run code on that no example covers.

Nobody knows the right answer to a probe, so it can't say that code is right. It can say four other things without a model:
  crash   no rule asks for a crash. Mostly an optional column that is empty.
  slip    the rule says "Take price from credits" and the code never writes either field, or it adds the same row twice.
          Or it names status 409 for two cases and the code raises it for one, or the answer has a value from before an update.
  shape   a rule that says {shop, spent} wants those keys, and the answer doesn't have them.
  differ  two workers read the same rule and their code does different things here, so at least one of them is wrong.
"""

from __future__ import annotations

import ast
import datetime
import random
import re
import zlib

from slm.swarm.spec import BackendPlan, Entity, Example, Field, Operation, Related

COUNT = 12


KEYS = r"(?<!/)\{\s*(\w+(?:\s*,\s*\w+)*)\s*\}"


def answer_keys(rule: str) -> list[str]:
    """The keys a rule names for its answer, as in `Return {done, days}`. Nothing when it names none or several sets, except when the second
    describes the items of a list under the first, as in `{picked}, a list of {shelf, qty}`."""
    found = re.findall(KEYS, rule)
    inner = re.search(KEYS + r",? (?:which is )?an? list of " + KEYS, rule)
    return [k.strip() for k in found[0].split(",")] if len(found) == 1 or (len(found) == 2 and inner) else []


SEVERAL = re.compile(r"\b(?:each|every|all|list|per|those|first|rows|records)\b", re.IGNORECASE)


def one_answer(op: Operation, rule: str) -> bool:
    """The keys a rule names belong to one dict, not to every item of a list. Only said when nothing in the rule sounds like several."""
    said = rule.partition(". ")[2]
    if re.search(KEYS + r",? (?:which is )?an? list of " + KEYS, said):
        return True
    start = re.search(KEYS, said)
    sentence = said[said.rfind(". ", 0, start.start()) + 1:] if start else ""
    return bool(start) and op.on == "one" and not SEVERAL.search(sentence.partition(". ")[0])


CHANGE = re.compile(r"(?:take\b(?! from\b).*\bfrom|set|add|give|subtract|deduct|increase|decrease|reduce|raise|lower|put)\b(?! up)", re.IGNORECASE)


def slips(plan: BackendPlan, op: Operation, rule: str, code: str) -> list[str]:
    """Arithmetic on an id, and what a changing operation leaves undone or does twice, read from its code. An example can only state what happens to the record in
    the URL, so a forgotten change to another record would go unseen."""
    tree, kinds = ast.parse(code), {}
    for e in plan.entities:
        for f in e.parsed():
            kinds.setdefault(f.name, set()).add(f.type)
    for n in ast.walk(tree):
        for x in (n.left, n.right) if isinstance(n, ast.BinOp) else ():
            if isinstance(x, ast.Subscript) and isinstance(x.slice, ast.Constant) and kinds.get(x.slice.value) == {"ref"}:
                return [f"{ast.unparse(x)} is the id of a record, not an amount: get the record and calculate with its column"]
    if any(isinstance(n, ast.Call) and getattr(n.func, "id", "") == "isinstance" and "dict" in ast.unparse(n.args[-1]) for n in ast.walk(tree) if getattr(n, "args", None)):
        return ["a column never holds a record, so isinstance(..., dict) is always false and skips the work: load the record with db.get"]
    out = [f"the rule has {told} case{'s' * (told > 1)} that answer{'s' * (told == 1)} {status}, the code raises Fail({status}, ...) for {coded}"
           for status, told, coded in (unanswered(rule, tree) if op.kind != "helper" or "answer" in rule else [])]  # a calculation may be about 400 of something
    out += stale(tree)
    if op.method != "POST":
        return out[:2]
    calls = calls_in(tree, "insert") + calls_in(tree, "update")
    if not any(k.arg is None for c in calls for k in c.keywords):
        written = {k.arg for c in calls for k in c.keywords}
        for part in re.split(r"[.;,]\s+|\s+and\s+|\s+then\s+", rule):
            named = [w for w in dict.fromkeys(re.findall(r"\w+", part)) if w in kinds]
            if CHANGE.match(part.strip()) and named and not written & set(named):
                out.append(f'the rule says "{part.strip(" .")}", but the code never writes {" or ".join(named)}')
    for block in ast.walk(tree):
        body = getattr(block, "body", None)
        for a, b in zip(body, body[1:], strict=False) if isinstance(body, list) else ():
            adds = [[ast.dump(c) for c in calls_in(x, "insert")] for x in (a, b)]
            if not isinstance(a, ast.If) and set(adds[0]) & set(adds[1]):
                out.append("the code adds the same row twice, one right after the other")
    return out[:2]


def unanswered(rule: str, tree: ast.AST) -> list[tuple[str, int, int]]:
    """The error statuses a rule names more often than the code raises them: a condition the worker forgot. Conditions joined with `or` count one by one."""
    coded: dict[object, int] = {}

    def walk(node: ast.AST, ways: int) -> None:
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and node.exc.args and isinstance(node.exc.args[0], ast.Constant):
            coded[node.exc.args[0].value] = coded.get(node.exc.args[0].value, 0) + ways
        if isinstance(node, ast.If):
            both = len(node.test.values) if isinstance(node.test, ast.BoolOp) else 1
            for part, n in ((node.body, both), (node.orelse, 1)):
                for x in part:
                    walk(x, n)
        else:
            for x in ast.iter_child_nodes(node):
                walk(x, ways)

    walk(tree, 1)
    told = re.findall(r"\b4\d\d\b", rule.partition(". ")[2])
    return [(s, told.count(s), coded.get(int(s), 0)) for s in dict.fromkeys(told) if told.count(s) > coded.get(int(s), 0)]


def stale(tree: ast.AST) -> list[str]:
    """`return {"balance": card["balance"]}` after the update that changed it: the row in hand still has the value from before."""
    changed: dict[tuple[str, str], int] = {}
    for c in calls_in(tree, "update"):
        if len(c.args) == 2 and isinstance(c.args[1], ast.Subscript) and isinstance(c.args[1].value, ast.Name):
            for k in c.keywords:
                changed[(c.args[1].value.id, k.arg)] = c.lineno
    again = [(n.id, n.lineno) for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)]
    out = []
    for r in ast.walk(tree):
        for v in r.value.values if isinstance(r, ast.Return) and isinstance(r.value, ast.Dict) else ():
            if isinstance(v, ast.Subscript) and isinstance(v.value, ast.Name) and isinstance(v.slice, ast.Constant):
                name, col = v.value.id, v.slice.value
                at = changed.get((name, col))
                if at and at < r.lineno and not any(n == name and at <= line <= r.lineno for n, line in again):
                    out.append(f"{ast.unparse(v)} in the answer is still the value from before the update, use the new one")
    return out


def calls_in(node: ast.AST, method: str) -> list[ast.Call]:
    return [n for n in ast.walk(node) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == method
            and isinstance(n.func.value, ast.Name) and n.func.value.id == "db"]


def shape_miss(keys: list[str], body: object, single: bool = False) -> str:
    """What is wrong with the shape of a successful answer, or nothing."""
    if keys and single and isinstance(body, list):
        return f"the answer must be one dict with the keys {', '.join(keys)}, not a list"
    rows = body if isinstance(body, list) else [body]
    for row in rows if keys else []:
        if not isinstance(row, dict):
            what = "every item of the list" if isinstance(body, list) else "the answer"
            return f"{what} must be a dict with the keys {', '.join(keys)}"
        gone = [k for k in keys if k not in row]
        if gone:
            return f"the answer must have {', '.join(map(repr, gone))}, it has {', '.join(map(repr, row))}"
    return ""


def row_as_id(rule: str, body: object) -> str:
    """The rule says `{task, progress}: the task's id`, and the answer has the whole record there."""
    for row in body if isinstance(body, list) else [body]:
        for k, v in row.items() if isinstance(row, dict) else ():
            if isinstance(v, dict) and re.search(rf"\b{re.escape(k)}(?:'s id\b| \(its id\))", rule):
                return f"{k!r} must be only the id, a number. The answer has the whole record there: write its ['id']"
    return ""


def wrong_record(plan: BackendPlan, rule: str, body: object) -> str:
    """The rule ends with "return the habit", and the answer is the tick that was added last."""
    for e in plan.entities:
        if re.search(rf"\breturns? the {re.escape(e.name.replace('_', ' '))}(?=[.,;]|$)", rule, re.IGNORECASE):
            gone = [f.name for f in e.parsed() if not isinstance(body, dict) or f.name not in body]
            if gone:
                return f"the answer must be the {e.name} itself, with {', '.join(gone[:3])}"
    return ""


def id_as_text(plan: BackendPlan, body: object) -> str:
    """An answer whose name is a number holds the id of a member, not the member's name."""
    kinds: dict[str, set[str]] = {}
    for e in plan.entities:
        for f in e.parsed():
            kinds.setdefault(f.name, set()).add(f.type)
    for row in body if isinstance(body, list) else [body]:
        for k, v in row.items() if isinstance(row, dict) else ():
            if kinds.get(k) == {"text"} and isinstance(v, (int, float)):
                return f"{k!r} must be text, the answer has a number there. A column that links to a record holds its id: get the record first"
    return ""


def _fresh(e: Entity) -> dict:
    """The columns only the system sets, as they are in a new record. A record has them all like this or all filled in: made-up mixtures,
    such as a match that was played but has no score, are states the app never gets into, and correct code may crash there."""
    return {f.name: f.default for f in e.parsed() if f.readonly and not f.required}


def make_probes(plan: BackendPlan, op: Operation, rule: str, examples: list[Example] = (), count: int = COUNT) -> list[Example]:
    """Half of them random, half one small step away from an example, which lands on the edges of the rule. The same for every worker and every run. Values come from a small pool, so that equal values, ties and limits that are
    exactly reached happen often: that is where readings of a rule differ."""
    r = random.Random(zlib.crc32(f"{op.fn}|{rule}".encode()))
    numbers = sorted({int(n) for n in re.findall(r"(?<![\w-])\d{1,4}(?![\w-])", rule)})
    near = [x for x in examples if x.status < 300 and (x.row or x.related or x.input)] or [x for x in examples if x.row or x.related or x.input]
    steps = [y for x in near for y in _steps(plan, op, x)]
    r.shuffle(steps)
    return [_situation(plan, op, numbers, r, i) for i in range(count)] + steps[:count]


def _steps(plan: BackendPlan, op: Operation, ex: Example) -> list[Example]:
    """Every example that differs from this one in a single value, or has one of its records twice or not at all."""
    def change(f: Field, old: object, others: list) -> list:
        if f.type in ("int", "number") and isinstance(old, (int, float)):
            new = [old - 1, old + 1, *others]
        elif f.type == "bool":
            new = [not old]
        elif f.type == "enum":
            new = [v for v in f.values]
        elif f.type == "date" and isinstance(old, str):
            day = datetime.date.fromisoformat(old)
            new = [(day + datetime.timedelta(days=d)).isoformat() for d in (-1, 1)] + others
        else:
            new = []
        if not f.required and not f.readonly and f.default is None:
            new.append(None)
        low, high = f.min if f.min is not None else 0, f.max if f.max is not None else 10**9
        return [v for v in dict.fromkeys(new) if v != old and (isinstance(v, bool) or not isinstance(v, (int, float)) or low <= v <= high)]

    def others(f: Field) -> list:
        """Values of the same type anywhere in the example, so that two things that are compared become equal."""
        rows = [(op.entity, ex.row)] + [(x.entity, x.values) for x in ex.related]
        same = [v for name, row in rows for g in plan.entity(name).parsed() if g.type == f.type and (v := row.get(g.name)) is not None]
        return same + [ex.input[g.name] for g in op.params() if g.type == f.type and ex.input.get(g.name) is not None]

    def usable(entity: str, row: dict) -> list[Field]:
        """The fields worth changing: those the example mentions, and the kinds whose other values can be guessed."""
        fields = plan.entity(entity).parsed()
        whole = all(f.name in row for f in fields if f.readonly and f.default is None)
        return [f for f in fields if f.type != "ref" and (f.name in row or f.type in ("bool", "enum", "date")) and (whole or not f.readonly)]

    def copy(**new: object) -> Example:
        return Example.model_construct(**{"row": ex.row, "related": ex.related, "input": ex.input, "status": 200, "returns": {}, "after": {}} | new)

    def linked(entity: str) -> bool:
        """Something points at a record of this kind by its id. Records are numbered in order, so none can go."""
        rows = [(op.entity, ex.row)] + [(x.entity, x.values) for x in ex.related]
        return any(f.ref == entity and row.get(f.name) is not None for name, row in rows for f in plan.entity(name).parsed())

    out = []
    try:
        if op.on == "one":
            out.append(copy(row={**ex.row, **_fresh(plan.entity(op.entity))}))
            for f in usable(op.entity, ex.row):
                out += [copy(row={**ex.row, f.name: v}) for v in change(f, ex.row.get(f.name, f.default), others(f))]
        for f in op.params():
            if f.name in ex.input:
                out += [copy(input={**ex.input, f.name: v}) for v in change(f, ex.input[f.name], others(f)) if v is not None or not f.required]
        for i, x in enumerate(ex.related):
            out.append(copy(related=[*ex.related, x]))
            if not linked(x.entity):
                out.append(copy(related=ex.related[:i] + ex.related[i + 1:]))
            for f in usable(x.entity, x.values):
                out += [copy(related=[*ex.related[:i], Related(entity=x.entity, values={**x.values, f.name: v}), *ex.related[i + 1:]])
                        for v in change(f, x.values.get(f.name, f.default), others(f))]
    except (KeyError, ValueError, StopIteration):  # an example a model wrote may not fit the plan
        return out
    return out


def _situation(plan: BackendPlan, op: Operation, numbers: list[int], r: random.Random, i: int) -> Example:
    today = datetime.date.today()
    pool = [r.choice([0, 1, 2, 3]), r.choice([1, 4, 5, 7]), r.choice([10, 12, 20])] + [n + r.choice([-1, 0, 0, 1]) for n in numbers[:4]]
    days = [today + datetime.timedelta(days=d) for d in r.sample([-400, -31, -8, -2, -1, 0, 1, 2, 8, 40], 4)]
    words = r.sample(["ash", "birch", "cedar", "Elm"], 3)
    empty = r.choice([0.1, 0.5])
    size = {e.name: r.choice([1, 2, 3]) if e.name == op.entity else r.choice([0, 1, 2, 3, 4]) for e in plan.entities}
    if i == 0:
        size = {k: 1 for k in size}

    def number(f: Field) -> int:
        v = r.choice(pool)
        v = max(v, f.min) if f.min is not None else max(v, 0)
        return min(v, f.max) if f.max is not None else v

    def value(f: Field, n: int) -> object:
        if f.type == "text":
            return f"{r.choice(words)} {n}" if f.unique else r.choice(words)
        if f.type == "enum":
            return r.choice(f.values)
        if f.type == "bool":
            return r.random() < 0.5
        if f.type == "date":
            return r.choice(days).isoformat()
        return number(f)

    def row(e: Entity, n: int) -> dict:
        nothing = any(f.readonly and f.ref and not (n - 1 if f.ref == e.name else size[f.ref]) for f in e.parsed())
        out, fresh = {}, _fresh(e) if r.random() < 0.4 or nothing else {}
        for f in e.parsed():
            if f.name in fresh:
                out[f.name] = fresh[f.name]
                continue
            must = f.required or f.default is not None or f.readonly
            if f.type == "ref":
                have = n - 1 if f.ref == e.name else size[f.ref]
                if have > 0 and (must or r.random() > empty):
                    out[f.name] = r.randint(1, have)
                elif not must:
                    out[f.name] = None
            else:
                out[f.name] = value(f, n) if must or r.random() > empty else None
        return out

    rows = [(e.name, row(e, n)) for e in plan.entities for n in range(1, size[e.name] + 1)]
    mine = {}
    if op.on == "one":
        first = next(k for k, (name, _) in enumerate(rows) if name == op.entity)
        mine = rows.pop(first)[1]
    given = {}
    for f in op.params():
        if f.ref:
            given[f.name] = r.randint(1, max(size[f.ref], 1))
        elif f.type == "int" and r.random() < (0.9 if f.name in size else 0.3):  # a plain number is often the id of something
            given[f.name] = r.randint(1, max(size.get(f.name, size[op.entity]), 1))
        elif f.required or r.random() > empty:
            given[f.name] = value(f, 0)
    return Example.model_construct(row=mine, related=[Related(entity=n, values=v) for n, v in rows], input=given, status=200,
                                   returns={}, after={})
