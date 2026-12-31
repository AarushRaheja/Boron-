import datetime
import re

from slm.swarm.bench.examples import sound
from slm.swarm.bench.fresh_more import FRESH
from slm.swarm.bench.pipeline import BLOCKS, STAGES, SYSTEMS, label
from slm.swarm.board import rule_text


def test_the_proven_patterns_hold():
    d = datetime.date
    space = {"datetime": datetime, "later": d(2026, 3, 1), "earlier": d(2026, 2, 27), "day": d(2026, 1, 31), "n": 1, "a": 7, "b": 2, "p": 15,
             "rows": [{"id": 1, "n": 1, "name": "b", "day": d(2026, 1, 1)}, {"id": 2, "n": 3, "name": "c", "day": d(2026, 1, 1)}, {"id": 3, "n": 1, "name": "a", "day": d(2025, 1, 1)}],
             "a_start": 1, "a_end": 3, "b_start": 3, "b_end": 5}
    want = {"(later - earlier).days": 2, "day + datetime.timedelta(days=n)": d(2026, 2, 1), "a_start <= b_end and b_start <= a_end": True, "-(-a // b)": 4, "a * p // 100": 1}
    for text, value in want.items():
        assert text in BLOCKS and eval(text, dict(space)) == value
    by = re.search(r"sorted\(rows.*\)", BLOCKS).group()
    assert [r["id"] for r in eval(by, dict(space))] == [2, 3, 1]
    last = re.search(r"max\(rows.*default=None\)", BLOCKS).group()
    assert eval(last, dict(space))["id"] == 2 and eval(last, space | {"rows": []}) is None


def test_every_system_names_real_options():
    assert all(x in STAGES[k] for opts in SYSTEMS.values() for k, x in opts.items())


def test_every_rule_has_one_specialist():
    got = {label(o, rule_text(o, b.lines())) for b in FRESH for o in b.plan().operations}
    assert got == {"action", "list", "amount"}


def test_an_example_that_never_reaches_the_rule_is_dropped():
    b = next(b for b in FRESH if b.id == "stamps")
    op, case = b.plan().op("guest_buy"), {"tables": {"guests": [{"id": 1, "name": "A", "stamps": 9, "free": 0}]}, "id": 1, "input": {"cups": 1}, "status": 200, "answer": {"id": 1, "free": 1}}
    assert sound(b.plan(), op, dict(case))
    assert not sound(b.plan(), op, case | {"input": {"cups": 0}, "status": 400})


def test_inputs_in_a_url_come_back_when_the_manager_forgets_them():
    from slm.swarm.manager import _in_url
    line = "GET /api/crossings/sailings?port=&day= lists crossings to that port."
    assert _in_url(line, ["port text required"], ["port text required", "day date required"]) == ["day date required"]
    assert _in_url("POST /api/crossings/{id}/board with its plate. Is it full?", [], []) == []
    assert _in_url("GET /api/songs/find?part= lists songs. The part is optional.", [], []) == ["part text"]


def test_the_best_system_is_picked_from_what_the_runs_left(tmp_path):
    import json

    from slm.swarm.bench.pick import rank, read
    for name, system, wrong, apps in (("T2-small", "small", 1, 20), ("T2-small-r2", "small", 1, 20), ("none-lean", "lean", 2, 20), ("T1-team27", "team27", 0, 5)):
        (tmp_path / name).mkdir()
        for briefs, n in (("fresh", apps), ("said", 8)):
            rows = [{"brief": f"a{i}", "strong": {"f": "bad" if i < wrong else ""}, "open_strong": {"f": "bad" if i < wrong else ""}, "tok_out": 10} for i in range(n)]
            (tmp_path / name / f"{system}-{briefs}.jsonl").write_text("\n".join(map(json.dumps, rows)))
    table = rank(read([tmp_path]))
    assert [x[0] for x in table] == ["T2:small", "none:lean", "T1:team27"]  # one that saw few apps never wins
    assert table[0][2]["fresh"]["rounds"] == 2


def test_pick_follows_links(tmp_path):
    """Kaggle can show an attached output as a link, and every earlier score has to count."""
    from slm.swarm.bench.pick import read
    at = tmp_path / "run" / "results-2" / "T2-lean"
    at.mkdir(parents=True)
    (at / "lean-fresh.jsonl").write_text('{"brief": "a", "strong": {}, "open_strong": {}, "tok_out": 1}\n')
    (tmp_path / "input").mkdir()
    (tmp_path / "input" / "boron-2").symlink_to(tmp_path / "run")
    assert "T2:lean" in read([tmp_path / "input"])
