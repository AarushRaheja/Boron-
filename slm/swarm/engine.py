"""The swarm: picks up ready operations, hands each to workers, runs what they write, and keeps what works.

For every operation:
  1. one worker answers greedily; if its code passes every check, that is the end of it
     (with `together`, one call drafts all operations first, which shares the context between them. If something fails or workers have to
     agree, `drafts` - 1 more such calls are made at the same time. The best version of each operation is kept, whoever wrote it, and
     single workers only get the operations no draft solved)
  2. otherwise more workers try independently, up to `width` in total, and the best result is kept
  3. if none passes, `repairs` rounds show a worker the best code and the facts from running it
  4. if that fails too and there is a bigger model, it gets one fresh try and one repair
Checks are the given examples plus probes (probes.py): made-up situations where code may not crash or answer in the wrong shape.
With `doubt` finished code gets a second look: plain code changes one detail at a time and a worker says which version the rule means (doubt.py).
With `agree` = 2 or more, passing the checks is not enough: that many workers, each writing alone, must have code that does the same thing
on every probe. While they differ more workers are asked, up to `width`. If they still differ the largest group wins, or with `judge` a
worker is shown the one situation where the two largest groups part, what each does there, and says which one the rule means.
Operations run at the same time unless one calls another. Passing code is never overwritten.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import Counter
from dataclasses import dataclass, field

from slm.swarm.board import LEVELS, Board, rule_text
from slm.swarm.checks import Probe, Report, check, describe_case
from slm.swarm.doubt import second_reading
from slm.swarm.model import Ledger, Model, Reply
from slm.swarm.probes import COUNT, make_probes, slips
from slm.swarm.referee import Referee
from slm.swarm.sandbox import Sandbox
from slm.swarm.scaffold import project_files
from slm.swarm.spec import BackendPlan, Example, Operation
from slm.swarm.worker import (
    SHORT_SYSTEM,
    BadCode,
    extract,
    extract_all,
    instructions,
    restart_prompt,
    retry_prompt,
    task_prompt,
    whole_prompt,
)


@dataclass(frozen=True)
class SwarmConfig:
    width: int = 4  # most independent tries per operation, the first one included
    level: str = "board"  # how much workers share, see board.py
    together: bool = False  # one call drafts everything, workers then take only what failed
    drafts: int = 1  # with together: most drafts of the whole project
    adaptive: bool = True  # add workers only when the first try fails; False always runs all `width`
    repairs: int = 1  # rounds that show the failing code and what running it did
    temperature: float = 0.7
    max_tokens: int = 700
    trained: bool = False  # the workers were trained for this, so they get the short instructions
    probe: int = COUNT  # made-up situations of each kind to run code on, 0 for none
    agree: int = 1  # how many workers must write code that behaves the same before it is kept
    notes: bool = True  # workers first restate every condition of the rule as a comment
    judge: bool = False  # a worker settles what is left of a disagreement
    seed: int = 0  # repeats of an experiment use different seeds; the first try is always greedy
    solve: int = 0  # how many workers work out a case by themselves before code is changed because of it, 0 for none
    doubt: int = 0  # answers in a row that must prefer a changed line before finished code gets it, 0 to not ask, see doubt.py
    db: str = "plain"  # "accepts": the database takes price__gte=5 and order_by too, "told": and the workers know it
    restart: bool = False  # a repair starts over from the rule and one fact, without seeing the code that failed
    trust_examples: bool = True  # False when a model wrote them: a case every worker "fails" alike is dropped

    def __post_init__(self) -> None:
        if self.level not in LEVELS:
            raise ValueError(f"level must be one of {LEVELS}")
        if self.db not in ("plain", "accepts", "told"):
            raise ValueError("db must be plain, accepts or told")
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
        return (self.code is not None, not r.broken, r.passed, -r.crashes, -len(r.misses))


def _told(probed: str) -> str:
    """What code did on a probe, for reading."""
    try:
        status, body, *state = json.loads(probed)
    except ValueError:
        return probed
    if status >= 300:
        return f"refuses with status {status}"
    return f"answers {json.dumps(body)[:500]}" + (f"; stored afterwards: {json.dumps(state[0])[:700]}" if state else "")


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
    familiar: bool = False

    @property
    def files(self) -> dict[str, str]:
        return project_files(self.plan, self.code, self.familiar)

    @property
    def ok(self) -> bool:
        return all(u.ok for u in self.units.values())


REVIEW_SYSTEM = ("You review a teammate's Python function against its rule. Name the mistakes in at most three short "
                 "sentences. If it is correct, answer: looks right.")


JUDGE_SYSTEM = """Two programmers wrote code for the same rule and it behaves differently. You are given the rule, one situation and what each
version does in it. Work out from the rule what should happen in one or two short sentences, then end with a line that says A or B."""


def build_probes(plan: BackendPlan, brief: list[str], examples: dict[str, list[Example]], count: int) -> dict[str, Probe]:
    return {op.fn: Probe(op, rule, make_probes(plan, op, rule, examples.get(op.fn, []), count)) for op in plan.operations
            for rule in [rule_text(op, brief)]} if count else {}


NOTES = "\n\nBegin each function with one short comment line for every condition and every step of its rule, in order. Then write the code."


class Swarm:
    def __init__(self, worker: Model, box: Sandbox, cfg: SwarmConfig, *, bigger: Model | None = None,
                 ledger: Ledger | None = None):
        self.worker, self.box, self.cfg, self.bigger = worker, box, cfg, bigger
        self.ledger = ledger or Ledger()

    async def build(self, plan: BackendPlan, brief: list[str], examples: dict[str, list[Example]]) -> SwarmResult:
        self.board = Board(plan)
        self.brief, self.examples = brief, {k: list(v) for k, v in examples.items()}
        self.probes = build_probes(plan, brief, self.examples, self.cfg.probe)
        self.referee = Referee(self.worker, plan, brief, self.examples, self.ledger, self.cfg.solve, self.cfg.seed)
        self.drafts, self.more, head = [], None, 0
        if self.cfg.together:
            code, head = await self._draft_all(0)
            self.drafts = [code]
        # tokens generated before each operation was finished, waiting included
        self.head, self.clock = head, {o.fn: head for o in plan.operations}
        units = await asyncio.gather(*[self._unit(op) for op in plan.operations])
        return SwarmResult(plan, dict(self.board.code), {u.fn: u for u in units}, self.ledger,
                           max(self.clock.values(), default=0), list(self.board.lessons), self.cfg.db != "plain")

    async def _draft_all(self, n: int) -> tuple[dict[str, str], int]:
        """One call that writes every operation."""
        plan, cfg = self.board.plan, self.cfg
        if not plan.operations:  # the manager found no rules in the brief
            return {}, 0
        r = await self.worker.ask(SHORT_SYSTEM if cfg.trained else instructions(cfg.db), whole_prompt(plan, self.brief) + NOTES * cfg.notes, seed=cfg.seed + n,
                                  temperature=cfg.temperature if n else 0.0, max_tokens=cfg.max_tokens * len(plan.operations))
        self.ledger.add("together", "", self.worker.name, r)
        return extract_all(plan, r.text), r.tok_out

    async def _from_drafts(self, op: Operation, tried: list[Candidate]) -> None:
        """This operation's code out of the whole drafts. The later drafts are made once, when the first operation needs them."""
        cfg = self.cfg
        if op.fn in self.drafts[0]:
            tried.append(await self._run(op, self.drafts[0][op.fn], "together"))
            await self._arbitrate(op, tried)
        if cfg.drafts > 1 and (cfg.agree > 1 or not self._passing(tried)):
            self.more = self.more or asyncio.ensure_future(asyncio.gather(*[self._draft_all(n) for n in range(1, cfg.drafts)]))
            got = await self.more
            tried += await asyncio.gather(*[self._run(op, code[op.fn], "together") for code, _ in got if op.fn in code])
            self.clock[op.fn] = max(self.clock[op.fn], self.head + max(tok for _, tok in got))
            await self._arbitrate(op, tried)

    # --- one operation -------------------------------------------------------

    async def _unit(self, op: Operation) -> UnitResult:
        for u in op.uses:
            await self.board.done[u].wait()
        self.clock[op.fn] = max([self.clock[op.fn]] + [self.clock[u] for u in op.uses])
        tried: list[Candidate] = []
        code, ok = None, False
        try:
            best = await self._search(op, tried)
            if self.cfg.doubt and best.ok:
                best, waited = await second_reading(self.worker, self.ledger, op.fn, rule_text(op, self.brief), best,
                                                    lambda src: self._run(op, src, "choose"), self.cfg.doubt, self.cfg.seed)
                self.clock[op.fn] += waited
            code, ok = best.code, best.ok
            return UnitResult(op.fn, ok, code, best.stage, len(tried), best.report.facts())
        finally:
            self.board.publish(op, code, ok)  # always, or whoever is waiting for this helper would hang

    async def _search(self, op: Operation, tried: list[Candidate]) -> Candidate:
        cfg = self.cfg
        first = 1 if cfg.adaptive else cfg.width
        if self.drafts:
            await self._from_drafts(op, tried)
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
        if cfg.agree > 1 and self._passing(tried):
            return await self._settle(op, tried)
        return self._best(tried)

    async def _settle(self, op: Operation, tried: list[Candidate]) -> Candidate:
        """Ask more workers until enough of those whose code passes also behave alike."""
        cfg = self.cfg
        while True:
            groups = self._groups(tried)
            asked = sum(c.stage in ("together", "draft", "fan-out", "second") for c in tried)
            more = min(cfg.agree - len(groups[0]), cfg.width - asked)
            if more <= 0:
                break
            await self._round(op, tried, self.worker, [("second", 200 + asked + i) for i in range(more)])
        if cfg.judge and len(groups) > 1 and len(groups[0]) < cfg.agree:
            return await self._judge_between(op, groups[0][0], groups[1][0])
        return groups[0][0]

    @staticmethod
    def _groups(tried: list[Candidate]) -> list[list[Candidate]]:
        """Passing candidates that behave the same, largest group first, then in the order they came."""
        groups: dict[tuple, list[Candidate]] = {}
        for c in tried:
            if c.ok:
                groups.setdefault(c.report.behaviour(), []).append(c)
        return sorted(groups.values(), key=lambda g: -len(g))

    async def _judge_between(self, op: Operation, a: Candidate, b: Candidate) -> Candidate:
        probe = self.probes.get(op.fn)
        differ = [i for i, (x, y) in enumerate(zip(a.report.probed, b.report.probed, strict=False)) if x != y]
        if not probe or not differ:
            return a
        i = min(differ, key=lambda i: len(describe_case(op, probe.cases[i])))
        shown = f"Situation: {describe_case(op, probe.cases[i])}\n\nVersion A: {_told(a.report.probed[i])}\n\nVersion B: {_told(b.report.probed[i])}"
        r = await self._ask(self.worker, "judge", op, f"Rule: {probe.rule}\n\n{shown}", 0, 0.0, system=JUDGE_SYSTEM, max_tokens=200)
        self.clock[op.fn] += r.tok_out
        said = re.findall(r"\b([AB])\b", r.text)
        return b if said and said[-1] == "B" else a

    async def _round(self, op: Operation, tried: list[Candidate], model: Model, jobs: list[tuple[str, int]],
                     fix: Candidate | None = None) -> None:
        base = task_prompt(self.cfg.level, self.board, op, self.brief) + NOTES * self.cfg.notes
        wait = 0
        if self.cfg.level == "chat" and tried and tried[-1].code:
            best = self._best(tried)
            r = await self._ask(self.worker, "review", op, f"{base}\n\nTheir version:\n```python\n{best.code}\n```", 0, 0,
                                system=REVIEW_SYSTEM, max_tokens=160)
            wait = r.tok_out
            base = retry_prompt(base, best.code, best.report.facts() if fix else [], r.text.strip())
        elif fix:
            base = restart_prompt(base, fix.report.facts()) if self.cfg.restart else retry_prompt(base, fix.code, fix.report.facts())

        async def one(stage: str, seed: int) -> tuple[Candidate, int]:
            temp = 0.0 if seed == 0 else self.cfg.temperature
            r = await self._ask(model, stage, op, base, seed + self.cfg.seed, temp)
            return await self._judge(op, r, stage), r.tok_out

        got = await asyncio.gather(*[one(s, i) for s, i in jobs])
        self.clock[op.fn] += wait + max(t for _, t in got)
        tried += [c for c, _ in got]
        await self._arbitrate(op, tried)
        if not self.cfg.trust_examples:
            await self._drop_disputed(op, tried)

    async def _ask(self, model: Model, role: str, op: Operation, prompt: str, seed: int, temp: float, *,
                   system: str = "", max_tokens: int | None = None) -> Reply:
        system = system or (SHORT_SYSTEM if self.cfg.trained and model is self.worker else instructions(self.cfg.db))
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
        files = project_files(self.board.plan, {**self.board.code, op.fn: code}, self.cfg.db != "plain")
        rep = await check(self.box, files, self.board.plan, cases, [self.probes[op.fn]] if op.fn in self.probes else None)
        if self.cfg.probe and not rep.broken:
            rep.misses += slips(self.board.plan, op, rule_text(op, self.brief), code)
        if stage != "choose":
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

    async def _arbitrate(self, op: Operation, tried: list[Candidate]) -> None:
        """Before code is changed because of a case, the case itself is checked."""
        if self.cfg.solve and tried and not self._passing(tried):
            self.clock[op.fn] += await self.referee.settle(op, self._best(tried).report, [c.report for c in tried])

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
