"""One complete run: from the brief to the finished app, through ten stages that can be swapped one by one.

    python -m slm.swarm.bench.pipeline SYSTEM out.jsonl --models models.json [--set stage=option ...] [--briefs fresh] [--seed 0] [--only app,app]

SYSTEM is one of SYSTEMS below. models.json names who plays which part and where it is served:
    {"serve": {"gptoss": {"url": "http://localhost:8002", "start": "optional shell command"}, ...}, "roles": {"lead": "gptoss", "second": "qwen9", "teacher": "qwen27"}}
Roles that are missing fall back to the lead. `action`, `list` and `amount` are the specialists, so a trained add-on goes in by naming it there. With a start
command only one model is in memory at a time: all apps go through a stage together, and the next model is loaded for the next stage.

Nothing before the final score sees the hidden tests or the reference plan. Two things stand in for the person who orders the app, both best cases: the exact
version of a brief in everyday words answers the interview, and our reference code answers "what should happen here?". Every answer is counted.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import signal
import subprocess
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from slm.swarm.bench.core import Brief, grade
from slm.swarm.bench.examples import SETS, check as confirm, write
from slm.swarm.bench.new import NEW
from slm.swarm.bench.questions import ask as ask_person
from slm.swarm.bench.twin import SITUATIONS, behave, judge_cases
from slm.swarm.board import rule_text
from slm.swarm.checks import Probe, check, describe_case
from slm.swarm.engine import build_probes
from slm.swarm.manager import PlanFailed, make_plan, missed_routes, numbered
from slm.swarm.model import Ledger, Model, ModelUnavailable
from slm.swarm.probes import make_probes, slips
from slm.swarm.sandbox import Sandbox
from slm.swarm.scaffold import project_files
from slm.swarm.spec import BackendPlan, Operation
from slm.swarm.worker import extract_all, instructions, whole_prompt

STAGES = {
    "understand": ("written", "interview"),
    "plan": ("reader", "swarm"),  # `swarm`: planners with different eyes write steps, read each other, and the lead merges them
    "split": ("one", "specialists"),
    "code": ("lead", "several", "second", "teacher"),  # who writes a version of the app besides the lead
    "blocks": ("free", "verified"),
    "check": ("free", "own", "teacher"),  # who writes worked examples
    "settle": ("lead", "judge", "ask", "judge+ask"),
    "fix": ("none", "clean", "manager", "evolve"),
    "ship": ("all", "proven"),
}
SYSTEMS = {
    "alone": {},
    "lean": {"check": "own", "fix": "clean", "ship": "proven"},
    "small": {"understand": "interview", "plan": "swarm", "split": "specialists", "code": "second", "blocks": "verified", "check": "own", "settle": "ask", "fix": "clean", "ship": "proven"},
    "team": {"understand": "interview", "plan": "swarm", "split": "specialists", "code": "second", "blocks": "verified", "check": "own", "settle": "judge+ask", "fix": "clean", "ship": "proven"},
    "team27": {"understand": "interview", "plan": "swarm", "split": "specialists", "code": "teacher", "blocks": "verified", "check": "teacher", "settle": "judge+ask", "fix": "manager",
               "ship": "proven"},
    "evolving": {"code": "several", "check": "own", "settle": "judge", "fix": "evolve", "ship": "proven"},
}
PLANNERS = {
    "order": "You are the planner for checks and errors: which check comes first, which error number each one gives, and whether a limit includes its edge.",
    "rows": "You are the planner for rows: which rows count and which don't, every sort key with its direction, what breaks a tie, and what an empty list gives.",
    "values": "You are the planner for values: every amount, date and total, when to round, and every field that must be stored or returned, with its value after the change.",
}
SPECIALISTS = {
    "action": "\n\nYou are the team's specialist for actions that change data. Do every check in the rule's order before the first write, then write every change the rule names.",
    "list": "\n\nYou are the team's specialist for lists and reports. Decide first which rows count, then build the answer, then sort by every key the rule names.",
    "amount": "\n\nYou are the team's specialist for calculations with money, amounts and dates. Work in the order the rule gives and round only where it says so.",
}
# Patterns that were each run against real tables (tests/swarm/test_systems.py). They are shapes to copy, not code that is imported.
BLOCKS = """Proven patterns, use one where it fits:
- days between two dates: (later - earlier).days          a date some days later: day + datetime.timedelta(days=n)
- two periods overlap when both ends are included: a_start <= b_end and b_start <= a_end
- sort by a number, highest first, then by name: sorted(rows, key=lambda r: (-r["n"], r["name"]))
- latest of some rows, or None: max(rows, key=lambda r: (r["day"], r["id"]), default=None)
- one entry per row of a table, also without any matches: loop over that table first, and start every total at 0
- round a division up: -(-a // b)          share in whole numbers, rounded down: a * p // 100
- return a row after changing it: return await db.update("tables", row["id"], column=value)"""
PLAN_ASK = """You plan the code of a small backend with your team. For every rule below write at most 8 short numbered steps, in the order the code must do them. Plain words, \
no code. Say what a hurried reader would miss. Sign-in, the types and limits of the inputs, and finding the row in the URL are already done before the function starts, so \
never write a step for them. Name only the errors that the rule names. Start each rule with a line `## function_name`."""


@dataclass
class State:
    brief: Brief
    seed: int
    lines: list[str]
    ledger: Ledger = field(default_factory=Ledger)
    plan: BackendPlan | None = None
    steps: dict[str, list[str]] = field(default_factory=dict)
    versions: dict[str, list[tuple[str, str]]] = field(default_factory=dict)  # by function: who wrote it, and the code
    cases: dict[str, list[dict]] = field(default_factory=dict)
    code: dict[str, str] = field(default_factory=dict)
    how: dict[str, str] = field(default_factory=dict)
    first: dict[str, str] = field(default_factory=dict)
    held: list[str] = field(default_factory=list)
    count: Counter = field(default_factory=Counter)
    failed: str = ""

    def small(self, ops: list[Operation]) -> BackendPlan:
        return self.plan.model_copy(update={"operations": ops})


class Crew:
    """Who plays which part. Loads a model only when its turn comes, if the file says how to start it."""

    def __init__(self, conf: dict, parallel: int):
        self.serve, self.roles, self.now, self.proc, self.swaps, self.swap_s = conf["serve"], conf["roles"], None, None, 0, 0.0
        self.models = {n: Model(s.get("name", n), s["url"], parallel=parallel) for n, s in self.serve.items()}
        for n, s in self.serve.items():
            if s.get("sampling"):
                self.models[n] = self.models[n].thinking(0, **s["sampling"])

    def name(self, role: str) -> str:
        return self.roles.get(role) or self.roles["lead"]

    async def get(self, role: str) -> Model:
        name = self.name(role)
        start, group = self.serve[name].get("start"), self.serve[name].get("group", name)
        if start and self.now != group:
            self.stop()
            t0 = time.time()
            self.proc = subprocess.Popen(start, shell=True, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: ASYNC220
            async with httpx.AsyncClient(timeout=5) as c:
                while True:
                    try:
                        if (await c.get(f"{self.serve[name]['url']}/v1/models")).status_code == 200 and (await c.get(f"{self.serve[name]['url']}/health")).status_code in (200, 404):
                            break
                    except httpx.HTTPError:
                        pass
                    if self.proc.poll() is not None:
                        raise RuntimeError(f"{name} stopped while it was starting")
                    await asyncio.sleep(1)
            self.now, self.swaps, self.swap_s = group, self.swaps + 1, self.swap_s + time.time() - t0
        return self.models[name]

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            os.killpg(self.proc.pid, signal.SIGTERM)
            self.proc.wait()
        self.now = None


def label(op: Operation, rule: str) -> str:
    if op.kind == "query":
        return "list"
    return "amount" if op.kind == "helper" or len(re.findall(r"\b(?:cost|price|fee|total|percent|%|round\w*|cents|days|times|per)\b", rule)) >= 2 else "action"


class Run:
    def __init__(self, opts: dict, crew: Crew, box: Sandbox, states: list[State], parallel: int):
        self.o, self.crew, self.box, self.states, self.gate = opts, crew, box, states, asyncio.Semaphore(parallel)

    async def each(self, step) -> None:
        async def one(s: State) -> None:
            async with self.gate:
                if not s.failed:
                    try:
                        await step(s)
                    except ModelUnavailable as e:  # the server's fault, so the app is left out of the score instead of counted as wrong
                        s.failed = f"no server: {str(e)[:200]}"

        await asyncio.gather(*[one(s) for s in self.states])

    async def ask(self, s: State, model: Model, role: str, unit: str, system: str, prompt: str, seed: int = 0, temp: float = 0.0, tokens: int = 2500) -> str:
        r = await model.ask(system, prompt, seed=s.seed + seed, temperature=temp, max_tokens=tokens)
        s.ledger.add(role, unit, model.name, r)
        return r.text

    # --- 1 and 2: understand and plan

    async def understand(self) -> None:
        lead, asked = await self.crew.get("interviewer"), {}

        async def questions(s: State) -> None:
            text = await self.ask(s, lead, "interview", "", "You take orders for small backends. You ask only what the brief leaves open and what would change the code.",
                                  f"Brief:\n{numbered(s.brief.lines())}\n\nWhich points could two careful programmers read differently? Ask at most 4 short questions, the most important first, "
                                  "each on its own line as `LINE NUMBER: question`. If nothing is open, write NONE.", tokens=1500)
            asked[s.brief.id] = [(int(n), q.strip()) for n, q in re.findall(r"^\W*(?:LINE )?(\d+)\W+(.+\?)", text, re.MULTILINE | re.IGNORECASE) if 1 <= int(n) <= len(s.lines)][:4]

        await self.each(questions)
        person, exact = await self.crew.get("person"), {b.id: b for b in [*NEW, *SETS["sealed"]]}

        async def answers(s: State) -> None:
            known = exact.get(s.brief.id.removesuffix("_said"), s.brief).lines()
            for n, q in asked.get(s.brief.id, []):
                s.count["interview questions"] += 1
                text = await self.ask(s, person, "person", "", "You ordered this backend and know exactly what you want. It is written below. Answer in one short sentence, only with what is written "
                                      "there. If it isn't written there, answer exactly: NOT DECIDED.", f"{numbered(known)}\n\nQuestion about line {n}: {q}", tokens=600)
                if "NOT DECIDED" not in text.upper() and text.strip():
                    s.count["interview answers"] += 1
                    s.lines[n - 1] += f" (Asked: {q} Answer: {text.strip().splitlines()[-1][:300]})"

        await self.each(answers)
        for s in self.states:  # the person's own time costs no tokens, only their stand-in does
            s.ledger.calls = [c for c in s.ledger.calls if c.role != "person"]

    async def plan(self) -> None:
        planners = ["planner", "teacher"] if self.o["plan"] == "swarm" and self.crew.name("teacher") != self.crew.name("planner") else ["planner"]
        drafts: dict[str, list[BackendPlan]] = {}
        for role in planners:
            model = await self.crew.get(role)

            async def draft(s: State, model: Model = model) -> None:
                if any(not missed_routes(p, s.brief.lines()) for p in drafts.get(s.brief.id, [])):
                    return  # the first plan covers every route, a second one would only cost tokens
                try:
                    drafts.setdefault(s.brief.id, []).append(await make_plan(model, s.brief.lines(), s.ledger, read=True))
                except PlanFailed as e:
                    s.count["plans that failed"] += 1
                    s.how["plan"] = str(e)

            await self.each(draft)
        for s in self.states:
            some = drafts.get(s.brief.id, [])
            if some:
                s.plan = min(some, key=lambda p: len(missed_routes(p, s.brief.lines())))
            else:
                s.failed = f"no plan: {s.how.get('plan')}"
        if self.o["plan"] == "swarm":
            await self.planning_swarm()

    async def planning_swarm(self) -> None:
        said: dict[str, dict[str, str]] = {s.brief.id: {} for s in self.states}

        def base(s: State) -> str:
            return f"{PLAN_ASK}\n\n{whole_prompt(s.plan, s.lines).replace('Write every function below, one after the other, in one code block.', 'The rules:')}"

        for turn in ("write", "talk"):
            heard = {k: dict(v) for k, v in said.items()}
            for who, eyes in PLANNERS.items():
                model = await self.crew.get(f"planner_{who}")

                async def speak(s: State, who: str = who, eyes: str = eyes, model: Model = model, turn: str = turn, heard: dict = heard) -> None:
                    if not s.plan.operations:
                        return
                    others = "\n\n".join(f"The {n} planner wrote:\n{t}" for n, t in heard[s.brief.id].items() if n != who)
                    prompt = base(s) if turn == "write" else (f"{base(s)}\n\nYour own steps:\n{heard[s.brief.id].get(who, '')}\n\n{others}\n\nTell your team only where a step above goes against the rule's own words "
                                                              "or misses something in it: `function_name: what is wrong and what the rule says`. If nothing is wrong, write AGREED.")
                    text = await self.ask(s, model, "plan swarm", who, eyes, prompt, tokens=600 * len(s.plan.operations) + 1500)
                    said[s.brief.id][who] = text if turn == "write" else f"{heard[s.brief.id].get(who, '')}\nRemarks on the others:\n{text}"

                await self.each(speak)
        lead = await self.crew.get("teacher")

        async def merge(s: State) -> None:
            if not s.plan.operations:
                return
            text = await self.ask(s, lead, "plan swarm", "merge", "You lead the planners. You settle every disagreement by the rule's own words.",
                                  f"{base(s)}\n\n" + "\n\n".join(f"The {n} planner wrote:\n{t}" for n, t in said[s.brief.id].items()) + "\n\nWrite the final steps for every rule.",
                                  tokens=600 * len(s.plan.operations) + 1500)
            for fn, part in re.findall(r"^#+\s*`?(\w+)`?.*?\n(.*?)(?=^#+\s|\Z)", text, re.MULTILINE | re.DOTALL):
                if fn in {o.fn for o in s.plan.operations}:
                    s.steps[fn] = [re.sub(r"^\s*\d+[.)]\s*", "", x).strip() for x in part.splitlines() if re.match(r"\s*\d+[.)]\s", x)][:10]
            s.count["rules with agreed steps"] += sum(map(bool, s.steps.values()))

        await self.each(merge)

    # --- 3 and 4: split and code

    def told(self, part: str = "") -> str:
        return instructions("told") + (f"\n\n{BLOCKS}" if self.o["blocks"] == "verified" else "") + SPECIALISTS.get(part, "")

    async def code(self) -> None:
        writers = [("lead", 0, 0.0)] + {"lead": [], "several": [("lead", 1, 0.8), ("lead", 2, 0.8)], "second": [("second", 0, 0.0)], "teacher": [("teacher", 0, 0.0)]}[self.o["code"]]
        for role, n, temp in writers:
            parts = list(SPECIALISTS) if self.o["split"] == "specialists" else [""]
            for part in parts:
                model = await self.crew.get(part if part and role == "lead" else role)

                async def draft(s: State, role: str = role, n: int = n, temp: float = temp, part: str = part, model: Model = model) -> None:
                    ops = [o for o in s.plan.operations if not part or label(o, rule_text(o, s.lines)) == part]
                    if not ops:
                        return
                    more = [f"{o.signature()[10:]}  # already written, await it. {rule_text(o, s.lines)}" for o in s.plan.operations if o.kind == "helper" and o not in ops]
                    prompt = whole_prompt(s.small(ops), s.lines, s.steps) + ("\n\nYou can call:\n" + "\n".join(more) if more else "")
                    text = await self.ask(s, model, "code", part, self.told(part), prompt, seed=n, temp=temp, tokens=1500 * len(ops) + 500)
                    got = extract_all(s.small(ops), text)
                    for o in ops:
                        if o.fn in got:
                            s.versions.setdefault(o.fn, []).append((f"{role} {n}" if n else role, got[o.fn]))

                await self.each(draft)
        for s in self.states:
            s.code = {fn: some[0][1] for fn, some in s.versions.items()}
            s.first = dict(s.code)

    # --- 5: check

    async def examples(self) -> None:
        if self.o["check"] == "free":
            return
        model = await self.crew.get("teacher" if self.o["check"] == "teacher" else "tester")

        async def one(s: State) -> None:
            async def some(op: Operation) -> None:
                for seed in range(2):
                    got = await write(model, s.brief.id, s.plan, s.lines, op, 3, s.ledger, seed)
                    if got:
                        break
                s.cases[op.fn] = got

            await asyncio.gather(*[some(o) for o in s.plan.operations])
            s.count["examples"] += sum(map(len, s.cases.values()))

        await self.each(one)
        solver = await self.crew.get("solver")

        async def doubt(s: State) -> None:
            """An example that some version fails must be confirmed by a fresh working, or it goes."""
            for fn, cases in s.cases.items():
                bad: set[int] = set()
                for src in dict.fromkeys(src for _, src in s.versions.get(fn, [])):
                    got = (await judge_cases(self.box, s.plan, project_files(s.plan, s.code | {fn: src}, True), {fn: cases}))[fn]
                    bad |= {i for i, ok in enumerate(got) if ok is False}
                votes = await asyncio.gather(*[confirm(solver, s.plan, s.lines, s.plan.op(fn), cases[i], s.ledger) for i in sorted(bad)])
                gone = {i for i, n in zip(sorted(bad), votes, strict=True) if n == 0}
                s.count["examples dropped"] += len(gone)
                s.cases[fn] = [c for i, c in enumerate(cases) if i not in gone]

        await self.each(doubt)

    async def score(self, s: State, fn: str, src: str) -> tuple[tuple[int, int], list[str]]:
        """Examples it gets right, then how little the free checks find. Also what went wrong, for the next writer."""
        op, files, facts = s.plan.op(fn), project_files(s.plan, s.code | {fn: src}, True), {}
        cases = s.cases.get(fn, [])
        got = (await judge_cases(self.box, s.plan, files, {fn: cases}, facts))[fn] if cases else []
        probe = build_probes(s.plan, s.lines, {}, 12).get(fn)
        rep = await check(self.box, files, s.plan, [], [probe] if probe else [])
        free = [rep.broken] if rep.broken else [*rep.facts(), *slips(s.plan, op, rule_text(op, s.lines), src)]
        return (sum(x is not False for x in got) if got or not cases else -1, -len(free)), facts.get(fn, []) + free

    def done(self, s: State, fn: str, score: tuple[int, int]) -> bool:
        return score[0] >= len(s.cases.get(fn, [])) and score[1] == 0

    # --- 6: settle between versions

    async def settle(self) -> None:
        differ: dict[tuple[str, str], tuple[str, str, str]] = {}

        async def pick(s: State) -> None:
            for fn, some in s.versions.items():
                scored = [((await self.score(s, fn, src))[0], -i, who, src) for i, (who, src) in enumerate(some)]
                best = max(scored)
                s.code[fn], s.how[fn] = best[3], best[2]
                rivals = [x for x in scored if x[0] == best[0] and x[3] != best[3]]
                if rivals and self.o["settle"] != "lead":
                    op, rule = s.plan.op(fn), rule_text(s.plan.op(fn), s.lines)
                    probe = Probe(op, rule, make_probes(s.plan, op, rule, [], SITUATIONS))
                    mine = (await behave(self.box, s.plan, project_files(s.plan, s.code, True), [probe]))[fn]
                    for r in rivals:
                        theirs = (await behave(self.box, s.plan, project_files(s.plan, s.code | {fn: r[3]}, True), [probe]))[fn]
                        at = [i for i, (a, b) in enumerate(zip(mine, theirs, strict=False)) if a != b]
                        if at:
                            i = min(at, key=lambda i: len(describe_case(op, probe.cases[i])))
                            s.count["rules where versions differ"] += 1
                            differ[(s.brief.id, fn)] = (r[3], r[2], f"Situation: {describe_case(op, probe.cases[i])}\nA gives: {mine[i]}\nB gives: {theirs[i]}")
                            break

        await self.each(pick)
        if self.o["settle"].startswith("judge"):
            judge = await self.crew.get("judge")

            async def decide(s: State) -> None:
                for (app, fn), (src, who, shown) in list(differ.items()):
                    if app != s.brief.id:
                        continue
                    text = await self.ask(s, judge, "judge", fn, "You judge which of two programs follows a rule. You work the answer out yourself, word by word, before you look at theirs.",
                                          f"Rule: {rule_text(s.plan.op(fn), s.lines)}\n\n{shown}\n\nWork out what the rule gives here. Then end with one line: VERDICT A, VERDICT B, VERDICT NEITHER, or VERDICT UNCLEAR when "
                                          "the rule can really be read both ways.", tokens=2000)
                    said = (re.findall(r"VERDICT\W+(A|B|NEITHER|UNCLEAR)\b", text) or ["UNCLEAR"])[-1]
                    s.count[f"judge said {said.lower()}"] += 1
                    if said == "B":
                        s.code[fn], s.how[fn] = src, f"{who}, by the judge"
                    if said in "AB":
                        del differ[(app, fn)]

            await self.each(decide)
        if self.o["settle"].endswith("ask"):
            async def person(s: State) -> None:
                mine = {fn: src for (app, fn), (src, _, _) in differ.items() if app == s.brief.id}
                if not mine:
                    return
                want = {o.fn: [f.name for f in o.params()] for o in s.brief.plan().operations}
                for c in await ask_person(self.box, s.brief, s.plan, {"code": s.code}, {"code": s.code | mine}, set(mine)):
                    fn = c["fn"]
                    if c["status"] >= 500 or want.get(fn) != [f.name for f in s.plan.op(fn).params()]:
                        continue  # the stand-in can't answer about a rule that was planned under other names
                    s.count["questions to the person"] += 1
                    c["asked"] = True
                    s.cases.setdefault(fn, []).append(json.loads(json.dumps(c, default=str)))
                    a, b = (await self.score(s, fn, s.code[fn]))[0], (await self.score(s, fn, mine[fn]))[0]
                    if b > a:
                        s.code[fn], s.how[fn] = mine[fn], "the other version, by the person's answer"

            await self.each(person)

    # --- 7: fix

    async def fix(self) -> None:
        if self.o["fix"] == "none":
            return
        boss = self.o["fix"] == "manager"
        now: dict[tuple[str, str], tuple[tuple[int, int], list[str]]] = {}
        pool: dict[tuple[str, str], list[tuple[tuple[int, int], str, list[str]]]] = {}

        async def look(s: State) -> None:
            for fn in s.code:
                now[(s.brief.id, fn)] = await self.score(s, fn, s.code[fn])
            for op in s.plan.operations:
                now.setdefault((s.brief.id, op.fn), ((-1, -9), ["the function is missing, or its code can't be read"]))

        await self.each(look)
        for turn in range(3):
            notes: dict[tuple[str, str], str] = {}

            def open_(s: State) -> list[str]:
                return [o.fn for o in s.plan.operations if not self.done(s, o.fn, now[(s.brief.id, o.fn)][0])]

            if not any(open_(s) for s in self.states if not s.failed):
                break
            if boss:
                manager = await self.crew.get("manager")

                async def direct(s: State, turn: int = turn, manager: Model = manager, notes: dict = notes) -> None:
                    async def one(fn: str) -> None:
                        shown = "\n".join(f"- {f}" for f in now[(s.brief.id, fn)][1][:3])
                        notes[(s.brief.id, fn)] = await self.ask(s, manager, "manager", fn, "You lead a programmer. You find the cause of a mistake and explain it in plain words. You never write the code yourself.",
                                                                 f"Rule: {rule_text(s.plan.op(fn), s.lines)}\n\nThe programmer's code:\n```python\n{s.code.get(fn, '# missing')}\n```\nRunning it showed:\n{shown}\n\n"
                                                                 "In at most 4 sentences: which words of the rule does the code get wrong, and what must it do instead?", seed=turn, temp=0.7 * bool(turn), tokens=1500)

                    await asyncio.gather(*[one(fn) for fn in open_(s)])

                await self.each(direct)
            async def repair(s: State, part: str, fixer: Model, todo: list[str], turn: int = turn, notes: dict = notes) -> None:

                async def one(fn: str, child: int) -> tuple[str, str | None]:
                    op, key = s.plan.op(fn), (s.brief.id, fn)
                    base = whole_prompt(s.small([op]), s.lines, s.steps)
                    shown = "\n".join(f"- {f}" for f in now[key][1][:3])
                    if self.o["fix"] == "evolve":
                        best = sorted(pool.get(key, []) or [(now[key][0], s.code.get(fn, "# missing"), now[key][1])], key=lambda x: x[0], reverse=True)[:2]
                        old = "\n\n".join(f"Version {i + 1}:\n```python\n{src}\n```\nRunning it showed:\n" + "\n".join(f"- {f}" for f in why[:2]) for i, (_, src, why) in enumerate(best))
                        lessons = list(dict.fromkeys(f.splitlines()[-1].strip() for (app, other), (_, facts) in now.items() if app == s.brief.id and other != fn for f in facts[:1]))[:3]
                        say = f"{base}\n\n{old}\n\n" + ("Mistakes found elsewhere in this app:\n" + "\n".join(f"- {x}" for x in lessons) + "\n\n" if lessons else "") + \
                            "Take what is right in each version, fix what is wrong, and write one better function."
                    elif boss:
                        say = f"{base}\n\nYour manager looked at the last try:\n{notes.get(key, '')}\n\nIt showed:\n{shown}\n\nWrite the whole function, following your manager."
                    else:
                        old = f"Your last version:\n```python\n{s.code.get(fn, '# missing')}\n```\n\n" if turn == 0 else ""
                        say = f"{base}\n\n{old}What {'it' if turn == 0 else 'an earlier try'} gets wrong:\n{shown}\n\nRead the rule again, find what was missed, and write the whole corrected function. " \
                            "It must hold for every situation, not only these."
                    text = await self.ask(s, fixer, "fix", fn, self.told(part), say, seed=500 + 10 * turn + child, temp=0.7 if turn or child else 0.0, tokens=3000)
                    return fn, extract_all(s.small([op]), text).get(fn)

                for fn, src in await asyncio.gather(*[one(fn, c) for fn in todo for c in range(2 if self.o["fix"] == "evolve" else 1)]):
                    if not src:
                        continue
                    score, facts = await self.score(s, fn, src)
                    key = (s.brief.id, fn)
                    if self.o["fix"] == "evolve":
                        pool.setdefault(key, [(now[key][0], s.code[fn], now[key][1])] if fn in s.code else []).append((score, src, facts))
                    if score > now[key][0]:
                        s.code[fn], now[key], s.how[fn] = src, (score, facts), f"{self.o['fix']} {turn + 1}"

            wrong = {s.brief.id: open_(s) for s in self.states if not s.failed}
            for part in list(SPECIALISTS) if self.o["split"] == "specialists" else [""]:
                mine = {s.brief.id: [fn for fn in wrong[s.brief.id] if not part or label(s.plan.op(fn), rule_text(s.plan.op(fn), s.lines)) == part] for s in self.states if not s.failed}
                if any(mine.values()):
                    fixer = await self.crew.get(part or "lead")
                    await self.each(lambda s, part=part, fixer=fixer, mine=mine: repair(s, part, fixer, mine[s.brief.id]))

    # --- 8: ship

    async def ship(self) -> None:
        async def one(s: State) -> None:
            for op in s.plan.operations:
                fn = op.fn
                if fn not in s.code or not self.done(s, fn, (await self.score(s, fn, s.code[fn]))[0]):
                    s.held.append(fn)

        if self.o["ship"] == "proven":
            await self.each(one)

    async def all(self) -> None:
        for name, step in (("understand", self.understand if self.o["understand"] == "interview" else None), ("plan", self.plan), ("code", self.code), ("check", self.examples),
                           ("settle", self.settle), ("fix", self.fix), ("ship", self.ship)):
            if step:
                t0 = time.time()
                await step()
                print(f"{name}: {time.time() - t0:.0f} s, {sum(s.ledger.total('tok_out') for s in self.states):.0f} tokens written so far, {sum(bool(s.failed) for s in self.states)} apps failed", flush=True)


async def main(v: argparse.Namespace) -> None:
    opts = {k: o[0] for k, o in STAGES.items()} | SYSTEMS[v.system] | dict(x.split("=") for x in v.set)
    for k, x in opts.items():
        if x not in STAGES[k]:
            raise SystemExit(f"{k} must be one of {STAGES[k]}")
    crew, only = Crew(json.loads(Path(v.models).read_text()), v.parallel), set(filter(None, v.only.split(",")))
    states = [State(b, v.seed, list(b.lines())) for b in SETS[v.briefs] if not only or b.id in only]
    async with Sandbox() as box:
        run, t0 = Run(opts, crew, box, states, v.parallel), time.time()
        try:
            await run.all()
        finally:
            crew.stop()
        total: Counter = Counter()
        with Path(v.out).open("a") as f:
            for s in states:
                if s.failed.startswith("no server"):
                    total["apps left out, no server"] += 1
                    print(s.brief.id, s.failed, flush=True)
                    continue
                plan = s.plan or BackendPlan(name="empty", entities=s.brief.plan().entities, operations=[])
                files = project_files(plan, s.code, True)
                g, own = await grade(box, s.brief, files), await grade(box, s.brief, files, own=plan)
                before = await grade(box, s.brief, project_files(plan, s.first, True))
                by_role: dict[str, int] = Counter()
                for c in s.ledger.calls:
                    by_role[c.role] += c.tok_out
                row = {"system": v.system, "options": opts, "roles": crew.roles, "brief": s.brief.id, "arm": f"{v.system} seed={v.seed}", "plan": plan.model_dump(), "steps": s.steps, "versions": s.versions,
                       "cases": s.cases, "code": s.code, "how": s.how, "held": s.held, "failed": s.failed, "counts": s.count, "works": g.works, "units": g.units, "strong": g.strong,
                       "open_strong": own.strong, "first_strong": before.strong, "tok_in": s.ledger.total("tok_in"), "tok_out": s.ledger.total("tok_out"), "calls": len(s.ledger.calls), "by_role": by_role}
                f.write(json.dumps(row, default=str) + "\n")
                total["rules"] += len(g.strong)
                total["right"] += sum(not x for x in g.strong.values())
                total["right, other names allowed"] += sum(not x for x in own.strong.values())
                total["right before checks"] += sum(not x for x in before.strong.values())
                total["whole apps"] += g.works and not any(g.strong.values())
                total["apps"] += 1
                total["tokens written"] += int(row["tok_out"])
                total["tokens read"] += int(row["tok_in"])
                total["held back, wrong"] += sum(bool(own.strong.get(fn, "x")) for fn in s.held)
                total["held back, right"] += sum(not own.strong.get(fn, "x") for fn in s.held)
                total += s.count
                print(s.brief.id, "".join("0" if x else "1" for x in g.strong.values()), dict(by_role), {} if s.brief.split == "sealed" else {fn: x for fn, x in s.how.items() if x != "lead"}, s.failed, flush=True)
        print(json.dumps({"system": v.system, **total, "minutes": round((time.time() - t0) / 60, 1), "model swaps": crew.swaps, "swap seconds": round(crew.swap_s)}, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("system", choices=SYSTEMS), ap.add_argument("out"), ap.add_argument("--models", required=True), ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--briefs", default="fresh", choices=SETS), ap.add_argument("--only", default=""), ap.add_argument("--seed", type=int, default=0), ap.add_argument("--parallel", type=int, default=4)
    asyncio.run(main(ap.parse_args()))
