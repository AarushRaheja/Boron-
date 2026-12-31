"""Do the hidden tests notice wrong code? Plants every fitting single edit in the reference code of each rule and prints the versions that still pass.
Many of those are harmless (two steps that can go in any order), so somebody has to read them.

    python -m slm.swarm.bench.planted new wild shop        sets or single briefs

 E1 comparison  : < and <=, > and >=, == and !=
 E2 swap order  : two neighbouring statements change places
 E3 sort        : sort the returned list by each of its keys, up and down; turn a sort round
 E4 input/stored: an input and the stored column with the same name change places
 E5 condition   : drop an `if`; put a step that writes under a condition of the function or its opposite; drop half of an `and`/`or`, or turn it into the other
 E6 filter      : drop one filter of a db.find; leave the record itself out of a list of its own table
 E7 arithmetic  : + and -, rounding down and up, a whole number one up or down
 E8 store       : store an unused value in each number column of the updated row
 E9 drop        : leave out one step that writes
"""

from __future__ import annotations

import ast
import asyncio
import copy
import difflib
import sys

from slm.swarm.bench import run as bench
from slm.swarm.bench.core import Brief, grade
from slm.swarm.sandbox import Sandbox
from slm.swarm.scaffold import project_files
from slm.swarm.spec import Operation, plural

FLIP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq}


def blocks(t):
    for n in ast.walk(t):
        for f in ("body", "orelse"):
            b = getattr(n, f, None)
            if isinstance(b, list) and b and isinstance(b[0], ast.stmt):
                yield b


def dbcall(n, *names):
    return (
        isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and isinstance(n.func.value, ast.Name)
        and n.func.value.id == "db"
        and n.func.attr in names
    )


def writes(s):
    return any(dbcall(n, "update", "insert", "delete") for n in ast.walk(s))


def versions(code, params, columns, table):
    """[(edit name, code)]. params: inputs of the rule; columns: {entity table: {column: type}}; table: the parent's table or ''."""
    out, seen = [], {ast.unparse(ast.parse(code))}
    base = ast.parse(code)

    def emit(name, t):
        try:
            s = ast.unparse(ast.fix_missing_locations(t))
            ast.parse(s)
        except Exception:
            return
        if s not in seen:
            seen.add(s)
            out.append((name, s))

    def at(cls):  # (index) of nodes of a class, walk order is stable under deepcopy
        return [i for i, n in enumerate(ast.walk(base)) if isinstance(n, cls)]

    def fresh(i):
        t = copy.deepcopy(base)
        return t, list(ast.walk(t))[i]

    for i in at(ast.Compare):
        n = list(ast.walk(base))[i]
        for k, op in enumerate(n.ops):
            if type(op) in FLIP:
                t, m = fresh(i)
                m.ops[k] = FLIP[type(op)]()
                emit("E1 comparison", t)
    nb = len(list(blocks(base)))
    for b in range(nb):
        L = len(list(blocks(base))[b])
        for j in range(L - 1):
            t = copy.deepcopy(base)
            x = list(blocks(t))[b]
            x[j], x[j + 1] = x[j + 1], x[j]
            emit("E2 swap order", t)
    keys = sorted({k.value for n in ast.walk(base) if isinstance(n, ast.Dict) for k in n.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)})
    f = base.body[0]
    for i in at(ast.Return):
        v = list(ast.walk(base))[i].value
        if isinstance(v, (ast.Name, ast.ListComp)):
            for k in keys:
                for rev in ("", ", reverse=True"):
                    t, m = fresh(i)
                    m.value = ast.parse(f"sorted({ast.unparse(v)}, key=lambda _x: _x[{k!r}]{rev})", mode="eval").body
                    emit("E3 sort", t)
    for i in at(ast.Call):
        n = list(ast.walk(base))[i]
        if (isinstance(n.func, ast.Name) and n.func.id == "sorted") or (isinstance(n.func, ast.Attribute) and n.func.attr == "sort"):
            t, m = fresh(i)
            if any(k.arg == "reverse" for k in m.keywords):
                m.keywords = [k for k in m.keywords if k.arg != "reverse"]
            else:
                m.keywords.append(ast.keyword("reverse", ast.Constant(True)))
            emit("E3 sort", t)
    parent = f.args.args[1].arg if len(f.args.args) > 1 and f.args.args[1].arg not in params else None
    if parent:
        for p in params:
            stored = f"{parent}[{p!r}]"
            for a, b in ((stored, p), (p, stored)):
                idx = [
                    i for i, n in enumerate(ast.walk(base)) if isinstance(n, (ast.Subscript, ast.Name)) and isinstance(n.ctx, ast.Load) and ast.unparse(n) == a
                ]
                for pick in [[i] for i in idx] + ([idx] if len(idx) > 1 else []):
                    t = copy.deepcopy(base)
                    ns = list(ast.walk(t))
                    ids = {id(ns[i]) for i in pick}

                    class R(ast.NodeTransformer):
                        def generic_visit(self, n):
                            if id(n) in ids:
                                return ast.parse(b, mode="eval").body
                            return super().generic_visit(n)

                    emit("E4 input/stored", R().visit(t))
    conds = sorted({ast.unparse(n.test) for n in ast.walk(base) if isinstance(n, ast.If)})
    for b in range(nb):
        for j, s in enumerate(list(blocks(base))[b]):
            if isinstance(s, ast.If) and not s.orelse:
                t = copy.deepcopy(base)
                x = list(blocks(t))[b]
                x[j : j + 1] = x[j].body
                emit("E5 condition", t)
            if writes(s) and not isinstance(s, (ast.If, ast.For, ast.AsyncFunctionDef)):
                for c in conds:
                    for test in (c, f"not ({c})"):
                        t = copy.deepcopy(base)
                        x = list(blocks(t))[b]
                        x[j] = ast.If(ast.parse(test, mode="eval").body, [x[j]], [])
                        emit("E5 condition", t)
                if len(list(blocks(base))[b]) > 1:
                    t = copy.deepcopy(base)
                    del list(blocks(t))[b][j]
                    emit("E9 drop", t)
    for i in at(ast.BoolOp):
        n = list(ast.walk(base))[i]
        t, m = fresh(i)
        m.op = ast.And() if isinstance(n.op, ast.Or) else ast.Or()
        emit("E5 condition", t)
        if len(n.values) > 1:
            for k in range(len(n.values)):
                t, m = fresh(i)
                del m.values[k]
                if len(m.values) == 1:
                    m.values.append(ast.Constant(isinstance(m.op, ast.And)))
                emit("E5 condition", t)
    for i in at(ast.Call):
        n = list(ast.walk(base))[i]
        if dbcall(n, "find"):
            for k in range(len(n.keywords)):
                t, m = fresh(i)
                del m.keywords[k]
                emit("E6 filter", t)
            if parent and n.args and isinstance(n.args[0], ast.Constant) and n.args[0].value == table:
                src = ast.unparse(n)
                t = copy.deepcopy(base)
                ns = list(ast.walk(t))
                target = id(ns[i])

                class S(ast.NodeTransformer):
                    def visit_Await(self, a):
                        if id(a.value) == target:
                            return ast.parse(f"[_r for _r in (await {src}) if _r['id'] != {parent}['id']]", mode="eval").body
                        return self.generic_visit(a)

                emit("E6 filter", S().visit(t))
    for i in at((ast.BinOp, ast.AugAssign)):
        n = list(ast.walk(base))[i]
        if isinstance(n.op, (ast.Add, ast.Sub)):
            t, m = fresh(i)
            m.op = ast.Sub() if isinstance(n.op, ast.Add) else ast.Add()
            emit("E7 arithmetic", t)
        if isinstance(n.op, ast.FloorDiv) and isinstance(n, ast.BinOp):
            t, m = fresh(i)
            m.left = ast.UnaryOp(ast.USub(), m.left)
            s = m
            m.left, m.right = m.left, m.right
            u = ast.unparse(m)
            t2 = copy.deepcopy(base)
            target = id(list(ast.walk(t2))[i])

            class C(ast.NodeTransformer):
                def visit_BinOp(self, x):
                    if id(x) == target:
                        return ast.parse(f"-({u})", mode="eval").body
                    return self.generic_visit(x)

            emit("E7 arithmetic", C().visit(t2))
    for i in at((ast.BinOp, ast.Compare)):
        for k, c in enumerate(ast.iter_child_nodes(list(ast.walk(base))[i])):
            if isinstance(c, ast.Constant) and type(c.value) is int:
                for d in (1, -1):
                    t, m = fresh(i)
                    list(ast.iter_child_nodes(m))[k].value = c.value + d
                    emit("E7 arithmetic", t)
    st = {n.id for n in ast.walk(f) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    ld = {n.id for n in ast.walk(f) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    for v in sorted(st - ld):
        for i in at(ast.Call):
            n = list(ast.walk(base))[i]
            if dbcall(n, "update") and n.args and isinstance(n.args[0], ast.Constant):
                for c, ty in columns.get(n.args[0].value, {}).items():
                    if ty in ("int", "integer", "number", "float", "money") and c not in {k.arg for k in n.keywords}:
                        t, m = fresh(i)
                        m.keywords.append(ast.keyword(c, ast.Name(v, ast.Load())))
                        emit("E8 store", t)
    return out


def planted(brief: Brief, op: Operation) -> list[tuple[str, str]]:
    columns = {e.table: {f.name: f.type for f in e.parsed()} for e in brief.plan().entities}
    return versions(brief.gold()[op.fn], [p.name for p in op.params()], columns, plural(op.entity))


async def survivors(box: Sandbox, brief: Brief) -> tuple[int, dict[str, list[tuple[str, str]]]]:
    """How many versions there are, and those that pass, by function name."""
    gate, plan, gold = asyncio.Semaphore(6), brief.plan(), brief.gold()

    async def passes(op: Operation, code: str) -> bool:
        async with gate:
            g = await grade(box, brief, project_files(plan, {**gold, op.fn: code}))
        return not g.broken and not g.strong[op.fn]

    jobs = [(op, kind, code) for op in plan.operations for kind, code in planted(brief, op)]
    out: dict[str, list[tuple[str, str]]] = {op.fn: [] for op in plan.operations}
    for (op, kind, code), ok in zip(jobs, await asyncio.gather(*[passes(op, code) for op, _, code in jobs]), strict=True):
        if ok:
            out[op.fn].append((kind, code))
    return len(jobs), out


async def main(names: list[str]) -> None:
    sets = {k.lower(): getattr(bench, k) for k in ("DEV", "VALID", "HELDOUT", "FRESH", "NEW", "WILD", "KEPT")}
    total = left = 0
    async with Sandbox() as box:
        for b in [b for k, some in sets.items() for b in some if k in names or b.id in names]:
            n, found = await survivors(box, b)
            total, left = total + n, left + sum(map(len, found.values()))
            for fn, some in found.items():
                was = ast.unparse(ast.parse(b.gold()[fn])).splitlines()
                print(f"\n## {b.id} {fn}" if some else "", end="")
                for kind, code in some:
                    diff = [
                        x.strip()[:200] for x in difflib.unified_diff(was, code.splitlines(), lineterm="", n=0) if x[0] in "+-" and x[:3] not in ("+++", "---")
                    ]
                    print(f"\n{kind}: " + " | ".join(diff), end="")
    print(f"\n{total} versions, {left} pass")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
