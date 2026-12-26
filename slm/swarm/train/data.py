"""Turns practice rules into training examples, in exactly the prompts the swarm uses.

  write   the rule, answered by the solution. Only rules whose solution ran cleanly on every situation are kept.
  repair  the rule plus a real failed attempt of the model being trained and what running it showed, answered by the solution.
"""

from __future__ import annotations

import asyncio
import json
import random
from pathlib import Path

from slm.swarm.board import Board
from slm.swarm.checks import BadExample, Dropped, Report, _check, call
from slm.swarm.model import Model
from slm.swarm.sandbox import AppBroken, Sandbox
from slm.swarm.scaffold import project_files, q
from slm.swarm.spec import Example
from slm.swarm.train.tasks import Task, make
from slm.swarm.worker import SYSTEM, BadCode, extract, retry_prompt, task_prompt


async def settle(box: Sandbox, task: Task) -> list[Example] | None:
    """Run the solution on every situation and write down what it did: at most two cases per kind of answer.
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
                if seen.get(status, 0) >= (3 if status < 300 else 1):
                    continue
                seen[status] = seen.get(status, 0) + 1
                after = {}
                if op.on == "one":
                    row = await app.admin.fetchrow(f"SELECT * FROM {q(task.plan.entity(op.entity).table)} WHERE id = 1")
                    after = {f.name: _plain(row[f.name]) for f in task.plan.entity(op.entity).parsed()}
                returns = {k: v for k, v in body.items() if k not in ("id", "created_at")} if status < 300 and isinstance(body, dict) else {}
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


async def build(out: Path, seeds: range, model: Model | None = None, tries: int = 2, slots: int = 6) -> dict[str, int]:
    """Write the training file. With a model, its own failures on these rules become repair examples."""
    out.parent.mkdir(parents=True, exist_ok=True)
    count = {"write": 0, "repair": 0, "unusable": 0, "solved": 0, "attempts": 0}
    gate = asyncio.Semaphore(slots * 2)
    async with Sandbox(slots=slots) as box:
        with out.open("w") as f:
            async def one(seed: int) -> None:
                async with gate:
                    task = make(seed)
                    cases = await settle(box, task)
                    if not cases:
                        count["unusable"] += 1
                        return
                    base = prompt(task, random.Random(seed).choice(["contract", "board"]))
                    rows, gold, op = [row(base, task.gold[task.fn], "write", seed)], task.gold[task.fn], task.plan.op(task.fn)
                    for n in range(tries if model else 0):
                        r = await model.ask(SYSTEM, base, seed=n, temperature=0.0 if n == 0 else 0.8)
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
                        else:
                            rows.append(row(retry_prompt(base, code, rep.facts()), gold, "repair", seed))
                    for x in rows:
                        count[x["kind"]] += 1
                        f.write(json.dumps(x) + "\n")

            await asyncio.gather(*[one(s) for s in seeds])
    return count
