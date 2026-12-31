"""Run arms over the briefs and append one JSON line per project to a results file. Finished rows are skipped on a rerun.

An arm is written as words: `swarm width=4 level=board repairs=1 seed=0`, `mono width=4`, `raw`, `reference`, `null`.
`plan=model` lets the model plan from the brief alone, `tests=model` lets it write the cases, so nothing is given away.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import random
import time
from collections import Counter
from dataclasses import fields
from pathlib import Path

from slm.swarm.baselines import mono, raw
from slm.swarm.bench.core import HOUSE_RULES, Brief, grade, reference_files
from slm.swarm.bench.dev import DEV
from slm.swarm.bench.fresh_more import FRESH
from slm.swarm.bench.heldout import HELDOUT
from slm.swarm.bench.new import NEW, SAID
from slm.swarm.bench.told import TOLD
from slm.swarm.bench.valid import VALID
from slm.swarm.bench.wild import KEPT, WILD
from slm.swarm.checks import check
from slm.swarm.engine import Swarm, SwarmConfig
from slm.swarm.manager import PlanFailed, make_plan, plan_text, write_examples
from slm.swarm.model import Ledger, Model
from slm.swarm.sandbox import Sandbox
from slm.swarm.scaffold import project_files
from slm.swarm.spec import BackendPlan, Field

_S = ("0", "1000", "2000")
GRIDS = {
    # how many workers, and how much they share; nothing here depends on a model planning well
    "communication": [f"swarm width={w} level={lv} repairs=1 seed={s}" for s in _S for w in (1, 2, 4, 8)
                      for lv in ("none", "contract", "board", "chat")],
    "together": [f"swarm width={w} level=board repairs=1 together=true seed={s}" for s in _S for w in (1, 4)],
    # the same number of extra calls spent on fresh tries or on showing the failing code
    "retry": [f"swarm width={w} level=board repairs={r} seed={s}" for s in _S for w, r in ((1, 0), (2, 0), (1, 1), (4, 0), (2, 2), (1, 3))],
    "alone": [f"{a} width={w} repairs=1 seed={s}" for s in _S for a in ("mono", "raw") for w in (1, 4)],
    # from the brief alone: the model plans and writes its own checks
    "end-to-end": [f"swarm width=4 level=board repairs=1 {x} seed={s}" for s in _S
                   for x in ("plan=model", "tests=model", "plan=model tests=model")],
}
KNOBS = {f.name: f.type for f in fields(SwarmConfig)}


def parse_arm(text: str) -> tuple[str, SwarmConfig, dict[str, str]]:
    kind, *rest = text.split()
    cfg, extra = {}, {}
    for item in rest:
        k, v = item.split("=")
        if k in KNOBS:
            cfg[k] = {"int": int, "float": float, "bool": lambda x: x == "true"}.get(KNOBS[k], str)(v)
        else:
            extra[k] = v
    if extra.get("tests") == "model":
        cfg["trust_examples"] = False
    return kind, SwarmConfig(**cfg), extra


def planned_steps(brief: str) -> dict[str, list[str]]:
    """The steps a stronger model wrote from the briefs alone, in the file named by SLM_STEPS. One line for each rule: app, fn, steps."""
    rows = [json.loads(x) for x in Path(os.environ["SLM_STEPS"]).read_text().splitlines() if x.strip()]
    return {r["fn"]: r["steps"] for r in rows if r["app"] == brief}


async def run_one(arm: str, brief: Brief, box: Sandbox, worker: Model, manager: Model, bigger: Model | None) -> dict:
    kind, cfg, extra = parse_arm(arm)
    names = {"temp": "temperature", "top_p": "top_p", "top_k": "top_k", "presence": "presence_penalty"}
    sampling = {full: int(extra[k]) if k == "top_k" else float(extra[k]) for k, full in names.items() if k in extra}
    if "think" in extra or sampling:
        worker = worker.thinking(int(extra.get("think", 0)), **sampling)
    lines, ledger, t0 = brief.lines(), Ledger(), time.time()
    row = {"arm": arm, "brief": brief.id, "worker": worker.name, "manager": (worker if extra.get("planner") == "worker" else manager).name if "plan" in extra else None,
           "bigger": bigger.name if bigger and extra.get("escalate") else None}
    plan, examples, critical, visible, final = brief.plan(), brief.examples(), None, None, None
    try:
        if extra.get("plan") == "model":
            own = extra.get("planner") == "worker"  # the workers' model plans too, so nothing else has to be served
            plan = await make_plan(worker if own else manager, lines, ledger, trained=extra.get("manager") == "trained" and not own, read=extra.get("read") != "false",
                                   backup=worker if extra.get("backup") == "worker" else None)
            row["plan"] = plan.model_dump()
            critical = int(ledger.total("tok_out"))
        if extra.get("tests") == "model":
            tester = worker if extra.get("tester") == "worker" else manager
            got = await asyncio.gather(*[write_examples(tester, plan, o, lines, ledger, tester is manager and extra.get("manager") == "trained", worker,
                                                        extra.get("complete") == "true") for o in plan.operations])
            examples = {o.fn: ex for o, ex in zip(plan.operations, got, strict=True)}
        elif extra.get("tests") == "none":
            examples = {o.fn: [] for o in plan.operations}
        elif extra.get("plan") == "model":
            examples = {k: v for k, v in examples.items() if k in {o.fn for o in plan.operations}}
        if kind == "swarm":
            swarm = Swarm(worker, box, cfg, bigger=bigger if extra.get("escalate") else None, ledger=ledger)
            res = await swarm.build(plan, lines, examples)
            files, critical = res.files, (critical or 0) + res.critical_tokens
            visible = {u.fn: u.ok for u in res.units.values()}
            row["stages"] = {u.fn: u.stage for u in res.units.values()}
            row["code"], row["verdicts"], final = res.code, dict(swarm.referee.verdicts), swarm.examples
        elif kind == "mono":
            code, chain = await mono(worker, box, cfg, plan, lines, examples, ledger, planned_steps(brief.id) if extra.get("steps") == "true" else None)
            critical = (critical or 0) + chain
            files, row["code"] = project_files(plan, code, cfg.db != "plain"), code
        elif kind == "raw":
            files = await raw(worker, box, cfg, plan, lines, examples, ledger, HOUSE_RULES)
            row["code"] = files
        else:
            files = reference_files(brief) if kind == "reference" else project_files(plan, {})
    except PlanFailed as e:
        files, row["plan_failed"] = project_files(BackendPlan(name="empty", entities=brief.plan().entities, operations=[]), {}), str(e)
    build_s = time.time() - t0
    if extra.get("tests") == "model" and "plan" not in extra:  # how many of the model's own cases does correct code pass?
        for key, some in (("cases", examples), ("cases_after", final)):
            if some is not None:
                rep = await check(box, reference_files(brief), plan, [(o, x) for o in plan.operations for x in some[o.fn]])
                row[key] = [sum(o.ok and o.got != "skipped" for o in rep.outcomes), len(rep.outcomes)]
                row[f"{key}_wrong"] = [o.fact for o in rep.outcomes if not o.ok]
    g = await grade(box, brief, files)
    if "plan" in row:
        row["open"] = await _open(box, brief, files, plan)
    return row | {"works": g.works, "units": g.units, "strong": g.strong, "base": g.base, "broken": g.broken, "visible": visible,
                  "tok_in": ledger.total("tok_in"), "tok_out": ledger.total("tok_out"), "calls": len(ledger.calls),
                  "tok_cached": ledger.total("tok_cached"),
                  "critical_tok": critical, "model_s": round(ledger.total("seconds"), 1), "wall_s": round(build_s, 1),
                  "by_role": _by_role(ledger)}


async def _open(box: Sandbox, brief: Brief, files: dict[str, str], plan: BackendPlan) -> dict:
    """The second score of an app that planned itself: names that the brief leaves open may differ. With our own plan both scores are the same."""
    g = await grade(box, brief, files, own=plan)
    return {"works": g.works, "units": g.units, "strong": g.strong, "base": g.base}


async def regrade(rows: list[dict]) -> list[dict]:
    """Both later scores for runs that were stored before there were any: with the second tests, and with other names allowed. No model is needed. The first
    score stays as it was, and a run whose first score comes out differently now is marked, because then the tests are not repeatable."""
    briefs, gate = {b.id: b for b in FRESH + NEW + SAID + TOLD + WILD + KEPT}, asyncio.Semaphore(4)
    async with Sandbox() as box:
        async def one(r: dict) -> dict:
            if "plan_failed" in r:
                return r | {"strong": r["units"]}  # nothing was built, so nothing can pass
            if r["arm"].split()[0] not in ("swarm", "mono") or "code" not in r or r["brief"] not in briefs:
                return r
            brief = briefs[r["brief"]]
            plan = BackendPlan.model_validate(r["plan"]) if "plan" in r else brief.plan()
            files = project_files(plan, r["code"], parse_arm(r["arm"])[1].db != "plain")
            async with gate:
                g = await grade(box, brief, files)
                extra = {"open": await _open(box, brief, files, plan)} if "plan" in r else {}
            changed = [fn for fn, bad in g.units.items() if bool(bad) != bool(r["units"].get(fn))]
            return r | {"strong": g.strong} | extra | ({"changed": changed} if changed else {})

        return list(await asyncio.gather(*[one(r) for r in rows]))


def _by_role(ledger: Ledger) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for c in ledger.calls:
        r = out.setdefault(f"{c.role}:{c.model}", [0, 0, 0])
        r[0], r[1], r[2] = r[0] + 1, r[1] + c.tok_in, r[2] + c.tok_out
    return out


async def run(arms: list[str], briefs: list[Brief], out: Path, worker: Model, manager: Model | None = None,
              bigger: Model | None = None, projects: int = 4) -> list[dict]:
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(x) for x in out.read_text().splitlines()] if out.exists() else []
    seen = {(r["arm"], r["brief"], r["worker"]) for r in rows}
    gate = asyncio.Semaphore(projects)
    async with Sandbox() as box:
        async def one(arm: str, brief: Brief) -> None:
            async with gate:
                r = await run_one(arm, brief, box, worker, manager or worker, bigger)
            rows.append(r)
            with out.open("a") as f:
                f.write(json.dumps(r, default=str) + "\n")

        for arm in dict.fromkeys(arms):  # one arm at a time, so narrow cells fill the cache that wide ones reuse
            await asyncio.gather(*[one(arm, b) for b in briefs if (arm, b.id, worker.name) not in seen])
            print(line(arm, worker.name, [r for r in rows if r["arm"] == arm and r["worker"] == worker.name]), flush=True)
    return rows


def summary(rows: list[dict]) -> dict:
    units = [not v for r in rows for v in r["units"].values()]
    n = len(rows) or 1
    cases = {k: [sum(r[k][i] for r in rows if k in r) for i in (0, 1)] for k in ("cases", "cases_after")}
    verdicts = Counter(k for r in rows for k, n in (r.get("verdicts") or {}).items() for _ in range(n))
    missed = sum(bool(v) and bool((r["visible"] or {}).get(k)) for r in rows for k, v in r["units"].items())
    later = {}
    for name, some in (("strong", rows), ("open", [r.get("open") or r for r in rows])):
        if all("strong" in r for r in some):
            later[name] = [sum(r["works"] and not any(r["strong"].values()) for r in some), sum(not v for r in some for v in r["strong"].values())]
    return {**cases, "later": later, "verdicts": dict(verdicts), "unseen": missed, "projects": len(rows), "works": sum(r["works"] for r in rows), "units": sum(units), "of": len(units),
            "tok_in": sum(r["tok_in"] for r in rows) / n, "tok_out": sum(r["tok_out"] for r in rows) / n,
            "critical": sum(r["critical_tok"] or r["tok_out"] for r in rows) / n, "calls": sum(r["calls"] for r in rows) / n}


def line(arm: str, model: str, rows: list[dict]) -> str:
    s = summary(rows)
    return (f"{model:22} {arm:58} works {s['works']}/{s['projects']}  endpoints {s['units']}/{s['of']}  "
            + "".join(f"({what}: {s['later'][k][0]}, {s['later'][k][1]})  " for k, what in (("strong", "stronger tests"), ("open", "and other names")) if k in s["later"])
            + f"in {s['tok_in']:.0f}  out {s['tok_out']:.0f}  longest chain {s['critical']:.0f}  calls {s['calls']:.1f}"
            + "".join(f"  {k.replace('_', ' ')} right {s[k][0]}/{s[k][1]}" for k in ("cases", "cases_after") if s[k][1])
            + f"  wrong but passed {s['unseen']}" + (f"  {s['verdicts']}" if s["verdicts"] else ""))


def plan_differences(want: BackendPlan, got: BackendPlan) -> list[str]:
    out = []
    mine = {e.name: {f.name: f for f in e.parsed()} for e in got.entities}
    for e in want.entities:
        a, b = {f.name: f for f in e.parsed()}, mine.get(e.name)
        if b is None:
            out.append(f"no table {e.name}")
            continue
        out += [f"{e.name}.{k}: {vars(b[k]) if k in b else 'missing'}, should be {vars(a[k]) if k in a else 'absent'}"
                for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k)]
    a, b = {o.fn: o for o in want.operations}, {o.fn: o for o in got.operations}
    out += [f"{'missing' if k in a else 'extra'} operation {k}" for k in sorted(a.keys() ^ b.keys())]
    out += [f"{k}.{q}: {getattr(b[k], q)}, should be {getattr(a[k], q)}" for k in sorted(a.keys() & b.keys())
            for q in ("on", "kind", "inputs", "lines", "uses") if (sorted if q == "inputs" else lambda x: x)(getattr(a[k], q)) != (sorted if q == "inputs" else lambda x: x)(getattr(b[k], q))]
    return out


async def plans(briefs: list[Brief], manager: Model, trained: bool, read: bool, backup: Model | None) -> list[dict]:
    """Planning alone: is every route served, by the right tables? `differs` leaves out bounds on fields the system sets, which change nothing."""
    async def one(b: Brief) -> dict:
        ledger, row, asked = Ledger(), {"brief": b.id, "broken": "", "differs": []}, copy.copy(manager)
        row["said"] = []

        async def ask(*a, **k):
            r = await manager.ask(*a, **k)
            row["said"].append(r.text)
            return r

        asked.ask = ask
        try:
            got = await make_plan(asked, b.lines(), ledger, trained=trained, read=read, backup=backup)
            row["differs"] = plan_differences(_plain(b.plan()), _plain(got))
            row["plan"] = plan_text(got)
        except PlanFailed as e:
            row["broken"] = str(e)
        return row | {"tok_in": ledger.total("tok_in"), "tok_out": ledger.total("tok_out"), "calls": [c.model for c in ledger.calls]}

    return list(await asyncio.gather(*[one(b) for b in briefs]))


def _plain(plan: BackendPlan) -> BackendPlan:
    """Fields in one spelling, without bounds on what no client can send."""
    def line(f: str) -> str:
        x = Field.parse(f)
        opts = [("required", x.required), ("unique", x.unique), ("readonly", x.readonly), (f"default {str(x.default).lower() if isinstance(x.default, bool) else x.default}", x.default is not None),
                (f"min {x.min}", x.min is not None and not x.readonly), (f"max {x.max}", x.max is not None and not x.readonly)]
        return " ".join([*f.split(" ")[:2], *(name for name, on in opts if on)])

    return BackendPlan(name=plan.name, entities=[e.model_copy(update={"fields": [line(f) for f in e.fields]}) for e in plan.entities],
                       operations=[o.model_copy(update={"inputs": [line(f) for f in o.inputs]}) for o in plan.operations])


def failures(row: dict, code: int = 900) -> list[str]:
    """What went wrong in one project, for reading."""
    out = [f"== {row['brief']} {row['broken'] or ''} {row.get('plan_failed', '')} {[k for k, v in row['base'].items() if v]}"]
    if "plan" in row:
        brief = next(b for b in DEV + VALID + HELDOUT + FRESH + NEW + SAID + TOLD + WILD + KEPT if b.id == row["brief"])
        out += [f"   plan: {x}" for x in plan_differences(brief.plan(), BackendPlan.model_validate(row["plan"]))]
    out += [f"   wrong case: {x[:400]}" for x in row.get("cases_after_wrong", [])]
    for fn, bad in row["units"].items():
        if bad:
            seen = (row.get("visible") or {}).get(fn)
            out += [f"-- {fn} ({'passed' if seen else 'failed'} its own checks): {bad}", str((row.get("code") or {}).get(fn))[:code]]
    return out


def missed(rows: list[dict]) -> list[str]:
    """Which operations go wrong, in how many runs of each arm, and how. The same fault in every arm points at the brief or the plan, not at a worker."""
    arms, by = list(dict.fromkeys(r["arm"].rpartition(" seed=")[0] for r in rows)), {}
    for r in rows:
        for fn, bad in r["units"].items():
            here = by.setdefault((r["brief"], fn), {"runs": Counter(), "wrong": Counter(), "how": Counter()})
            arm = r["arm"].rpartition(" seed=")[0]
            here["runs"][arm] += 1
            here["wrong"][arm] += bool(bad)
            here["how"][str(bad)[:300]] += bool(bad)
    out = [f"{i}: {arm}" for i, arm in enumerate(arms)]
    for (brief, fn), x in sorted(by.items(), key=lambda kv: -sum(kv[1]["wrong"].values())):
        if sum(x["wrong"].values()):
            out.append(f"{brief} {fn}  wrong " + " ".join(f"{x['wrong'][a]}/{x['runs'][a]}" for a in arms))
            out += [f"     {n}x {how}" for how, n in x["how"].most_common(3) if n]
    return out


def paired(rows: list[dict], one: str, other: str, draws: int = 10000) -> str:
    """The difference between two arms with a 95% interval. Briefs are drawn again as a whole, because the endpoints of one brief and the runs of
    one brief go right or wrong together: counting them one by one would make any difference look surer than it is."""
    got: dict[str, dict[tuple[str, str], tuple[int, int]]] = {one: {}, other: {}}
    for r in rows:
        name, _, seed = r["arm"].rpartition(" seed=")
        if name in got:
            got[name][(r["brief"], seed)] = (sum(not v for v in r["units"].values()), int(r["works"]))
    both = sorted(got[one].keys() & got[other].keys())
    if not both:
        return "no brief was scored with both arms"
    runs = len({seed for _, seed in both})
    diff: dict[str, list[float]] = {}
    for brief, seed in both:
        d = diff.setdefault(brief, [0.0, 0.0])
        for i in (0, 1):
            d[i] += (got[one][(brief, seed)][i] - got[other][(brief, seed)][i]) / runs
    r, out = random.Random(0), []
    for i, what in enumerate(("endpoints", "working apps")):
        each = [d[i] for d in diff.values()]
        sums = sorted(sum(r.choices(each, k=len(each))) for _ in range(draws))
        out.append(f"{what}: {sum(each):+.1f} per run, 95% interval {sums[int(draws * 0.025)]:+.1f} to {sums[int(draws * 0.975)]:+.1f}")
    return f"{len(diff)} briefs, {runs} runs each\n" + "\n".join(out)
