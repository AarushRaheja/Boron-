"""Which endpoints were right, per seed, one line for each arm and endpoint: first the first hidden tests, then with the second ones.

    python -m slm.swarm.bench.table RESULTS...
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path


def table(rows: list[dict]) -> list[str]:
    cells: dict[tuple[str, str, str, str], dict[int, str]] = {}
    for r in rows:
        if "units" not in r:
            continue
        seed = int((re.search(r" seed=(\d+)", r["arm"]) or [0, 0])[1])
        arm = re.sub(r" seed=\d+", "", r["arm"])
        for fn, bad in r["units"].items():
            strong = r.get("strong")
            cells.setdefault((r.get("worker", ""), arm, r["brief"], fn), {})[seed] = ("0" if bad else "1") + ("?" if strong is None else "0" if strong[fn] else "1")
    return [" | ".join((*key, " ".join(f"{s}:{got[s]}" for s in sorted(got)))) for key, got in sorted(cells.items())]


if __name__ == "__main__":
    for file in sys.argv[1:]:
        for line in table([json.loads(x) for x in Path(file).read_text().splitlines()]):
            print(f"{Path(file).stem} | {line}")
