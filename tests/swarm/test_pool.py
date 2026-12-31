"""The rows that trained versions of the model learn from."""

import importlib.util
from pathlib import Path

from slm.swarm.bench.pipeline import SPECIALISTS
from slm.swarm.train.pool import HELD, app, compare, groups, rows
from slm.swarm.worker import extract_all

HERE = Path(__file__).parents[2]


def attempt(task, wrong=""):
    code = {**task.gold, **({wrong: task.gold[wrong] + "\n    # wrong"} if wrong else {})}
    return {"text": "", "thought": "I read the rule.", "code": code, "wrong": {o.fn: "it is wrong" if o.fn == wrong else "" for o in task.plan.operations}, "out": 1, "cut": False}


def pool(seeds):
    out = []
    for s in seeds:
        task, _ = app(s)
        out.append({"seed": s, "rules": len(task.plan.operations), "steps": {}, "tries": [attempt(task), attempt(task, task.plan.operations[-1].fn)]})
    return out


def test_rows_hold_right_code_and_never_a_held_back_app():
    got = rows(pool([*range(12), HELD, HELD + 1]), [])
    assert len(got["coder"]) == len(got["pairs"]) == 12
    for r in got["coder"]:
        task, _ = app(r["seed"])
        assert r["seed"] < HELD and r["thinking"] and set(extract_all(task.plan, r["messages"][-1]["content"])) == {o.fn for o in task.plan.operations}
    assert all(p["chosen"] != p["rejected"] for p in got["pairs"])


def test_specialists_get_only_apps_of_their_own_group():
    got = rows(pool(range(24)), [])
    assert sum(len(got[k]) for k in SPECIALISTS) == sum(len(groups(app(s)[0])) == 1 for s in range(24)) > 12
    for part, line in SPECIALISTS.items():
        assert all(groups(app(r["seed"])[0]) == {part} and r["messages"][0]["content"].endswith(line) for r in got[part])


def test_an_app_only_solved_with_a_hint_teaches_the_answer_but_not_the_reasoning_about_the_hint():
    task, _ = app(1)
    fn = task.plan.operations[-1].fn
    got = rows([{"seed": 1, "steps": {}, "tries": [attempt(task, fn)]}], [{"seed": 1, "tries": [attempt(task)]}])
    assert got["coder"][0]["hinted"] and got["coder"][0]["thinking"] == "" and "hint" not in got["coder"][0]["messages"][1]["content"].lower()


def test_tester_rows_need_three_true_examples_and_a_catch():
    task, _ = app(0)
    fn = task.plan.operations[0].fn
    case = {"tables": {}, "id": 1, "input": {}, "status": 200, "answer": {"a": 1}, "after": {}}
    good = {"text": "", "thought": "", "found": 3, "cases": [case] * 3, "right": [True] * 3, "catches": 1, "wrong codes": 1}
    assert len(rows([], [], [{"seed": 0, "tests": {fn: [good]}}])["tester"]) == 1
    for worse in ({"right": [True, True, False]}, {"catches": 0}, {"found": 4}, {"right": []}):
        assert not rows([], [], [{"seed": 0, "tests": {fn: [good | worse]}}])["tester"]


def test_compare_counts_only_apps_that_both_finished():
    a, b = pool([0, 1, 2]), pool([1, 2, 3])
    b[0]["tries"].reverse()  # the wrong try comes first now
    got = compare(a, b)
    assert got["apps"] == 2 and got["lost"] == 1 and got["won"] == 0 and got["rules right before"] == got["rules"] == got["after"] + 1


class Letters:
    """Stands in for the tokenizer: one token per character."""

    def apply_chat_template(self, m, **_):
        return "".join(x["content"] for x in m)

    def __call__(self, text, **_):
        return {"input_ids": [ord(c) for c in text]}


def test_a_pair_teaches_only_the_answers_and_is_dropped_whole_when_one_side_is_too_long():
    spec = importlib.util.spec_from_file_location("oss", HERE / "slm/swarm/train/oss.py")
    oss = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(oss)
    row = {"prompt": [{"role": "user", "content": "ask"}], "chosen": {"content": "yes"}, "rejected": {"content": "no" * 50}, "chosen_thinking": "hm"}
    got, dropped = oss.pairs(Letters(), [row], 1000)
    assert dropped == 0 and [s["labels"][:3] for s in got[0]["sides"]] == [[-100] * 3] * 2 and got[0]["sides"][0]["labels"][3] != -100
    assert oss.pairs(Letters(), [row], 120) == ([], 1)


def test_right_rules_from_different_tries_make_one_right_answer_without_reasoning():
    seed = next(s for s in range(50) if len(app(s)[0].plan.operations) == 2)
    task, _ = app(seed)
    one, two = (o.fn for o in task.plan.operations)
    got = rows([{"seed": seed, "steps": {}, "tries": [attempt(task, one), attempt(task, two)]}], [])
    assert len(got["coder"]) == 1 and got["coder"][0]["thinking"] == ""
    assert all(task.gold[fn].strip() in got["coder"][0]["messages"][-1]["content"] for fn in (one, two))
    assert not rows([{"seed": seed, "steps": {}, "tries": [attempt(task, one)] * 2}], [])["coder"]
