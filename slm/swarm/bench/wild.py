"""Held-out briefs, fourth set: 12 apps told only in free words, the way a customer might write them. Written on 2026-12-28, before planning such briefs was
changed again. WILD judges that change, once. KEPT is for the next idea about planning: don't run it before there is one, and don't read its failures."""

from slm.swarm.bench.core import Brief, E, Op, T, eq


def _brief(id: str, split: str, things: dict[str, list[str]], ops: list[Op], said: list[str]) -> Brief:
    assert len(said) == 1 + len(things) + len(ops), id
    return Brief(id, split, said[0], things, ops, said=said)


# --- marina -----------------------------------------------------------------------


async def t_moor(t: T):
    b = await t.new("berth", metres=10, taken=False)
    eq(await t.run("berth_moor", b, boat="Ada", length=10), {"berth": b, "boat": "Ada", "length": 10, "nights": 0}, "stay")
    eq((await t.row("berth", b))["taken"], True, "taken")
    await t.run("berth_moor", b, status=409, boat="Bo", length=5)
    await t.run("berth_moor", await t.new("berth", metres=9, taken=False), status=422, boat="Bo", length=10)


async def t_leave(t: T):
    b = await t.new("berth", metres=12, price=300, taken=True)
    s = await t.new("stay", berth=b, boat="Ada", length=8, nights=0)
    await t.run("stay_leave", s, status=422, nights=0)
    eq(await t.run("stay_leave", s, nights=3), {"boat": "Ada", "nights": 3, "bill": 900}, "bill")
    eq(((await t.row("berth", b))["taken"], (await t.row("stay", s))["nights"]), (False, 3), "after")
    await t.run("stay_leave", s, status=409, nights=1)


async def t_berth_open(t: T):
    for n, m, p, taken in ((3, 12, 500, False), (1, 10, 400, False), (2, 15, 400, False), (4, 9, 100, False), (5, 20, 100, True)):
        await t.new("berth", number=n, metres=m, price=p, taken=taken)
    eq(await t.run("berth_open", length=10), [{"number": 1, "price": 400}, {"number": 2, "price": 400}, {"number": 3, "price": 500}], "open")


MARINA = _brief(
    "marina", "wild",
    {"berth": ["number int required min 1", "metres int required min 1", "price int required min 0", "taken bool default false readonly"],
     "stay": ["berth ref(berth) required", "boat text required", "length int required min 1", "nights int default 0 readonly"]},
    [Op("moor", "action", "berth", "one", "", """
async def berth_moor(db, berth, boat, length):
    if berth["taken"]:
        raise Fail(409, "taken")
    if length > berth["metres"]:
        raise Fail(422, "too long")
    await db.update("berths", berth["id"], taken=True)
    return await db.insert("stays", berth=berth["id"], boat=boat, length=length)
""", [E({"metres": 10, "taken": False}, input={"boat": "A", "length": 5}, returns={"boat": "A", "length": 5})], t_moor,
        inputs=["boat text required", "length int required min 1"]),
     Op("leave", "action", "stay", "one", "", """
async def stay_leave(db, stay, nights):
    if stay["nights"]:
        raise Fail(409, "left already")
    berth = await db.get("berths", stay["berth"])
    await db.update("stays", stay["id"], nights=nights)
    await db.update("berths", berth["id"], taken=False)
    return {"boat": stay["boat"], "nights": nights, "bill": nights * berth["price"]}
""", [E({"nights": 0}, ("berth", {"price": 10}), input={"nights": 2}, returns={"nights": 2, "bill": 20})], t_leave, inputs=["nights int required min 1"]),
     Op("open", "query", "berth", "all", "", """
async def berth_open(db, length):
    free = [b for b in await db.find("berths", taken=False) if b["metres"] >= length]
    return [{"number": b["number"], "price": b["price"]} for b in sorted(free, key=lambda b: (b["price"], b["number"]))]
""", [E({}, ("berth", {"metres": 10, "taken": False, "number": 4, "price": 5}), input={"length": 8}, returns={"rows": 1, "number": 4})], t_berth_open,
        inputs=["length int required min 1"])],
    ["I look after a small marina and want to know who is moored where.",
     "Berths are numbered from 1 and each one takes boats up to so many metres. There's a price per night in cents, whole numbers please. The app has to remember whether a berth is "
     "taken; a new one isn't.",
     "A stay is one boat in one berth. I need the boat's name and its length in whole metres. How many nights it stayed is filled in by the app when the boat leaves, until then it is 0.",
     "POST /api/berths/{id}/moor puts a boat there; send boat and length. If the berth is taken answer 409, and if the boat is longer than the berth's metres answer 422. Mark the berth "
     "as taken and return the new stay.",
     "POST /api/stays/{id}/leave when they go, with the number of nights, at least 1. A stay that already has nights answers 409. Write the nights down, free the berth, and return "
     "{boat, nights, bill} where bill is nights times the berth's price.",
     "GET /api/berths/open?length= finds the free berths a boat of that length fits in. Return {number, price} for each, cheapest first and then by number."])


# --- pub quiz -----------------------------------------------------------------------


async def t_answer(t: T):
    a = await t.new("team", name="A", points=5, out=False)
    eq(await t.run("team_answer", a, round=1, correct=4), {"team": a, "round": 1, "correct": 4}, "sheet")
    eq((await t.row("team", a))["points"], 9, "points")
    await t.run("team_answer", a, status=409, round=1, correct=2)
    eq(await t.run("team_answer", a, round=2, correct=10), {"round": 2, "correct": 10}, "sheet")
    eq((await t.row("team", a))["points"], 24, "with the bonus")
    await t.run("team_answer", await t.new("team", out=True), status=403, round=1, correct=1)
    b = await t.new("team", points=0, out=False)
    eq(await t.run("team_answer", b, round=1, correct=9), {"team": b, "correct": 9}, "another team")
    eq((await t.row("team", b))["points"], 9, "no bonus")


async def t_cheat(t: T):
    a = await t.new("team", name="A", points=9, out=False)
    eq(await t.run("team_cheat", a), {"id": a, "points": 4, "out": False, "warnings": 1}, "first")
    eq(await t.run("team_cheat", a), {"points": 0, "out": True, "warnings": 2}, "second")
    await t.run("team_cheat", a, status=409)


async def t_table(t: T):
    for n, p, out in (("C", 7, False), ("A", 7, False), ("B", 9, False), ("D", 3, False), ("X", 50, True)):
        await t.new("team", name=n, points=p, out=out)
    eq(await t.run("team_table"), [{"place": 1, "name": "B", "points": 9}, {"place": 2, "name": "A", "points": 7}, {"place": 2, "name": "C", "points": 7},
                                   {"place": 4, "name": "D", "points": 3}], "table")
    eq(len(await t.rows("team")), 5, "teams")


QUIZ = _brief(
    "quiz", "wild",
    {"team": ["name text required", "points int default 0 readonly", "warnings int default 0 readonly", "out bool default false readonly"],
     "sheet": ["team ref(team) required", "round int required min 1", "correct int required min 0 max 10"]},
    [Op("answer", "action", "team", "one", "", """
async def team_answer(db, team, round, correct):
    if team["out"]:
        raise Fail(403, "out")
    if await db.find("sheets", team=team["id"], round=round):
        raise Fail(409, "handed in")
    await db.update("teams", team["id"], points=team["points"] + correct + (5 if correct == 10 else 0))
    return await db.insert("sheets", team=team["id"], round=round, correct=correct)
""", [E({"out": False, "points": 0}, input={"round": 1, "correct": 3}, returns={"round": 1, "correct": 3}, after={"points": 3})], t_answer,
        inputs=["round int required min 1", "correct int required min 0 max 10"]),
     Op("cheat", "action", "team", "one", "", """
async def team_cheat(db, team):
    if team["out"]:
        raise Fail(409, "out already")
    warnings = team["warnings"] + 1
    if warnings >= 2:
        return await db.update("teams", team["id"], warnings=warnings, points=0, out=True)
    return await db.update("teams", team["id"], warnings=warnings, points=max(0, team["points"] - 5))
""", [E({"out": False, "points": 9, "warnings": 0}, returns={"warnings": 1, "points": 4})], t_cheat),
     Op("table", "query", "team", "all", "", """
async def team_table(db):
    teams = sorted(await db.find("teams", out=False), key=lambda x: (-x["points"], x["name"]))
    return [{"place": 1 + sum(o["points"] > x["points"] for o in teams), "name": x["name"], "points": x["points"]} for x in teams]
""", [E({}, ("team", {"name": "A", "points": 3, "out": False}), returns={"rows": 1, "place": 1, "points": 3})], t_table)],
    ["Scoring for our Tuesday pub quiz.",
     "Teams just give us a name. The points they have so far, how many warnings they got and whether they are out are kept by the system: no points, no warnings and not out when they start.",
     "Each team hands in a sheet per round. On it is the round, counted from 1, and how many were correct, 0 to 10. We need both.",
     "POST /api/teams/{id}/answer hands in a sheet: round and correct. Teams that are out get 403. A second sheet for the same round is refused with 409. Add the correct answers to "
     "the team's points, plus 5 extra when all 10 were correct, then return the sheet.",
     "POST /api/teams/{id}/cheat is for when we catch someone on their phone. If they are out already answer 409. It gives them one more warning. The first one costs 5 points, though they never "
     "drop below 0; with the second they lose all their points and are out. Return the team.",
     "GET /api/teams/table is the ranking of all teams that are not out: {place, name, points}, most points first and equal ones by name. Teams with equal points share a place, and the next "
     "place is skipped, so 1, 2, 2, 4."])


# --- coffee roaster ------------------------------------------------------------------


async def t_roast(t: T):
    b = await t.new("bean", stock=10000)
    eq(await t.run("bean_roast", b, grams=4000, day="2026-04-01"), {"bean": b, "day": "2026-04-01", "grams": 3400}, "batch")
    eq((await t.row("bean", b))["stock"], 6000, "stock")
    await t.run("bean_roast", b, status=409, grams=6001, day="2026-04-01")
    eq(await t.run("bean_roast", b, grams=101, day="2026-04-02"), {"grams": 85}, "rounded down")
    eq(await t.run("bean_roast", b, grams=5899, day="2026-04-03"), {"grams": 5014}, "all of it")
    eq((await t.row("bean", b))["stock"], 0, "empty")


async def t_sell(t: T):
    b = await t.new("batch", bean=await t.new("bean"), day="2026-04-01", grams=1000)
    eq(await t.run("batch_sell", b, bags=3, day="2026-04-02"), {"id": b, "grams": 250}, "batch")
    await t.run("batch_sell", b, status=409, bags=2, day="2026-04-02")
    await t.run("batch_sell", b, status=410, bags=1, day="2026-05-02")
    eq(await t.run("batch_sell", b, bags=1, day="2026-05-01"), {"grams": 0}, "last day")
    c = await t.new("batch", bean=await t.new("bean"), day="2026-04-01", grams=749)
    await t.run("batch_sell", c, status=409, bags=3, day="2026-04-02")


async def t_low(t: T):
    a = await t.new("bean", country="Peru", stock=500)
    b = await t.new("bean", country="Kenya", stock=400)
    await t.new("bean", country="Brazil", stock=0)
    await t.new("batch", bean=a, day="2026-04-01", grams=700)
    await t.new("batch", bean=b, day="2026-04-01", grams=200)
    await t.new("batch", bean=b, day="2026-04-01", grams=300)
    eq(await t.run("bean_low", grams=1000), [{"country": "Brazil", "raw": 0, "roasted": 0}, {"country": "Kenya", "raw": 400, "roasted": 500}], "low")
    eq([x["country"] for x in await t.run("bean_low", grams=900)], ["Brazil"], "exactly that many is enough")


COFFEE = _brief(
    "coffee", "wild",
    {"bean": ["country text required", "stock int default 0 min 0"],
     "batch": ["bean ref(bean) required", "day date required", "grams int required min 0"]},
    [Op("roast", "action", "bean", "one", "", """
async def bean_roast(db, bean, grams, day):
    if grams > bean["stock"]:
        raise Fail(409, "not enough")
    await db.update("beans", bean["id"], stock=bean["stock"] - grams)
    return await db.insert("batches", bean=bean["id"], day=day, grams=grams * 85 // 100)
""", [E({"stock": 1000}, input={"grams": 100, "day": "2026-01-01"}, returns={"grams": 85}, after={"stock": 900})], t_roast,
        inputs=["grams int required min 1", "day date required"]),
     Op("sell", "action", "batch", "one", "", """
async def batch_sell(db, batch, bags, day):
    if (day - batch["day"]).days > 30:
        raise Fail(410, "too old")
    if bags * 250 > batch["grams"]:
        raise Fail(409, "not enough")
    return await db.update("batches", batch["id"], grams=batch["grams"] - bags * 250)
""", [E({"grams": 500, "day": "2026-01-01"}, input={"bags": 1, "day": "2026-01-02"}, returns={"grams": 250})], t_sell,
        inputs=["bags int required min 1", "day date required"]),
     Op("low", "query", "bean", "all", "", """
async def bean_low(db, grams):
    out = []
    for b in await db.find("beans"):
        roasted = sum(x["grams"] for x in await db.find("batches", bean=b["id"]))
        if b["stock"] + roasted < grams:
            out.append({"country": b["country"], "raw": b["stock"], "roasted": roasted})
    return sorted(out, key=lambda x: x["country"])
""", [E({}, ("bean", {"country": "Peru", "stock": 5}), input={"grams": 10}, returns={"rows": 1, "raw": 5, "roasted": 0})], t_low, inputs=["grams int required min 1"])],
    ["We roast our own coffee. All weights are whole grams.",
     "For the raw beans we write down the country they come from. Their stock is how many grams we have, 0 unless we say something else and of course never below.",
     "Beans are roasted in batches. A batch has the bean, the day it was roasted and the grams that are left of it, which can go down to 0.",
     "POST /api/beans/{id}/roast with grams (1 or more) and the day. If we don't have that much in stock answer 409. Take the grams off the stock. Roasting loses 15 percent, so the new "
     "batch gets 85 percent of the grams, rounded down. Return the batch.",
     "POST /api/batches/{id}/sell takes a number of bags, at least 1, and the day of the sale. A bag is 250 grams. A batch that was roasted more than 30 days before that day answers 410, and if there "
     "isn't enough left answer 409. Take the bags off its grams and return the batch.",
     "GET /api/beans/low?grams= warns us about beans where the stock and all their batches together are less than that many grams (at least 1). Return {country, raw, roasted}: the stock, and the "
     "grams left in the batches. Sort by country."])


# --- climbing gym ----------------------------------------------------------------------


async def t_climb(t: T):
    r = await t.new("route", points=100, closed=False)
    eq(await t.run("route_climb", r, climber="Ann", tries=1), {"route": r, "climber": "Ann", "tries": 1, "score": 150}, "climb")
    await t.run("route_climb", r, status=409, climber="Ann", tries=2)
    eq(await t.run("route_climb", r, climber="Bo", tries=4), {"score": 70}, "four tries")
    eq(await t.run("route_climb", r, climber="Cy", tries=30), {"score": 10}, "never less")
    await t.run("route_climb", await t.new("route", closed=True), status=410, climber="Ann", tries=1)
    q = await t.new("route", points=25, closed=False)
    eq(await t.run("route_climb", q, climber="Ann", tries=1), {"route": q, "score": 37}, "another route, rounded down")


async def t_reset(t: T):
    a, b = await t.new("route", colour="red", closed=False), await t.new("route", colour="red", closed=False)
    c, d = await t.new("route", colour="red", closed=True), await t.new("route", colour="blue", closed=False)
    eq(await t.run("route_reset", colour="red"), {"closed": 2}, "reset")
    eq([(await t.row("route", x))["closed"] for x in (a, b, c, d)], [True, True, True, False], "routes")
    await t.run("route_reset", status=404, colour="red")


async def t_leaders(t: T):
    a, b = await t.new("route", points=50), await t.new("route", points=100)
    for r, who, s in ((a, "Ann", 60), (b, "Ann", 100), (a, "Bo", 75), (b, "Bo", 85), (a, "Cy", 50)):
        await t.new("climb", route=r, climber=who, tries=1, score=s)
    eq(await t.run("climb_leaders", top=2), [{"climber": "Ann", "total": 160, "best": 100}, {"climber": "Bo", "total": 160, "best": 85}], "leaders")
    eq(len(await t.run("climb_leaders", top=9)), 3, "all")


CLIMBING = _brief(
    "climbing", "wild",
    {"route": ["name text required", "colour text required", "points int required min 10", "closed bool default false readonly"],
     "climb": ["route ref(route) required", "climber text required", "tries int required min 1", "score int default 0 readonly"]},
    [Op("climb", "action", "route", "one", "", """
async def route_climb(db, route, climber, tries):
    if route["closed"]:
        raise Fail(410, "closed")
    if await db.find("climbs", route=route["id"], climber=climber):
        raise Fail(409, "climbed already")
    score = route["points"] * 3 // 2 if tries == 1 else max(10, route["points"] - 10 * (tries - 1))
    return await db.insert("climbs", route=route["id"], climber=climber, tries=tries, score=score)
""", [E({"points": 100, "closed": False}, input={"climber": "A", "tries": 2}, returns={"tries": 2, "score": 90})], t_climb,
        inputs=["climber text required", "tries int required min 1"]),
     Op("reset", "action", "route", "all", "", """
async def route_reset(db, colour):
    routes = await db.find("routes", colour=colour, closed=False)
    if not routes:
        raise Fail(404, "none open")
    for r in routes:
        await db.update("routes", r["id"], closed=True)
    return {"closed": len(routes)}
""", [E({}, ("route", {"colour": "red", "closed": False}), input={"colour": "red"}, returns={"closed": 1})], t_reset, inputs=["colour text required"]),
     Op("leaders", "query", "climb", "all", "", """
async def climb_leaders(db, top):
    by = {}
    for c in await db.find("climbs"):
        by.setdefault(c["climber"], []).append(c["score"])
    out = [{"climber": k, "total": sum(v), "best": max(v)} for k, v in by.items()]
    return sorted(out, key=lambda x: (-x["total"], x["climber"]))[:top]
""", [E({}, ("route", {}), ("climb", {"climber": "A", "score": 5}), input={"top": 3}, returns={"rows": 1, "total": 5, "best": 5})], t_leaders,
        inputs=["top int required min 1"])],
    ["A climbing gym, mostly for our summer competition.",
     "The routes on the wall have a name and a colour, and are worth a number of points, 10 at the very least. All that has to be filled in. When we take a route down the system closes it; new ones "
     "are not closed.",
     "When somebody gets up a route that is a climb. We note the route, the climber's name and how many tries it took, 1 or more. The app works out the score itself, 0 before that.",
     "POST /api/routes/{id}/climb with climber and tries. Closed routes answer 410. Everybody can only score once per route, so the same climber again gets 409. Getting up on the first try is "
     "worth one and a half times the points, rounded down. Otherwise it's the points minus 10 for every try after the first, but never less than 10. Save the climb with its score and return it.",
     "POST /api/routes/reset takes down everything of one colour, which you send. Close all routes of that colour that aren't closed yet and return {closed}, how many that were. If there were none "
     "answer 404.",
     "GET /api/climbs/leaders?top= shows the best climbers, as many as top says (1 or more). Return {climber, total, best}: all their scores added up and their highest single one. Highest total first, "
     "by name when equal."])


# --- piano lessons ------------------------------------------------------------------------


async def t_lesson_price(t: T):
    for level, minutes, want in (("beginner", 60, 4000), ("beginner", 30, 2000), ("advanced", 60, 5000), ("advanced", 45, 3750)):
        eq(await t.run("lesson_price", await t.new("pupil", level=level), minutes=minutes), want, f"{level} {minutes}")
    eq(await t.run("lesson_price", await t.new("pupil", level="beginner"), minutes=50), 3333, "rounded down")


async def t_book(t: T):
    p = await t.new("pupil", level="advanced", balance=6000)
    eq(await t.run("pupil_book", p, day="2026-03-02", minutes=60), {"pupil": p, "day": "2026-03-02", "minutes": 60, "price": 5000, "missed": False}, "lesson")
    eq((await t.row("pupil", p))["balance"], 1000, "balance")
    await t.run("pupil_book", p, status=409, day="2026-03-02", minutes=30)
    await t.run("pupil_book", p, status=402, day="2026-03-03", minutes=30)
    q = await t.new("pupil", level="beginner", balance=2000)
    eq(await t.run("pupil_book", q, day="2026-03-02", minutes=30), {"pupil": q, "price": 2000}, "another pupil, all they have")


async def t_miss(t: T):
    p = await t.new("pupil", balance=100)
    x = await t.new("lesson", pupil=p, day="2026-03-10", minutes=60, price=4001, missed=False)
    y = await t.new("lesson", pupil=p, day="2026-03-10", minutes=60, price=4000, missed=False)
    eq(await t.run("lesson_miss", x, day="2026-03-08"), {"refund": 4001}, "in time")
    eq(await t.run("lesson_miss", y, day="2026-03-09"), {"refund": 2000}, "late")
    eq(((await t.row("pupil", p))["balance"], (await t.row("lesson", x))["missed"]), (6101, True), "after")
    await t.run("lesson_miss", x, status=409, day="2026-03-08")
    z = await t.new("lesson", pupil=p, day="2026-03-10", minutes=60, price=4001, missed=False)
    eq(await t.run("lesson_miss", z, day="2026-03-10"), {"refund": 2000}, "rounded down")


PIANO = _brief(
    "piano", "wild",
    {"pupil": ["name text required", "level enum(beginner,advanced) default beginner", "balance int default 0"],
     "lesson": ["pupil ref(pupil) required", "day date required", "minutes int required min 15", "price int default 0 readonly", "missed bool default false readonly"]},
    [Op("lesson_price", "helper", "pupil", "one", "", """
async def lesson_price(db, pupil, minutes):
    return (4000 if pupil["level"] == "beginner" else 5000) * minutes // 60
""", [E({"level": "beginner"}, input={"minutes": 60}, returns={"value": 4000})], t_lesson_price, inputs=["minutes int required min 15"]),
     Op("book", "action", "pupil", "one", "", """
async def pupil_book(db, pupil, day, minutes):
    if await db.find("lessons", pupil=pupil["id"], day=day):
        raise Fail(409, "booked already")
    price = await lesson_price(db, pupil, minutes)
    if price > pupil["balance"]:
        raise Fail(402, "too little money")
    await db.update("pupils", pupil["id"], balance=pupil["balance"] - price)
    return await db.insert("lessons", pupil=pupil["id"], day=day, minutes=minutes, price=price)
""", [E({"level": "beginner", "balance": 9000}, input={"day": "2026-01-01", "minutes": 60}, returns={"price": 4000}, after={"balance": 5000})], t_book,
        inputs=["day date required", "minutes int required min 15"], uses=["lesson_price"]),
     Op("miss", "action", "lesson", "one", "", """
async def lesson_miss(db, lesson, day):
    if lesson["missed"]:
        raise Fail(409, "missed already")
    refund = lesson["price"] if (lesson["day"] - day).days >= 2 else lesson["price"] // 2
    pupil = await db.get("pupils", lesson["pupil"])
    await db.update("pupils", pupil["id"], balance=pupil["balance"] + refund)
    await db.update("lessons", lesson["id"], missed=True)
    return {"refund": refund}
""", [E({"day": "2026-01-10", "price": 100, "missed": False}, ("pupil", {"balance": 0}), input={"day": "2026-01-01"}, returns={"refund": 100})], t_miss,
        inputs=["day date required"])],
    ["I teach the piano and need something for bookings. Money is in cents.",
     "My pupils: a name, a level that is beginner or advanced (beginner unless I change it), and a balance, the money they have paid me in advance. It starts at 0.",
     "A lesson is for one pupil on one day and lasts some minutes, never under 15. The system puts in the price, 0 at first, and marks it missed if they don't come. It isn't missed to begin with.",
     "Shared calculation lesson_price: what a lesson costs a pupil for the given minutes (15 or more). An hour is 4000 for a beginner and 5000 for an advanced pupil; other lengths in proportion, rounded down.",
     "POST /api/pupils/{id}/book with day and minutes. One lesson a day is enough: answer 409 if the pupil has one that day already. The price comes from lesson_price. If their balance doesn't cover it "
     "answer 402. Take it off the balance and return the lesson.",
     "POST /api/lessons/{id}/miss when a pupil tells me they can't come; send the day they told me. If it was marked missed before answer 409. Told 2 days ahead or earlier they get the whole price back, "
     "otherwise half of it, rounded down. Put that on their balance, mark the lesson missed, and return {refund}."])


# --- museum ---------------------------------------------------------------------------------


async def t_lend(t: T):
    p = await t.new("piece", title="Vase", fragile=False, away=False)
    eq(await t.run("piece_lend", p, museum="Leiden", until="2026-09-01"), {"piece": p, "museum": "Leiden", "until": "2026-09-01", "back": False}, "loan")
    eq((await t.row("piece", p))["away"], True, "away")
    await t.run("piece_lend", p, status=409, museum="Oslo", until="2026-09-01")
    await t.run("piece_lend", await t.new("piece", fragile=True, away=False), status=403, museum="Oslo", until="2026-09-01")


async def t_return(t: T):
    p = await t.new("piece", away=True, fragile=False)
    x = await t.new("loan", piece=p, museum="Oslo", until="2026-09-01", back=False)
    eq(await t.run("loan_return", x, day="2026-09-04", damaged=True), {"late": 3, "fragile": True}, "return")
    row = await t.row("piece", p)
    eq((row["away"], row["fragile"], (await t.row("loan", x))["back"]), (False, True, True), "after")
    await t.run("loan_return", x, status=409, day="2026-09-04", damaged=False)
    q = await t.new("piece", away=True, fragile=False)
    eq(await t.run("loan_return", await t.new("loan", piece=q, until="2026-09-01", back=False), day="2026-08-01", damaged=False), {"late": 0, "fragile": False}, "early")
    r = await t.new("piece", away=True, fragile=True)
    eq(await t.run("loan_return", await t.new("loan", piece=r, until="2026-09-01", back=False), day="2026-09-01", damaged=False), {"late": 0, "fragile": True}, "still fragile")


async def t_overdue(t: T):
    p, q = await t.new("piece", title="Vase"), await t.new("piece", title="Bowl")
    for piece, m, u, back in ((p, "Oslo", "2026-05-01", False), (q, "Bonn", "2026-04-01", False), (p, "Rome", "2026-04-01", True), (q, "Kyiv", "2026-06-01", False)):
        await t.new("loan", piece=piece, museum=m, until=u, back=back)
    eq(await t.run("loan_overdue", day="2026-06-01"), [{"title": "Bowl", "museum": "Bonn", "days": 61}, {"title": "Vase", "museum": "Oslo", "days": 31}], "overdue")
    for m, u in (("Aachen", "2026-04-15"), ("Zug", "2026-03-01")):
        await t.new("loan", piece=p, museum=m, until=u, back=False)
    eq([x["museum"] for x in await t.run("loan_overdue", day="2026-06-01")], ["Zug", "Bonn", "Aachen", "Oslo"], "order")


MUSEUM = _brief(
    "museum", "wild",
    {"piece": ["title text required", "year int", "fragile bool default false", "away bool default false readonly"],
     "loan": ["piece ref(piece) required", "museum text required", "until date required", "back bool default false readonly"]},
    [Op("lend", "action", "piece", "one", "", """
async def piece_lend(db, piece, museum, until):
    if piece["fragile"]:
        raise Fail(403, "fragile")
    if piece["away"]:
        raise Fail(409, "away")
    await db.update("pieces", piece["id"], away=True)
    return await db.insert("loans", piece=piece["id"], museum=museum, until=until)
""", [E({"fragile": False, "away": False}, input={"museum": "A", "until": "2026-01-01"}, returns={"museum": "A", "back": False})], t_lend,
        inputs=["museum text required", "until date required"]),
     Op("return", "action", "loan", "one", "", """
async def loan_return(db, loan, day, damaged):
    if loan["back"]:
        raise Fail(409, "back already")
    await db.update("loans", loan["id"], back=True)
    piece = await db.get("pieces", loan["piece"])
    piece = await db.update("pieces", piece["id"], away=False, fragile=piece["fragile"] or damaged)
    return {"late": max(0, (day - loan["until"]).days), "fragile": piece["fragile"]}
""", [E({"until": "2026-01-01", "back": False}, ("piece", {"away": True, "fragile": False}), input={"day": "2026-01-02", "damaged": False}, returns={"late": 1, "fragile": False})],
        t_return, inputs=["day date required", "damaged bool required"]),
     Op("overdue", "query", "loan", "all", "", """
async def loan_overdue(db, day):
    out = []
    for x in sorted(await db.find("loans", back=False), key=lambda x: (x["until"], x["id"])):
        if x["until"] < day:
            out.append({"title": (await db.get("pieces", x["piece"]))["title"], "museum": x["museum"], "days": (day - x["until"]).days})
    return out
""", [E({}, ("piece", {"title": "V"}), ("loan", {"until": "2026-01-01", "back": False, "museum": "A"}), input={"day": "2026-01-03"}, returns={"rows": 1, "days": 2})], t_overdue,
        inputs=["day date required"])],
    ["Our town museum lends things to other museums.",
     "Every piece has a title. We add the year it was made if we know it. Some pieces are fragile, but not unless somebody ticks that. The program itself remembers which ones are away; at first a piece is not.",
     "A loan is about one piece and goes to some museum until a certain date, and we need all three. The program notes when it is back, which it isn't at the start.",
     "POST /api/pieces/{id}/lend sends a piece out: give museum and until. We don't lend fragile pieces, answer 403. One that is away answers 409. Mark the piece as away and return the loan.",
     "POST /api/loans/{id}/return when it comes home, with the day and whether it was damaged. A loan that is back already answers 409. Mark the loan as back and the piece as not away. If it was damaged the "
     "piece is fragile from now on. Return {late, fragile}: how many days after the until date it came, 0 if it was on time, and whether the piece is fragile now.",
     "GET /api/loans/overdue?day= lists loans that are not back and whose until date lies before that day. Return {title, museum, days}, the title being the piece's and days how late it is on that day. The ones "
     "that should have come back first are on top."])


# --- KEPT --------------------------------------------------------------------------------------
# --- escape rooms


async def t_play(t: T):
    r = await t.new("room", players=4, minutes=60)
    eq(await t.run("room_play", r, team="Owls", size=4), {"room": r, "team": "Owls", "size": 4, "seconds": None, "hints": 0}, "game")
    await t.run("room_play", r, status=409, team="Bats", size=2)
    await t.run("room_play", await t.new("room", players=4), status=400, team="Bats", size=5)
    q = await t.new("room", players=2)
    eq(await t.run("room_play", q, team="Bats", size=2), {"room": q, "size": 2}, "another room")
    h = await t.new("room", players=2)
    await t.new("game", room=h, seconds=100)
    await t.run("room_play", h, team="Bats", size=1)


async def t_hint(t: T):
    g = await t.new("game", room=await t.new("room"), team="Owls", size=2, hints=1)
    eq(await t.run("game_hint", g), {"hints": 2, "left": 1}, "second")
    eq(await t.run("game_hint", g), {"hints": 3, "left": 0}, "third")
    await t.run("game_hint", g, status=429)
    await t.run("game_hint", await t.new("game", room=await t.new("room"), seconds=100, hints=0), status=409)


async def t_escape(t: T):
    r = await t.new("room", minutes=60)
    g = await t.new("game", room=r, team="Owls", size=2, hints=2)
    eq(await t.run("game_escape", g, seconds=1800), {"escaped": True, "result": 1920}, "result")
    eq((await t.row("game", g))["seconds"], 1920, "seconds")
    await t.run("game_escape", g, status=409, seconds=10)
    h = await t.new("game", room=r, hints=1)
    eq(await t.run("game_escape", h, seconds=3541), {"escaped": False, "result": 3601}, "too late")
    for seconds, ok in ((3600, True), (3601, False)):
        eq(await t.run("game_escape", await t.new("game", room=r, hints=0), seconds=seconds), {"escaped": ok, "result": seconds}, "at the edge")


ESCAPE = _brief(
    "escape", "kept",
    {"room": ["name text required", "players int required min 1", "minutes int default 60 min 1"],
     "game": ["room ref(room) required", "team text required", "size int required min 1", "hints int default 0 readonly", "seconds int readonly"]},
    [Op("play", "action", "room", "one", "", """
async def room_play(db, room, team, size):
    if size > room["players"]:
        raise Fail(400, "too many")
    if any(g["seconds"] is None for g in await db.find("games", room=room["id"])):
        raise Fail(409, "busy")
    return await db.insert("games", room=room["id"], team=team, size=size)
""", [E({"players": 4}, input={"team": "A", "size": 2}, returns={"team": "A", "hints": 0})], t_play, inputs=["team text required", "size int required min 1"]),
     Op("hint", "action", "game", "one", "", """
async def game_hint(db, game):
    if game["seconds"] is not None:
        raise Fail(409, "over")
    if game["hints"] >= 3:
        raise Fail(429, "no hints left")
    await db.update("games", game["id"], hints=game["hints"] + 1)
    return {"hints": game["hints"] + 1, "left": 2 - game["hints"]}
""", [E({"hints": 0}, returns={"hints": 1, "left": 2})], t_hint),
     Op("escape", "action", "game", "one", "", """
async def game_escape(db, game, seconds):
    if game["seconds"] is not None:
        raise Fail(409, "over")
    result = seconds + 60 * game["hints"]
    await db.update("games", game["id"], seconds=result)
    room = await db.get("rooms", game["room"])
    return {"escaped": result <= room["minutes"] * 60, "result": result}
""", [E({"hints": 0}, ("room", {"minutes": 60}), input={"seconds": 100}, returns={"escaped": True, "result": 100})], t_escape, inputs=["seconds int required min 1"])],
    ["We run escape rooms.",
     "A room has a name, a maximum number of players and the minutes you get, which is an hour if we leave it out. Name and players are a must, and neither players nor minutes can be under 1.",
     "A game is one team in one room. They tell us the team name and the size of the group, 1 or more. The computer counts the hints, 0 at the start, and stores their time in seconds, which stays empty as long as "
     "they are still in there.",
     "POST /api/rooms/{id}/play starts a game for a team; send team and size. Groups bigger than the room's players answer 400. While somebody is still playing in that room answer 409. Return the game.",
     "POST /api/games/{id}/hint gives them a hint. If the game is over, so it has its seconds, answer 409. Three hints is the limit, after that answer 429. Return {hints, left}: how many they have had and how many "
     "they can still get.",
     "POST /api/games/{id}/escape stops the clock, with the seconds they took (at least 1). A game that is over answers 409. Every hint adds a minute. Store the time with that added, and return {escaped, result}: result is "
     "that time, and escaped tells if it is within the minutes of the room."])


# --- food bank


async def t_donate(t: T):
    p = await t.new("product", name="Rice", stock=5)
    eq(await t.run("product_donate", p, count=7, expires="2026-08-01"), {"product": p, "count": 7, "expires": "2026-08-01"}, "gift")
    eq((await t.row("product", p))["stock"], 12, "stock")
    await t.run("product_donate", p, status=422, count=0, expires="2026-08-01")


async def t_pack(t: T):
    a, b = await t.new("product", name="Rice", stock=5, limit=2), await t.new("product", name="Tea", stock=1, limit=3)
    c = await t.new("product", name="Oil", stock=0, limit=2)
    eq(await t.run("product_pack", people=2), {"items": [{"name": "Rice", "count": 4}, {"name": "Tea", "count": 1}], "total": 5}, "parcel")
    eq([(await t.row("product", x))["stock"] for x in (a, b, c)], [1, 0, 0], "stock")
    eq(await t.run("product_pack", people=1), {"total": 1}, "the rest")
    await t.run("product_pack", status=409, people=1)


async def t_expiring(t: T):
    a, b = await t.new("product", name="Rice"), await t.new("product", name="Milk")
    for p, n, day in ((a, 3, "2026-05-08"), (b, 2, "2026-05-03"), (b, 4, "2026-05-03"), (a, 9, "2026-05-09"), (b, 1, "2026-04-30")):
        await t.new("gift", product=p, count=n, expires=day)
    eq(await t.run("gift_expiring", day="2026-05-01"), [{"name": "Milk", "expires": "2026-05-03", "count": 6}, {"name": "Rice", "expires": "2026-05-08", "count": 3}], "expiring")
    await t.new("gift", product=a, count=5, expires="2026-05-01")
    eq([(x["name"], x["count"]) for x in await t.run("gift_expiring", day="2026-05-01")], [("Rice", 5), ("Milk", 6), ("Rice", 3)], "on the day itself")
    await t.new("gift", product=b, count=1, expires="2026-05-01")
    eq([x["name"] for x in await t.run("gift_expiring", day="2026-05-01")], ["Milk", "Rice", "Milk", "Rice"], "by name on one date")


PANTRY = _brief(
    "pantry", "kept",
    {"product": ["name text required", "limit int default 1 min 1", "stock int default 0 readonly"],
     "gift": ["product ref(product) required", "count int required min 1", "expires date required"]},
    [Op("donate", "action", "product", "one", "", """
async def product_donate(db, product, count, expires):
    await db.update("products", product["id"], stock=product["stock"] + count)
    return await db.insert("gifts", product=product["id"], count=count, expires=expires)
""", [E({"stock": 1}, input={"count": 2, "expires": "2026-01-01"}, returns={"count": 2}, after={"stock": 3})], t_donate,
        inputs=["count int required min 1", "expires date required"]),
     Op("pack", "action", "product", "all", "", """
async def product_pack(db, people):
    items = []
    for p in sorted(await db.find("products"), key=lambda p: p["name"]):
        n = min(p["stock"], p["limit"] * people)
        if n:
            await db.update("products", p["id"], stock=p["stock"] - n)
            items.append({"name": p["name"], "count": n})
    if not items:
        raise Fail(409, "empty")
    return {"items": items, "total": sum(i["count"] for i in items)}
""", [E({}, ("product", {"name": "A", "stock": 9, "limit": 2}), input={"people": 2}, returns={"total": 4})], t_pack, inputs=["people int required min 1"]),
     Op("expiring", "query", "gift", "all", "", """
async def gift_expiring(db, day):
    by = {}
    for g in await db.find("gifts"):
        if 0 <= (g["expires"] - day).days <= 7:
            name = (await db.get("products", g["product"]))["name"]
            by[(g["expires"], name)] = by.get((g["expires"], name), 0) + g["count"]
    return [{"name": n, "expires": e, "count": c} for (e, n), c in sorted(by.items())]
""", [E({}, ("product", {"name": "A"}), ("gift", {"count": 2, "expires": "2026-01-03"}), input={"day": "2026-01-01"}, returns={"rows": 1, "count": 2})], t_expiring,
        inputs=["day date required"])],
    ["Software for a food bank that hands out parcels.",
     "Products are things like rice or tea. They have a name and a limit, how many of it one person gets per parcel: 1 if nobody fills it in, and not less. The stock is counted by the software from 0.",
     "People bring gifts. A gift is a count of one product, at least 1, with the date it expires. Nothing can be missing.",
     "POST /api/products/{id}/donate books a gift; the body has count and expires. Add the count to the product's stock and return the gift.",
     "POST /api/products/pack makes a parcel for a household; send how many people it is for, 1 or more. Of every product they get the limit times the people, or whatever is in stock when that is less. Take it out of the stock. "
     "Return {items, total}: items is a list of {name, count} by name, without products they get nothing of, and total is all counts together. If there is nothing at all to give answer 409.",
     "GET /api/gifts/expiring?day= shows what expires on that day or in the 7 days after it. Return {name, expires, count} with the product's name; gifts of the same product with the same date are added up into one. Earliest "
     "date first, then by name."])


# --- taxi


async def t_fare(t: T):
    d = await t.new("driver", rate=200)
    for km, night, want in ((1, False, 600), (5, False, 1400), (5, True, 1750), (0, False, 600), (3, True, 1250)):
        eq(await t.run("fare", d, km=km, night=night), want, f"{km} km")
    eq(await t.run("fare", await t.new("driver", plate="Z9", rate=201), km=5, night=True), 1756, "rounded down")


async def t_ride(t: T):
    d = await t.new("driver", rate=200, busy=False)
    eq(await t.run("driver_ride", d, customer="Ann", km=5, night=False), {"driver": d, "customer": "Ann", "km": 5, "price": 1400, "stars": None}, "trip")
    eq((await t.row("driver", d))["busy"], True, "busy")
    await t.run("driver_ride", d, status=409, customer="Bo", km=5, night=False)


async def t_rate(t: T):
    d = await t.new("driver", plate="A1", busy=True)
    x = await t.new("trip", driver=d, customer="Ann", km=1)
    await t.new("trip", driver=d, customer="Cy", km=1, stars=4)
    await t.new("trip", driver=d, customer="Di", km=1, stars=4)
    await t.new("trip", driver=await t.new("driver", plate="B2"), stars=1)
    eq(await t.run("trip_rate", x, stars=5), {"trips": 3, "average": 4.3}, "rated")
    eq((await t.row("driver", d))["busy"], False, "free again")
    await t.run("trip_rate", x, status=409, stars=1)
    await t.run("trip_rate", x, status=422, stars=6)


TAXI = _brief(
    "taxi", "kept",
    {"driver": ["name text required", "plate text required unique", "rate int required min 1", "busy bool default false readonly"],
     "trip": ["driver ref(driver) required", "customer text required", "km int required min 0", "price int default 0 readonly", "stars int readonly"]},
    [Op("fare", "helper", "driver", "one", "", """
async def fare(db, driver, km, night):
    price = max(600, 400 + driver["rate"] * km)
    return price * 125 // 100 if night else price
""", [E({"rate": 100}, input={"km": 10, "night": False}, returns={"value": 1400})], t_fare, inputs=["km int required min 0", "night bool required"]),
     Op("ride", "action", "driver", "one", "", """
async def driver_ride(db, driver, customer, km, night):
    if driver["busy"]:
        raise Fail(409, "busy")
    await db.update("drivers", driver["id"], busy=True)
    return await db.insert("trips", driver=driver["id"], customer=customer, km=km, price=await fare(db, driver, km, night))
""", [E({"rate": 100, "busy": False}, input={"customer": "A", "km": 10, "night": False}, returns={"km": 10, "price": 1400})], t_ride,
        inputs=["customer text required", "km int required min 0", "night bool required"], uses=["fare"]),
     Op("rate", "action", "trip", "one", "", """
async def trip_rate(db, trip, stars):
    if trip["stars"] is not None:
        raise Fail(409, "rated already")
    await db.update("trips", trip["id"], stars=stars)
    await db.update("drivers", trip["driver"], busy=False)
    rated = [x["stars"] for x in await db.find("trips", driver=trip["driver"]) if x["stars"] is not None]
    return {"trips": len(rated), "average": round(sum(rated) / len(rated), 1)}
""", [E({}, ("driver", {"busy": True}), input={"stars": 4}, returns={"trips": 1, "average": 4})], t_rate, inputs=["stars int required min 1 max 5"])],
    ["A taxi company with a handful of drivers. Prices are in cents.",
     "Drivers have a name and a number plate; no two have the same plate. Each has their own rate, the cents per kilometre, at least 1. The app keeps track of who is busy, a new driver isn't.",
     "A trip is made by a driver for a customer, whose name we want, over a number of whole km (0 is fine). The app calculates the price, 0 until it has, and keeps the stars the customer gives, nothing at first.",
     "Shared calculation fare: what a trip with this driver costs for some km (0 or more) and night, which is true or false. It is 400 plus the driver's rate for every km, but never under 600. At night add 25 percent to all of "
     "that, rounded down.",
     "POST /api/drivers/{id}/ride sends the driver off with customer, km and night. A busy driver answers 409. The driver is busy from then on. Return the trip with the price that fare gives.",
     "POST /api/trips/{id}/rate ends the trip: the customer gives 1 to 5 stars. Rated trips answer 409. Save the stars, and the driver is no longer busy. Return {trips, average}: how many trips of this driver have stars and "
     "their average, rounded to 1 decimal."])


# --- tool sharing


async def t_borrow(t: T):
    x = await t.new("tool", owner="Ann", name="Drill", deposit=500)
    eq(await t.run("tool_borrow", x, neighbour="Bo", since="2026-02-01", days=3), {"tool": x, "neighbour": "Bo", "since": "2026-02-01", "days": 3, "returned": False}, "loan")
    await t.run("tool_borrow", x, status=409, neighbour="Cy", since="2026-02-04", days=1)
    eq(await t.run("tool_borrow", x, neighbour="Cy", since="2026-02-05", days=1), {"neighbour": "Cy"}, "after it")
    eq(await t.run("tool_borrow", x, neighbour="Di", since="2026-01-30", days=1), {"neighbour": "Di"}, "before it")
    await t.run("tool_borrow", x, status=409, neighbour="Ed", since="2026-01-20", days=40)
    await t.run("tool_borrow", x, status=400, neighbour="Ann", since="2026-06-01", days=1)
    y = await t.new("tool", owner="Ann", name="Saw")
    eq(await t.run("tool_borrow", y, neighbour="Bo", since="2026-02-01", days=3), {"tool": y}, "another tool")
    await t.run("tool_borrow", y, status=409, neighbour="Cy", since="2026-01-30", days=2)
    await t.new("borrowing", tool=y, neighbour="Di", since="2026-05-01", days=9, returned=True)
    eq(await t.run("tool_borrow", y, neighbour="Cy", since="2026-05-02", days=2), {"neighbour": "Cy"}, "that one was returned")


async def t_give(t: T):
    x = await t.new("tool", deposit=500)
    b = await t.new("borrowing", tool=x, neighbour="Bo", since="2026-02-01", days=3, returned=False)
    eq(await t.run("borrowing_give", b, day="2026-02-06"), {"days_late": 2, "refund": 300}, "late")
    eq((await t.row("borrowing", b))["returned"], True, "returned")
    await t.run("borrowing_give", b, status=409, day="2026-02-06")
    c = await t.new("borrowing", tool=x, since="2026-02-01", days=3, returned=False)
    eq(await t.run("borrowing_give", c, day="2026-02-04"), {"days_late": 0, "refund": 500}, "in time")
    d = await t.new("borrowing", tool=x, since="2026-02-01", days=3, returned=False)
    eq(await t.run("borrowing_give", d, day="2026-03-01"), {"refund": 0}, "never below 0")


async def t_popular(t: T):
    a, b, c = [await t.new("tool", name=n) for n in ("Saw", "Drill", "Rake")]
    for x, n in ((a, 3), (a, 4), (b, 7), (b, 0 + 1)):
        await t.new("borrowing", tool=x, days=n, since="2026-02-01")
    eq(await t.run("tool_popular"), [{"name": "Drill", "times": 2, "days": 8}, {"name": "Saw", "times": 2, "days": 7}, {"name": "Rake", "times": 0, "days": 0}], "popular")


TOOLS = _brief(
    "tools", "kept",
    {"tool": ["name text required", "owner text required", "deposit int default 0 min 0"],
     "borrowing": ["tool ref(tool) required", "neighbour text required", "since date required", "days int required min 1", "returned bool default false readonly"]},
    [Op("borrow", "action", "tool", "one", "", """
async def tool_borrow(db, tool, neighbour, since, days):
    if neighbour == tool["owner"]:
        raise Fail(400, "your own")
    for b in await db.find("borrowings", tool=tool["id"], returned=False):
        if (since - b["since"]).days <= b["days"] and (b["since"] - since).days <= days:
            raise Fail(409, "lent out")
    return await db.insert("borrowings", tool=tool["id"], neighbour=neighbour, since=since, days=days)
""", [E({"owner": "O"}, input={"neighbour": "A", "since": "2026-01-01", "days": 2}, returns={"neighbour": "A", "returned": False})], t_borrow,
        inputs=["neighbour text required", "since date required", "days int required min 1"]),
     Op("give", "action", "borrowing", "one", "", """
async def borrowing_give(db, borrowing, day):
    if borrowing["returned"]:
        raise Fail(409, "returned already")
    late = max(0, (day - borrowing["since"]).days - borrowing["days"])
    tool = await db.get("tools", borrowing["tool"])
    await db.update("borrowings", borrowing["id"], returned=True)
    return {"days_late": late, "refund": max(0, tool["deposit"] - 100 * late)}
""", [E({"since": "2026-01-01", "days": 3, "returned": False}, ("tool", {"deposit": 500}), input={"day": "2026-01-02"}, returns={"days_late": 0, "refund": 500})], t_give,
        inputs=["day date required"]),
     Op("popular", "query", "tool", "all", "", """
async def tool_popular(db):
    out = []
    for x in await db.find("tools"):
        b = await db.find("borrowings", tool=x["id"])
        out.append({"name": x["name"], "times": len(b), "days": sum(y["days"] for y in b)})
    return sorted(out, key=lambda x: (-x["times"], -x["days"], x["name"]))
""", [E({}, ("tool", {"name": "A"}), returns={"rows": 1, "times": 0, "days": 0})], t_popular)],
    ["Neighbours in our street share their tools.",
     "A tool has a name and an owner, the name of the neighbour it belongs to. Both are needed. Some owners want a deposit in cents. If they don't say so it is 0, and it can't be negative.",
     "A borrowing is one tool that goes to a neighbour since some date, for a number of days, 1 or more. The system knows if it was returned; that begins as no.",
     "POST /api/tools/{id}/borrow with neighbour, since and days. You can't borrow your own tool, answer 400. A borrowing lasts from its since date up to and including the date that is days later. If this would overlap with one of "
     "the same tool that hasn't been returned, even by a single day, answer 409. Return the borrowing.",
     "POST /api/borrowings/{id}/give brings it back on a day, which you send. If it was returned already answer 409. It is late by every day past its last day. Return {days_late, refund}: the refund is the tool's deposit minus "
     "100 for each day late, never below 0. Mark it returned.",
     "GET /api/tools/popular lists every tool with {name, times, days}: how often it was borrowed and for how many days altogether. The most borrowed come first, then those with more days, then by name."])


# --- chess club


async def t_match(t: T):
    a, b = await t.new("player", name="Ann", rating=1200), await t.new("player", name="Bo", rating=1300)
    eq(await t.run("player_match", a, opponent=b, result="win"), {"white": a, "black": b, "result": "win", "change": 24}, "game")
    eq([(await t.row("player", x))["rating"] for x in (a, b)], [1224, 1276], "ratings")
    eq(await t.run("player_match", a, opponent=b, result="draw"), {"change": 0}, "draw")
    eq(await t.run("player_match", a, opponent=b, result="loss"), {"change": -16}, "loss")
    await t.run("player_match", a, status=400, opponent=a, result="win")
    await t.run("player_match", a, status=404, opponent=999, result="win")
    c, d = await t.new("player", rating=1250), await t.new("player", rating=1250)
    eq(await t.run("player_match", c, opponent=d, result="win"), {"change": 16}, "equal ratings")


async def t_undo(t: T):
    a, b = await t.new("player", rating=1224), await t.new("player", rating=1276)
    g = await t.new("game", white=a, black=b, result="win", change=24, undone=False)
    eq(await t.run("game_undo", g), {"id": g, "undone": True}, "game")
    eq([(await t.row("player", x))["rating"] for x in (a, b)], [1200, 1300], "ratings")
    await t.run("game_undo", g, status=409)


async def t_record(t: T):
    a, b = await t.new("player", name="Ann"), await t.new("player", name="Bo")
    for w, k, r, u in ((a, b, "win", False), (b, a, "win", False), (b, a, "loss", False), (a, b, "draw", False), (a, b, "loss", True)):
        await t.new("game", white=w, black=k, result=r, change=0, undone=u)
    eq(await t.run("player_record", a), {"wins": 2, "draws": 1, "losses": 1}, "Ann")
    eq(await t.run("player_record", b), {"wins": 1, "draws": 1, "losses": 2}, "Bo")


CHESS = _brief(
    "chess", "kept",
    {"player": ["name text required", "rating int default 1200 readonly"],
     "game": ["white ref(player) required", "black ref(player) required", "result enum(win,draw,loss) required", "change int default 0 readonly", "undone bool default false readonly"]},
    [Op("match", "action", "player", "one", "", """
async def player_match(db, player, opponent, result):
    if opponent == player["id"]:
        raise Fail(400, "the same player")
    other = await db.get("players", opponent)
    if other is None:
        raise Fail(404, "no such player")
    if result == "draw":
        change = 0
    else:
        winner, loser = (player, other) if result == "win" else (other, player)
        change = 24 if winner["rating"] < loser["rating"] else 16
        change = change if result == "win" else -change
    await db.update("players", player["id"], rating=player["rating"] + change)
    await db.update("players", other["id"], rating=other["rating"] - change)
    return await db.insert("games", white=player["id"], black=other["id"], result=result, change=change)
""", [E({"rating": 1200}, ("player", {"rating": 1200}), input={"opponent": 2, "result": "win"}, returns={"change": 16}, after={"rating": 1216})], t_match,
        inputs=["opponent int required", "result enum(win,draw,loss) required"]),
     Op("undo", "action", "game", "one", "", """
async def game_undo(db, game):
    if game["undone"]:
        raise Fail(409, "undone already")
    for who, sign in ((game["white"], -1), (game["black"], 1)):
        p = await db.get("players", who)
        await db.update("players", who, rating=p["rating"] + sign * game["change"])
    return await db.update("games", game["id"], undone=True)
""", [E({"change": 0, "undone": False}, returns={"undone": True})], t_undo),
     Op("record", "query", "player", "one", "", """
async def player_record(db, player):
    out = {"win": 0, "draw": 0, "loss": 0}
    turned = {"win": "loss", "loss": "win", "draw": "draw"}
    for g in await db.find("games", white=player["id"], undone=False):
        out[g["result"]] += 1
    for g in await db.find("games", black=player["id"], undone=False):
        out[turned[g["result"]]] += 1
    return {"wins": out["win"], "draws": out["draw"], "losses": out["loss"]}
""", [E({}, returns={"wins": 0, "draws": 0, "losses": 0})], t_record)],
    ["Our chess club keeps its own ratings.",
     "Players have a name. Everyone begins with a rating of 1200, and only the system changes it.",
     "A game is between two players, white and black. The result is win, draw or loss, seen from white. Those three are needed. The system stores the change, the points white gained (0 to begin with), and if the game was undone, "
     "at first no.",
     "POST /api/players/{id}/match reports a game that this player had with white against an opponent (the id of a player), with the result: win, draw or loss. If the opponent is the player themselves answer 400, and if there is no such "
     "player answer 404. The winner takes 16 points from the loser, or 24 if the winner had the lower rating of the two. A draw changes nothing. Update both ratings and return the game; its change is what white gained, negative "
     "when white lost.",
     "POST /api/games/{id}/undo takes a game back that was entered wrongly. If it was undone already answer 409. Both players get their rating back as if that change had not happened. Mark it undone and return the game.",
     "GET /api/players/{id}/record gives {wins, draws, losses} for a player, with either colour. Games that were undone don't count."])


# --- daycare


async def t_bring(t: T):
    g = await t.new("group", name="Bees", places=1)
    a, b = await t.new("kid", group=g, name="Ann", sick=False), await t.new("kid", group=g, name="Bo", sick=False)
    eq(await t.run("kid_bring", a, day="2026-02-02", hour=8), {"kid": a, "day": "2026-02-02", "came": 8, "went": None}, "visit")
    await t.run("kid_bring", a, status=409, day="2026-02-02", hour=9)
    await t.run("kid_bring", b, status=507, day="2026-02-02", hour=9)
    eq(await t.run("kid_bring", b, day="2026-02-03", hour=9), {"came": 9}, "next day")
    await t.run("kid_bring", await t.new("kid", group=await t.new("group"), sick=True), status=403, day="2026-02-02", hour=8)
    h, i = await t.new("group", places=2), await t.new("group", places=1)
    k = [await t.new("kid", group=x, sick=False) for x in (h, h, i, h)]
    for x in k[:3]:
        eq(await t.run("kid_bring", x, day="2026-03-02", hour=8), {"kid": x}, "room for everyone")
    await t.run("kid_bring", k[3], status=507, day="2026-03-02", hour=8)
    await t.new("visit", kid=k[3], day="2026-03-01", came=8)
    j = await t.new("group", places=1)
    m, n = await t.new("kid", group=j, sick=False), await t.new("kid", group=j, sick=False)
    await t.new("visit", kid=m, day="2026-03-02", came=8, went=9)
    eq(await t.run("kid_bring", n, day="2026-03-02", hour=10), {"kid": n}, "the other one went home")
    eq(await t.run("kid_bring", n, day="2026-03-03", hour=8), {"kid": n}, "and comes back")


async def t_fetch(t: T):
    v = await t.new("visit", kid=await t.new("kid", group=await t.new("group")), day="2026-02-02", came=8)
    await t.run("visit_fetch", v, status=400, hour=7)
    eq(await t.run("visit_fetch", v, hour=18), {"hours": 10, "cost": 9500}, "long day")
    eq((await t.row("visit", v))["went"], 18, "went")
    await t.run("visit_fetch", v, status=409, hour=18)
    w = await t.new("visit", kid=await t.new("kid", group=await t.new("group")), day="2026-02-02", came=9)
    eq(await t.run("visit_fetch", w, hour=17), {"hours": 8, "cost": 7200}, "eight hours")
    x = await t.new("visit", kid=await t.new("kid", group=await t.new("group")), day="2026-02-02", came=9)
    await t.run("visit_fetch", x, status=400, hour=9)
    eq(await t.run("visit_fetch", x, hour=10), {"hours": 1, "cost": 900}, "one hour")


async def t_present(t: T):
    g, h = await t.new("group", name="Bees", places=4), await t.new("group", name="Ants", places=3)
    some = [await t.new("kid", group=x, name=n) for x, n in ((g, "Cy"), (g, "Bo"), (h, "Di"))]
    for k, day, went in ((some[0], "2026-02-02", None), (some[1], "2026-02-02", None), (some[2], "2026-02-02", 12), (some[2], "2026-02-01", None)):
        await t.new("visit", kid=k, day=day, came=8, **({"went": went} if went else {}))
    eq(await t.run("group_present", day="2026-02-02"), [{"group": "Ants", "kids": [], "free": 3}, {"group": "Bees", "kids": ["Bo", "Cy"], "free": 2}], "present")
    await t.new("group", name="Cats", places=9)
    eq([x["group"] for x in await t.run("group_present", day="2026-02-02")], ["Ants", "Bees", "Cats"], "by name")


DAYCARE = _brief(
    "daycare", "kept",
    {"group": ["name text required", "places int required min 1"],
     "kid": ["group ref(group) required", "name text required", "sick bool default false"],
     "visit": ["kid ref(kid) required", "day date required", "came int required min 0 max 23", "went int readonly"]},
    [Op("bring", "action", "kid", "one", "", """
async def kid_bring(db, kid, day, hour):
    if kid["sick"]:
        raise Fail(403, "sick")
    if await db.find("visits", kid=kid["id"], day=day):
        raise Fail(409, "here already")
    group = await db.get("groups", kid["group"])
    here = 0
    for c in await db.find("kids", group=group["id"]):
        here += any(v["went"] is None for v in await db.find("visits", kid=c["id"], day=day))
    if here >= group["places"]:
        raise Fail(507, "full")
    return await db.insert("visits", kid=kid["id"], day=day, came=hour)
""", [E({"sick": False}, ("group", {"places": 3}), input={"day": "2026-01-01", "hour": 8}, returns={"came": 8})], t_bring,
        inputs=["day date required", "hour int required min 0 max 23"]),
     Op("fetch", "action", "visit", "one", "", """
async def visit_fetch(db, visit, hour):
    if visit["went"] is not None:
        raise Fail(409, "gone already")
    hours = hour - visit["came"]
    if hours <= 0:
        raise Fail(400, "too early")
    await db.update("visits", visit["id"], went=hour)
    return {"hours": hours, "cost": hours * 900 + max(0, hours - 9) * 500}
""", [E({"came": 8}, input={"hour": 10}, returns={"hours": 2, "cost": 1800})], t_fetch, inputs=["hour int required min 0 max 23"]),
     Op("present", "query", "group", "all", "", """
async def group_present(db, day):
    out = []
    for g in sorted(await db.find("groups"), key=lambda g: g["name"]):
        names = []
        for c in await db.find("kids", group=g["id"]):
            if any(v["went"] is None for v in await db.find("visits", kid=c["id"], day=day)):
                names.append(c["name"])
        out.append({"group": g["name"], "kids": sorted(names), "free": g["places"] - len(names)})
    return out
""", [E({}, ("group", {"name": "A", "places": 2}), input={"day": "2026-01-01"}, returns={"rows": 1, "free": 2})], t_present, inputs=["day date required"])],
    ["A daycare for small kids. Prices are in cents.",
     "The kids are in groups. A group has a name and so many places, at least one, both required.",
     "Every kid belongs to a group and has a name, neither can be left out. We can mark a kid as sick; normally they aren't.",
     "A visit is one day of one kid. It has the hour they came, 0 to 23, and all of this has to be there. The hour they went is filled in by the system and empty until then.",
     "POST /api/kids/{id}/bring is for the morning, with the day and the hour (0 to 23). Sick kids stay home, answer 403. If the kid already has a visit on that day answer 409. If as many kids of the group as it has places are there on "
     "that day and haven't gone yet answer 507. Return the new visit.",
     "POST /api/visits/{id}/fetch when the parents come, with the hour (0 to 23). If the kid already went answer 409, and an hour that isn't later than the one they came at answers 400. Write down when they went. Return {hours, cost}: an "
     "hour costs 900, and every hour after the ninth costs 500 on top.",
     "GET /api/groups/present?day= tells us for every group, by name, who is there on that day and hasn't gone yet. Return {group, kids, free}: the group's name, the names of those kids in alphabetical order, and how many places are "
     "left."])

WILD = [MARINA, QUIZ, COFFEE, CLIMBING, PIANO, MUSEUM]
KEPT = [ESCAPE, PANTRY, TAXI, TOOLS, CHESS, DAYCARE]
