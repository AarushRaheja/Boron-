"""Second hidden tests for rules whose first one lets clearly wrong code pass. Found on 2026-12-28 by planting single wrong edits in the reference code
(planted.py): most tests held only one parent, so code that forgot to look at its own box or hut went unseen. The first tests stay as they were, and every
run is scored with and without these, so older scores can still be compared.

The 60 for the 20 briefs of fresh.py and fresh_more.py are in stronger_fresh.py. Each one states only what the brief says. `more(brief)` gives the tests of a brief by function name."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from slm.swarm.bench.core import Brief, T, eq
from slm.swarm.bench.stronger_fresh import STRONGER as FRESH


async def hire_cost(t: T):
    s = await t.new("ski", daily=1000)
    for days, want in ((5, 5000), (12, 10000), (11, 10000)):
        eq(await t.run("hire_cost", s, days=days, insured=False), want, f"{days} days")
    eq(await t.run("hire_cost", s, days=6, insured=True), 6800, "6 days, insured")


async def crossing_board(t: T):
    a, b = await t.new("crossing", metres=10, gone=False), await t.new("crossing", metres=10, gone=False)
    await t.run("crossing_board", a, plate="AA", length=9)
    eq(await t.run("crossing_board", b, plate="AA", length=9), {"crossing": b, "plate": "AA"}, "the same car on another crossing")


async def singer_sign(t: T):
    a, b = await t.new("singer", barred=False), await t.new("singer", barred=False)
    for song in ("Hey", "Yes"):
        await t.run("singer_sign", a, song=song)
    eq(await t.run("singer_sign", b, song="Hey"), {"singer": b, "song": "Hey"}, "another singer")
    for song in ("One", "Two", "Three"):
        await t.new("turn", singer=b, song=song, state="sung", score=5)
    eq(await t.run("singer_sign", b, song="One"), {"singer": b, "song": "One", "state": "waiting"}, "turns that were sung don't count")


async def box_fill(t: T):
    a, b = await t.new("box", limit_kg=10, sealed=False), await t.new("box", limit_kg=10, sealed=False)
    await t.run("box_fill", a, thing="books", kg=9)
    eq(await t.run("box_fill", b, thing="books", kg=10), {"box": b, "kg": 10}, "another box")


async def box_merge(t: T):
    a, b, c = [await t.new("box", limit_kg=50, sealed=False) for _ in range(3)]
    for box, kg in ((a, 4), (b, 6), (b, 1), (c, 20)):
        await t.new("content", box=box, thing="x", kg=kg)
    eq(await t.run("box_merge", a, other=b), {"moved": 2, "kg": 11}, "a third box doesn't count")
    eq([r["box"] for r in await t.rows("content")], [a, a, a, c], "contents")


async def box_heavy(t: T):
    a, b = await t.new("box", label="A", limit_kg=200), await t.new("box", label="B", limit_kg=200)
    await t.new("content", box=a, thing="t", kg=119)
    await t.new("content", box=b, thing="t", kg=120)
    eq(await t.run("box_heavy", percent=60), [{"label": "B", "kg": 120}], "just under")


async def rehearsal_excuse(t: T):
    v = await t.new("voice")
    a, b = await t.new("rehearsal", over=False), await t.new("rehearsal", over=False)
    await t.run("rehearsal_excuse", a, voice=v, reason="ill")
    eq(await t.run("rehearsal_excuse", b, voice=v, reason="ill"), {"rehearsal": b, "voice": v}, "another rehearsal")


async def voice_missing(t: T):
    a, b, c = [await t.new("voice", name=n) for n in ("Al", "Bo", "Cy")]
    rs = [await t.new("rehearsal", day=f"2026-02-0{d}") for d in (1, 2, 3)]
    for v, r in ((a, 0), (b, 0), (b, 1), (c, 0), (c, 1), (c, 2)):
        await t.new("absence", rehearsal=rs[r], voice=v)
    eq(await t.run("voice_missing", since="2026-02-01"), [{"name": "Cy", "missed": 3}, {"name": "Bo", "missed": 2}], "one absence is not enough")


async def hut_let(t: T):
    a, b = await t.new("hut", number=1, weekly=100, closed=False), await t.new("hut", number=2, weekly=100, closed=False)
    eq(await t.run("hut_let", a, family="Lee", week=51, weeks=2), {"week": 51, "weeks": 2, "price": 200}, "up to week 52")
    eq(await t.run("hut_let", b, family="Kim", week=52, weeks=1), {"hut": b, "week": 52}, "another hut")


async def hut_free(t: T):
    a, b = await t.new("hut", number=1, weekly=10, closed=False), await t.new("hut", number=2, weekly=10, closed=False)
    await t.new("stay", hut=a, family="x", week=10, weeks=1, price=1)
    eq(await t.run("hut_free", week=10), [{"number": 2, "weekly": 10}], "the week it starts")
    eq(await t.run("hut_free", week=9), [{"number": 1, "weekly": 10}, {"number": 2, "weekly": 10}], "the week before")
    await t.new("stay", hut=b, family="x", week=20, weeks=1, price=1)
    eq(await t.run("hut_free", week=11), [{"number": 1, "weekly": 10}, {"number": 2, "weekly": 10}], "the week after")


async def puppy_weigh(t: T):
    p = await t.new("puppy", litter=await t.new("litter"), grams=500)
    eq(await t.run("puppy_weigh", p, grams=501), {"grams": 501, "gained": 1, "worry": False}, "one gram more")


async def litter_left(t: T):
    for mother, born, pups in (("Zoe", "2026-01-01", ("P",)), ("Amy", "2026-03-01", ("Z", "B")), ("Kim", "2026-02-01", ("Q",))):
        x = await t.new("litter", mother=mother, born=born)
        for n in pups:
            await t.new("puppy", litter=x, name=n, taken=False)
    eq(await t.run("litter_left"), [{"mother": "Amy", "puppies": ["B", "Z"]}, {"mother": "Kim", "puppies": ["Q"]}, {"mother": "Zoe", "puppies": ["P"]}], "left")


NEW = {f.__name__: f for f in (hire_cost, crossing_board, singer_sign, box_fill, box_merge, box_heavy, rehearsal_excuse, voice_missing, hut_let, hut_free, puppy_weigh, litter_left)}
SETS = {"new": NEW, "said": NEW, "fresh": FRESH, "told": FRESH}


def more(brief: Brief) -> dict[str, Callable[[T], Awaitable[None]]]:
    return SETS.get(brief.split, {})
