"""The swarm: picks up ready operations, hands each to workers, runs what they write, and keeps what works.

For every operation:
  1. one worker answers greedily; if its code passes every check, that is the end of it
     (with `together`, a single call drafts all operations first, which shares the context between them)
  2. otherwise more workers try independently, up to `width` in total, and the best result is kept
  3. if none passes, `repairs` rounds show a worker the best code and the facts from running it
  4. if that fails too and there is a bigger model, it gets one fresh try and one repair
Operations run at the same time unless one calls another. Passing code is never overwritten.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import dataclass, field

from slm.swarm.board import LEVELS, Board
from slm.swarm.checks import Report, check
from slm.swarm.model import Ledger, Model, Reply
from slm.swarm.sandbox import Sandbox
from slm.swarm.scaffold import project_files
from slm.swarm.spec import BackendPlan, Example, Operation
from slm.swarm.worker import (
    SHORT_SYSTEM,
    SYSTEM,
    BadCode,
    extract,
    extract_all,
    retry_prompt,
    task_prompt,
    whole_prompt,
)


@dataclass(frozen=True)
class SwarmConfig:
    width: int = 4  # most independent tries per operation, the first one included
    level: str = "board"  # how much workers share, see board.py
    together: bool = False  # one call drafts everything, workers then take only what failed
    adaptive: bool = True  # add workers only when the first try fails; False always runs all `width`
    repairs: int = 1  # rounds that show the failing code and what running it did
    temperature: float = 0.7
    max_tokens: int = 700
    trained: bool = False  # the workers were trained for this, so they get the short instructions
    seed: int = 0  # repeats of an experiment use different seeds; the first try is always greedy
    trust_examples: bool = True  # False when a model wrote them: a case every worker "fails" alike is dropped

    def __post_init__(self) -> None:
        if self.level not in LEVELS:
            raise ValueError(f"level must be one of {LEVELS}")
        if self.width < 1:
            raise ValueError("width must be at least 1")


@dataclass
class Candidate:
    code: str | None
    report: Report
    stage: str

    @property
    def ok(self) -> bool:
        return self.code is not None and self.report.ok

    def score(self) -> tuple:
        r = self.report
        return (self.code is not None, not r.broken, r.passed, -r.crashes)


@dataclass
class UnitResult:
    fn: str
    ok: bool  # passed the checks the swarm can see
    code: str | None
    stage: str  # which step produced the kept code
    tries: int
    facts: list[str] = field(default_factory=list)


@dataclass
class SwarmResult:
    plan: BackendPlan
    code: dict[str, str]
    units: dict[str, UnitResult]
    ledger: Ledger
    critical_tokens: int  # output tokens on the longest chain of calls that had to wait for each other
    lessons: list[str]

    @property
    def files(self) -> dict[str, str]:
        return project_files(self.plan, self.code)

    @property
    def ok(self) -> bool:
        return all(u.ok for u in self.units.values())


REVIEW_SYSTEM = ("You review a teammate's Python function against its rule. Name the mistakes in at most three short "
                 "sentences. If it is correct, answer: looks right.")


class Swarm:
    def __init__(self, worker: Model, box: Sandbox, cfg: SwarmConfig, *, bigger: Model | None = None,
                 ledger: Ledger | None = None):
        self.worker, self.box, self.cfg, self.bigger = worker, box, cfg, bigger
        self.ledger = ledger or Ledger()

    async def build(self, plan: BackendPlan, brief: list[str], examples: dict[str, list[Example]]) -> SwarmResult:
        self.board = Board(plan)
        self.brief, self.examples = brief, {k: list(v) for k, v in examples.items()}
        self.drafts, head = {}, 0
        if self.cfg.together:
            r = await self.worker.ask(SYSTEM, whole_prompt(plan, brief), seed=self.cfg.seed, max_tokens=self.cfg.max_tokens * len(plan.operations))
            self.ledger.add("together", "", self.worker.name, r)
            self.drafts, head = extract_all(plan, r.text), r.tok_out
        # tokens generated before each operation was finished, waiting included
        self.clock = {o.fn: head for o in plan.operations}
        units = await asyncio.gather(*[self._unit(op) for op in plan.operations])
        return SwarmResult(plan, dict(self.board.code), {u.fn: u for u in units}, self.ledger,
                           max(self.clock.values(), default=0), list(self.board.lessons))

    # --- one operation -------------------------------------------------------

    async def _unit(self, op: Operation) -> UnitResult:
        for u in op.uses:
            await self.board.done[u].wait()
        self.clock[op.fn] = max([self.clock[op.fn]] + [self.clock[u] for u in op.uses])
        tried: list[Candidate] = []
        code, ok = None, False
        try:
            best = await self._search(op, tried)
            code, ok = best.code, best.ok
            return UnitResult(op.fn, ok, code, best.stage, len(tried), best.report.facts())
        finally:
            self.board.publish(op, code, ok)  # always, or whoever is waiting for this helper would hang

    async def _search(self, op: Operation, tried: list[Candidate]) -> Candidate:
        cfg = self.cfg
        first = 1 if cfg.adaptive else cfg.width
        if op.fn in self.drafts:
            tried.append(await self._run(op, self.drafts[op.fn], "together"))
        if not self._passing(tried):
            await self._round(op, tried, self.worker, [("draft", i) for i in range(first)])
        if not self._passing(tried) and cfg.width > first:
            await self._round(op, tried, self.worker, [("fan-out", i) for i in range(first, cfg.width)])
        for n in range(cfg.repairs):
            if self._passing(tried):
                break
            await self._round(op, tried, self.worker, [("repair", 100 + n)], fix=self._best(tried))
        if self.bigger and not self._passing(tried):
            await self._round(op, tried, self.bigger, [("escalate", 0)])
            if not self._passing(tried):
                await self._round(op, tried, self.bigger, [("escalate-repair", 0)], fix=self._best(tried))
        return self._best(tried)

    async def _round(self, op: Operation, tried: list[Candidate], model: Model, jobs: list[tuple[str, int]],
                     fix: Candidate | None = None) -> None:
        base = task_prompt(self.cfg.level, self.board, op, self.brief)
        wait = 0
        if self.cfg.level == "chat" and tried and tried[-1].code:
            best = self._best(tried)
            r = await self._ask(self.worker, "review", op, f"{base}\n\nTheir version:\n```python\n{best.code}\n```", 0, 0,
                                system=REVIEW_SYSTEM, max_tokens=160)
            wait = r.tok_out
            base = retry_prompt(base, best.code, best.report.facts() if fix else [], r.text.strip())
        elif fix:
            base = retry_prompt(base, fix.code, fix.report.facts())

        async def one(stage: str, seed: int) -> tuple[Candidate, int]:
            temp = 0.0 if seed == 0 else self.cfg.temperature
            r = await self._ask(model, stage, op, base, seed + self.cfg.seed, temp)
            return await self._judge(op, r, stage), r.tok_out

        got = await asyncio.gather(*[one(s, i) for s, i in jobs])
        self.clock[op.fn] += wait + max(t for _, t in got)
        tried += [c for c, _ in got]
        if not self.cfg.trust_examples:
            await self._drop_disputed(op, tried)

    async def _ask(self, model: Model, role: str, op: Operation, prompt: str, seed: int, temp: float, *,
                   system: str = "", max_tokens: int | None = None) -> Reply:
        system = system or (SHORT_SYSTEM if self.cfg.trained and model is self.worker else SYSTEM)
        r = await model.ask(system, prompt, seed=seed, temperature=temp, max_tokens=max_tokens or self.cfg.max_tokens)
        self.ledger.add(role, op.fn, model.name, r)
        return r

    async def _judge(self, op: Operation, r: Reply, stage: str) -> Candidate:
        try:
            code = extract(op, r.text)
        except BadCode as e:
            why = "the answer was cut off, write a shorter function" if r.truncated else str(e)
            return Candidate(None, Report(broken=why), stage)
        return await self._run(op, code, stage)

    async def _run(self, op: Operation, code: str, stage: str) -> Candidate:
        cases = [(op, ex) for ex in self.examples.get(op.fn, [])]
        files = project_files(self.board.plan, {**self.board.code, op.fn: code})
        rep = await check(self.box, files, self.board.plan, cases)
        self.board.learn(rep.facts())
        return Candidate(code, rep, stage)

    # --- choosing ------------------------------------------------------------

    @staticmethod
    def _passing(tried: list[Candidate]) -> bool:
        return any(c.ok for c in tried)

    @staticmethod
    def _best(tried: list[Candidate]) -> Candidate:
        """Most checks passed. Ties go to the behaviour most workers agree on, then to the earliest try."""
        votes = Counter(c.report.behaviour() for c in tried if c.code)
        return max(tried, key=lambda c: (*c.score(), votes[c.report.behaviour()], -tried.index(c)))

    async def _drop_disputed(self, op: Operation, tried: list[Candidate]) -> None:
        """A model-written case is dropped when at least three working candidates all miss it and most of them give the
        same answer: several independent readings of the rule outvote one test."""
        cases = self.examples.get(op.fn, [])
        live = [c for c in tried if c.code and not c.report.broken and len(c.report.outcomes) == len(cases)]
        if len(live) < 3:
            return
        bad = set()
        for i in range(len(cases)):
            got = [c.report.outcomes[i] for c in live]
            if any(o.ok or o.crashed for o in got):
                continue
            if Counter(o.got for o in got).most_common(1)[0][1] * 3 >= len(got) * 2:
                bad.add(i)
        if bad:
            self.examples[op.fn] = [x for i, x in enumerate(cases) if i not in bad]
            for c in live:
                c.report.outcomes = [o for i, o in enumerate(c.report.outcomes) if i not in bad]
