"""Extra hidden tests for the 60 rules of the 20 briefs in bench/fresh.py and bench/fresh_more.py. Run each one after the rule's own test, from empty tables.

They were written after small edits to our reference code showed that the first tests accept wrong versions: mostly because only one parent was in the database,
because the exact edge was never tried, or because every division came out even. Each test uses only what the brief states. OPEN lists what a brief leaves open;
nothing here depends on it.
"""

from __future__ import annotations

import datetime

from slm.swarm.bench.core import T, eq

FAR = "2999-01-01"

OPEN = {
    "every rule with several errors": "which error wins when two apply at once",
    "thing_unclaimed": "the order of things that wait equally long",
    "script_dispense": "which of two batches with the same best_before goes first",
    "letter_rates": "the order of letters sent on the same day, and how an exact half percent is rounded",
    "talk_rate, raffle_chances, song_artists, tank_lasts": "how an exact half is rounded",
    "talk_programme": "how a talk that ends at 24:00 is shown",
    "thing_claim": "whether a claim that was refused stops the same person from claiming again",
    "match_finish": "ranks when the players' order changed since the challenge",
}


def day(plus: int = 0) -> str:
    return (datetime.date.today() + datetime.timedelta(days=plus)).isoformat()


async def refused(t: T, entity: str, count: int) -> None:
    eq(len(await t.rows(entity)), count, f"number of {entity} rows after a refusal")


# --- blood bank


async def donor_donate(t: T):
    d, e = await t.new("donor", blood="ab", weight=80, last_given="2026-01-01"), await t.new("donor", blood="o", weight=80, last_given="2026-02-20")
    await t.run("donor_donate", d, status=409, day="2026-02-25")
    await refused(t, "bag", 0)
    eq(await t.run("donor_donate", d, day="2026-02-26"), {"donor": d, "blood": "ab", "expires": "2026-04-09", "used": False}, "after exactly 56 days")
    eq([(await t.row("donor", x))["last_given"] for x in (d, e)], ["2026-02-26", "2026-02-20"], "last_given")


async def bag_issue(t: T):
    d = await t.new("donor", blood="a", weight=70, last_given=None)
    other = await t.new("bag", donor=d, blood="b", expires="2026-07-02", used=False)
    edge = await t.new("bag", donor=d, blood="a", expires="2026-07-01", used=False)
    late, soon = await t.new("bag", donor=d, blood="a", expires="2026-09-01", used=False), await t.new("bag", donor=d, blood="a", expires="2026-08-01", used=False)
    await t.run("bag_issue", status=409, blood="a", count=4, day="2026-07-01")
    eq(await t.run("bag_issue", blood="a", count=2, day="2026-07-01"), {"bags": [edge, soon]}, "one that expires on the day")
    eq([(await t.row("bag", x))["used"] for x in (other, edge, late, soon)], [False, True, False, True], "used")


async def bag_stock(t: T):
    d = await t.new("donor", blood="b", weight=70, last_given=None)
    for blood, expires, used in (("ab", "2026-07-02", False), ("ab", "2026-07-01", False), ("ab", "2026-06-30", False), ("b", "2026-07-01", True), ("b", "2026-07-01", False)):
        await t.new("bag", donor=d, blood=blood, expires=expires, used=used)
    eq(await t.run("bag_stock", day="2026-07-01"), [{"blood": "a", "bags": 0}, {"blood": "b", "bags": 1}, {"blood": "ab", "bags": 2}, {"blood": "o", "bags": 0}], "stock")


# --- theatre


async def ticket_price(t: T):
    s = await t.new("play", price=333, seats=50)
    for kind, count, want in (("child", 1, 166), ("senior", 1, 249), ("senior", 3, 749), ("adult", 11, 3296), ("child", 10, 1498), ("senior", 9, 2247)):
        eq(await t.run("ticket_price", s, kind=kind, count=count), want, f"{count} {kind}, rounded down once at the end")


async def play_reserve(t: T):
    s, o = await t.new("play", price=1000, seats=5), await t.new("play", price=700, seats=9)
    await t.new("reservation", play=o, guest="X", kind="adult", count=8, cost=1, cancelled=False)
    await t.new("reservation", play=s, guest="Y", kind="adult", count=1, cost=1, cancelled=False)
    await t.run("play_reserve", s, status=409, guest="Ann", kind="adult", count=5)
    await refused(t, "reservation", 2)
    eq(await t.run("play_reserve", s, guest="Ann", kind="senior", count=4), {"play": s, "kind": "senior", "count": 4, "cost": 3000}, "another play's seats don't count")
    eq(await t.run("play_reserve", o, guest="Ann", kind="adult", count=1), {"play": o, "cost": 700}, "the last seat")


async def play_takings(t: T):
    a, b, c = [await t.new("play", title=n, price=1, seats=10) for n in ("Zorro", "Annie", "Mame")]
    for play, count, cost, off in ((a, 1, 300, False), (b, 4, 300, False), (c, 9, 299, False), (c, 1, 500, True)):
        await t.new("reservation", play=play, guest="G", kind="adult", count=count, cost=cost, cancelled=off)
    eq(await t.run("play_takings"), [{"title": "Annie", "sold": 4, "income": 300}, {"title": "Zorro", "sold": 1, "income": 300}, {"title": "Mame", "sold": 9, "income": 299}], "takings")


# --- beekeeping


async def hive_inspect(t: T):
    o, h = await t.new("hive", state="healthy", mites=7, honey=0), await t.new("hive", state="treat", mites=9, honey=0)
    await t.new("inspection", hive=o, day="2026-06-01", mites=7, queen=True)
    eq(await t.run("hive_inspect", h, day="2026-04-10", mites=2, queen=True), {"id": h, "state": "healthy", "mites": 2}, "another hive was inspected later")
    eq(await t.run("hive_inspect", h, day="2026-04-10", mites=0, queen=False), {"state": "queenless", "mites": 0}, "again on the same day")
    eq([(i["hive"], i["mites"], i["queen"]) for i in await t.rows("inspection")], [(o, 7, True), (h, 2, True), (h, 0, False)], "inspections")
    await t.run("hive_inspect", h, status=400, day="2026-04-09", mites=5, queen=True)
    eq(await t.row("hive", h), {"state": "queenless", "mites": 0}, "unchanged after a refusal")
    await refused(t, "inspection", 3)


async def hive_harvest(t: T):
    a, b = await t.new("hive", state="healthy", honey=40, mites=0), await t.new("hive", state="healthy", honey=30, mites=0)
    await t.run("hive_harvest", await t.new("hive", state="queenless", honey=50, mites=0), status=409)
    eq(await t.run("hive_harvest", b), {"taken": 15, "left": 15}, "harvest")
    eq([(await t.row("hive", x))["honey"] for x in (a, b)], [40, 15], "honey")


async def hive_overdue(t: T):
    a, b, c, d = [await t.new("hive", name=n, state=s, honey=0, mites=0) for n, s in (("Yew", "queenless"), ("Box", "healthy"), ("Alder", "healthy"), ("Kapok", "treat"))]
    for h, on in ((a, "2026-05-07"), (b, "2026-05-08"), (c, "2026-05-14"), (c, "2026-03-01"), (d, "2026-04-02"), (d, "2026-05-01")):
        await t.new("inspection", hive=h, day=on, mites=0, queen=True)
    eq(await t.run("hive_overdue", day="2026-05-15"), [{"name": "Kapok", "last": "2026-05-01"}, {"name": "Yew", "last": "2026-05-07"}], "eight days is overdue, seven is not")


# --- coffee stamps


async def guest_buy(t: T):
    o, g = await t.new("guest", stamps=9, free=4), await t.new("guest", stamps=9, free=2)
    eq(await t.run("guest_buy", g, cups=1), {"id": g, "stamps": 0, "free": 3}, "exactly ten")
    eq(await t.run("guest_buy", g, cups=10), {"stamps": 0, "free": 4}, "ten more")
    eq([(v["guest"], v["cups"], v["gift"]) for v in await t.rows("visit")], [(g, 1, False), (g, 10, False)], "visits")
    eq([await t.row("guest", x) for x in (o, g)], [{"stamps": 9, "free": 4}, {"stamps": 0, "free": 4}], "stored")


async def guest_redeem(t: T):
    o, g = await t.new("guest", stamps=9, free=3), await t.new("guest", stamps=9, free=1)
    eq(await t.run("guest_redeem", g, drink="mocha"), {"guest": g, "drink": "mocha", "cups": 1, "gift": True}, "the last free one")
    eq([await t.row("guest", x) for x in (o, g)], [{"stamps": 9, "free": 3}, {"stamps": 9, "free": 0}], "guests")
    await t.run("guest_redeem", g, status=409, drink="tea")
    await refused(t, "visit", 1)


async def guest_regulars(t: T):
    a, b, c = [await t.new("guest", name=n, stamps=0, free=0) for n in ("Zoe", "Abe", "Max")]
    for g, cups, gift in ((a, 7, False), (b, 4, False), (b, 3, False), (c, 6, False), (c, 1, True)):
        await t.new("visit", guest=g, drink="x", cups=cups, gift=gift)
    eq(await t.run("guest_regulars", least=7), [{"name": "Abe", "cups": 7}, {"name": "Zoe", "cups": 7}], "at least seven")


# --- print shop


async def printer_submit(t: T):
    o, p = await t.new("printer", online=False, colour=True, paper=1), await t.new("printer", online=True, colour=False, paper=0)
    await t.run("printer_submit", p, status=400, title="X", pages=2, copies=5, colour=True)
    await refused(t, "job", 0)
    eq(await t.run("printer_submit", p, title="X", pages=4, copies=5, colour=False), {"printer": p, "title": "X", "sheets": 20, "state": "waiting"}, "job")
    await t.run("printer_submit", o, status=409, title="X", pages=1, copies=1, colour=False)
    await refused(t, "job", 1)


async def printer_next(t: T):
    q, p = await t.new("printer", online=True, colour=False, paper=9), await t.new("printer", online=True, colour=False, paper=4)
    x = await t.new("job", printer=q, title="z", sheets=1, state="waiting")
    a, b = await t.new("job", printer=p, title="z", sheets=4, state="waiting"), await t.new("job", printer=p, title="a", sheets=1, state="waiting")
    eq(await t.run("printer_next", p), {"id": a, "printer": p, "state": "done"}, "just enough paper, the oldest of this printer")
    await t.run("printer_next", p, status=409)
    eq([(await t.row("job", j))["state"] for j in (x, a, b)], ["waiting", "done", "waiting"], "jobs")
    eq([(await t.row("printer", j))["paper"] for j in (q, p)], [9, 0], "paper")


async def printer_queue(t: T):
    o, p = await t.new("printer", online=True, colour=False, paper=0), await t.new("printer", online=True, colour=False, paper=0)
    await t.new("job", printer=o, title="o", sheets=50, state="waiting")
    a, b, c = [await t.new("job", printer=p, title=x, sheets=s, state="waiting") for x, s in (("z", 2), ("m", 9), ("a", 1))]
    eq(await t.run("printer_queue", p), [{"id": a, "title": "z", "ahead": 0}, {"id": b, "title": "m", "ahead": 2}, {"id": c, "title": "a", "ahead": 11}], "oldest first, not by title")
    eq(await t.run("printer_queue", await t.new("printer", online=True, colour=False, paper=0)), [], "nothing waits")


# --- dog walking


async def walker_assign(t: T):
    o = await t.new("walker", rate=1, limit=9, large_ok=True, earned=0)
    w = await t.new("walker", rate=1, limit=1, large_ok=False, earned=0)
    a, b, c = [await t.new("dog", size="small") for _ in range(3)]
    await t.new("walk", walker=o, dog=a, day="2026-03-01")
    await t.new("walk", walker=w, dog=c, day="2026-02-28")
    await t.run("walker_assign", w, status=409, dog=a, day="2026-03-01")
    await refused(t, "walk", 2)
    eq(await t.run("walker_assign", w, dog=b, day="2026-03-01"), {"walker": w, "dog": b, "day": "2026-03-01"}, "other walkers and days don't count")
    await t.run("walker_assign", w, status=409, dog=c, day="2026-03-01")


async def walk_finish(t: T):
    d = await t.new("dog", size="small")
    o, w = [await t.new("walker", rate=r, limit=5, large_ok=False, earned=e) for r, e in ((999, 5), (100, 7))]
    k, m, n = [await t.new("walk", walker=w, dog=d, day="2026-03-01") for _ in range(3)]
    eq(await t.run("walk_finish", k, minutes=25), {"id": k, "minutes": 25, "pay": 41}, "rounded down")
    eq(await t.run("walk_finish", m, minutes=19), {"minutes": 19, "pay": 33}, "19 is paid as 20")
    eq(await t.run("walk_finish", n, minutes=20), {"minutes": 20, "pay": 33}, "20")
    eq([(await t.row("walker", x))["earned"] for x in (o, w)], [5, 114], "earned")


async def dog_waiting(t: T):
    w = await t.new("walker", rate=1, limit=9, large_ok=True, earned=0)
    a, b, c, _ = [await t.new("dog", name=n, size="small") for n in ("Zip", "Moe", "Bix", "Ada")]
    for dog, on, minutes in ((c, "2026-03-01", None), (b, "2026-03-01", None), (b, "2026-03-01", 30), (a, "2026-03-02", None)):
        await t.new("walk", walker=w, dog=dog, day=on, **({"minutes": minutes} if minutes else {}))
    eq(await t.run("dog_waiting", day="2026-03-01"), [{"name": "Ada", "planned": False}, {"name": "Bix", "planned": True}, {"name": "Zip", "planned": False}], "by name, planned or not")


# --- fundraising


async def campaign_pledge(t: T):
    o, c = await t.new("campaign", goal=50, raised=0, state="open", least=1), await t.new("campaign", goal=100, raised=60, state="open", least=5)
    await t.run("campaign_pledge", c, status=400, donor="A", amount=4)
    await refused(t, "pledge", 0)
    eq(await t.run("campaign_pledge", c, donor="A", amount=39), {"raised": 99, "left": 1, "state": "open"}, "one short")
    eq(await t.run("campaign_pledge", c, donor="A", amount=5), {"raised": 104, "left": 0, "state": "funded"}, "above")
    eq(await t.run("campaign_pledge", o, donor="B", amount=50), {"raised": 50, "left": 0, "state": "funded"}, "exactly the goal")
    eq([await t.row("campaign", x) for x in (o, c)], [{"raised": 50, "state": "funded"}, {"raised": 104, "state": "funded"}], "stored")
    eq([(p["campaign"], p["amount"], p["refunded"]) for p in await t.rows("pledge")], [(c, 39, False), (c, 5, False), (o, 50, False)], "pledges")


async def campaign_close(t: T):
    c = await t.new("campaign", goal=100, raised=99, state="open", least=1)
    f = await t.new("campaign", goal=100, raised=100, state="funded", least=1)
    m = await t.new("campaign", goal=100, raised=130, state="funded", least=1)
    ps = [await t.new("pledge", campaign=x, donor="A", amount=9, refunded=False) for x in (f, c, m, c, c)]
    eq(await t.run("campaign_close", c), {"state": "closed", "refunded": 3}, "one short")
    eq(await t.run("campaign_close", f), {"state": "closed", "refunded": 0}, "exactly reached")
    eq(await t.run("campaign_close", m), {"state": "closed", "refunded": 0}, "more than reached")
    eq([(await t.row("pledge", p))["refunded"] for p in ps], [False, True, False, True, True], "refunds")
    eq([(await t.row("campaign", x))["state"] for x in (c, f, m)], ["closed"] * 3, "states")


async def campaign_top(t: T):
    o, c = [await t.new("campaign", goal=9, raised=0, state="open", least=1) for _ in range(2)]
    for camp, who, amount, back in ((o, "Zed", 90, False), (o, "Ann", 30, False), (c, "Zed", 8, False), (c, "Ann", 3, False), (c, "Bob", 20, False), (c, "Ann", 5, False), (c, "Ann", 70, True)):
        await t.new("pledge", campaign=camp, donor=who, amount=amount, refunded=back)
    eq(await t.run("campaign_top", c, count=9), [{"donor": "Bob", "total": 20}, {"donor": "Ann", "total": 8}, {"donor": "Zed", "total": 8}], "only this campaign")
    eq(await t.run("campaign_top", c, count=1), [{"donor": "Bob", "total": 20}], "the first one")


# --- car charging


async def charge_cost(t: T):
    s = await t.new("station", plugs=1, rate=7, idle_fee=1000, broken=False, sold=0)
    for kwh, idle, want in ((3, 14, 21), (3, 15, 21), (3, 19, 4021), (3, 20, 5021), (3, 21, 5021), (900, 99, 11300)):
        eq(await t.run("charge_cost", s, kwh=kwh, idle=idle), want, f"{kwh} kWh, {idle} idle")


async def station_start(t: T):
    o, s = [await t.new("station", plugs=n, rate=1, idle_fee=1, broken=False, sold=0) for n in (3, 2)]
    for station, plate, on in ((o, "A", True), (o, "B", True), (s, "C", True), (s, "D", False), (s, "E", False)):
        await t.new("charge", station=station, plate=plate, active=on, kwh=0, cost=0)
    eq(await t.run("station_start", s, plate="N"), {"station": s, "plate": "N", "active": True}, "ended charges and other stations use no plug here")
    await t.run("station_start", s, status=409, plate="M")
    await t.run("station_start", o, status=409, plate="N")
    await refused(t, "charge", 6)


async def charge_stop(t: T):
    o, s = [await t.new("station", plugs=2, rate=r, idle_fee=f, broken=False, sold=n) for r, f, n in ((50, 50, 1), (10, 5, 7))]
    x, c = await t.new("charge", station=o, plate="B", active=True, kwh=0, cost=0), await t.new("charge", station=s, plate="A", active=True, kwh=0, cost=0)
    eq(await t.run("charge_stop", c, kwh=3, idle=0), {"id": c, "station": s, "kwh": 3, "cost": 30, "active": False}, "charge")
    eq([(await t.row("station", i))["sold"] for i in (o, s)], [1, 10], "sold")
    eq([(await t.row("charge", i))["active"] for i in (x, c)], [True, False], "active")


# --- conference


async def talk_schedule(t: T):
    k = await t.new("talk", title="A", minutes=60)
    await t.run("talk_schedule", k, status=400, hall="Red", start=1381)
    eq((await t.row("talk", k))["start"], None, "unchanged after a refusal")
    eq(await t.run("talk_schedule", k, hall="Red", start=1380), {"id": k, "hall": "Red", "start": 1380}, "ends exactly at midnight")
    eq(await t.run("talk_schedule", k, hall="Red", start=1350), {"start": 1350}, "it doesn't overlap with itself")
    o = await t.new("talk", title="B", minutes=300)
    await t.run("talk_schedule", o, status=409, hall="Red", start=1140)
    eq(await t.run("talk_schedule", o, hall="Red", start=1050), {"start": 1050}, "ends when the other one starts")
    eq(await t.run("talk_schedule", k, hall="Blue", start=1100), {"hall": "Blue", "start": 1100}, "to another hall")
    eq(await t.row("talk", k), {"hall": "Blue", "start": 1100}, "stored")
    s = await t.new("talk", title="C", minutes=5)
    await t.run("talk_schedule", s, status=409, hall="Red", start=1200)


async def talk_rate(t: T):
    o, k = [await t.new("talk", title=n, minutes=30, start=600, hall=n) for n in "OK"]
    x, y = await t.new("rating", talk=o, guest="x", stars=1), await t.new("rating", talk=o, guest="y", stars=2)
    eq(await t.run("talk_rate", k, guest="x", stars=5), {"average": 5, "votes": 1}, "ratings of another talk don't count")
    await t.run("talk_rate", k, guest="z", stars=4)
    eq(await t.run("talk_rate", k, guest="y", stars=4), {"average": 4.33, "votes": 3}, "2 decimals")
    eq([(await t.row("rating", i))["stars"] for i in (x, y)], [1, 2], "the other talk's ratings stay")


async def talk_programme(t: T):
    for title, hall, start, minutes in (("Alpha", "Red", 1259, 62), ("Zulu", "Red", 0, 9), ("Mike", "Red", 539, 1), ("X", "Blue", 5, 5)):
        await t.new("talk", title=title, minutes=minutes, hall=hall, start=start)
    eq(await t.run("talk_programme", hall="Red"), [{"title": "Zulu", "from": "00:00", "to": "00:09"}, {"title": "Mike", "from": "08:59", "to": "09:00"},
                                                    {"title": "Alpha", "from": "20:59", "to": "22:01"}], "Red")
    eq(await t.run("talk_programme", hall="Green"), [], "an empty hall")


# --- pharmacy


async def script_dispense(t: T):
    o, m = [await t.new("medicine", name=n, minimum=0) for n in "OM"]
    x = await t.new("batch", medicine=o, amount=50, best_before=day(30))
    a, b = await t.new("batch", medicine=m, amount=3, best_before=day(90)), await t.new("batch", medicine=m, amount=4, best_before=day(0))
    old = await t.new("batch", medicine=m, amount=9, best_before=day(-1))
    s, big, r = [await t.new("script", medicine=m, patient="P", amount=n, repeats=2) for n in (7, 8, 1)]
    await t.run("script_dispense", big, status=409)
    eq((await t.row("script", big))["repeats"], 2, "repeats after a refusal")
    eq(await t.run("script_dispense", s), {"given": 7, "repeats": 1}, "all there is, also what is best before today")
    eq([(await t.row("batch", i))["amount"] for i in (x, a, b, old)], [50, 0, 0, 9], "amounts")
    eq([(await t.row("script", i))["repeats"] for i in (s, big, r)], [1, 2, 2], "repeats")


async def batch_discard(t: T):
    ids = []
    for amount, on in ((5, "2026-02-01"), (3, "2025-12-31"), (0, "2026-01-31"), (8, "2026-03-01")):
        ids.append(await t.new("batch", medicine=await t.new("medicine", name="M", minimum=0), amount=amount, best_before=on))
    eq(await t.run("batch_discard", day="2026-02-01"), {"batches": 2, "units": 3}, "an empty batch is a batch too")
    eq([r["id"] for r in await t.rows("batch")], [ids[0], ids[3]], "left")


async def medicine_shortages(t: T):
    a, b, c, d = [await t.new("medicine", name=n, minimum=m) for n, m in (("Zinc", 10), ("Argon", 10), ("Mace", 10), ("Iron", 5))]
    for m, amount, on in ((a, 1, FAR), (b, 9, FAR), (b, 90, day(-1)), (c, 10, day(0)), (d, 2, day(0)), (d, 2, FAR)):
        await t.new("batch", medicine=m, amount=amount, best_before=on)
    eq(await t.run("medicine_shortages"), [{"name": "Argon", "stock": 9, "order": 11}, {"name": "Iron", "stock": 4, "order": 6}, {"name": "Zinc", "stock": 1, "order": 19}], "by name")


# --- laundry


async def machine_wash(t: T):
    o, m = [await t.new("machine", name=n, price=200, kilos=8, out_of_order=False) for n in "OM"]
    p, u = await t.new("tenant", credit=50), await t.new("tenant", credit=400)
    await t.new("load", machine=o, tenant=p, start=300, end=360)
    await t.new("load", machine=m, tenant=p, start=500, end=560)
    await t.run("machine_wash", m, status=409, tenant=u, kilos=1, start=441)
    await t.run("machine_wash", m, status=409, tenant=u, kilos=1, start=559)
    await t.run("machine_wash", m, status=402, tenant=p, kilos=1, start=0)
    await refused(t, "load", 2)
    eq(await t.run("machine_wash", m, tenant=u, kilos=1, start=440), {"machine": m, "tenant": u, "start": 440, "end": 500}, "ends when the next one starts")
    eq(await t.run("machine_wash", m, tenant=u, kilos=1, start=300), {"end": 360}, "another machine's load doesn't matter, and the credit is just enough")
    eq([(await t.row("tenant", x))["credit"] for x in (p, u)], [50, 0], "credit")


async def machine_fail(t: T):
    o, m = [await t.new("machine", name=n, price=p, kilos=5, out_of_order=False) for n, p in (("O", 900), ("M", 30))]
    a, b, c = [await t.new("tenant", credit=n) for n in (1, 2, 3)]
    ids = [await t.new("load", machine=x, tenant=who, start=s, end=s + 60) for x, who, s in ((o, c, 500), (m, a, 99), (m, a, 100), (m, b, 400), (m, b, 600))]
    eq(await t.run("machine_fail", m, minute=100), {"cancelled": 3, "refunded": 90}, "answer")
    eq([(await t.row("tenant", x))["credit"] for x in (a, b, c)], [31, 62, 3], "every tenant gets the price for each load")
    eq([r["id"] for r in await t.rows("load")], ids[:2], "loads left")
    eq([(await t.row("machine", x))["out_of_order"] for x in (o, m)], [False, True], "out of order")
    q = await t.new("machine", name="Q", price=5, kilos=5, out_of_order=False)
    eq(await t.run("machine_fail", q, minute=0), {"cancelled": 0, "refunded": 0}, "no loads")
    eq((await t.row("machine", q))["out_of_order"], True, "out of order without loads")


async def machine_use(t: T):
    a, b, c = [await t.new("machine", name=n, price=1, kilos=5, out_of_order=False) for n in ("Zeta", "Beta", "Mu")]
    u = await t.new("tenant", credit=0)
    for m, start, end in ((a, 100, 130), (b, 99, 159), (b, 170, 230), (b, 199, 299), (b, 200, 260), (c, 10, 20)):
        await t.new("load", machine=m, tenant=u, start=start, end=end)
    eq(await t.run("machine_use", begin=100, until=200), [{"name": "Beta", "loads": 2, "minutes": 160}, {"name": "Mu", "loads": 0, "minutes": 0}, {"name": "Zeta", "loads": 1, "minutes": 30}],
       "a load counts by its start, also when it ends later")


# --- lost and found


async def thing_claim(t: T):
    o, i = [await t.new("thing", kind="hat", colour="Dark Blue", found_on="2026-02-10", returned=False) for _ in range(2)]
    await t.new("claim", thing=o, person="Ann", state="open")
    await t.new("claim", thing=i, person="Bob", state="open")
    eq(await t.run("thing_claim", i, person="Ann", colour="dark BLUE", lost_on="2026-02-09"), {"thing": i, "person": "Ann", "state": "open"}, "a claim on another thing doesn't matter")
    await t.run("thing_claim", i, status=409, person="Bob", colour="dark blue", lost_on="2026-02-09")
    await refused(t, "claim", 3)


async def claim_accept(t: T):
    o, i = [await t.new("thing", kind="hat", colour="red", found_on="2026-02-10", returned=False) for _ in range(2)]
    x, a, b, c = [await t.new("claim", thing=k, person=p, state="open") for k, p in ((o, "A"), (i, "A"), (i, "B"), (i, "C"))]
    eq(await t.run("claim_accept", a), {"id": a, "thing": i, "person": "A", "state": "accepted"}, "claim")
    eq([(await t.row("claim", k))["state"] for k in (x, a, b, c)], ["open", "accepted", "refused", "refused"], "states")
    eq([(await t.row("thing", k))["returned"] for k in (o, i)], [False, True], "returned")
    await t.run("claim_accept", a, status=409)


async def thing_unclaimed(t: T):
    ids = [await t.new("thing", kind=k, colour="x", found_on=d, returned=back) for k, d, back in
           (("key", "2026-02-19", False), ("hat", "2026-02-20", False), ("bag", "2026-01-01", False), ("cap", "2026-01-15", False), ("pen", "2026-01-02", True))]
    await t.new("claim", thing=ids[2], person="A", state="refused")
    await t.new("claim", thing=ids[2], person="B", state="open")
    eq(await t.run("thing_unclaimed", day="2026-03-01", days=10), [{"id": ids[3], "kind": "cap", "waiting": 45}, {"id": ids[0], "kind": "key", "waiting": 10}], "exactly ten days is enough")


# --- water meters


async def water_price(t: T):
    h, g = await t.new("house", address="A", people=1, meter=0), await t.new("house", address="B", people=4, meter=0)
    for house, used, want in ((h, 10, 1500), (h, 11, 1800), (h, 9, 1400), (g, 40, 4500), (g, 41, 4800), (g, 1, 600)):
        eq(await t.run("water_price", house, used=used), want, f"{used}")


async def house_read(t: T):
    o, h = [await t.new("house", address=a, people=1, meter=100) for a in "OH"]
    await t.new("bill", house=o, day="2026-02-03", used=1, amount=1, paid=False)
    await t.new("bill", house=h, day="2025-02-03", used=1, amount=1, paid=True)
    eq(await t.run("house_read", h, value=105, day="2026-02-10"), {"house": h, "used": 5, "amount": 1000}, "another house's bill, or last year's, doesn't matter")
    await t.run("house_read", h, status=409, value=110, day="2026-02-01")
    eq([(await t.row("house", x))["meter"] for x in (o, h)], [100, 105], "meters")
    await refused(t, "bill", 3)


async def house_debts(t: T):
    a, b, c = [await t.new("house", address=x, people=1, meter=0) for x in ("Zoo 1", "Elm 2", "Ash 3")]
    for h, amount, paid, on in ((a, 90, False, "2026-01-01"), (b, 40, False, "2026-02-01"), (b, 50, False, "2026-03-01"), (b, 60, True, "2025-01-01"), (c, 10, False, "2026-01-01")):
        await t.new("bill", house=h, used=1, amount=amount, paid=paid, day=on)
    eq(await t.run("house_debts"), [{"address": "Elm 2", "owes": 90, "since": "2026-02-01"}, {"address": "Zoo 1", "owes": 90, "since": "2026-01-01"},
                                    {"address": "Ash 3", "owes": 10, "since": "2026-01-01"}], "a paid bill has no say in since")


# --- newsletters


async def letter_send(t: T):
    o, n = await t.new("letter", title="O", topic="news"), await t.new("letter", title="N", topic="sport")
    ids = [await t.new("reader", email=e, topic=tp, active=on, bounces=0) for e, tp, on in (("a", "news", True), ("b", "all", False), ("c", "sport", True), ("d", "all", True))]
    eq(await t.run("letter_send", n, day="2026-04-01"), {"sent": 2}, "answer")
    eq([(r["letter"], r["reader"]) for r in await t.rows("delivery")], [(n, ids[2]), (n, ids[3])], "deliveries")
    eq([(await t.row("letter", x))["sent_on"] for x in (o, n)], [None, "2026-04-01"], "sent_on")
    await t.run("letter_send", n, status=409, day="2026-04-01")
    await refused(t, "delivery", 2)


async def reader_bounce(t: T):
    o, r = [await t.new("reader", email=e, topic="news", active=True, bounces=b) for e, b in (("o", 2), ("r", 0))]
    eq(await t.run("reader_bounce", r), {"id": r, "bounces": 1, "active": True}, "first")
    eq([await t.row("reader", x) for x in (o, r)], [{"bounces": 2, "active": True}, {"bounces": 1, "active": True}], "stored")
    await t.run("reader_bounce", o)
    eq(await t.row("reader", o), {"bounces": 3, "active": False}, "third is stored")
    await t.run("reader_bounce", o, status=409)
    eq((await t.row("reader", o))["bounces"], 3, "after a refusal")


async def letter_rates(t: T):
    a, b, c = [await t.new("letter", title=n, topic="news", sent_on=d) for n, d in (("A", "2026-01-02"), ("M", "2026-03-01"), ("B", "2026-02-01"))]
    r = await t.new("reader", email="a", topic="news", active=False, bounces=0)
    for letter, opened in ((a, True), (a, True), (a, False), (b, True), (c, True), (c, False), (c, False), (c, False), (c, False), (c, False)):
        await t.new("delivery", letter=letter, reader=r, opened=opened)
    eq(await t.run("letter_rates"), [{"title": "M", "sent": 1, "percent": 100}, {"title": "B", "sent": 6, "percent": 17}, {"title": "A", "sent": 3, "percent": 67}], "the latest first")


# --- carpool


async def ride_join(t: T):
    o, r = [await t.new("ride", driver="Dan", town="X", seats=n, leaves=day(0)) for n in (9, 2)]
    for ride, person, waiting in ((o, "Ann", False), (o, "Bob", False), (r, "Eve", False), (r, "Flo", True)):
        await t.new("seat", ride=ride, person=person, bags=0, waiting=waiting)
    await t.run("ride_join", r, status=409, person="Flo", bags=0)
    await refused(t, "seat", 4)
    eq(await t.run("ride_join", r, person="Ann", bags=2), {"ride": r, "person": "Ann", "bags": 2, "waiting": False}, "leaves today, and is on another ride")
    eq(await t.run("ride_join", r, person="Gus", bags=0), {"waiting": True}, "now it is full")
    await t.run("ride_join", await t.new("ride", driver="Dan", town="X", seats=2, leaves=day(-1)), status=410, person="Ann", bags=0)


async def seat_leave(t: T):
    o, r = [await t.new("ride", driver="D", town="X", seats=3, leaves=FAR) for _ in range(2)]
    z = await t.new("seat", ride=o, person="Z", bags=0, waiting=True)
    a, b, c, d = [await t.new("seat", ride=r, person=p, bags=0, waiting=w) for p, w in (("A", False), ("B", False), ("C", True), ("D", True))]
    eq(await t.run("seat_leave", b), {"moved_up": "C"}, "the one who waits longest, not one who has a seat")
    eq([(x["id"], x["waiting"]) for x in await t.rows("seat")], [(z, True), (a, False), (c, False), (d, True)], "seats")
    eq(await t.run("seat_leave", d), {"moved_up": None}, "one who waits")
    eq(await t.run("seat_leave", a), {"moved_up": None}, "nobody waits for this ride")
    eq([(x["id"], x["waiting"]) for x in await t.rows("seat")], [(z, True), (c, False)], "left")


async def ride_search(t: T):
    a, b, c, d, e = [await t.new("ride", driver=n, town="Bonn", seats=2, leaves=on) for n, on in
                     (("Z", "2026-05-08"), ("Y", "2026-05-01"), ("X", "2026-04-30"), ("W", "2026-05-01"), ("V", "2026-05-03"))]
    for ride, person, waiting in ((a, "A", True), (a, "B", True), (b, "A", True), (b, "B", True), (d, "A", False), (e, "A", False), (e, "B", False)):
        await t.new("seat", ride=ride, person=person, bags=0, waiting=waiting)
    eq(await t.run("ride_search", town="bonn", begin="2026-05-01", until="2026-05-08"),
       [{"id": b, "driver": "Y", "free": 2}, {"id": d, "driver": "W", "free": 1}, {"id": a, "driver": "Z", "free": 2}], "both ends included, and people who wait take no seat")


# --- raffle


async def raffle_sell(t: T):
    o, r = [await t.new("raffle", prize="P", size=n, drawn=False) for n in (9, 4)]
    for n in (1, 2, 3):
        await t.new("ticket", raffle=o, buyer="Zed", number=n)
    eq(await t.run("raffle_sell", r, buyer="Ann", count=1), {"numbers": [1]}, "its own numbers")
    await t.run("raffle_sell", r, status=409, buyer="Bob", count=4)
    await refused(t, "ticket", 4)
    eq(await t.run("raffle_sell", r, buyer="Bob", count=3), {"numbers": [2, 3, 4]}, "to the last one")
    await t.run("raffle_sell", r, status=409, buyer="Bob", count=1)
    eq([(x["raffle"], x["buyer"], x["number"]) for x in await t.rows("ticket")][3:], [(r, "Ann", 1), (r, "Bob", 2), (r, "Bob", 3), (r, "Bob", 4)], "tickets")


async def raffle_draw(t: T):
    o, r = [await t.new("raffle", prize="P", size=9, drawn=False) for _ in range(2)]
    for raffle, buyer, number in ((o, "Zed", 2), (o, "Bob", 5), (o, "Bob", 6), (r, "Ann", 1), (r, "Bob", 2), (r, "Bob", 3)):
        await t.new("ticket", raffle=raffle, buyer=buyer, number=number)
    await t.run("raffle_draw", r, status=404, number=5)
    eq((await t.row("raffle", r))["drawn"], False, "after a refusal")
    eq(await t.run("raffle_draw", r, number=2), {"winner": "Bob", "tickets": 2}, "only this raffle's tickets")
    eq([(await t.row("raffle", x))["winner"] for x in (o, r)], [None, "Bob"], "winners")


async def raffle_chances(t: T):
    o, r = [await t.new("raffle", prize="P", size=9, drawn=False) for _ in range(2)]
    for i, (raffle, buyer) in enumerate(((o, "Zed"), (o, "Ann"), (r, "Zed"), (r, "Max"), (r, "Max"), (r, "Max"), (r, "Bea"), (r, "Bea"), (r, "Max")), 1):
        await t.new("ticket", raffle=raffle, buyer=buyer, number=i)
    eq(await t.run("raffle_chances", r), [{"buyer": "Bea", "tickets": 2, "percent": 28.6}, {"buyer": "Max", "tickets": 4, "percent": 57.1}, {"buyer": "Zed", "tickets": 1, "percent": 14.3}],
       "by buyer, not by tickets")


# --- radio


async def song_wish(t: T):
    a, b, c, s = [await t.new("song", title=x, artist="A", seconds=1, banned=False, wishes=5, plays=0) for x in "ABCS"]
    for song, who in ((a, "Cy"), (b, "Cy"), (a, "Di"), (b, "Di"), (c, "Di")):
        await t.new("wish", song=song, listener=who)
    eq(await t.run("song_wish", s, listener="Cy"), {"id": s, "wishes": 6}, "the third wish is fine")
    await t.run("song_wish", s, status=429, listener="Di")
    await refused(t, "wish", 6)
    eq([(await t.row("song", x))["wishes"] for x in (a, s)], [5, 6], "wishes")


async def song_play(t: T):
    x, a, b, c = [await t.new("song", title=n, artist="A", seconds=1, banned=off, wishes=w, plays=p) for n, off, w, p in (("X", True, 4, 0), ("A", False, 1, 4), ("B", False, 3, 2), ("C", False, 3, 0))]
    for song in (x, x, x, x, a, b, b, b, c, c, c):
        await t.new("wish", song=song, listener="L")
    eq(await t.run("song_play"), {"id": b, "wishes": 0, "plays": 3}, "the lowest id of two")
    eq([w["song"] for w in await t.rows("wish")], [x, x, x, x, a, c, c, c], "its wishes are used")
    await t.run("song_play")
    eq(await t.run("song_play"), {"id": a, "wishes": 0, "plays": 5}, "one wish is enough")
    await t.run("song_play", status=404)
    eq([await t.row("song", s) for s in (x, c)], [{"wishes": 4, "plays": 0}, {"wishes": 0, "plays": 1}], "stored")


async def song_artists(t: T):
    for artist, seconds, plays in (("Zed", 100, 3), ("Abe", 300, 1), ("Max", 1000, 1), ("Non", 999, 0), ("Max", 10, 0), ("Kim", 7, 1)):
        await t.new("song", title="t", artist=artist, seconds=seconds, banned=False, wishes=0, plays=plays)
    eq(await t.run("song_artists"), [{"artist": "Max", "minutes": 16.67}, {"artist": "Abe", "minutes": 5}, {"artist": "Zed", "minutes": 5}, {"artist": "Kim", "minutes": 0.12}], "airtime")


# --- greenhouse


async def plant_water(t: T):
    o, k = [await t.new("tank", name=n, litres=x) for n, x in (("O", 50), ("K", 6))]
    q, p = [await t.new("plant", name=n, tank=k, need=3, every=1, watered=w) for n, w in (("Q", "2026-05-03"), ("P", "2026-05-02"))]
    eq(await t.run("plant_water", p, day="2026-05-03"), {"id": p, "watered": "2026-05-03"}, "another plant was watered that day")
    await t.run("plant_water", q, day="2026-05-04")
    eq([(await t.row("tank", x))["litres"] for x in (o, k)], [50, 0], "tanks, down to the last litre")
    await t.run("plant_water", p, status=507, day="2026-05-05")
    eq([(await t.row("plant", x))["watered"] for x in (q, p)], ["2026-05-04", "2026-05-03"], "watered")


async def plant_thirsty(t: T):
    k = await t.new("tank", name="K", litres=1)
    for name, every, last in (("Zinnia", 5, None), ("Aloe", 5, None), ("Yucca", 2, "2026-05-01"), ("Bean", 4, "2026-04-29"), ("Dill", 1, "2026-05-08"), ("Fig", 3, "2026-05-08")):
        await t.new("plant", name=name, tank=k, need=1, every=every, watered=last)
    eq(await t.run("plant_thirsty", day="2026-05-10"), [{"name": "Aloe", "late": None}, {"name": "Zinnia", "late": None}, {"name": "Bean", "late": 7}, {"name": "Yucca", "late": 7}, {"name": "Dill", "late": 1}], "thirsty")


async def tank_lasts(t: T):
    k, o = [await t.new("tank", name=n, litres=x) for n, x in (("K", 10), ("O", 100))]
    await t.new("plant", name="A", tank=k, need=1, every=3)
    await t.new("plant", name="B", tank=k, need=2, every=3)
    await t.new("plant", name="C", tank=o, need=1, every=3)
    eq(await t.run("tank_lasts", o), {"per_day": 0.33, "days": 300}, "days come from the sum before rounding")
    eq(await t.run("tank_lasts", k), {"per_day": 1, "days": 10}, "two plants")


# --- freight


async def container_pack(t: T):
    o, c = [await t.new("container", code=n, port="Oslo", max_kg=100, sealed=False, parcels=0) for n in "OC"]
    await t.new("parcel", kg=5, port="Oslo", container=o)
    await t.new("parcel", kg=70, port="Oslo", container=c)
    a, b = [await t.new("parcel", kg=kg, port="Oslo") for kg in (31, 30)]
    await t.run("container_pack", c, status=413, parcel=a)
    eq((await t.row("parcel", a))["container"], None, "after a refusal")
    eq(await t.run("container_pack", c, parcel=b), {"kg": 100, "room": 0}, "another container's parcels, and loose ones, don't count")
    await t.run("container_pack", o, status=409, parcel=b)
    eq([(await t.row("parcel", x))["container"] for x in (a, b)], [None, c], "parcels")


async def container_seal(t: T):
    o, c = [await t.new("container", code=n, port="Oslo", max_kg=21, sealed=False, parcels=0) for n in "OC"]
    await t.new("parcel", kg=99, port="Oslo", container=o)
    await t.new("parcel", kg=99, port="Oslo")
    await t.new("parcel", kg=10, port="Oslo", container=c)
    await t.run("container_seal", c, status=409, force=False)
    eq((await t.row("container", c))["sealed"], False, "10 is less than half of 21")
    await t.new("parcel", kg=1, port="Oslo", container=c)
    eq(await t.run("container_seal", c, force=False), {"id": c, "sealed": True, "parcels": 2}, "11 is not")
    eq([await t.row("container", x) for x in (o, c)], [{"sealed": False, "parcels": 0}, {"sealed": True, "parcels": 2}], "stored")
    await t.run("container_seal", c, status=409, force=True)


async def parcel_waiting(t: T):
    c = await t.new("container", code="C", port="Oslo", max_kg=9, sealed=False, parcels=0)
    for port, kg, inside in (("Riga", 9, None), ("Aden", 2, None), ("Aden", 4, None), ("Riga", 3, None), ("Riga", 50, c), ("Kiel", 20, None), ("Bari", 1, c)):
        await t.new("parcel", kg=kg, port=port, container=inside)
    eq(await t.run("parcel_waiting"), [{"port": "Aden", "parcels": 2, "kg": 6, "heaviest": 4}, {"port": "Kiel", "parcels": 1, "kg": 20, "heaviest": 20}, {"port": "Riga", "parcels": 2, "kg": 12, "heaviest": 9}], "waiting")


# --- ladder


async def player_challenge(t: T):
    ps = [await t.new("player", name=f"P{i}", rank=i) for i in (6, 5, 4, 3, 2, 1)]
    six, five, four, three, two, one = ps
    await t.new("match", player=six, rival=five, result="won")
    await t.new("match", player=five, rival=four, result="lost")
    await t.new("match", player=two, rival=one, result="open")
    eq(await t.run("player_challenge", six, rival=five), {"player": six, "rival": five, "result": "open"}, "finished matches and other people's don't count")
    await t.run("player_challenge", three, status=409, rival=one)
    await t.run("player_challenge", four, status=409, rival=two)
    await t.run("player_challenge", three, status=400, rival=four)
    await refused(t, "match", 4)
    eq(await t.run("player_challenge", four, rival=three), {"player": four, "rival": three}, "ranks count, not ids")


async def match_finish(t: T):
    e, d, c, b, a, z = [await t.new("player", name=n, rank=r) for n, r in (("E", 5), ("D", 4), ("C", 3), ("B", 2), ("A", 1), ("Z", 6))]
    m, o = await t.new("match", player=d, rival=b, result="open"), await t.new("match", player=z, rival=e, result="open")
    eq(await t.run("match_finish", m, won=True), {"id": m, "result": "won"}, "match")
    eq([(await t.row("player", x))["rank"] for x in (a, b, c, d, e, z)], [1, 3, 4, 2, 5, 6], "ranks")
    eq((await t.row("match", o))["result"], "open", "another match")
    eq(await t.run("match_finish", o, won=False), {"id": o, "result": "lost"}, "lost")
    eq([(await t.row("player", x))["rank"] for x in (a, b, c, d, e, z)], [1, 3, 4, 2, 5, 6], "ranks stay")
    eq([(await t.row("match", x))["result"] for x in (m, o)], ["won", "lost"], "stored")


async def player_record(t: T):
    a, b, c = [await t.new("player", name=n, rank=r) for r, n in enumerate("ABC", 1)]
    for p, r, res in ((c, b, "won"), (b, a, "won"), (b, a, "open"), (c, b, "lost"), (c, b, "open"), (c, a, "won")):
        await t.new("match", player=p, rival=r, result=res)
    eq([await t.run("player_record", x) for x in (a, b, c)], [{"played": 2, "wins": 0, "losses": 2}, {"played": 3, "wins": 2, "losses": 1}, {"played": 3, "wins": 2, "losses": 1}], "records")
    eq(await t.run("player_record", await t.new("player", name="N", rank=9)), {"played": 0, "wins": 0, "losses": 0}, "none")


STRONGER = {k: v for k, v in list(globals().items()) if callable(v) and getattr(v, "__module__", "") == __name__ and k not in ("day", "refused")}
assert len(STRONGER) == 60, len(STRONGER)
