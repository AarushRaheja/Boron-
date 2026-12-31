"""Validation briefs. Written after the trained adapters turned out to be fitted to the dev briefs: no practice rule was made with these
in mind, and none may be. Compare training recipes and settings on these. Only totals are for reading: a failure studied here is a brief spent."""

from slm.swarm.bench.core import Brief, E, Op, T, eq

# --- parking ------------------------------------------------------------------


async def t_enter(t: T):
    a = await t.new("garage", spaces=1)
    x = await t.run("garage_enter", a, plate="AB1", hour=9)
    eq(x, {"garage": a, "plate": "AB1", "entered": 9, "left": None, "paid": 0}, "stay")
    await t.run("garage_enter", a, status=409, plate="CD2", hour=9)
    b = await t.new("garage", spaces=5)
    await t.run("garage_enter", b, status=409, plate="AB1", hour=10)
    await t.new("stay", garage=b, plate="EF3", entered=1, left=2)
    await t.run("garage_enter", b, plate="EF3", hour=5)


async def t_fee(t: T):
    g = await t.new("garage", rate=300, day_max=1000)
    for hours, want in ((0, 0), (1, 300), (3, 900), (4, 1000), (24, 1000), (25, 1300), (48, 2000), (53, 3000)):
        eq(await t.run("parking_fee", g, hours=hours), want, f"{hours} hours")


async def t_leave(t: T):
    g = await t.new("garage", rate=200, day_max=900, spaces=3)
    s = await t.new("stay", garage=g, plate="A", entered=10, left=None)
    await t.run("stay_leave", s, status=400, hour=9)
    eq(await t.run("stay_leave", s, hour=13), {"left": 13, "paid": 600}, "answer")
    await t.run("stay_leave", s, status=409, hour=20)
    q = await t.new("stay", garage=g, plate="B", entered=10, left=None)
    eq(await t.run("stay_leave", q, hour=10), {"left": 10, "paid": 0}, "at once")


async def t_free_spaces(t: T):
    a, b = await t.new("garage", name="North", spaces=2), await t.new("garage", name="South", spaces=4)
    await t.new("stay", garage=a, plate="1", left=None)
    await t.new("stay", garage=a, plate="2", left=None)
    await t.new("stay", garage=b, plate="3", left=None)
    await t.new("stay", garage=b, plate="4", left=8)
    eq(await t.run("garage_board"), [{"name": "North", "free": 0, "full": True}, {"name": "South", "free": 3, "full": False}], "board")


PARKING = Brief(
    "parking", "valid", "Parking garages. Hours are counted from the start of the year, so they are plain whole numbers.",
    {"garage": ["name text required", "spaces int required min 1", "rate int required min 0", "day_max int required min 0"],
     "stay": ["garage ref(garage) required", "plate text required", "entered int required min 0", "left int readonly",
              "paid int default 0 readonly"]},
    [Op("parking_fee", "helper", "garage", "one",
        "What a stay of that many hours costs. Every full 24 hours cost day_max. The hours that remain cost rate each, but together "
        "never more than day_max.",
        """
async def parking_fee(db, garage, hours):
    days, rest = divmod(hours, 24)
    return days * garage["day_max"] + min(rest * garage["rate"], garage["day_max"])
""", [E({"rate": 2, "day_max": 10}, input={"hours": 3}, returns={"value": 6}),
      E({"rate": 2, "day_max": 10}, input={"hours": 30}, returns={"value": 20})], t_fee, inputs=["hours int required min 0"]),
     Op("enter", "action", "garage", "one",
        "A car drives in at the given hour. A plate that is still inside any garage (a stay without left) is refused with 409, and so "
        "is any car when all spaces are taken by stays without left. Otherwise record the stay and return it.",
        """
async def garage_enter(db, garage, plate, hour):
    if await db.find("stays", plate=plate, left=None):
        raise Fail(409, "already inside")
    if len(await db.find("stays", garage=garage["id"], left=None)) >= garage["spaces"]:
        raise Fail(409, "full")
    return await db.insert("stays", garage=garage["id"], plate=plate, entered=hour)
""", [E({"spaces": 1}, input={"plate": "X", "hour": 4}, returns={"plate": "X", "entered": 4}),
      E({"spaces": 1}, ("stay", {"plate": "Y", "left": None}), input={"plate": "X", "hour": 4}, status=409)],
        t_enter, inputs=["plate text required", "hour int required min 0"]),
     Op("leave", "action", "stay", "one",
        "The car drives out at the given hour. 409 if it had already left, 400 if hour is before it entered. Store left and paid, "
        "where paid is the parking_fee of the garage for the hours it was inside, and return the stay.",
        """
async def stay_leave(db, stay, hour):
    if stay["left"] is not None:
        raise Fail(409, "already left")
    if hour < stay["entered"]:
        raise Fail(400, "left before it entered")
    garage = await db.get("garages", stay["garage"])
    return await db.update("stays", stay["id"], left=hour, paid=await parking_fee(db, garage, hour - stay["entered"]))
""", [E({"entered": 5, "left": None}, ("garage", {"rate": 3, "day_max": 50}), input={"hour": 7}, returns={"left": 7, "paid": 6}),
      E({"entered": 5, "left": 6}, input={"hour": 7}, status=409), E({"entered": 5, "left": None}, input={"hour": 4}, status=400)],
        t_leave, inputs=["hour int required min 0"], uses=["parking_fee"]),
     Op("board", "query", "garage", "all",
        "The sign at the entrance to town: for each garage, by name, its name, how many spaces are free right now, and full (true when "
        "none are).",
        """
async def garage_board(db):
    out = []
    for g in sorted(await db.find("garages"), key=lambda g: g["name"]):
        free = g["spaces"] - len(await db.find("stays", garage=g["id"], left=None))
        out.append({"name": g["name"], "free": free, "full": free <= 0})
    return out
""", [E()], t_free_spaces)])


# --- gift cards -----------------------------------------------------------------


async def t_spend(t: T):
    c = await t.new("card", balance=100, expires="2999-01-01", blocked=False)
    eq(await t.run("card_spend", c, amount=30, shop="Books"), {"taken": 30, "balance": 70, "short": 0}, "part")
    eq(await t.run("card_spend", c, amount=100, shop="Toys"), {"taken": 70, "balance": 0, "short": 30}, "the rest")
    await t.run("card_spend", c, status=409, amount=1, shop="Toys")
    eq([(r["shop"], r["amount"]) for r in await t.rows("purchase")], [("Books", 30), ("Toys", 70)], "purchases")
    await t.run("card_spend", await t.new("card", balance=5, expires="2020-01-01"), status=410, amount=1, shop="x")
    await t.run("card_spend", await t.new("card", balance=5, expires="2999-01-01", blocked=True), status=403, amount=1, shop="x")


async def t_undo(t: T):
    c = await t.new("card", balance=10, expires="2999-01-01")
    p = await t.new("purchase", card=c, shop="A", amount=25, refunded=False)
    eq(await t.run("purchase_undo", p), {"card": c, "balance": 35}, "answer")
    await t.run("purchase_undo", p, status=409)
    eq((await t.row("purchase", p))["refunded"], True, "refunded")
    eq((await t.row("card", c))["balance"], 35, "balance")


async def t_merge(t: T):
    a, b = await t.new("card", balance=10, expires="2030-05-01"), await t.new("card", balance=7, expires="2031-05-01")
    eq(await t.run("card_merge", a, other=b), {"id": a, "balance": 17, "expires": "2031-05-01"}, "merged")
    eq((await t.row("card", b)), {"balance": 0, "blocked": True}, "other")
    await t.run("card_merge", a, status=409, other=b)
    await t.run("card_merge", a, status=400, other=a)
    await t.run("card_merge", a, status=404, other=999)
    c = await t.new("card", balance=1, expires="2029-05-01")
    eq(await t.run("card_merge", a, other=c), {"balance": 18, "expires": "2031-05-01"}, "keeps the later date")


async def t_shops(t: T):
    c, d = await t.new("card"), await t.new("card")
    for card, shop, amount, back in ((c, "Zed", 40, False), (c, "Ann", 25, False), (c, "Ann", 15, False), (c, "Zed", 99, True), (d, "Bob", 5, False)):
        await t.new("purchase", card=card, shop=shop, amount=amount, refunded=back)
    eq(await t.run("card_shops", c), [{"shop": "Ann", "spent": 40, "visits": 2}, {"shop": "Zed", "spent": 40, "visits": 1}], "shops")
    eq(await t.run("card_shops", await t.new("card")), [], "nothing yet")


GIFTCARDS = Brief(
    "giftcards", "valid", "Gift cards that can be spent in several shops.",
    {"card": ["code text required", "balance int required min 0", "expires date required", "blocked bool default false"],
     "purchase": ["card ref(card) required", "shop text required", "amount int required min 0", "refunded bool default false readonly"]},
    [Op("spend", "action", "card", "one",
        "Pays with the card. A blocked card answers 403, one whose expires date has passed answers 410, an empty one answers 409. If the "
        "balance doesn't cover the amount, take what is there. Lower the balance, record a purchase with what was taken, and return "
        "{taken, balance, short}: short is what the customer still has to pay in cash.",
        """
async def card_spend(db, card, amount, shop):
    if card["blocked"]:
        raise Fail(403, "blocked")
    if card["expires"] < today():
        raise Fail(410, "expired")
    if card["balance"] == 0:
        raise Fail(409, "empty")
    taken = min(amount, card["balance"])
    await db.update("cards", card["id"], balance=card["balance"] - taken)
    await db.insert("purchases", card=card["id"], shop=shop, amount=taken)
    return {"taken": taken, "balance": card["balance"] - taken, "short": amount - taken}
""", [E({"balance": 9, "expires": "2990-01-01"}, input={"amount": 12, "shop": "S"}, returns={"taken": 9, "balance": 0, "short": 3}),
      E({"balance": 0, "expires": "2990-01-01"}, input={"amount": 12, "shop": "S"}, status=409),
      E({"balance": 9, "expires": "2001-01-01"}, input={"amount": 12, "shop": "S"}, status=410)],
        t_spend, inputs=["amount int required min 1", "shop text required"]),
     Op("undo", "action", "purchase", "one",
        "Gives the money of a purchase back to its card and marks it refunded; a second time answers 409. Return {card, balance}: the "
        "card's id and its new balance.",
        """
async def purchase_undo(db, purchase):
    if purchase["refunded"]:
        raise Fail(409, "already refunded")
    card = await db.get("cards", purchase["card"])
    await db.update("purchases", purchase["id"], refunded=True)
    await db.update("cards", card["id"], balance=card["balance"] + purchase["amount"])
    return {"card": card["id"], "balance": card["balance"] + purchase["amount"]}
""", [E({"amount": 4, "refunded": False}, ("card", {"balance": 1}), returns={"balance": 5}), E({"refunded": True}, status=409)], t_undo),
     Op("merge", "action", "card", "one",
        "Moves everything from the other card onto this one. A card can't be merged with itself (400), a card that doesn't exist is 404 "
        "and a blocked other card is 409. This card gets the other's balance on top of its own and keeps whichever expires date is "
        "later. The other card ends up empty and blocked. Return this card.",
        """
async def card_merge(db, card, other):
    if other == card["id"]:
        raise Fail(400, "same card")
    source = await db.get("cards", other)
    if source is None:
        raise Fail(404, "no such card")
    if source["blocked"]:
        raise Fail(409, "blocked")
    await db.update("cards", other, balance=0, blocked=True)
    return await db.update("cards", card["id"], balance=card["balance"] + source["balance"], expires=max(card["expires"], source["expires"]))
""", [E({"balance": 3, "expires": "2030-01-01"}, ("card", {"balance": 4, "expires": "2031-01-01", "blocked": False}), input={"other": 2},
        returns={"balance": 7, "expires": "2031-01-01"}), E({"balance": 3}, input={"other": 77}, status=404)],
        t_merge, inputs=["other int required"]),
     Op("shops", "query", "card", "one",
        "Where the card was used: one {shop, spent, visits} per shop name, leaving out refunded purchases. Most money first, and shops "
        "with the same total in alphabetical order.",
        """
async def card_shops(db, card):
    found = {}
    for p in await db.find("purchases", card=card["id"], refunded=False):
        s = found.setdefault(p["shop"], {"shop": p["shop"], "spent": 0, "visits": 0})
        s["spent"] += p["amount"]
        s["visits"] += 1
    return sorted(found.values(), key=lambda s: (-s["spent"], s["shop"]))
""", [E({}, ("purchase", {"shop": "A", "amount": 5}), ("purchase", {"shop": "B", "amount": 6}))], t_shops)])


# --- shared expenses ------------------------------------------------------------


async def t_split(t: T):
    g, other = await t.new("group"), await t.new("group")
    a, b, c = [await t.new("person", group=g, name=n) for n in "ABC"]
    far = await t.new("person", group=other)
    x = await t.run("group_split", g, payer=b, cents=100, reason="taxi")
    eq(x, {"group": g, "payer": b, "cents": 100, "reason": "taxi"}, "bill")
    eq([(s["person"], s["cents"]) for s in await t.rows("share")], [(a, 34), (b, 33), (c, 33)], "shares")
    await t.run("group_split", g, status=400, payer=far, cents=100, reason="x")
    await t.run("group_split", g, status=404, payer=999, cents=100, reason="x")


async def t_standing(t: T):
    g = await t.new("group")
    a, b = await t.new("person", group=g, name="A"), await t.new("person", group=g, name="B")
    x, y = await t.new("bill", group=g, payer=a, cents=90), await t.new("bill", group=g, payer=b, cents=20)
    for bill, p, cents in ((x, a, 45), (x, b, 45), (y, a, 10), (y, b, 10)):
        await t.new("share", bill=bill, person=p, cents=cents)
    eq(await t.run("person_standing", a), {"paid": 90, "owes": 55, "net": 35}, "A")
    eq(await t.run("person_standing", b), {"paid": 20, "owes": 55, "net": -35}, "B")


async def t_drop(t: T):
    g = await t.new("group", closed=False)
    a = await t.new("person", group=g)
    x, y = await t.new("bill", group=g, payer=a), await t.new("bill", group=g, payer=a)
    for bill in (x, x, y):
        await t.new("share", bill=bill, person=a, cents=5)
    eq(await t.run("bill_drop", x), {"removed": 2}, "answer")
    eq([r["id"] for r in await t.rows("bill")], [y], "bills left")
    eq(len(await t.rows("share")), 1, "shares left")
    shut = await t.new("group", closed=True)
    await t.run("bill_drop", await t.new("bill", group=shut, payer=a), status=409)


EXPENSES = Brief(
    "expenses", "valid", "Friends who share costs. All money is in whole cents.",
    {"group": ["name text required", "closed bool default false"],
     "person": ["group ref(group) required", "name text required"],
     "bill": ["group ref(group) required", "payer ref(person) required", "cents int required min 1", "reason text"],
     "share": ["bill ref(bill) required", "person ref(person) required", "cents int required min 0"]},
    [Op("split", "action", "group", "one",
        "Someone paid for everyone. An unknown payer is 404, one from another group is 400. Record the bill, and a share of it for every "
        "person in the group, the payer too. Shares are equal whole cents; the cents that can't be divided go one each to the people "
        "with the lowest ids. Return the bill.",
        """
async def group_split(db, group, payer, cents, reason):
    who = await db.get("persons", payer)
    if who is None:
        raise Fail(404, "no such person")
    if who["group"] != group["id"]:
        raise Fail(400, "not in this group")
    bill = await db.insert("bills", group=group["id"], payer=payer, cents=cents, reason=reason)
    people = await db.find("persons", group=group["id"])
    each, left = divmod(cents, len(people))
    for i, p in enumerate(people):
        await db.insert("shares", bill=bill["id"], person=p["id"], cents=each + (1 if i < left else 0))
    return bill
""", [E({}, ("person", {}), input={"payer": 1, "cents": 10, "reason": "food"}, returns={"cents": 10, "payer": 1}),
      E({}, input={"payer": 9, "cents": 10, "reason": "food"}, status=404)],
        t_split, inputs=["payer int required", "cents int required min 1", "reason text"]),
     Op("standing", "query", "person", "one",
        "How someone stands: paid is the sum of the bills they paid, owes the sum of their shares, and net is paid minus owes.",
        """
async def person_standing(db, person):
    paid = sum(b["cents"] for b in await db.find("bills", payer=person["id"]))
    owes = sum(s["cents"] for s in await db.find("shares", person=person["id"]))
    return {"paid": paid, "owes": owes, "net": paid - owes}
""", [E({}, ("bill", {"cents": 9, "payer": 1}), ("share", {"cents": 4, "person": 1, "bill": 1}), returns={"paid": 9, "owes": 4, "net": 5})],
        t_standing),
     Op("drop", "action", "bill", "one",
        "Takes back a bill entered by mistake: deletes it together with its shares, and returns {removed}, the number of shares "
        "deleted. Bills of a closed group can't be dropped (409).",
        """
async def bill_drop(db, bill):
    group = await db.get("groups", bill["group"])
    if group["closed"]:
        raise Fail(409, "group is closed")
    shares = await db.find("shares", bill=bill["id"])
    for s in shares:
        await db.delete("shares", s["id"])
    await db.delete("bills", bill["id"])
    return {"removed": len(shares)}
""", [E({}, ("group", {"closed": False}), ("share", {}), returns={"removed": 1}), E({}, ("group", {"closed": True}), status=409)], t_drop)])


# --- habits ---------------------------------------------------------------------


async def t_check(t: T):
    h = await t.new("habit", best=1)
    eq(await t.run("habit_check", h, day="2026-03-01"), {"streak": 1, "best": 1}, "first")
    eq(await t.run("habit_check", h, day="2026-03-02"), {"streak": 2, "best": 2}, "second")
    await t.run("habit_check", h, status=409, day="2026-03-02")
    eq(await t.run("habit_check", h, day="2026-03-04"), {"streak": 1, "best": 2}, "after a gap")
    await t.run("habit_check", h, status=400, day="2026-03-03")
    eq((await t.row("habit", h))["last_day"], "2026-03-04", "last day")
    eq(len(await t.rows("tick")), 3, "ticks")


async def t_month(t: T):
    h, other = await t.new("habit"), await t.new("habit")
    for hid, day in ((h, "2026-02-28"), (h, "2026-03-01"), (h, "2026-03-31"), (h, "2026-04-01"), (h, "2025-03-05"), (other, "2026-03-07")):
        await t.new("tick", habit=hid, day=day)
    eq(await t.run("habit_month", h, year=2026, month=3), {"done": 2, "days": ["2026-03-01", "2026-03-31"]}, "March")
    eq(await t.run("habit_month", h, year=2026, month=5), {"done": 0, "days": []}, "May")


async def t_neglected(t: T):
    await t.new("habit", name="old", last_day="2020-01-01", paused=False)
    await t.new("habit", name="never", last_day=None, paused=False)
    await t.new("habit", name="older", last_day="2019-01-01", paused=False)
    await t.new("habit", name="paused", last_day="2018-01-01", paused=True)
    await t.new("habit", name="fresh", last_day="2990-01-01", paused=False)
    eq([x["name"] for x in await t.run("habit_neglected", days=7)], ["never", "older", "old"], "names")


HABITS = Brief(
    "habits", "valid", "A habit tracker.",
    {"habit": ["name text required", "paused bool default false", "streak int default 0 readonly", "best int default 0 readonly",
               "last_day date readonly"],
     "tick": ["habit ref(habit) required", "day date required"]},
    [Op("check", "action", "habit", "one",
        "Ticks the habit off for a day. The same day twice is 409 and a day before last_day is 400. The streak grows by 1 when day is "
        "the day right after last_day, and starts again at 1 otherwise. best is the longest streak so far. Remember the day as last_day, "
        "add a tick, and return the habit.",
        """
async def habit_check(db, habit, day):
    last = habit["last_day"]
    if last == day:
        raise Fail(409, "already ticked")
    if last is not None and day < last:
        raise Fail(400, "before the last day")
    streak = habit["streak"] + 1 if last is not None and (day - last).days == 1 else 1
    await db.insert("ticks", habit=habit["id"], day=day)
    return await db.update("habits", habit["id"], streak=streak, best=max(streak, habit["best"]), last_day=day)
""", [E({"streak": 4, "best": 4, "last_day": "2026-01-05"}, input={"day": "2026-01-06"}, returns={"streak": 5, "best": 5}),
      E({"streak": 4, "best": 4, "last_day": "2026-01-05"}, input={"day": "2026-01-08"}, returns={"streak": 1, "best": 4}),
      E({"last_day": "2026-01-05"}, input={"day": "2026-01-05"}, status=409)], t_check, inputs=["day date required"]),
     Op("month", "query", "habit", "one",
        "The calendar page of one month: {done, days} with the number of ticks in that month of that year and their days, earliest first.",
        """
async def habit_month(db, habit, year, month):
    days = sorted(t["day"] for t in await db.find("ticks", habit=habit["id"]) if t["day"].year == year and t["day"].month == month)
    return {"done": len(days), "days": days}
""", [E({}, ("tick", {"day": "2026-01-05"}), ("tick", {"day": "2026-02-05"}), input={"year": 2026, "month": 1},
        returns={"done": 1})], t_month, inputs=["year int required", "month int required min 1 max 12"]),
     Op("neglected", "query", "habit", "all",
        "Habits that aren't paused and were last done more than the given number of days ago, or never. Never done comes first, then the "
        "longest ago.",
        """
async def habit_neglected(db, days):
    rows = [h for h in await db.find("habits", paused=False) if h["last_day"] is None or (today() - h["last_day"]).days > days]
    return sorted(rows, key=lambda h: (h["last_day"] is not None, h["last_day"] or today()))
""", [E(input={"days": 3})], t_neglected, inputs=["days int required min 0"])])


# --- vans -----------------------------------------------------------------------


async def t_trip(t: T):
    v = await t.new("van", odometer=1000, retired=False)
    eq(await t.run("van_trip", v, end_reading=1150, litres=12), {"van": v, "distance": 150, "litres": 12}, "trip")
    eq((await t.row("van", v))["odometer"], 1150, "odometer")
    await t.run("van_trip", v, status=400, end_reading=1150, litres=1)
    await t.run("van_trip", await t.new("van", odometer=0, retired=True), status=409, end_reading=5, litres=1)


async def t_service_due(t: T):
    a = await t.new("van", name="A", odometer=30000, service_every=10000)
    await t.new("van", name="B", odometer=9999, service_every=10000)
    await t.new("van", name="C", odometer=50000, service_every=10000, retired=True)
    d = await t.new("van", name="D", odometer=10500, service_every=10000)
    await t.new("service", van=a, reading=12000)
    await t.new("service", van=a, reading=19000)
    eq(await t.run("van_due"), [{"van": a, "name": "A", "over": 1000}, {"van": d, "name": "D", "over": 500}], "due")


async def t_usage(t: T):
    v = await t.new("van")
    eq(await t.run("van_usage", v), {"distance": 0, "per_100": None}, "no trips")
    await t.new("trip", van=v, distance=300, litres=20)
    await t.new("trip", van=v, distance=100, litres=13)
    eq(await t.run("van_usage", v), {"distance": 400, "per_100": 8.2}, "two trips")


async def t_swap(t: T):
    a, b = await t.new("van", driver="Ann", retired=False), await t.new("van", driver=None, retired=False)
    eq(await t.run("van_swap", a, other=b), {"id": a, "driver": None}, "answer")
    eq((await t.row("van", b))["driver"], "Ann", "other")
    await t.run("van_swap", a, status=404, other=999)
    await t.run("van_swap", a, status=409, other=await t.new("van", retired=True))


VANS = Brief(
    "vans", "valid", "The delivery vans of a small company.",
    {"van": ["name text required", "driver text", "odometer int required min 0", "service_every int default 10000 min 1",
             "retired bool default false"],
     "trip": ["van ref(van) required", "distance int required min 0", "litres int required min 0"],
     "service": ["van ref(van) required", "reading int required min 0"]},
    [Op("trip", "action", "van", "one",
        "Logs a trip from what the odometer shows at the end. Retired vans can't drive (409) and end_reading has to be above the current "
        "odometer (400). The distance is the difference. Update the odometer and return the new trip.",
        """
async def van_trip(db, van, end_reading, litres):
    if van["retired"]:
        raise Fail(409, "retired")
    if end_reading <= van["odometer"]:
        raise Fail(400, "reading too low")
    await db.update("vans", van["id"], odometer=end_reading)
    return await db.insert("trips", van=van["id"], distance=end_reading - van["odometer"], litres=litres)
""", [E({"odometer": 10, "retired": False}, input={"end_reading": 25, "litres": 2}, returns={"distance": 15, "litres": 2}),
      E({"odometer": 10, "retired": False}, input={"end_reading": 9, "litres": 2}, status=400), E({"odometer": 10, "retired": True},
        input={"end_reading": 25, "litres": 2}, status=409)], t_trip, inputs=["end_reading int required min 0", "litres int required min 0"]),
     Op("due", "query", "van", "all",
        "Vans in use that need a service: those that have driven service_every or more since the highest reading among their services "
        "(since 0 if they never had one). Return {van, name, over} with the van's id and how far it is past that point, worst first.",
        """
async def van_due(db):
    out = []
    for v in await db.find("vans", retired=False):
        last = max((s["reading"] for s in await db.find("services", van=v["id"])), default=0)
        over = v["odometer"] - last - v["service_every"]
        if over >= 0:
            out.append({"van": v["id"], "name": v["name"], "over": over})
    return sorted(out, key=lambda x: -x["over"])
""", [E()], t_service_due),
     Op("usage", "query", "van", "one",
        "Fuel use over all its trips: {distance, per_100}, the total distance and the litres used per 100 of distance, rounded to one "
        "decimal. per_100 is null while the distance is 0.",
        """
async def van_usage(db, van):
    trips = await db.find("trips", van=van["id"])
    distance, litres = sum(t["distance"] for t in trips), sum(t["litres"] for t in trips)
    return {"distance": distance, "per_100": round(litres * 100 / distance, 1) if distance else None}
""", [E({}, ("trip", {"distance": 50, "litres": 4}), returns={"distance": 50, "per_100": 8.0})], t_usage),
     Op("swap", "action", "van", "one",
        "Two vans trade drivers, and a van without one passes that on too. If the other van doesn't exist answer 404, if it is retired "
        "409. Return this van.",
        """
async def van_swap(db, van, other):
    second = await db.get("vans", other)
    if second is None:
        raise Fail(404, "no such van")
    if second["retired"]:
        raise Fail(409, "retired")
    await db.update("vans", other, driver=van["driver"])
    return await db.update("vans", van["id"], driver=second["driver"])
""", [E({"driver": "P"}, ("van", {"driver": "Q", "retired": False}), input={"other": 2}, returns={"driver": "Q"}),
      E({"driver": "P"}, input={"other": 60}, status=404)], t_swap, inputs=["other int required"])])


# --- exams ----------------------------------------------------------------------


async def t_answer(t: T):
    z = await t.new("exam", pass_mark=50)
    qs = [await t.new("item", exam=z, solution=s, worth=w) for s, w in (("Paris", 3), ("4", 1))]
    a = await t.new("attempt", exam=z, player="kim", finished=False, points=0)
    eq(await t.run("attempt_answer", a, item=qs[0], text=" paris "), {"right": True, "points": 3}, "right")
    await t.run("attempt_answer", a, status=409, item=qs[0], text="Paris")
    eq(await t.run("attempt_answer", a, item=qs[1], text="5"), {"right": False, "points": 3}, "wrong")
    await t.run("attempt_answer", a, status=404, item=await t.new("item", exam=await t.new("exam")), text="x")
    done = await t.new("attempt", exam=z, finished=True)
    await t.run("attempt_answer", done, status=409, item=qs[0], text="Paris")


async def t_finish(t: T):
    z = await t.new("exam", pass_mark=60)
    for worth in (3, 1, 1):
        await t.new("item", exam=z, worth=worth)
    a, b = await t.new("attempt", exam=z, points=3, finished=False), await t.new("attempt", exam=z, points=2, finished=False)
    eq(await t.run("attempt_finish", a), {"percent": 60, "passed": True}, "a")
    eq(await t.run("attempt_finish", b), {"percent": 40, "passed": False}, "b")
    await t.run("attempt_finish", b, status=409)
    empty = await t.new("attempt", exam=await t.new("exam", pass_mark=1), finished=False)
    await t.run("attempt_finish", empty, status=400)


async def t_best(t: T):
    z, other = await t.new("exam"), await t.new("exam")
    for exam, who, pts, fin in ((z, "kim", 4, True), (z, "kim", 7, True), (z, "lee", 7, True), (z, "ana", 9, True), (z, "bo", 10, False),
                                (z, "cy", 1, True), (other, "dee", 50, True)):
        await t.new("attempt", exam=exam, player=who, points=pts, finished=fin)
    eq(await t.run("exam_best", z, top=3), [{"player": "ana", "points": 9}, {"player": "kim", "points": 7}, {"player": "lee", "points": 7}], "top 3")


EXAMS = Brief(
    "exams", "valid", "Exams that people take online.",
    {"exam": ["title text required", "pass_mark int default 50 min 0 max 100"],
     "item": ["exam ref(exam) required", "prompt text required", "solution text required", "worth int default 1 min 1"],
     "attempt": ["exam ref(exam) required", "player text required", "points int default 0 readonly", "finished bool default false readonly"],
     "reply": ["attempt ref(attempt) required", "item ref(item) required", "text text required", "right bool default false readonly"]},
    [Op("answer", "action", "attempt", "one",
        "Answers one item. A finished attempt is 409. An item that doesn't exist or belongs to another exam is 404. An item can be "
        "answered once per attempt, then it is 409. The text is right when it equals the solution, ignoring upper and lower case and "
        "spaces around it. Record the reply, add what the item is worth to points if it is right, and return {right, points} with the new total.",
        """
async def attempt_answer(db, attempt, item, text):
    if attempt["finished"]:
        raise Fail(409, "finished")
    q = await db.get("items", item)
    if q is None or q["exam"] != attempt["exam"]:
        raise Fail(404, "no such item")
    if await db.find("replies", attempt=attempt["id"], item=item):
        raise Fail(409, "already answered")
    right = text.strip().lower() == q["solution"].strip().lower()
    points = attempt["points"] + (q["worth"] if right else 0)
    await db.insert("replies", attempt=attempt["id"], item=item, text=text, right=right)
    await db.update("attempts", attempt["id"], points=points)
    return {"right": right, "points": points}
""", [E({"exam": 1, "points": 2, "finished": False}, ("item", {"exam": 1, "solution": "Yes", "worth": 4}), input={"item": 1, "text": "yes"},
        returns={"right": True, "points": 6}), E({"finished": True}, input={"item": 1, "text": "yes"}, status=409),
      E({"finished": False}, input={"item": 88, "text": "yes"}, status=404)], t_answer, inputs=["item int required", "text text required"]),
     Op("finish", "action", "attempt", "one",
        "Ends the attempt; ending it again is 409, and a exam without items is 400. percent is the points as a percentage of what all "
        "items of the exam are worth together, rounded down. passed is whether percent reaches the exam's pass_mark. Return {percent, passed}.",
        """
async def attempt_finish(db, attempt):
    if attempt["finished"]:
        raise Fail(409, "finished")
    total = sum(i["worth"] for i in await db.find("items", exam=attempt["exam"]))
    if not total:
        raise Fail(400, "no items")
    exam = await db.get("exams", attempt["exam"])
    await db.update("attempts", attempt["id"], finished=True)
    percent = attempt["points"] * 100 // total
    return {"percent": percent, "passed": percent >= exam["pass_mark"]}
""", [E({"exam": 1, "points": 1, "finished": False}, ("exam", {"pass_mark": 30}), ("item", {"exam": 1, "worth": 3}),
        returns={"percent": 33, "passed": True}), E({"finished": True}, status=409)], t_finish),
     Op("best", "query", "exam", "one",
        "The high scores: each player's best finished attempt at this exam as {player, points}, highest first, equal points by player "
        "name, and no more than top entries.",
        """
async def exam_best(db, exam, top):
    best = {}
    for a in await db.find("attempts", exam=exam["id"], finished=True):
        best[a["player"]] = max(a["points"], best.get(a["player"], 0))
    return [{"player": p, "points": n} for p, n in sorted(best.items(), key=lambda x: (-x[1], x[0]))][:top]
""", [E({}, ("attempt", {"player": "z", "points": 3, "finished": True}), input={"top": 1})], t_best, inputs=["top int required min 1"])])


# --- a ward ---------------------------------------------------------------------


async def t_next(t: T):
    w = await t.new("ward")
    await t.run("ward_next", w, status=404)
    low = await t.new("case", ward=w, name="low", urgency=2, seen=False)
    a = await t.new("case", ward=w, name="a", urgency=5, seen=False)
    b = await t.new("case", ward=w, name="b", urgency=5, seen=False)
    await t.new("case", ward=w, name="gone", urgency=9, seen=True)
    await t.new("case", ward=await t.new("ward"), urgency=9, seen=False)
    for want in (a, b, low):
        eq(await t.run("ward_next", w), {"id": want, "seen": True}, "next")
    await t.run("ward_next", w, status=404)


async def t_admit(t: T):
    w = await t.new("ward")
    x, y = await t.new("bed", ward=w, taken_by=None), await t.new("bed", ward=w, taken_by=None)
    c, d, e = [await t.new("case", ward=w, seen=True) for _ in range(3)]
    eq(await t.run("case_admit", c), {"bed": x}, "first bed")
    await t.run("case_admit", c, status=409)
    eq(await t.run("case_admit", d), {"bed": y}, "second bed")
    await t.run("case_admit", e, status=503)
    eq((await t.row("bed", x))["taken_by"], c, "stored")
    await t.run("case_admit", await t.new("case", ward=w, seen=False), status=400)


async def t_move_ward(t: T):
    a, b = await t.new("ward"), await t.new("ward")
    c = await t.new("case", ward=a)
    bed = await t.new("bed", ward=a, taken_by=c)
    eq(await t.run("case_transfer", c, ward=b), {"id": c, "ward": b}, "case")
    eq((await t.row("bed", bed))["taken_by"], None, "bed is free")
    await t.run("case_transfer", c, status=400, ward=b)
    await t.run("case_transfer", c, status=404, ward=999)


async def t_waiting(t: T):
    a, b = await t.new("ward", name="Alpha"), await t.new("ward", name="Beta")
    await t.new("ward", name="Quiet")
    for w, u, s in ((a, 1, False), (a, 5, False), (a, 5, True), (b, 4, False), (b, 5, False), (b, 5, False)):
        await t.new("case", ward=w, urgency=u, seen=s)
    eq(await t.run("ward_waiting", urgent=4), [{"ward": "Beta", "waiting": 3, "urgent": 3}, {"ward": "Alpha", "waiting": 2, "urgent": 1}], "waiting")


WARDS = Brief(
    "wards", "valid", "An emergency department with several wards.",
    {"ward": ["name text required"],
     "case": ["ward ref(ward) required", "name text required", "urgency int required min 1 max 9", "seen bool default false readonly"],
     "bed": ["ward ref(ward) required", "taken_by ref(case) readonly"]},
    [Op("next", "action", "ward", "one",
        "Calls in the next case of the ward: of those not seen yet the one with the highest urgency, and the one registered first if "
        "several are equally urgent. Mark it seen and return it. 404 when nobody is waiting.",
        """
async def ward_next(db, ward):
    waiting = await db.find("cases", ward=ward["id"], seen=False)
    if not waiting:
        raise Fail(404, "nobody is waiting")
    first = min(waiting, key=lambda c: (-c["urgency"], c["id"]))
    return await db.update("cases", first["id"], seen=True)
""", [E({}, ("case", {"urgency": 3, "seen": False}), ("case", {"urgency": 6, "seen": False}), returns={"urgency": 6, "seen": True}),
      E({}, status=404)], t_next),
     Op("admit", "action", "case", "one",
        "Puts the case in a bed. It has to be seen first (400), and a case that already has a bed is 409. Take the free bed of its ward "
        "with the lowest id; without a free one answer 503. Return {bed}, the bed's id.",
        """
async def case_admit(db, case):
    if not case["seen"]:
        raise Fail(400, "not seen yet")
    if await db.find("beds", taken_by=case["id"]):
        raise Fail(409, "already has a bed")
    free = await db.find("beds", ward=case["ward"], taken_by=None)
    if not free:
        raise Fail(503, "no free bed")
    await db.update("beds", free[0]["id"], taken_by=case["id"])
    return {"bed": free[0]["id"]}
""", [E({"seen": True, "ward": 1}, ("bed", {"ward": 1, "taken_by": None}), returns={"bed": 1}), E({"seen": False}, status=400),
      E({"seen": True}, status=503)], t_admit),
     Op("transfer", "action", "case", "one",
        "Sends the case to another ward. An unknown ward is 404 and the ward it is already in is 400. If it lies in a bed, that bed "
        "becomes free. Return the case.",
        """
async def case_transfer(db, case, ward):
    if await db.get("wards", ward) is None:
        raise Fail(404, "no such ward")
    if ward == case["ward"]:
        raise Fail(400, "already there")
    for bed in await db.find("beds", taken_by=case["id"]):
        await db.update("beds", bed["id"], taken_by=None)
    return await db.update("cases", case["id"], ward=ward)
""", [E({"ward": 1}, ("ward", {}), ("ward", {}), input={"ward": 2}, returns={"ward": 2}), E({}, input={"ward": 70}, status=404)],
        t_move_ward, inputs=["ward int required"]),
     Op("waiting", "query", "ward", "all",
        "For every ward where somebody is waiting to be seen: {ward, waiting, urgent} with the ward's name, how many wait, and how many "
        "of those have at least the given urgency. Most waiting first, then by name.",
        """
async def ward_waiting(db, urgent):
    out = []
    for w in await db.find("wards"):
        cases = await db.find("cases", ward=w["id"], seen=False)
        if cases:
            out.append({"ward": w["name"], "waiting": len(cases), "urgent": sum(c["urgency"] >= urgent for c in cases)})
    return sorted(out, key=lambda x: (-x["waiting"], x["ward"]))
""", [E(input={"urgent": 3})], t_waiting, inputs=["urgent int required min 1"])])


VALID = [PARKING, GIFTCARDS, EXPENSES, HABITS, VANS, EXAMS, WARDS]
