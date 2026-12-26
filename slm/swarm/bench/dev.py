"""Development briefs. Used freely while building the swarm."""

from slm.swarm.bench.core import Brief, E, Miss, Op, T, eq


# --- shop --------------------------------------------------------------------

async def t_order_total(t: T):
    p, q = await t.new("product", price=10, stock=5), await t.new("product", price=3, stock=5)
    o = await t.new("order")
    eq(await t.run("order_total", o), 0, "empty order")
    await t.new("order_item", order=o, product=p, qty=2)
    await t.new("order_item", order=o, product=q, qty=3)
    eq(await t.run("order_total", o), 29, "total")
    big = await t.new("order")
    await t.new("order_item", order=big, product=p, qty=10)
    await t.new("order_item", order=big, product=q, qty=10)
    eq(await t.run("order_total", big), 117, "discounted total")
    edge = await t.new("order")
    await t.new("order_item", order=edge, product=p, qty=10)
    eq(await t.run("order_total", edge), 90, "a total of exactly 100 is discounted")


async def t_order_pay(t: T):
    p, q = await t.new("product", price=10, stock=5), await t.new("product", price=1, stock=1)
    o = await t.new("order")
    await t.run("order_pay", o, status=400)
    await t.new("order_item", order=o, product=p, qty=5)
    out = await t.run("order_pay", o)
    eq(out, {"id": o, "status": "paid", "total": 50}, "answer")
    eq(await t.row("order", o), {"status": "paid", "total": 50}, "order")
    eq((await t.row("product", p))["stock"], 0, "stock")
    await t.run("order_pay", o, status=409)
    o2 = await t.new("order")
    r = await t.new("product", price=1, stock=9)
    await t.new("order_item", order=o2, product=r, qty=2)
    await t.new("order_item", order=o2, product=q, qty=2)
    await t.run("order_pay", o2, status=409)
    eq((await t.row("product", r))["stock"], 9, "stock after a refused payment")
    eq((await t.row("order", o2))["status"], "draft", "status after a refused payment")
    await t.run("order_pay", o2, status=404, who=t.other)


async def t_order_cancel(t: T):
    p = await t.new("product", price=10, stock=1)
    o = await t.new("order", status="paid", total=20)
    await t.new("order_item", order=o, product=p, qty=2)
    eq(await t.run("order_cancel", o), {"status": "cancelled"}, "answer")
    eq((await t.row("product", p))["stock"], 3, "stock")
    await t.run("order_cancel", o, status=409)
    d = await t.new("order", status="draft")
    await t.new("order_item", order=d, product=p, qty=2)
    await t.run("order_cancel", d)
    eq((await t.row("product", p))["stock"], 3, "cancelling a draft leaves stock alone")


async def t_product_low(t: T):
    a = await t.new("product", name="a", stock=2)
    b = await t.new("product", name="b", stock=0)
    await t.new("product", name="c", stock=3)
    await t.new("product", _owner=t.other[1], name="z", stock=0)
    eq([x["id"] for x in await t.run("product_low_stock", below=3)], [b, a], "ids")
    eq(await t.run("product_low_stock", below=0), [], "none")


SHOP = Brief(
    "shop", "dev", "A small online shop: products, orders and the items on each order.",
    {"product": ["name text required", "price int required min 0", "stock int default 0 min 0"],
     "order": ["status enum(draft,paid,cancelled) default draft readonly", "total int default 0 readonly"],
     "order_item": ["order ref(order) required", "product ref(product) required", "qty int required min 1"]},
    [Op("order_total", "helper", "order", "one",
        "Add up price times qty over the order's items. When the sum is 100 or more, take 10 percent off and round down "
        "to a whole number. Return the number.",
        """
async def order_total(db, order):
    total = 0
    for item in await db.find("order_items", order=order["id"]):
        product = await db.get("products", item["product"])
        total += product["price"] * item["qty"]
    return total * 9 // 10 if total >= 100 else total
""", [E({}, ("product", {"price": 10}), ("order_item", {"qty": 3}), returns={"value": 30}),
      E({}, ("product", {"price": 101}), ("order_item", {"qty": 1}), returns={"value": 90})], t_order_total),
     Op("pay", "action", "order", "one",
        "Pays a draft order. If the order is not draft answer 409. If it has no items answer 400. If any product has "
        "less stock than the item's qty answer 409 and change nothing. Otherwise take each qty out of the product's "
        "stock, set the order's total with order_total, set status to paid, and return the order.",
        """
async def order_pay(db, order):
    if order["status"] != "draft":
        raise Fail(409, "order is not a draft")
    items = await db.find("order_items", order=order["id"])
    if not items:
        raise Fail(400, "order has no items")
    for item in items:
        product = await db.get("products", item["product"])
        if product["stock"] < item["qty"]:
            raise Fail(409, "not enough stock")
        await db.update("products", product["id"], stock=product["stock"] - item["qty"])
    return await db.update("orders", order["id"], status="paid", total=await order_total(db, order))
""", [E({"status": "draft"}, ("product", {"price": 5, "stock": 4}), ("order_item", {"qty": 3}),
        returns={"status": "paid", "total": 15}, after={"status": "paid", "total": 15}),
      E({"status": "paid"}, ("product", {"stock": 4}), ("order_item", {"qty": 1}), status=409),
      E({"status": "draft"}, status=400),
      E({"status": "draft"}, ("product", {"stock": 1}), ("order_item", {"qty": 2}), status=409,
        after={"status": "draft"})], t_order_pay, uses=["order_total"]),
     Op("cancel", "action", "order", "one",
        "Cancels an order. If it is already cancelled answer 409. If it was paid, put each item's qty back into the "
        "product's stock. Set status to cancelled and return the order.",
        """
async def order_cancel(db, order):
    if order["status"] == "cancelled":
        raise Fail(409, "already cancelled")
    if order["status"] == "paid":
        for item in await db.find("order_items", order=order["id"]):
            product = await db.get("products", item["product"])
            await db.update("products", product["id"], stock=product["stock"] + item["qty"])
    return await db.update("orders", order["id"], status="cancelled")
""", [E({"status": "draft"}, returns={"status": "cancelled"}, after={"status": "cancelled"}),
      E({"status": "cancelled"}, status=409)], t_order_cancel),
     Op("low_stock", "query", "product", "all",
        "Returns the products whose stock is less than below, lowest stock first.",
        """
async def product_low_stock(db, below):
    rows = [p for p in await db.find("products") if p["stock"] < below]
    return sorted(rows, key=lambda p: p["stock"])
""", [E(input={"below": 5})], t_product_low, inputs=["below int required"])])


# --- bookings ----------------------------------------------------------------

async def t_free(t: T):
    r, r2 = await t.new("room"), await t.new("room")
    await t.new("booking", room=r, guests=1, start_day="2026-03-10", end_day="2026-03-12")
    await t.new("booking", room=r, guests=1, start_day="2026-04-10", end_day="2026-04-12", cancelled=True)
    for a, b, want in (("2026-03-08", "2026-03-10", True), ("2026-03-12", "2026-03-14", True),
                       ("2026-03-11", "2026-03-13", False), ("2026-03-09", "2026-03-20", False),
                       ("2026-03-10", "2026-03-11", False), ("2026-04-10", "2026-04-12", True)):
        eq(await t.run("room_free", r, start_day=a, end_day=b), want, f"{a} to {b}")
    eq(await t.run("room_free", r2, start_day="2026-03-10", end_day="2026-03-12"), True, "other room")


async def t_book(t: T):
    r = await t.new("room", nightly=80, capacity=2)
    out = await t.run("room_book", r, start_day="2026-03-10", end_day="2026-03-13", guests=2)
    eq(out, {"room": r, "price": 240, "guests": 2, "start_day": "2026-03-10", "cancelled": False}, "booking")
    await t.run("room_book", r, status=409, start_day="2026-03-12", end_day="2026-03-14", guests=1)
    await t.run("room_book", r, status=400, start_day="2026-03-20", end_day="2026-03-20", guests=1)
    await t.run("room_book", r, status=400, start_day="2026-03-20", end_day="2026-03-22", guests=3)
    await t.run("room_book", r, start_day="2026-03-13", end_day="2026-03-14", guests=1)
    eq(len(await t.rows("booking")), 2, "bookings stored")


async def t_bcancel(t: T):
    r = await t.new("room")
    b = await t.new("booking", room=r, guests=1, price=100, start_day="2999-01-01", end_day="2999-01-03")
    eq(await t.run("booking_cancel", b), {"cancelled": True, "refund": 100}, "future booking")
    await t.run("booking_cancel", b, status=409)
    old = await t.new("booking", room=r, guests=1, price=100, start_day="2020-01-01", end_day="2020-01-03")
    eq(await t.run("booking_cancel", old), {"cancelled": True, "refund": 0}, "past booking")
    eq((await t.row("booking", old))["refund"], 0, "stored refund")


async def t_occupancy(t: T):
    a, b = await t.new("room", name="A"), await t.new("room", name="B")
    await t.new("booking", room=a, guests=1, start_day="2026-03-10", end_day="2026-03-12", price=5)
    await t.new("booking", room=a, guests=1, start_day="2026-03-20", end_day="2026-03-23", price=7)
    await t.new("booking", room=a, guests=1, start_day="2026-05-20", end_day="2026-05-23", price=9, cancelled=True)
    eq(await t.run("room_stats", a), {"nights": 5, "income": 12}, "A")
    eq(await t.run("room_stats", b), {"nights": 0, "income": 0}, "B")


BOOKINGS = Brief(
    "bookings", "dev", "A guest house that rents rooms by the night. A booking's end_day is the day the guest leaves.",
    {"room": ["name text required", "nightly int required min 0", "capacity int required min 1"],
     "booking": ["room ref(room) required", "guests int required min 1", "start_day date required",
                 "end_day date required", "price int default 0 readonly", "refund int default 0 readonly",
                 "cancelled bool default false readonly"]},
    [Op("room_free", "helper", "room", "one",
        "Returns true when no booking of the room that isn't cancelled overlaps the stay from start_day to end_day, and "
        "false otherwise. A stay may start on the day another one ends.",
        """
async def room_free(db, room, start_day, end_day):
    for b in await db.find("bookings", room=room["id"], cancelled=False):
        if b["start_day"] < end_day and start_day < b["end_day"]:
            return False
    return True
""", [E({}, ("booking", {"start_day": "2026-01-05", "end_day": "2026-01-08"}),
        input={"start_day": "2026-01-08", "end_day": "2026-01-09"}, returns={"value": True}),
      E({}, ("booking", {"start_day": "2026-01-05", "end_day": "2026-01-08"}),
        input={"start_day": "2026-01-06", "end_day": "2026-01-07"}, returns={"value": False})],
        t_free, inputs=["start_day date required", "end_day date required"]),
     Op("book", "action", "room", "one",
        "Books the room. If end_day is not after start_day answer 400. If guests is more than the room's capacity answer "
        "400. If room_free says the room is taken answer 409. Create a booking with price = nights times nightly and "
        "return it.",
        """
async def room_book(db, room, start_day, end_day, guests):
    if end_day <= start_day:
        raise Fail(400, "end_day must be after start_day")
    if guests > room["capacity"]:
        raise Fail(400, "too many guests")
    if not await room_free(db, room, start_day, end_day):
        raise Fail(409, "room is taken")
    price = (end_day - start_day).days * room["nightly"]
    return await db.insert("bookings", room=room["id"], guests=guests, start_day=start_day, end_day=end_day, price=price)
""", [E({"nightly": 50, "capacity": 2}, input={"start_day": "2026-01-05", "end_day": "2026-01-07", "guests": 2},
        returns={"price": 100, "guests": 2}),
      E({"capacity": 1}, input={"start_day": "2026-01-05", "end_day": "2026-01-07", "guests": 2}, status=400),
      E({"capacity": 3}, input={"start_day": "2026-01-07", "end_day": "2026-01-05", "guests": 2}, status=400),
      E({"capacity": 3}, ("booking", {"start_day": "2026-01-05", "end_day": "2026-01-08"}),
        input={"start_day": "2026-01-06", "end_day": "2026-01-07", "guests": 2}, status=409)],
        t_book, inputs=["start_day date required", "end_day date required", "guests int required min 1"], uses=["room_free"]),
     Op("cancel", "action", "booking", "one",
        "Cancels a booking. If it is already cancelled answer 409. Set cancelled to true. The refund is the full price "
        "when start_day is after today, otherwise 0. Return the booking.",
        """
async def booking_cancel(db, booking):
    if booking["cancelled"]:
        raise Fail(409, "already cancelled")
    refund = booking["price"] if booking["start_day"] > today() else 0
    return await db.update("bookings", booking["id"], cancelled=True, refund=refund)
""", [E({"price": 80, "start_day": "2990-01-01", "end_day": "2990-01-02"}, returns={"cancelled": True, "refund": 80}),
      E({"cancelled": True}, status=409)], t_bcancel),
     Op("stats", "query", "room", "one",
        "Returns {nights, income} for the room: the total nights and the total price of its bookings that aren't cancelled.",
        """
async def room_stats(db, room):
    rows = await db.find("bookings", room=room["id"], cancelled=False)
    return {"nights": sum((b["end_day"] - b["start_day"]).days for b in rows), "income": sum(b["price"] for b in rows)}
""", [E({}, ("booking", {"start_day": "2026-01-05", "end_day": "2026-01-08", "price": 30}),
        returns={"nights": 3, "income": 30})], t_occupancy)])


# --- helpdesk ----------------------------------------------------------------

async def t_assign(t: T):
    a, off = await t.new("agent", max_open=2), await t.new("agent", active=False)
    x, y, z = [await t.new("ticket") for _ in range(3)]
    eq(await t.run("ticket_assign", x, agent=a), {"agent": a, "status": "open"}, "answer")
    await t.run("ticket_assign", y, agent=a)
    await t.run("ticket_assign", z, status=409, agent=a)
    await t.run("ticket_assign", z, status=400, agent=off)
    await t.run("ticket_assign", z, status=404, agent=999)
    done = await t.new("ticket", status="closed")
    await t.run("ticket_assign", done, status=409, agent=a)
    eq((await t.row("ticket", z))["agent"], None, "refused ticket")


async def t_close(t: T):
    a = await t.new("agent")
    x = await t.new("ticket", status="open", agent=a)
    await t.run("ticket_close", x, status=422)
    eq(await t.run("ticket_close", x, resolution="fixed it"), {"status": "closed", "resolution": "fixed it"}, "answer")
    await t.run("ticket_close", x, status=409, resolution="again")
    n = await t.new("ticket", status="new")
    await t.run("ticket_close", n, status=409, resolution="early")


async def t_reopen(t: T):
    x = await t.new("ticket", status="closed", resolution="done", reopened=0)
    eq(await t.run("ticket_reopen", x), {"status": "open", "resolution": None, "reopened": 1}, "first")
    await t.run("ticket_reopen", x, status=409)
    y = await t.new("ticket", status="closed", reopened=2)
    await t.run("ticket_reopen", y, status=409)


async def t_load(t: T):
    a, b = await t.new("agent", name="Ann"), await t.new("agent", name="Bob")
    await t.new("agent", name="Off", active=False)
    for _ in range(2):
        await t.new("ticket", status="open", agent=b)
    await t.new("ticket", status="closed", agent=a)
    out = await t.run("agent_workload")
    eq(out, [{"agent": b, "name": "Bob", "open": 2}, {"agent": a, "name": "Ann", "open": 0}], "workload")


HELPDESK = Brief(
    "helpdesk", "dev", "A support desk: agents work on tickets.",
    {"agent": ["name text required", "active bool default true", "max_open int default 3 min 1"],
     "ticket": ["title text required", "status enum(new,open,closed) default new readonly", "agent ref(agent) readonly",
                "resolution text readonly", "reopened int default 0 readonly"]},
    [Op("assign", "action", "ticket", "one",
        "Gives the ticket to an agent. If the ticket is closed answer 409. If the agent does not exist answer 404. If the "
        "agent is not active answer 400. If the agent already has max_open tickets with status open answer 409. Set the "
        "ticket's agent, set status to open, and return the ticket.",
        """
async def ticket_assign(db, ticket, agent):
    if ticket["status"] == "closed":
        raise Fail(409, "ticket is closed")
    person = await db.get("agents", agent)
    if person is None:
        raise Fail(404, "no such agent")
    if not person["active"]:
        raise Fail(400, "agent is not active")
    if len(await db.find("tickets", agent=agent, status="open")) >= person["max_open"]:
        raise Fail(409, "agent is full")
    return await db.update("tickets", ticket["id"], agent=agent, status="open")
""", [E({"status": "new", "agent": None}, ("agent", {"active": True, "max_open": 1}), input={"agent": 1},
        returns={"agent": 1, "status": "open"}),
      E({"status": "new", "agent": None}, ("agent", {"active": False}), input={"agent": 1}, status=400),
      E({"status": "new", "agent": None}, ("agent", {"active": True, "max_open": 1}), ("ticket", {"status": "open", "agent": 1}),
        input={"agent": 1}, status=409),
      E({"status": "new"}, input={"agent": 50}, status=404)], t_assign, inputs=["agent int required"]),
     Op("close", "action", "ticket", "one",
        "Closes an open ticket: only status open can be closed, anything else is 409. Store the resolution, set status "
        "to closed, and return the ticket.",
        """
async def ticket_close(db, ticket, resolution):
    if ticket["status"] != "open":
        raise Fail(409, "ticket is not open")
    return await db.update("tickets", ticket["id"], status="closed", resolution=resolution)
""", [E({"status": "open"}, input={"resolution": "ok"}, returns={"status": "closed", "resolution": "ok"}),
      E({"status": "new"}, input={"resolution": "ok"}, status=409)], t_close, inputs=["resolution text required"]),
     Op("reopen", "action", "ticket", "one",
        "Reopens a closed ticket. If it is not closed answer 409. If it has already been reopened 2 times answer 409. Set "
        "status to open, clear the resolution, add 1 to reopened, and return the ticket.",
        """
async def ticket_reopen(db, ticket):
    if ticket["status"] != "closed" or ticket["reopened"] >= 2:
        raise Fail(409, "can't reopen")
    return await db.update("tickets", ticket["id"], status="open", resolution=None, reopened=ticket["reopened"] + 1)
""", [E({"status": "closed", "resolution": "x"}, returns={"status": "open", "reopened": 1, "resolution": None}),
      E({"status": "closed", "reopened": 2}, status=409), E({"status": "open"}, status=409)], t_reopen),
     Op("workload", "query", "agent", "all",
        "Returns one entry {agent, name, open} per active agent, where agent is the agent's id and open is how many "
        "tickets with status open they have. Sort by open, highest first, then by name.",
        """
async def agent_workload(db):
    out = []
    for a in await db.find("agents", active=True):
        out.append({"agent": a["id"], "name": a["name"], "open": len(await db.find("tickets", agent=a["id"], status="open"))})
    return sorted(out, key=lambda x: (-x["open"], x["name"]))
""", [E({"name": "Zed"})], t_load)])


# --- wallet --------------------------------------------------------------------

async def t_deposit(t: T):
    a = await t.new("account", balance=5)
    eq(await t.run("account_deposit", a, amount=10), {"balance": 15}, "answer")
    eq([(x["amount"], x["kind"]) for x in await t.rows("entry")], [(10, "deposit")], "entries")
    await t.run("account_deposit", a, status=422, amount=0)
    f = await t.new("account", frozen=True)
    await t.run("account_deposit", f, status=409, amount=1)


async def t_transfer(t: T):
    a, b, f = await t.new("account", balance=100), await t.new("account"), await t.new("account", frozen=True)
    eq(await t.run("account_transfer", a, to=b, amount=30), {"id": a, "balance": 70}, "answer")
    eq((await t.row("account", b))["balance"], 30, "receiver")
    eq(sorted((x["account"], x["amount"], x["kind"]) for x in await t.rows("entry")),
       [(a, -30, "transfer"), (b, 30, "transfer")], "entries")
    await t.run("account_transfer", a, status=409, to=b, amount=71)
    await t.run("account_transfer", a, status=400, to=a, amount=1)
    await t.run("account_transfer", a, status=404, to=999, amount=1)
    await t.run("account_transfer", a, status=409, to=f, amount=1)
    await t.run("account_transfer", f, status=409, to=a, amount=1)
    theirs = await t.new("account", _owner=t.other[1])
    await t.run("account_transfer", a, status=404, to=theirs, amount=1)
    eq((await t.row("account", a))["balance"], 70, "sender after refusals")


async def t_statement(t: T):
    a, b = await t.new("account", balance=20), await t.new("account")
    for amount in (50, -20, -10):
        await t.new("entry", account=a, amount=amount, kind="transfer")
    await t.new("entry", account=b, amount=99, kind="deposit")
    eq(await t.run("account_statement", a), {"money_in": 50, "money_out": 30, "count": 3, "balance": 20}, "statement")
    eq(await t.run("account_statement", b), {"money_in": 99, "money_out": 0, "count": 1}, "other")


WALLET = Brief(
    "wallet", "dev", "A pocket-money app. Amounts are whole cents and every change of balance is written down as an entry.",
    {"account": ["name text required", "balance int default 0 min 0 readonly", "frozen bool default false"],
     "entry": ["account ref(account) required", "amount int required", "kind enum(deposit,transfer) required"]},
    [Op("deposit", "action", "account", "one",
        "Adds amount to the balance. A frozen account answers 409. Also create an entry with the amount and kind deposit. "
        "Return the account.",
        """
async def account_deposit(db, account, amount):
    if account["frozen"]:
        raise Fail(409, "account is frozen")
    await db.insert("entries", account=account["id"], amount=amount, kind="deposit")
    return await db.update("accounts", account["id"], balance=account["balance"] + amount)
""", [E({"balance": 1}, input={"amount": 4}, returns={"balance": 5}, after={"balance": 5}),
      E({"frozen": True}, input={"amount": 4}, status=409)], t_deposit, inputs=["amount int required min 1"]),
     Op("transfer", "action", "account", "one",
        "Moves amount from this account to the account with id to. If to is this same account answer 400. If to does not "
        "exist answer 404. If either account is frozen answer 409. If the balance is less than amount answer 409. Lower "
        "this balance, raise the other, and create one entry of kind transfer for each account: minus amount for this "
        "one, plus amount for the other. Return this account.",
        """
async def account_transfer(db, account, to, amount):
    if to == account["id"]:
        raise Fail(400, "same account")
    other = await db.get("accounts", to)
    if other is None:
        raise Fail(404, "no such account")
    if account["frozen"] or other["frozen"]:
        raise Fail(409, "account is frozen")
    if account["balance"] < amount:
        raise Fail(409, "not enough money")
    await db.update("accounts", other["id"], balance=other["balance"] + amount)
    await db.insert("entries", account=account["id"], amount=-amount, kind="transfer")
    await db.insert("entries", account=other["id"], amount=amount, kind="transfer")
    return await db.update("accounts", account["id"], balance=account["balance"] - amount)
""", [E({"balance": 10}, ("account", {"balance": 1}), input={"to": 2, "amount": 4}, returns={"balance": 6}, after={"balance": 6}),
      E({"balance": 3}, ("account", {}), input={"to": 2, "amount": 4}, status=409),
      E({"balance": 10}, input={"to": 1, "amount": 4}, status=400),
      E({"balance": 10}, input={"to": 7, "amount": 4}, status=404),
      E({"balance": 10}, ("account", {"frozen": True}), input={"to": 2, "amount": 4}, status=409)],
        t_transfer, inputs=["to int required", "amount int required min 1"]),
     Op("statement", "query", "account", "one",
        "Returns {money_in, money_out, count, balance}: money_in is the sum of the account's positive entries, money_out "
        "is the sum of its negative entries as a positive number, count is how many entries it has, and balance is its "
        "balance.",
        """
async def account_statement(db, account):
    amounts = [e["amount"] for e in await db.find("entries", account=account["id"])]
    return {"money_in": sum(a for a in amounts if a > 0), "money_out": -sum(a for a in amounts if a < 0),
            "count": len(amounts), "balance": account["balance"]}
""", [E({"balance": 7}, ("entry", {"amount": 9, "kind": "deposit"}), ("entry", {"amount": -2, "kind": "transfer"}),
        returns={"money_in": 9, "money_out": 2, "count": 2, "balance": 7})], t_statement)])


# --- courses -------------------------------------------------------------------

async def t_enroll(t: T):
    c = await t.new("course", seats=1)
    a, b, d = [await t.new("student") for _ in range(3)]
    eq(await t.run("course_enroll", c, student=a), {"course": c, "student": a, "status": "active"}, "first")
    eq(await t.run("course_enroll", c, student=b), {"status": "waiting"}, "second")
    await t.run("course_enroll", c, status=409, student=a)
    await t.run("course_enroll", c, status=409, student=b)
    await t.run("course_enroll", c, status=404, student=999)
    shut = await t.new("course", seats=5, is_open=False)
    await t.run("course_enroll", shut, status=409, student=d)
    c2 = await t.new("course", seats=1)
    await t.new("enrollment", course=c2, student=a, status="dropped")
    eq(await t.run("course_enroll", c2, student=a), {"status": "active"}, "after dropping")


async def t_drop(t: T):
    c = await t.new("course", seats=1)
    s = [await t.new("student") for _ in range(3)]
    e = [await t.new("enrollment", course=c, student=s[0], status="active"),
         await t.new("enrollment", course=c, student=s[1], status="waiting"),
         await t.new("enrollment", course=c, student=s[2], status="waiting")]
    eq(await t.run("enrollment_drop", e[0]), {"id": e[0], "status": "dropped"}, "answer")
    eq([x["status"] for x in await t.rows("enrollment")], ["dropped", "active", "waiting"], "the oldest waiting moves up")
    await t.run("enrollment_drop", e[0], status=409)
    await t.run("enrollment_drop", e[2])
    eq([x["status"] for x in await t.rows("enrollment")], ["dropped", "active", "dropped"], "dropping a waiting one")


async def t_average(t: T):
    c = await t.new("course")
    for g, st in ((80, "active"), (91, "active"), (None, "active"), (10, "dropped")):
        await t.new("enrollment", course=c, student=await t.new("student"), status=st, grade=g)
    eq(await t.run("course_average", c), {"average": 85.5, "graded": 2}, "average")
    eq(await t.run("course_average", await t.new("course")), {"average": None, "graded": 0}, "empty")


async def t_grade(t: T):
    c = await t.new("course")
    e = await t.new("enrollment", course=c, student=await t.new("student"), status="active")
    eq(await t.run("enrollment_set_grade", e, grade=70), {"grade": 70, "passed": True}, "pass")
    eq(await t.run("enrollment_set_grade", e, grade=59), {"grade": 59, "passed": False}, "fail")
    await t.run("enrollment_set_grade", e, status=422, grade=101)
    w = await t.new("enrollment", course=c, student=await t.new("student"), status="waiting")
    await t.run("enrollment_set_grade", w, status=409, grade=70)


COURSES = Brief(
    "courses", "dev", "A training school: students enroll in courses with limited seats and a waiting list.",
    {"course": ["title text required", "seats int required min 1", "is_open bool default true"],
     "student": ["name text required"],
     "enrollment": ["course ref(course) required", "student ref(student) required",
                    "status enum(active,waiting,dropped) default active readonly", "grade int min 0 max 100 readonly",
                    "passed bool default false readonly"]},
    [Op("enroll", "action", "course", "one",
        "Enrolls a student. If the course is not open answer 409. If the student does not exist answer 404. If the "
        "student already has an active or waiting enrollment in this course answer 409. Create an enrollment with status "
        "active when fewer than seats enrollments are active, otherwise with status waiting. Return the enrollment.",
        """
async def course_enroll(db, course, student):
    if not course["is_open"]:
        raise Fail(409, "course is closed")
    if await db.get("students", student) is None:
        raise Fail(404, "no such student")
    rows = await db.find("enrollments", course=course["id"])
    if any(r["student"] == student and r["status"] != "dropped" for r in rows):
        raise Fail(409, "already enrolled")
    active = sum(r["status"] == "active" for r in rows)
    status = "active" if active < course["seats"] else "waiting"
    return await db.insert("enrollments", course=course["id"], student=student, status=status)
""", [E({"seats": 1}, ("student", {}), input={"student": 1}, returns={"status": "active", "student": 1}),
      E({"seats": 1}, ("student", {}), ("student", {}), ("enrollment", {"student": 2, "status": "active"}),
        input={"student": 1}, returns={"status": "waiting"}),
      E({"is_open": False}, ("student", {}), input={"student": 1}, status=409),
      E({"seats": 5}, ("student", {}), ("enrollment", {"student": 1, "status": "waiting"}), input={"student": 1}, status=409),
      E({"seats": 1}, input={"student": 9}, status=404)], t_enroll, inputs=["student int required"]),
     Op("drop", "action", "enrollment", "one",
        "Drops an enrollment. If it is already dropped answer 409. Set status to dropped. If it was active, the oldest "
        "waiting enrollment of the same course (lowest id) becomes active. Return the dropped enrollment.",
        """
async def enrollment_drop(db, enrollment):
    if enrollment["status"] == "dropped":
        raise Fail(409, "already dropped")
    out = await db.update("enrollments", enrollment["id"], status="dropped")
    if enrollment["status"] == "active":
        waiting = await db.find("enrollments", course=enrollment["course"], status="waiting")
        if waiting:
            await db.update("enrollments", waiting[0]["id"], status="active")
    return out
""", [E({"status": "active"}, returns={"status": "dropped"}, after={"status": "dropped"}),
      E({"status": "dropped"}, status=409)], t_drop),
     Op("average", "query", "course", "one",
        "Returns {average, graded} over the course's active enrollments that have a grade: graded is how many there are "
        "and average is their mean grade, or null when there are none.",
        """
async def course_average(db, course):
    grades = [e["grade"] for e in await db.find("enrollments", course=course["id"], status="active") if e["grade"] is not None]
    return {"average": sum(grades) / len(grades) if grades else None, "graded": len(grades)}
""", [E({}, ("enrollment", {"grade": 50, "status": "active"}), returns={"average": 50, "graded": 1}),
      E({}, returns={"average": None, "graded": 0})], t_average),
     Op("set_grade", "action", "enrollment", "one",
        "Stores the grade. If the enrollment is not active answer 409. Set passed to true when the grade is 60 or more "
        "and to false otherwise. Return the enrollment.",
        """
async def enrollment_set_grade(db, enrollment, grade):
    if enrollment["status"] != "active":
        raise Fail(409, "not active")
    return await db.update("enrollments", enrollment["id"], grade=grade, passed=grade >= 60)
""", [E({"status": "active"}, input={"grade": 60}, returns={"grade": 60, "passed": True}),
      E({"status": "dropped"}, input={"grade": 60}, status=409)], t_grade, inputs=["grade int required min 0 max 100"])])


# --- projects ------------------------------------------------------------------

async def t_progress(t: T):
    p = await t.new("project")
    eq(await t.run("project_progress", p), 0, "empty")
    for h, d in ((1, True), (2, False), (3, True)):
        await t.new("task", project=p, hours=h, done=d)
    eq(await t.run("project_progress", p), 66, "progress by hours, rounded down")


async def t_complete(t: T):
    p = await t.new("project")
    a = await t.new("task", project=p, hours=1)
    b = await t.new("task", project=p, hours=3, blocked_by=a)
    await t.run("task_complete", b, status=409)
    eq(await t.run("task_complete", a), {"task": a, "progress": 25}, "first")
    await t.run("task_complete", a, status=409)
    eq(await t.run("task_complete", b), {"task": b, "progress": 100}, "second")
    eq((await t.row("task", b))["done"], True, "stored")


async def t_archive(t: T):
    p = await t.new("project")
    x = await t.new("task", project=p, hours=1)
    await t.run("project_archive", p, status=409)
    await t.app.admin.execute("UPDATE tasks SET done = true WHERE id = $1", x)
    eq(await t.run("project_archive", p), {"archived": True}, "answer")
    await t.run("project_archive", p, status=409)
    e = await t.new("project")
    await t.run("project_archive", e, status=409)


async def t_overdue(t: T):
    p = await t.new("project", name="P")
    await t.new("task", project=p, hours=1, title="late", due="2020-01-05")
    await t.new("task", project=p, hours=1, title="later", due="2020-01-02")
    await t.new("task", project=p, hours=1, title="done", due="2020-01-01", done=True)
    await t.new("task", project=p, hours=1, title="future", due="2999-01-01")
    await t.new("task", project=p, hours=1, title="none")
    eq([x["title"] for x in await t.run("task_overdue")], ["later", "late"], "titles")


PROJECTS = Brief(
    "projects", "dev", "A project tracker: projects contain tasks, and a task can wait for another task.",
    {"project": ["name text required", "archived bool default false readonly"],
     "task": ["project ref(project) required", "title text required", "hours int required min 1", "due date",
              "blocked_by ref(task)", "done bool default false readonly"]},
    [Op("project_progress", "helper", "project", "one",
        "Returns how much of the project is done as a whole percent from 0 to 100: hours of done tasks divided by hours "
        "of all its tasks, rounded down. A project without tasks is at 0.",
        """
async def project_progress(db, project):
    tasks = await db.find("tasks", project=project["id"])
    total = sum(t["hours"] for t in tasks)
    return 100 * sum(t["hours"] for t in tasks if t["done"]) // total if total else 0
""", [E({}, returns={"value": 0}),
      E({}, ("task", {"hours": 1, "done": True}), ("task", {"hours": 2, "done": False}), returns={"value": 33})], t_progress),
     Op("complete", "action", "task", "one",
        "Marks the task done. If it is already done answer 409. If it is blocked_by a task that is not done answer 409. "
        "Set done to true and return {task, progress}: the task's id and the project_progress of its project afterwards.",
        """
async def task_complete(db, task):
    if task["done"]:
        raise Fail(409, "already done")
    if task["blocked_by"] is not None:
        blocker = await db.get("tasks", task["blocked_by"])
        if not blocker["done"]:
            raise Fail(409, "blocked")
    await db.update("tasks", task["id"], done=True)
    project = await db.get("projects", task["project"])
    return {"task": task["id"], "progress": await project_progress(db, project)}
""", [E({"hours": 2}, returns={"task": 1, "progress": 100}, after={"done": True}),
      E({"done": True}, status=409),
      E({"blocked_by": 2}, ("task", {"done": False}), status=409),
      E({"blocked_by": 2, "hours": 1}, ("task", {"done": True, "hours": 1}), returns={"progress": 100})], t_complete,
        uses=["project_progress"]),
     Op("archive", "action", "project", "one",
        "Archives the project. If it is already archived answer 409. If its project_progress is below 100 answer 409. Set "
        "archived to true and return the project.",
        """
async def project_archive(db, project):
    if project["archived"]:
        raise Fail(409, "already archived")
    if await project_progress(db, project) < 100:
        raise Fail(409, "not finished")
    return await db.update("projects", project["id"], archived=True)
""", [E({}, ("task", {"done": True}), returns={"archived": True}, after={"archived": True}),
      E({}, ("task", {"done": False}), status=409)], t_archive, uses=["project_progress"]),
     Op("overdue", "query", "task", "all",
        "Returns the tasks that are not done and whose due date is before today, earliest due date first. Tasks without a "
        "due date never appear.",
        """
async def task_overdue(db):
    rows = [t for t in await db.find("tasks", done=False) if t["due"] is not None and t["due"] < today()]
    return sorted(rows, key=lambda t: t["due"])
""", [E({"due": "2020-01-01", "done": False})], t_overdue)])


# --- warehouse -----------------------------------------------------------------

async def t_receive(t: T):
    i, s = await t.new("item", sku="A"), await t.new("shelf", capacity=10)
    eq(await t.run("shelf_receive", s, item=i, qty=6), {"item": i, "shelf": s, "qty": 6}, "first")
    eq(await t.run("shelf_receive", s, item=i, qty=4), {"qty": 10}, "same item again")
    eq(len(await t.rows("stock")), 1, "one stock row per item and shelf")
    await t.run("shelf_receive", s, status=409, item=i, qty=1)
    j = await t.new("item", sku="B")
    s2 = await t.new("shelf", capacity=5)
    await t.run("shelf_receive", s2, item=i, qty=3)
    await t.run("shelf_receive", s2, status=409, item=j, qty=3)
    await t.run("shelf_receive", s2, item=j, qty=2)
    await t.run("shelf_receive", s2, status=404, item=99, qty=1)


async def t_pick(t: T):
    i = await t.new("item", sku="A")
    s = [await t.new("shelf", capacity=50) for _ in range(3)]
    k = [await t.new("stock", item=i, shelf=x, qty=q) for x, q in zip(s, (5, 20, 9), strict=True)]
    out = await t.run("item_pick", i, qty=25)
    eq(out, {"picked": [{"shelf": s[1], "qty": 20}, {"shelf": s[2], "qty": 5}]}, "answer")
    eq([(await t.row("stock", x))["qty"] for x in k], [5, 0, 4], "stock")
    await t.run("item_pick", i, status=409, qty=10)
    eq([(await t.row("stock", x))["qty"] for x in k], [5, 0, 4], "stock after a refusal")


async def t_summary(t: T):
    a, b = await t.new("item", sku="A", reorder_at=10), await t.new("item", sku="B", reorder_at=0)
    s, s2 = await t.new("shelf"), await t.new("shelf")
    await t.new("stock", item=a, shelf=s, qty=4)
    await t.new("stock", item=a, shelf=s2, qty=5)
    await t.new("stock", item=b, shelf=s, qty=1)
    eq(await t.run("item_summary"), [{"sku": "A", "total": 9, "reorder": True}, {"sku": "B", "total": 1, "reorder": False}],
       "summary")


WAREHOUSE = Brief(
    "warehouse", "dev", "A warehouse: items are kept on shelves. A stock record says how many of one item are on one shelf.",
    {"item": ["sku text required unique", "reorder_at int default 0 min 0"],
     "shelf": ["code text required", "capacity int required min 1"],
     "stock": ["item ref(item) required", "shelf ref(shelf) required", "qty int default 0 min 0"]},
    [Op("receive", "action", "shelf", "one",
        "Puts qty of an item on the shelf. If the item does not exist answer 404. If everything on the shelf plus qty is "
        "more than the shelf's capacity answer 409. Add qty to the stock record of this item on this shelf, creating the "
        "record if there is none, and return the stock record.",
        """
async def shelf_receive(db, shelf, item, qty):
    if await db.get("items", item) is None:
        raise Fail(404, "no such item")
    rows = await db.find("stocks", shelf=shelf["id"])
    if sum(r["qty"] for r in rows) + qty > shelf["capacity"]:
        raise Fail(409, "shelf is full")
    for r in rows:
        if r["item"] == item:
            return await db.update("stocks", r["id"], qty=r["qty"] + qty)
    return await db.insert("stocks", item=item, shelf=shelf["id"], qty=qty)
""", [E({"capacity": 5}, ("item", {}), input={"item": 1, "qty": 5}, returns={"qty": 5, "item": 1}),
      E({"capacity": 5}, ("item", {}), ("stock", {"qty": 2}), input={"item": 1, "qty": 3}, returns={"qty": 5}),
      E({"capacity": 5}, ("item", {}), ("stock", {"qty": 3}), input={"item": 1, "qty": 3}, status=409),
      E({"capacity": 5}, input={"item": 8, "qty": 3}, status=404)], t_receive,
        inputs=["item int required", "qty int required min 1"]),
     Op("pick", "action", "item", "one",
        "Takes qty of the item from its shelves. If there is less than qty in total answer 409 and change nothing. Take "
        "from the stock record with the largest qty first, then the next largest, until qty is reached. Return {picked}, a "
        "list of {shelf, qty} with what was taken from each shelf in that order, leaving out shelves nothing was taken from.",
        """
async def item_pick(db, item, qty):
    rows = sorted(await db.find("stocks", item=item["id"]), key=lambda r: -r["qty"])
    if sum(r["qty"] for r in rows) < qty:
        raise Fail(409, "not enough stock")
    picked = []
    for r in rows:
        take = min(r["qty"], qty)
        if take > 0:
            await db.update("stocks", r["id"], qty=r["qty"] - take)
            picked.append({"shelf": r["shelf"], "qty": take})
            qty -= take
    return {"picked": picked}
""", [E({}, ("stock", {"qty": 3}), input={"qty": 4}, status=409),
      E({}, ("stock", {"qty": 3}), input={"qty": 3})], t_pick, inputs=["qty int required min 1"]),
     Op("summary", "query", "item", "all",
        "Returns one entry {sku, total, reorder} per item, sorted by sku: total is its qty over all shelves and reorder is "
        "true when total is less than or equal to reorder_at, otherwise false.",
        """
async def item_summary(db):
    out = []
    for i in sorted(await db.find("items"), key=lambda i: i["sku"]):
        total = sum(s["qty"] for s in await db.find("stocks", item=i["id"]))
        out.append({"sku": i["sku"], "total": total, "reorder": total <= i["reorder_at"]})
    return out
""", [E({"sku": "x"})], t_summary)])


# --- polls ---------------------------------------------------------------------

async def t_vote(t: T):
    p = await t.new("poll", max_choices=2)
    a, b, c = [await t.new("choice", poll=p, label=x) for x in "abc"]
    eq(await t.run("poll_vote", p, voter="ann", choice=a), {"poll": p, "choice": a, "voter": "ann"}, "vote")
    await t.run("poll_vote", p, status=409, voter="ann", choice=a)
    await t.run("poll_vote", p, voter="ann", choice=b)
    await t.run("poll_vote", p, status=409, voter="ann", choice=c)
    await t.run("poll_vote", p, voter="bob", choice=a)
    q = await t.new("poll")
    foreign = await t.new("choice", poll=q, label="x")
    await t.run("poll_vote", p, status=404, voter="cat", choice=foreign)
    shut = await t.new("poll", closed=True)
    d = await t.new("choice", poll=shut, label="x")
    await t.run("poll_vote", shut, status=409, voter="cat", choice=d)


async def t_tally(t: T):
    p = await t.new("poll")
    a, b, c = [await t.new("choice", poll=p, label=x) for x in ("ape", "bee", "cat")]
    for v, x in (("1", b), ("2", b), ("3", c)):
        await t.new("vote", poll=p, choice=x, voter=v)
    eq(await t.run("poll_tally", p), [{"choice": b, "label": "bee", "votes": 2}, {"choice": c, "label": "cat", "votes": 1},
                                      {"choice": a, "label": "ape", "votes": 0}], "tally")


async def t_pclose(t: T):
    p = await t.new("poll")
    a, b = await t.new("choice", poll=p, label="a"), await t.new("choice", poll=p, label="b")
    await t.new("vote", poll=p, choice=b, voter="1")
    eq(await t.run("poll_close", p), {"closed": True, "winner": b}, "winner")
    await t.run("poll_close", p, status=409)
    tie = await t.new("poll")
    for x in "ab":
        await t.new("vote", poll=tie, choice=await t.new("choice", poll=tie, label=x), voter=x)
    eq(await t.run("poll_close", tie), {"closed": True, "winner": None}, "tie")
    none = await t.new("poll")
    await t.new("choice", poll=none, label="only")
    eq(await t.run("poll_close", none), {"closed": True, "winner": None}, "no votes")
    _ = a


POLLS = Brief(
    "polls", "dev", "Polls with several choices. Voters are identified by a name.",
    {"poll": ["question text required", "max_choices int default 1 min 1", "closed bool default false readonly",
              "winner int readonly"],
     "choice": ["poll ref(poll) required", "label text required"],
     "vote": ["poll ref(poll) required", "choice ref(choice) required", "voter text required"]},
    [Op("tally", "query", "poll", "one",
        "Returns one entry {choice, label, votes} per choice of the poll, where choice is the choice's id and votes is how "
        "many votes it has. Most votes first, then label in alphabetical order.",
        """
async def poll_tally(db, poll):
    out = []
    for c in await db.find("choices", poll=poll["id"]):
        out.append({"choice": c["id"], "label": c["label"], "votes": len(await db.find("votes", choice=c["id"]))})
    return sorted(out, key=lambda x: (-x["votes"], x["label"]))
""", [E({}, ("choice", {"label": "a"}))], t_tally),
     Op("vote", "action", "poll", "one",
        "Records a vote. If the poll is closed answer 409. If the choice does not exist or belongs to another poll answer "
        "404. If the voter already voted for this choice answer 409. If the voter already has max_choices votes in this "
        "poll answer 409. Create the vote and return it.",
        """
async def poll_vote(db, poll, voter, choice):
    if poll["closed"]:
        raise Fail(409, "poll is closed")
    c = await db.get("choices", choice)
    if c is None or c["poll"] != poll["id"]:
        raise Fail(404, "no such choice")
    mine = await db.find("votes", poll=poll["id"], voter=voter)
    if any(v["choice"] == choice for v in mine) or len(mine) >= poll["max_choices"]:
        raise Fail(409, "already voted")
    return await db.insert("votes", poll=poll["id"], choice=choice, voter=voter)
""", [E({"max_choices": 1}, ("choice", {}), input={"voter": "a", "choice": 1}, returns={"voter": "a", "choice": 1}),
      E({"max_choices": 1}, ("choice", {}), ("choice", {}), ("vote", {"voter": "a", "choice": 1}),
        input={"voter": "a", "choice": 2}, status=409),
      E({"max_choices": 3}, ("choice", {}), ("vote", {"voter": "a"}), input={"voter": "a", "choice": 1}, status=409),
      E({"closed": True}, ("choice", {}), input={"voter": "a", "choice": 1}, status=409),
      E({}, input={"voter": "a", "choice": 4}, status=404)], t_vote,
        inputs=["voter text required", "choice int required"]),
     Op("close", "action", "poll", "one",
        "Closes the poll. If it is already closed answer 409. Set closed to true and set winner to the id of the choice "
        "with the most votes. When there are no votes, or two choices share the most votes, winner is null. Return the poll.",
        """
async def poll_close(db, poll):
    if poll["closed"]:
        raise Fail(409, "already closed")
    counts = {}
    for v in await db.find("votes", poll=poll["id"]):
        counts[v["choice"]] = counts.get(v["choice"], 0) + 1
    best = [c for c, n in counts.items() if n == max(counts.values())]
    return await db.update("polls", poll["id"], closed=True, winner=best[0] if len(best) == 1 else None)
""", [E({}, ("choice", {}), ("vote", {"voter": "a"}), returns={"closed": True, "winner": 1}),
      E({}, returns={"closed": True, "winner": None}), E({"closed": True}, status=409)], t_pclose)])


DEV = [SHOP, BOOKINGS, HELPDESK, WALLET, COURSES, PROJECTS, WAREHOUSE, POLLS]
assert Miss
