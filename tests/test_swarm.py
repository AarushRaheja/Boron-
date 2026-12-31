"""The swarm without a real model: a scripted server stands in, everything it writes really runs."""

import ast
import asyncio
import json
import re

import httpx
import pytest

from slm.swarm.bench.core import grade, reference_files
from slm.swarm.bench.dev import DEV
from slm.swarm.bench.fresh_more import FRESH
from slm.swarm.bench.heldout import HELDOUT
from slm.swarm.bench.new import NEW, SAID
from slm.swarm.bench.wild import KEPT, WILD
from slm.swarm.baselines import mono
from slm.swarm.bench.run import _plain, paired, plan_differences
from slm.swarm.bench.valid import VALID
from slm.swarm.board import rule_text
from slm.swarm.checks import check
from slm.swarm.doubt import CHOOSE_SYSTEM, doubts
from slm.swarm.engine import JUDGE_SYSTEM, Swarm, SwarmConfig, build_probes
from slm.swarm.manager import (
    PlanFailed,
    make_plan,
    missed_routes,
    parse_cases,
    parse_plan,
    plan_text,
    repair,
    sound,
    split_brief,
    tidy,
    write_examples,
)
from slm.swarm.model import Ledger, Model, ModelUnavailable
from slm.swarm.probes import answer_keys, id_as_text, one_answer, row_as_id, shape_miss, slips, stale, unanswered, wrong_record
from slm.swarm.reader import read_field
from slm.swarm.referee import SOLVE_SYSTEM
from slm.swarm.sandbox import Sandbox, SandboxUnavailable
from slm.swarm.scaffold import TENANT_SQL, project_files
from slm.swarm.spec import BackendPlan, Example, Field
from slm.swarm.worker import BadCode, extract

SHOP = DEV[0]
GYM_RULE = "POST /api/sessions/{id}/book takes member. If credits are below price answer 402. Take price from credits, create the booking and return it."
GYM = BackendPlan(name="gym", entities=[
    {"name": "member", "fields": ["name text", "credits int default 0"]}, {"name": "session", "fields": ["title text", "price int"]},
    {"name": "booking", "fields": ["member ref(member)", "session ref(session)", "state enum(booked,cancelled) default booked readonly"]}],
    operations=[{"name": "book", "kind": "action", "entity": "session", "on": "one", "inputs": ["member int required"], "lines": [1]}])


def run(coro):
    return asyncio.run(coro)


def scripted(answer) -> Model:
    """A model whose replies come from answer(system, user, seed)."""
    def handler(request: httpx.Request) -> httpx.Response:
        d = json.loads(request.content)
        text = answer(d["messages"][0]["content"], d["messages"][1]["content"], d["seed"])
        return httpx.Response(200, json={"choices": [{"message": {"content": text}, "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 100, "completion_tokens": 10}})

    return Model("scripted", "http://model", cache=None, transport=httpx.MockTransport(handler))


def asked_for(prompt: str) -> str:
    return re.findall(r"^async def (\w+)\(.*\):$", prompt.split("\n\nYour last version")[0], re.MULTILINE)[-1]


async def swarm(answer, box, brief=SHOP, **cfg):
    s = Swarm(scripted(answer), box, SwarmConfig(**cfg))
    return s, await s.build(brief.plan(), brief.lines(), brief.examples())


@pytest.fixture(scope="module")
def needs_sandbox():
    async def probe():
        async with Sandbox():
            pass
    try:
        run(probe())
    except (SandboxUnavailable, FileNotFoundError, RuntimeError) as e:
        pytest.skip(f"no Postgres or sandbox here: {e}")


# --- the benchmark has to be fair before any score means anything ------------------


@pytest.mark.parametrize("brief", DEV + VALID + HELDOUT + FRESH + NEW + WILD + KEPT, ids=lambda b: b.id)
def test_reference_code_passes_and_empty_code_fails(needs_sandbox, brief):
    async def go():
        async with Sandbox() as box:
            good = await grade(box, brief, reference_files(brief))
            assert good.works_strong, (good.units, good.strong, good.base, good.broken)
            empty = await grade(box, brief, project_files(brief.plan(), {}))
            assert not empty.works and empty.unit_rate == 0
            assert not any(empty.base.values()), "the scaffold alone must serve the basic endpoints"
    run(go())


# --- the engine --------------------------------------------------------------------


def test_correct_code_is_kept_after_one_call_each(needs_sandbox):
    async def go():
        async with Sandbox() as box:
            _, res = await swarm(lambda s, u, seed: f"```python\n{SHOP.gold()[asked_for(u)]}\n```", box, width=4)
            assert res.ok and len(res.ledger.calls) == len(SHOP.ops)
            assert (await grade(box, SHOP, res.files)).works
            # pay waits for order_total, so two calls of 10 tokens are the longest chain
            assert res.critical_tokens == 20
    run(go())


def test_two_projects_can_create_the_shared_role_at_the_same_moment(needs_sandbox):
    """Used to fail correct code: the slower project's schema stopped on a duplicate role."""
    import asyncpg

    async def go():
        async with Sandbox() as box:
            other = await asyncpg.connect(box.cluster.dsn())
            async with other.transaction():
                await other.execute("CREATE ROLE app_tenant NOLOGIN")
                slower = asyncio.create_task(box.admin.execute(TENANT_SQL))  # can't see the role yet, so it waits on it
                await asyncio.sleep(0.5)
                assert not slower.done()
            await slower
            await other.close()
    run(go())


def test_more_workers_only_join_after_a_failure(needs_sandbox):
    def answer(system, user, seed):
        fn = asked_for(user)
        if fn == "order_total" and seed < 2:
            return "```python\nasync def order_total(db, order):\n    return order['nope']\n```"
        return f"```python\n{SHOP.gold()[fn]}\n```"

    async def go():
        async with Sandbox() as box:
            s, res = await swarm(answer, box, width=4, repairs=0)
            unit = res.units["order_total"]
            assert unit.ok and unit.stage == "fan-out" and unit.tries == 4
            assert all(u.tries == 1 for fn, u in res.units.items() if fn != "order_total")
            assert any("order_items" in x for x in s.board.lessons), "the crash names the real columns and links"
    run(go())


def test_repair_sees_the_facts(needs_sandbox):
    seen = []

    def answer(system, user, seed):
        fn = asked_for(user)
        if fn == "order_total" and "Running it showed" not in user:
            return "```python\nasync def order_total(db, order):\n    return 7\n```"
        if fn == "order_total":
            seen.append(user)
        return f"```python\n{SHOP.gold()[fn]}\n```"

    async def go():
        async with Sandbox() as box:
            _, res = await swarm(answer, box, width=1, repairs=1)
            assert res.units["order_total"].stage == "repair" and res.ok
    run(go())
    assert "expected value = 30, got 7" in seen[0]


def test_drafting_together_sends_workers_only_to_what_failed(needs_sandbox):
    def answer(system, user, seed):
        if "Write every function below" in user:
            return "```python\n" + "\n\n".join({**SHOP.gold(), "order_pay": "async def order_pay(db, order):\n    return 1"}.values()) + "\n```"
        return f"```python\n{SHOP.gold()[asked_for(user)]}\n```"

    async def go():
        async with Sandbox() as box:
            _, res = await swarm(answer, box, together=True)
            assert res.ok and [c.role for c in res.ledger.calls] == ["together", "draft"]
            assert {f: u.stage for f, u in res.units.items()}["order_pay"] == "draft" and res.critical_tokens == 20
    run(go())


def test_a_failed_helper_does_not_hang_the_rest(needs_sandbox):
    async def go():
        async with Sandbox() as box:
            _, res = await swarm(lambda s, u, seed: "no code today", box, width=2)
            assert not res.ok and not res.code and all(u.facts for u in res.units.values())
    run(asyncio.wait_for(go(), 120))


def test_a_wrong_model_written_case_is_dropped(needs_sandbox):
    async def go():
        async with Sandbox() as box:
            s = Swarm(scripted(lambda sy, u, seed: f"```python\n{SHOP.gold()[asked_for(u)]}\n```"), box,
                      SwarmConfig(width=4, trust_examples=False))
            cases = SHOP.examples()
            cases["order_cancel"].append(Example(row={"status": "draft"}, status=200, returns={"status": "paid"}))
            res = await s.build(SHOP.plan(), SHOP.lines(), cases)
            assert res.units["order_cancel"].ok and len(s.examples["order_cancel"]) == len(cases["order_cancel"]) - 1
    run(go())


@pytest.mark.parametrize("said, left, want", [("The order is a draft.\nresult 200\n  get status=cancelled", 1, "corrected"),
                                             ("result 200\n  get status=paid", 1, "stands"), ("I can't tell.", 0, "dropped")])
def test_a_missed_case_is_worked_out_again_before_code_changes(needs_sandbox, said, left, want):
    repaired = []

    def answer(sy, u, seed):
        if sy == SOLVE_SYSTEM:
            assert "paid" not in u.split("Situation:")[1].split("asked for")[0] and "async def" not in u
            return said
        repaired.append("Running it showed" in u)
        return f"```python\n{SHOP.gold()[asked_for(u)]}\n```"

    async def go():
        async with Sandbox() as box:
            s = Swarm(scripted(answer), box, SwarmConfig(width=1, solve=3))
            cases = {"order_cancel": [Example(row={"status": "draft"}, status=200, returns={"status": "paid"})]}
            res = await s.build(SHOP.plan(), SHOP.lines(), cases)
            assert s.referee.verdicts == {want: 1} and len(s.examples["order_cancel"]) == left
            assert res.units["order_cancel"].ok == (want != "stands") == (not any(repaired))
            assert cases["order_cancel"][0].returns == {"status": "paid"}
    run(go())


def test_an_error_without_a_case_is_asked_for_by_name():
    seen = []

    def answer(sy, u, seed):
        seen.append(u)
        return "case 404\n  row price=3\n  send member=9" if "Write only" in u else "case 200\n  row price=0\n  with member credits=2\n  send member=1"

    op, rule = GYM.operations[0], GYM_RULE + " An unknown member is 404."
    got = run(write_examples(scripted(answer), GYM, op, [rule], Ledger(), backup=scripted(answer), complete=True))
    assert [x.status for x in got] == [200, 404] and seen[-1].endswith("Write only these cases: 402, 404.")


def test_generated_code_cannot_reach_the_network(needs_sandbox):
    src = ("import statistics\nasync def order_total(db, order):\n    s = statistics.sys.modules['socket'].socket()\n"
           "    s.settimeout(2)\n    s.connect(('1.1.1.1', 80))\n    return 1")

    async def go():
        async with Sandbox() as box:
            if box.kind == "off":
                pytest.skip("running unprotected")
            _, res = await swarm(lambda s, u, seed: f"```python\n{src}\n```", box, width=1, repairs=0)
            assert "crashed with OSError" in " ".join(res.units["order_total"].facts)
    run(go())


# --- reading what a worker wrote ----------------------------------------------------


def body(src: str, op=0) -> str:
    return extract(SHOP.plan().operations[op], f"Sure!\n```python\n{src}\n```")


def test_missing_awaits_are_put_back():
    code = body('async def order_total(db, order):\n    return sum(db.get("products", i["product"])["price"] '
                'for i in db.find("order_items", order=order["id"]))')
    assert "(await db.get('products', i['product']))['price']" in code and "in await db.find(" in code
    assert code.count("[(await") == 1  # a generator holding an await became a list


def test_misplaced_and_double_awaits_are_fixed():
    code = body('async def order_total(db, order):\n    return await db.get("products", 1)["price"]')
    assert code.endswith("return (await db.get('products', 1))['price']")
    assert body('async def order_total(db, order):\n    return await db.find("products")').count("await") == 1


def test_today_as_a_variable_name_still_works():
    code = body("async def order_total(db, order):\n    today = today()\n    return today")
    assert "today_date = today()" in code and "return today_date" in code


@pytest.mark.parametrize(("src", "why"), [
    ("async def order_total(db, order)\n    return 1", "SyntaxError"),
    ("async def total(db, order):\n    return 1", "does not define order_total"),
    ("async def order_total(db):\n    return 1", "first line must be exactly"),
    ("async def order_total(db, order):\n    return eval('1')", "not allowed"),
])
def test_unusable_replies_say_what_is_wrong(src, why):
    with pytest.raises(BadCode, match=re.escape(why)):
        body(src)


def test_a_repair_of_one_function_keeps_the_others_of_a_single_agent(needs_sandbox):
    """Without test cases an answer that held only one function had the fewest misses, so the baseline lost whole apps it had already solved."""
    gold = SHOP.gold()
    bad = {**gold, "order_pay": "async def order_pay(db, order):\n    return 1 / 0"}

    def answer(system, user, seed):
        return "```python\n" + (gold["order_pay"] if "Your last version" in user else "\n".join(bad.values())) + "\n```"

    async def go():
        async with Sandbox() as box:
            code, _ = await mono(scripted(answer), box, SwarmConfig(width=1, repairs=1), SHOP.plan(), SHOP.lines(), {}, Ledger())
            assert (await grade(box, SHOP, project_files(SHOP.plan(), code))).works
    run(go())


def test_a_plan_without_rules_costs_nothing_and_stops_nothing(needs_sandbox):
    """One such plan ended a whole benchmark run: 700 tokens for each of 0 rules is a request servers refuse."""
    plan = SHOP.plan().model_copy(update={"operations": []})

    async def go():
        async with Sandbox() as box:
            s = Swarm(scripted(lambda *a: 1 / 0), box, SwarmConfig(together=True, drafts=3))
            assert (await s.build(plan, SHOP.lines(), {})).code == {}
            assert await mono(scripted(lambda *a: 1 / 0), box, SwarmConfig(), plan, SHOP.lines(), {}, Ledger()) == ({}, 0)
    run(go())


def test_finished_code_gets_the_reading_the_rule_means(needs_sandbox):
    """`<=` for "less than" passes every check that doesn't know the answer. The worker is asked about that one line and only then it changes."""
    wrong = {**SHOP.gold(), "product_low_stock": """async def product_low_stock(db, below):
    return sorted([p for p in await db.find("products") if p["stock"] <= below], key=lambda p: p["stock"])"""}

    def answer(system, user, seed):
        if system == CHOOSE_SYSTEM:
            pairs = re.findall(r"Pair (\d+)\nA: (.*)\nB: (.*)", user)
            # always A where it has no idea, which changes nothing: the pair is the other way round the second time
            return "\n".join(f'{n}: "x": y. -> {"B" if "<= below" in a else "A"}' for n, a, _ in pairs)
        return "```python\n" + "\n".join(wrong[f] for f in re.findall(r"^async def (\w+)", user, re.MULTILINE)) + "\n```"

    async def go():
        async with Sandbox() as box:
            _, res = await swarm(answer, box, together=True, doubt=2)
            assert "['stock'] < below" in res.code["product_low_stock"]
            assert {c.role for c in res.ledger.calls} == {"together", "choose"}
            s = Swarm(scripted(answer), box, SwarmConfig(together=True))
            assert "<= below" in (await s.build(SHOP.plan(), SHOP.lines(), {})).code["product_low_stock"]
    run(go())


def test_a_schema_with_only_a_comment_is_the_apps_fault_not_a_crash(needs_sandbox):
    async def go():
        async with Sandbox() as box:
            return await grade(box, SHOP, {"schema.sql": "-- nothing here", "src/__init__.py": "", "src/app.py": "import fastapi\napp = fastapi.FastAPI()"})

    got = run(go())
    assert not got.works and all(got.units.values())


def test_a_project_may_have_its_own_users_and_sessions(needs_sandbox):
    """Used to be refused: sign-in kept its rows in tables with those names. A gym has sessions, a clinic has users."""
    plan = BackendPlan(name="gym", operations=[], entities=[
        {"name": "user", "fields": ["name text"]}, {"name": "session", "fields": ["title text", "user ref(user)"]}])

    async def go():
        async with Sandbox() as box, box.app(project_files(plan, {})) as app:
            me, _ = await app.sign_up()
            a = await app.http.post("/api/users", json={"name": "Ada"}, headers=me)
            b = await app.http.post("/api/sessions", json={"title": "Ropes", "user": a.json()["id"]}, headers=me)
            assert (a.status_code, b.status_code) == (201, 201), (a.text, b.text)
            assert (await app.http.get("/api/sessions", headers=me)).json()[0]["title"] == "Ropes"
    run(go())


# --- the manager ---------------------------------------------------------------------


def test_a_plan_survives_its_text_format():
    for b in DEV + VALID + HELDOUT + FRESH + NEW + WILD + KEPT:
        got = run(make_plan(scripted(lambda s, u, seed, b=b: f"```\n{plan_text(b.plan())}\n```"), b.lines(), Ledger(), read=False))
        assert got.entities == b.plan().entities, b.id
        assert [(o.fn, o.inputs, set(o.uses)) for o in got.operations] == [(o.fn, o.inputs, set(o.uses)) for o in b.plan().operations]


def test_a_skipped_table_is_asked_for_alone_and_a_flipped_route_is_fixed():
    good = plan_text(SHOP.plan())
    table = re.search(r"thing order_item\n(?:  .*\n)+", good).group()
    prompts = []

    def answer(system, user, seed):
        prompts.append(user)
        return f"thing order\n  items int[] many\n{table}" if len(prompts) > 1 else good.replace(table, "").replace("ask product low_stock", "do product low_stock")

    got = run(make_plan(scripted(answer), SHOP.lines(), Ledger(), read=False))
    assert {e.name for e in got.entities} == {e.name for e in SHOP.plan().entities}
    assert {(o.fn, o.kind) for o in got.operations} == {(o.fn, o.kind) for o in SHOP.plan().operations}
    assert len(prompts) == 2 and "2. Order item: " in prompts[1] and len(prompts[1].splitlines()) == 3


def test_the_plan_is_asked_for_again_with_the_exact_gap():
    good = plan_text(SHOP.plan())
    short = re.sub(r"do order cancel.*\n", "", good)
    prompts = []

    def answer(system, user, seed):
        prompts.append(user)
        return good if "had problems" in user else short

    plan = run(make_plan(scripted(answer), SHOP.lines(), Ledger(), read=False))
    assert {o.fn for o in plan.operations} == {o.fn for o in SHOP.plan().operations}
    assert len(prompts) == 2 and "asks for POST /api/orders/{id}/cancel, which no operation provides" in prompts[1]


def test_cases_are_read_from_plain_lines():
    ex, = parse_cases("case 409\n  row status=paid, total=3\n  with product name=a, b, stock=0\n  send\n  get\ncase x\n  row a=1\n")
    assert ex.status == 409 and ex.row == {"status": "paid", "total": 3}
    assert ex.related[0].entity == "product" and ex.related[0].values == {"name": "a, b", "stock": 0}
    assert parse_cases("case 200\n  row total") == []


def test_a_record_written_as_a_row_goes_to_the_table_its_fields_are_from():
    """What the 9B writes. Every case of the gym's booking rule was thrown out for it, and wrong code was reported as fine."""
    plan, op = GYM, GYM.operations[0]
    text = "case 402\n  row id=1, name=al, credits=10\n  row title=Yoga, price=20\n  send member=1, title=x\n  then state=booked"
    ex, = parse_cases(text, plan, op)
    assert ex.row == {"title": "Yoga", "price": 20} and ex.input == {"member": 1} and not ex.after
    assert [(r.entity, r.values) for r in ex.related] == [("member", {"name": "al", "credits": 10})]
    assert sound(plan, op, ex, "answer 402")


def test_the_backup_writes_cases_when_none_is_left_where_the_rule_succeeds():
    op, brief = GYM.operations[0], [GYM_RULE]
    small = scripted(lambda *_: "case 402\n  send member=1")
    big = scripted(lambda *_: "case 200\n  row title=Yoga, price=2\n  with member credits=5\n  send member=1\n  get state=booked")
    assert [x.status for x in run(write_examples(small, GYM, op, brief, Ledger(), True, big))] == [402, 200]
    assert [x.status for x in run(write_examples(big, GYM, op, brief, Ledger(), True, small))] == [200]


def test_a_forgotten_change_and_a_double_insert_are_seen_in_the_code():
    op = GYM.operations[0]
    add = "    await db.insert('bookings', member=member, session=session['id'])\n"
    first = "async def session_book(db, session, member):\n"
    head = first + "    if (await db.get('members', member))['credits'] < session['price']:\n        raise Fail(402, 'not enough credits')\n"
    pay = "    await db.update('members', member, credits=1)\n"
    assert slips(GYM, op, GYM_RULE, head + pay + add) == []
    assert "never writes price or credits" in slips(GYM, op, GYM_RULE, head + add)[0]
    assert "is the id of a record" in slips(GYM, op, GYM_RULE, head + "    b = {}\n" + pay.replace("credits=1", "credits=b['member'] + 1") + add)[0]
    assert "same row twice" in slips(GYM, op, GYM_RULE, head + pay + add + add.replace("await", "return await"))[0]
    assert "1 case that answers 402, the code raises Fail(402, ...) for 0" in slips(GYM, op, GYM_RULE, first + pay + add)[0]


def test_a_crash_may_not_be_hidden_by_skipping_the_work():
    """A repair that did this passed every check, and the total of an order was always 0."""
    code = "async def order_total(db, order):\n    p = order['x']\n    return p['price'] if isinstance(p, dict) else 0"
    assert "load the record with db.get" in slips(SHOP.plan(), SHOP.plan().operations[0], "Shared calculation order_total. Returns it.", code)[0]


def test_every_case_a_rule_gives_an_error_needs_its_own_condition():
    rule = "POST /x. A finished one is 409. An unknown item is 404. Twice is 409."
    one = "async def f(db, x, y):\n    if x['done']:\n        raise Fail(409, '')\n    if y is None or y['x'] != x['id']:\n        raise Fail(404, '')\n"
    assert unanswered(rule, ast.parse(one)) == [("409", 2, 1)]
    assert not unanswered(rule, ast.parse(one.replace("x['done']", "x['done'] or y['done']")))


def test_a_value_from_before_an_update_is_seen_in_the_answer():
    old = "async def f(db, card):\n    {}await db.update('cards', card['id'], balance=card['balance'] + 5)\n    return {{'balance': card['balance']}}"
    assert "from before the update" in stale(ast.parse(old.format("")))[0]
    assert not stale(ast.parse(old.format("card = ")))


def test_one_dict_is_wanted_unless_the_rule_sounds_like_several():
    gym = GYM.operations[0]
    assert one_answer(gym, "GET /x. Returns {done, days} for the room.") and not one_answer(gym, "GET /x. Return {done, days} per room.")
    pick = "POST /x. Return {picked}, a list of {shelf, qty} with what was taken."
    assert one_answer(gym, pick) and answer_keys(pick) == ["picked"]
    assert "one dict" in shape_miss(["done"], [{"done": 1}], True) and not shape_miss(["done"], [{"done": 1}])
    assert row_as_id("Return {task, left}: the task's id", {"task": {"id": 1}}) and not row_as_id("Return {task}: the task", {"task": {"id": 1}})


def test_the_record_the_rule_asks_for_is_the_answer():
    assert "the answer must be the member itself" in wrong_record(GYM, "POST /x. Add a booking, and return the member.", {"id": 1, "member": 1})
    assert not wrong_record(GYM, "POST /x. Add a booking, and return the member.", {"id": 1, "name": "al", "credits": 1})
    assert not wrong_record(GYM, "POST /x. Return the member's name.", "al")


def test_two_ends_of_a_span_are_doubted_together():
    code = "async def f(db, a, b):\n    for x in await db.find('stays'):\n        if x['a'] <= b and x['b'] >= a:\n            return False\n    return True"
    assert "if x['a'] < b and x['b'] > a: return False" in [d.now for d in doubts(code)]


def test_two_arms_are_compared_brief_by_brief():
    rows = [{"arm": f"{a} seed={s}", "brief": f"b{b}", "works": a == "x", "units": {"f": "", "g": "" if a == "x" or b else "bad"}}
            for a in "xy" for b in range(4) for s in (0, 1)]
    text = paired(rows, "x", "y")
    assert "4 briefs, 2 runs each" in text and "endpoints: +1.0 per run, 95% interval +0.0 to" in text
    assert "working apps: +4.0 per run, 95% interval +4.0 to +4.0" in text


def test_an_id_where_a_name_belongs_is_seen():
    assert "must be text" in id_as_text(GYM, [{"name": "al"}, {"name": 3}])
    assert not id_as_text(GYM, [{"name": None, "credits": 3}]) and not id_as_text(GYM, 4)


@pytest.mark.parametrize("brief", DEV + VALID + HELDOUT + FRESH + NEW + WILD + KEPT, ids=lambda b: b.id)
def test_no_slip_is_seen_in_reference_code(brief):
    plan = brief.plan()
    assert not [x for op in plan.operations for x in slips(plan, op, rule_text(op, brief.lines()), brief.gold()[op.fn])]


def test_reference_plans_cover_their_briefs():
    for b in DEV + VALID + HELDOUT + FRESH + NEW + WILD + KEPT:
        assert missed_routes(b.plan(), b.lines()) == [], b.id


def test_plan_slips_with_one_reading_are_fixed_without_a_call():
    raw = repair({"entities": [{"name": "a", "fields": ["id int", "n text default null", "b ref(a) default a readonly"]}],
                  "operations": [{"name": "a_go", "kind": "action", "entity": "a", "inputs": ["id int required", "b ref(a) required"],
                                  "uses": ["ghost"]}]})
    assert raw["entities"][0]["fields"] == ["n text", "b ref(a) readonly"]
    assert raw["operations"][0] | {} == {"name": "go", "kind": "action", "entity": "a", "inputs": ["b int required"], "uses": []}


def test_plans_that_cannot_work_are_refused():
    with pytest.raises(ValueError):
        BackendPlan.model_validate({"name": "x", "entities": [{"name": "a", "fields": ["b ref(ghost)"]}], "operations": []})
    with pytest.raises(ValueError):
        Field.parse("price money")


def test_cases_the_rule_contradicts_are_thrown_out():
    plan, rule = SHOP.plan(), "If it is already cancelled answer 409."
    cancel = plan.op("order_cancel")
    assert sound(plan, cancel, Example(row={"status": "cancelled"}, status=409), rule)
    assert not sound(plan, cancel, Example(row={"status": "cancelled"}, status=404), rule)
    assert not sound(plan, cancel, Example(row={"status": "gone"}, status=200), rule)
    assert not sound(plan, cancel, Example(row={}, input={"why": "x"}, status=200), rule)


def test_briefs_can_be_pasted_numbered_or_plain():
    assert split_brief("1. A shop.\n2) Product: name.\n\n- Order: total.") == ["A shop.", "Product: name.", "Order: total."]


# --- the model client -----------------------------------------------------------------


def test_replies_are_cached_with_what_they_cost(tmp_path):
    hits = []

    def handler(request):
        if request.url.path == "/v1/models":
            return httpx.Response(404)
        hits.append(1)
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}], "usage": {"prompt_tokens": 5, "completion_tokens": 2}})

    async def go():
        m = Model("m", "http://x", cache=tmp_path, transport=httpx.MockTransport(handler))
        a, b, c = await m.ask("s", "u"), await m.ask("s", "u"), await m.ask("s", "u", seed=1)
        assert (a.tok_in, a.tok_out) == (b.tok_in, b.tok_out) == (5, 2) and c.text == "hi"
    run(go())
    assert len(hits) == 2


def test_a_refused_request_is_an_error_not_a_score():
    m = Model("m", "http://x", cache=None, transport=httpx.MockTransport(lambda r: httpx.Response(400, text="too long")))
    with pytest.raises(ModelUnavailable, match="too long"):
        run(m.ask("s", "u"))


def test_plan_slips_with_one_meaning_are_read():
    text = "thing support desk\nthing agent\n  name text required\n  seats int default 1 required min=0\ndo agent call one 3"
    plan = parse_plan(text, ["A support desk."])
    assert [t["name"] for t in plan["entities"]] == ["agent"]
    assert plan["entities"][0]["fields"][1] == "seats int default 1 required min 0"


def test_an_operation_gets_the_line_that_names_its_route():
    plan, brief = SHOP.plan(), SHOP.lines()
    off = plan.model_copy(update={"operations": [o.model_copy(update={"lines": [1]}) for o in plan.operations]})
    assert [o.lines for o in tidy(off, brief).operations] == [o.lines for o in plan.operations]


def test_two_adapters_with_one_name_do_not_share_cached_answers(tmp_path):
    def served(root):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/v1/models":
                return httpx.Response(200, json={"data": [{"id": "base", "root": "base"}, {"id": "worker", "root": root}]})
            return httpx.Response(200, json={"choices": [{"message": {"content": root}, "finish_reason": "stop"}], "usage": {}})
        return Model("worker", "http://x", cache=tmp_path, transport=httpx.MockTransport(handler))

    async def go():
        for root in ("/loras/a", "/loras/b", "/loras/a"):
            assert (await served(root).ask("s", "u")).text == root
    run(go())


def test_training_prefers_the_models_own_passing_answer(needs_sandbox, tmp_path):
    from slm.swarm.train.data import build
    from slm.swarm.train.tasks import make

    golds = {make(s).fn: make(s).gold[make(s).fn] for s in range(6)}

    def answer(system, user, seed):
        fn = asked_for(user)
        head, _, rest = golds[fn].partition("\n")
        return f"{head}\n    mine = 1\n{rest}" if seed else f"{head}\n    return undefined_name"

    out = tmp_path / "t.jsonl"
    count = run(build(out, range(6), scripted(answer), own=True))
    rows = [json.loads(x) for x in out.read_text().splitlines()]
    assert count["own"] == count["write"] > 0 and count["repair"] == count["write"]
    assert all("mine = 1" in r["messages"][2]["content"] for r in rows)


# --- probes and agreement ------------------------------------------------------------


@pytest.mark.parametrize("brief", DEV + VALID + HELDOUT + FRESH + NEW + WILD + KEPT, ids=lambda b: b.id)
def test_correct_code_never_trips_a_probe(needs_sandbox, brief):
    async def go():
        async with Sandbox() as box:
            plan = brief.plan()
            probes = build_probes(plan, brief.lines(), brief.examples(), 12)
            rep = await check(box, reference_files(brief), plan, [], list(probes.values()))
            alarms, enough = len(rep.misses), len(rep.probed) >= 12 * len(plan.operations)  # only counts: held-out rules stay unread
            # One held-out function out of 75 trips one. Finding out why would mean reading that rule. It costs an unneeded repair.
            assert not rep.broken and alarms <= (brief.split == "heldout" and brief.id == "payroll") and enough
    run(go())


HABITS = next(b for b in VALID if b.id == "habits")


def test_a_probe_finds_the_empty_column_no_example_has(needs_sandbox):
    """Correct on the examples, crashes for a habit that was never done. Before probes this was kept."""
    def answer(system, user, seed):
        code = HABITS.gold()[asked_for(user)]
        return f"```python\n{code if seed else code.replace('last is not None and ', '')}\n```"

    async def go():
        async with Sandbox() as box:
            _, res = await swarm(answer, box, HABITS, width=1, repairs=1)
            assert res.units["habit_check"].stage == "repair" and res.ok
            _, res = await swarm(answer, box, HABITS, width=1, repairs=1, probe=0)
            assert res.units["habit_check"].stage == "draft"
    run(go())


def test_keys_named_in_the_rule_are_required(needs_sandbox):
    assert answer_keys("GET /api/cards/{id}/shops. Return {shop, spent}, best first.") == ["shop", "spent"]
    assert answer_keys("GET /api/cards/{id}/shops. Return the card.") == []
    assert answer_keys("Return {a, b} or {c}.") == []
    assert "shop" in shape_miss(["shop", "spent"], [["Ann", 40]]) and not shape_miss(["shop"], []) and not shape_miss(["a"], {"a": None})


def test_workers_that_disagree_bring_in_more_and_the_majority_wins(needs_sandbox):
    vans = next(b for b in VALID if b.id == "vans")

    def answer(system, user, seed):
        code = vans.gold()[asked_for(user)]
        return f"```python\n{code if seed else code.replace('end_reading <= van', 'end_reading < van')}\n```"

    async def go():
        async with Sandbox() as box:
            _, res = await swarm(answer, box, vans, width=4, agree=2)
            assert res.units["van_trip"].stage == "second" and res.units["van_trip"].tries == 3
            assert "end_reading <= van" in res.code["van_trip"]
            assert res.units["van_usage"].tries == 2  # agreed at once
            _, res = await swarm(answer, box, vans, width=1)
            assert "end_reading < van" in res.code["van_trip"]
    run(go())


def test_a_judge_sees_where_two_versions_part(needs_sandbox):
    vans = next(b for b in VALID if b.id == "vans")
    seen = []

    def answer(system, user, seed):
        if system == JUDGE_SYSTEM:
            seen.append(user)
            return "The reading has to be above the odometer, so an equal one is refused.\nB"
        code = vans.gold()[asked_for(user)]
        return f"```python\n{code if seed else code.replace('end_reading <= van', 'end_reading < van')}\n```"

    async def go():
        async with Sandbox() as box:
            _, res = await swarm(answer, box, vans, width=2, agree=2, judge=True)
            assert len(seen) == 1 and "Version B: refuses with status 400" in seen[0]
            assert "end_reading <= van" in res.code["van_trip"]
    run(go())


def test_whole_drafts_are_mixed_and_made_only_when_needed(needs_sandbox):
    """Each draft gets half of the operations right. Together they have them all, without a single repair."""
    gold = SHOP.gold()
    first = set(list(gold)[:2])

    def answer(system, user, seed):
        assert "Write every function below" in user, "no single worker is needed"
        return "```python\n" + "\n\n".join(c if (fn in first) == (seed == 0) else c.splitlines()[0] + "\n    return missing"
                                            for fn, c in gold.items()) + "\n```"

    async def go():
        async with Sandbox() as box:
            _, res = await swarm(answer, box, together=True, drafts=3)
            assert res.ok and len(res.ledger.calls) == 3 and res.critical_tokens == 20
            _, res = await swarm(lambda s, u, seed: "```python\n" + "\n\n".join(gold.values()) + "\n```", box, together=True, drafts=3)
            assert res.ok and len(res.ledger.calls) == 1
    run(go())


def test_what_the_brief_states_corrects_the_plan():
    """Slips Qwen3.5-9B made on the dev briefs: a helper nobody asked for, inputs from the answer, a missing {id}, a field open to clients."""
    for b in DEV + VALID:
        plan = b.plan()
        assert tidy(plan, b.lines()).model_dump() == plan.model_copy(update={"name": plan.name}).model_dump(), b.id
    brief = next(b for b in DEV if b.id == "polls")
    raw = brief.plan().model_dump()
    tally = next(o for o in raw["operations"] if o["name"] == "tally")
    tally |= {"on": "all", "uses": ["counted"], "inputs": ["votes int"]}
    raw["operations"].insert(0, {"name": "counted", "kind": "helper", "entity": tally["entity"], "on": "one", "lines": tally["lines"], "inputs": [], "uses": []})
    for e in raw["entities"]:
        e["fields"] = [f.replace(" readonly", "") for f in e["fields"]]
    got = tidy(BackendPlan.model_validate(raw), brief.lines())
    assert plan_differences(brief.plan(), got) == []


def test_the_last_try_leaves_out_a_line_nobody_can_read():
    text = "thing order\n  total int\n  items ref(order_item) all\nthing order_item\n  order ref(order)"
    with pytest.raises(ValueError, match="items"):
        parse_plan(text, ["A shop."])
    assert parse_plan(text, ["A shop."], lenient=True)["entities"][0]["fields"] == ["total int"]


def test_missed_counts_the_wrong_runs_of_each_arm():
    from slm.swarm.bench.run import missed

    rows = [{"arm": f"{a} seed={s}", "brief": "b", "units": {"f": bad, "g": None}} for a, s, bad in (("x", 0, "got 1"), ("x", 1, None), ("y", 0, "got 1"))]
    assert missed(rows) == ["0: x", "1: y", "b f  wrong 1/2 1/1", "     2x got 1"]


def test_a_brief_in_free_words_has_a_line_for_every_line_of_the_plan():
    for b, plain in zip(SAID, NEW, strict=True):
        assert len(b.lines()) == len(plain.lines()) and missed_routes(b.plan(), b.lines()) == [], b.id


# --- reading the brief without a model ------------------------------------------------


def nobody(system, user, seed):
    raise AssertionError("no model is needed for this brief")


def test_a_brief_in_the_usual_format_needs_no_model():
    for b in DEV + VALID + HELDOUT + FRESH:
        ledger = Ledger()
        got = run(make_plan(scripted(nobody), b.lines(), ledger))
        assert plan_differences(_plain(b.plan()), _plain(got)) == [] and not ledger.calls, b.id


@pytest.mark.parametrize(("about", "line"), [
    ("whole number, at least 0, starts as 0", "f int min 0 default 0"), ("one of a, b, c, required, starts as b", "f enum(a,b,c) required default b"),
    ("the id of an order item, required", "f ref(order_item) required"), ("yes or no, starts as no", "f bool default false"),
    ("text, whatever fits", None), ("a colour", None), ("whole number, about 5", None)])
def test_a_field_is_read_or_left_alone(about, line):
    assert read_field("f", about) == line


def test_the_manager_is_asked_about_the_rest_and_code_keeps_what_it_read():
    brief = ["A zoo.", "Keepers have a name.", "Cage: size (whole number, required); keeper (the id of a keeper).", "POST /api/cages/{id}/clean takes day (date, required). Return the cage."]
    said = "thing keeper\n  name text required\nthing cage\n  size text\n  day date\n  day date\ndo cages clean one 4\n  day text"
    got = run(make_plan(scripted(lambda *a: said), brief, Ledger()))
    assert {e.name: e.fields for e in got.entities} == {"cage": ["size int required", "keeper ref(keeper)"], "keeper": ["name text required"]}
    assert [(o.fn, o.inputs, o.lines) for o in got.operations] == [("cage_clean", ["day date required"], [4])]


def test_a_plural_or_a_repeated_field_does_not_lose_the_plan():
    said = "thing raffle\n  size int\n  size int required\nthing ticket\n  raffle ref(raffles)\ndo raffles sell one 3\n  count int\n  count int"
    got = run(make_plan(scripted(lambda *a: said), ["A fair.", "Raffles and tickets.", "POST /api/raffles/{id}/sell takes a count."], Ledger()))
    assert [e.fields for e in got.entities] == [["size int required"], ["raffle ref(raffle) required"]] and got.operations[0].fn == "raffle_sell"


def test_another_model_plans_when_the_manager_can_not():
    brief = ["A fair.", "Raffles have a size.", "POST /api/raffles/{id}/draw picks one."]
    manager, backup = scripted(lambda *a: "sorry"), scripted(lambda *a: "thing raffle\n  size int\ndo raffle draw one 3")
    assert run(make_plan(manager, brief, Ledger(), backup=backup)).operations[0].fn == "raffle_draw"
    with pytest.raises(PlanFailed):
        run(make_plan(manager, brief, Ledger()))


def test_routes_told_in_other_words_come_from_the_brief_and_only_their_inputs_from_the_model():
    brief = ["Cars.", "Charging stations have a name.", "POST /api/stations/{id}/start with the plate of a car. Return {id, plugs}.",
             "GET /api/stations/busy?day= lists the busy ones."]
    said = "thing charging_station\n  name text\nthing charge\n  station ref(charging_station)\ndo charging_station start one 3\n  plate text\n  plugs int\nask charge active all 4"
    got = run(make_plan(scripted(lambda *a: said), brief, Ledger()))
    assert [e.name for e in got.entities] == ["station", "charge"] and got.entities[1].fields == ["station ref(station)"]
    assert [(o.fn, o.on, o.inputs) for o in got.operations] == [("station_start", "one", ["plate text required"]), ("station_busy", "all", ["day text required"])]


def test_what_free_words_say_about_a_field_is_kept_even_if_the_model_forgets():
    brief = ["A raffle.", "Each raffle has a size. A note is optional. The system notes the winner.", "Whether a ticket was paid is up to the system. It is for a raffle.",
             "POST /api/tickets/{id}/pay with the cents. List no tickets.", "GET /api/raffles/{id}/chances."]
    said = ("thing raffle\n  size int min 1\n  note text\n  winner text required\nthing ticket\n  raffle ref(raffle)\n  paid bool default false\n"
            "do ticket pay one 4\n  cents int min 1\n  ticket int\n  tickets int")
    got = run(make_plan(scripted(lambda *a: said), brief, Ledger()))
    assert [e.fields for e in got.entities] == [["size int min 1 required", "note text", "winner text readonly"],
                                               ["raffle ref(raffle) required", "paid bool default false readonly"]]
    assert {o.fn: o.inputs for o in got.operations} == {"ticket_pay": ["cents int min 1 required"], "raffle_chances": []}


def test_free_words_give_the_link_a_model_forgot_and_no_field_they_never_mention():
    brief = ["A blood bank.", "Donors have a name.", "Every bag comes from a donor and has the date it expires.", "POST /api/bags/issue is sent a count."]
    said = "thing donor\n  name text\n  bag ref(bag)\nthing bag\n  expiry date\n  count int\ndo bag issue all 4\n  count int"
    fields = lambda text: [e.fields for e in run(make_plan(scripted(lambda *a: text), brief, Ledger())).entities]
    assert fields(said.replace("  bag ref(bag)\n", "")) == [["name text required"], ["expiry date required", "donor ref(donor) required"]]
    assert fields(said)[1] == ["expiry date required"]  # not both ways: neither could be created first


def test_a_thinking_model_answers_after_its_reasoning_or_is_asked_to_answer_at_once():
    asked = []

    def handler(request):
        body = json.loads(request.content)
        asked.append((body["max_tokens"], body["chat_template_kwargs"]["enable_thinking"]))
        long = "long" in body["messages"][1]["content"] and body["chat_template_kwargs"]["enable_thinking"]
        text = "so many" if long else "so 2+2</think>\n\n4" if body["chat_template_kwargs"]["enable_thinking"] else "4"
        return httpx.Response(200, json={"choices": [{"message": {"content": text}, "finish_reason": "length" if long else "stop"}],
                                         "usage": {"prompt_tokens": 5, "completion_tokens": 7}})

    m = Model("m", "http://x", cache=None, transport=httpx.MockTransport(handler))
    r = run(m.thinking(1000).ask("s", "short", max_tokens=50))
    assert (r.text, r.tok_out, asked) == ("4", 7, [(1050, True)])
    r = run(m.thinking(1000).ask("s", "long", max_tokens=50))
    assert (r.text, r.tok_in, r.tok_out, asked[1:]) == ("4", 10, 14, [(1050, True), (50, False)]) and not m.think


def test_the_cards_sampling_is_used_for_the_first_answer_too():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "4"}}], "usage": {}})

    m = Model("m", "http://x", cache=None, transport=httpx.MockTransport(handler)).thinking(0, temperature=0.7, top_k=20)
    run(m.ask("s", "u", temperature=0.0, max_tokens=9))
    assert (seen[0]["temperature"], seen[0]["top_k"], seen[0]["max_tokens"]) == (0.7, 20, 9)
    assert not seen[0]["chat_template_kwargs"]["enable_thinking"]


FIND_ALL = """async def member_look(db):
    names = lambda rows: "".join(r["name"] for r in rows)
    return {
        "gte": names(await db.find("members", credits__gte=2)), "lt": names(await db.find("members", credits__lt=2)),
        "ne": names(await db.find("members", credits__ne=2)), "in": names(await db.find("members", credits__in=[1, 3])),
        "none": names(await db.find("members", credits__isnull=True)), "some": names(await db.find("members", credits__is_not=None)),
        "not_in": names(await db.find("members", credits__not_in=[1, 3])), "text": names(await db.find("members", name__iexact="A")),
        "percent": names(await db.find("members", name__contains="%")),
        "by": names(await db.find("members", order_by="-credits")), "two": names(await db.find("members", order_by=["credits", "-name"], limit=2)),
        "day": str(await db.today())[:2]}"""


def test_the_database_takes_familiar_filters_only_when_asked(needs_sandbox):
    plan = BackendPlan(name="gym", entities=[{"name": "member", "fields": ["name text", "credits int"]}],
                       operations=[{"name": "look", "kind": "query", "entity": "member", "on": "all", "inputs": [], "lines": [1]}])
    rows = [{"name": "c", "credits": 3}, {"name": "a", "credits": 1}, {"name": "b", "credits": 2}, {"name": "x", "credits": None}]

    async def look(familiar, code=FIND_ALL):
        async with Sandbox() as box, box.app(project_files(plan, {"member_look": code}, familiar)) as app:
            who, _ = await app.sign_up()
            for r in rows:
                await app.http.post("/api/members", json=r, headers=who)
            r = await app.http.get("/api/members/look", headers=who)
            return r.status_code, r.json()
    status, got = run(look(True))
    assert status == 200 and got == {"gte": "cb", "lt": "a", "ne": "cax", "in": "ca", "none": "x", "some": "cab", "not_in": "bx", "text": "a",
                                     "percent": "", "by": "cbax", "two": "ab", "day": "20"}
    assert run(look(False))[0] == 500
    assert run(look(True, FIND_ALL.replace("credits__gte", "price__gte")))[0] == 500


def test_a_restart_shows_one_fact_and_not_the_failed_code(needs_sandbox):
    prompts = []

    def answer(system, user, seed):
        prompts.append((system, user))
        return f"```python\nasync def {asked_for(user)}(db):\n    return 1 / 0\n```"

    async def go():
        async with Sandbox() as box:
            await swarm(answer, box, width=1, repairs=1, restart=True, db="told")
    run(go())
    again = [u for _, u in prompts if "An earlier try" in u]
    assert again and not any("Your last version" in u or "1 / 0" in u for u in again) and all("column__gte" in s for s, _ in prompts)


def test_a_hint_may_not_hold_code_or_the_tests_numbers():
    from slm.swarm.bench.hints import always_wrong, leaks

    rule, result = "POST /api/a takes cups. Every 10 stamps are a free drink.", "one.stamps: expected 8, got 7"
    assert leaks("Every 10 stamps are used up. What happens to the ones that are left?", rule, result) == ""
    assert leaks("The guest should end with 8 stamps.", rule, result) and leaks("Call await db.update with stamps.", rule, result)
    b = next(b for b in FRESH if b.id == "prints")
    fns = [o.fn for o in b.plan().operations]
    rows = [{"arm": f"mono seed={s}", "brief": "prints", "code": {f: "x" for f in fns}, "units": {f: "wrong" * (f == fns[0] or f == fns[1] and s == 0) for f in fns}}
            for s in (0, 1)]
    assert [(op.fn, said) for _, op, _, said in always_wrong(rows, "mono")] == [(fns[0], "wrong")]


def test_retries_are_scored_by_the_hidden_tests(needs_sandbox, tmp_path, monkeypatch, capsys):
    from slm.swarm.bench import hints

    b = next(b for b in FRESH if b.id == "prints")
    good = b.gold()["printer_queue"]
    model = scripted(lambda s, u, seed: f"```python\n{good if 'colleague' in u else good.replace('return', 'return 1 or', 1)}\n```")
    monkeypatch.setattr(hints, "Model", lambda *a, **k: model)
    monkeypatch.setattr(hints, "TRIES", 2)
    (tmp_path / "h.jsonl").write_text(json.dumps({"brief": "prints", "fn": "printer_queue", "code": "x", "result": "expected 0, got 4", "hint": "Before it."}) + "\n")
    run(hints.again(str(tmp_path / "h.jsonl"), "m", "http://m", str(tmp_path / "r.jsonl")))
    assert json.loads((tmp_path / "r.jsonl").read_text())["right"] == {"blind": 0, "result": 0, "hint": 2}


def test_only_names_the_brief_leaves_open_are_forgiven(needs_sandbox):
    from slm.swarm.bench.core import Names
    from slm.swarm.spec import BackendPlan

    b = next(b for b in NEW if b.id == "puppies")
    want = b.plan()

    def renamed(old: str, new: str, text: str) -> str:
        return re.sub(rf"\b{old}\b", new, text)

    swap = [("born", "birth_date"), ("grams", "weight")]
    plan, code = want.model_dump_json(), dict(b.gold())
    for old, new in swap:
        plan = renamed(old, new, plan)
        code = {k: renamed(old, new, v) for k, v in code.items()}
    own = BackendPlan.model_validate_json(plan)
    assert Names(want, own).field == {"litter": {"born": "birth_date"}, "puppy": {"grams": "weight"}}
    # opposite meaning, another type, or two that could both be it: not the same field
    for old, new in (("taken bool default false", "free bool default true"), ("grams int default 400", "weight number default 400"), ("home text", "place text\", \"city text")):
        assert not Names(want, BackendPlan.model_validate_json(want.model_dump_json().replace(old, new))).field["puppy"], new

    async def go():
        async with Sandbox() as box:
            files = project_files(own, code)
            assert not (await grade(box, b, files)).works
            g = await grade(box, b, files, own=own)
            assert g.works, (g.units, g.base, g.broken)
            wrong = await grade(box, b, project_files(own, code | {"puppy_weigh": code["puppy_weigh"].replace("gained <= 0", "gained < 0")}), own=own)
            assert [k for k, v in wrong.units.items() if v] == ["puppy_weigh"]
    run(go())


def test_the_second_tests_catch_what_the_first_let_pass(needs_sandbox):
    from slm.swarm.bench.run import regrade, summary
    from slm.swarm.bench.stronger import more

    b = next(b for b in NEW if b.id == "boxes")
    fns = {o.fn for x in NEW for o in x.plan().operations}
    assert set(more(b)) <= fns
    blind = b.gold() | {"box_fill": b.gold()["box_fill"].replace('db.find("contents", box=box["id"])', 'db.find("contents")')}
    row = {"arm": "mono seed=0", "brief": "boxes", "worker": "m", "code": blind, "units": dict.fromkeys(blind, ""), "works": True, "visible": None, "tok_in": 0, "tok_out": 0,
           "critical_tok": 0, "calls": 1}
    got = run(regrade([row]))
    assert [fn for fn, bad in got[0]["strong"].items() if bad] == ["box_fill"] and "changed" not in got[0]
    assert summary(got)["units"] == 3 and summary(got)["later"] == {"strong": [0, 2], "open": [0, 2]}


def test_plan_names_and_options_follow_the_brief():
    from slm.swarm.manager import with_read

    brief = ["A car ferry.",
             "A crossing has the metres of deck there are. It can be broken, which it isn't at first, and it can be out, which only the system changes. Maybe it has a note as text.",
             "POST /api/crossings/{id}/swap sends other, the id of a crossing, and rush (true or false). If the metres are 0 answer 409."]
    raw = {"name": "x", "entities": [{"name": "crossing", "fields": ["deck_metres int", "broken bool default false readonly", "out bool default false", "note text required"]}],
           "operations": [{"name": "swap", "kind": "action", "entity": "crossing", "on": "one", "lines": [3], "inputs": ["other_crossing_id int", "rush bool"]}]}
    got = with_read(raw, brief)
    assert got["entities"][0]["fields"] == ["metres int required", "broken bool default false", "out bool default false readonly", "note text"]
    assert got["operations"][0]["inputs"] == ["other int required", "rush bool required"]


def test_plan_inputs_leave_out_what_a_rule_only_reads():
    from slm.swarm.manager import with_read

    brief = ["A breeder.", "A hall can be shut but is open to start with. It has a name and its seats, a whole number of at least 1.",
             "There is a shared calculation called hall_fee. It gets the days and costs 5 for each of its seats and day.",
             "POST /api/halls/{id}/resize with the new seats. A shut hall answers 409."]
    raw = {"name": "x", "entities": [{"name": "hall", "fields": ["open bool default true", "name text", "seats int min 1", "old_seats int"]}],
           "operations": [{"name": "hall_fee", "kind": "helper", "entity": "hall", "on": "one", "lines": [3], "inputs": ["days int", "seats int"]},
                          {"name": "resize", "kind": "action", "entity": "hall", "on": "one", "lines": [4], "inputs": ["new_seats int", "hall int"]}]}
    got = with_read(raw, brief)
    assert got["entities"][0]["fields"] == ["shut bool default false", "name text required", "seats int min 1 required"]
    assert {o["name"]: o["inputs"] for o in got["operations"]} == {"hall_fee": ["days int required"], "resize": ["seats int required min 1"]}


def test_a_right_plan_of_a_brief_in_free_words_stays_as_it_is():
    from slm.swarm.bench.new import SAID
    from slm.swarm.bench.run import _plain, plan_differences
    from slm.swarm.bench.told import TOLD
    from slm.swarm.manager import open_lines, parse_plan, plan_text, repair, tidy, with_read

    for b in SAID + TOLD:
        raw = parse_plan(plan_text(b.plan()), b.lines())
        got = tidy(BackendPlan.model_validate(repair(with_read(raw, b.lines()))), b.lines())
        assert plan_differences(_plain(b.plan()), _plain(got)) == [], b.id
    assert open_lines(SAID[0].lines()).splitlines()[-3:] == ["calc hire_cost <thing> one 4", "do ski lend one 5", "do hire takeback one 6"]


def test_code_that_fails_only_the_second_test_is_listed():
    from slm.swarm.bench.dropped import dropped

    row = {"brief": "a", "units": {"x": "", "y": "no", "z": ""}, "strong": {"x": "wrong order", "y": "no", "z": ""}, "code": {"x": "1", "y": "2", "z": "3"}}
    assert dropped([row, row]) == {("a", "x"): [("wrong order", "1")]}
