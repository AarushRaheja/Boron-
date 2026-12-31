"""Turns practice rules into training examples, in exactly the prompts the swarm uses.

  write   the rule, answered by the solution. In a sample of 400 rules run on 16 situations each, no solution crashed; 28 rules
          could never succeed and `check` drops those.
  repair  the rule plus a real failed attempt of the model being trained and what running it showed, answered by the solution.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import random
import re
from pathlib import Path

from slm.swarm.board import Board, rule_text
from slm.swarm.checks import (
    BadExample,
    Dropped,
    Report,
    _check,
    call,
    list_view,
    run_example,
)
from slm.swarm.manager import (
    PLAN_SHORT,
    TEST_SHORT,
    cases_text,
    plan_prompt,
    plan_text,
    sound,
    test_prompt,
)
from slm.swarm.model import Model
from slm.swarm.sandbox import AppBroken, Sandbox
from slm.swarm.scaffold import project_files, q
from slm.swarm.spec import Example, Related, plural
from slm.swarm.train.tasks import Task, make, make_project
from slm.swarm.worker import (
    SHORT_SYSTEM,
    SYSTEM,
    BadCode,
    extract,
    retry_prompt,
    task_prompt,
)


async def settle(box: Sandbox, task: Task, most: tuple[int, int] = (3, 1)) -> list[Example] | None:
    """Run the solution on every situation and write down what it did: at most `most` cases for a success and for each kind of refusal.
    None when it crashes anywhere or never succeeds, because then the rule is no good for teaching."""
    op, seen, kept = task.plan.op(task.fn), {}, []
    try:
        async with box.app(project_files(task.plan, task.gold)) as app:
            headers, owner = await app.sign_up()
            for ex in task.cases:
                try:
                    status, body = await call(app, task.plan, op, ex, headers, owner)
                except BadExample:
                    continue
                if status == 500:
                    return None
                if seen.get(status, 0) >= most[status >= 300]:
                    continue
                seen[status] = seen.get(status, 0) + 1
                after = {}
                if op.on == "one":
                    row = await app.admin.fetchrow(f"SELECT * FROM {q(task.plan.entity(op.entity).table)} WHERE id = 1")
                    after = {f.name: _plain(row[f.name]) for f in task.plan.entity(op.entity).parsed()}
                shown = list_view(body) if isinstance(body, list) else body
                returns = {k: v for k, v in shown.items() if k not in ("id", "created_at")} if status < 300 and isinstance(shown, dict) else {}
                kept.append(ex.model_copy(update={"status": status, "returns": returns, "after": after}))
    except (AppBroken, Dropped):
        return None
    return kept if any(e.status < 300 for e in kept) else None


def _plain(v: object) -> object:
    return v.isoformat() if hasattr(v, "isoformat") else v


def _board(task: Task) -> Board:
    board = Board(task.plan)
    for fn in task.plan.op(task.fn).uses:
        board.code[fn] = task.gold[fn]
        board.passed.add(fn)
    return board


def prompt(task: Task, level: str) -> str:
    return task_prompt(level, _board(task), task.plan.op(task.fn), task.brief)


def row(user: str, code: str, kind: str, seed: int) -> dict:
    return {"kind": kind, "seed": seed, "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user},
                                                    {"role": "assistant", "content": f"```python\n{code}\n```"}]}


def _short_case(task: Task, rule: str, ex: Example) -> Example:
    """Only what the rule talks about: a case with every column in it teaches the tester to pad."""
    words = set(re.findall(r"\w+", rule))
    op = task.plan.op(task.fn)
    main = {k: v for k, v in ex.row.items() if k in words and v is not None or k == "status" and v in words}
    links = {e.name for e in task.plan.entities}

    def keep(entity: str, values: dict) -> dict:
        ref = {f.name for f in task.plan.entity(entity).parsed() if f.type == "ref"}
        return {k: v for k, v in values.items() if (k in words or v in words) and k not in ref or (k in ref and v != 1)}

    needed = [r for r in ex.related if r.entity in words or plural(r.entity) in words]
    changed = {k: v for k, v in ex.after.items() if ex.row.get(k) != v or (k in main and ex.status >= 300)}
    returns = {k: v for k, v in ex.returns.items() if (k in words or k == "rows") and k not in links and not isinstance(v, (list, dict))}
    return Example(row=main if op.on == "one" else {}, related=[Related(entity=r.entity, values=keep(r.entity, r.values)) for r in needed],
                   input=ex.input, status=ex.status, returns=returns, after=dict(list(changed.items())[:3]))


def _far(ex: Example) -> Example:
    """A tester can't know today's date, so near dates move to years that stay past or future."""
    today = datetime.date.today()

    def move(v: object) -> object:
        if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", v):
            return v
        d = datetime.date.fromisoformat(v)
        return (d - datetime.timedelta(days=2191) if d < today else d + datetime.timedelta(days=21915) if d > today else d).isoformat()

    def each(values: dict) -> dict:
        return {k: move(v) for k, v in values.items()}

    return ex.model_copy(update={"row": each(ex.row), "input": each(ex.input), "returns": each(ex.returns), "after": each(ex.after),
                                 "related": [Related(entity=r.entity, values=each(r.values)) for r in ex.related]})


async def _shrink(box: Sandbox, task: Task, cases: list[Example]) -> list[Example]:
    """Drop every record and value that makes no difference to what the solution does. What is left passes on its own."""
    op, out = task.plan.op(task.fn), []
    try:
        async with box.app(project_files(task.plan, task.gold)) as app:
            headers, owner = await app.sign_up()

            async def passes(ex: Example) -> bool:
                try:
                    return (await run_example(app, task.plan, op, ex, headers, owner)).ok
                except BadExample:
                    return False

            for full in cases:
                ex = _far(full)
                if datetime.date.today().isoformat() in ex.model_dump_json() or not await passes(ex):
                    continue
                for i in reversed(range(len(ex.related))):
                    less = ex.model_copy(update={"related": ex.related[:i] + ex.related[i + 1:]})
                    if await passes(less):
                        ex = less
                for k in list(ex.row):
                    less = ex.model_copy(update={"row": {a: b for a, b in ex.row.items() if a != k}})
                    if k not in ex.after and k not in ex.returns and await passes(less):
                        ex = less
                if ex.status >= 300:
                    ex = ex.model_copy(update={"after": {}, "returns": {}})
                if ex not in out:
                    out.append(ex)
    except (AppBroken, Dropped):
        return []
    return out


async def build_manager(out: Path, seeds: range, slots: int = 6, check: int | None = None) -> dict[str, int]:
    """Training examples for the manager: brief to plan, and rule to test cases that the solution really passes."""
    out.parent.mkdir(parents=True, exist_ok=True)
    count = {"plan": 0, "test": 0, "unusable": 0}
    gate = asyncio.Semaphore(slots * 2)
    async with Sandbox(slots=slots) as box:
        with out.open("w") as f:
            def write(kind: str, system: str, user: str, answer: str, seed: int) -> None:
                count[kind] += 1
                f.write(json.dumps({"kind": kind, "seed": seed, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user},
                                                                             {"role": "assistant", "content": answer}]}) + "\n")

            async def one(seed: int) -> None:
                async with gate:
                    project = make_project(seed)
                    write("plan", PLAN_SHORT, plan_prompt(project.brief), plan_text(project.plan), seed)
                    if check is not None and seed - seeds.start >= check:
                        return
                    task = make(seed)
                    op, rule = task.plan.op(task.fn), rule_text(task.plan.op(task.fn), task.brief)
                    cases = await settle(box, task)
                    short = await _shrink(box, task, [_short_case(task, rule, x) for x in cases or []])
                    short = [x for x in short if sound(task.plan, op, x, rule)]
                    if not any(x.status < 300 and (x.returns or x.after) for x in short):
                        count["unusable"] += 1
                        return
                    picked = [x for x in short if x.status < 300][:2] + [x for x in short if x.status >= 300]
                    write("test", TEST_SHORT, test_prompt(task.plan, op, task.brief), cases_text(picked[:5]), seed)

            await asyncio.gather(*[one(s) for s in seeds])
    return count


async def build(out: Path, seeds: range, model: Model | None = None, tries: int = 2, slots: int = 6,
                check: int | None = None, trained: bool = False, own: bool = False) -> dict[str, int]:
    """Write the training file. `check` runs only that many rules, which is enough to collect the model's own failures as repair examples;
    the rest are written straight from the generator, which takes seconds instead of an hour.
    `trained`: the model already has an adapter, so ask it with the short instructions.
    `own`: where one of the model's own answers passes, that answer is what it learns, and the solution only fills in for rules it can't solve.
    Learning only from solutions fitted the adapters to the generator's style and cost them a third of the held-out endpoints. Teaching a
    model its own correct answers loses less of what it knew (S3FT, arXiv 2502.08130)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    count = {"write": 0, "repair": 0, "unusable": 0, "solved": 0, "attempts": 0, "own": 0}
    gate = asyncio.Semaphore(slots * 2)
    async with Sandbox(slots=slots) as box:
        with out.open("w") as f:
            async def one(seed: int) -> None:
                async with gate:
                    task = make(seed)
                    run_it = check is None or seed - seeds.start < check
                    cases = await settle(box, task) if run_it else []
                    if run_it and not cases:
                        count["unusable"] += 1
                        return
                    base = prompt(task, random.Random(seed).choice(["contract", "board"]))
                    target, op, failed, solved = task.gold[task.fn], task.plan.op(task.fn), [], []
                    for n in range(tries if model and run_it else 0):
                        r = await model.ask(SHORT_SYSTEM if trained else SYSTEM, base, seed=n, temperature=0.0 if n == 0 else 0.8)
                        count["attempts"] += 1
                        code, rep = None, Report()
                        try:
                            code = extract(op, r.text)
                            rep = await _check(box, project_files(task.plan, {**task.gold, op.fn: code}), task.plan, [(op, c) for c in cases])
                        except BadCode as e:
                            rep.broken = str(e)
                        except Dropped:
                            continue
                        if rep.ok:
                            count["solved"] += 1
                            solved.append(code)
                        else:
                            failed.append(retry_prompt(base, code, rep.facts()))
                    if own and solved:
                        target = random.Random(seed).choice(solved)
                        count["own"] += 1
                    rows = [row(base, target, "write", seed), *(row(x, target, "repair", seed) for x in failed[:2])]
                    for x in rows:
                        count[x["kind"]] += 1
                        f.write(json.dumps(x) + "\n")

            await asyncio.gather(*[one(s) for s in seeds])
    return count
