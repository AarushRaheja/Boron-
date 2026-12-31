"""What the swarm has to beat: the same model working alone, given the same checks and the same number of tries.

  mono  one call writes every operation of the project on the same scaffold
  raw   one call writes the whole project, sign-up and tables included, with no scaffold
"""

from __future__ import annotations

import asyncio
import re

from slm.swarm.board import rule_text
from slm.swarm.checks import Report, check
from slm.swarm.doubt import second_reading
from slm.swarm.engine import NOTES, Candidate, SwarmConfig, build_probes
from slm.swarm.model import Ledger, Model
from slm.swarm.probes import slips
from slm.swarm.referee import Referee
from slm.swarm.sandbox import Sandbox
from slm.swarm.scaffold import project_files
from slm.swarm.spec import BackendPlan, Example
from slm.swarm.worker import extract_all, instructions, restart_prompt, retry_prompt, whole_prompt

Cases = dict[str, list[Example]]

RAW_SYSTEM = """You write complete backends. Answer with exactly two files, each in its own code block that starts with its path:
```sql
-- schema.sql
```
```python
# src/app.py
```
schema.sql runs once on an empty Postgres 16 database, before the app starts. src/app.py defines `app`, a FastAPI application.
Only fastapi, pydantic, asyncpg and the standard library are installed."""


async def mono(model: Model, box: Sandbox, cfg: SwarmConfig, plan: BackendPlan, brief: list[str], examples: Cases,
               ledger: Ledger, steps: dict[str, list[str]] | None = None) -> tuple[dict[str, str], int]:
    """Best of `width` whole answers, then repairs. Operations are kept one by one, so it gets partial credit too.
    Also returns the tokens on its longest chain of calls: the extra answers are written at the same time."""
    if not plan.operations:
        return {}, 0
    base = whole_prompt(plan, brief, steps) + NOTES * cfg.notes
    cases = [(op, ex) for op in plan.operations for ex in examples.get(op.fn, [])]

    probes = list(build_probes(plan, brief, examples, cfg.probe).values())

    referee = Referee(model, plan, brief, examples, ledger, cfg.solve, cfg.seed)

    async def arbitrate() -> int:
        """The referee looks at the cases of the best answer, one operation at a time, the way it does for the swarm."""
        waited = 0
        for op in plan.operations if cfg.solve else ():
            mine = [i for i, (o, _) in enumerate(cases) if o.fn == op.fn]
            reports = [t[0].report for t in tried if len(t[0].report.outcomes) == len(cases)]
            best = max(tried, key=lambda t: t[0].score())[0].report
            if best.ok or not mine or best not in reports:
                continue
            parts = {id(r): Report([r.outcomes[i] for i in mine], r.broken) for r in reports}
            waited = max(waited, await referee.settle(op, parts[id(best)], list(parts.values())))
            for r in reports:
                r.outcomes = r.outcomes[:mine[0]] + parts[id(r)].outcomes + r.outcomes[mine[-1] + 1:]
            cases[mine[0]:mine[-1] + 1] = [(op, ex) for ex in examples[op.fn]]
        return waited

    async def attempt(prompt: str, seed: int, temp: float, fixes: dict[str, str] | None = None) -> tuple[Candidate, dict[str, str]]:
        """`fixes` is the code a repair is about: what the repair leaves out stays as it was, small models often send back only what they changed."""
        r = await model.ask(instructions(cfg.db), prompt, seed=seed, temperature=temp, max_tokens=cfg.max_tokens * len(plan.operations))
        ledger.add("mono", "", model.name, r)
        code = (fixes or {}) | extract_all(plan, r.text)
        rep = await check(box, project_files(plan, code, cfg.db != "plain"), plan, cases, probes) if code else Report(broken="no usable function")
        if cfg.probe and not rep.broken:
            rep.misses += [f"{op.fn} is missing, or its code can't be read" for op in plan.operations if op.fn not in code]
            rep.misses += [f"{op.fn}: {x}" for op in plan.operations if op.fn in code for x in slips(plan, op, rule_text(op, brief), code[op.fn])]
        return Candidate("\n\n".join(code.values()) or None, rep, "mono"), code

    def last(n: int) -> int:
        return max(c.tok_out for c in ledger.calls[-n:])

    tried = [await attempt(base, cfg.seed, 0.0)]
    chain = last(1) + await arbitrate()
    if not tried[0][0].ok and cfg.width > 1:
        tried += await asyncio.gather(*[attempt(base, cfg.seed + i, cfg.temperature) for i in range(1, cfg.width)])
        chain += last(cfg.width - 1)
        chain += await arbitrate()
    for n in range(cfg.repairs):
        best = max(tried, key=lambda t: t[0].score())
        if best[0].ok:
            break
        again = restart_prompt(base, best[0].report.facts(), many=True) if cfg.restart else retry_prompt(base, best[0].code, best[0].report.facts())
        tried.append(await attempt(again, cfg.seed + 100 + n, cfg.temperature, best[1]))
        chain += last(1)
        chain += await arbitrate()
    code = max(tried, key=lambda t: t[0].score())[1]
    waited = 0
    for op in plan.operations if cfg.doubt else ():  # the same second look the swarm gets
        if op.fn not in code:
            continue

        async def run(src: str, op: Operation = op) -> Candidate:
            rep = await check(box, project_files(plan, {**code, op.fn: src}, cfg.db != "plain"), plan, [c for c in cases if c[0].fn == op.fn],
                              [p for p in probes if p.op.fn == op.fn])
            if not rep.broken:
                rep.misses += slips(plan, op, rule_text(op, brief), src)
            return Candidate(src, rep, "choose")

        best = await run(code[op.fn])
        if best.ok:
            best, tok = await second_reading(model, ledger, op.fn, rule_text(op, brief), best, run, cfg.doubt, cfg.seed)
            code, waited = {**code, op.fn: best.code}, max(waited, tok)
    return code, chain + waited


async def raw(model: Model, box: Sandbox, cfg: SwarmConfig, plan: BackendPlan, brief: list[str], examples: Cases,
              ledger: Ledger, rules: str) -> dict[str, str]:
    base = f"{rules}\n\nBrief:\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(brief, 1))
    cases = [(op, ex) for op in plan.operations if op.kind != "helper" for ex in examples.get(op.fn, [])]

    async def attempt(prompt: str, seed: int, temp: float) -> tuple[tuple, dict[str, str], Report]:
        r = await model.ask(RAW_SYSTEM, prompt, seed=seed, temperature=temp, max_tokens=6000)
        ledger.add("raw", "", model.name, r)
        files = raw_files(r.text)
        rep = await check(box, files, plan, cases) if len(files) == 3 else Report(broken="one of the two files is missing")
        return (not rep.broken, rep.passed, -rep.crashes), files, rep

    tried = [await attempt(base, cfg.seed, 0.0)]
    if not tried[0][2].ok and cfg.width > 1:
        tried += await asyncio.gather(*[attempt(base, cfg.seed + i, cfg.temperature) for i in range(1, cfg.width)])
    for n in range(cfg.repairs):
        best = max(tried, key=lambda t: t[0])
        if best[2].ok:
            break
        shown = "\n\n".join(f"{p}:\n{c}" for p, c in best[1].items() if c)
        tried.append(await attempt(f"{base}\n\nYour last version:\n{shown}\n\nRunning it showed:\n- "
                                   + "\n- ".join(best[2].facts()[:3]) + "\n\nWrite both files again, corrected.",
                                   cfg.seed + 100 + n, cfg.temperature))
    return max(tried, key=lambda t: t[0])[1]


def raw_files(text: str) -> dict[str, str]:
    files = {}
    for lang, body in re.findall(r"```(\w*)[ \t]*\n(.*?)(?:```|\Z)", text, re.DOTALL):
        if lang == "sql" and "schema.sql" not in files:
            files["schema.sql"] = body
        elif lang in ("python", "py") and "src/app.py" not in files:
            files["src/app.py"] = body
            files["src/__init__.py"] = ""
    return files


