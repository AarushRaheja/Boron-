"""`slm swarm`: build a backend from a brief, run the benchmark, summarise results."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import typer

app = typer.Typer(no_args_is_help=True, add_completion=False, help="Backends built by a swarm of small models.")
URL = typer.Option("http://127.0.0.1:8080", help="OpenAI-compatible server (llama.cpp, vLLM, Ollama). SLM_SWARM_KEY is sent if set.")


@app.command()
def build(brief: Path, out: Path = typer.Option(Path("out/swarm/app"), help="Where to write the project."),
          worker: str = typer.Option("worker", help="Model name of the workers."), url: str = URL,
          manager: str = typer.Option("", help="Model that plans. Default: the worker."),
          manager_url: str = typer.Option("", help="Its server. Default: the workers' server."),
          bigger: str = typer.Option("", help="Model for what the workers can't solve."), bigger_url: str = "",
          drafts: int = typer.Option(3, help="Drafts of the whole project, 0 to give every operation its own worker from the start."),
          tests: bool = typer.Option(False, help="The manager also writes test cases. Costs about five times the tokens and small models gain nothing from it."),
          width: int = 1, level: str = "board", repairs: int = 3,
          trained: bool = typer.Option(False, help="The workers use a LoRA made by `slm swarm train`."),
          manager_trained: bool = typer.Option(False, help="So does the manager.")) -> None:
    """Turn a numbered brief into a running FastAPI and Postgres project."""
    from slm.swarm.engine import Swarm, SwarmConfig
    from slm.swarm.manager import make_plan, split_brief, write_examples
    from slm.swarm.model import Ledger, Model
    from slm.swarm.sandbox import Sandbox
    from slm.swarm.scaffold import write_project

    async def go() -> bool:
        lines, ledger = split_brief(brief.read_text()), Ledger()
        w = Model(worker, url)
        m = Model(manager or worker, manager_url or url) if manager or manager_url else w
        b = Model(bigger, bigger_url or url) if bigger else None
        plan = await make_plan(m, lines, ledger, trained=manager_trained, backup=w)
        typer.echo(f"Plan: {len(plan.entities)} tables, {len(plan.operations)} operations")
        got = await asyncio.gather(*[write_examples(m, plan, o, lines, ledger, manager_trained, w) for o in plan.operations if tests])
        cases = {o.fn: x for o, x in zip(plan.operations, got, strict=False)}
        async with Sandbox() as box:
            cfg = SwarmConfig(width=width, level=level, repairs=repairs, trust_examples=False, trained=trained,
                              together=drafts > 0, drafts=max(drafts, 1))
            swarm = Swarm(w, box, cfg, bigger=b, ledger=ledger)
            res = await swarm.build(plan, lines, cases)
        for u in res.units.values():
            n = len(swarm.examples.get(u.fn, []))
            word = "FAIL" if not u.ok else "ok  " if n else "ran "  # it passed the free checks, but no test case says the answer is right
            typer.echo(f"  {word} {u.fn} ({u.stage}, {u.tries} tries, {n} test cases)")
            for f in u.facts[:2]:
                typer.echo(f"       {f}")
        if tests and (loose := [u.fn for u in res.units.values() if u.ok and not swarm.examples.get(u.fn)]):
            typer.echo(f"Read these yourself, no usable test case was left for them: {', '.join(loose)}")
        if not tests:
            typer.echo("No test cases were written: every rule was run on made-up situations, which finds crashes, forgotten steps and wrong shapes, "
                       "not every wrong number.")
        write_project(res.files, out)
        typer.echo(f"{len(ledger.calls)} calls, {ledger.total('tok_in'):.0f} tokens in, {ledger.total('tok_out'):.0f} out. Project: {out}")
        return res.ok

    raise typer.Exit(0 if asyncio.run(go()) else 1)


@app.command()
def bench(arm: list[str] = typer.Option([], help="Such as 'swarm width=4 level=board repairs=1', see slm/swarm/bench/run.py."),
          grid: list[str] = typer.Option([], help="A named set of arms: communication, retry, alone, end-to-end."),
          knobs: str = typer.Option("", help="Added to every arm, such as 'trained=true'."),
          worker: str = "worker", url: str = URL, manager: str = "", manager_url: str = "", bigger: str = "",
          bigger_url: str = "", briefs: str = typer.Option("dev", help="dev, valid, heldout, fresh, new, told, said, wild, kept or names of briefs, separated by commas."),
          out: Path = Path("out/swarm/results.jsonl"), projects: int = 4, parallel: int = 8,
          cache: Path = Path("out/swarm/cache")) -> None:
    """Score arms with the hidden tests."""
    from slm.swarm.bench.dev import DEV
    from slm.swarm.bench.fresh_more import FRESH
    from slm.swarm.bench.heldout import HELDOUT
    from slm.swarm.bench.new import NEW, SAID
    from slm.swarm.bench.told import TOLD
    from slm.swarm.bench.wild import KEPT, WILD
    from slm.swarm.bench.run import GRIDS, run
    from slm.swarm.bench.valid import VALID
    from slm.swarm.model import Model

    names, groups = briefs.split(","), {"dev": DEV, "valid": VALID, "heldout": HELDOUT, "fresh": FRESH, "new": NEW, "said": SAID, "told": TOLD, "wild": WILD, "kept": KEPT}
    chosen = [b for g, some in groups.items() for b in some if g in names or b.id in names]

    async def go() -> None:
        def model(name: str, at: str) -> Model:
            return Model(name, at or url, parallel=parallel, cache=cache)

        await run([f"{a} {knobs}".strip() for a in [*arm, *(a for g in grid for a in GRIDS[g])]], chosen, out, model(worker, url), model(manager, manager_url) if manager else None,
                  model(bigger, bigger_url) if bigger else None, projects)

    asyncio.run(go())


@app.command()
def plans(briefs: str = "told", manager: str = "manager", url: str = URL, trained: bool = True, read: bool = True, backup: str = "", backup_url: str = "",
          show: bool = typer.Option(False, help="Print every plan that differs, which makes its brief a tuning brief.")) -> None:
    """Score planning alone, without building anything."""
    from slm.swarm.bench import run as bench_run
    from slm.swarm.bench.dev import DEV
    from slm.swarm.bench.fresh_more import FRESH
    from slm.swarm.bench.heldout import HELDOUT
    from slm.swarm.bench.new import NEW, SAID
    from slm.swarm.bench.told import TOLD
    from slm.swarm.bench.wild import KEPT, WILD
    from slm.swarm.bench.valid import VALID
    from slm.swarm.model import Model

    groups = {"old": DEV + VALID + HELDOUT + FRESH, "dev": DEV, "valid": VALID, "heldout": HELDOUT, "fresh": FRESH, "new": NEW, "said": SAID, "told": TOLD, "wild": WILD, "kept": KEPT}
    chosen = [b for g in briefs.split(",") for b in groups[g]]
    rows = asyncio.run(bench_run.plans(chosen, Model(manager, url, cache=None), trained, read, Model(backup, backup_url or url, cache=None) if backup else None))
    exact, broken = sum(not r["broken"] and not r["differs"] for r in rows), sum(bool(r["broken"]) for r in rows)
    lost = sum(any("missing operation" in d or "no table" in d for d in r["differs"]) for r in rows)
    typer.echo(f"{briefs}: exact {exact}/{len(rows)}, no plan {broken}, a table or operation missing {lost}, tokens in {sum(r['tok_in'] for r in rows) / len(rows):.0f} "
               f"out {sum(r['tok_out'] for r in rows) / len(rows):.0f}")
    for r in rows if show else []:
        if r["broken"] or r["differs"]:
            typer.echo(f"== {r['brief']} {r['calls']} {r['broken']}\n" + "\n".join([*r["differs"], r.get("plan", ""), *(f"answer: {' | '.join(x.splitlines())}" for x in r["said"])]))


@app.command()
def report(files: list[Path], why: bool = typer.Option(False, help="Also show every failed operation, its code, and where a plan differs."),
           arm: str = typer.Option("", help="Only arms containing this text."), code: int = typer.Option(900, help="Characters of code to show."),
           mean: bool = typer.Option(False, help="Put the seeds of an arm on one line.")) -> None:
    """One line per model and arm."""
    from slm.swarm.bench.run import failures, line

    groups: dict[tuple, list[dict]] = {}
    seen = set()
    for f in files:
        for x in f.read_text().splitlines():
            r = json.loads(x)
            if arm not in r["arm"] or (key := (f, r["arm"], r["brief"], r["worker"])) in seen:
                continue
            seen.add(key)
            name = re.sub(r" seed=\d+", "", r["arm"]) if mean else r["arm"]
            groups.setdefault((r["worker"], name), []).append(r)
    for (model, name), rows in groups.items():
        typer.echo(line(name, model, rows))
        if why:
            typer.echo("\n".join(x for r in rows for x in failures(r, code)))


@app.command()
def regrade(file: Path, out: Path) -> None:
    """Score stored runs again: with the second hidden tests, and with other names allowed where the brief leaves them open. Needs no model."""
    from slm.swarm.bench.run import regrade as again

    rows = asyncio.run(again([json.loads(x) for x in file.read_text().splitlines()]))
    typer.echo(f"{len(rows)} runs, {sum('changed' in r for r in rows)} whose first score came out differently")
    out.write_text("".join(json.dumps(r, default=str) + "\n" for r in rows))


@app.command()
def compare(file: Path, one: str, other: str) -> None:
    """Is the first arm really better than the second, on the same briefs and seeds? Name arms in full, without the seed."""
    from slm.swarm.bench.run import paired

    typer.echo(paired([json.loads(x) for x in file.read_text().splitlines()], one, other))


@app.command()
def missed(files: list[Path], arm: str = typer.Option("", help="Only arms containing this text.")) -> None:
    """Which operations go wrong most, in which arms, and how. Turns the briefs it shows into tuning briefs."""
    from slm.swarm.bench.run import missed as sort_out

    rows = [json.loads(x) for f in files for x in f.read_text().splitlines()]
    typer.echo("\n".join(sort_out([r for r in rows if arm in r["arm"]])))


@app.command("train-data")
def train_data(out: Path = Path("out/swarm/train.jsonl"), rules: int = 5000, start: int = 0, tries: int = 2,
               check: int = typer.Option(-1, help="Run only the first N rules. Default: all."),
               manager: bool = typer.Option(False, help="Make plans and test cases, to train the manager, instead of code."),
               model: str = typer.Option("", help="The model to be trained: its real failures become repair examples."), url: str = URL,
               trained: bool = typer.Option(False, help="That model is an adapter from an earlier round."),
               own: bool = typer.Option(False, help="Teach the model its own passing answers, and the solution only where it has none.")) -> None:
    """Make practice rules with solutions that were run and checked."""
    from slm.swarm.model import Model
    from slm.swarm.train.data import build as make_data

    async def go() -> None:
        from slm.swarm.train.data import build_manager

        if manager:
            typer.echo(json.dumps(await build_manager(out, range(start, start + rules), check=None if check < 0 else check)))
            return
        m = Model(model, url, parallel=16) if model else None
        typer.echo(json.dumps(await make_data(out, range(start, start + rules), m, tries, check=None if check < 0 else check, trained=trained, own=own)))

    asyncio.run(go())


@app.command("train")
def train_cmd(base: str, out: Path, data: Path = Path("out/swarm/train.jsonl"), epochs: int = 1, rank: int = 32, lr: float = 1e-4,
              minutes: float = typer.Option(0, help="Stop at this wall time."),
              short_prompt: bool = typer.Option(True, help="Train on the short instructions; run with trained=true then."),
              four_bit: bool = typer.Option(False, help="QLoRA: the base in 4 bits. Fits a 7B on a 16 GB GPU, needs bitsandbytes."),
              resume: Path | None = typer.Option(None, help="Go on training this adapter."),
              micro: int = typer.Option(4, help="Examples per backward pass. Lower it if memory runs out.")) -> None:
    """Train a worker LoRA on one GPU. Needs torch, transformers and peft."""
    from slm.swarm.train.lora import train

    typer.echo(json.dumps(train(data, base, out, epochs=epochs, rank=rank, lr=lr, minutes=minutes, short_prompt=short_prompt,
                                four_bit=four_bit, micro=micro, resume=resume)))
