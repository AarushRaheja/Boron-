"""One worker's prompt, and turning its reply into a function we can run."""

from __future__ import annotations

import ast
import re

from slm.swarm.board import Board, links, rule_text, shared_context, unit_context
from slm.swarm.spec import BackendPlan, Operation, plural

SYSTEM = """You write one async Python function for a backend. Follow the rule exactly and write nothing else.

db methods, always awaited:
  await db.get("tables", id)                      one row as a dict, or None
  await db.find("tables", column=value, ...)      list of rows where the columns equal the values, ordered by id
  await db.insert("tables", column=value, ...)    adds a row and returns it
  await db.update("tables", id, column=value, ...)  changes a row and returns it
  await db.delete("tables", id)
Stop with an error: raise Fail(409, "message"). Everything already written is then undone.
Rows are dicts: row["status"]. Returning a row returns its latest values. A reference column holds the other row's id. Dates are datetime.date; today() is today's date.
Already done for you: sign-in, limiting rows to this user, checking input types, and loading the row in the URL.
Return a dict, a list, or a plain value. Do not return status codes.

Inputs are plain values. An id is a number: load its row with db.get before reading columns.

Tables of the examples: riders: id, name, credit. bikes: id, free, daily, dock (id of a dock). docks: id, name, size. \
rentals: id, bike (id of a bike), rider (id of a rider), cost.

Example rule: "POST /api/bikes/{id}/rent takes rider (whole number) and days (whole number). If the rider does not exist \
answer 404. If the bike is not free answer 409. Set free to false, create a rental with cost = days times daily, and return it."
```python
async def bike_rent(db, bike, rider, days):
    person = await db.get("riders", rider)
    if person is None:
        raise Fail(404, "no such rider")
    if not bike["free"]:
        raise Fail(409, "bike is not free")
    await db.update("bikes", bike["id"], free=False)
    return await db.insert("rentals", bike=bike["id"], rider=rider, cost=days * bike["daily"])
```
Example rule: "GET /api/docks/income. For each dock in id order return dock (its id) and income: the cost of all rentals of its bikes."
```python
async def dock_income(db):
    answer = []
    for dock in await db.find("docks"):
        income = 0
        for bike in await db.find("bikes", dock=dock["id"]):
            for rental in await db.find("rentals", bike=bike["id"]):
                income += rental["cost"]
        answer.append({"dock": dock["id"], "income": income})
    return answer
```"""

FIND = '  await db.find("tables", column=value, ...)      list of rows where the columns equal the values, ordered by id\n'
FAMILIAR = '      also column__gte=value (gt, lt, lte, ne, in, isnull), and order_by="column" or "-column"\n'


def instructions(db: str) -> str:
    """What a worker is told. With db="told" also about the filters and sorting that `project_files(familiar=True)` accepts."""
    return SYSTEM.replace(FIND, FIND + FAMILIAR) if db == "told" else SYSTEM


# A trained worker already knows all of that, so it is only told which job it has. Saves about 500 tokens on every call.
SHORT_SYSTEM = ("You write one async Python function for a backend, with db.get, db.find, db.insert, db.update, db.delete, "
                "Fail and today(). Follow the rule exactly.")

ALLOWED_IMPORTS = {"datetime", "math", "json", "re", "collections", "itertools", "functools", "operator", "statistics",
                   "decimal", "fractions", "typing", "string"}


def task_prompt(level: str, board: Board, op: Operation, brief: list[str]) -> str:
    parts = [shared_context(level, board.plan).rstrip(), unit_context(level, board, op, brief)]
    args = []
    if op.on == "one":
        args.append(f"{op.entity} is the row from {plural(op.entity)}, already found.")
    args += [f"{p.describe()}." for p in op.params()]
    if level != "none" and op.on == "one":
        args += [f'Its {t} are await db.find("{t}", {c}={op.entity}["id"]).' for t, c in links(board.plan, op.entity)]
    if op.kind == "query":
        args.append("This only reads, never write.")
    parts.append(f"Rule: {rule_text(op, brief)}\n" + (" ".join(args) + "\n" if args else "") +
                 f"Write:\n{op.signature()}:")
    return "\n\n".join(p for p in parts if p)


def restart_prompt(base: str, facts: list[str], many: bool = False) -> str:
    """A fresh start: what one check showed, and not the code that failed, which small models tend to repeat."""
    fact = re.sub(r" at `.*", "", facts[0], flags=re.DOTALL) if facts else ""
    return base + (f"\n\nAn earlier try by someone else was wrong. Running it showed:\n- {fact}\nRead the rule{'s' * many} again and write your own version from scratch." if fact else "")


def retry_prompt(base: str, code: str | None, facts: list[str], review: str = "") -> str:
    parts = [base]
    if code:
        parts.append(f"Your last version:\n```python\n{code}\n```")
    if facts:
        parts.append("Running it showed:\n" + "\n".join(f"- {f}" for f in facts[:3]))
    if review:
        parts.append(f"A teammate's review:\n{review}")
    parts.append("Write the whole corrected function.")
    return "\n\n".join(parts)


class BadCode(ValueError):
    """The reply isn't a usable function. The message is the fact to send back."""


def _blocks(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    found = re.findall(r"```(?:python|py)?[ \t]*\n(.*?)(?:```|\Z)", text, re.DOTALL)
    return "\n\n".join(found) if found else text


class _Awaits(ast.NodeTransformer):
    """Every db method and shared calculation is async, so where an `await` belongs is not a decision. Small models leave it
    out constantly; this puts it back, and turns generators that then contain one into lists so sum() can take them."""

    def __init__(self, names: set[str]):
        self.names = names

    def _is_async(self, node: ast.AST) -> bool:
        if not isinstance(node, ast.Call):
            return False
        f = node.func
        return (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "db") or \
            (isinstance(f, ast.Name) and f.id in self.names)

    def visit_Call(self, node: ast.Call) -> ast.AST:
        self.generic_visit(node)
        return ast.Await(node) if self._is_async(node) else node

    def visit_Await(self, node: ast.Await) -> ast.AST:
        # Drops the one in `await db.get(...)["price"]`, where it lands on the wrong part, and those nothing needed.
        return self.visit(node.value)

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> ast.AST:
        self.generic_visit(node)
        return ast.ListComp(node.elt, node.generators) if any(isinstance(n, ast.Await) for n in ast.walk(node)) else node

    def visit_comprehension(self, node: ast.comprehension) -> ast.AST:
        self.generic_visit(node)
        node.is_async = 0
        return node

    def visit_AsyncFor(self, node: ast.AsyncFor) -> ast.AST:
        self.generic_visit(node)
        return ast.For(node.target, node.iter, node.body, node.orelse)


class _Today(ast.NodeTransformer):
    """`today = today()` makes Python treat today as a local everywhere in the function. Give the variable its own name."""

    def visit_Call(self, node: ast.Call) -> ast.AST:
        node.args = [self.visit(a) for a in node.args]
        node.keywords = [self.visit(k) for k in node.keywords]
        if not (isinstance(node.func, ast.Name) and node.func.id == "today"):
            node.func = self.visit(node.func)
        return node

    def visit_Name(self, node: ast.Name) -> ast.AST:
        return ast.copy_location(ast.Name("today_date", node.ctx), node) if node.id == "today" else node


def fix_awaits(tree: ast.Module, uses: list[str]) -> ast.Module:
    names = set(uses)
    for n in ast.walk(tree):  # its own async functions too
        if isinstance(n, ast.AsyncFunctionDef):
            names.add(n.name)
    fixer = _Awaits(names)
    return ast.fix_missing_locations(fixer.visit(tree))


def extract(op: Operation, reply: str) -> str:
    """The worker's function plus any small helpers it wrote, with imports we already provide removed."""
    src = _blocks(reply)
    try:
        tree = ast.parse(src)
    except (SyntaxError, ValueError) as e:
        raise BadCode(f"SyntaxError: {getattr(e, 'msg', e)} on line {getattr(e, 'lineno', '?')}") from None
    tree = fix_awaits(tree, op.uses)
    if any(isinstance(n, ast.Name) and n.id == "today" and isinstance(n.ctx, ast.Store) for n in ast.walk(tree)):
        tree = _Today().visit(tree)
    keep, main = [], None
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [node.module or ""] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names]
            if all(n.split(".")[0] in ALLOWED_IMPORTS for n in names):
                keep.append(node)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name == op.fn:
                main = node
                keep.append(node)
            elif node.name not in op.uses:  # its own copy of a helper would hide the real one
                keep.append(node)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            keep.append(node)
    if main is None:
        raise BadCode(f"it does not define {op.fn}")
    if not isinstance(main, ast.AsyncFunctionDef):
        raise BadCode(f"{op.fn} must start with async def")
    want = ast.parse(op.signature() + ":\n    pass").body[0].args
    if [a.arg for a in main.args.args] != [a.arg for a in want.args]:
        raise BadCode(f"the first line must be exactly: {op.signature()}:")
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in ("eval", "exec", "open", "__import__", "compile"):
            raise BadCode(f"{node.id} is not allowed")
    return "\n\n".join(ast.unparse(n) for n in keep).strip()


def steps_text(steps: list[str] | None) -> str:
    return "Steps, worked out by the planner. Follow every one:\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(steps, 1)) + "\n" if steps else ""


def whole_prompt(plan: BackendPlan, brief: list[str], steps: dict[str, list[str]] | None = None) -> str:
    """Every operation of the project in one call. `steps` is what a stronger planner worked out for each of them."""
    parts = [shared_context("contract", plan).rstrip(), "Write every function below, one after the other, in one code block."]
    for op in plan.operations:
        args = [f"{p.describe()}." for p in op.params()]
        if op.on == "one":
            args.append(f"{op.entity} is the row, already found.")
            args += [f'Its {t} are await db.find("{t}", {c}={op.entity}["id"]).' for t, c in links(plan, op.entity)]
        parts.append(f"Rule: {rule_text(op, brief)}\n{' '.join(args)}\n{steps_text((steps or {}).get(op.fn))}{op.signature()}:")
    return "\n\n".join(parts)


def extract_all(plan: BackendPlan, reply: str) -> dict[str, str]:
    """Each operation's own source out of a reply that holds them all. Unusable ones are left out."""
    every, out = {o.fn for o in plan.operations}, {}
    for op in plan.operations:
        try:
            tree = ast.parse(extract(op, reply))
        except BadCode:
            continue
        names = {getattr(n, "name", "") for n in tree.body} & every - {op.fn}
        out[op.fn] = "\n\n".join(ast.unparse(n) for n in tree.body if getattr(n, "name", "") not in names)
    return out
