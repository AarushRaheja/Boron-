"""Reads the results of complete systems wherever they are and picks the best, so that a chain of runs needs nobody in between.

    python -m slm.swarm.bench.pick FOLDER ...            the table, best first
    python -m slm.swarm.bench.pick FOLDER ... --env      BEST=T2:small LAPTOP=T2:small TRAINED=T2, for a shell

A result is <training>-<system>[-rN]/<system>-<briefs>.jsonl, as kaggle_relay.sh leaves it. The score is the share of rules that are right: the exact briefs by
exact names, the ones in everyday words with other names allowed. Rounds are averaged. Only systems that saw nearly all apps of both sets can win.
The exam (`sealed`) has a table of its own and never decides anything.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from collections import defaultdict
from pathlib import Path

APPS = {"fresh": 20, "said": 8, "sealed": 20, "sealed_said": 20}
NEEDS_27B = {"team", "team27"}
FIELD = {"fresh": "strong", "said": "open_strong", "sealed": "strong", "sealed_said": "open_strong"}


def read(folders: list[Path]) -> dict[str, dict[str, dict[str, dict]]]:
    """By training:system, set and round. The same file can be there twice, in an attached output and in its zip's folder."""
    out: dict = defaultdict(lambda: defaultdict(dict))
    for folder in folders:
        for f in sorted(Path(at, x) for at, _, names in os.walk(folder, followlinks=True) for x in names if x.endswith(".jsonl")):  # Kaggle may link its inputs
            where, what = re.fullmatch(r"(\w+)-(\w+?)(?:-r(\d+))?", f.parent.name), re.fullmatch(r"(\w+)-(\w+)", f.stem)
            if not where or not what or what[1] != where[2] or what[2] not in APPS:
                continue
            rows = {}
            for line in f.read_text().splitlines():
                try:
                    r = json.loads(line)
                    rows[r["brief"]] = r
                except (ValueError, KeyError):
                    continue
            good = out[f"{where[1]}:{where[2]}"][what[2]]
            if len(rows) > len(good.get(where[3] or "1", {})):
                good[where[3] or "1"] = rows
    return out


def score(rounds: dict[str, dict], briefs: str) -> dict:
    rows = [r for x in rounds.values() for r in x.values()]
    rules = [not v for r in rows for v in r[FIELD[briefs]].values()]
    return {"right": sum(rules), "rules": len(rules), "whole": sum(not any(r[FIELD[briefs]].values()) for r in rows), "apps": len(rows), "rounds": len(rounds),
            "tokens": round(sum(r["tok_out"] for r in rows) / max(1, len(rows))), "full": bool(rounds) and min(map(len, rounds.values())) >= .9 * APPS[briefs]}


def rank(found: dict, sets: tuple[str, str] = ("fresh", "said")) -> list[tuple[str, float, dict[str, dict]]]:
    table = []
    for name, by_set in found.items():
        got = {b: score(by_set[b], b) for b in sets if by_set.get(b)}
        if got:
            # every rule counts the same, however many rounds a set had
            weight = {b: APPS[b] for b in got}
            table.append((name, sum(weight[b] * g["right"] / max(1, g["rules"]) for b, g in got.items()) / sum(weight.values()), got))
    return sorted(table, key=lambda x: (-(len(x[2]) == len(sets) and all(g["full"] for g in x[2].values())), -round(x[1], 4), sum(g["tokens"] for g in x[2].values())))


def show(table: list, title: str) -> None:
    if table:
        print(f"{title}\n{'':16}{'share':>7}   exact: rules, whole apps   everyday: rules, whole apps   tokens   rounds")
    for name, share, got in table:
        cells = [f"{g['right']}/{g['rules']}, {g['whole']}/{g['apps']}" for g in got.values()]
        whole = len(got) == 2 and all(g["full"] for g in got.values())
        print(f"{name:16}{share:7.1%}   " + "   ".join(f"{c:>24}" for c in cells) + f"   {next(iter(got.values()))['tokens']:6}   {next(iter(got.values()))['rounds']}{'' if whole else '   not complete'}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("folders", nargs="+", type=Path), p.add_argument("--env", action="store_true")
    a = p.parse_args()
    found = read(a.folders)
    table = rank(found)
    if a.env:
        best = [n for n, _, got in table if len(got) == 2 and all(g["full"] for g in got.values())] or [n for n, *_ in table] or ["T2:small"]
        laptop = [n for n in best if n.split(":")[1] not in NEEDS_27B] or ["T2:small"]
        trained = [n.split(":")[0] for n in best if n[0] == "T"] or ["T2"]
        print(f"BEST={best[0]} LAPTOP={laptop[0]} TRAINED={trained[0]}")
        return
    show(table, "Studied apps")
    show(rank(found, ("sealed", "sealed_said")), "\nExam apps")


if __name__ == "__main__":
    main()
