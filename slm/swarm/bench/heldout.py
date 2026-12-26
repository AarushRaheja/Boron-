"""Held-out briefs. Written before any model was run on them and scored only for final numbers: do not tune on these."""

from slm.swarm.bench.core import Brief, E, Op, T, eq


# --- library ---------------------------------------------------------------------

async def t_borrow(t: T):
    m, b = await t.new("member", max_loans=2), await t.new("book", copies=1)
    out = await t.run("book_borrow", b, member=m, day="2026-02-20")
    eq(out, {"member": m, "book": b, "due": "2026-03-06", "returned": None}, "loan")
    m2 = await t.new("member")
    await t.run("book_borrow", b, status=409, member=m2, day="2026-02-20")
    await t.run("book_borrow", b, status=404, member=99, day="2026-02-20")
    await t.run("book_borrow", await t.new("book", copies=3), member=m, day="2026-02-20")
    await t.run("book_borrow", await t.new("book", copies=3), status=409, member=m, day="2026-02-20")
    c = await t.new("book", copies=1)
    await t.new("loan", book=c, member=m2, due="2026-01-01", returned="2026-01-01")
    await t.run("book_borrow", c, member=m2, day="2026-02-20")


async def t_fee(t: T):
    m, b = await t.new("member"), await t.new("book")
    for due, day, want in (("2026-01-10", "2026-01-10", 0), ("2026-01-10", "2026-01-13", 60), ("2026-01-10", "2026-01-01", 0),
                           ("2026-01-10", "2026-12-31", 1000)):
        x = await t.new("loan", book=b, member=m, due=due)
        eq(await t.run("late_fee", x, day=day), want, f"due {due} back {day}")


async def t_return(t: T):
    m, b = await t.new("member", owes=5), await t.new("book")
    x = await t.new("loan", book=b, member=m, due="2026-01-10")
    eq(await t.run("loan_give_back", x, day="2026-01-12"), {"returned": "2026-01-12", "fee": 40}, "answer")
    eq((await t.row("member", m))["owes"], 45, "owes")
    await t.run("loan_give_back", x, status=409, day="2026-01-13")


async def t_popular(t: T):
    m = await t.new("member")
    a, b, c = [await t.new("book", title=x) for x in ("A", "B", "C")]
    for bk in (b, b, c, c, c):
        await t.new("loan", book=bk, member=m, due="2026-01-10")
    eq(await t.run("book_popular", limit=2), [{"title": "C", "loans": 3}, {"title": "B", "loans": 2}], "top 2")
    eq(await t.run("book_popular", limit=9), [{"title": "C"}, {"title": "B"}], "never borrowed books are left out")
    _ = a


LIBRARY = Brief(
    "library", "heldout", "A small library that lends books to members. Fees are in cents.",
    {"member": ["name text required", "max_loans int default 3 min 1", "owes int default 0 readonly"],
     "book": ["title text required", "copies int default 1 min 0"],
     "loan": ["book ref(book) required", "member ref(member) required", "due date required", "returned date readonly",
              "fee int default 0 readonly"]},
    [Op("borrow", "action", "book", "one",
        "Lends the book to a member. If the member does not exist answer 404. A loan is open while returned is null. If the "
        "book's open loans already use all its copies answer 409. If the member already has max_loans open loans answer "
        "409. Create a loan due 14 days after day and return it.",
        """
async def book_borrow(db, book, member, day):
    person = await db.get("members", member)
    if person is None:
        raise Fail(404, "no such member")
    if len(await db.find("loans", book=book["id"], returned=None)) >= book["copies"]:
        raise Fail(409, "no copies left")
    if len(await db.find("loans", member=member, returned=None)) >= person["max_loans"]:
        raise Fail(409, "too many loans")
    return await db.insert("loans", book=book["id"], member=member, due=day + timedelta(days=14))
""", [E({"copies": 1}, ("member", {}), input={"member": 1, "day": "2026-01-01"}, returns={"due": "2026-01-15", "member": 1}),
      E({"copies": 1}, ("member", {}), ("loan", {"returned": None}), input={"member": 1, "day": "2026-01-01"}, status=409),
      E({"copies": 1}, input={"member": 5, "day": "2026-01-01"}, status=404)], t_borrow,
        inputs=["member int required", "day date required"]),
     Op("late_fee", "helper", "loan", "one",
        "Returns the fee for bringing the loan back on day: 20 for every day after due, never more than 1000, and 0 when it "
        "is not late.",
        """
async def late_fee(db, loan, day):
    return min(1000, max(0, (day - loan["due"]).days * 20))
""", [E({"due": "2026-01-01"}, input={"day": "2026-01-02"}, returns={"value": 20}),
      E({"due": "2026-01-05"}, input={"day": "2026-01-02"}, returns={"value": 0})], t_fee, inputs=["day date required"]),
     Op("give_back", "action", "loan", "one",
        "Records that the book came back on day. If the loan already has a returned date answer 409. Set returned to day "
        "and fee to late_fee, add the fee to what the member owes, and return the loan.",
        """
async def loan_give_back(db, loan, day):
    if loan["returned"] is not None:
        raise Fail(409, "already returned")
    fee = await late_fee(db, loan, day)
    member = await db.get("members", loan["member"])
    await db.update("members", member["id"], owes=member["owes"] + fee)
    return await db.update("loans", loan["id"], returned=day, fee=fee)
""", [E({"due": "2026-01-01"}, input={"day": "2026-01-02"}, returns={"fee": 20, "returned": "2026-01-02"}, after={"fee": 20}),
      E({"returned": "2026-01-01"}, input={"day": "2026-01-02"}, status=409)], t_return, inputs=["day date required"],
        uses=["late_fee"]),
     Op("popular", "query", "book", "all",
        "Returns up to limit entries {title, loans}, one per book that was borrowed at least once, where loans is how many "
        "loans it ever had. Most loans first, then title.",
        """
async def book_popular(db, limit):
    out = [{"title": b["title"], "loans": len(await db.find("loans", book=b["id"]))} for b in await db.find("books")]
    return sorted([x for x in out if x["loans"]], key=lambda x: (-x["loans"], x["title"]))[:limit]
""", [E({}, input={"limit": 3})], t_popular, inputs=["limit int required min 1"])])


# --- payroll -----------------------------------------------------------------------

async def t_pay(t: T):
    w = await t.new("worker", hourly=1000)
    for m, want in ((0, 0), (90, 1500), (2400, 40000), (2460, 41500), (1, 16)):
        eq(await t.run("gross_pay", w, minutes=m), want, f"{m} minutes")


async def t_clock_in(t: T):
    w = await t.new("worker")
    eq(await t.run("worker_clock_in", w, day="2026-01-05", minute=540), {"worker": w, "start_minute": 540, "end_minute": None}, "shift")
    await t.run("worker_clock_in", w, status=409, day="2026-01-06", minute=1)
    off = await t.new("worker", active=False)
    await t.run("worker_clock_in", off, status=400, day="2026-01-06", minute=1)
    await t.run("worker_clock_in", w, status=422, day="2026-01-06", minute=1440)


async def t_clock_out(t: T):
    w = await t.new("worker")
    s = await t.new("shift", worker=w, day="2026-01-05", start_minute=540)
    await t.run("shift_clock_out", s, status=400, minute=540, break_minutes=0)
    await t.run("shift_clock_out", s, status=400, minute=570, break_minutes=30)
    eq(await t.run("shift_clock_out", s, minute=1020, break_minutes=30), {"end_minute": 1020, "worked": 450}, "answer")
    await t.run("shift_clock_out", s, status=409, minute=1030, break_minutes=0)


async def t_payslip(t: T):
    w = await t.new("worker", hourly=1200)
    for day, m in (("2026-01-04", 999), ("2026-01-05", 1500), ("2026-01-11", 960), ("2026-01-12", 999)):
        await t.new("shift", worker=w, day=day, start_minute=0, end_minute=1, worked=m)
    eq(await t.run("worker_payslip", w, week_start="2026-01-05"), {"shifts": 2, "minutes": 2460, "gross": 49800}, "payslip")
    await t.run("worker_payslip", w, status=400, week_start="2026-01-06")


PAYROLL = Brief(
    "payroll", "heldout", "Time clock and pay for a cafe. Times of day are minutes after midnight and pay is in cents.",
    {"worker": ["name text required", "hourly int required min 0", "active bool default true"],
     "shift": ["worker ref(worker) required", "day date required", "start_minute int required min 0 max 1439",
               "end_minute int readonly", "worked int default 0 readonly"]},
    [Op("gross_pay", "helper", "worker", "one",
        "Returns the pay in cents for that many minutes in one week: hourly for each 60 minutes, and one and a half times "
        "as much for the minutes above 2400. Round the final amount down to a whole number.",
        """
async def gross_pay(db, worker, minutes):
    extra = max(0, minutes - 2400)
    return (worker["hourly"] * (2 * (minutes - extra) + 3 * extra)) // 120
""", [E({"hourly": 600}, input={"minutes": 60}, returns={"value": 600}),
      E({"hourly": 600}, input={"minutes": 2460}, returns={"value": 24900})], t_pay, inputs=["minutes int required min 0"]),
     Op("clock_in", "action", "worker", "one",
        "Starts a shift. If the worker is not active answer 400. If the worker has a shift with no end_minute answer 409. "
        "Create a shift on day with start_minute = minute and return it.",
        """
async def worker_clock_in(db, worker, day, minute):
    if not worker["active"]:
        raise Fail(400, "not active")
    if await db.find("shifts", worker=worker["id"], end_minute=None):
        raise Fail(409, "already clocked in")
    return await db.insert("shifts", worker=worker["id"], day=day, start_minute=minute)
""", [E({"active": True}, input={"day": "2026-01-01", "minute": 5}, returns={"start_minute": 5, "end_minute": None}),
      E({"active": False}, input={"day": "2026-01-01", "minute": 5}, status=400),
      E({}, ("shift", {"end_minute": None}), input={"day": "2026-01-01", "minute": 5}, status=409)], t_clock_in,
        inputs=["day date required", "minute int required min 0 max 1439"]),
     Op("clock_out", "action", "shift", "one",
        "Ends the shift. If it already has an end_minute answer 409. Worked is minute minus start_minute minus "
        "break_minutes. If worked is not above 0 answer 400. Store end_minute = minute and worked, and return the shift.",
        """
async def shift_clock_out(db, shift, minute, break_minutes):
    if shift["end_minute"] is not None:
        raise Fail(409, "already ended")
    worked = minute - shift["start_minute"] - break_minutes
    if worked <= 0:
        raise Fail(400, "no time worked")
    return await db.update("shifts", shift["id"], end_minute=minute, worked=worked)
""", [E({"start_minute": 10}, input={"minute": 100, "break_minutes": 5}, returns={"worked": 85, "end_minute": 100}),
      E({"start_minute": 10}, input={"minute": 9, "break_minutes": 0}, status=400),
      E({"start_minute": 10, "end_minute": 20}, input={"minute": 30, "break_minutes": 0}, status=409)], t_clock_out,
        inputs=["minute int required min 0 max 1439", "break_minutes int default 0 min 0"]),
     Op("payslip", "query", "worker", "one",
        "Pay for the 7 days that begin on week_start. If week_start is not a Monday answer 400. Returns {shifts, minutes, "
        "gross}: how many of the worker's shifts have their day in that week, the sum of their worked minutes, and "
        "gross_pay for those minutes.",
        """
async def worker_payslip(db, worker, week_start):
    if week_start.weekday() != 0:
        raise Fail(400, "week_start must be a Monday")
    end = week_start + timedelta(days=7)
    rows = [s for s in await db.find("shifts", worker=worker["id"]) if week_start <= s["day"] < end]
    minutes = sum(s["worked"] for s in rows)
    return {"shifts": len(rows), "minutes": minutes, "gross": await gross_pay(db, worker, minutes)}
""", [E({"hourly": 600}, ("shift", {"day": "2026-01-06", "worked": 120}), input={"week_start": "2026-01-05"},
        returns={"shifts": 1, "minutes": 120, "gross": 1200}),
      E({}, input={"week_start": "2026-01-07"}, status=400)], t_payslip, inputs=["week_start date required"],
        uses=["gross_pay"])])


# --- auctions ------------------------------------------------------------------------

async def t_bid(t: T):
    x = await t.new("lot", start_price=100, step=10, status="open")
    await t.run("lot_bid", x, status=409, bidder="a", amount=99)
    eq(await t.run("lot_bid", x, bidder="a", amount=100), {"lot": x, "bidder": "a", "amount": 100}, "first bid")
    await t.run("lot_bid", x, status=409, bidder="b", amount=109)
    await t.run("lot_bid", x, status=400, bidder="a", amount=200)
    await t.run("lot_bid", x, bidder="b", amount=110)
    await t.run("lot_bid", x, bidder="a", amount=120)
    eq(len(await t.rows("bid")), 3, "bids")
    s = await t.new("lot", start_price=1, status="sold")
    await t.run("lot_bid", s, status=409, bidder="a", amount=9)


async def t_finish(t: T):
    x = await t.new("lot", start_price=10, reserve=50, status="open")
    await t.new("bid", lot=x, bidder="a", amount=40)
    await t.new("bid", lot=x, bidder="b", amount=60)
    eq(await t.run("lot_finish", x), {"status": "sold", "winner": "b", "final_price": 60}, "sold")
    await t.run("lot_finish", x, status=409)
    y = await t.new("lot", start_price=10, reserve=50, status="open")
    await t.new("bid", lot=y, bidder="a", amount=49)
    eq(await t.run("lot_finish", y), {"status": "unsold", "winner": None}, "below the reserve")
    z = await t.new("lot", start_price=10, status="open")
    eq(await t.run("lot_finish", z), {"status": "unsold", "winner": None}, "no bids")
    w = await t.new("lot", start_price=10, status="open")
    await t.new("bid", lot=w, bidder="a", amount=10)
    eq(await t.run("lot_finish", w), {"status": "sold", "winner": "a", "final_price": 10}, "no reserve")


async def t_bidders(t: T):
    x = await t.new("lot", start_price=1, status="open")
    for b, a in (("ann", 1), ("bob", 5), ("ann", 9), ("cy", 7)):
        await t.new("bid", lot=x, bidder=b, amount=a)
    eq(await t.run("lot_bidders", x), [{"bidder": "ann", "best": 9, "bids": 2}, {"bidder": "cy", "best": 7, "bids": 1},
                                       {"bidder": "bob", "best": 5, "bids": 1}], "bidders")


AUCTIONS = Brief(
    "auctions", "heldout", "An auction house. People bid on lots under a name.",
    {"lot": ["title text required", "start_price int required min 1", "step int default 1 min 1", "reserve int min 0",
             "status enum(open,sold,unsold) default open readonly", "winner text readonly", "final_price int readonly"],
     "bid": ["lot ref(lot) required", "bidder text required", "amount int required min 1"]},
    [Op("bid", "action", "lot", "one",
        "Places a bid. If the lot is not open answer 409. If the bidder already holds the highest bid answer 400. The "
        "first bid must be at least start_price and every later bid at least the highest bid plus step, otherwise answer "
        "409. Create the bid and return it.",
        """
async def lot_bid(db, lot, bidder, amount):
    if lot["status"] != "open":
        raise Fail(409, "lot is closed")
    bids = await db.find("bids", lot=lot["id"])
    top = max(bids, key=lambda b: b["amount"], default=None)
    if top and top["bidder"] == bidder:
        raise Fail(400, "you already lead")
    if amount < (top["amount"] + lot["step"] if top else lot["start_price"]):
        raise Fail(409, "bid is too low")
    return await db.insert("bids", lot=lot["id"], bidder=bidder, amount=amount)
""", [E({"start_price": 5}, input={"bidder": "a", "amount": 5}, returns={"amount": 5, "bidder": "a"}),
      E({"start_price": 5, "step": 3}, ("bid", {"bidder": "b", "amount": 6}), input={"bidder": "a", "amount": 8}, status=409),
      E({"start_price": 5, "step": 3}, ("bid", {"bidder": "a", "amount": 6}), input={"bidder": "a", "amount": 20}, status=400),
      E({"status": "sold"}, input={"bidder": "a", "amount": 20}, status=409)], t_bid,
        inputs=["bidder text required", "amount int required min 1"]),
     Op("finish", "action", "lot", "one",
        "Ends the auction. If the lot is not open answer 409. If there is a highest bid and it is at least the reserve (or "
        "the lot has no reserve), set status to sold, winner to its bidder and final_price to its amount. Otherwise set "
        "status to unsold. Return the lot.",
        """
async def lot_finish(db, lot):
    if lot["status"] != "open":
        raise Fail(409, "already finished")
    top = max(await db.find("bids", lot=lot["id"]), key=lambda b: b["amount"], default=None)
    if top and (lot["reserve"] is None or top["amount"] >= lot["reserve"]):
        return await db.update("lots", lot["id"], status="sold", winner=top["bidder"], final_price=top["amount"])
    return await db.update("lots", lot["id"], status="unsold")
""", [E({"reserve": 10}, ("bid", {"bidder": "a", "amount": 10}), returns={"status": "sold", "winner": "a", "final_price": 10}),
      E({"reserve": 10}, ("bid", {"bidder": "a", "amount": 9}), returns={"status": "unsold", "winner": None}),
      E({"reserve": None}, returns={"status": "unsold"}), E({"status": "sold"}, status=409)], t_finish),
     Op("bidders", "query", "lot", "one",
        "Returns one entry {bidder, best, bids} per person who bid on the lot: best is their highest amount and bids is how "
        "many bids they made. Highest best first.",
        """
async def lot_bidders(db, lot):
    out = {}
    for b in await db.find("bids", lot=lot["id"]):
        x = out.setdefault(b["bidder"], {"bidder": b["bidder"], "best": 0, "bids": 0})
        x["best"], x["bids"] = max(x["best"], b["amount"]), x["bids"] + 1
    return sorted(out.values(), key=lambda x: -x["best"])
""", [E({}, ("bid", {"bidder": "a", "amount": 3}))], t_bidders)])


# --- recipes --------------------------------------------------------------------------

async def t_cost(t: T):
    f, e = await t.new("ingredient", name="flour", cents_per_100=30), await t.new("ingredient", name="egg", cents_per_100=55)
    r = await t.new("recipe", serves=4)
    eq(await t.run("recipe_cost", r), 0, "empty")
    await t.new("part", recipe=r, ingredient=f, grams=250)
    await t.new("part", recipe=r, ingredient=e, grams=110)
    eq(await t.run("recipe_cost", r), 136, "75 + 60.5 rounded up")


async def t_scale(t: T):
    f = await t.new("ingredient", name="flour")
    e = await t.new("ingredient", name="egg")
    r = await t.new("recipe", serves=4)
    await t.new("part", recipe=r, ingredient=f, grams=250)
    await t.new("part", recipe=r, ingredient=e, grams=10)
    eq(await t.run("recipe_scaled", r, people=6), {"people": 6, "parts": [{"name": "egg", "grams": 15}, {"name": "flour", "grams": 375}]}, "for 6")
    eq(await t.run("recipe_scaled", r, people=1), {"parts": [{"name": "egg", "grams": 3}, {"name": "flour", "grams": 63}]}, "rounded up")


async def t_cook(t: T):
    f, e = await t.new("ingredient", name="flour", stock=500), await t.new("ingredient", name="egg", stock=20)
    r = await t.new("recipe", serves=4)
    await t.run("recipe_cook", r, status=400)
    await t.new("part", recipe=r, ingredient=f, grams=250)
    await t.new("part", recipe=r, ingredient=e, grams=15)
    eq(await t.run("recipe_cook", r), {"times_cooked": 1}, "cooked")
    eq([x["stock"] for x in await t.rows("ingredient")], [250, 5], "stock")
    await t.run("recipe_cook", r, status=409)
    eq([x["stock"] for x in await t.rows("ingredient")], [250, 5], "stock after a refusal")


async def t_can(t: T):
    f = await t.new("ingredient", name="flour", stock=100)
    a, b = await t.new("recipe", name="A", serves=1), await t.new("recipe", name="B", serves=1)
    await t.new("recipe", name="Empty", serves=1)
    c = await t.new("recipe", name="0C", serves=1)
    await t.new("part", recipe=a, ingredient=f, grams=100)
    await t.new("part", recipe=b, ingredient=f, grams=101)
    await t.new("part", recipe=c, ingredient=f, grams=1)
    eq([x["name"] for x in await t.run("recipe_possible")], ["0C", "A"], "names")


RECIPES = Brief(
    "recipes", "heldout", "A kitchen: recipes are made of parts, and each part is some grams of an ingredient.",
    {"ingredient": ["name text required", "cents_per_100 int default 0 min 0", "stock int default 0 min 0"],
     "recipe": ["name text required", "serves int required min 1", "times_cooked int default 0 readonly"],
     "part": ["recipe ref(recipe) required", "ingredient ref(ingredient) required", "grams int required min 1"]},
    [Op("recipe_cost", "helper", "recipe", "one",
        "Returns what the recipe costs in cents: for each part, grams times the ingredient's cents_per_100 divided by 100. "
        "Add these up first and then round the sum up to a whole number.",
        """
async def recipe_cost(db, recipe):
    total = 0
    for p in await db.find("parts", recipe=recipe["id"]):
        total += p["grams"] * (await db.get("ingredients", p["ingredient"]))["cents_per_100"]
    return -(-total // 100)
""", [E({}, ("ingredient", {"cents_per_100": 10}), ("part", {"grams": 105}), returns={"value": 11}),
      E({}, returns={"value": 0})], t_cost),
     Op("scaled", "query", "recipe", "one",
        "Returns {people, parts} for cooking the recipe for that many people. Parts is a list of {name, grams}, sorted by "
        "name, with the ingredient's name and its grams times people divided by serves, rounded up.",
        """
async def recipe_scaled(db, recipe, people):
    parts = []
    for p in await db.find("parts", recipe=recipe["id"]):
        i = await db.get("ingredients", p["ingredient"])
        parts.append({"name": i["name"], "grams": -(-p["grams"] * people // recipe["serves"])})
    return {"people": people, "parts": sorted(parts, key=lambda x: x["name"])}
""", [E({"serves": 2}, ("part", {"grams": 10}), input={"people": 3}, returns={"people": 3})], t_scale,
        inputs=["people int required min 1"]),
     Op("cook", "action", "recipe", "one",
        "Cooks the recipe once. If it has no parts answer 400. If any ingredient has less stock than the grams needed "
        "answer 409 and change nothing. Take the grams out of each ingredient's stock, add 1 to times_cooked, and return "
        "the recipe.",
        """
async def recipe_cook(db, recipe):
    parts = await db.find("parts", recipe=recipe["id"])
    if not parts:
        raise Fail(400, "no parts")
    for p in parts:
        i = await db.get("ingredients", p["ingredient"])
        if i["stock"] < p["grams"]:
            raise Fail(409, "not enough")
        await db.update("ingredients", i["id"], stock=i["stock"] - p["grams"])
    return await db.update("recipes", recipe["id"], times_cooked=recipe["times_cooked"] + 1)
""", [E({"times_cooked": 1}, ("ingredient", {"stock": 5}), ("part", {"grams": 5}), returns={"times_cooked": 2}),
      E({}, ("ingredient", {"stock": 5}), ("part", {"grams": 6}), status=409), E({}, status=400)], t_cook),
     Op("possible", "query", "recipe", "all",
        "Returns the recipes that have at least one part and whose ingredients are all in stock in the grams needed, sorted "
        "by name.",
        """
async def recipe_possible(db):
    out = []
    for r in await db.find("recipes"):
        parts = await db.find("parts", recipe=r["id"])
        ok = [(await db.get("ingredients", p["ingredient"]))["stock"] >= p["grams"] for p in parts]
        if ok and all(ok):
            out.append(r)
    return sorted(out, key=lambda r: r["name"])
""", [E({"name": "x"})], t_can)])


# --- league ------------------------------------------------------------------------------

async def t_result(t: T):
    a, b = await t.new("team"), await t.new("team")
    g = await t.new("game", home=a, away=b)
    eq(await t.run("game_result", g, home_goals=2, away_goals=1), {"played": True, "home_goals": 2, "away_goals": 1}, "game")
    eq([x["points"] for x in await t.rows("team")], [3, 0], "a win")
    await t.run("game_result", g, status=409, home_goals=2, away_goals=1)
    g2 = await t.new("game", home=a, away=b)
    await t.run("game_result", g2, home_goals=1, away_goals=1)
    eq([x["points"] for x in await t.rows("team")], [4, 1], "a draw")
    g3 = await t.new("game", home=a, away=b)
    await t.run("game_result", g3, home_goals=0, away_goals=1)
    eq([x["points"] for x in await t.rows("team")], [4, 4], "an away win")


async def t_table(t: T):
    a, b, c = await t.new("team", name="A", points=3), await t.new("team", name="B", points=3), await t.new("team", name="C", points=6)
    await t.new("game", home=a, away=b, played=True, home_goals=1, away_goals=4)
    await t.new("game", home=c, away=a, played=False, home_goals=None, away_goals=None)
    eq(await t.run("team_standings"), [{"name": "C", "points": 6, "goal_difference": 0, "games": 0},
                                       {"name": "B", "points": 3, "goal_difference": 3, "games": 1},
                                       {"name": "A", "points": 3, "goal_difference": -3, "games": 1}], "standings")


async def t_schedule(t: T):
    a, b, c = [await t.new("team") for _ in range(3)]
    eq(await t.run("team_schedule", a, opponent=b, day="2026-05-01"), {"home": a, "away": b, "played": False}, "game")
    await t.run("team_schedule", a, status=409, opponent=c, day="2026-05-01")
    await t.run("team_schedule", c, status=409, opponent=b, day="2026-05-01")
    await t.run("team_schedule", a, status=400, opponent=a, day="2026-05-02")
    await t.run("team_schedule", a, status=404, opponent=77, day="2026-05-02")
    await t.run("team_schedule", c, opponent=b, day="2026-05-02")


LEAGUE = Brief(
    "league", "heldout", "A local football league: teams play games against each other.",
    {"team": ["name text required", "points int default 0 readonly"],
     "game": ["home ref(team) required", "away ref(team) required", "day date", "played bool default false readonly",
              "home_goals int readonly", "away_goals int readonly"]},
    [Op("schedule", "action", "team", "one",
        "Plans a home game for this team. If opponent is this same team answer 400. If the opponent does not exist answer "
        "404. If either team already has a game on that day, at home or away, answer 409. Create the game with this team "
        "as home and the opponent as away, and return it.",
        """
async def team_schedule(db, team, opponent, day):
    if opponent == team["id"]:
        raise Fail(400, "same team")
    if await db.get("teams", opponent) is None:
        raise Fail(404, "no such team")
    busy = {x for g in await db.find("games", day=day) for x in (g["home"], g["away"])}
    if busy & {team["id"], opponent}:
        raise Fail(409, "already playing that day")
    return await db.insert("games", home=team["id"], away=opponent, day=day)
""", [E({}, ("team", {}), input={"opponent": 2, "day": "2026-01-01"}, returns={"home": 1, "away": 2}),
      E({}, ("team", {}), ("team", {}), ("game", {"home": 3, "away": 1, "day": "2026-01-01"}),
        input={"opponent": 2, "day": "2026-01-01"}, status=409),
      E({}, input={"opponent": 1, "day": "2026-01-01"}, status=400),
      E({}, input={"opponent": 9, "day": "2026-01-01"}, status=404)], t_schedule,
        inputs=["opponent int required", "day date required"]),
     Op("result", "action", "game", "one",
        "Stores the final score. If the game was already played answer 409. Store home_goals and away_goals and set played "
        "to true. The winner's points go up by 3; in a draw both teams' points go up by 1. Return the game.",
        """
async def game_result(db, game, home_goals, away_goals):
    if game["played"]:
        raise Fail(409, "already played")
    home, away = await db.get("teams", game["home"]), await db.get("teams", game["away"])
    if home_goals == away_goals:
        await db.update("teams", home["id"], points=home["points"] + 1)
        await db.update("teams", away["id"], points=away["points"] + 1)
    else:
        winner = home if home_goals > away_goals else away
        await db.update("teams", winner["id"], points=winner["points"] + 3)
    return await db.update("games", game["id"], home_goals=home_goals, away_goals=away_goals, played=True)
""", [E({"home": 1, "away": 2}, ("team", {}), ("team", {}), input={"home_goals": 1, "away_goals": 0},
        returns={"played": True, "home_goals": 1}),
      E({"home": 1, "away": 2, "played": True}, ("team", {}), ("team", {}), input={"home_goals": 1, "away_goals": 0}, status=409)],
        t_result, inputs=["home_goals int required min 0", "away_goals int required min 0"]),
     Op("standings", "query", "team", "all",
        "Returns one entry {name, points, goal_difference, games} per team. Only played games count: games is how many the "
        "team played and goal_difference is the goals it scored minus the goals scored against it. Sort by points, then by "
        "goal_difference, both highest first.",
        """
async def team_standings(db):
    out = []
    games = await db.find("games", played=True)
    for t in await db.find("teams"):
        diffs = [g["home_goals"] - g["away_goals"] for g in games if g["home"] == t["id"]]
        diffs += [g["away_goals"] - g["home_goals"] for g in games if g["away"] == t["id"]]
        out.append({"name": t["name"], "points": t["points"], "goal_difference": sum(diffs), "games": len(diffs)})
    return sorted(out, key=lambda x: (-x["points"], -x["goal_difference"]))
""", [E({"name": "x"})], t_table)])


# --- subscriptions --------------------------------------------------------------------------

async def t_prorate(t: T):
    p, q = await t.new("tier", monthly=3000), await t.new("tier", monthly=6000)
    c = await t.new("customer")
    s = await t.new("subscription", customer=c, tier=p, status="active", paid_until="2026-04-30")
    eq(await t.run("subscription_change_tier", s, tier=q, day="2026-04-20"), {"tier": q, "due_now": 1000}, "upgrade")
    eq((await t.row("subscription", s))["tier"], q, "stored tier")
    eq(await t.run("subscription_change_tier", s, tier=p, day="2026-04-20"), {"tier": p, "due_now": 0}, "downgrade")
    await t.run("subscription_change_tier", s, status=400, tier=p, day="2026-04-20")
    await t.run("subscription_change_tier", s, status=404, tier=99, day="2026-04-20")
    x = await t.new("subscription", customer=c, tier=p, status="cancelled", paid_until="2026-04-30")
    await t.run("subscription_change_tier", x, status=409, tier=q, day="2026-04-20")


async def t_renew(t: T):
    p = await t.new("tier", monthly=100)
    c = await t.new("customer", credit=130)
    s = await t.new("subscription", customer=c, tier=p, status="active", paid_until="2026-04-30")
    eq(await t.run("subscription_renew", s), {"paid_until": "2026-05-30", "status": "active"}, "renewed")
    eq((await t.row("customer", c))["credit"], 30, "credit")
    await t.run("subscription_renew", s, status=402)
    eq((await t.row("subscription", s))["paid_until"], "2026-05-30", "unchanged")
    x = await t.new("subscription", customer=c, tier=p, status="cancelled", paid_until="2026-04-30")
    await t.run("subscription_renew", x, status=409)


async def t_revenue(t: T):
    a, b = await t.new("tier", name="Basic", monthly=100), await t.new("tier", name="Pro", monthly=250)
    await t.new("tier", name="Unused", monthly=9)
    c = await t.new("customer")
    for tier, st in ((a, "active"), (a, "active"), (b, "active"), (b, "cancelled")):
        await t.new("subscription", customer=c, tier=tier, status=st, paid_until="2026-04-30")
    eq(await t.run("tier_revenue"), {"total": 450, "tiers": {"Basic": 200, "Pro": 250, "Unused": 0}}, "revenue")


SUBSCRIPTIONS = Brief(
    "subscriptions", "heldout", "Monthly subscriptions. Money is in cents and customers pay from their credit.",
    {"tier": ["name text required", "monthly int required min 0"],
     "customer": ["name text required", "credit int default 0 min 0"],
     "subscription": ["customer ref(customer) required", "tier ref(tier) required",
                      "status enum(active,cancelled) default active readonly", "paid_until date required"]},
    [Op("change_tier", "action", "subscription", "one",
        "Moves the subscription to another tier. If it is not active answer 409. If the new tier does not exist answer 404. "
        "If it is already on that tier answer 400. Due_now is the new monthly price minus the old one, divided by 30, times "
        "the number of days from day until paid_until, rounded down, and never below 0. Store the new tier and return "
        "{tier, due_now} with the new tier's id.",
        """
async def subscription_change_tier(db, subscription, tier, day):
    if subscription["status"] != "active":
        raise Fail(409, "not active")
    new = await db.get("tiers", tier)
    if new is None:
        raise Fail(404, "no such tier")
    if tier == subscription["tier"]:
        raise Fail(400, "already on that tier")
    old = await db.get("tiers", subscription["tier"])
    due = (new["monthly"] - old["monthly"]) * (subscription["paid_until"] - day).days // 30
    await db.update("subscriptions", subscription["id"], tier=tier)
    return {"tier": tier, "due_now": max(0, due)}
""", [E({"tier": 1, "paid_until": "2026-01-16"}, ("tier", {"monthly": 300}), ("tier", {"monthly": 600}),
        input={"tier": 2, "day": "2026-01-01"}, returns={"tier": 2, "due_now": 150}, after={"tier": 2}),
      E({"tier": 1}, ("tier", {}), input={"tier": 1, "day": "2026-01-01"}, status=400),
      E({"tier": 1, "status": "cancelled"}, ("tier", {}), ("tier", {}), input={"tier": 2, "day": "2026-01-01"}, status=409),
      E({"tier": 1}, ("tier", {}), input={"tier": 8, "day": "2026-01-01"}, status=404)], t_prorate,
        inputs=["tier int required", "day date required"]),
     Op("renew", "action", "subscription", "one",
        "Pays for the next period. If the subscription is not active answer 409. If the customer's credit is less than the "
        "tier's monthly price answer 402. Take the price from the customer's credit, move paid_until 30 days later, and "
        "return the subscription.",
        """
async def subscription_renew(db, subscription):
    if subscription["status"] != "active":
        raise Fail(409, "not active")
    tier = await db.get("tiers", subscription["tier"])
    customer = await db.get("customers", subscription["customer"])
    if customer["credit"] < tier["monthly"]:
        raise Fail(402, "not enough credit")
    await db.update("customers", customer["id"], credit=customer["credit"] - tier["monthly"])
    return await db.update("subscriptions", subscription["id"], paid_until=subscription["paid_until"] + timedelta(days=30))
""", [E({"paid_until": "2026-01-01"}, ("tier", {"monthly": 5}), ("customer", {"credit": 5}), returns={"paid_until": "2026-01-31"}),
      E({"paid_until": "2026-01-01"}, ("tier", {"monthly": 6}), ("customer", {"credit": 5}), status=402),
      E({"status": "cancelled"}, status=409)], t_renew),
     Op("revenue", "query", "tier", "all",
        "Returns {total, tiers}: tiers is an object that maps each tier's name to its monthly price times its number of "
        "active subscriptions, and total is the sum over all tiers.",
        """
async def tier_revenue(db):
    tiers = {}
    for t in await db.find("tiers"):
        tiers[t["name"]] = t["monthly"] * len(await db.find("subscriptions", tier=t["id"], status="active"))
    return {"total": sum(tiers.values()), "tiers": tiers}
""", [E({"name": "x", "monthly": 5}, returns={"total": 0})], t_revenue)])


HELDOUT = [LIBRARY, PAYROLL, AUCTIONS, RECIPES, LEAGUE, SUBSCRIPTIONS]
