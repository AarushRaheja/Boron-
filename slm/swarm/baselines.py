"""What the swarm has to beat: the same model working alone, given the same checks and the same number of tries.

  mono  one call writes every operation of the project on the same scaffold
  raw   one call writes the whole project, sign-up and tables included, with no scaffold
"""

from __future__ import annotations

import ast
import asyncio
import re

from slm.swarm.board import links, rule_text, shared_context
from slm.swarm.checks import Report, check
from slm.swarm.engine import Candidate, SwarmConfig
from slm.swarm.model import Ledger, Model
from slm.swarm.sandbox import Sandbox
from slm.swarm.scaffold import project_files
from slm.swarm.spec import BackendPlan, Example
from slm.swarm.worker import SYSTEM, BadCode, extract, retry_prompt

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
               ledger: Ledger) -> dict[str, str]:
    """Best of `width` whole answers, then repairs. Operations are kept one by one, so it gets partial credit too."""
    parts = [shared_context("contract", plan).rstrip(), "Write every function below, one after the other, in one code block."]
    for op in plan.operations:
        args = [f"{p.describe()}." for p in op.params()]
        if op.on == "one":
            args += [f'{op.entity} is the row, already found.']
            args += [f'Its {t} are await db.find("{t}", {c}={op.entity}["id"]).' for t, c in links(plan, op.entity)]
        parts.append(f"Rule: {rule_text(op, brief)}\n{' '.join(args)}\n{op.signature()}:")
    base = "\n\n".join(parts)
    cases = [(op, ex) for op in plan.operations for ex in examples.get(op.fn, [])]

    async def attempt(prompt: str, seed: int, temp: float) -> tuple[Candidate, dict[str, str]]:
        r = await model.ask(SYSTEM, prompt, seed=seed, temperature=temp, max_tokens=cfg.max_tokens * len(plan.operations))
        ledger.add("mono", "", model.name, r)
        code = {}
        for op in plan.operations:
            try:
                code[op.fn] = _only(extract(op, r.text), op.fn, {o.fn for o in plan.operations})
            except BadCode:
                pass
        rep = await check(box, project_files(plan, code), plan, cases) if code else Report(broken="no usable function")
        return Candidate("\n\n".join(code.values()) or None, rep, "mono"), code

    tried = [await attempt(base, cfg.seed, 0.0)]
    if not tried[0][0].ok and cfg.width > 1:
        tried += await asyncio.gather(*[attempt(base, cfg.seed + i, cfg.temperature) for i in range(1, cfg.width)])
    for n in range(cfg.repairs):
        best = max(tried, key=lambda t: t[0].score())
        if best[0].ok:
            break
        tried.append(await attempt(retry_prompt(base, best[0].code, best[0].report.facts()), cfg.seed + 100 + n, cfg.temperature))
    return max(tried, key=lambda t: t[0].score())[1]


def _only(src: str, fn: str, every: set[str]) -> str:
    """One operation's own source out of a file that holds them all."""
    keep = [n for n in ast.parse(src).body if getattr(n, "name", fn) == fn or getattr(n, "name", "") not in every]
    return "\n\n".join(ast.unparse(n) for n in keep)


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


