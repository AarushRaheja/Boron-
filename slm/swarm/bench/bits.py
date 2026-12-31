"""Saved runs as rows of 0 and 1, short enough to copy by hand: one row for each arm and seed, one digit for each endpoint in the order of the first line.

    python -m slm.swarm.bench.bits RESULTS...
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

if __name__ == "__main__":
    for file in sys.argv[1:]:
        rows = [r for r in map(json.loads, Path(file).read_text().splitlines()) if "units" in r]
        fns = {r["brief"]: list(r["units"]) for r in rows}
        print(Path(file).stem, " ".join(f"{b}:{','.join(f)}" for b, f in sorted(fns.items())))
        for worker, arm in dict.fromkeys((r["worker"], r["arm"]) for r in rows):
            mine = {r["brief"]: r for r in rows if r["arm"] == arm and r["worker"] == worker}
            for test in ("units", "strong"):
                print(test, worker, arm, " ".join("".join("?" if b not in mine or test not in mine[b] else "0" if mine[b][test].get(fn, "x") else "1" for fn in f)
                                                    for b, f in sorted(fns.items())), sep=" | ")
