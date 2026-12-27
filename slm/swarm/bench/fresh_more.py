"""The other ten held-out briefs of the second set, see fresh.py."""

from slm.swarm.bench.core import Brief, E, Op, T, eq
from slm.swarm.bench.fresh import FIRST

# --- laundry ----------------------------------------------------------------------


async def t_wash(t: T):
    m = await t.new("machine", price=200, kilos=8, out_of_order=False)
    u = await t.new("tenant", credit=500)
    eq(await t.run("machine_wash", m, tenant=u, kilos=8, start=100), {"machine": m, "tenant": u, "start": 100, "end": 160}, "load")
    eq((await t.row("tenant", u))["credit"], 300, "credit")
    await t.run("machine_wash", m, status=409, tenant=u, kilos=1, start=159)
    await t.run("machine_wash", m, status=400, tenant=u, kilos=9, start=300)
    await t.run("machine_wash", m, status=404, tenant=999, kilos=1, start=300)
    await t.run("machine_wash", m, tenant=u, kilos=1, start=160)
    await t.run("machine_wash", m, status=402, tenant=u, kilos=1, start=500)
    await t.run("machine_wash", await t.new("machine", price=0, kilos=8, out_of_order=True), status=409, tenant=u, kilos=1, start=1)


async def t_break(t: T):
    m, n = await t.new("machine", price=250), await t.new("machine", price=100)
    a, b = await t.new("tenant", credit=0), await t.new("tenant", credit=10)
    for mach, who, start, end in ((m, a, 0, 60), (m, a, 100, 160), (m, a, 200, 260), (m, b, 90, 150), (n, b, 100, 160)):
        await t.new("load", machine=mach, tenant=who, start=start, end=end)
    eq(await t.run("machine_fail", m, minute=100), {"cancelled": 2, "refunded": 500}, "answer")
    eq([(await t.row("tenant", x))["credit"] for x in (a, b)], [500, 10], "credit")
    eq([r["start"] for r in await t.rows("load")], [0, 90, 100], "loads left")
    eq((await t.row("machine", m))["out_of_order"], True, "out of order")
    await t.run("machine_fail", m, status=409, minute=100)


async def t_use(t: T):
    a, b = await t.new("machine", name="B1"), await t.new("machine", name="A1")
    u = await t.new("tenant")
    for m, start in ((a, 0), (a, 70), (a, 1000)):
        await t.new("load", machine=m, tenant=u, start=start, end=start + 60)
    eq(await t.run("machine_use", begin=0, until=1000), [{"name": "A1", "loads": 0, "minutes": 0}, {"name": "B1", "loads": 2, "minutes": 120}], "use")


LAUNDRY = Brief(
    "laundry", "fresh", "The laundry room of a block of flats. Times are minutes since the start of the week, money is in whole cents.",
    {"tenant": ["name text required", "credit int default 0 min 0"],
     "machine": ["name text required", "price int default 0 min 0", "kilos int default 5 min 1", "out_of_order bool default false"],
     "load": ["machine ref(machine) required", "tenant ref(tenant) required", "start int required min 0", "end int required min 0"]},
    [Op("wash", "action", "machine", "one",
        "A tenant books the machine for 60 minutes from start. An unknown tenant is 404. More kilos than the machine takes is 400. A machine that is "
        "out of order, or that has a load overlapping these 60 minutes, is 409. A tenant whose credit is below the price is 402. Take the price "
        "from the credit, create the load with its end, and return it.",
        """
async def machine_wash(db, machine, tenant, kilos, start):
    who = await db.get("tenants", tenant)
    if who is None:
        raise Fail(404, "no such tenant")
    if kilos > machine["kilos"]:
        raise Fail(400, "too heavy")
    if machine["out_of_order"] or any(x["start"] < start + 60 and start < x["end"] for x in await db.find("loads", machine=machine["id"])):
        raise Fail(409, "not free")
    if who["credit"] < machine["price"]:
        raise Fail(402, "too little credit")
    await db.update("tenants", tenant, credit=who["credit"] - machine["price"])
    return await db.insert("loads", machine=machine["id"], tenant=tenant, start=start, end=start + 60)
""", [E({"price": 5, "kilos": 6, "out_of_order": False}, ("tenant", {"credit": 9}), input={"tenant": 1, "kilos": 3, "start": 10}, returns={"start": 10, "end": 70}),
      E({"price": 5, "kilos": 2}, ("tenant", {"credit": 9}), input={"tenant": 1, "kilos": 3, "start": 10}, status=400),
      E({"price": 5, "kilos": 6}, ("tenant", {"credit": 4}), input={"tenant": 1, "kilos": 3, "start": 10}, status=402)],
        t_wash, inputs=["tenant int required", "kilos int required min 1", "start int required min 0"]),
     Op("fail", "action", "machine", "one",
        "The machine breaks down at that minute. If it is out of order already answer 409. Mark it out of order. Every load of this machine that "
        "starts at that minute or later is deleted and its tenant gets the price of the machine back as credit. Return {cancelled, refunded}: the "
        "number of loads deleted and the money given back in total.",
        """
async def machine_fail(db, machine, minute):
    if machine["out_of_order"]:
        raise Fail(409, "already out of order")
    await db.update("machines", machine["id"], out_of_order=True)
    lost = [x for x in await db.find("loads", machine=machine["id"]) if x["start"] >= minute]
    for x in lost:
        who = await db.get("tenants", x["tenant"])
        await db.update("tenants", who["id"], credit=who["credit"] + machine["price"])
        await db.delete("loads", x["id"])
    return {"cancelled": len(lost), "refunded": len(lost) * machine["price"]}
""", [E({"price": 5, "out_of_order": False}, ("load", {"start": 20, "end": 80}), input={"minute": 10}, returns={"cancelled": 1, "refunded": 5}, after={"out_of_order": True}),
      E({"out_of_order": True}, input={"minute": 10}, status=409)], t_break, inputs=["minute int required min 0"]),
     Op("use", "query", "machine", "all",
        "How much each machine is used: for every machine by name {name, loads, minutes}, counting the loads that start at begin or later and before "
        "until. minutes is the sum of their lengths.",
        """
async def machine_use(db, begin, until):
    out = []
    for m in sorted(await db.find("machines"), key=lambda m: m["name"]):
        loads = [x for x in await db.find("loads", machine=m["id"]) if begin <= x["start"] < until]
        out.append({"name": m["name"], "loads": len(loads), "minutes": sum(x["end"] - x["start"] for x in loads)})
    return out
""", [E({}, ("machine", {"name": "M"}), ("load", {"start": 5, "end": 65}), input={"begin": 0, "until": 10}, returns={"rows": 1, "loads": 1, "minutes": 60})],
        t_use, inputs=["begin int required min 0", "until int required min 0"])])


# --- lost and found ---------------------------------------------------------------


async def t_claim(t: T):
    i = await t.new("thing", kind="umbrella", colour="Red", found_on="2026-02-10")
    eq(await t.run("thing_claim", i, person="Ann", colour="red", lost_on="2026-02-10"), {"thing": i, "person": "Ann", "state": "open"}, "claim")
    await t.run("thing_claim", i, status=409, person="Ann", colour="red", lost_on="2026-02-10")
    await t.run("thing_claim", i, person="Bob", colour="RED", lost_on="2026-02-01")
    await t.run("thing_claim", i, status=400, person="Cy", colour="blue", lost_on="2026-02-01")
    await t.run("thing_claim", i, status=400, person="Cy", colour="red", lost_on="2026-02-11")
    await t.run("thing_claim", await t.new("thing", kind="hat", colour="red", found_on="2026-02-10", returned=True), status=410, person="Cy", colour="red", lost_on="2026-02-01")


async def t_accept(t: T):
    i, j = await t.new("thing", kind="hat", colour="red", found_on="2026-02-10"), await t.new("thing", kind="hat", colour="red", found_on="2026-02-10")
    a, b = await t.new("claim", thing=i, person="A"), await t.new("claim", thing=i, person="B")
    c, x = await t.new("claim", thing=i, person="C", state="refused"), await t.new("claim", thing=j, person="D")
    eq(await t.run("claim_accept", b), {"id": b, "state": "accepted"}, "claim")
    eq([(await t.row("claim", k))["state"] for k in (a, b, c, x)], ["refused", "accepted", "refused", "open"], "states")
    eq((await t.row("thing", i))["returned"], True, "returned")
    await t.run("claim_accept", a, status=409)


async def t_unclaimed(t: T):
    for kind, day, back in (("hat", "2026-01-01", False), ("hat", "2026-01-31", False), ("bag", "2026-01-05", False), ("bag", "2026-01-05", True), ("key", "2026-02-20", False)):
        await t.new("thing", kind=kind, colour="x", found_on=day, returned=back)
    await t.new("claim", thing=1, person="A", state="refused")
    await t.new("claim", thing=2, person="A", state="open")
    eq(await t.run("thing_unclaimed", day="2026-03-01", days=30), [{"id": 1, "kind": "hat", "waiting": 59}, {"id": 3, "kind": "bag", "waiting": 55}], "unclaimed")
    eq(len(await t.run("thing_unclaimed", day="2026-03-01", days=9)), 3, "a shorter wait")


LOST = Brief(
    "lost", "fresh", "The lost and found desk of a railway.",
    {"thing": ["kind text required", "colour text required", "found_on date required", "returned bool default false readonly"],
     "claim": ["thing ref(thing) required", "person text required", "state enum(open,accepted,refused) default open readonly"]},
    [Op("claim", "action", "thing", "one",
        "Someone says the thing is theirs. A thing that was returned already is 410. If the colour they name differs from the thing's colour, ignoring "
        "upper and lower case, or they lost it after it was found, answer 400. If the same person has a claim on this thing already answer 409. "
        "Create the claim and return it.",
        """
async def thing_claim(db, thing, person, colour, lost_on):
    if thing["returned"]:
        raise Fail(410, "already returned")
    if colour.lower() != thing["colour"].lower() or lost_on > thing["found_on"]:
        raise Fail(400, "does not match")
    if await db.find("claims", thing=thing["id"], person=person):
        raise Fail(409, "claimed before")
    return await db.insert("claims", thing=thing["id"], person=person)
""", [E({"colour": "red", "found_on": "2026-01-05", "returned": False}, input={"person": "A", "colour": "red", "lost_on": "2026-01-04"}, returns={"person": "A", "state": "open"}),
      E({"colour": "red", "found_on": "2026-01-05"}, input={"person": "A", "colour": "blue", "lost_on": "2026-01-04"}, status=400)],
        t_claim, inputs=["person text required", "colour text required", "lost_on date required"]),
     Op("accept", "action", "claim", "one",
        "The desk hands the thing over. Only an open claim can be accepted, others are 409. Set this claim to accepted, every other open claim on the "
        "same thing to refused, and the thing to returned. Return the claim.",
        """
async def claim_accept(db, claim):
    if claim["state"] != "open":
        raise Fail(409, "not open")
    for other in await db.find("claims", thing=claim["thing"], state="open"):
        await db.update("claims", other["id"], state="accepted" if other["id"] == claim["id"] else "refused")
    await db.update("things", claim["thing"], returned=True)
    return claim
""", [E({"state": "open"}, returns={"state": "accepted"}), E({"state": "refused"}, status=409)], t_accept),
     Op("unclaimed", "query", "thing", "all",
        "Things to give away: not returned, without an open claim, and found at least that many days before that day. Return {id, kind, waiting}, "
        "waiting being the days since it was found, longest wait first.",
        """
async def thing_unclaimed(db, day, days):
    out = []
    for x in await db.find("things", returned=False):
        waiting = (day - x["found_on"]).days
        if waiting >= days and not await db.find("claims", thing=x["id"], state="open"):
            out.append({"id": x["id"], "kind": x["kind"], "waiting": waiting})
    return sorted(out, key=lambda x: -x["waiting"])
""", [E({}, ("thing", {"kind": "hat", "found_on": "2026-01-01", "returned": False}), input={"day": "2026-01-11", "days": 5}, returns={"rows": 1, "kind": "hat", "waiting": 10})],
        t_unclaimed, inputs=["day date required", "days int required min 0"])])


# --- water meters -----------------------------------------------------------------


async def t_water_price(t: T):
    h = await t.new("house", people=2)
    for used, want in ((0, 500), (10, 1500), (20, 2500), (21, 2800), (30, 5500)):
        eq(await t.run("water_price", h, used=used), want, f"{used}")
    eq(await t.run("water_price", await t.new("house", people=3), used=30), 3500, "more people")


async def t_read(t: T):
    h = await t.new("house", people=1, meter=100)
    eq(await t.run("house_read", h, value=112, day="2026-02-01"), {"house": h, "used": 12, "amount": 2100, "paid": False}, "bill")
    eq((await t.row("house", h))["meter"], 112, "meter")
    await t.run("house_read", h, status=400, value=111, day="2026-03-01")
    await t.run("house_read", h, status=409, value=120, day="2026-02-28")
    eq(await t.run("house_read", h, value=112, day="2026-03-01"), {"used": 0, "amount": 500}, "nothing used")


async def t_debts(t: T):
    a, b, c = [await t.new("house", address=x, people=1) for x in ("Mill 1", "Lane 2", "Hill 3")]
    for h, amount, paid, day in ((a, 100, False, "2026-01-01"), (a, 50, False, "2025-12-01"), (b, 150, False, "2026-01-05"), (c, 900, True, "2026-01-01")):
        await t.new("bill", house=h, used=1, amount=amount, paid=paid, day=day)
    eq(await t.run("house_debts"), [{"address": "Lane 2", "owes": 150, "since": "2026-01-05"}, {"address": "Mill 1", "owes": 150, "since": "2025-12-01"}], "debts")


WATER = Brief(
    "water", "fresh", "Water meters and the bills of each house. Money is in whole cents.",
    {"house": ["address text required", "people int required min 1", "meter int default 0 min 0"],
     "bill": ["house ref(house) required", "day date required", "used int required min 0", "amount int required min 0", "paid bool default false"]},
    [Op("water_price", "helper", "house", "one",
        "The price of the used cubic metres: a fixed 500, plus 100 for each cubic metre up to 10 per person in the house, plus 300 for each cubic "
        "metre above that.",
        """
async def water_price(db, house, used):
    cheap = min(used, 10 * house["people"])
    return 500 + cheap * 100 + (used - cheap) * 300
""", [E({"people": 1}, input={"used": 4}, returns={"value": 900}), E({"people": 1}, input={"used": 12}, returns={"value": 2100})],
        t_water_price, inputs=["used int required min 0"]),
     Op("read", "action", "house", "one",
        "The meter of the house shows value on that day. A value lower than the house's meter is 400. A house gets one bill per calendar month: if it "
        "has a bill in the month of that day answer 409. Create a bill with used = value minus meter and amount from water_price, store the value as "
        "the house's meter, and return the bill.",
        """
async def house_read(db, house, value, day):
    if value < house["meter"]:
        raise Fail(400, "meters don't run backwards")
    if any((b["day"].year, b["day"].month) == (day.year, day.month) for b in await db.find("bills", house=house["id"])):
        raise Fail(409, "already billed")
    used = value - house["meter"]
    await db.update("houses", house["id"], meter=value)
    return await db.insert("bills", house=house["id"], day=day, used=used, amount=await water_price(db, house, used))
""", [E({"people": 1, "meter": 5}, input={"value": 9, "day": "2026-01-10"}, returns={"used": 4, "amount": 900}, after={"meter": 9}),
      E({"people": 1, "meter": 5}, input={"value": 4, "day": "2026-01-10"}, status=400)],
        t_read, inputs=["value int required min 0", "day date required"], uses=["water_price"]),
     Op("debts", "query", "house", "all",
        "Houses with unpaid bills: {address, owes, since}, where owes is the sum of the unpaid amounts and since the day of the oldest unpaid bill. "
        "Largest debt first, equal debts by address.",
        """
async def house_debts(db):
    out = []
    for h in await db.find("houses"):
        bills = await db.find("bills", house=h["id"], paid=False)
        if bills:
            out.append({"address": h["address"], "owes": sum(b["amount"] for b in bills), "since": min(b["day"] for b in bills)})
    return sorted(out, key=lambda x: (-x["owes"], x["address"]))
""", [E({}, ("house", {"address": "A"}), ("bill", {"amount": 7, "paid": False, "day": "2026-01-01"}), returns={"rows": 1, "address": "A", "owes": 7, "since": "2026-01-01"})],
        t_debts)])


# --- newsletters ------------------------------------------------------------------


async def t_send(t: T):
    n = await t.new("letter", topic="news")
    a, b, c, d = [await t.new("reader", email=e, topic=tp, active=on) for e, tp, on in (("a", "news", True), ("b", "all", True), ("c", "sport", True), ("d", "news", False))]
    eq(await t.run("letter_send", n, day="2026-04-01"), {"sent": 2}, "answer")
    eq([(r["reader"], r["opened"]) for r in await t.rows("delivery")], [(a, False), (b, False)], "deliveries")
    eq((await t.row("letter", n))["sent_on"], "2026-04-01", "sent_on")
    await t.run("letter_send", n, status=409, day="2026-04-02")


async def t_bounce(t: T):
    r = await t.new("reader", email="a", topic="news", active=True, bounces=1)
    eq(await t.run("reader_bounce", r), {"bounces": 2, "active": True}, "second")
    eq(await t.run("reader_bounce", r), {"bounces": 3, "active": False}, "third")
    await t.run("reader_bounce", r, status=409)


async def t_open_rate(t: T):
    x, y = await t.new("letter", title="X", topic="news", sent_on="2026-01-02"), await t.new("letter", title="Y", topic="news", sent_on="2026-01-01")
    await t.new("letter", title="Z", topic="news")
    await t.new("letter", title="W", topic="news", sent_on="2026-01-03")
    r = await t.new("reader", email="a", topic="news")
    for letter, opened in ((x, True), (x, False), (x, False), (y, True)):
        await t.new("delivery", letter=letter, reader=r, opened=opened)
    eq(await t.run("letter_rates"), [{"title": "W", "sent": 0, "percent": 0}, {"title": "X", "sent": 3, "percent": 33}, {"title": "Y", "sent": 1, "percent": 100}], "rates")


LETTERS = Brief(
    "letters", "fresh", "Newsletters by email.",
    {"reader": ["email text required", "topic enum(news,sport,all) default all", "active bool default true", "bounces int default 0 readonly"],
     "letter": ["title text required", "topic enum(news,sport) required", "sent_on date readonly"],
     "delivery": ["letter ref(letter) required", "reader ref(reader) required", "opened bool default false"]},
    [Op("send", "action", "letter", "one",
        "Sends the letter on that day. A letter that was sent before is 409. Create one delivery for each active reader whose topic is the topic of "
        "the letter or all, store the day in sent_on, and return {sent}, the number of deliveries.",
        """
async def letter_send(db, letter, day):
    if letter["sent_on"] is not None:
        raise Fail(409, "already sent")
    readers = [r for r in await db.find("readers", active=True) if r["topic"] in (letter["topic"], "all")]
    for r in readers:
        await db.insert("deliveries", letter=letter["id"], reader=r["id"])
    await db.update("letters", letter["id"], sent_on=day)
    return {"sent": len(readers)}
""", [E({"topic": "news", "sent_on": None}, ("reader", {"topic": "news", "active": True}), ("reader", {"topic": "sport", "active": True}),
        input={"day": "2026-01-01"}, returns={"sent": 1}, after={"sent_on": "2026-01-01"}),
      E({"topic": "news", "sent_on": "2026-01-01"}, input={"day": "2026-01-02"}, status=409)], t_send, inputs=["day date required"]),
     Op("bounce", "action", "reader", "one",
        "An email to the reader came back. A reader who is not active is 409. Add 1 to bounces, and at the third bounce set active to false. Return "
        "the reader.",
        """
async def reader_bounce(db, reader):
    if not reader["active"]:
        raise Fail(409, "not active")
    bounces = reader["bounces"] + 1
    return await db.update("readers", reader["id"], bounces=bounces, active=bounces < 3)
""", [E({"bounces": 0, "active": True}, returns={"bounces": 1, "active": True}), E({"bounces": 2, "active": True}, returns={"bounces": 3, "active": False}),
      E({"active": False}, status=409)], t_bounce),
     Op("rates", "query", "letter", "all",
        "How well sent letters are read: {title, sent, percent} for each letter that has sent_on, the latest first. sent is the number of deliveries, "
        "percent the share of them that was opened, rounded to a whole number, 0 if there are no deliveries.",
        """
async def letter_rates(db):
    out = []
    for x in sorted([x for x in await db.find("letters") if x["sent_on"]], key=lambda x: x["sent_on"], reverse=True):
        ds = await db.find("deliveries", letter=x["id"])
        out.append({"title": x["title"], "sent": len(ds), "percent": round(100 * sum(d["opened"] for d in ds) / len(ds)) if ds else 0})
    return out
""", [E({}, ("letter", {"title": "A", "sent_on": "2026-01-01"}), ("delivery", {"opened": True}), ("delivery", {"opened": False}),
        returns={"rows": 1, "title": "A", "sent": 2, "percent": 50})], t_open_rate)])


# --- carpool ----------------------------------------------------------------------


async def t_join(t: T):
    r = await t.new("ride", driver="Dan", seats=2, leaves="2999-01-01")
    eq(await t.run("ride_join", r, person="Ann", bags=1), {"ride": r, "person": "Ann", "bags": 1, "waiting": False}, "first")
    await t.run("ride_join", r, status=409, person="Ann", bags=0)
    await t.run("ride_join", r, status=400, person="Dan", bags=0)
    eq(await t.run("ride_join", r, person="Bob", bags=0), {"waiting": False}, "second")
    eq(await t.run("ride_join", r, person="Cy", bags=0), {"waiting": True}, "full")
    await t.run("ride_join", await t.new("ride", driver="Dan", seats=2, leaves="2020-01-01"), status=410, person="Ann", bags=0)


async def t_leave_ride(t: T):
    r, o = await t.new("ride", driver="D", seats=1, leaves="2999-01-01"), await t.new("ride", driver="D", seats=1, leaves="2999-01-01")
    a = await t.new("seat", ride=r, person="A", waiting=False)
    await t.new("seat", ride=o, person="Z", waiting=True)
    b, c = await t.new("seat", ride=r, person="B", waiting=True), await t.new("seat", ride=r, person="C", waiting=True)
    eq(await t.run("seat_leave", c), {"moved_up": None}, "one who waits")
    eq(await t.run("seat_leave", a), {"moved_up": "B"}, "a place gets free")
    eq((await t.row("seat", b))["waiting"], False, "B has a seat")
    eq(len(await t.rows("seat")), 2, "seats")
    eq(await t.run("seat_leave", b), {"moved_up": None}, "nobody left")


async def t_find_ride(t: T):
    x = await t.new("ride", driver="X", town="Bonn", seats=3, leaves="2026-05-02")
    y = await t.new("ride", driver="Y", town="bonn", seats=1, leaves="2026-05-01")
    z = await t.new("ride", driver="Z", town="Bonn", seats=1, leaves="2026-05-01")
    await t.new("ride", driver="W", town="Bonn", seats=9, leaves="2026-05-09")
    await t.new("ride", driver="V", town="Köln", seats=9, leaves="2026-05-01")
    await t.new("seat", ride=x, person="A", waiting=False)
    await t.new("seat", ride=z, person="A", waiting=False)
    eq(await t.run("ride_search", town="BONN", begin="2026-05-01", until="2026-05-08"),
       [{"id": y, "driver": "Y", "free": 1}, {"id": x, "driver": "X", "free": 2}], "rides")


CARPOOL = Brief(
    "carpool", "fresh", "People who share car rides.",
    {"ride": ["driver text required", "town text", "seats int required min 1", "leaves date required"],
     "seat": ["ride ref(ride) required", "person text required", "bags int default 0 min 0", "waiting bool default false readonly"]},
    [Op("join", "action", "ride", "one",
        "Someone wants to come along. A ride whose leaves date has passed is 410. The driver can't join their own ride, that is 400. A person who is on "
        "this ride already, also when waiting, is 409. When all seats are taken by people who are not waiting, the new person is waiting. Create "
        "the seat and return it.",
        """
async def ride_join(db, ride, person, bags):
    if ride["leaves"] < today():
        raise Fail(410, "gone")
    if person == ride["driver"]:
        raise Fail(400, "you drive")
    if await db.find("seats", ride=ride["id"], person=person):
        raise Fail(409, "already on it")
    taken = len(await db.find("seats", ride=ride["id"], waiting=False))
    return await db.insert("seats", ride=ride["id"], person=person, bags=bags, waiting=taken >= ride["seats"])
""", [E({"driver": "D", "seats": 1, "leaves": "2990-01-01"}, input={"person": "A", "bags": 1}, returns={"person": "A", "waiting": False}),
      E({"driver": "D", "seats": 1, "leaves": "2990-01-01"}, ("seat", {"person": "B", "waiting": False}), input={"person": "A", "bags": 1}, returns={"waiting": True}),
      E({"driver": "A", "seats": 1, "leaves": "2990-01-01"}, input={"person": "A", "bags": 1}, status=400)],
        t_join, inputs=["person text required", "bags int required min 0"]),
     Op("leave", "action", "seat", "one",
        "Someone gives up their seat: delete it. If they were not waiting, the person who waits longest for the same ride (the lowest id) stops "
        "waiting. Return {moved_up}: the name of that person, or null when nobody moved up.",
        """
async def seat_leave(db, seat):
    await db.delete("seats", seat["id"])
    queue = [] if seat["waiting"] else await db.find("seats", ride=seat["ride"], waiting=True)
    if not queue:
        return {"moved_up": None}
    await db.update("seats", queue[0]["id"], waiting=False)
    return {"moved_up": queue[0]["person"]}
""", [E({"waiting": False}, ("seat", {"person": "B", "waiting": True}), returns={"moved_up": "B"}), E({"waiting": True}, ("seat", {"person": "B", "waiting": True}), returns={"moved_up": None})],
        t_leave_ride),
     Op("search", "query", "ride", "all",
        "Rides to a town, ignoring upper and lower case, that leave between begin and until (both included) and have at least one free seat. Return {id, "
        "driver, free} in order of departure, then id; free is seats minus the people who are not waiting.",
        """
async def ride_search(db, town, begin, until):
    out = []
    for r in sorted(await db.find("rides"), key=lambda r: (r["leaves"], r["id"])):
        free = r["seats"] - len(await db.find("seats", ride=r["id"], waiting=False))
        if (r["town"] or "").lower() == town.lower() and begin <= r["leaves"] <= until and free > 0:
            out.append({"id": r["id"], "driver": r["driver"], "free": free})
    return out
""", [E({}, ("ride", {"driver": "D", "town": "Rome", "seats": 2, "leaves": "2026-01-05"}), input={"town": "Rome", "begin": "2026-01-01", "until": "2026-01-31"},
        returns={"rows": 1, "driver": "D", "free": 2})], t_find_ride, inputs=["town text required", "begin date required", "until date required"])])


# --- raffle -----------------------------------------------------------------------


async def t_sell(t: T):
    r = await t.new("raffle", size=5, drawn=False)
    eq(await t.run("raffle_sell", r, buyer="Ann", count=3), {"numbers": [1, 2, 3]}, "first")
    await t.run("raffle_sell", r, status=409, buyer="Bob", count=3)
    eq(await t.run("raffle_sell", r, buyer="Bob", count=2), {"numbers": [4, 5]}, "rest")
    eq([(x["buyer"], x["number"]) for x in await t.rows("ticket")], [("Ann", 1), ("Ann", 2), ("Ann", 3), ("Bob", 4), ("Bob", 5)], "tickets")
    await t.run("raffle_sell", await t.new("raffle", size=5, drawn=True), status=409, buyer="Ann", count=1)
    eq(await t.run("raffle_sell", await t.new("raffle", size=5, drawn=False), buyer="Ann", count=1), {"numbers": [1]}, "another raffle starts at 1")


async def t_draw(t: T):
    r = await t.new("raffle", size=9, drawn=False)
    for buyer, number in (("Ann", 1), ("Bob", 2), ("Ann", 3)):
        await t.new("ticket", raffle=r, buyer=buyer, number=number)
    await t.run("raffle_draw", r, status=404, number=7)
    eq(await t.run("raffle_draw", r, number=3), {"winner": "Ann", "tickets": 2}, "winner")
    row = await t.row("raffle", r)
    eq((row["drawn"], row["winner"]), (True, "Ann"), "raffle")
    await t.run("raffle_draw", r, status=409, number=1)


async def t_chances(t: T):
    r, o = await t.new("raffle", size=9), await t.new("raffle", size=9)
    for i, buyer in enumerate(("Bob", "Ann", "Bob"), 1):
        await t.new("ticket", raffle=r, buyer=buyer, number=i)
    await t.new("ticket", raffle=o, buyer="Cy", number=1)
    eq(await t.run("raffle_chances", r), [{"buyer": "Ann", "tickets": 1, "percent": 33.3}, {"buyer": "Bob", "tickets": 2, "percent": 66.7}], "chances")
    eq(await t.run("raffle_chances", await t.new("raffle", size=3)), [], "none")


RAFFLE = Brief(
    "raffle", "fresh", "A raffle for the school fair.",
    {"raffle": ["prize text required", "size int required min 1", "drawn bool default false readonly", "winner text readonly"],
     "ticket": ["raffle ref(raffle) required", "buyer text required", "number int required min 1"]},
    [Op("sell", "action", "raffle", "one",
        "Sells count tickets to a buyer. A raffle that is drawn is 409, and so is one where fewer than count tickets of its size are left. Tickets of a "
        "raffle are numbered 1, 2, 3 and so on in the order they are sold. Create the tickets and return {numbers}, the list of the new numbers.",
        """
async def raffle_sell(db, raffle, buyer, count):
    sold = len(await db.find("tickets", raffle=raffle["id"]))
    if raffle["drawn"] or sold + count > raffle["size"]:
        raise Fail(409, "not for sale")
    numbers = list(range(sold + 1, sold + count + 1))
    for n in numbers:
        await db.insert("tickets", raffle=raffle["id"], buyer=buyer, number=n)
    return {"numbers": numbers}
""", [E({"size": 5, "drawn": False}, input={"buyer": "A", "count": 2}), E({"size": 1, "drawn": False}, input={"buyer": "A", "count": 2}, status=409)],
        t_sell, inputs=["buyer text required", "count int required min 1"]),
     Op("draw", "action", "raffle", "one",
        "The ticket with this number wins. A raffle that is drawn already is 409, a number that was not sold in this raffle is 404. Set drawn to true "
        "and winner to the buyer, and return {winner, tickets}: tickets is how many tickets the winner had bought in this raffle.",
        """
async def raffle_draw(db, raffle, number):
    if raffle["drawn"]:
        raise Fail(409, "already drawn")
    found = await db.find("tickets", raffle=raffle["id"], number=number)
    if not found:
        raise Fail(404, "not sold")
    who = found[0]["buyer"]
    await db.update("raffles", raffle["id"], drawn=True, winner=who)
    return {"winner": who, "tickets": len(await db.find("tickets", raffle=raffle["id"], buyer=who))}
""", [E({"drawn": False}, ("ticket", {"buyer": "A", "number": 4}), input={"number": 4}, returns={"winner": "A", "tickets": 1}, after={"drawn": True, "winner": "A"}),
      E({"drawn": False}, input={"number": 4}, status=404), E({"drawn": True}, input={"number": 4}, status=409)], t_draw, inputs=["number int required min 1"]),
     Op("chances", "query", "raffle", "one",
        "The chance of every buyer in this raffle: {buyer, tickets, percent} by buyer. percent is their share of the tickets sold, rounded to 1 decimal.",
        """
async def raffle_chances(db, raffle):
    sold, count = await db.find("tickets", raffle=raffle["id"]), {}
    for x in sold:
        count[x["buyer"]] = count.get(x["buyer"], 0) + 1
    return [{"buyer": b, "tickets": n, "percent": round(100 * n / len(sold), 1)} for b, n in sorted(count.items())]
""", [E({}, ("ticket", {"buyer": "A", "number": 1}), returns={"rows": 1, "buyer": "A", "tickets": 1, "percent": 100})], t_chances)])


# --- radio ------------------------------------------------------------------------


async def t_wish(t: T):
    s = await t.new("song", title="S", banned=False, wishes=0)
    eq(await t.run("song_wish", s, listener="Ann"), {"title": "S", "wishes": 1}, "one")
    eq(await t.run("song_wish", s, listener="Bob"), {"wishes": 2}, "two")
    await t.run("song_wish", s, status=409, listener="Ann")
    await t.run("song_wish", await t.new("song", title="B", banned=True), status=403, listener="Ann")
    for _ in range(3):
        await t.run("song_wish", await t.new("song", title="X", banned=False), status=200, listener="Cy")
    await t.run("song_wish", s, status=429, listener="Cy")


async def t_play(t: T):
    a = await t.new("song", title="A", artist="X", seconds=200, banned=False, wishes=2)
    b = await t.new("song", title="B", artist="Y", seconds=100, banned=False, wishes=5)
    c = await t.new("song", title="C", artist="Y", seconds=100, banned=False, wishes=4)
    await t.new("song", title="D", artist="Z", seconds=100, banned=True, wishes=9)
    await t.new("wish", song=b, listener="L")
    await t.new("wish", song=a, listener="L")
    eq(await t.run("song_play"), {"id": b, "wishes": 0, "plays": 1}, "most wishes")
    eq([w["song"] for w in await t.rows("wish")], [a], "its wishes are used")
    eq(await t.run("song_play"), {"id": c, "wishes": 0}, "next")
    eq(await t.run("song_play"), {"id": a, "wishes": 0}, "last")
    await t.run("song_play", status=404)


async def t_artists(t: T):
    for artist, seconds, plays in (("X", 200, 1), ("Y", 90, 2), ("Y", 30, 1), ("Z", 500, 0), ("A", 210, 1)):
        await t.new("song", title="t", artist=artist, seconds=seconds, plays=plays)
    eq(await t.run("song_artists"), [{"artist": "A", "minutes": 3.5}, {"artist": "Y", "minutes": 3.5}, {"artist": "X", "minutes": 3.33}], "airtime")


RADIO = Brief(
    "radio", "fresh", "A radio station that plays what listeners wish for.",
    {"song": ["title text required", "artist text", "seconds int default 180 min 1", "banned bool default false", "wishes int default 0 readonly",
              "plays int default 0 readonly"],
     "wish": ["song ref(song) required", "listener text required"]},
    [Op("wish", "action", "song", "one",
        "A listener wishes for the song. A banned song is 403. The same listener wishing for the same song again is 409. A listener who has 3 wishes "
        "stored already is 429. Store the wish, add 1 to the song's wishes and return the song.",
        """
async def song_wish(db, song, listener):
    if song["banned"]:
        raise Fail(403, "banned")
    mine = await db.find("wishes", listener=listener)
    if any(w["song"] == song["id"] for w in mine):
        raise Fail(409, "already wished")
    if len(mine) >= 3:
        raise Fail(429, "too many wishes")
    await db.insert("wishes", song=song["id"], listener=listener)
    return await db.update("songs", song["id"], wishes=song["wishes"] + 1)
""", [E({"banned": False, "wishes": 1}, input={"listener": "A"}, returns={"wishes": 2}), E({"banned": True}, input={"listener": "A"}, status=403),
      E({"banned": False}, ("wish", {"listener": "A"}), input={"listener": "A"}, status=409)], t_wish, inputs=["listener text required"]),
     Op("play", "action", "song", "all",
        "Plays the next song: the one with the most wishes that is not banned, the lowest id if several have as many. If no such song has a wish answer "
        "404. Add 1 to its plays, set its wishes to 0, delete the stored wishes for it, and return the song.",
        """
async def song_play(db):
    songs = [s for s in await db.find("songs", banned=False) if s["wishes"] > 0]
    if not songs:
        raise Fail(404, "no wishes")
    song = min(songs, key=lambda s: (-s["wishes"], s["id"]))
    for w in await db.find("wishes", song=song["id"]):
        await db.delete("wishes", w["id"])
    return await db.update("songs", song["id"], plays=song["plays"] + 1, wishes=0)
""", [E({}, ("song", {"title": "A", "wishes": 2, "banned": False}), returns={"title": "A", "wishes": 0, "plays": 1}), E({}, ("song", {"wishes": 0}), status=404)], t_play),
     Op("artists", "query", "song", "all",
        "Time on air per artist: seconds times plays of each of their songs added up, in minutes rounded to 2 decimals. Return {artist, minutes}, the "
        "most first, then by artist. Leave out artists that were never played.",
        """
async def song_artists(db):
    sums = {}
    for s in await db.find("songs"):
        sums[s["artist"]] = sums.get(s["artist"], 0) + s["seconds"] * s["plays"]
    return [{"artist": a, "minutes": round(n / 60, 2)} for a, n in sorted(sums.items(), key=lambda x: (-x[1], x[0] or "")) if n]
""", [E({}, ("song", {"artist": "X", "seconds": 60, "plays": 2}), returns={"rows": 1, "artist": "X", "minutes": 2})], t_artists)])


# --- greenhouse -------------------------------------------------------------------


async def t_due(t: T):
    for name, every, last in (("Fern", 3, "2026-05-07"), ("Cactus", 30, "2026-05-01"), ("Basil", 1, "2026-05-09"), ("New", 5, None), ("Mint", 2, "2026-05-09")):
        await t.new("plant", name=name, every=every, watered=last, tank=await t.new("tank", litres=1))
    eq(await t.run("plant_thirsty", day="2026-05-10"), [{"name": "New", "late": None}, {"name": "Basil", "late": 0}, {"name": "Fern", "late": 0}], "today")
    eq([(x["name"], x["late"]) for x in await t.run("plant_thirsty", day="2026-05-12")], [("New", None), ("Basil", 2), ("Fern", 2), ("Mint", 1)], "later")


async def t_water(t: T):
    k = await t.new("tank", litres=5)
    p = await t.new("plant", tank=k, need=3, every=2, watered="2026-05-01")
    eq(await t.run("plant_water", p, day="2026-05-03"), {"watered": "2026-05-03"}, "plant")
    eq((await t.row("tank", k))["litres"], 2, "tank")
    await t.run("plant_water", p, status=409, day="2026-05-03")
    await t.run("plant_water", p, status=507, day="2026-05-04")
    eq((await t.row("plant", p))["watered"], "2026-05-03", "unchanged")
    q = await t.new("plant", tank=await t.new("tank", litres=3), need=3, every=2, watered=None)
    await t.run("plant_water", q, day="2026-05-03")


async def t_lasts(t: T):
    k = await t.new("tank", litres=20)
    await t.new("plant", tank=k, need=3, every=2)
    await t.new("plant", tank=k, need=1, every=4)
    await t.new("plant", tank=await t.new("tank", litres=1), need=50, every=1)
    eq(await t.run("tank_lasts", k), {"per_day": 1.75, "days": 11}, "two plants")
    eq(await t.run("tank_lasts", await t.new("tank", litres=5)), {"per_day": 0, "days": None}, "none")


GREENHOUSE = Brief(
    "greenhouse", "fresh", "A greenhouse where every plant is watered from a tank.",
    {"tank": ["name text", "litres int default 0 min 0"],
     "plant": ["name text required", "tank ref(tank) required", "need int default 1 min 1", "every int default 1 min 1", "watered date readonly"]},
    [Op("water", "action", "plant", "one",
        "Waters the plant on that day. If it was watered on that day already answer 409. If its tank holds fewer litres than the plant's need answer "
        "507. Take the need from the tank's litres, store the day as watered, and return the plant.",
        """
async def plant_water(db, plant, day):
    if plant["watered"] == day:
        raise Fail(409, "already watered")
    tank = await db.get("tanks", plant["tank"])
    if tank["litres"] < plant["need"]:
        raise Fail(507, "tank is empty")
    await db.update("tanks", tank["id"], litres=tank["litres"] - plant["need"])
    return await db.update("plants", plant["id"], watered=day)
""", [E({"need": 2, "watered": None}, ("tank", {"litres": 5}), input={"day": "2026-01-01"}, returns={"watered": "2026-01-01"}),
      E({"need": 2, "watered": "2026-01-01"}, ("tank", {"litres": 5}), input={"day": "2026-01-01"}, status=409),
      E({"need": 2, "watered": None}, ("tank", {"litres": 1}), input={"day": "2026-01-01"}, status=507)], t_water, inputs=["day date required"]),
     Op("thirsty", "query", "plant", "all",
        "Plants that must be watered on that day. A plant is due every days after it was last watered (watered plus every), and right away if it never "
        "was. Return {name, late} for plants that are due on that day or were due before; late is how many days ago it was due, null if it was never "
        "watered. Those never watered come first, then the latest ones, equal ones by name.",
        """
async def plant_thirsty(db, day):
    out = []
    for p in await db.find("plants"):
        late = None if p["watered"] is None else (day - p["watered"]).days - p["every"]
        if late is None or late >= 0:
            out.append({"name": p["name"], "late": late})
    return sorted(out, key=lambda x: (x["late"] is not None, -(x["late"] or 0), x["name"]))
""", [E({}, ("plant", {"name": "A", "every": 2, "watered": "2026-01-01"}), input={"day": "2026-01-04"}, returns={"rows": 1, "name": "A", "late": 1})],
        t_due, inputs=["day date required"]),
     Op("lasts", "query", "tank", "one",
        "How long the tank lasts. Each of its plants uses need divided by every litres a day. Return {per_day, days}: per_day is the sum, rounded to 2 "
        "decimals, and days is litres divided by the sum before rounding, rounded down, or null without plants.",
        """
async def tank_lasts(db, tank):
    per_day = sum(p["need"] / p["every"] for p in await db.find("plants", tank=tank["id"]))
    return {"per_day": round(per_day, 2), "days": math.floor(tank["litres"] / per_day) if per_day else None}
""", [E({"litres": 10}, ("plant", {"need": 3, "every": 1}), returns={"per_day": 3, "days": 3})], t_lasts)])


# --- freight ----------------------------------------------------------------------


async def t_pack(t: T):
    c = await t.new("container", max_kg=100, port="Oslo", sealed=False)
    a, b = await t.new("parcel", kg=60, port="Oslo"), await t.new("parcel", kg=41, port="Oslo")
    eq(await t.run("container_pack", c, parcel=a), {"kg": 60, "room": 40}, "first")
    await t.run("container_pack", c, status=413, parcel=b)
    await t.run("container_pack", c, status=409, parcel=a)
    await t.run("container_pack", c, status=404, parcel=99)
    await t.run("container_pack", c, status=400, parcel=await t.new("parcel", kg=1, port="Riga"))
    eq(await t.run("container_pack", c, parcel=await t.new("parcel", kg=40, port="Oslo")), {"kg": 100, "room": 0}, "to the limit")
    await t.run("container_pack", await t.new("container", max_kg=100, port="Oslo", sealed=True), status=409, parcel=b)
    eq((await t.row("parcel", a))["container"], c, "parcel")


async def t_seal(t: T):
    c = await t.new("container", max_kg=100, port="Oslo", sealed=False)
    await t.run("container_seal", c, status=409)
    for kg in (30, 19):
        await t.new("parcel", kg=kg, port="Oslo", container=c)
    await t.run("container_seal", c, status=409)
    await t.new("parcel", kg=1, port="Oslo", container=c)
    eq(await t.run("container_seal", c), {"id": c, "sealed": True, "parcels": 3}, "sealed")
    await t.run("container_seal", c, status=409)
    d = await t.new("container", max_kg=100, port="Oslo", sealed=False)
    await t.new("parcel", kg=2, port="Oslo", container=d)
    eq(await t.run("container_seal", d, force=True), {"sealed": True, "parcels": 1}, "forced")


async def t_ports(t: T):
    c = await t.new("container", max_kg=9, port="Oslo")
    for port, kg, inside in (("Riga", 5, None), ("Oslo", 4, None), ("Riga", 7, None), ("Oslo", 90, c), ("Bari", 1, c)):
        await t.new("parcel", kg=kg, port=port, container=inside)
    eq(await t.run("parcel_waiting"), [{"port": "Oslo", "parcels": 1, "kg": 4, "heaviest": 4}, {"port": "Riga", "parcels": 2, "kg": 12, "heaviest": 7}], "waiting")


FREIGHT = Brief(
    "freight", "fresh", "Parcels that go into shipping containers.",
    {"container": ["code text", "port text required", "max_kg int required min 1", "sealed bool default false readonly", "parcels int default 0 readonly"],
     "parcel": ["port text required", "kg int required min 1", "container ref(container) readonly"]},
    [Op("pack", "action", "container", "one",
        "Puts a parcel into the container. An unknown parcel is 404. A sealed container, or a parcel that is in a container already, is 409. A parcel for "
        "another port than the container's is 400. If the parcels inside would weigh more than max_kg together answer 413. Store the container on the "
        "parcel and return {kg, room}: the weight inside now and how much more fits.",
        """
async def container_pack(db, container, parcel):
    p = await db.get("parcels", parcel)
    if p is None:
        raise Fail(404, "no such parcel")
    if container["sealed"] or p["container"] is not None:
        raise Fail(409, "not possible")
    if p["port"] != container["port"]:
        raise Fail(400, "wrong port")
    kg = sum(x["kg"] for x in await db.find("parcels", container=container["id"])) + p["kg"]
    if kg > container["max_kg"]:
        raise Fail(413, "too heavy")
    await db.update("parcels", parcel, container=container["id"])
    return {"kg": kg, "room": container["max_kg"] - kg}
""", [E({"port": "X", "max_kg": 9, "sealed": False}, ("parcel", {"port": "X", "kg": 4, "container": None}), input={"parcel": 1}, returns={"kg": 4, "room": 5}),
      E({"port": "X", "max_kg": 9, "sealed": False}, ("parcel", {"port": "Y", "kg": 4, "container": None}), input={"parcel": 1}, status=400),
      E({"port": "X", "max_kg": 3, "sealed": False}, ("parcel", {"port": "X", "kg": 4, "container": None}), input={"parcel": 1}, status=413)],
        t_pack, inputs=["parcel int required"]),
     Op("seal", "action", "container", "one",
        "Closes the container. A sealed one is 409. If the parcels inside weigh less than half of max_kg together answer 409, unless force is true. Set "
        "sealed to true, store the number of parcels inside in parcels, and return the container.",
        """
async def container_seal(db, container, force):
    inside = await db.find("parcels", container=container["id"])
    if container["sealed"] or (not force and 2 * sum(p["kg"] for p in inside) < container["max_kg"]):
        raise Fail(409, "can't be sealed")
    return await db.update("containers", container["id"], sealed=True, parcels=len(inside))
""", [E({"max_kg": 10, "sealed": False}, ("parcel", {"kg": 6, "container": 1}), input={"force": False}, returns={"sealed": True, "parcels": 1}),
      E({"max_kg": 10, "sealed": False}, ("parcel", {"kg": 2, "container": 1}), input={"force": False}, status=409)], t_seal, inputs=["force bool default false"]),
     Op("waiting", "query", "parcel", "all",
        "Parcels that are in no container, per port: {port, parcels, kg, heaviest} by port, with their number, their total weight and the weight of the "
        "heaviest one.",
        """
async def parcel_waiting(db):
    ports = {}
    for p in await db.find("parcels", container=None):
        ports.setdefault(p["port"], []).append(p["kg"])
    return [{"port": k, "parcels": len(v), "kg": sum(v), "heaviest": max(v)} for k, v in sorted(ports.items())]
""", [E({}, ("parcel", {"port": "X", "kg": 4, "container": None}), returns={"rows": 1, "port": "X", "parcels": 1, "kg": 4, "heaviest": 4})], t_ports)])


# --- ladder -----------------------------------------------------------------------


async def t_challenge(t: T):
    ps = [await t.new("player", name=f"P{i}", rank=i) for i in range(1, 6)]
    eq(await t.run("player_challenge", ps[3], rival=ps[1]), {"player": ps[3], "rival": ps[1], "result": "open"}, "match")
    await t.run("player_challenge", ps[3], status=409, rival=ps[2])
    await t.run("player_challenge", ps[4], status=409, rival=ps[3])
    await t.run("player_challenge", ps[4], status=400, rival=ps[0])
    await t.run("player_challenge", ps[0], status=400, rival=ps[2])
    await t.run("player_challenge", ps[4], status=400, rival=ps[4])
    await t.run("player_challenge", ps[4], status=404, rival=77)
    eq(await t.run("player_challenge", ps[4], rival=ps[2]), {"player": ps[4]}, "two places up")


async def t_result(t: T):
    a, b, c, d = [await t.new("player", name=n, rank=i) for i, n in enumerate("ABCD", 1)]
    m = await t.new("match", player=c, rival=a)
    eq(await t.run("match_finish", m, won=True), {"result": "won"}, "match")
    eq([(await t.row("player", x))["rank"] for x in (a, b, c, d)], [2, 3, 1, 4], "ranks")
    await t.run("match_finish", m, status=409, won=True)
    eq(await t.run("match_finish", await t.new("match", player=d, rival=b), won=False), {"result": "lost"}, "lost")
    eq([(await t.row("player", x))["rank"] for x in (a, b, c, d)], [2, 3, 1, 4], "unchanged")


async def t_record(t: T):
    a, b = await t.new("player", name="A", rank=1), await t.new("player", name="B", rank=2)
    for p, r, res in ((b, a, "won"), (b, a, "lost"), (a, b, "lost"), (b, a, "open"), (b, a, "won")):
        await t.new("match", player=p, rival=r, result=res)
    eq(await t.run("player_record", b), {"played": 4, "wins": 3, "losses": 1}, "B")
    eq(await t.run("player_record", a), {"played": 4, "wins": 1, "losses": 3}, "A")


LADDER = Brief(
    "ladder", "fresh", "A tennis ladder. Rank 1 is the best player, and no two players have the same rank.",
    {"player": ["name text required", "rank int required min 1"],
     "match": ["player ref(player) required", "rival ref(player) required", "result enum(open,won,lost) default open readonly"]},
    [Op("challenge", "action", "player", "one",
        "The player challenges a rival. An unknown rival is 404. The rival must be one or two ranks better than the player, anything else is 400. If the "
        "player or the rival is in an open match, on either side of it, answer 409. Create the match and return it.",
        """
async def player_challenge(db, player, rival):
    other = await db.get("players", rival)
    if other is None:
        raise Fail(404, "no such player")
    if player["rank"] - other["rank"] not in (1, 2):
        raise Fail(400, "not allowed")
    if any({m["player"], m["rival"]} & {player["id"], rival} for m in await db.find("matches", result="open")):
        raise Fail(409, "busy")
    return await db.insert("matches", player=player["id"], rival=rival)
""", [E({"rank": 3}, ("player", {"rank": 2}), input={"rival": 2}, returns={"rival": 2, "result": "open"}),
      E({"rank": 3}, ("player", {"rank": 4}), input={"rival": 2}, status=400), E({"rank": 3}, input={"rival": 9}, status=404)],
        t_challenge, inputs=["rival int required"]),
     Op("finish", "action", "match", "one",
        "The match is over; one that is not open is 409. won says whether the player who made the challenge won. If so, that player takes the rival's "
        "rank, and everyone from the rival down to the player's old place moves one rank down (their rank goes up by 1). If not, ranks stay. Store the "
        "result, won or lost, and return the match.",
        """
async def match_finish(db, match, won):
    if match["result"] != "open":
        raise Fail(409, "already over")
    if won:
        player, rival = await db.get("players", match["player"]), await db.get("players", match["rival"])
        for p in await db.find("players"):
            if rival["rank"] <= p["rank"] < player["rank"]:
                await db.update("players", p["id"], rank=p["rank"] + 1)
        await db.update("players", player["id"], rank=rival["rank"])
    return await db.update("matches", match["id"], result="won" if won else "lost")
""", [E({"player": 1, "rival": 2, "result": "open"}, ("player", {"rank": 2}), ("player", {"rank": 1}), input={"won": True}, returns={"result": "won"}),
      E({"result": "won"}, input={"won": True}, status=409)], t_result, inputs=["won bool required"]),
     Op("record", "query", "player", "one",
        "The player's results in finished matches, as the one who challenged and as the rival: {played, wins, losses}. result is seen from the player who "
        "challenged, so a lost match is a win for the rival. Open matches don't count.",
        """
async def player_record(db, player):
    mine = [m["result"] == "won" for m in await db.find("matches", player=player["id"]) if m["result"] != "open"]
    mine += [m["result"] == "lost" for m in await db.find("matches", rival=player["id"]) if m["result"] != "open"]
    return {"played": len(mine), "wins": sum(mine), "losses": len(mine) - sum(mine)}
""", [E({}, ("match", {"player": 1, "rival": 2, "result": "won"}), ("player", {"rank": 7}), returns={"played": 1, "wins": 1, "losses": 0})], t_record)])


FRESH = [*FIRST, LAUNDRY, LOST, WATER, LETTERS, CARPOOL, RAFFLE, RADIO, GREENHOUSE, FREIGHT, LADDER]
