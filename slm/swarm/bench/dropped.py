"""Code that passes the first hidden test of a rule and fails the second, to read by hand: is it really wrong?

    python -m slm.swarm.bench.dropped RESULTS [how many characters of code]
"""

import json
import sys
from collections import defaultdict
from pathlib import Path


def dropped(rows: list[dict]) -> dict[tuple[str, str], list[tuple[str, str]]]:
    """(brief, rule) -> (what the second test said, code) of every run where only that one fails, each answer once."""
    out = defaultdict(list)
    for r in rows:
        for fn, bad in r.get("strong", {}).items():
            if bad and not r["units"][fn] and (bad, r["code"][fn]) not in out[r["brief"], fn]:
                out[r["brief"], fn].append((bad, r["code"][fn]))
    return {k: v for k, v in out.items() if v}


if __name__ == "__main__":
    rows = [json.loads(x) for x in Path(sys.argv[1]).read_text().splitlines()]
    size = int(sys.argv[2]) if len(sys.argv) > 2 else 1200
    count = defaultdict(int)
    for r in rows:
        for fn, bad in r.get("strong", {}).items():
            count[r["brief"], fn] += bool(bad and not r["units"][fn])
    for key, some in sorted(dropped(rows).items(), key=lambda x: -count[x[0]]):
        print(f"== {' '.join(key)}: {count[key]} runs\n{some[0][0][:300]}\n{some[0][1][:size]}")
