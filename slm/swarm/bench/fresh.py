"""Held-out briefs, second set. Written before anything was scored on them, and scored once (docs/results/2026-12-27-swarm-without-tests.md).
Their failures were read after that, so they are tuning briefs now: the next claim needs new ones. The first ten are here, the other ten in fresh_more.py."""

from slm.swarm.bench.core import Brief, E, Op, T, eq

# --- blood bank -----------------------------------------------------------------


async def t_donate(t: T):
    d = await t.new("donor", blood="a", weight=60, last_given=None)
    eq(await t.run("donor_donate", d, day="2026-05-01"), {"donor": d, "blood": "a", "expires": "2026-06-12", "used": False}, "bag")
    eq((await t.row("donor", d))["last_given"], "2026-05-01", "last_given")
    await t.run("donor_donate", d, status=409, day="2026-06-25")
    await t.run("donor_donate", d, day="2026-06-26")
    await t.run("donor_donate", await t.new("donor", blood="o", weight=49), status=403, day="2026-05-01")
    await t.run("donor_donate", await t.new("donor", blood="o", weight=50), day="2026-05-01")


async def t_issue(t: T):
    d = await t.new("donor", blood="a", weight=70)
    late = await t.new("bag", donor=d, blood="a", expires="2026-09-01", used=False)
    soon = await t.new("bag", donor=d, blood="a", expires="2026-08-01", used=False)
    gone = await t.new("bag", donor=d, blood="a", expires="2026-06-30", used=False)
    await t.new("bag", donor=d, blood="a", expires="2026-07-05", used=True)
    await t.run("bag_issue", status=409, blood="a", count=3, day="2026-07-01")
    eq([r["used"] for r in await t.rows("bag")], [False, False, False, True], "untouched")
    eq(await t.run("bag_issue", blood="a", count=2, day="2026-07-01"), {"bags": [soon, late]}, "answer")
    eq((await t.row("bag", gone))["used"], False, "the expired one")
    await t.run("bag_issue", status=409, blood="b", count=1, day="2026-07-01")


async def t_blood_stock(t: T):
    d = await t.new("donor", blood="a", weight=70)
    for blood, expires, used in (("a", "2026-07-01", False), ("a", "2026-06-30", False), ("o", "2026-08-01", False), ("o", "2026-08-01", False),
                                 ("b", "2026-08-01", True)):
        await t.new("bag", donor=d, blood=blood, expires=expires, used=used)
    eq(await t.run("bag_stock", day="2026-07-01"), [{"blood": "a", "bags": 1}, {"blood": "b", "bags": 0}, {"blood": "ab", "bags": 0},
                                                   {"blood": "o", "bags": 2}], "stock")


BLOOD = Brief(
    "blood", "fresh", "A blood bank.",
    {"donor": ["name text required", "blood enum(a,b,ab,o) required", "weight int required min 1", "last_given date readonly"],
     "bag": ["donor ref(donor) required", "blood enum(a,b,ab,o) required", "expires date required", "used bool default false readonly"]},
    [Op("donate", "action", "donor", "one",
        "The donor gives blood on that day. Donors under 50 kg answer 403. If the last donation was less than 56 days before that day "
        "answer 409. Create a bag of the donor's blood type that expires 42 days after that day, set last_given to the day, and return the bag.",
        """
async def donor_donate(db, donor, day):
    if donor["weight"] < 50:
        raise Fail(403, "too light")
    if donor["last_given"] is not None and (day - donor["last_given"]).days < 56:
        raise Fail(409, "too soon")
    await db.update("donors", donor["id"], last_given=day)
    return await db.insert("bags", donor=donor["id"], blood=donor["blood"], expires=day + datetime.timedelta(days=42))
""", [E({"blood": "o", "weight": 80, "last_given": None}, input={"day": "2026-01-01"}, returns={"blood": "o", "expires": "2026-02-12"}),
      E({"weight": 80, "last_given": "2026-01-01"}, input={"day": "2026-01-20"}, status=409),
      E({"weight": 40}, input={"day": "2026-01-01"}, status=403)], t_donate, inputs=["day date required"]),
     Op("issue", "action", "bag", "all",
        "A hospital asks for count bags of one blood type. Only bags that are not used and that expire on or after that day can go out. If "
        "there are fewer than count answer 409 and use none. Take the ones that expire first, mark them used, and return {bags}: the list "
        "of their ids in the order they were taken.",
        """
async def bag_issue(db, blood, count, day):
    good = [b for b in await db.find("bags", blood=blood, used=False) if b["expires"] >= day]
    if len(good) < count:
        raise Fail(409, "not enough")
    chosen = sorted(good, key=lambda b: (b["expires"], b["id"]))[:count]
    for b in chosen:
        await db.update("bags", b["id"], used=True)
    return {"bags": [b["id"] for b in chosen]}
""", [E({}, ("bag", {"blood": "a", "expires": "2026-03-01", "used": False}), input={"blood": "a", "count": 1, "day": "2026-02-01"}),
      E({}, ("bag", {"blood": "b", "expires": "2026-03-01", "used": False}), input={"blood": "a", "count": 1, "day": "2026-02-01"}, status=409)],
        t_issue, inputs=["blood enum(a,b,ab,o) required", "count int required min 1", "day date required"]),
     Op("stock", "query", "bag", "all",
        "How many usable bags there are on that day: one {blood, bags} for each of the four types, in the order a, b, ab, o, also when there "
        "are none. A bag is usable when it is not used and expires on or after that day.",
        """
async def bag_stock(db, day):
    good = [b for b in await db.find("bags", used=False) if b["expires"] >= day]
    return [{"blood": t, "bags": sum(b["blood"] == t for b in good)} for t in ("a", "b", "ab", "o")]
""", [E({}, ("bag", {"blood": "a", "expires": "2026-03-01", "used": False}), input={"day": "2026-02-01"}, returns={"rows": 4, "blood": "a", "bags": 1})],
        t_blood_stock, inputs=["day date required"])])


# --- theatre --------------------------------------------------------------------


async def t_ticket_price(t: T):
    s = await t.new("play", price=2000, seats=10)
    for kind, count, want in (("adult", 1, 2000), ("child", 1, 1000), ("senior", 2, 3000), ("adult", 10, 18000), ("adult", 9, 18000), ("child", 10, 9000)):
        eq(await t.run("ticket_price", s, kind=kind, count=count), want, f"{count} {kind}")


async def t_reserve(t: T):
    s = await t.new("play", price=1000, seats=5)
    await t.new("reservation", play=s, guest="X", kind="adult", count=2, cost=1, cancelled=False)
    await t.new("reservation", play=s, guest="Y", kind="adult", count=3, cost=1, cancelled=True)
    await t.run("play_reserve", s, status=409, guest="Ann", kind="child", count=4)
    eq(await t.run("play_reserve", s, guest="Ann", kind="child", count=3), {"play": s, "guest": "Ann", "count": 3, "cost": 1500, "cancelled": False}, "answer")
    await t.run("play_reserve", s, status=409, guest="Bo", kind="adult", count=1)


async def t_takings(t: T):
    a, b, c = [await t.new("play", title=n, seats=10) for n in ("Hamlet", "Cats", "Annie")]
    for play, count, cost, off in ((a, 2, 100, False), (a, 3, 150, False), (a, 5, 999, True), (b, 1, 400, False)):
        await t.new("reservation", play=play, guest="G", kind="adult", count=count, cost=cost, cancelled=off)
    eq(await t.run("play_takings"), [{"title": "Cats", "sold": 1, "income": 400}, {"title": "Hamlet", "sold": 5, "income": 250},
                                     {"title": "Annie", "sold": 0, "income": 0}], "takings")


THEATRE = Brief(
    "theatre", "fresh", "A small theatre that sells seats. Money is in whole cents.",
    {"play": ["title text required", "price int required min 0", "seats int required min 1"],
     "reservation": ["play ref(play) required", "guest text required", "kind enum(adult,child,senior) required", "count int required min 1",
                     "cost int default 0 readonly", "cancelled bool default false readonly"]},
    [Op("ticket_price", "helper", "play", "one",
        "What count tickets of one kind cost. An adult pays the price of the play, a child half of it, a senior three quarters. For 10 or more "
        "tickets the total is 10 percent lower. Round down to a whole cent at the end.",
        """
async def ticket_price(db, play, kind, count):
    share = {"adult": 100, "child": 50, "senior": 75}[kind]
    return play["price"] * share * count * (90 if count >= 10 else 100) // 10000
""", [E({"price": 100}, input={"kind": "child", "count": 2}, returns={"value": 100}),
      E({"price": 100}, input={"kind": "adult", "count": 10}, returns={"value": 900})],
        t_ticket_price, inputs=["kind enum(adult,child,senior) required", "count int required min 1"]),
     Op("reserve", "action", "play", "one",
        "Reserves seats. Seats of reservations that are not cancelled are taken; if count is more than the seats left answer 409. Create the "
        "reservation with cost from ticket_price and return it.",
        """
async def play_reserve(db, play, guest, kind, count):
    taken = sum(r["count"] for r in await db.find("reservations", play=play["id"], cancelled=False))
    if taken + count > play["seats"]:
        raise Fail(409, "sold out")
    return await db.insert("reservations", play=play["id"], guest=guest, kind=kind, count=count, cost=await ticket_price(db, play, kind, count))
""", [E({"price": 100, "seats": 5}, input={"guest": "A", "kind": "adult", "count": 2}, returns={"count": 2, "cost": 200}),
      E({"price": 100, "seats": 1}, input={"guest": "A", "kind": "adult", "count": 2}, status=409)],
        t_reserve, inputs=["guest text required", "kind enum(adult,child,senior) required", "count int required min 1"], uses=["ticket_price"]),
     Op("takings", "query", "play", "all",
        "For every play return {title, sold, income}: the seats sold and the money from its reservations, without cancelled ones. Highest "
        "income first, equal incomes by title.",
        """
async def play_takings(db):
    out = []
    for p in await db.find("plays"):
        rs = await db.find("reservations", play=p["id"], cancelled=False)
        out.append({"title": p["title"], "sold": sum(r["count"] for r in rs), "income": sum(r["cost"] for r in rs)})
    return sorted(out, key=lambda x: (-x["income"], x["title"]))
""", [E({}, ("play", {"title": "P"}), ("reservation", {"count": 2, "cost": 30, "cancelled": False}), returns={"rows": 1, "sold": 2, "income": 30})],
        t_takings)])


# --- beekeeping -------------------------------------------------------------------


async def t_inspect(t: T):
    h = await t.new("hive", state="healthy", mites=0)
    eq(await t.run("hive_inspect", h, day="2026-04-01", mites=2, queen=True), {"state": "healthy", "mites": 2}, "fine")
    eq(await t.run("hive_inspect", h, day="2026-04-02", mites=3, queen=True), {"state": "treat", "mites": 3}, "mites")
    eq(await t.run("hive_inspect", h, day="2026-04-03", mites=9, queen=False), {"state": "queenless", "mites": 9}, "no queen")
    await t.run("hive_inspect", h, status=400, day="2026-04-02", mites=0, queen=True)
    eq(len(await t.rows("inspection")), 3, "inspections")
    await t.run("hive_inspect", await t.new("hive", state="dead"), status=409, day="2026-04-02", mites=0, queen=True)


async def t_harvest(t: T):
    h = await t.new("hive", state="healthy", honey=25)
    eq(await t.run("hive_harvest", h), {"taken": 10, "left": 15}, "harvest")
    eq((await t.row("hive", h))["honey"], 15, "honey")
    await t.run("hive_harvest", h, status=409)
    await t.run("hive_harvest", await t.new("hive", state="treat", honey=90), status=409)
    eq(await t.run("hive_harvest", await t.new("hive", state="healthy", honey=16)), {"taken": 1, "left": 15}, "just over")


async def t_overdue(t: T):
    a, b, c, d = [await t.new("hive", name=n, state=s) for n, s in (("Oak", "healthy"), ("Ash", "treat"), ("Elm", "dead"), ("Fir", "healthy"))]
    for h, day in ((a, "2026-05-01"), (a, "2026-04-01"), (d, "2026-05-08"), (c, "2026-01-01")):
        await t.new("inspection", hive=h, day=day, mites=0, queen=True)
    eq(await t.run("hive_overdue", day="2026-05-15"), [{"name": "Ash", "last": None}, {"name": "Oak", "last": "2026-05-01"}], "overdue")


BEES = Brief(
    "bees", "fresh", "Bee hives and their inspections.",
    {"hive": ["name text required", "honey int default 0 min 0", "state enum(healthy,treat,queenless,dead) default healthy readonly",
              "mites int default 0 readonly"],
     "inspection": ["hive ref(hive) required", "day date required", "mites int required min 0", "queen bool required"]},
    [Op("inspect", "action", "hive", "one",
        "Records an inspection. A dead hive answers 409. A day before the hive's latest inspection answers 400. Create the inspection, "
        "store its mites on the hive, and set the state: queenless if no queen was seen, otherwise treat if there are 3 mites or more, "
        "otherwise healthy. Return the hive.",
        """
async def hive_inspect(db, hive, day, mites, queen):
    if hive["state"] == "dead":
        raise Fail(409, "dead")
    if any(i["day"] > day for i in await db.find("inspections", hive=hive["id"])):
        raise Fail(400, "before the last one")
    await db.insert("inspections", hive=hive["id"], day=day, mites=mites, queen=queen)
    state = "queenless" if not queen else "treat" if mites >= 3 else "healthy"
    return await db.update("hives", hive["id"], mites=mites, state=state)
""", [E({"state": "healthy"}, input={"day": "2026-01-01", "mites": 5, "queen": True}, returns={"state": "treat", "mites": 5}),
      E({"state": "dead"}, input={"day": "2026-01-01", "mites": 5, "queen": True}, status=409)],
        t_inspect, inputs=["day date required", "mites int required min 0", "queen bool required"]),
     Op("harvest", "action", "hive", "one",
        "Takes honey. Only healthy hives are harvested, others answer 409. 15 kg must stay in the hive: with 15 or less answer 409. Take what "
        "is above 15 kg, lower honey by it, and return {taken, left}.",
        """
async def hive_harvest(db, hive):
    if hive["state"] != "healthy" or hive["honey"] <= 15:
        raise Fail(409, "nothing to take")
    await db.update("hives", hive["id"], honey=15)
    return {"taken": hive["honey"] - 15, "left": 15}
""", [E({"honey": 20, "state": "healthy"}, returns={"taken": 5, "left": 15}, after={"honey": 15}), E({"honey": 5, "state": "healthy"}, status=409)], t_harvest),
     Op("overdue", "query", "hive", "all",
        "The hives, except dead ones, whose latest inspection is more than 7 days before that day, or that were never inspected. Return "
        "{name, last} by name; last is the day of the latest inspection, or null.",
        """
async def hive_overdue(db, day):
    out = []
    for h in sorted(await db.find("hives"), key=lambda h: h["name"]):
        last = max((i["day"] for i in await db.find("inspections", hive=h["id"])), default=None)
        if h["state"] != "dead" and (last is None or (day - last).days > 7):
            out.append({"name": h["name"], "last": last})
    return out
""", [E({}, ("hive", {"name": "H", "state": "healthy"}), ("inspection", {"day": "2026-01-01"}), input={"day": "2026-01-20"},
        returns={"rows": 1, "name": "H", "last": "2026-01-01"})], t_overdue, inputs=["day date required"])])


# --- coffee stamps ----------------------------------------------------------------


async def t_buy(t: T):
    g = await t.new("guest", stamps=7, free=0)
    eq(await t.run("guest_buy", g, cups=1), {"stamps": 8, "free": 0}, "one")
    eq(await t.run("guest_buy", g, cups=3), {"stamps": 1, "free": 1}, "fills a card")
    eq(await t.run("guest_buy", g, cups=20), {"stamps": 1, "free": 3}, "two cards")
    eq([r["cups"] for r in await t.rows("visit")], [1, 3, 20], "visits")


async def t_redeem(t: T):
    g = await t.new("guest", stamps=4, free=2)
    eq(await t.run("guest_redeem", g, drink="latte"), {"guest": g, "drink": "latte", "cups": 1, "gift": True}, "visit")
    eq(await t.row("guest", g), {"stamps": 4, "free": 1}, "guest")
    await t.run("guest_redeem", g, drink="tea")
    await t.run("guest_redeem", g, status=409, drink="tea")


async def t_regulars(t: T):
    a, b, c = [await t.new("guest", name=n) for n in ("Ann", "Bob", "Cy")]
    for g, cups, gift in ((a, 2, False), (a, 3, False), (a, 1, True), (b, 9, False), (c, 5, False)):
        await t.new("visit", guest=g, drink="x", cups=cups, gift=gift)
    eq(await t.run("guest_regulars", least=5), [{"name": "Bob", "cups": 9}, {"name": "Ann", "cups": 5}, {"name": "Cy", "cups": 5}], "regulars")
    eq(await t.run("guest_regulars", least=6), [{"name": "Bob", "cups": 9}], "more")


STAMPS = Brief(
    "stamps", "fresh", "A cafe where ten paid cups earn a free one.",
    {"guest": ["name text required", "stamps int default 0 readonly", "free int default 0 readonly"],
     "visit": ["guest ref(guest) required", "drink text", "cups int required min 1", "gift bool default false readonly"]},
    [Op("buy", "action", "guest", "one",
        "The guest pays for cups. Record a visit with the cups. Every cup is one stamp. Each time there are 10 stamps they are turned into "
        "one free drink: free goes up by 1 and the 10 stamps are gone, the rest stay. Return the guest.",
        """
async def guest_buy(db, guest, cups):
    await db.insert("visits", guest=guest["id"], cups=cups)
    earned, stamps = divmod(guest["stamps"] + cups, 10)
    return await db.update("guests", guest["id"], stamps=stamps, free=guest["free"] + earned)
""", [E({"stamps": 8, "free": 0}, input={"cups": 3}, returns={"stamps": 1, "free": 1}), E({"stamps": 0, "free": 0}, input={"cups": 3}, returns={"stamps": 3, "free": 0})],
        t_buy, inputs=["cups int required min 1"]),
     Op("redeem", "action", "guest", "one",
        "Uses one free drink; without any answer 409. Lower free by 1, record a visit of 1 cup with the drink and gift true, and return the visit. "
        "It earns no stamp.",
        """
async def guest_redeem(db, guest, drink):
    if guest["free"] < 1:
        raise Fail(409, "no free drink")
    await db.update("guests", guest["id"], free=guest["free"] - 1)
    return await db.insert("visits", guest=guest["id"], drink=drink, cups=1, gift=True)
""", [E({"free": 1}, input={"drink": "tea"}, returns={"drink": "tea", "gift": True}, after={"free": 0}), E({"free": 0}, input={"drink": "tea"}, status=409)],
        t_redeem, inputs=["drink text required"]),
     Op("regulars", "query", "guest", "all",
        "Guests who paid for at least that many cups in all their visits together; free drinks (gift) don't count. Return {name, cups}, most "
        "cups first, then by name.",
        """
async def guest_regulars(db, least):
    out = []
    for g in await db.find("guests"):
        cups = sum(v["cups"] for v in await db.find("visits", guest=g["id"], gift=False))
        if cups >= least:
            out.append({"name": g["name"], "cups": cups})
    return sorted(out, key=lambda x: (-x["cups"], x["name"]))
""", [E({}, ("guest", {"name": "A"}), ("visit", {"cups": 4, "gift": False}), input={"least": 4}, returns={"rows": 1, "name": "A", "cups": 4})],
        t_regulars, inputs=["least int required min 1"])])


# --- print shop -------------------------------------------------------------------


async def t_submit(t: T):
    p = await t.new("printer", online=True, colour=False, paper=10)
    eq(await t.run("printer_submit", p, title="CV", pages=3, copies=2, colour=False), {"printer": p, "sheets": 6, "state": "waiting"}, "job")
    eq((await t.row("printer", p))["paper"], 10, "paper is used later")
    await t.run("printer_submit", p, status=400, title="X", pages=1, copies=1, colour=True)
    await t.run("printer_submit", await t.new("printer", online=False, colour=True), status=409, title="X", pages=1, copies=1, colour=False)
    c = await t.new("printer", online=True, colour=True)
    eq(await t.run("printer_submit", c, title="X", pages=1, copies=1, colour=True), {"sheets": 1}, "colour")


async def t_next(t: T):
    p, q = await t.new("printer", paper=7), await t.new("printer", paper=0)
    await t.new("job", printer=q, title="other", sheets=1, state="waiting")
    await t.new("job", printer=p, title="done", sheets=1, state="done")
    a = await t.new("job", printer=p, title="a", sheets=5, state="waiting")
    b = await t.new("job", printer=p, title="b", sheets=2, state="waiting")
    c = await t.new("job", printer=p, title="c", sheets=1, state="waiting")
    eq(await t.run("printer_next", p), {"id": a, "state": "done"}, "first")
    eq(await t.run("printer_next", p), {"id": b, "state": "done"}, "second")
    eq((await t.row("printer", p))["paper"], 0, "paper")
    await t.run("printer_next", p, status=409)
    eq((await t.row("job", c))["state"], "waiting", "still waiting")
    await t.run("printer_next", await t.new("printer", paper=5), status=404)


async def t_queue(t: T):
    p = await t.new("printer")
    ids = [await t.new("job", printer=p, title=x, sheets=s, state=st) for x, s, st in (("a", 4, "waiting"), ("b", 9, "done"), ("c", 3, "waiting"), ("d", 1, "waiting"))]
    await t.new("job", printer=await t.new("printer"), title="z", sheets=8, state="waiting")
    eq(await t.run("printer_queue", p), [{"id": ids[0], "title": "a", "ahead": 0}, {"id": ids[2], "title": "c", "ahead": 4},
                                         {"id": ids[3], "title": "d", "ahead": 7}], "queue")


PRINTS = Brief(
    "prints", "fresh", "Printers and the jobs waiting for them.",
    {"printer": ["name text required", "online bool default true", "colour bool default false", "paper int default 0 min 0"],
     "job": ["printer ref(printer) required", "title text required", "sheets int required min 1", "state enum(waiting,done) default waiting readonly"]},
    [Op("submit", "action", "printer", "one",
        "Sends a document to the printer. If the printer is not online answer 409. If the document needs colour and the printer has none answer "
        "400. Create a waiting job with sheets = pages times copies and return it.",
        """
async def printer_submit(db, printer, title, pages, copies, colour):
    if not printer["online"]:
        raise Fail(409, "offline")
    if colour and not printer["colour"]:
        raise Fail(400, "no colour")
    return await db.insert("jobs", printer=printer["id"], title=title, sheets=pages * copies)
""", [E({"online": True, "colour": False}, input={"title": "A", "pages": 2, "copies": 3, "colour": False}, returns={"sheets": 6, "state": "waiting"}),
      E({"online": True, "colour": False}, input={"title": "A", "pages": 2, "copies": 3, "colour": True}, status=400)],
        t_submit, inputs=["title text required", "pages int required min 1", "copies int required min 1", "colour bool required"]),
     Op("next", "action", "printer", "one",
        "Prints the oldest waiting job of this printer (the lowest id). With no waiting job answer 404. If the paper is less than its sheets "
        "answer 409. Take the sheets from paper, set the job to done and return the job.",
        """
async def printer_next(db, printer):
    jobs = await db.find("jobs", printer=printer["id"], state="waiting")
    if not jobs:
        raise Fail(404, "nothing to print")
    if printer["paper"] < jobs[0]["sheets"]:
        raise Fail(409, "no paper")
    await db.update("printers", printer["id"], paper=printer["paper"] - jobs[0]["sheets"])
    return await db.update("jobs", jobs[0]["id"], state="done")
""", [E({"paper": 9}, ("job", {"sheets": 4, "state": "waiting"}), returns={"state": "done"}, after={"paper": 5}), E({"paper": 9}, status=404),
      E({"paper": 1}, ("job", {"sheets": 4, "state": "waiting"}), status=409)], t_next),
     Op("queue", "query", "printer", "one",
        "The waiting jobs of this printer, oldest first, as {id, title, ahead}: ahead is the number of sheets that are printed before the job "
        "starts, which is the sheets of all waiting jobs before it.",
        """
async def printer_queue(db, printer):
    out, ahead = [], 0
    for j in await db.find("jobs", printer=printer["id"], state="waiting"):
        out.append({"id": j["id"], "title": j["title"], "ahead": ahead})
        ahead += j["sheets"]
    return out
""", [E({}, ("job", {"title": "A", "sheets": 4}), ("job", {"title": "B", "sheets": 1}), returns={"rows": 2, "title": "A", "ahead": 0})], t_queue)])


# --- dog walking ------------------------------------------------------------------


async def t_assign(t: T):
    w = await t.new("walker", limit=2, large_ok=False)
    small, big = await t.new("dog", size="small"), await t.new("dog", size="large")
    eq(await t.run("walker_assign", w, dog=small, day="2026-03-01"), {"walker": w, "dog": small, "day": "2026-03-01", "minutes": None}, "walk")
    await t.run("walker_assign", w, status=409, dog=small, day="2026-03-01")
    await t.run("walker_assign", w, status=400, dog=big, day="2026-03-01")
    await t.run("walker_assign", w, status=404, dog=999, day="2026-03-01")
    await t.run("walker_assign", w, dog=await t.new("dog", size="medium"), day="2026-03-01")
    await t.run("walker_assign", w, status=409, dog=await t.new("dog", size="small"), day="2026-03-01")
    await t.run("walker_assign", w, dog=small, day="2026-03-02")
    await t.run("walker_assign", await t.new("walker", limit=5, large_ok=True), dog=big, day="2026-03-01")


async def t_finish(t: T):
    d = await t.new("dog", size="small")
    w = await t.new("walker", earned=100, rate=300)
    k = await t.new("walk", walker=w, dog=d, day="2026-03-01")
    eq(await t.run("walk_finish", k, minutes=50), {"minutes": 50, "pay": 250}, "walk")
    eq((await t.row("walker", w))["earned"], 350, "earned")
    await t.run("walk_finish", k, status=409, minutes=5)
    eq(await t.run("walk_finish", await t.new("walk", walker=w, dog=d, day="2026-03-01"), minutes=10), {"pay": 100}, "never under 20 minutes")
    eq(await t.run("walk_finish", await t.new("walk", walker=w, dog=d, day="2026-03-01"), minutes=33), {"pay": 165}, "exact")


async def t_not_walked(t: T):
    w = await t.new("walker")
    a, b, c = [await t.new("dog", name=n, size="small") for n in ("Rex", "Fido", "Ace")]
    await t.new("walk", walker=w, dog=a, day="2026-03-01", minutes=30)
    await t.new("walk", walker=w, dog=b, day="2026-03-01")
    await t.new("walk", walker=w, dog=c, day="2026-02-28", minutes=30)
    eq(await t.run("dog_waiting", day="2026-03-01"), [{"name": "Ace", "planned": False}, {"name": "Fido", "planned": True}], "waiting")


DOGS = Brief(
    "dogs", "fresh", "A dog walking service. Money is in whole cents.",
    {"dog": ["name text required", "size enum(small,medium,large) required"],
     "walker": ["name text required", "rate int default 0 min 0", "limit int default 1 min 1", "large_ok bool default false", "earned int default 0 readonly"],
     "walk": ["walker ref(walker) required", "dog ref(dog) required", "day date required", "minutes int readonly", "pay int readonly"]},
    [Op("assign", "action", "walker", "one",
        "Plans a walk for a dog on a day. An unknown dog is 404. A large dog with a walker who has large_ok false is 400. If the dog already has "
        "a walk on that day, with anyone, or the walker already has limit walks on that day, answer 409. Create the walk and return it.",
        """
async def walker_assign(db, walker, dog, day):
    d = await db.get("dogs", dog)
    if d is None:
        raise Fail(404, "no such dog")
    if d["size"] == "large" and not walker["large_ok"]:
        raise Fail(400, "too large")
    if await db.find("walks", dog=dog, day=day) or len(await db.find("walks", walker=walker["id"], day=day)) >= walker["limit"]:
        raise Fail(409, "taken")
    return await db.insert("walks", walker=walker["id"], dog=dog, day=day)
""", [E({"limit": 1}, ("dog", {"size": "small"}), input={"dog": 1, "day": "2026-01-01"}, returns={"dog": 1, "day": "2026-01-01"}),
      E({"limit": 1, "large_ok": False}, ("dog", {"size": "large"}), input={"dog": 1, "day": "2026-01-01"}, status=400),
      E({"limit": 1}, input={"dog": 5, "day": "2026-01-01"}, status=404)], t_assign, inputs=["dog int required", "day date required"]),
     Op("finish", "action", "walk", "one",
        "The walk is over. If it already has minutes answer 409. The walker's rate is per hour: pay is the rate times minutes divided by 60, "
        "rounded down, and a walk shorter than 20 minutes is paid as 20 minutes. Store minutes (the real ones) and pay on the walk, add pay to "
        "the walker's earned, and return the walk.",
        """
async def walk_finish(db, walk, minutes):
    if walk["minutes"] is not None:
        raise Fail(409, "already finished")
    walker = await db.get("walkers", walk["walker"])
    pay = walker["rate"] * max(minutes, 20) // 60
    await db.update("walkers", walker["id"], earned=walker["earned"] + pay)
    return await db.update("walks", walk["id"], minutes=minutes, pay=pay)
""", [E({"minutes": None}, ("walker", {"rate": 600, "earned": 0}), input={"minutes": 30}, returns={"minutes": 30, "pay": 300}),
      E({"minutes": 9}, input={"minutes": 30}, status=409)], t_finish, inputs=["minutes int required min 1"]),
     Op("waiting", "query", "dog", "all",
        "Dogs without a finished walk on that day (finished means it has minutes). Return {name, planned} by name; planned is true when the dog "
        "has a walk on that day that is not finished.",
        """
async def dog_waiting(db, day):
    out = []
    for d in sorted(await db.find("dogs"), key=lambda d: d["name"]):
        walks = await db.find("walks", dog=d["id"], day=day)
        if not any(w["minutes"] is not None for w in walks):
            out.append({"name": d["name"], "planned": bool(walks)})
    return out
""", [E({}, ("dog", {"name": "A"}), input={"day": "2026-01-01"}, returns={"rows": 1, "name": "A", "planned": False})], t_not_walked, inputs=["day date required"])])


# --- fundraising ------------------------------------------------------------------


async def t_pledge(t: T):
    c = await t.new("campaign", goal=100, raised=60, state="open", least=10)
    await t.run("campaign_pledge", c, status=400, donor="A", amount=9)
    eq(await t.run("campaign_pledge", c, donor="A", amount=10), {"raised": 70, "left": 30, "state": "open"}, "part")
    eq(await t.run("campaign_pledge", c, donor="B", amount=50), {"raised": 120, "left": 0, "state": "funded"}, "funded")
    eq(await t.run("campaign_pledge", c, donor="C", amount=10), {"raised": 130, "left": 0, "state": "funded"}, "more")
    await t.run("campaign_pledge", await t.new("campaign", goal=5, state="closed", least=1), status=409, donor="A", amount=9)
    eq([(p["donor"], p["amount"]) for p in await t.rows("pledge")], [("A", 10), ("B", 50), ("C", 10)], "pledges")


async def t_close(t: T):
    c = await t.new("campaign", goal=100, raised=30, state="open")
    a, b = await t.new("pledge", campaign=c, donor="A", amount=10), await t.new("pledge", campaign=c, donor="B", amount=20)
    x = await t.new("pledge", campaign=await t.new("campaign", goal=1), donor="C", amount=5)
    eq(await t.run("campaign_close", c), {"state": "closed", "refunded": 2}, "failed")
    eq([(await t.row("pledge", i))["refunded"] for i in (a, b, x)], [True, True, False], "refunds")
    await t.run("campaign_close", c, status=409)
    f = await t.new("campaign", goal=10, raised=10, state="funded")
    p = await t.new("pledge", campaign=f, donor="A", amount=10)
    eq(await t.run("campaign_close", f), {"state": "closed", "refunded": 0}, "reached")
    eq((await t.row("pledge", p))["refunded"], False, "kept")


async def t_donors(t: T):
    c = await t.new("campaign", goal=1)
    for who, amount, back in (("Ann", 5, False), ("Bob", 20, False), ("Ann", 15, False), ("Cy", 50, True), ("Di", 1, False)):
        await t.new("pledge", campaign=c, donor=who, amount=amount, refunded=back)
    eq(await t.run("campaign_top", c, count=2), [{"donor": "Ann", "total": 20}, {"donor": "Bob", "total": 20}], "top")
    eq(len(await t.run("campaign_top", c, count=9)), 3, "all")


FUNDS = Brief(
    "funds", "fresh", "Fundraising campaigns that must reach a goal.",
    {"campaign": ["title text required", "goal int required min 1", "least int default 1 min 1", "raised int default 0 readonly",
                  "state enum(open,funded,closed) default open readonly"],
     "pledge": ["campaign ref(campaign) required", "donor text required", "amount int required min 1", "refunded bool default false readonly"]},
    [Op("pledge", "action", "campaign", "one",
        "Someone promises money. A closed campaign answers 409. An amount below the campaign's least answers 400. Record the pledge and add the "
        "amount to raised. When raised reaches the goal the state becomes funded. Return {raised, left, state}: left is what is missing to the "
        "goal, never below 0.",
        """
async def campaign_pledge(db, campaign, donor, amount):
    if campaign["state"] == "closed":
        raise Fail(409, "closed")
    if amount < campaign["least"]:
        raise Fail(400, "too little")
    await db.insert("pledges", campaign=campaign["id"], donor=donor, amount=amount)
    raised = campaign["raised"] + amount
    state = "funded" if raised >= campaign["goal"] else campaign["state"]
    await db.update("campaigns", campaign["id"], raised=raised, state=state)
    return {"raised": raised, "left": max(campaign["goal"] - raised, 0), "state": state}
""", [E({"goal": 10, "raised": 0, "state": "open"}, input={"donor": "A", "amount": 4}, returns={"raised": 4, "left": 6, "state": "open"}),
      E({"goal": 10, "state": "closed"}, input={"donor": "A", "amount": 4}, status=409),
      E({"goal": 10, "least": 5, "state": "open"}, input={"donor": "A", "amount": 4}, status=400)],
        t_pledge, inputs=["donor text required", "amount int required min 1"]),
     Op("close", "action", "campaign", "one",
        "Ends the campaign; one that is closed already answers 409. If raised is below the goal every pledge of the campaign is marked refunded. "
        "Set the state to closed and return {state, refunded}, where refunded is how many pledges were marked.",
        """
async def campaign_close(db, campaign):
    if campaign["state"] == "closed":
        raise Fail(409, "already closed")
    pledges = await db.find("pledges", campaign=campaign["id"]) if campaign["raised"] < campaign["goal"] else []
    for p in pledges:
        await db.update("pledges", p["id"], refunded=True)
    await db.update("campaigns", campaign["id"], state="closed")
    return {"state": "closed", "refunded": len(pledges)}
""", [E({"goal": 10, "raised": 4, "state": "open"}, ("pledge", {"amount": 4}), returns={"state": "closed", "refunded": 1}, after={"state": "closed"}),
      E({"state": "closed"}, status=409)], t_close),
     Op("top", "query", "campaign", "one",
        "The most generous donors: add up the pledges of each donor that are not refunded and return the first count of them as {donor, total}, "
        "largest total first, equal totals by donor.",
        """
async def campaign_top(db, campaign, count):
    sums = {}
    for p in await db.find("pledges", campaign=campaign["id"], refunded=False):
        sums[p["donor"]] = sums.get(p["donor"], 0) + p["amount"]
    return [{"donor": d, "total": n} for d, n in sorted(sums.items(), key=lambda x: (-x[1], x[0]))[:count]]
""", [E({}, ("pledge", {"donor": "A", "amount": 2}), ("pledge", {"donor": "A", "amount": 3}), input={"count": 5}, returns={"rows": 1, "donor": "A", "total": 5})],
        t_donors, inputs=["count int required min 1"])])


# --- car charging -----------------------------------------------------------------


async def t_charge_cost(t: T):
    s = await t.new("station", rate=40, idle_fee=100)
    for kwh, idle, want in ((10, 0, 400), (0, 0, 0), (5, 15, 200), (5, 16, 300), (5, 30, 1700), (1, 200, 5040)):
        eq(await t.run("charge_cost", s, kwh=kwh, idle=idle), want, f"{kwh} kWh, {idle} idle")


async def t_start(t: T):
    s = await t.new("station", plugs=1, broken=False)
    eq(await t.run("station_start", s, plate="AA"), {"station": s, "plate": "AA", "active": True, "cost": 0}, "charge")
    await t.run("station_start", s, status=409, plate="BB")
    b = await t.new("station", plugs=4, broken=False)
    await t.run("station_start", b, status=409, plate="AA")
    await t.new("charge", station=b, plate="CC", active=False)
    await t.run("station_start", b, plate="CC")
    await t.run("station_start", await t.new("station", plugs=4, broken=True), status=503, plate="DD")


async def t_stop(t: T):
    s = await t.new("station", rate=10, idle_fee=5, sold=7)
    c = await t.new("charge", station=s, plate="AA", active=True)
    eq(await t.run("charge_stop", c, kwh=20, idle=17), {"kwh": 20, "cost": 210, "active": False}, "charge")
    eq((await t.row("station", s))["sold"], 27, "sold")
    await t.run("charge_stop", c, status=409, kwh=1, idle=0)


CHARGING = Brief(
    "charging", "fresh", "Charging stations for electric cars. Money is in whole cents.",
    {"station": ["name text required", "plugs int required min 1", "rate int default 0 min 0", "idle_fee int default 0 min 0", "broken bool default false",
                 "sold int default 0 readonly"],
     "charge": ["station ref(station) required", "plate text required", "active bool default true readonly", "kwh int default 0 readonly",
                "cost int default 0 readonly"]},
    [Op("charge_cost", "helper", "station", "one",
        "The price of a charge: kwh times rate. A car that stays plugged in after it is full pays idle_fee for every idle minute after the first "
        "15, but this extra is never more than 5000.",
        """
async def charge_cost(db, station, kwh, idle):
    return kwh * station["rate"] + min(max(idle - 15, 0) * station["idle_fee"], 5000)
""", [E({"rate": 3, "idle_fee": 2}, input={"kwh": 4, "idle": 0}, returns={"value": 12}),
      E({"rate": 3, "idle_fee": 2}, input={"kwh": 4, "idle": 20}, returns={"value": 22})],
        t_charge_cost, inputs=["kwh int required min 0", "idle int required min 0"]),
     Op("start", "action", "station", "one",
        "A car plugs in. A broken station answers 503. If all plugs are used by active charges, or this plate has an active charge at any station, "
        "answer 409. Create the charge and return it.",
        """
async def station_start(db, station, plate):
    if station["broken"]:
        raise Fail(503, "broken")
    if len(await db.find("charges", station=station["id"], active=True)) >= station["plugs"] or await db.find("charges", plate=plate, active=True):
        raise Fail(409, "not possible")
    return await db.insert("charges", station=station["id"], plate=plate)
""", [E({"plugs": 1, "broken": False}, input={"plate": "A"}, returns={"plate": "A", "active": True}),
      E({"plugs": 1, "broken": False}, ("charge", {"plate": "B", "active": True}), input={"plate": "A"}, status=409)], t_start, inputs=["plate text required"]),
     Op("stop", "action", "charge", "one",
        "Ends the charge; if it is not active answer 409. Store kwh, set cost with charge_cost of its station, set active to false, and add kwh to "
        "the station's sold. Return the charge.",
        """
async def charge_stop(db, charge, kwh, idle):
    if not charge["active"]:
        raise Fail(409, "already ended")
    station = await db.get("stations", charge["station"])
    await db.update("stations", station["id"], sold=station["sold"] + kwh)
    return await db.update("charges", charge["id"], kwh=kwh, active=False, cost=await charge_cost(db, station, kwh, idle))
""", [E({"active": True}, ("station", {"rate": 3, "idle_fee": 2}), input={"kwh": 4, "idle": 0}, returns={"kwh": 4, "cost": 12, "active": False}),
      E({"active": False}, input={"kwh": 4, "idle": 0}, status=409)], t_stop, inputs=["kwh int required min 0", "idle int required min 0"], uses=["charge_cost"])])


# --- conference -------------------------------------------------------------------


async def t_schedule(t: T):
    k = await t.new("talk", title="A", minutes=30)
    eq(await t.run("talk_schedule", k, hall="Red", start=600), {"hall": "Red", "start": 600}, "talk")
    other = await t.new("talk", title="B", minutes=20)
    await t.run("talk_schedule", other, status=409, hall="Red", start=620)
    await t.run("talk_schedule", other, status=409, hall="Red", start=590)
    eq(await t.run("talk_schedule", other, hall="Red", start=630), {"start": 630}, "right after")
    eq(await t.run("talk_schedule", other, hall="Red", start=580), {"start": 580}, "right before, itself moved")
    await t.run("talk_schedule", await t.new("talk", title="C", minutes=20), hall="Blue", start=600)
    await t.run("talk_schedule", other, status=400, hall="Blue", start=1430)


async def t_rate(t: T):
    k = await t.new("talk", title="A", minutes=30, start=600, hall="Red")
    eq(await t.run("talk_rate", k, guest="x", stars=4), {"average": 4, "votes": 1}, "first")
    eq(await t.run("talk_rate", k, guest="y", stars=5), {"average": 4.5, "votes": 2}, "second")
    eq(await t.run("talk_rate", k, guest="x", stars=2), {"average": 3.5, "votes": 2}, "changed")
    eq(len(await t.rows("rating")), 2, "ratings")
    await t.run("talk_rate", await t.new("talk", title="B", minutes=30), status=409, guest="x", stars=3)


async def t_programme(t: T):
    for title, hall, start in (("Late", "Red", 700), ("Early", "Red", 600), ("Other", "Blue", 650), ("Open", None, None)):
        await t.new("talk", title=title, minutes=45, hall=hall, start=start)
    eq(await t.run("talk_programme", hall="Red"), [{"title": "Early", "from": "10:00", "to": "10:45"}, {"title": "Late", "from": "11:40", "to": "12:25"}], "Red")
    await t.new("talk", title="Dawn", minutes=5, hall="Blue", start=65)
    eq((await t.run("talk_programme", hall="Blue"))[0], {"title": "Dawn", "from": "01:05", "to": "01:10"}, "zeros")


CONFERENCE = Brief(
    "conference", "fresh", "A conference with talks. Times are minutes since midnight.",
    {"talk": ["title text required", "minutes int required min 1", "hall text readonly", "start int readonly"],
     "rating": ["talk ref(talk) required", "guest text required", "stars int required min 1 max 5"]},
    [Op("schedule", "action", "talk", "one",
        "Puts the talk in a hall at a start time, also when it had another place before. A talk that would end after midnight (1440) is 400. If it "
        "overlaps another talk in the same hall answer 409; a talk may start in the minute another one ends. Store hall and start and return the talk.",
        """
async def talk_schedule(db, talk, hall, start):
    end = start + talk["minutes"]
    if end > 1440:
        raise Fail(400, "too late")
    for other in await db.find("talks", hall=hall):
        if other["id"] != talk["id"] and start < other["start"] + other["minutes"] and other["start"] < end:
            raise Fail(409, "hall is taken")
    return await db.update("talks", talk["id"], hall=hall, start=start)
""", [E({"minutes": 10}, input={"hall": "R", "start": 60}, returns={"hall": "R", "start": 60}),
      E({"minutes": 10}, ("talk", {"minutes": 30, "hall": "R", "start": 50}), input={"hall": "R", "start": 60}, status=409)],
        t_schedule, inputs=["hall text required", "start int required min 0"]),
     Op("rate", "action", "talk", "one",
        "A guest gives stars. A talk without a start answers 409. A guest has one rating per talk: a second one replaces the stars of the first. "
        "Return {average, votes} over all ratings of the talk, average rounded to 2 decimals.",
        """
async def talk_rate(db, talk, guest, stars):
    if talk["start"] is None:
        raise Fail(409, "not scheduled")
    mine = await db.find("ratings", talk=talk["id"], guest=guest)
    if mine:
        await db.update("ratings", mine[0]["id"], stars=stars)
    else:
        await db.insert("ratings", talk=talk["id"], guest=guest, stars=stars)
    every = [r["stars"] for r in await db.find("ratings", talk=talk["id"])]
    return {"average": round(sum(every) / len(every), 2), "votes": len(every)}
""", [E({"start": 60, "hall": "R"}, ("rating", {"guest": "a", "stars": 5}), input={"guest": "b", "stars": 2}, returns={"average": 3.5, "votes": 2}),
      E({"start": None}, input={"guest": "b", "stars": 2}, status=409)], t_rate, inputs=["guest text required", "stars int required min 1 max 5"]),
     Op("programme", "query", "talk", "all",
        "The talks in one hall in order of start, as {title, from, to}. from and to are clock times with two digits each, such as 09:05; to is "
        "when the talk ends.",
        """
async def talk_programme(db, hall):
    def clock(m):
        return f"{m // 60:02d}:{m % 60:02d}"
    talks = sorted(await db.find("talks", hall=hall), key=lambda t: t["start"])
    return [{"title": t["title"], "from": clock(t["start"]), "to": clock(t["start"] + t["minutes"])} for t in talks]
""", [E({}, ("talk", {"title": "A", "minutes": 10, "hall": "R", "start": 60}), input={"hall": "R"}, returns={"rows": 1, "title": "A", "from": "01:00", "to": "01:10"})],
        t_programme, inputs=["hall text required"])])


# --- pharmacy ---------------------------------------------------------------------


async def t_dispense(t: T):
    m = await t.new("medicine", name="M")
    a = await t.new("batch", medicine=m, amount=5, best_before="2999-03-01")
    b = await t.new("batch", medicine=m, amount=10, best_before="2999-01-01")
    old = await t.new("batch", medicine=m, amount=50, best_before="2020-01-01")
    s = await t.new("script", medicine=m, patient="P", amount=6, repeats=1)
    eq(await t.run("script_dispense", s), {"given": 6, "repeats": 0}, "first")
    eq([(await t.row("batch", x))["amount"] for x in (a, b, old)], [5, 4, 50], "the earlier date goes first")
    await t.run("script_dispense", s, status=410)
    s2 = await t.new("script", medicine=m, patient="P", amount=7, repeats=3)
    eq(await t.run("script_dispense", s2), {"given": 7, "repeats": 2}, "over two batches")
    eq([(await t.row("batch", x))["amount"] for x in (a, b, old)], [2, 0, 50], "both used")
    await t.run("script_dispense", s2, status=409)
    eq([(await t.row("batch", x))["amount"] for x in (a, b, old)], [2, 0, 50], "nothing taken")


async def t_discard(t: T):
    m = await t.new("medicine", name="M")
    for amount, day in ((3, "2026-01-01"), (4, "2026-01-31"), (5, "2026-02-01")):
        await t.new("batch", medicine=m, amount=amount, best_before=day)
    eq(await t.run("batch_discard", day="2026-02-01"), {"batches": 2, "units": 7}, "answer")
    eq([r["amount"] for r in await t.rows("batch")], [5], "left")
    eq(await t.run("batch_discard", day="2026-02-01"), {"batches": 0, "units": 0}, "again")


async def t_shortages(t: T):
    a, b, c = [await t.new("medicine", name=n, minimum=m) for n, m in (("Zinc", 10), ("Iron", 10), ("Salt", 0))]
    for m, amount in ((a, 4), (a, 5), (b, 10)):
        await t.new("batch", medicine=m, amount=amount, best_before="2999-01-01")
    d = await t.new("medicine", name="Alum", minimum=3)
    await t.new("batch", medicine=d, amount=99, best_before="2020-01-01")
    eq(await t.run("medicine_shortages"), [{"name": "Alum", "stock": 0, "order": 6}, {"name": "Zinc", "stock": 9, "order": 11}], "shortages")


PHARMACY = Brief(
    "pharmacy", "fresh", "A pharmacy. A batch can be used up to and including its best_before day.",
    {"medicine": ["name text required", "minimum int default 0 min 0"],
     "batch": ["medicine ref(medicine) required", "amount int required min 0", "best_before date required"],
     "script": ["medicine ref(medicine) required", "patient text required", "amount int required min 1", "repeats int default 1 min 0"]},
    [Op("dispense", "action", "script", "one",
        "Hands out the amount of the script. With no repeats left answer 410. Only batches of its medicine whose best_before is today or later "
        "count; if they hold less than the amount together answer 409. Take from the batch with the earliest best_before first, then the next, "
        "until the amount is reached. Lower repeats by 1 and return {given, repeats}.",
        """
async def script_dispense(db, script):
    if script["repeats"] < 1:
        raise Fail(410, "used up")
    good = [b for b in await db.find("batches", medicine=script["medicine"]) if b["best_before"] >= today()]
    left = script["amount"]
    if sum(b["amount"] for b in good) < left:
        raise Fail(409, "not enough")
    for b in sorted(good, key=lambda b: b["best_before"]):
        take = min(left, b["amount"])
        if take:
            await db.update("batches", b["id"], amount=b["amount"] - take)
        left -= take
    await db.update("scripts", script["id"], repeats=script["repeats"] - 1)
    return {"given": script["amount"], "repeats": script["repeats"] - 1}
""", [E({"amount": 2, "repeats": 2}, ("batch", {"amount": 5, "best_before": "2990-01-01"}), returns={"given": 2, "repeats": 1}, after={"repeats": 1}),
      E({"amount": 2, "repeats": 0}, status=410), E({"amount": 2, "repeats": 1}, ("batch", {"amount": 1, "best_before": "2990-01-01"}), status=409)], t_dispense),
     Op("discard", "action", "batch", "all",
        "Throws away what is too old on that day: deletes every batch whose best_before is earlier than the day. Return {batches, units}: how many "
        "batches were deleted and their amounts together.",
        """
async def batch_discard(db, day):
    old = [b for b in await db.find("batches") if b["best_before"] < day]
    for b in old:
        await db.delete("batches", b["id"])
    return {"batches": len(old), "units": sum(b["amount"] for b in old)}
""", [E({}, ("batch", {"amount": 3, "best_before": "2026-01-01"}), input={"day": "2026-01-02"}, returns={"batches": 1, "units": 3})],
        t_discard, inputs=["day date required"]),
     Op("shortages", "query", "medicine", "all",
        "Medicines whose stock is below their minimum. The stock is the amount in batches whose best_before is today or later. Return {name, stock, "
        "order} by name, where order is what brings the stock to twice the minimum.",
        """
async def medicine_shortages(db):
    out = []
    for m in sorted(await db.find("medicines"), key=lambda m: m["name"]):
        stock = sum(b["amount"] for b in await db.find("batches", medicine=m["id"]) if b["best_before"] >= today())
        if stock < m["minimum"]:
            out.append({"name": m["name"], "stock": stock, "order": 2 * m["minimum"] - stock})
    return out
""", [E({}, ("medicine", {"name": "A", "minimum": 5}), returns={"rows": 1, "name": "A", "stock": 0, "order": 10})], t_shortages)])


FIRST = [BLOOD, THEATRE, BEES, STAMPS, PRINTS, DOGS, FUNDS, CHARGING, CONFERENCE, PHARMACY]
