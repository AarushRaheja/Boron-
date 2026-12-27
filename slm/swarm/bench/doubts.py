"""How well does a worker choose between two readings of a rule? Uses code that a finished run stored, so nothing is written again.

    python -m slm.swarm.bench.doubts results.jsonl "tests=none seed=0" WORKER URL
"""

from __future__ import annotations

import asyncio
import json
import sys
from collections import Counter
from pathlib import Path

from slm.swarm.bench.core import grade
from slm.swarm.bench.run import DEV, HELDOUT, VALID
from slm.swarm.board import rule_text
from slm.swarm.checks import check
from slm.swarm.doubt import CHOOSE_SYSTEM, choose_prompt, doubts, read_choices
from slm.swarm.engine import build_probes
from slm.swarm.model import Model
from slm.swarm.sandbox import Sandbox
from slm.swarm.scaffold import project_files

REVIEW = """You check one function against its rule. Go through the rule condition by condition, one short line each: quote the words, then say \
which line of the code does it, or MISSING, or WRONG and why. End with a line that says only OK or BAD."""


async def main(file: str, arm: str, worker: str, url: str) -> None:
    model = Model(worker, url, parallel=16, cache=Path("out/swarm/cache"))
    briefs = {b.id: b for b in DEV + VALID + HELDOUT}
    rows = [r for r in map(json.loads, Path(file).read_text().splitlines()) if arm in r["arm"] and r.get("code")]
    gate, right, review, tokens, lines = asyncio.Semaphore(8), Counter(), Counter(), Counter(), []
    async with Sandbox() as box:
        async def one(row: dict, op, brief, plan, probe) -> None:
            code, rule = row["code"].get(op.fn), rule_text(op, brief.lines())
            if not code:
                return
            good = row["units"].get(op.fn, "missing") == ""
            gold = brief.gold()

            async def behaves(src: str):
                async with gate:
                    return await check(box, project_files(plan, {**gold, op.fn: src}), plan, [], [probe])

            async def passes(src: str) -> bool:
                async with gate:
                    return (await grade(box, brief, project_files(plan, {**gold, op.fn: src}))).units[op.fn] == ""

            got = await asyncio.gather(*[model.ask(REVIEW, f"Rule: {rule}\n\n```python\n{code}\n```", seed=n, temperature=0.7 if n else 0.0, max_tokens=400)
                                         for n in range(3)])
            for r in got[:1]:
                tokens["review in"] += r.tok_in
                tokens["review out"] += r.tok_out
            bad = [r.text.strip().split("\n")[-1].upper().count("BAD") > 0 for r in got]
            review[f"{'right' if good else 'wrong'} code, first says {'bad' if bad[0] else 'ok'}"] += 1
            review[f"{'right' if good else 'wrong'} code, all say bad"] += all(bad)
            base = await behaves(code)
            some = []
            tried = doubts(code)
            for d, rep in zip(tried, await asyncio.gather(*[behaves(d.code) for d in tried]), strict=True):
                if not rep.broken and not rep.misses and rep.probed != base.probed:
                    some.append(d)
            right["changes"] += len(tried)
            right["that matter"] += len(some)
            if not some:
                return
            votes, said = [], []
            for turn in range(4):
                prompt, letters = choose_prompt(rule, some, turn)
                r = await model.ask(CHOOSE_SYSTEM, prompt, seed=turn, temperature=0.7 if turn > 1 else 0.0, max_tokens=80 * len(some))
                if turn < 2:
                    tokens["choose in"] += r.tok_in
                    tokens["choose out"] += r.tok_out
                said.append(f"{''.join(letters)} {r.text[:400]!r}")
                votes.append([c == x for c, x in zip(read_choices(r.text, len(some)), letters, strict=True)])
            for i, d in enumerate(some):
                fixed = await passes(d.code)
                truth = "keep" if good and not fixed else "change" if fixed and not good else "either" if good else "neither"
                v = [x[i] for x in votes]
                right[f"{truth}: one vote changes"] += v[0]
                right[f"{truth}: both orders change"] += v[0] and v[1]
                right[f"{truth}: 4 of 4 change"] += all(v)
                right[f"{truth}: total"] += 1
                if truth == "change" or (v[0] and v[1]):
                    lines.append(f"{truth} {op.fn} {d.kind} {[int(x) for x in v]}\n    {d.was[:150]}\n    {d.now[:150]}" + "\n    ".join(["", *said[:2]]) * (truth == "change" or i + len(lines) < 3))

        jobs = []
        for row in rows:
            brief = briefs[row["brief"]]
            plan = brief.plan()
            probes = build_probes(plan, brief.lines(), {}, 12)
            jobs += [one(row, op, brief, plan, probes[op.fn]) for op in plan.operations]
        await asyncio.gather(*jobs)
    print("\n".join(sorted(lines)))
    for c in (right, review, tokens):
        print("\n".join(f"{k}: {v}" for k, v in sorted(c.items())), "\n")


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:5]))
