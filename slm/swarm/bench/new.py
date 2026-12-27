"""Held-out briefs, third set, each in two forms: in the usual format, and told in free words. Written on 2026-12-27 before the change to
planning that they judge. Score them once, and don't read a failure before the change is final."""

from dataclasses import replace

from slm.swarm.bench.core import Brief, E, Op, T, eq

# --- ski hire -------------------------------------------------------------------


async def t_hire_cost(t: T):
    s = await t.new("ski", daily=1000)
    for days, insured, want in ((1, False, 1000), (3, False, 3000), (6, False, 5000), (7, False, 6000), (2, True, 2600)):
        eq(await t.run("hire_cost", s, days=days, insured=insured), want, f"{days} days")


async def t_lend(t: T):
    s = await t.new("ski", daily=1000, broken=False, out=False)
    eq(await t.run("ski_lend", s, skier="Ann", days=2, insured=False), {"ski": s, "skier": "Ann", "days": 2, "cost": 2000, "returned": False}, "hire")
    eq((await t.row("ski", s))["out"], True, "out")
    await t.run("ski_lend", s, status=409, skier="Bo", days=1, insured=False)
    await t.run("ski_lend", await t.new("ski", broken=True, out=False), status=410, skier="Bo", days=1, insured=False)


async def t_takeback(t: T):
    s = await t.new("ski", daily=1000, broken=False, out=True)
    h = await t.new("hire", ski=s, skier="Ann", days=2, cost=2000, returned=False)
    eq(await t.run("hire_takeback", h, damaged=True), {"id": h, "returned": True}, "hire")
    row = await t.row("ski", s)
    eq((row["out"], row["broken"]), (False, True), "ski")
    await t.run("hire_takeback", h, status=409, damaged=False)


SKIS = Brief(
    "skis", "new", "A shop that hires out skis. Money is in whole cents.",
    {"ski": ["label text required", "daily int required min 0", "broken bool default false", "out bool default false readonly"],
     "hire": ["ski ref(ski) required", "skier text required", "days int required min 1", "cost int default 0 readonly", "returned bool default false readonly"]},
    [Op("hire_cost", "helper", "ski", "one",
        "What the ski costs for that many days: daily for each day, but every sixth day is free. With insurance add 300 for each day, free days too.",
        """
async def hire_cost(db, ski, days, insured):
    return ski["daily"] * (days - days // 6) + (300 * days if insured else 0)
""", [E({"daily": 100}, input={"days": 2, "insured": False}, returns={"value": 200})], t_hire_cost,
        inputs=["days int required min 1", "insured bool required"]),
     Op("lend", "action", "ski", "one",
        "Hands the ski to a skier. A broken ski answers 410, one that is out already answers 409. Create a hire with cost from hire_cost, set out "
        "to true, and return the hire.",
        """
async def ski_lend(db, ski, skier, days, insured):
    if ski["broken"]:
        raise Fail(410, "broken")
    if ski["out"]:
        raise Fail(409, "out")
    await db.update("skis", ski["id"], out=True)
    return await db.insert("hires", ski=ski["id"], skier=skier, days=days, cost=await hire_cost(db, ski, days, insured))
""", [E({"daily": 100, "broken": False, "out": False}, input={"skier": "A", "days": 2, "insured": False}, returns={"cost": 200})], t_lend,
        inputs=["skier text required", "days int required min 1", "insured bool required"], uses=["hire_cost"]),
     Op("takeback", "action", "hire", "one",
        "The skier brings the ski back. A hire that was returned already answers 409. Set returned to true and the ski's out to false. If it is "
        "damaged also set the ski's broken to true. Return the hire.",
        """
async def hire_takeback(db, hire, damaged):
    if hire["returned"]:
        raise Fail(409, "returned already")
    await db.update("skis", hire["ski"], out=False, **({"broken": True} if damaged else {}))
    return await db.update("hires", hire["id"], returned=True)
""", [E({"returned": False}, input={"damaged": False}, returns={"returned": True})], t_takeback, inputs=["damaged bool required"])])

SKIS_SAID = [
    "We hire out skis, and all money is in whole cents.",
    "Every ski has a label (text, always given) and a daily price that is a whole number, never negative and always given. It can be broken, which it isn't "
    "at first, and it can be out, which it isn't at first either and which only the system changes.",
    "A hire belongs to a ski and has the skier's name and the number of days (at least 1), all of them needed. The system keeps its cost, 0 to begin "
    "with, and whether it was returned, which starts as no.",
    "There is a shared calculation called hire_cost. It gets the days (a whole number, at least 1) and whether the ski is insured. A ski costs its "
    "daily price for each day, but every sixth day is free. With insurance add 300 for each day, free days too.",
    "POST /api/skis/{id}/lend hands the ski to a skier. You send skier, days (at least 1) and insured (true or false). A broken ski answers 410, one "
    "that is out already answers 409. Create a hire with cost from hire_cost, set out to true, and return the hire.",
    "POST /api/hires/{id}/takeback is for when the skier brings the ski back. You send damaged, true or false. A hire that was returned already answers "
    "409. Set returned to true and the ski's out to false. If it is damaged also set the ski's broken to true. Return the hire.",
]


# --- ferry ----------------------------------------------------------------------


async def t_board(t: T):
    c = await t.new("crossing", metres=10, gone=False)
    eq(await t.run("crossing_board", c, plate="AA", length=6), {"crossing": c, "plate": "AA", "length": 6}, "vehicle")
    await t.run("crossing_board", c, status=409, plate="AA", length=1)
    await t.run("crossing_board", c, status=507, plate="BB", length=5)
    await t.run("crossing_board", c, plate="BB", length=4)
    await t.run("crossing_board", await t.new("crossing", metres=10, gone=True), status=410, plate="CC", length=1)


async def t_depart(t: T):
    c, d = await t.new("crossing", metres=50, gone=False), await t.new("crossing", metres=50, gone=False)
    for x, n in ((c, 6), (c, 8), (d, 20)):
        await t.new("vehicle", crossing=x, plate=f"P{n}", length=n)
    eq(await t.run("crossing_depart", c), {"vehicles": 2, "free": 36}, "departure")
    eq((await t.row("crossing", c))["gone"], True, "gone")
    await t.run("crossing_depart", c, status=409)


async def t_sailings(t: T):
    a = await t.new("crossing", port="Oban", day="2026-05-02", metres=10, gone=False)
    b = await t.new("crossing", port="Oban", day="2026-05-01", metres=10, gone=False)
    await t.new("crossing", port="Oban", day="2026-05-01", metres=10, gone=True)
    await t.new("crossing", port="Tarbert", day="2026-05-01", metres=10, gone=False)
    await t.new("crossing", port="Oban", day="2026-04-30", metres=10, gone=False)
    await t.new("vehicle", crossing=a, plate="X", length=7)
    eq(await t.run("crossing_sailings", port="Oban", day="2026-05-01"),
       [{"id": b, "day": "2026-05-01", "free": 10}, {"id": a, "day": "2026-05-02", "free": 3}], "sailings")


FERRY = Brief(
    "ferry", "new", "A car ferry.",
    {"crossing": ["port text required", "day date required", "metres int required min 1", "gone bool default false readonly"],
     "vehicle": ["crossing ref(crossing) required", "plate text required", "length int required min 1"]},
    [Op("board", "action", "crossing", "one",
        "Puts a vehicle on this crossing. If the crossing is gone answer 410. A plate that is on this crossing already answers 409. If the lengths "
        "of its vehicles and this one together are more than metres answer 507. Create the vehicle and return it.",
        """
async def crossing_board(db, crossing, plate, length):
    if crossing["gone"]:
        raise Fail(410, "gone")
    on = await db.find("vehicles", crossing=crossing["id"])
    if any(v["plate"] == plate for v in on):
        raise Fail(409, "on board")
    if sum(v["length"] for v in on) + length > crossing["metres"]:
        raise Fail(507, "full")
    return await db.insert("vehicles", crossing=crossing["id"], plate=plate, length=length)
""", [E({"metres": 10, "gone": False}, input={"plate": "A", "length": 4}, returns={"plate": "A"})], t_board,
        inputs=["plate text required", "length int required min 1"]),
     Op("depart", "action", "crossing", "one",
        "The ferry leaves. If it is gone already answer 409. Set gone to true and return {vehicles, free}: how many vehicles are on it, and the "
        "metres that stayed empty.",
        """
async def crossing_depart(db, crossing):
    if crossing["gone"]:
        raise Fail(409, "gone")
    on = await db.find("vehicles", crossing=crossing["id"])
    await db.update("crossings", crossing["id"], gone=True)
    return {"vehicles": len(on), "free": crossing["metres"] - sum(v["length"] for v in on)}
""", [E({"metres": 10, "gone": False}, returns={"vehicles": 0, "free": 10})], t_depart),
     Op("sailings", "query", "crossing", "all",
        "Crossings to that port that are not gone and are on that day or later. Return {id, day, free} sorted by day, then id; free is metres "
        "minus the lengths of the vehicles on it.",
        """
async def crossing_sailings(db, port, day):
    out = []
    for c in await db.find("crossings", port=port, gone=False):
        if c["day"] >= day:
            used = sum(v["length"] for v in await db.find("vehicles", crossing=c["id"]))
            out.append({"id": c["id"], "day": c["day"], "free": c["metres"] - used})
    return sorted(out, key=lambda x: (x["day"], x["id"]))
""", [E({}, ("crossing", {"port": "P", "day": "2026-02-01", "metres": 5, "gone": False}), input={"port": "P", "day": "2026-01-01"},
        returns={"rows": 1, "free": 5})], t_sailings, inputs=["port text required", "day date required"])])

FERRY_SAID = [
    "This is for a car ferry.",
    "For each crossing we need the port it goes to (text), the day (a date) and the metres of deck there are, a whole number of at least 1. Whether it is "
    "gone is set by the system and is false at the start.",
    "A vehicle is booked on one crossing. It has a plate and a length in whole metres, at least 1. All of that is required.",
    "To put a vehicle on a crossing call POST /api/crossings/{id}/board with its plate and length. If the crossing is gone answer 410. A plate that is on "
    "this crossing already answers 409. If the lengths of its vehicles and this one together are more than metres answer 507. Create the vehicle and return it.",
    "POST /api/crossings/{id}/depart: the ferry leaves. If it is gone already answer 409. Set gone to true and return {vehicles, free}: how many vehicles "
    "are on it, and the metres that stayed empty.",
    "GET /api/crossings/sailings?port=&day= lists crossings to that port that are not gone and are on that day (a date) or later. Return {id, day, free} "
    "sorted by day, then id; free is metres minus the lengths of the vehicles on it.",
]


# --- karaoke --------------------------------------------------------------------


async def t_sign(t: T):
    s = await t.new("singer", barred=False)
    eq(await t.run("singer_sign", s, song="Hey"), {"singer": s, "song": "Hey", "state": "waiting", "score": None}, "turn")
    await t.run("singer_sign", s, status=409, song="Hey")
    await t.run("singer_sign", s, song="Yes")
    await t.run("singer_sign", s, status=429, song="No")
    await t.run("singer_sign", await t.new("singer", barred=True), status=403, song="Hey")


async def t_judge(t: T):
    s = await t.new("singer", best=60)
    a, b = await t.new("turn", singer=s, song="a", state="waiting"), await t.new("turn", singer=s, song="b", state="waiting")
    eq(await t.run("turn_judge", a, points=50), {"id": a, "state": "sung", "score": 50}, "turn")
    eq((await t.row("singer", s))["best"], 60, "best stays")
    await t.run("turn_judge", b, points=80)
    eq((await t.row("singer", s))["best"], 80, "best")
    await t.run("turn_judge", b, status=409, points=90)


async def t_charts(t: T):
    s = await t.new("singer")
    for song, state, score in (("b", "sung", 50), ("a", "sung", 70), ("a", "sung", 75), ("c", "waiting", None), ("d", "sung", 50)):
        await t.new("turn", singer=s, song=song, state=state, score=score)
    eq(await t.run("turn_charts"), [{"song": "a", "times": 2, "average": 72.5}, {"song": "b", "times": 1, "average": 50}, {"song": "d", "times": 1, "average": 50}], "charts")


KARAOKE = Brief(
    "karaoke", "new", "A karaoke night.",
    {"singer": ["nick text required", "barred bool default false", "best int default 0 readonly"],
     "turn": ["singer ref(singer) required", "song text required", "state enum(waiting,sung) default waiting readonly", "score int readonly"]},
    [Op("sign", "action", "singer", "one",
        "The singer signs up for a song. A barred singer answers 403. If the singer has a waiting turn with the same song answer 409, and with 2 "
        "waiting turns already answer 429. Create the turn and return it.",
        """
async def singer_sign(db, singer, song):
    if singer["barred"]:
        raise Fail(403, "barred")
    waiting = await db.find("turns", singer=singer["id"], state="waiting")
    if any(x["song"] == song for x in waiting):
        raise Fail(409, "signed already")
    if len(waiting) >= 2:
        raise Fail(429, "too many")
    return await db.insert("turns", singer=singer["id"], song=song)
""", [E({"barred": False}, input={"song": "A"}, returns={"song": "A", "state": "waiting"})], t_sign, inputs=["song text required"]),
     Op("judge", "action", "turn", "one",
        "The turn is over and gets points. A turn that was sung already answers 409. Store the points as score, set state to sung, and raise the "
        "singer's best to the points if they are higher. Return the turn.",
        """
async def turn_judge(db, turn, points):
    if turn["state"] == "sung":
        raise Fail(409, "sung")
    s = await db.get("singers", turn["singer"])
    if points > s["best"]:
        await db.update("singers", s["id"], best=points)
    return await db.update("turns", turn["id"], score=points, state="sung")
""", [E({"state": "waiting"}, input={"points": 5}, returns={"score": 5, "state": "sung"})], t_judge, inputs=["points int required min 0 max 100"]),
     Op("charts", "query", "turn", "all",
        "For every song that was sung return {song, times, average}: how often it was sung and its average score, rounded to 1 decimal. Highest "
        "average first, equal ones sorted by song.",
        """
async def turn_charts(db):
    by = {}
    for x in await db.find("turns", state="sung"):
        by.setdefault(x["song"], []).append(x["score"])
    out = [{"song": k, "times": len(v), "average": round(sum(v) / len(v), 1)} for k, v in by.items()]
    return sorted(out, key=lambda x: (-x["average"], x["song"]))
""", [E({}, ("turn", {"song": "A", "state": "sung", "score": 5}), returns={"rows": 1, "times": 1, "average": 5})], t_charts)])

KARAOKE_SAID = [
    "Software for a karaoke night.",
    "Singers have a nick, which is text and required. A singer can be barred (no by default). We also show their best score, a whole number the system keeps, "
    "starting at 0.",
    "A turn is one song by one singer: it needs the singer and the song (text). Its state is waiting or sung, first waiting, and only the system changes it. "
    "The system also fills in a score, a whole number that is empty until then.",
    "With POST /api/singers/{id}/sign the singer signs up for a song, which is sent as text. A barred singer answers 403. If the singer has a waiting turn "
    "with the same song answer 409, and with 2 waiting turns already answer 429. Create the turn and return it.",
    "With POST /api/turns/{id}/judge a turn that is over gets points, a whole number from 0 to 100. A turn that was sung already answers 409. Store the points "
    "as score, set state to sung, and raise the singer's best to the points if they are higher. Return the turn.",
    "GET /api/turns/charts: for every song that was sung return {song, times, average}: how often it was sung and its average score, rounded to 1 decimal. "
    "Highest average first, equal ones sorted by song.",
]


# --- storage boxes ----------------------------------------------------------------


async def t_fill(t: T):
    b = await t.new("box", limit_kg=10, sealed=False)
    eq(await t.run("box_fill", b, thing="books", kg=7), {"box": b, "thing": "books", "kg": 7}, "content")
    await t.run("box_fill", b, status=409, thing="more", kg=4)
    await t.run("box_fill", b, thing="lamp", kg=3)
    await t.run("box_fill", await t.new("box", limit_kg=10, sealed=True), status=423, thing="x", kg=1)


async def t_merge(t: T):
    a, b = await t.new("box", limit_kg=10, sealed=False), await t.new("box", limit_kg=9, sealed=False)
    await t.new("content", box=a, thing="x", kg=4)
    await t.new("content", box=b, thing="y", kg=6)
    await t.run("box_merge", a, status=404, other=999)
    await t.run("box_merge", a, status=400, other=a)
    await t.run("box_merge", a, status=409, other=await t.new("box", limit_kg=9, sealed=False))
    eq(await t.run("box_merge", a, other=b), {"moved": 1, "kg": 10}, "merge")
    eq([r["box"] for r in await t.rows("content")], [a, a], "contents")


async def t_heavy(t: T):
    a, b, c = [await t.new("box", label=x, limit_kg=10) for x in ("A", "B", "C")]
    for box, kg in ((a, 5), (b, 9), (c, 4), (c, 4)):
        await t.new("content", box=box, thing="t", kg=kg)
    eq(await t.run("box_heavy", percent=60), [{"label": "B", "kg": 9}, {"label": "C", "kg": 8}], "heavy")
    eq(await t.run("box_heavy", percent=80), [{"label": "B", "kg": 9}, {"label": "C", "kg": 8}], "at the edge")


BOXES = Brief(
    "boxes", "new", "Boxes in a storage unit.",
    {"box": ["label text required", "limit_kg int required min 1", "sealed bool default false"],
     "content": ["box ref(box) required", "thing text required", "kg int required min 1"]},
    [Op("fill", "action", "box", "one",
        "Puts a thing in the box. A sealed box answers 423. If the kg of its contents and this one together are more than limit_kg answer 409. Create "
        "the content and return it.",
        """
async def box_fill(db, box, thing, kg):
    if box["sealed"]:
        raise Fail(423, "sealed")
    if sum(c["kg"] for c in await db.find("contents", box=box["id"])) + kg > box["limit_kg"]:
        raise Fail(409, "too heavy")
    return await db.insert("contents", box=box["id"], thing=thing, kg=kg)
""", [E({"limit_kg": 10, "sealed": False}, input={"thing": "a", "kg": 2}, returns={"kg": 2})], t_fill, inputs=["thing text required", "kg int required min 1"]),
     Op("merge", "action", "box", "one",
        "Moves everything from the other box into this one. If the other box does not exist answer 404, if it is this same box answer 400, and if it is "
        "empty answer 409. Set box of all its contents to this box. Return {moved, kg}: how many contents were moved, and the kg of all "
        "contents that are in this box afterwards.",
        """
async def box_merge(db, box, other):
    if await db.get("boxes", other) is None:
        raise Fail(404, "no such box")
    if other == box["id"]:
        raise Fail(400, "same box")
    moved = await db.find("contents", box=other)
    if not moved:
        raise Fail(409, "empty")
    for c in moved:
        await db.update("contents", c["id"], box=box["id"])
    return {"moved": len(moved), "kg": sum(c["kg"] for c in await db.find("contents", box=box["id"]))}
""", [E({}, ("box", {"label": "o"}), ("content", {"box": 2, "kg": 3}), input={"other": 2}, returns={"moved": 1, "kg": 3})], t_merge,
        inputs=["other int required"]),
     Op("heavy", "query", "box", "all",
        "Boxes whose contents weigh at least that percent of limit_kg. Return {label, kg} with the kg of the contents, heaviest first, equal ones sorted by label.",
        """
async def box_heavy(db, percent):
    out = []
    for b in await db.find("boxes"):
        kg = sum(c["kg"] for c in await db.find("contents", box=b["id"]))
        if kg * 100 >= percent * b["limit_kg"]:
            out.append({"label": b["label"], "kg": kg})
    return sorted(out, key=lambda x: (-x["kg"], x["label"]))
""", [E({}, ("box", {"label": "A", "limit_kg": 10}), ("content", {"kg": 9}), input={"percent": 50}, returns={"rows": 1, "kg": 9})], t_heavy,
        inputs=["percent int required min 0"])])

BOXES_SAID = [
    "Keep track of what is in the boxes of a storage unit.",
    "A box has a required label and a required limit_kg, a whole number of 1 or more. It may be sealed; it is not unless we say so.",
    "Content is what lies in a box: the box it is in, the thing (text) and its weight kg, a whole number from 1 up. We always give all three.",
    "POST /api/boxes/{id}/fill puts a thing in the box; send thing and kg. A sealed box answers 423. If the kg of its contents and this one together are "
    "more than limit_kg answer 409. Create the content and return it.",
    "POST /api/boxes/{id}/merge moves everything from the other box into this one; send other, the id of that box. If the other box does not exist answer 404, "
    "if it is this same box answer 400, and if it is empty answer 409. Set box of all its contents to this box. Return {moved, kg}: how many contents were "
    "moved, and the kg of all contents that are in this box afterwards.",
    "GET /api/boxes/heavy with a whole number percent finds boxes whose contents weigh at least that percent of limit_kg. Return {label, kg} with the kg of the "
    "contents, heaviest first, equal ones sorted by label.",
]


# --- choir ----------------------------------------------------------------------


async def t_excuse(t: T):
    v, w = await t.new("voice"), await t.new("voice")
    r = await t.new("rehearsal", day="2026-03-10", over=False)
    await t.run("rehearsal_excuse", r, status=404, voice=99, reason="ill")
    eq(await t.run("rehearsal_excuse", r, voice=v, reason="ill"), {"rehearsal": r, "voice": v, "reason": "ill"}, "absence")
    await t.run("rehearsal_excuse", r, status=409, voice=v, reason="again")
    await t.run("rehearsal_excuse", r, voice=w, reason="")
    await t.run("rehearsal_excuse", await t.new("rehearsal", over=True), status=410, voice=v, reason="late")


async def t_parts(t: T):
    a, b, c, _ = [await t.new("voice", name=n, part=p) for n, p in (("Al", "bass"), ("Bo", "bass"), ("Cy", "alto"), ("Di", "tenor"))]
    r, q = await t.new("rehearsal"), await t.new("rehearsal")
    await t.new("absence", rehearsal=r, voice=a)
    await t.new("absence", rehearsal=r, voice=c)
    await t.new("absence", rehearsal=q, voice=b)
    eq(await t.run("rehearsal_parts", r), {"soprano": 0, "alto": 0, "tenor": 1, "bass": 1}, "parts")


async def t_missing(t: T):
    a, b, c = [await t.new("voice", name=n) for n in ("Cy", "Al", "Bo")]
    rs = [await t.new("rehearsal", day=d) for d in ("2026-01-01", "2026-02-01", "2026-03-01")]
    for v, r in ((a, 0), (a, 1), (a, 2), (b, 1), (b, 2), (c, 0)):
        await t.new("absence", rehearsal=rs[r], voice=v)
    eq(await t.run("voice_missing", since="2026-02-01"), [{"name": "Al", "missed": 2}, {"name": "Cy", "missed": 2}], "missing")


CHOIR = Brief(
    "choir", "new", "The rehearsals of a choir.",
    {"voice": ["name text required", "part enum(soprano,alto,tenor,bass) required"],
     "rehearsal": ["day date required", "place text", "over bool default false"],
     "absence": ["rehearsal ref(rehearsal) required", "voice ref(voice) required", "reason text"]},
    [Op("excuse", "action", "rehearsal", "one",
        "Someone can't come to this rehearsal. If the voice does not exist answer 404. A rehearsal that is over answers 410. If this voice has an absence for "
        "this rehearsal already answer 409. Create the absence and return it.",
        """
async def rehearsal_excuse(db, rehearsal, voice, reason):
    if await db.get("voices", voice) is None:
        raise Fail(404, "no such voice")
    if rehearsal["over"]:
        raise Fail(410, "over")
    if await db.find("absences", rehearsal=rehearsal["id"], voice=voice):
        raise Fail(409, "excused already")
    return await db.insert("absences", rehearsal=rehearsal["id"], voice=voice, reason=reason)
""", [E({"over": False}, ("voice", {"name": "A"}), input={"voice": 1, "reason": "x"}, returns={"voice": 1})], t_excuse,
        inputs=["voice int required", "reason text"]),
     Op("parts", "query", "rehearsal", "one",
        "How many voices of each part will come to this rehearsal: everyone without an absence for it. Return {soprano, alto, tenor, bass} with the numbers, "
        "0 where nobody comes.",
        """
async def rehearsal_parts(db, rehearsal):
    away = {a["voice"] for a in await db.find("absences", rehearsal=rehearsal["id"])}
    out = {"soprano": 0, "alto": 0, "tenor": 0, "bass": 0}
    for v in await db.find("voices"):
        if v["id"] not in away:
            out[v["part"]] += 1
    return out
""", [E({}, ("voice", {"name": "A", "part": "alto"}), returns={"alto": 1, "bass": 0})], t_parts),
     Op("missing", "query", "voice", "all",
        "Voices with at least 2 absences from rehearsals on that day or later. Return {name, missed}, most missed first, equal ones sorted by name.",
        """
async def voice_missing(db, since):
    late = {r["id"] for r in await db.find("rehearsals") if r["day"] >= since}
    out = []
    for v in await db.find("voices"):
        n = sum(a["rehearsal"] in late for a in await db.find("absences", voice=v["id"]))
        if n >= 2:
            out.append({"name": v["name"], "missed": n})
    return sorted(out, key=lambda x: (-x["missed"], x["name"]))
""", [E({}, ("voice", {"name": "A"}), input={"since": "2026-01-01"}, returns={"rows": 0})], t_missing, inputs=["since date required"])])

CHOIR_SAID = [
    "We run a choir and want to plan its rehearsals.",
    "Voices are the people who sing. Each voice must have a name and a part, which is soprano, alto, tenor or bass.",
    "A rehearsal must have a day, which is a date. It may have a place (text), and it can be over, which it is not at first.",
    "An absence says that a voice misses a rehearsal. It always names the rehearsal and the voice, and there may be a reason (text).",
    "POST /api/rehearsals/{id}/excuse is called when someone can't come to this rehearsal. It needs the id of the voice and can have a reason as text. If the "
    "voice does not exist answer 404. A rehearsal that is over answers 410. If this voice has an absence for this rehearsal already answer 409. Create the "
    "absence and return it.",
    "GET /api/rehearsals/{id}/parts tells how many voices of each part will come to this rehearsal: everyone without an absence for it. Return {soprano, alto, "
    "tenor, bass} with the numbers, 0 where nobody comes.",
    "GET /api/voices/missing gets since, a date that must be sent. It finds voices with at least 2 absences from rehearsals on that day or later. Return "
    "{name, missed}, most missed first, equal ones sorted by name.",
]


# --- tailor ---------------------------------------------------------------------


async def t_fee(t: T):
    c = await t.new("client")
    g = await t.new("garment", client=c, hours=3, cloth=2000)
    eq(await t.run("sewing_fee", g, rush=False), 9500, "fee")
    eq(await t.run("sewing_fee", g, rush=True), 13250, "rush")
    eq(await t.run("sewing_fee", await t.new("garment", client=c, hours=1, cloth=0), rush=True), 3750, "small")


async def t_finish_garment(t: T):
    c = await t.new("client", owes=100)
    g = await t.new("garment", client=c, hours=2, cloth=0, stage="cut")
    eq(await t.run("garment_finish", g, rush=False), {"id": g, "stage": "done", "fee": 5000}, "garment")
    eq((await t.row("client", c))["owes"], 5100, "owes")
    await t.run("garment_finish", g, status=409, rush=False)
    await t.run("garment_finish", await t.new("garment", client=c, hours=0, stage="cut"), status=400, rush=False)


async def t_settle(t: T):
    c = await t.new("client", owes=500)
    await t.run("client_settle", c, status=400, cents=600)
    eq(await t.run("client_settle", c, cents=200), {"paid": 200, "owes": 300}, "part")
    eq(await t.run("client_settle", c, cents=300), {"paid": 300, "owes": 0}, "rest")
    eq((await t.row("client", c))["owes"], 0, "stored")


TAILOR = Brief(
    "tailor", "new", "A tailor's order book. Money is in whole cents.",
    {"client": ["name text required", "phone text", "owes int default 0 readonly"],
     "garment": ["client ref(client) required", "kind text required", "hours int default 0 min 0", "cloth int default 0 min 0",
                 "stage enum(cut,sewn,done) default cut", "fee int default 0 readonly"]},
    [Op("sewing_fee", "helper", "garment", "one",
        "The price of the garment: 2500 for each of its hours plus its cloth. A rush order pays half as much again for the hours, not for the cloth.",
        """
async def sewing_fee(db, garment, rush):
    return garment["hours"] * (3750 if rush else 2500) + garment["cloth"]
""", [E({"hours": 1, "cloth": 10}, input={"rush": False}, returns={"value": 2510})], t_fee, inputs=["rush bool required"]),
     Op("finish", "action", "garment", "one",
        "The garment is ready. If its stage is done already answer 409, and if it has 0 hours answer 400. Set fee with sewing_fee, set stage to done, and add "
        "the fee to what the client owes. Return the garment.",
        """
async def garment_finish(db, garment, rush):
    if garment["stage"] == "done":
        raise Fail(409, "done")
    if garment["hours"] == 0:
        raise Fail(400, "no hours")
    fee = await sewing_fee(db, garment, rush)
    c = await db.get("clients", garment["client"])
    await db.update("clients", c["id"], owes=c["owes"] + fee)
    return await db.update("garments", garment["id"], fee=fee, stage="done")
""", [E({"hours": 1, "cloth": 0, "stage": "cut"}, input={"rush": False}, returns={"fee": 2500, "stage": "done"})], t_finish_garment,
        inputs=["rush bool required"], uses=["sewing_fee"]),
     Op("settle", "action", "client", "one",
        "The client pays. More than the client owes answers 400. Lower owes by cents and return {paid, owes}: what was paid now and what is still owed.",
        """
async def client_settle(db, client, cents):
    if cents > client["owes"]:
        raise Fail(400, "too much")
    await db.update("clients", client["id"], owes=client["owes"] - cents)
    return {"paid": cents, "owes": client["owes"] - cents}
""", [E({"owes": 10}, input={"cents": 4}, returns={"paid": 4, "owes": 6})], t_settle, inputs=["cents int required min 1"])])

TAILOR_SAID = [
    "An order book for a tailor who counts money in whole cents.",
    "A client has a name, which we need, and maybe a phone number as text. What a client owes is a whole number that the system keeps, 0 for a new one.",
    "A garment is made for a client and has a kind (text); both are needed. It has hours and cloth, whole numbers from 0 up that are 0 unless given. Its stage is "
    "cut, sewn or done, beginning with cut. The system sets its fee, a whole number that is 0 at first.",
    "Shared calculation sewing_fee: it is told if this is a rush order (rush, true or false) and works out the price of the garment: 2500 for each of its hours "
    "plus its cloth. A rush order pays half as much again for the hours, not for the cloth.",
    "POST /api/garments/{id}/finish says that the garment is ready; rush (true or false) has to be sent. If its stage is done already answer 409, and if it has 0 "
    "hours answer 400. Set fee with sewing_fee, set stage to done, and add the fee to what the client owes. Return the garment.",
    "POST /api/clients/{id}/settle is a payment of some cents, a whole number of at least 1. More than the client owes answers 400. Lower owes by cents and return "
    "{paid, owes}: what was paid now and what is still owed.",
]


# --- beach huts -----------------------------------------------------------------


async def t_let(t: T):
    h = await t.new("hut", number=1, weekly=100, closed=False)
    eq(await t.run("hut_let", h, family="Lee", week=20, weeks=2), {"hut": h, "family": "Lee", "week": 20, "weeks": 2, "price": 200}, "stay")
    await t.run("hut_let", h, status=409, family="Kim", week=21, weeks=1)
    await t.run("hut_let", h, status=409, family="Kim", week=19, weeks=2)
    await t.run("hut_let", h, family="Kim", week=22, weeks=1)
    await t.run("hut_let", h, family="Kim", week=19, weeks=1)
    await t.run("hut_let", h, status=400, family="Kim", week=52, weeks=2)
    await t.run("hut_let", await t.new("hut", number=99, closed=True), status=410, family="Kim", week=1, weeks=1)


async def t_free_huts(t: T):
    a, b, _, _ = [await t.new("hut", number=n, weekly=w, closed=c) for n, w, c in ((7, 300, False), (3, 100, False), (5, 200, True), (1, 300, False))]
    await t.new("stay", hut=b, family="x", week=10, weeks=3, price=1)
    eq(await t.run("hut_free", week=12), [{"number": 1, "weekly": 300}, {"number": 7, "weekly": 300}], "taken")
    eq(await t.run("hut_free", week=13), [{"number": 3, "weekly": 100}, {"number": 1, "weekly": 300}, {"number": 7, "weekly": 300}], "free again")


async def t_earned(t: T):
    a, b = await t.new("hut", number=2), await t.new("hut", number=1)
    for h, price in ((a, 100), (a, 50)):
        await t.new("stay", hut=h, family="x", week=1, weeks=1, price=price)
    eq(await t.run("hut_earned"), [{"number": 1, "stays": 0, "money": 0}, {"number": 2, "stays": 2, "money": 150}], "earned")


HUTS = Brief(
    "huts", "new", "Beach huts that are let by the week. Weeks are numbered 1 to 52.",
    {"hut": ["number int required unique min 1", "weekly int required min 0", "closed bool default false"],
     "stay": ["hut ref(hut) required", "family text required", "week int required min 1 max 52", "weeks int required min 1", "price int default 0 readonly"]},
    [Op("let", "action", "hut", "one",
        "Lets the hut to a family from week on, for that many weeks. A closed hut answers 410. A stay that would go past week 52 answers 400. If any of its "
        "weeks is taken by another stay in this hut answer 409. Create the stay with price = weekly times weeks and return it.",
        """
async def hut_let(db, hut, family, week, weeks):
    if hut["closed"]:
        raise Fail(410, "closed")
    if week + weeks - 1 > 52:
        raise Fail(400, "past the year")
    if any(s["week"] < week + weeks and week < s["week"] + s["weeks"] for s in await db.find("stays", hut=hut["id"])):
        raise Fail(409, "taken")
    return await db.insert("stays", hut=hut["id"], family=family, week=week, weeks=weeks, price=hut["weekly"] * weeks)
""", [E({"weekly": 10, "closed": False}, input={"family": "A", "week": 3, "weeks": 2}, returns={"price": 20})], t_let,
        inputs=["family text required", "week int required min 1 max 52", "weeks int required min 1"]),
     Op("free", "query", "hut", "all",
        "Huts that are not closed and have no stay in that week; a stay takes week and the weeks after it, as many as its weeks. Return {number, weekly}, cheapest "
        "first, equal ones sorted by number.",
        """
async def hut_free(db, week):
    out = []
    for h in await db.find("huts", closed=False):
        if not any(s["week"] <= week < s["week"] + s["weeks"] for s in await db.find("stays", hut=h["id"])):
            out.append({"number": h["number"], "weekly": h["weekly"]})
    return sorted(out, key=lambda x: (x["weekly"], x["number"]))
""", [E({}, ("hut", {"number": 4, "weekly": 10, "closed": False}), input={"week": 1}, returns={"rows": 1, "number": 4})], t_free_huts,
        inputs=["week int required min 1 max 52"]),
     Op("earned", "query", "hut", "all",
        "For every hut return {number, stays, money}: how many stays it has and their prices added up, 0 for a hut without any. Sort by number.",
        """
async def hut_earned(db):
    out = []
    for h in await db.find("huts"):
        ss = await db.find("stays", hut=h["id"])
        out.append({"number": h["number"], "stays": len(ss), "money": sum(s["price"] for s in ss)})
    return sorted(out, key=lambda x: x["number"])
""", [E({}, ("hut", {"number": 4}), returns={"rows": 1, "number": 4, "stays": 0, "money": 0})], t_earned)])

HUTS_SAID = [
    "Families rent our beach huts by the week. Weeks are numbered 1 to 52.",
    "Each hut must have its own number, a whole number from 1 that no other hut has, and a weekly price, a whole number that isn't negative. A hut may be closed "
    "but is open to start with.",
    "A stay is for one hut and one family (text). It starts in a week, a whole number between 1 and 52, and lasts a number of weeks, at least 1. We need all four. "
    "The system adds the price, a whole number that begins at 0.",
    "POST /api/huts/{id}/let lets the hut to a family from week on (1 to 52), for that many weeks (1 or more). All three are sent. A closed hut answers 410. A stay "
    "that would go past week 52 answers 400. If any of its weeks is taken by another stay in this hut answer 409. Create the stay with price = weekly times weeks "
    "and return it.",
    "GET /api/huts/free is asked for one week (1 to 52) and lists huts that are not closed and have no stay in that week; a stay takes week and the weeks after it, "
    "as many as its weeks. Return {number, weekly}, cheapest first, equal ones sorted by number.",
    "GET /api/huts/earned: for every hut return {number, stays, money}: how many stays it has and their prices added up, 0 for a hut without any. Sort by number.",
]


# --- puppies --------------------------------------------------------------------


async def t_adopt(t: T):
    lit = await t.new("litter", born="2026-01-01")
    p = await t.new("puppy", litter=lit, taken=False)
    await t.run("puppy_adopt", p, status=425, home="Lee", day="2026-02-25")
    eq(await t.run("puppy_adopt", p, home="Lee", day="2026-02-26"), {"id": p, "home": "Lee", "taken": True}, "puppy")
    await t.run("puppy_adopt", p, status=409, home="Kim", day="2026-03-01")


async def t_weigh(t: T):
    p = await t.new("puppy", litter=await t.new("litter"), grams=900)
    eq(await t.run("puppy_weigh", p, grams=1000), {"grams": 1000, "gained": 100, "worry": False}, "gains")
    eq(await t.run("puppy_weigh", p, grams=1000), {"grams": 1000, "gained": 0, "worry": True}, "same")
    eq(await t.run("puppy_weigh", p, grams=950), {"grams": 950, "gained": -50, "worry": True}, "loses")
    eq((await t.row("puppy", p))["grams"], 950, "stored")


async def t_left(t: T):
    a, b, c = [await t.new("litter", mother=m, born=d) for m, d in (("Fay", "2026-01-01"), ("Ivy", "2026-02-01"), ("Joy", "2026-03-01"))]
    for x, n, taken in ((a, "Z", False), (a, "B", False), (a, "C", True), (b, "D", True), (c, "E", False)):
        await t.new("puppy", litter=x, name=n, taken=taken)
    eq(await t.run("litter_left"), [{"mother": "Joy", "puppies": ["E"]}, {"mother": "Fay", "puppies": ["B", "Z"]}], "left")


PUPPIES = Brief(
    "puppies", "new", "A dog breeder's litters.",
    {"litter": ["mother text required", "born date required"],
     "puppy": ["litter ref(litter) required", "name text required", "grams int default 400 min 1", "home text readonly", "taken bool default false readonly"]},
    [Op("adopt", "action", "puppy", "one",
        "A family takes the puppy home. One that is taken already answers 409. If its litter was born less than 56 days before that day answer 425. Store home, "
        "set taken to true, and return the puppy.",
        """
async def puppy_adopt(db, puppy, home, day):
    if puppy["taken"]:
        raise Fail(409, "taken")
    if (day - (await db.get("litters", puppy["litter"]))["born"]).days < 56:
        raise Fail(425, "too young")
    return await db.update("puppies", puppy["id"], home=home, taken=True)
""", [E({"taken": False}, ("litter", {"born": "2026-01-01"}), input={"home": "A", "day": "2026-06-01"}, returns={"home": "A", "taken": True})], t_adopt,
        inputs=["home text required", "day date required"]),
     Op("weigh", "action", "puppy", "one",
        "Weighs the puppy. Store grams and return {grams, gained, worry}: the new weight, how much more that is than before (negative if it is less), and worry is "
        "true when it gained nothing or lost weight.",
        """
async def puppy_weigh(db, puppy, grams):
    gained = grams - puppy["grams"]
    await db.update("puppies", puppy["id"], grams=grams)
    return {"grams": grams, "gained": gained, "worry": gained <= 0}
""", [E({"grams": 500}, input={"grams": 600}, returns={"gained": 100, "worry": False})], t_weigh, inputs=["grams int required min 1"]),
     Op("left", "query", "litter", "all",
        "Litters that still have puppies that are not taken, the youngest litter first. Return {mother, puppies}: puppies is the list of the names of those that are "
        "not taken, in alphabetical order.",
        """
async def litter_left(db):
    out = []
    for x in sorted(await db.find("litters"), key=lambda x: (x["born"], x["id"]), reverse=True):
        names = sorted(p["name"] for p in await db.find("puppies", litter=x["id"], taken=False))
        if names:
            out.append({"mother": x["mother"], "puppies": names})
    return out
""", [E({}, ("litter", {"mother": "M", "born": "2026-01-01"}), returns={"rows": 0})], t_left)])

PUPPIES_SAID = [
    "A dog breeder wants to keep track of litters.",
    "Every litter has the name of its mother and the date it was born. Both are required.",
    "A puppy comes from a litter and has a name, both required. Its weight in grams is a whole number of at least 1 and 400 if we don't say. The system stores the home "
    "it goes to, as text, and if it is taken, which is false at first.",
    "POST /api/puppies/{id}/adopt: a family takes the puppy home. Send home (text) and day (a date). One that is taken already answers 409. If its litter was born less "
    "than 56 days before that day answer 425. Store home, set taken to true, and return the puppy.",
    "POST /api/puppies/{id}/weigh with the new grams (whole number, 1 or more) weighs the puppy. Store grams and return {grams, gained, worry}: the new weight, how much "
    "more that is than before (negative if it is less), and worry is true when it gained nothing or lost weight.",
    "GET /api/litters/left shows litters that still have puppies that are not taken, the youngest litter first. Return {mother, puppies}: puppies is the list of the names "
    "of those that are not taken, in alphabetical order.",
]

NEW = [SKIS, FERRY, KARAOKE, BOXES, CHOIR, TAILOR, HUTS, PUPPIES]
SAID = [replace(b, id=f"{b.id}_said", split="said", said=said) for b, said in
        zip(NEW, (SKIS_SAID, FERRY_SAID, KARAOKE_SAID, BOXES_SAID, CHOIR_SAID, TAILOR_SAID, HUTS_SAID, PUPPIES_SAID), strict=True)]
