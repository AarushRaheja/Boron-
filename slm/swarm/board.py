"""What workers share, and how much of it each one reads.

There is no chat between workers unless the `chat` level is chosen. They communicate by leaving things on the board:
finished code that passed its checks, and the errors that running code produced. Four levels:

  none      only its own rule and its own entity's table
  contract  every table, plus the signature and rule of each helper it may call
  board     contract, plus the finished code of those helpers and errors other workers already hit
  chat      board, plus every other worker's current code and a review of its draft written by a peer
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field

from slm.swarm.spec import BackendPlan, Operation

LEVELS = ("none", "contract", "board", "chat")
MAX_LESSONS = 4


@dataclass
class Board:
    plan: BackendPlan
    code: dict[str, str] = field(default_factory=dict)  # best code so far, by function
    passed: set[str] = field(default_factory=set)
    lessons: list[str] = field(default_factory=list)
    done: dict[str, asyncio.Event] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.done = {op.fn: asyncio.Event() for op in self.plan.operations}

    def publish(self, op: Operation, code: str | None, ok: bool) -> None:
        """One writer per function, so nothing here can conflict."""
        if code:
            self.code[op.fn] = code
        if ok:
            self.passed.add(op.fn)
        self.done[op.fn].set()

    def learn(self, facts: list[str]) -> None:
        """Keep crashes, which teach something about the runtime. A wrong answer only concerns its own rule."""
        for f in facts:
            m = re.search(r"crashed with (.+)", f)
            if m and m.group(1) not in self.lessons:
                self.lessons.append(m.group(1)[:200])


def table_line(plan: BackendPlan, name: str) -> str:
    e = plan.entity(name)
    return f"{e.table}: id, " + ", ".join(f.describe() for f in e.parsed())


def links(plan: BackendPlan, name: str) -> list[tuple[str, str]]:
    """Tables that point at this entity, and the column they do it with."""
    return [(e.table, f.name) for e in plan.entities for f in e.parsed() if f.ref == name]


def shared_context(level: str, plan: BackendPlan) -> str:
    """The part of the prompt that is the same for every worker on a project, so servers can reuse it."""
    if level == "none":
        return ""
    return "Tables:\n" + "\n".join(table_line(plan, e.name) for e in plan.entities) + "\n\n"


def unit_context(level: str, board: Board, op: Operation, brief: list[str]) -> str:
    plan = board.plan
    parts = []
    if level == "none":
        near = [op.entity] + [f.ref for f in plan.entity(op.entity).parsed() if f.ref]
        parts.append("Tables:\n" + "\n".join(table_line(plan, n) for n in dict.fromkeys(near)))
        return "\n\n".join(parts)
    if op.uses:
        lines = ["You can call these, they are already imported:"]
        for u in op.uses:
            h = plan.op(u)
            lines.append(f"{h.signature()[10:]}  # await it. {rule_text(h, brief)}")
            if level in ("board", "chat") and u in board.passed:
                lines.append(board.code[u])
        parts.append("\n".join(lines))
    if level in ("board", "chat") and board.lessons:
        parts.append("Errors other workers hit here, avoid them:\n" + "\n".join(f"- {x}" for x in board.lessons[-MAX_LESSONS:]))
    if level == "chat":
        peers = [c for fn, c in board.code.items() if fn != op.fn and fn not in op.uses]
        if peers:
            parts.append("Your teammates' code so far:\n" + "\n\n".join(peers))
    return "\n\n".join(parts)


def rule_text(op: Operation, brief: list[str]) -> str:
    """The customer's own words for this operation, looked up by line number."""
    return " ".join(brief[i - 1] for i in op.lines if 1 <= i <= len(brief))
