"""Second readings of a rule, made from the code itself.

Workers misread the same few things alike: whether a limit counts, which records a rule is about, which end of a list comes first. Then every
draft agrees, every probe passes and nothing looks wrong. So plain code makes each of those small changes to the finished code, one at a time,
and runs it. A change that behaves the same on every probe doesn't matter. For the others a worker sees the rule and both versions of the one
line, and says which of them the rule means. Choosing between two readings is far easier for a small model than noticing that there are two,
and the changed code is already written and already ran, so no repair is needed.
"""

from __future__ import annotations

import ast
import asyncio
import copy
import random
import re
import zlib
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

from slm.swarm.model import Ledger, Model

if TYPE_CHECKING:
    from slm.swarm.engine import Candidate

MOST = 8  # pairs in one question
FLIP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt}

CHOOSE_SYSTEM = """You are given one rule of a backend and pairs of lines that differ in one detail. For each pair, find the words of the rule \
that decide it, say what they ask for in the case where the two lines differ, and choose the line that does it. A line `if ...: raise Fail(409)` \
refuses the request when its condition is true. db.find returns the rows where the columns equal the values, or every row when none are given.
Write one line for each pair and nothing else. Every line ends with -> A or -> B.

Example rule: "Lends copies of a book. If copies is more than the book's stock answer 409. Return the book's open loans, newest first."
Pair 1
A: if copies >= book['stock']: raise Fail(409, 'too few')
B: if copies > book['stock']: raise Fail(409, 'too few')
Pair 2
A: loans = await db.find('loans', book=book['id'], open=True)
B: loans = await db.find('loans', book=book['id'])
Pair 3
A: return sorted(loans, key=lambda x: x['day'])
B: return sorted(loans, key=lambda x: x['day'], reverse=True)
Answer:
1: "more than the book's stock": copies equal to the stock is not more, so it is allowed. -> B
2: "the book's open loans": loans that are not open are left out. -> A
3: "newest first": the latest day comes first. -> B"""


@dataclass
class Doubt:
    kind: str  # limit, filter, condition or order
    code: str  # the whole function with the change
    was: str  # the changed statement before and after
    now: str


def _changes(node: ast.AST) -> Iterator[tuple[str, ast.AST]]:
    """Every node that could stand in place of this one."""
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in FLIP:
        yield "limit", ast.Compare(node.left, [FLIP[type(node.ops[0])]()], node.comparators)
    if isinstance(node, ast.Compare) and len(node.ops) == 2:
        for i, op in enumerate(node.ops):
            if type(op) in FLIP:
                yield "limit", ast.Compare(node.left, [FLIP[type(o)]() if i == j else o for j, o in enumerate(node.ops)], node.comparators)
    if isinstance(node, ast.BoolOp):
        for i in range(len(node.values)):
            rest = node.values[:i] + node.values[i + 1:]
            yield "condition", rest[0] if len(rest) == 1 else ast.BoolOp(node.op, rest)
        limits = [isinstance(v, ast.Compare) and len(v.ops) == 1 and type(v.ops[0]) in FLIP for v in node.values]
        if sum(limits) > 1:  # two spans that may touch: both ends move together or the reading makes no sense
            yield "limit", ast.BoolOp(node.op, [ast.Compare(v.left, [FLIP[type(v.ops[0])]()], v.comparators) if x else v
                                                for v, x in zip(node.values, limits, strict=True)])
    if isinstance(node, ast.Call):
        name = getattr(node.func, "attr", getattr(node.func, "id", ""))
        if name == "find":
            for i in range(len(node.keywords)):
                yield "filter", ast.Call(node.func, node.args, node.keywords[:i] + node.keywords[i + 1:])
        if name in ("sort", "sorted"):
            up = [k for k in node.keywords if k.arg != "reverse"]
            yield "order", ast.Call(node.func, node.args, up if len(up) < len(node.keywords) else [*up, ast.keyword("reverse", ast.Constant(True))])


def _shown(stmt: ast.stmt) -> str:
    """The statement as the worker reads it: a loop without what is in it, a test with its short body."""
    if isinstance(stmt, (ast.For, ast.While)) or (isinstance(stmt, ast.If) and (len(stmt.body) > 1 or stmt.orelse)):
        return ast.unparse(stmt).split("\n")[0]
    return re.sub(r"\n\s*", " ", ast.unparse(stmt))


def doubts(code: str) -> list[Doubt]:
    """The code with one small change, for every change that is worth asking about."""
    tree, out = ast.parse(code), []
    statements = [n for n in ast.walk(tree) if isinstance(n, ast.stmt) and not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    for stmt in statements:
        for path, node in _inside(stmt):
            for kind, new in _changes(node):
                other = copy.deepcopy(tree)
                # the copy has the same order of nodes, so the same position finds the same statement
                twin = [n for n in ast.walk(other) if isinstance(n, ast.stmt) and not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))][statements.index(stmt)]
                _put(twin, path, copy.deepcopy(new))
                ast.fix_missing_locations(other)
                out.append(Doubt(kind, ast.unparse(other), _shown(stmt), _shown(twin)))
    return [d for d in {d.code: d for d in out}.values() if d.was != d.now]


def _inside(stmt: ast.stmt) -> Iterator[tuple[list[tuple[str, int | None]], ast.AST]]:
    """Every expression of a statement and the way to it, without the statements below it."""
    def walk(node: ast.AST, path: list) -> Iterator:
        for name, value in ast.iter_fields(node):
            for i, x in enumerate(value) if isinstance(value, list) else ((None, value),):
                if isinstance(x, ast.AST) and not isinstance(x, ast.stmt):
                    yield [*path, (name, i)], x
                    yield from walk(x, [*path, (name, i)])
    yield from walk(stmt, [])


def _put(root: ast.AST, path: list[tuple[str, int | None]], new: ast.AST) -> None:
    for name, i in path[:-1]:
        root = getattr(root, name) if i is None else getattr(root, name)[i]
    name, i = path[-1]
    if i is None:
        setattr(root, name, new)
    else:
        getattr(root, name)[i] = new


def choose_prompt(rule: str, some: list[Doubt], turn: int = 0) -> tuple[str, list[str]]:
    """The question, and for each pair the letter that stands for the changed line. Which one comes first is random, and the other way round in the next turn."""
    letters, parts = [], []
    for n, d in enumerate(some, 1):
        swap = (random.Random(zlib.crc32(d.code.encode())).random() < 0.5) != bool(turn % 2)
        letters.append("A" if swap else "B")
        a, b = (d.now, d.was) if swap else (d.was, d.now)
        parts.append(f"Pair {n}\nA: {a}\nB: {b}")
    return f"Rule: {rule}\n\n" + "\n\n".join(parts), letters


def read_choices(text: str, count: int) -> list[str]:
    """The letter chosen for each pair, empty where there is none."""
    out = [""] * count
    for line in text.splitlines():
        m = re.match(r"\W*(?:Pair\s+)?(\d+)\W.*\b([AB])\W*$", line.strip())
        if m and 1 <= int(m.group(1)) <= count:
            out[int(m.group(1)) - 1] = m.group(2)
    return out


async def second_reading(model: Model, ledger: Ledger, fn: str, rule: str, best: Candidate, run: Callable[[str], Awaitable[Candidate]],
                         votes: int, seed: int = 0) -> tuple[Candidate, int]:
    """The code with every change that `votes` answers in a row ask for, and the output tokens that had to be waited for.
    An answer that changes nothing ends it, so most rules cost one short call, and those with nothing to choose cost none."""
    tried = doubts(best.code)
    ran = await asyncio.gather(*[run(d.code) for d in tried])
    seen, open_ = {best.report.behaviour()}, []
    for d, c in zip(tried, ran, strict=True):
        if c.ok and c.report.behaviour() not in seen:
            seen.add(c.report.behaviour())
            open_.append((d, c))
    open_, waited = open_[:MOST], 0
    for turn in range(votes):
        if not open_:
            return best, waited
        prompt, letters = choose_prompt(rule, [d for d, _ in open_], turn)
        r = await model.ask(CHOOSE_SYSTEM, prompt, seed=seed + turn, temperature=0.7 if turn > 1 else 0.0, max_tokens=100 * len(open_))
        ledger.add("choose", fn, model.name, r)
        waited += r.tok_out
        open_ = [x for x, said, mine in zip(open_, read_choices(r.text, len(open_)), letters, strict=True) if said == mine]
    if len(open_) == 1:
        return open_[0][1], waited
    code = best.code
    for d, _ in open_:  # each was tried alone, so together they are made and run once more
        code = next((x.code for x in doubts(code) if (x.was, x.now) == (d.was, d.now)), code)
    both = await run(code) if open_ else best
    return (both if both.ok else best), waited
