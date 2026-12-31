"""One pool of attempts at practice apps, from which every trained version of the model gets its rows. Nothing here comes from the benchmark briefs.

    python -m slm.swarm.train.pool solve POOL MODEL URL --apps 400 [--start 0] [--tries 2] [--more 2]   the model writes each app, trusted cases judge every rule
    python -m slm.swarm.train.pool hint  POOL TEACHER URL HINTS                    a bigger model reads what went wrong and gives a short hint, no code
    python -m slm.swarm.train.pool retry POOL HINTS MODEL URL RETRIES [--tries 2]  the model tries again with the hint
    python -m slm.swarm.train.pool test  POOL MODEL URL TESTS [--tries 3]          the model writes worked examples, the solution and the wrong tries judge them
    python -m slm.swarm.train.pool rows  POOL RETRIES OUT [--tests TESTS]          coder.jsonl, pairs.jsonl, tester.jsonl and the rows of three specialists
    python -m slm.swarm.train.pool score POOL                                      how many rules and apps were right
    python -m slm.swarm.train.pool compare BEFORE AFTER                            the same, side by side, only on apps that both finished
    python -m slm.swarm.train.pool compare-tests BEFORE AFTER                      the worked examples of two runs, only on apps that both finished

An app has one, two or three rules, asked for in the prompt that the finished system uses, half of them with a planner's numbered steps. Every attempt is kept with its verdict. In the training rows
the hint is gone: the model learns to give the corrected answer to the plain question. Apps from HELD on are never trained on.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
from pathlib import Path

from slm.swarm.bench.examples import FORMAT, WRITER, _objects, _rule, sound
from slm.swarm.bench.hints import HINT_SYSTEM, leaks
from slm.swarm.bench.pipeline import BLOCKS, PLAN_ASK, SPECIALISTS, label
from slm.swarm.bench.twin import judge_cases
from slm.swarm.board import rule_text, table_line
from slm.swarm.checks import Dropped, Report, _check
from slm.swarm.model import Model, ModelUnavailable
from slm.swarm.sandbox import Sandbox
from slm.swarm.scaffold import project_files
from slm.swarm.spec import Example, Operation
from slm.swarm.train.data import settle
from slm.swarm.train.tasks import Task, make_app
from slm.swarm.worker import extract_all, instructions, retry_prompt, whole_prompt

HELD = 1_000_000  # apps numbered from here are only for scoring before and after
SAMPLING = {"temperature": 1.0, "top_p": 1.0}


def groups(task: Task) -> set[str]:
    return {label(o, rule_text(o, task.brief)) for o in task.plan.operations}


def app(seed: int) -> tuple[Task, dict[str, list[Example]]]:
    """One to three rules. In half of the apps they all belong to one specialist, so that its rows can keep the reasoning, which is about the whole app."""
    n = 1 + seed % 3
    first, want = make_app(seed, n), (None, "amount", "list", "amount")[seed // 6 % 4]  # calculations are the rarest in made-up briefs, so they get more turns
    if seed // 3 % 2 == 0 or (want is None and len(groups(first[0])) == 1):
        return first
    for k in range(200):
        other = make_app(seed + k * 10_000_000, min(n, 2) if want == "amount" else n)
        if groups(other[0]) == {want or label(other[0].plan.operations[0], rule_text(other[0].plan.operations[0], other[0].brief))}:
            return other
    return first


async def trusted(box: Sandbox, seed: int) -> tuple[Task, dict[str, list[Example]]] | None:
    """The app with what its solution really answers. None when a rule can never succeed, the solution crashes, or it answers differently the second
    time (a returned row carries the moment it was made), because then a right answer would be marked wrong."""
    task, situations = app(seed)
    out = {}
    for fn, cases in situations.items():
        task.fn, task.cases = fn, cases
        found = await settle(box, task, (8, 3))
        if not found:
            return None
        out[fn] = found
    return None if any((await judge(box, task, out, task.gold)).values()) else (task, out)


async def judge(box: Sandbox, task: Task, cases: dict[str, list[Example]], code: dict[str, str]) -> dict[str, str]:
    """For every rule nothing when it is right, otherwise the first thing that went wrong. The other rules are the solution's, so each stands alone."""
    async def one(op: Operation) -> str:
        if op.fn not in code:
            return "it is missing, or its code can't be read"
        rep: Report = await _check(box, project_files(task.plan, {**task.gold, op.fn: code[op.fn]}, True), task.plan, [(op, c) for c in cases[op.fn]])
        return "" if rep.ok else (rep.facts() or [rep.broken or "wrong"])[0]

    return dict(zip((o.fn for o in task.plan.operations), await asyncio.gather(*[one(o) for o in task.plan.operations]), strict=True))


async def attempt(model: Model, box: Sandbox, task: Task, cases: dict, prompt: str, seed: int, before: dict[str, str] | None = None) -> dict:
    r = await model.ask(instructions("told"), prompt, seed=seed, temperature=SAMPLING["temperature"], max_tokens=1500 * len(task.plan.operations))
    code = (before or {}) | extract_all(task.plan, r.text)
    return {"text": r.text, "thought": r.thought, "code": code, "wrong": await judge(box, task, cases, code), "out": r.tok_out, "cut": r.truncated}


async def plan_steps(model: Model, task: Task) -> dict[str, list[str]]:
    """What one planner of the full systems writes, read the way they read it."""
    ask = whole_prompt(task.plan, task.brief).replace("Write every function below, one after the other, in one code block.", "The rules:")
    n = len(task.plan.operations)
    r = await model.ask("You lead the planners. You settle every disagreement by the rule's own words.", f"{PLAN_ASK}\n\n{ask}", temperature=0.0, max_tokens=600 * n + 1500)
    found = {fn: [re.sub(r"^\s*\d+[.)]\s*", "", x).strip() for x in part.splitlines() if re.match(r"\s*\d+[.)]\s", x)][:10]
             for fn, part in re.findall(r"^#+\s*`?(\w+)`?.*?\n(.*?)(?=^#+\s|\Z)", r.text, re.MULTILINE | re.DOTALL)}
    return {o.fn: found[o.fn] for o in task.plan.operations if found.get(o.fn)}


async def each(seeds: list, work, out: Path, slots: int) -> None:
    """Runs `work` on everything not in `out` yet and writes each result as it comes, so a stopped run goes on where it was."""
    done = {json.loads(x)["seed"] for x in out.read_text().splitlines()} if out.exists() else set()
    gate = asyncio.Semaphore(slots)
    with out.open("a") as f:
        async def one(x) -> None:
            async with gate:
                try:
                    row = await work(x)
                except (Dropped, ModelUnavailable) as e:
                    print(f"left out {x if isinstance(x, int) else x['seed']}: {e}"[:200], flush=True)
                    return
                if row:
                    f.write(json.dumps(row) + "\n")
                    f.flush()

        await asyncio.gather(*[one(x) for x in seeds if (x if isinstance(x, int) else x["seed"]) not in done])


async def solve(a: argparse.Namespace) -> None:
    model = Model(a.model, a.url, parallel=a.parallel, cache=None)
    model.sampling = SAMPLING
    async with Sandbox(slots=6) as box:
        async def work(seed: int) -> dict | None:
            got = await trusted(box, seed)
            if not got:
                return None
            task, cases = got
            steps = await plan_steps(model, task) if seed % 2 else {}
            base = whole_prompt(task.plan, task.brief, steps)
            tries = list(await asyncio.gather(*[attempt(model, box, task, cases, base, n) for n in range(a.tries)]))
            if any(any(t["wrong"].values()) for t in tries):  # a rule that is easy needs no more tries
                tries += await asyncio.gather(*[attempt(model, box, task, cases, base, a.tries + n) for n in range(a.more)])
            return {"seed": seed, "rules": len(task.plan.operations), "steps": steps, "tries": tries}

        await each(list(range(a.start, a.start + a.apps)), work, a.pool, a.parallel)
    score(a.pool)


def rows_of(path: Path) -> list[dict]:
    return sorted((json.loads(x) for x in path.read_text().splitlines()), key=lambda r: r["seed"]) if path.exists() else []


def score(path: Path) -> None:
    rows = rows_of(path)
    tries = [t for r in rows for t in r["tries"][:1]]
    rules = [v for t in tries for v in t["wrong"].values()]
    never = sum(all(t["wrong"][fn] for t in r["tries"]) for r in rows for fn in r["tries"][0]["wrong"])
    print(f"{path.name}: {len(rows)} apps, first try right: {sum(not v for v in rules)} of {len(rules)} rules, "
          f"{sum(not any(t['wrong'].values()) for t in tries)} whole apps. Never right in any try: {never} rules. "
          f"{sum(t['out'] for t in tries) // max(1, len(tries))} tokens per try")


def compare(before: list[dict], after: list[dict]) -> dict:
    a, b = ({r["seed"]: r["tries"][0]["wrong"] for r in x} for x in (before, after))
    both = sorted(a.keys() & b.keys())
    rules = [(not a[s][fn], not b[s][fn]) for s in both for fn in a[s]]
    apps = [(not any(a[s].values()), not any(b[s].values())) for s in both]
    return {"apps": len(both), "rules": len(rules), "rules right before": sum(x for x, _ in rules), "after": sum(y for _, y in rules),
            "won": sum(y and not x for x, y in rules), "lost": sum(x and not y for x, y in rules), "whole apps before": sum(x for x, _ in apps), "whole apps after": sum(y for _, y in apps),
            "whole apps won": sum(y and not x for x, y in apps), "whole apps lost": sum(x and not y for x, y in apps)}


def failed(row: dict) -> dict | None:
    """The try to learn from: the one with the fewest wrong rules, where some rule is not reliably right."""
    bad = [t for t in row["tries"] if any(t["wrong"].values()) and t["code"]]
    unsure = 2 * sum(any(t["wrong"].values()) for t in row["tries"]) >= len(row["tries"])
    return min(bad, key=lambda t: sum(map(bool, t["wrong"].values()))) if bad and unsure else None


async def hint(a: argparse.Namespace) -> None:
    model = Model(a.model, a.url, parallel=a.parallel, cache=None)

    async def work(row: dict) -> dict | None:
        t = failed(row)
        task, _ = app(row["seed"])
        hints = {}
        for op in task.plan.operations:
            if not t["wrong"][op.fn]:
                continue
            rule = rule_text(op, task.brief)
            prompt = ("Tables:\n" + "\n".join(table_line(task.plan, e.name) for e in task.plan.entities) + f"\n\nRule: {rule}\n\nTheir function:\n```python\n"
                      f"{t['code'].get(op.fn, 'missing')}\n```\n\nThe test said: {t['wrong'][op.fn][:400]}")
            for n in range(3):
                r = await model.ask(HINT_SYSTEM, prompt, seed=n, temperature=0.7 if n else 0.0, max_tokens=160)
                if not leaks(r.text, rule, t["wrong"][op.fn]):
                    hints[op.fn] = r.text.strip()
                    break
        return {"seed": row["seed"], "try": row["tries"].index(t), "hints": hints}

    await each([r for r in rows_of(a.pool) if failed(r) and r["seed"] < HELD], work, a.out, a.parallel)
    got = rows_of(a.out)
    print(f"{len(got)} apps with hints, {sum(len(r['hints']) for r in got)} hints, {sum(not r['hints'] for r in got)} apps without one")


async def retry(a: argparse.Namespace) -> None:
    model, pool = Model(a.model, a.url, parallel=a.parallel, cache=None), {r["seed"]: r for r in rows_of(a.pool)}
    model.sampling = SAMPLING
    async with Sandbox(slots=6) as box:
        async def work(row: dict) -> dict | None:
            got = await trusted(box, row["seed"])
            if not got or not row["hints"]:
                return None
            task, cases = got
            old = pool[row["seed"]]["tries"][row["try"]]
            facts = [f"{fn}: {why[:300]} {'A hint: ' + row['hints'][fn] if fn in row['hints'] else ''}" for fn, why in old["wrong"].items() if why]
            prompt = retry_prompt(whole_prompt(task.plan, task.brief, pool[row["seed"]].get("steps")), "\n\n".join(old["code"].values()), facts)
            return {"seed": row["seed"], "rules": len(task.plan.operations), "tries": list(await asyncio.gather(
                *[attempt(model, box, task, cases, prompt, 100 + n, old["code"]) for n in range(a.tries)]))}

        await each(rows_of(a.hints), work, a.out, a.parallel)
    score(a.out)


async def test(a: argparse.Namespace) -> None:
    """Worked examples for the rules that some try got wrong. Each example is run against the solution and against those wrong tries."""
    model = Model(a.model, a.url, parallel=a.parallel, cache=None)
    model.sampling = SAMPLING
    async with Sandbox(slots=6) as box:
        async def work(row: dict) -> dict | None:
            task, _ = app(row["seed"])
            out = {}
            for op in task.plan.operations:
                bad = list(dict.fromkeys(t["code"][op.fn] for t in row["tries"] if t["wrong"][op.fn] and op.fn in t["code"]))[:3]
                if not bad:
                    continue
                prompt, out[op.fn] = f"{_rule(task.plan, op, task.brief)}\n\n{FORMAT.format(count=3)}", []
                for n in range(a.tries):
                    r = await model.ask(WRITER, prompt, seed=n, temperature=SAMPLING["temperature"], max_tokens=4000)
                    found = _objects(r.text)
                    cases = [c for c in found if sound(task.plan, op, c)]
                    runs = [(await judge_cases(box, task.plan, project_files(task.plan, {**task.gold, op.fn: src}, True), {op.fn: [_whole(c) for c in cases]}))[op.fn]
                            for src in [task.gold[op.fn], *bad]] if cases else [[]]
                    out[op.fn].append({"text": r.text, "thought": r.thought, "found": len(found), "cases": cases, "right": runs[0],
                                       "catches": sum(False in x for x in runs[1:]), "wrong codes": len(bad)})
                    if good_tests(out[op.fn][-1]):
                        break
            return {"seed": row["seed"], "tests": out}

        await each([r for r in rows_of(a.pool) if any(any(t["wrong"].values()) for t in r["tries"])], work, a.out, a.parallel)
    print(f"{a.out.name}: {tests_score(rows_of(a.out))}")


def tests_score(rows: list[dict]) -> str:
    done = [x for r in rows for x in r["tests"].values() if x]
    firsts = [x[0] for x in done]
    return (f"{len(done)} rules, first answers: {sum(x['right'].count(True) for x in firsts)} of {sum(x['found'] for x in firsts)} examples right, "
            f"{sum(x['catches'] > 0 for x in firsts)} catch a wrong try. Good to learn from: {sum(any(map(good_tests, x)) for x in done)}")


def _whole(c: dict) -> dict:
    return {"tables": c["tables"], "id": c.get("id"), "input": c.get("input") or {}, "status": c["status"], "answer": c.get("answer"), "after": c.get("after") or {}}


def good_tests(x: dict) -> bool:
    """Three usable examples, all true, and one of them catches a wrong try."""
    return x["found"] == len(x["cases"]) == len(x["right"]) == 3 and all(ok is True for ok in x["right"]) and x["catches"] > 0


def rows(pool: list[dict], retries: list[dict], tests: list[dict] = (), seed: int = 0) -> dict[str, list[dict]]:
    """What each trained version learns from. Easy apps come first: `coder` is in order of how often the model failed, so train it unshuffled."""
    again, out = {r["seed"]: r for r in retries}, {"coder": [], "pairs": [], "tester": [], **{k: [] for k in SPECIALISTS}}
    for r in pool:
        if r["seed"] >= HELD:
            continue
        task, _ = app(r["seed"])
        plan, ask = task.plan, whole_prompt(task.plan, task.brief, r.get("steps"))
        fixed = again.get(r["seed"], {"tries": []})["tries"]
        right = [t for t in r["tries"] if not any(t["wrong"].values())]
        wrong = [t for t in r["tries"] if any(t["wrong"].values()) and t["code"]]
        hard = round(len(wrong) / len(r["tries"]), 2)
        # its own answer to the plain question where there is one, with its reasoning; else the one it found with a hint, whose reasoning speaks of the hint
        good = [(t, t["thought"]) for t in right] or [(t, "") for t in fixed if not any(t["wrong"].values())]
        if not good:  # no try was right as a whole, but every rule was right in some try: each was judged alone, so together they are right
            parts = {fn: t["code"][fn] for t in [*fixed, *r["tries"]] for fn, bad in t["wrong"].items() if not bad}
            good = [({"code": parts}, "")] if len(parts) == len(plan.operations) else []
        messages = [{"role": "system", "content": instructions("told")}, {"role": "user", "content": ask}]

        def answer(code: dict[str, str]) -> dict:
            return {"role": "assistant", "content": "```python\n" + "\n\n".join(code[o.fn] for o in plan.operations if o.fn in code) + "\n```"}

        if good:
            t, thought = random.Random(f"{seed} {r['seed']}").choice(good)
            row = {"seed": r["seed"], "hard": hard, "hinted": not right, "thinking": thought, "messages": [*messages, answer(t["code"])]}
            out["coder"].append(row)
            if len(groups(task)) == 1:
                part = groups(task).pop()
                system = {"role": "system", "content": f"{instructions('told')}\n\n{BLOCKS}{SPECIALISTS[part]}"}
                out[part].append({**row, "messages": [system, *row["messages"][1:]]})
            if wrong:
                bad = min(wrong, key=lambda t: sum(map(bool, t["wrong"].values())))
                out["pairs"].append({"seed": r["seed"], "prompt": messages, "chosen": answer(t["code"]), "rejected": answer(bad["code"]),
                                     "chosen_thinking": thought, "rejected_thinking": bad["thought"] if thought else ""})
    for r in tests:
        task, _ = app(r["seed"])
        for fn, some in r["tests"].items():
            best = next((x for x in some if good_tests(x)), None)
            if best and r["seed"] < HELD:
                out["tester"].append({"seed": r["seed"], "hard": 0, "hinted": False, "thinking": best["thought"], "messages": [
                    {"role": "system", "content": WRITER}, {"role": "user", "content": f"{_rule(task.plan, task.plan.op(fn), task.brief)}\n\n{FORMAT.format(count=3)}"},
                    {"role": "assistant", "content": "```json\n" + "\n".join(json.dumps(_whole(c)) for c in best["cases"]) + "\n```"}]})
    out["coder"].sort(key=lambda x: (x["hinted"], x["hard"], x["seed"]))
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="do", required=True)
    for name, args in {"solve": "pool model url", "hint": "pool model url out", "retry": "pool hints model url out", "test": "pool model url out", "rows": "pool retries out", "score": "pool", "compare": "pool out", "compare-tests": "pool out"}.items():
        s = sub.add_parser(name)
        for x in args.split():
            s.add_argument(x, type=str if x in ("model", "url") else Path)
        s.add_argument("--parallel", type=int, default=8)
        s.add_argument("--tries", type=int, default=2)
        s.add_argument("--more", type=int, default=2)
        s.add_argument("--apps", type=int, default=300)
        s.add_argument("--start", type=int, default=0)
        s.add_argument("--tests", type=Path, default=Path("none"))
    a = p.parse_args()
    if a.do == "score":
        score(a.pool)
    elif a.do == "compare":
        print(json.dumps(compare(rows_of(a.pool), rows_of(a.out))))
    elif a.do == "compare-tests":
        before, after = rows_of(a.pool), rows_of(a.out)
        both = {r["seed"] for r in before} & {r["seed"] for r in after}
        for path, found in ((a.pool, before), (a.out, after)):
            print(f"{path.name}: {tests_score([r for r in found if r['seed'] in both])}")
    elif a.do == "rows":
        a.out.mkdir(parents=True, exist_ok=True)
        for name, found in rows(rows_of(a.pool), rows_of(a.retries), rows_of(a.tests)).items():
            (a.out / f"{name}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in found))
            print(f"{name}: {len(found)}", f"{sum(x['hinted'] for x in found)} from hints" if name != "pairs" else "")
    else:
        asyncio.run({"solve": solve, "hint": hint, "retry": retry, "test": test}[a.do](a))


if __name__ == "__main__":
    main()
