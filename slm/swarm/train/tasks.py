"""Makes practice rules with correct code: random domains, and rules composed from small parts.

Each part is one sentence of a rule and the lines of Python that do it, so a rule and its code always agree. Nothing here is
copied from the benchmark briefs: other domains, other field names, and rules put together at random. Every solution is run
before it is used, and the checks that go with a rule are what the solution really answered.
"""

from __future__ import annotations

import datetime
import random
import re
from dataclasses import dataclass, field

from slm.swarm.bench.core import _english
from slm.swarm.spec import BackendPlan, Entity, Example, Operation, Related, plural

TRIOS = [("greenhouse", "tray", "seed"), ("vessel", "container", "cargo"), ("gallery", "display", "painting"),
         ("clinic", "visit", "treatment"), ("farm", "harvest", "crop"), ("studio", "take", "song"), ("fleet", "trip", "driver"),
         ("museum", "loan", "artifact"), ("kitchen", "batch", "dish"), ("garage", "repair", "part"), ("festival", "act", "band"),
         ("lab", "sample", "reagent"), ("camp", "bunk", "camper"), ("theater", "showing", "movie"), ("bakery", "tray", "pastry"),
         ("airport", "gate", "airline"), ("hospital", "shift", "nurse"), ("campaign", "advert", "channel"), ("expedition", "supply", "tool"),
         ("workshop", "job", "machine"), ("zoo", "feeding", "animal"), ("park", "permit", "vendor"), ("office", "desk", "employee"),
         ("contract", "clause", "party"), ("survey", "reply", "question"), ("quest", "step", "hero"), ("invoice", "charge", "service"),
         ("mission", "burn", "engine"), ("newsletter", "issue", "writer"), ("claim", "receipt", "category"), ("hotel", "stay", "guest"),
         ("tournament", "entry", "rider"), ("collection", "slot", "stamp"), ("parcel", "scan", "depot"), ("grant", "expense", "supplier")]
TEXT = ["name", "title", "label", "code", "note", "city", "nickname", "tag"]
NUM = ["level", "points", "fee", "weight", "minutes", "copies", "score", "budget", "height", "credits", "pages", "energy", "volume", "tokens"]
CAP = ["limit", "slots", "max_load", "quota", "ceiling", "room_left", "target"]
QTY = ["amount", "units", "count", "quantity", "pieces", "hours", "size"]
PRICE = ["cost", "rate", "value", "charge_each", "worth", "unit_cost"]
STOCK = ["supply_left", "available", "in_store", "reserve", "spare"]
FLAG = ["locked", "verified", "enabled", "urgent", "public", "insured", "archived", "ready", "hidden", "signed"]
DATE = ["due_on", "starts_on", "expires_on", "checked_on", "ends_on", "opened_on"]
STATUS = [["new", "running", "done"], ["planned", "live", "over"], ["idle", "busy", "broken"], ["queued", "sent", "failed"],
          ["draft", "approved", "rejected"], ["waiting", "loaded", "shipped"], ["green", "amber", "red"], ["open", "held", "closed"],
          ["raw", "cooked", "served"], ["unpaid", "partial", "settled"]]
MOST = ["max_active", "allowance", "headroom", "top_count", "per_day"]
MARK = ["rating", "result", "reading", "stars", "outcome"]
SPAN = [("from_date", "until_date"), ("begins", "finishes"), ("first_date", "last_date"), ("opens", "shuts")]
OFF = ["void", "withdrawn", "skipped", "refused", "dropped"]
PRIOR = ["after", "follows", "waits_for", "needs"]
PICK = ["favourite", "chosen", "best_id", "leading"]
VERBS = ["approve", "start", "finish", "load", "settle", "refresh", "charge", "release", "check_in", "advance", "record", "swap", "boost",
         "tidy", "process", "register", "attach", "confirm", "adjust", "reset", "launch", "wrap_up", "split", "grab", "sync"]
NOUNS = ["overview", "totals", "ranking", "stats", "listing", "breakdown", "numbers", "digest", "progress", "highlights", "outlook"]


@dataclass
class World:
    r: random.Random
    text: list[str] = field(default_factory=list)  # sentences of the rule
    code: list[str] = field(default_factory=list)  # lines of the solution
    inputs: list[str] = field(default_factory=list)
    have: set[str] = field(default_factory=set)
    uses: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        r = self.r
        self.a, self.b, self.c = r.choice(TRIOS)
        self.A, self.B, self.C = plural(self.a), plural(self.b), plural(self.c)
        nums = r.sample(NUM, 2)
        self.name, self.cname, self.bnote = r.sample(TEXT, 3)
        self.num, self.bnum = nums
        self.cap, self.qty, self.price, self.stock = r.choice(CAP), r.choice(QTY), r.choice(PRICE), r.choice(STOCK)
        self.flag, self.cflag, self.bflag = r.sample(FLAG, 3)
        self.date, self.bdate = r.sample(DATE, 2)
        self.st, self.bst = r.sample(STATUS, 2)
        self.most, self.mark = r.choice(MOST), r.choice(MARK)
        self.begin, self.end = r.choice(SPAN)
        self.off, self.prior, self.pick = r.choice(OFF), r.choice(PRIOR), r.choice(PICK)
        self.entities = [
            Entity(name=self.a, fields=[f"{self.name} text required", f"{self.num} int default 0 min 0", f"{self.cap} int default 5 min 0",
                                        f"{self.flag} bool default false", f"status enum({','.join(self.st)}) default {self.st[0]}",
                                        f"{self.date} date", f"{self.pick} int"]),
            Entity(name=self.c, fields=[f"{self.cname} text required", f"{self.price} int required min 0",
                                        f"{self.stock} int default 0 min 0", f"{self.cflag} bool default true", f"{self.most} int default 3 min 0"]),
            Entity(name=self.b, fields=[f"{self.a} ref({self.a}) required", f"{self.c} ref({self.c}) required",
                                        f"{self.qty} int default 1 min 0", f"state enum({','.join(self.bst)}) default {self.bst[0]}",
                                        f"{self.bdate} date", f"{self.begin} date", f"{self.end} date", f"{self.off} bool default false",
                                        f"{self.mark} int min 0", f"{self.prior} ref({self.b})"]),
        ]

    # --- building blocks ---

    def say(self, *ways: str) -> None:
        self.text.append(self.r.choice(ways))

    def do(self, *lines: str) -> None:
        self.code += lines

    def once(self, key: str) -> bool:
        new = key not in self.have
        self.have.add(key)
        return new

    def children(self) -> str:
        if self.once("children"):
            self.do(f'{self.B} = await db.find("{self.B}", {self.a}={self.a}["id"])')
        return self.B

    def ask(self, line: str) -> str:
        name = line.split()[0]
        if self.once(f"in:{name}"):
            self.inputs.append(line)
        return name

    def other(self) -> str:
        """The input that names a c, loaded and checked."""
        if self.once("other"):
            self.ask(f"{self.c} int required")
            self.do(f'the_{self.c} = await db.get("{self.C}", {self.c})', f"if the_{self.c} is None:",
                    f'    raise Fail(404, "no such {self.c}")')
            self.say(f"If the {self.c} does not exist answer 404.", f"Answer 404 when there is no such {self.c}.")
        return f"the_{self.c}"

    def fail(self, cond: str, status: int, why: str, pad: str = "") -> None:
        self.do(f"{pad}if {cond}:", f'{pad}    raise Fail({status}, "{why}")')


# --- conditions ---------------------------------------------------------------


def g_status(w: World) -> None:
    s = w.r.choice(w.st)
    if w.r.random() < 0.6:
        w.say(f"If the {w.a} is not {s} answer 409.", f"Only a {s} {w.a} is allowed, otherwise answer 409.", f"Answer 409 unless it is {s}.")
        w.fail(f'{w.a}["status"] != "{s}"', 409, f"{w.a} is not {s}")
    else:
        w.say(f"If the {w.a} is {s} answer 409.", f"If it is already {s} answer 409.", f"A {s} {w.a} answers 409.")
        w.fail(f'{w.a}["status"] == "{s}"', 409, f"{w.a} is {s}")


def g_flag(w: World) -> None:
    if w.r.random() < 0.5:
        w.say(f"If the {w.a} is {w.flag} answer 409.", f"A {w.flag} {w.a} answers 409.")
        w.fail(f'{w.a}["{w.flag}"]', 409, f"{w.a} is {w.flag}")
    else:
        w.say(f"If the {w.a} is not {w.flag} answer 409.", f"The {w.a} must be {w.flag}, otherwise answer 409.")
        w.fail(f'not {w.a}["{w.flag}"]', 409, f"{w.a} is not {w.flag}")


def g_amount(w: World) -> None:
    n = w.ask(f"{w.qty} int required min 1")
    if w.r.random() < 0.5:
        w.say(f"If {n} is more than the {w.a}'s {w.num} answer 409.", f"Answer 409 when the {w.a} has less {w.num} than {n}.")
        w.fail(f'{n} > {w.a}["{w.num}"]', 409, f"not enough {w.num}")
    else:
        w.say(f"If {w.num} plus {n} would go over {w.cap} answer 409.", f"The {w.a}'s {w.num} may not pass its {w.cap} this way: answer 409.")
        w.fail(f'{w.a}["{w.num}"] + {n} > {w.a}["{w.cap}"]', 409, f"over the {w.cap}")


def g_other(w: World) -> None:
    c = w.other()
    if w.r.random() < 0.5:
        w.say(f"If the {w.c} is not {w.cflag} answer 409.", f"A {w.c} that isn't {w.cflag} answers 409.")
        w.fail(f'not {c}["{w.cflag}"]', 409, f"{w.c} is not {w.cflag}")


def g_empty(w: World) -> None:
    w.say(f"If it has no {w.B.replace('_', ' ')} answer 400.", f"Answer 400 when the {w.a} has no {w.B.replace('_', ' ')}.")
    w.fail(f"not {w.children()}", 400, f"no {w.B}")


def g_full(w: World) -> None:
    s = w.r.choice(w.bst)
    w.say(f"If the {w.a} already has as many {s} {w.B} as its {w.cap} answer 409.",
          f"Answer 409 if the number of {s} {w.B} on the {w.a} has reached its {w.cap}.")
    rows = w.children()
    w.do(f'{s}_count = len([x for x in {rows} if x["state"] == "{s}"])')
    w.fail(f'{s}_count >= {w.a}["{w.cap}"]', 409, f"{w.a} is full")


def g_twice(w: World) -> None:
    w.other()
    w.say(f"If this {w.a} already has a {w.b} for that {w.c} answer 409.", f"The same {w.c} twice on one {w.a} answers 409.")
    w.fail(f'await db.find("{w.B}", {w.a}={w.a}["id"], {w.c}={w.c})', 409, f"{w.c} is already there")


def g_late(w: World) -> None:
    w.say(f"If {w.date} is set and before today answer 409.", f"Answer 409 when the {w.a}'s {w.date} has passed.")
    w.fail(f'{w.a}["{w.date}"] is not None and {w.a}["{w.date}"] < today()', 409, "too late")


def g_dates(w: World) -> None:
    a, b = w.ask("first_day date required"), w.ask("last_day date required")
    w.say(f"If {b} is not after {a} answer 400.", f"Answer 400 unless {b} is later than {a}.")
    w.fail(f"{b} <= {a}", 400, "the dates are the wrong way round")
    w.have.add("ordered")


def g_overlap(w: World) -> None:
    d = w.ask("day date required")
    w.say(f"If one of its {w.B} already has {w.bdate} on that day answer 409.", f"Two {w.B} on the same {w.bdate} answer 409.")
    w.fail(f'any(x["{w.bdate}"] == {d} for x in {w.children()})', 409, "that day is taken")


def g_unfinished(w: World) -> None:
    s = w.r.choice(w.bst)
    w.say(f"If any of its {w.B} is not {s} answer 409.", f"Every {w.b} must be {s}, otherwise answer 409.")
    w.fail(f'any(x["state"] != "{s}" for x in {w.children()})', 409, f"some {w.B} are not {s}")


def g_linked_full(w: World) -> None:
    """The limit is on the linked row, and what counts towards it hangs off other parents too."""
    c = w.other()
    s = w.r.choice(w.bst)
    w.say(f"If the {w.c} already has {w.most} or more {s} {w.B} answer 409.",
          f"Answer 409 when the number of {s} {w.B} of that {w.c}, on any {w.a}, has reached the {w.c}'s {w.most}.",
          f"A {w.c} can have at most {w.most} {s} {w.B}: one more answers 409.")
    w.do(f'{s}_rows = await db.find("{w.B}", {w.c}={w.c}, state="{s}")')
    w.fail(f'len({s}_rows) >= {c}["{w.most}"]', 409, f"{w.c} is full")


def g_twice_state(w: World) -> None:
    """Only some states count as a duplicate."""
    w.other()
    s, t = w.r.sample(w.bst, 2)
    if w.r.random() < 0.5:
        w.say(f"If that {w.c} already has a {w.b} on this {w.a} that is {s} or {t} answer 409.",
              f"A {w.c} with a {s} or {t} {w.b} on the {w.a} can't get another: answer 409.")
        w.do(f'same = await db.find("{w.B}", {w.a}={w.a}["id"], {w.c}={w.c})')
        w.fail(f'any(x["state"] in ("{s}", "{t}") for x in same)', 409, f"{w.c} is already there")
    else:
        w.say(f"If that {w.c} already has a {w.b} on this {w.a} that isn't {s} answer 409.", f"Unless it is {s}, an earlier {w.b} of the {w.c} on this {w.a} answers 409.")
        w.do(f'same = await db.find("{w.B}", {w.a}={w.a}["id"], {w.c}={w.c})')
        w.fail(f'any(x["state"] != "{s}" for x in same)', 409, f"{w.c} is already there")


def g_per_linked(w: World) -> None:
    w.other()
    w.say(f"One {w.c} can have at most {w.cap} {w.B} on this {w.a}; one more answers 409.",
          f"If the {w.c} already has {w.cap} {w.B} on the {w.a} answer 409.")
    w.do(f'mine = await db.find("{w.B}", {w.a}={w.a}["id"], {w.c}={w.c})')
    w.fail(f'len(mine) >= {w.a}["{w.cap}"]', 409, f"{w.c} has reached the {w.cap}")


def g_sum_full(w: World) -> None:
    n = w.ask(f"{w.qty} int required min 1")
    w.say(f"If the {w.qty} of all its {w.B} together plus {n} is more than its {w.cap} answer 409.",
          f"Answer 409 when {n} on top of the {w.qty} its {w.B} already have would go over the {w.a}'s {w.cap}.")
    w.fail(f'sum(x["{w.qty}"] for x in {w.children()}) + {n} > {w.a}["{w.cap}"]', 409, f"over the {w.cap}")


def clash(w: World, a: str, b: str) -> str:
    return f'any(not x["{w.off}"] and x["{w.begin}"] < {b} and {a} < x["{w.end}"] for x in {w.children()})'


def g_span(w: World) -> None:
    a, b = w.ask("first_day date required"), w.ask("last_day date required")
    w.say(f"If a {w.b} of the {w.a} that isn't {w.off} overlaps the time from {a} to {b} answer 409; one may start on the day another ends.",
          f"Answer 409 when {a} to {b} overlaps {w.begin} to {w.end} of one of its {w.B}, ignoring {w.off} ones. Touching ends don't overlap.")
    w.fail(clash(w, a, b), 409, "those days are taken")


# --- changes --------------------------------------------------------------------


def e_book(w: World) -> None:
    if not w.once("create"):
        return
    w.other()
    a, b = w.ask("first_day date required"), w.ask("last_day date required")
    w.say(f"Create a {w.b} for the {w.a} and {w.c} from {a} to {b} with {w.qty} = the number of days between them, 0 at least.",
          f"Add a {w.b} with that {w.c}, {w.begin} {a}, {w.end} {b}, and the days in between as {w.qty} (never below 0).")
    w.do(f'made = await db.insert("{w.B}", {w.a}={w.a}["id"], {w.c}={w.c}, {w.begin}={a}, {w.end}={b}, {w.qty}=max(0, ({b} - {a}).days))')
    w.have.add("made")


def e_put(w: World) -> None:
    """Add to the row that is there, or make it."""
    if not w.once("create"):
        return
    w.other()
    n = w.ask(f"{w.qty} int required min 1")
    w.say(f"Add {n} to the {w.qty} of the {w.a}'s {w.b} for that {w.c}, or create the {w.b} if there is none.",
          f"If it has no {w.b} for the {w.c} yet, create one with {n}; otherwise raise the {w.qty} of the existing one by {n}.")
    w.do(f'found = await db.find("{w.B}", {w.a}={w.a}["id"], {w.c}={w.c})', "if found:",
         f'    made = await db.update("{w.B}", found[0]["id"], {w.qty}=found[0]["{w.qty}"] + {n})', "else:",
         f'    made = await db.insert("{w.B}", {w.a}={w.a}["id"], {w.c}={w.c}, {w.qty}={n})')
    w.have.add("made")


def e_log(w: World) -> None:
    if not w.once("create") or not w.once("set:num"):
        return
    w.other()
    n = w.ask(f"{w.qty} int required min 1")
    up = w.r.random() < 0.5
    w.say(f"{'Add' if up else 'Subtract'} {n} {'to' if up else 'from'} {w.num}{'' if up else ' (0 at the lowest)'} and record it as a {w.b} with the {w.c} and the {w.qty}.")
    now = f'{w.a}["{w.num}"] + {n}' if up else f'max(0, {w.a}["{w.num}"] - {n})'
    w.do(f'await db.update("{w.A}", {w.a}["id"], {w.num}={now})', f'made = await db.insert("{w.B}", {w.a}={w.a}["id"], {w.c}={w.c}, {w.qty}={n})')


def e_pick(w: World) -> None:
    if not w.once("set:pick"):
        return
    by_sum = w.r.random() < 0.5
    what = f"the highest total {w.qty} in its {w.B}" if by_sum else f"the most {w.B} on this {w.a}"
    w.say(f"Set {w.pick} to the id of the {w.c} with {what}, or to null when there are no {w.B} or the first place is shared.",
          f"{w.pick} becomes the {w.c} with {what}. With a tie, or without {w.B}, it is null.")
    w.do("counts = {}", f"for x in {w.children()}:", f'    counts[x["{w.c}"]] = counts.get(x["{w.c}"], 0) + {f"""x["{w.qty}"]""" if by_sum else 1}',
         "best = max(counts.values(), default=0)", "leaders = [k for k, v in counts.items() if v == best]",
         f'await db.update("{w.A}", {w.a}["id"], {w.pick}=leaders[0] if len(leaders) == 1 else None)')


def e_take(w: World) -> None:
    """Like e_spread, but the answer says what was taken from where."""
    if not w.once("set:children") or not w.once("answer"):
        return
    n = w.ask(f"{w.qty} int required min 1")
    big = w.r.random() < 0.5
    w.say(f"Take {n} out of the {w.qty} of its {w.B}, starting with the {'fullest' if big else 'oldest'}, and answer 409 if they don't have enough together. "
          f"Return taken: one entry {{{w.b}, {w.qty}}} for each {w.b} something was taken from, with its id and how much.")
    w.fail(f'sum(x["{w.qty}"] for x in {w.children()}) < {n}', 409, f"not enough {w.qty}")
    order = f'sorted({w.B}, key=lambda x: (-x["{w.qty}"], x["id"]))' if big else w.B
    w.do(f"left, taken = {n}, []", f"for x in {order}:", f'    part = min(left, x["{w.qty}"])', "    if part == 0:", "        continue",
         f'    await db.update("{w.B}", x["id"], {w.qty}=x["{w.qty}"] - part)', f'    taken.append({{"{w.b}": x["id"], "{w.qty}": part}})', "    left -= part")


def e_status(w: World) -> None:
    if not w.once("set:status"):
        return
    s = w.r.choice(w.st)
    w.say(f"Set status to {s}.", f"The {w.a} becomes {s}.", f"Mark the {w.a} as {s}.")
    w.do(f'await db.update("{w.A}", {w.a}["id"], status="{s}")')


def e_flag(w: World) -> None:
    if not w.once("set:flag"):
        return
    v = w.r.random() < 0.5
    w.say(f"Set {w.flag} to {str(v).lower()}.", f"The {w.a} is {'now' if v else 'no longer'} {w.flag}.")
    w.do(f'await db.update("{w.A}", {w.a}["id"], {w.flag}={v})')


def e_add(w: World) -> None:
    if not w.once("set:num"):
        return
    k = w.r.random()
    if k < 0.4:
        n = w.ask(f"{w.qty} int required min 1")
        w.say(f"Add {n} to {w.num}.", f"Raise the {w.a}'s {w.num} by {n}.")
        w.do(f'await db.update("{w.A}", {w.a}["id"], {w.num}={w.a}["{w.num}"] + {n})')
    elif k < 0.7:
        n = w.ask(f"{w.qty} int required min 1")
        w.say(f"Take {n} off {w.num}, but never below 0.", f"Lower {w.num} by {n}, stopping at 0.")
        w.do(f'await db.update("{w.A}", {w.a}["id"], {w.num}=max(0, {w.a}["{w.num}"] - {n}))')
    else:
        w.say(f"Add one to {w.num}.", f"{w.num} goes up by 1.")
        w.do(f'await db.update("{w.A}", {w.a}["id"], {w.num}={w.a}["{w.num}"] + 1)')


def e_children(w: World) -> None:
    if not w.once("set:children"):
        return
    s, t = w.r.sample(w.bst, 2)
    w.say(f"Every {w.b} of it that is {s} becomes {t}.", f"Set the state of its {s} {w.B} to {t}.")
    w.do(f"for x in {w.children()}:", f'    if x["state"] == "{s}":', f'        await db.update("{w.B}", x["id"], state="{t}")')


def e_stock(w: World) -> None:
    if not w.once("set:stock"):
        return
    rows = w.children()
    if w.r.random() < 0.6:
        w.say(f"If any {w.c} has less {w.stock} than the {w.b}'s {w.qty} answer 409 and change nothing. "
              f"Take each {w.qty} out of the {w.c}'s {w.stock}.",
              f"For each of its {w.B}, lower the {w.c}'s {w.stock} by the {w.qty}. If a {w.c} doesn't have enough answer 409 and change nothing.")
        w.do(f"for x in {rows}:", f'    item = await db.get("{w.C}", x["{w.c}"])', f'    if item["{w.stock}"] < x["{w.qty}"]:',
             f'        raise Fail(409, "not enough {w.stock}")',
             f'    await db.update("{w.C}", item["id"], {w.stock}=item["{w.stock}"] - x["{w.qty}"])')
    else:
        w.say(f"Give each {w.b}'s {w.qty} back to its {w.c}'s {w.stock}.", f"For each of its {w.B}, add the {w.qty} to the {w.c}'s {w.stock}.")
        w.do(f"for x in {rows}:", f'    item = await db.get("{w.C}", x["{w.c}"])',
             f'    await db.update("{w.C}", item["id"], {w.stock}=item["{w.stock}"] + x["{w.qty}"])')


def e_total(w: World) -> None:
    if not w.once("set:num"):
        return
    rows = w.children()
    w.say(f"Set {w.num} to the sum of {w.qty} times the {w.c}'s {w.price} over its {w.B}.",
          f"{w.num} becomes the total of {w.price} times {w.qty} for all its {w.B}.")
    w.do("total = 0", f"for x in {rows}:", f'    item = await db.get("{w.C}", x["{w.c}"])', f'    total += x["{w.qty}"] * item["{w.price}"]',
         f'await db.update("{w.A}", {w.a}["id"], {w.num}=total)')


def e_create(w: World) -> None:
    if not w.once("create"):
        return
    c = w.other()
    n = w.ask(f"{w.qty} int required min 1")
    s = w.r.choice(w.bst)
    k = w.r.random()
    if k < 0.35:
        w.say(f"Take {n} out of the {w.c}'s {w.stock}; if there isn't enough answer 409.",
              f"If the {w.c}'s {w.stock} is less than {n} answer 409, otherwise lower it by {n}.")
        w.fail(f'{c}["{w.stock}"] < {n}', 409, f"not enough {w.stock}")
        w.do(f'await db.update("{w.C}", {w.c}, {w.stock}={c}["{w.stock}"] - {n})')
    if k > 0.7:
        w.say(f"If the {w.a} already has a {w.b} for this {w.c}, add {n} to its {w.qty}, otherwise create one with that {w.qty}.")
        w.do(f'found = await db.find("{w.B}", {w.a}={w.a}["id"], {w.c}={w.c})', "if found:",
             f'    made = await db.update("{w.B}", found[0]["id"], {w.qty}=found[0]["{w.qty}"] + {n})', "else:",
             f'    made = await db.insert("{w.B}", {w.a}={w.a}["id"], {w.c}={w.c}, {w.qty}={n})')
    else:
        w.say(f"Create a {s} {w.b} for this {w.a} and {w.c} with that {w.qty}.",
              f"Add a {w.b} with the {w.c}, the {w.qty} and state {s}.")
        w.do(f'made = await db.insert("{w.B}", {w.a}={w.a}["id"], {w.c}={w.c}, {w.qty}={n}, state="{s}")')
    w.have.add("made")


def e_choose(w: World) -> None:
    """The new row's state depends on how full the parent is."""
    if not w.once("create"):
        return
    w.other()
    s, t = w.r.sample(w.bst, 2)
    w.say(f"Create a {w.b} for the {w.c}: {s} while the {w.a} has fewer {s} {w.B} than its {w.cap}, otherwise {t}.",
          f"Add a {w.b} for that {w.c}. It is {s} if there are fewer than {w.cap} {s} {w.B} on the {w.a}, else {t}.")
    w.do(f'taken = await db.find("{w.B}", {w.a}={w.a}["id"], state="{s}")', f'state = "{s}" if len(taken) < {w.a}["{w.cap}"] else "{t}"',
         f'made = await db.insert("{w.B}", {w.a}={w.a}["id"], {w.c}={w.c}, state=state)')
    w.have.add("made")


def e_oldest(w: World) -> None:
    if not w.once("set:children"):
        return
    s, t = w.r.sample(w.bst, 2)
    w.say(f"The oldest {s} {w.b} of the {w.a}, if there is one, becomes {t}.", f"If it has {s} {w.B}, the one with the lowest id becomes {t}.")
    w.do(f'line = await db.find("{w.B}", {w.a}={w.a}["id"], state="{s}")', "if line:", f'    await db.update("{w.B}", line[0]["id"], state="{t}")')


def e_reach(w: World) -> None:
    if not w.once("set:num") or not w.once("set:status"):
        return
    n = w.ask(f"{w.qty} int required min 1")
    s = w.r.choice(w.st)
    w.say(f"Add {n} to {w.num}. When {w.num} reaches {w.cap} set status to {s}.", f"{w.num} grows by {n}. At {w.cap} or more the {w.a} becomes {s}.")
    w.do(f'now = {w.a}["{w.num}"] + {n}', f'await db.update("{w.A}", {w.a}["id"], {w.num}=now)', f'if now >= {w.a}["{w.cap}"]:',
         f'    await db.update("{w.A}", {w.a}["id"], status="{s}")')


def e_move(w: World) -> None:
    if not w.once("set:num"):
        return
    t = w.ask("target int required")
    n = w.ask(f"{w.qty} int required min 1")
    w.say(f"target is the id of another {w.a}: if it doesn't exist answer 404, if it is the same {w.a} answer 400. If {w.num} is less than {n} "
          f"answer 409. Move {n} {w.num} from this {w.a} to the target.")
    w.do(f'receiver = await db.get("{w.A}", {t})')
    w.fail("receiver is None", 404, f"no such {w.a}")
    w.fail(f'{t} == {w.a}["id"]', 400, "same one")
    w.fail(f'{w.a}["{w.num}"] < {n}', 409, f"not enough {w.num}")
    w.do(f'await db.update("{w.A}", {w.a}["id"], {w.num}={w.a}["{w.num}"] - {n})',
         f'await db.update("{w.A}", {t}, {w.num}=receiver["{w.num}"] + {n})')


def e_today(w: World) -> None:
    if not w.once("set:date"):
        return
    k = w.r.choice([0, 0, 7, 14, 30])
    w.say(f"Set {w.date} to {f'{k} days from today' if k else 'today'}.", f"{w.date} becomes {f'today plus {k} days' if k else 'the current day'}.")
    w.do(f'await db.update("{w.A}", {w.a}["id"], {w.date}=today(){f" + timedelta(days={k})" if k else ""})')


def e_clear(w: World) -> None:
    if not w.once("set:children"):
        return
    s = w.r.choice(w.bst)
    w.say(f"Delete its {s} {w.B}.", f"Remove every {w.b} of it that is {s}.")
    w.do(f'for x in await db.find("{w.B}", {w.a}={w.a}["id"], state="{s}"):', f'    await db.delete("{w.B}", x["id"])')


def g_two(w: World) -> None:
    s = w.r.choice(w.st)
    w.say(f"If the {w.a} is {w.flag} or its status is {s} answer 409.", f"A {w.a} that is {w.flag} or {s} answers 409.")
    w.fail(f'{w.a}["{w.flag}"] or {w.a}["status"] == "{s}"', 409, f"{w.a} is {w.flag} or {s}")


def g_belongs(w: World) -> None:
    """An input that names a row of the parent's own."""
    x = w.ask(f"{w.b} int required")
    if not w.once("belongs"):
        return
    w.say(f"If the {w.b} does not exist or belongs to another {w.a} answer 404.", f"Answer 404 unless {x} is the id of a {w.b} of this {w.a}.")
    w.do(f'the_{w.b} = await db.get("{w.B}", {x})')
    w.fail(f'the_{w.b} is None or the_{w.b}["{w.a}"] != {w.a}["id"]', 404, f"no such {w.b} here")
    if w.once("set:children") and w.r.random() < 0.8:
        s = w.r.choice(w.bst)
        w.say(f"Set that {w.b}'s state to {s}.", f"The {w.b} becomes {s}.")
        w.do(f'await db.update("{w.B}", {x}, state="{s}")')


def e_was(w: World) -> None:
    """What happens depends on how the row was before."""
    if not w.once("set:status") or not w.once("set:stock"):
        return
    s, t = w.r.sample(w.st, 2)
    rows = w.children()
    w.say(f"If it was {s}, put each {w.b}'s {w.qty} back into the {w.c}'s {w.stock}. Set status to {t}.",
          f"Set status to {t}. A {w.a} that was {s} also gives the {w.qty} of its {w.B} back to each {w.c}'s {w.stock}.")
    w.do(f'if {w.a}["status"] == "{s}":', f"    for x in {rows}:", f'        item = await db.get("{w.C}", x["{w.c}"])',
         f'        await db.update("{w.C}", item["id"], {w.stock}=item["{w.stock}"] + x["{w.qty}"])',
         f'await db.update("{w.A}", {w.a}["id"], status="{t}")')


def e_spread(w: World) -> None:
    """Take an amount from several rows in turn."""
    if not w.once("set:children"):
        return
    n = w.ask(f"{w.qty} int required min 1")
    big = w.r.random() < 0.5
    w.say(f"If its {w.B} hold less than {n} {w.qty} in total answer 409. Take {n} from them, {'the largest' if big else 'the oldest'} first, "
          f"until it is covered.")
    w.fail(f'sum(x["{w.qty}"] for x in {w.children()}) < {n}', 409, f"not enough {w.qty}")
    order = f'sorted({w.B}, key=lambda x: (-x["{w.qty}"], x["id"]))' if big else w.B
    w.do(f"left = {n}", f"for x in {order}:", f'    part = min(left, x["{w.qty}"])', "    if part == 0:", "        continue",
         f'    await db.update("{w.B}", x["id"], {w.qty}=x["{w.qty}"] - part)', "    left -= part")


def e_when(w: World) -> None:
    if not w.once("set:flag"):
        return
    n = w.ask("score int required min 0")
    lim = w.r.choice([2, 3, 5, 10])
    if w.once("set:num"):
        w.say(f"Store the {n} in {w.num}. Set {w.flag} to true when it is {lim} or more and to false otherwise.")
        w.do(f'await db.update("{w.A}", {w.a}["id"], {w.num}={n}, {w.flag}={n} >= {lim})')
    else:
        w.say(f"{w.flag} becomes true if {n} is above {lim}, else false.")
        w.do(f'await db.update("{w.A}", {w.a}["id"], {w.flag}={n} > {lim})')


# --- rules about a child row: its parent, its siblings, its item ---------------------


def b_parent(w: World) -> str:
    if w.once("parent"):
        w.do(f'{w.a} = await db.get("{w.A}", {w.b}["{w.a}"])')
    return w.a


def b_item(w: World) -> str:
    if w.once("item"):
        w.do(f'{w.c} = await db.get("{w.C}", {w.b}["{w.c}"])')
    return w.c


def bg_state(w: World) -> None:
    s = w.r.choice(w.bst)
    if w.r.random() < 0.5:
        w.say(f"If the {w.b} is already {s} answer 409.", f"If it is {s} answer 409.")
        w.fail(f'{w.b}["state"] == "{s}"', 409, f"{w.b} is {s}")
    else:
        w.say(f"Only a {s} {w.b} is allowed, anything else is 409.", f"If it is not {s} answer 409.")
        w.fail(f'{w.b}["state"] != "{s}"', 409, f"{w.b} is not {s}")


def bg_parent(w: World) -> None:
    if w.r.random() < 0.5:
        w.say(f"If its {w.a} is {w.flag} answer 409.", f"When the {w.a} it belongs to is {w.flag} answer 409.")
        w.fail(f'{b_parent(w)}["{w.flag}"]', 409, f"{w.a} is {w.flag}")
    else:
        s = w.r.choice(w.st)
        w.say(f"If its {w.a} is not {s} answer 409.", f"The {w.a} of the {w.b} has to be {s}, otherwise answer 409.")
        w.fail(f'{b_parent(w)}["status"] != "{s}"', 409, f"{w.a} is not {s}")


def bg_item(w: World) -> None:
    w.say(f"If the {w.c}'s {w.stock} is less than the {w.b}'s {w.qty} answer 409.")
    w.fail(f'{b_item(w)}["{w.stock}"] < {w.b}["{w.qty}"]', 409, f"not enough {w.stock}")


def bg_day(w: World) -> None:
    w.say(f"If its {w.bdate} is today or earlier answer 409.", f"Answer 409 unless its {w.bdate} is after today.")
    w.fail(f'{w.b}["{w.bdate}"] is None or {w.b}["{w.bdate}"] <= today()', 409, "too late")


def bg_prior(w: World) -> None:
    s = w.r.choice(w.bst)
    w.say(f"If it has a {w.prior} and that {w.b} is not {s} answer 409.", f"When {w.prior} is set, the {w.b} it names must be {s}, otherwise answer 409.")
    w.do(f'if {w.b}["{w.prior}"] is not None:', f'    earlier = await db.get("{w.B}", {w.b}["{w.prior}"])')
    w.fail(f'earlier["state"] != "{s}"', 409, f"{w.prior} is not {s}", "    ")


def bg_off(w: World) -> None:
    w.say(f"If it is {w.off} answer 409.", f"A {w.off} {w.b} answers 409.")
    w.fail(f'{w.b}["{w.off}"]', 409, f"{w.b} is {w.off}")


def be_off(w: World) -> None:
    if not w.once("b:off"):
        return
    w.say(f"Set {w.off} to true.", f"The {w.b} is now {w.off}.")
    w.do(f'await db.update("{w.B}", {w.b}["id"], {w.off}=True)')


def be_mark(w: World) -> None:
    if not w.once("b:mark"):
        return
    if w.r.random() < 0.5:
        n, top = w.ask("score int required min 0"), w.r.choice([5, 10])
        w.say(f"score may be {top} at most, more answers 400. Store it as {w.mark}.")
        w.fail(f"{n} > {top}", 400, "score is too high")
        w.do(f'await db.update("{w.B}", {w.b}["id"], {w.mark}={n})')
    else:
        w.say(f"Clear its {w.mark}.", f"{w.mark} becomes null again.")
        w.do(f'await db.update("{w.B}", {w.b}["id"], {w.mark}=None)')


def be_state(w: World) -> None:
    if not w.once("b:state"):
        return
    s = w.r.choice(w.bst)
    w.say(f"Set state to {s}.", f"The {w.b} becomes {s}.")
    w.do(f'await db.update("{w.B}", {w.b}["id"], state="{s}")')


def be_next(w: World) -> None:
    if not w.once("b:state"):
        return
    s, t, u = w.r.sample(w.bst, 3)
    w.say(f"Set state to {t}. If it was {s}, the oldest {u} {w.b} of the same {w.a} becomes {s}.",
          f"The {w.b} becomes {t}. When it was {s} before, the {u} {w.b} with the lowest id in that {w.a} takes over as {s}.")
    w.do(f'await db.update("{w.B}", {w.b}["id"], state="{t}")', f'if {w.b}["state"] == "{s}":',
         f'    line = await db.find("{w.B}", {w.a}={w.b}["{w.a}"], state="{u}")', "    if line:",
         f'        await db.update("{w.B}", line[0]["id"], state="{s}")')


def be_count(w: World) -> None:
    if not w.once("a:num"):
        return
    up = w.r.random() < 0.6
    w.say(f"{'Add' if up else 'Take'} its {w.qty} {'to' if up else 'off'} the {w.a}'s {w.num}{'' if up else ', never below 0'}.")
    a = b_parent(w)
    now = f'{a}["{w.num}"] + {w.b}["{w.qty}"]' if up else f'max(0, {a}["{w.num}"] - {w.b}["{w.qty}"])'
    w.do(f'await db.update("{w.A}", {a}["id"], {w.num}={now})')


def be_item(w: World) -> None:
    if not w.once("c:stock"):
        return
    w.say(f"Give its {w.qty} back to the {w.c}'s {w.stock}.", f"Raise the {w.stock} of its {w.c} by the {w.qty}.")
    c = b_item(w)
    w.do(f'await db.update("{w.C}", {c}["id"], {w.stock}={c}["{w.stock}"] + {w.b}["{w.qty}"])')


def be_store(w: World) -> None:
    if not w.once("b:qty"):
        return
    n = w.ask(f"{w.qty} int required min 0")
    w.say(f"Store the {n}.", f"Set its {w.qty} to the one given.")
    w.do(f'await db.update("{w.B}", {w.b}["id"], {w.qty}={n})')


def be_all(w: World) -> None:
    if not w.once("b:state") or not w.once("a:status"):
        return
    s, t = w.r.choice(w.bst), w.r.choice(w.st)
    w.say(f"Set state to {s}. When every {w.b} of its {w.a} is {s}, that {w.a}'s status becomes {t}.")
    w.do(f'await db.update("{w.B}", {w.b}["id"], state="{s}")', f'group = await db.find("{w.B}", {w.a}={w.b}["{w.a}"])',
         f'if all(x["state"] == "{s}" for x in group):', f'    await db.update("{w.A}", {w.b}["{w.a}"], status="{t}")')


def bq_details(w: World) -> None:
    w.say(f"Return {w.a} (its {w.a}'s {w.name}), {w.c} (its {w.c}'s {w.cname}) and total ({w.qty} times the {w.c}'s {w.price}).")
    a, c = b_parent(w), b_item(w)
    w.do(f'return {{"{w.a}": {a}["{w.name}"], "{w.c}": {c}["{w.cname}"], "total": {w.b}["{w.qty}"] * {c}["{w.price}"]}}')


def bq_place(w: World) -> None:
    s = w.r.choice(w.bst)
    w.say(f"Return ahead: how many {s} {w.B} of the same {w.a} have a lower id than this one.")
    w.do(f'group = await db.find("{w.B}", {w.a}={w.b}["{w.a}"], state="{s}")', f'return {{"ahead": len([x for x in group if x["id"] < {w.b}["id"]])}}')


B_GUARDS = [bg_state, bg_state, bg_parent, bg_parent, bg_item, bg_day, bg_prior, bg_prior, bg_off]
B_EFFECTS = [be_off, be_mark, be_state, be_next, be_next, be_count, be_item, be_store, be_all]


def child(w: World) -> None:
    for g in w.r.sample(B_GUARDS, w.r.choice([0, 1, 1, 2])):
        g(w)
    for e in w.r.sample(B_EFFECTS, w.r.choice([1, 2, 2, 3])):
        e(w)
    if w.r.random() < 0.2:
        w.say(f"Return the {w.a} it belongs to.")
        w.do(f"return {b_parent(w)}")
    elif w.r.random() < 0.25:
        s = w.r.choice(w.bst)
        w.say(f"Return {w.b} (its id) and {s} (how many {w.B} of its {w.a} are {s} now).")
        w.do(f'group = await db.find("{w.B}", {w.a}={w.b}["{w.a}"], state="{s}")', f'return {{"{w.b}": {w.b}["id"], "{s}": len(group)}}')
    else:
        w.say(f"Return the {w.b}.", f"Answer with the {w.b}.")
        w.do(f"return {w.b}")


GUARDS = [g_twice_state, g_twice_state, g_per_linked, g_linked_full, g_linked_full, g_sum_full, g_span, g_two, g_belongs, g_status, g_status, g_flag, g_amount, g_other, g_empty, g_full, g_twice, g_late, g_dates, g_overlap, g_unfinished]
EFFECTS = [e_book, e_put, e_put, e_log, e_pick, e_pick, e_take, e_was, e_was, e_spread, e_when, e_status, e_status, e_flag, e_add, e_add, e_children, e_stock, e_stock, e_total, e_create, e_create, e_choose, e_oldest, e_reach,
           e_move, e_today, e_clear]


def action(w: World) -> None:
    for g in w.r.sample(GUARDS, w.r.choice([0, 1, 1, 2, 2, 3])):
        g(w)
    for e in w.r.sample(EFFECTS, w.r.choice([1, 1, 2, 2, 3])):
        e(w)
    if "ordered" in w.have and w.r.random() < 0.8 and w.once("set:num"):
        w.say(f"Set {w.num} to the number of days between the two dates times {w.cap}.")
        w.do(f'await db.update("{w.A}", {w.a}["id"], {w.num}=(last_day - first_day).days * {w.a}["{w.cap}"])')
    if "answer" in w.have:
        w.do('return {"taken": taken}')
    elif "made" in w.have and w.r.random() < 0.75:
        w.say(f"Return the {w.b}.", f"Answer with the new or changed {w.b}.")
        w.do("return made")
    elif w.r.random() < 0.15 and "children" in w.have:
        w.say(f"Return {w.a} (its id) and {w.B} (how many it has).")
        w.do(f'return {{"{w.a}": {w.a}["id"], "{w.B}": len({w.B})}}')
    else:
        w.say(f"Return the {w.a}.", f"Answer with the {w.a}.")
        w.do(f"return {w.a}")


# --- questions --------------------------------------------------------------------


def q_states(w: World) -> None:
    w.say(f"Return one number per state of its {w.B}: {', '.join(w.bst)}. A state without {w.B} counts 0.")
    w.do(f"counts = {{{', '.join(f'{chr(34)}{s}{chr(34)}: 0' for s in w.bst)}}}", f"for x in {w.children()}:", '    counts[x["state"]] += 1',
         "return counts")


def q_sum(w: World) -> None:
    s = w.r.choice(w.bst)
    w.say(f"Return {w.qty} (the sum of {w.qty} over its {s} {w.B}) and left ({w.cap} minus that sum, never below 0).")
    w.do(f'used = sum(x["{w.qty}"] for x in {w.children()} if x["state"] == "{s}")',
         f'return {{"{w.qty}": used, "left": max(0, {w.a}["{w.cap}"] - used)}}')


def q_average(w: World) -> None:
    none = w.r.choice(["0", "null"])
    w.say(f"Return count (how many {w.B} it has) and average (their average {w.qty}, rounded down, {none} when there are none).")
    rows = w.children()
    w.do(f"if not {rows}:", f'    return {{"count": 0, "average": {"0" if none == "0" else "None"}}}',
         f'return {{"count": len({rows}), "average": sum(x["{w.qty}"] for x in {rows}) // len({rows})}}')


def q_list(w: World) -> None:
    s = w.r.choice(w.bst)
    down = w.r.random() < 0.5
    w.say(f"List its {s} {w.B}, {'largest' if down else 'smallest'} {w.qty} first.",
          f"Return the {w.a}'s {w.B} that are {s}, ordered by {w.qty} from {'high to low' if down else 'low to high'}.")
    w.do(f'rows = await db.find("{w.B}", {w.a}={w.a}["id"], state="{s}")',
         f'return sorted(rows, key=lambda x: {"-" if down else ""}x["{w.qty}"])')


def q_join(w: World) -> None:
    w.say(f"For each of its {w.B} in id order return {w.c} (the {w.c}'s {w.cname}), {w.qty}, and total ({w.qty} times the {w.c}'s {w.price}).")
    w.do("answer = []", f"for x in {w.children()}:", f'    item = await db.get("{w.C}", x["{w.c}"])',
         f'    answer.append({{"{w.c}": item["{w.cname}"], "{w.qty}": x["{w.qty}"], "total": x["{w.qty}"] * item["{w.price}"]}})', "return answer")


def q_biggest(w: World) -> None:
    w.say(f"Return {w.b}: the {w.b} of this {w.a} with the most {w.qty}, the lowest id on a tie, or null when it has none.")
    rows = w.children()
    w.do(f'best = max({rows}, key=lambda x: (x["{w.qty}"], -x["id"])) if {rows} else None', f'return {{"{w.b}": best}}')


def qa_over(w: World) -> None:
    n = w.ask("least int required min 0")
    down = w.r.random() < 0.5
    w.say(f"List the {w.A} with {w.num} of {n} or more, {'highest' if down else 'lowest'} first.",
          f"Return every {w.a} whose {w.num} is at least {n}, sorted by {w.num} {'descending' if down else 'ascending'}.")
    w.do(f'rows = [x for x in await db.find("{w.A}") if x["{w.num}"] >= {n}]',
         f'return sorted(rows, key=lambda x: x["{w.num}"]{", reverse=True" if down else ""})')


def qa_each(w: World) -> None:
    skip = w.r.random() < 0.4
    w.say(f"For each {w.a} in id order return {w.a} (its id), {w.name}, and {w.qty} (the sum of {w.qty} over its {w.B})."
          + (f" Leave out {w.A} without {w.B}." if skip else ""))
    w.do("answer = []", f'for {w.a} in await db.find("{w.A}"):', f'    rows = await db.find("{w.B}", {w.a}={w.a}["id"])',
         *(["    if not rows:", "        continue"] if skip else []),
         f'    answer.append({{"{w.a}": {w.a}["id"], "{w.name}": {w.a}["{w.name}"], "{w.qty}": sum(x["{w.qty}"] for x in rows)}})', "return answer")


def qa_top(w: World) -> None:
    w.say(f"Rank the {w.C} by how many {w.B} use them, most first, the lower id first on a tie. Return {w.c} (its id) and {w.B} (the number) for each.")
    w.do("answer = []", f'for item in await db.find("{w.C}"):', f'    rows = await db.find("{w.B}", {w.c}=item["id"])',
         f'    answer.append({{"{w.c}": item["id"], "{w.B}": len(rows)}})', f'return sorted(answer, key=lambda x: (-x["{w.B}"], x["{w.c}"]))')


def qa_late(w: World) -> None:
    s = w.r.choice(w.st)
    w.say(f"List the {w.A} that are not {s} and whose {w.date} is before today, earliest first.",
          f"Return every {w.a} with a {w.date} in the past that isn't {s}, sorted by {w.date}.")
    w.do(f'rows = [x for x in await db.find("{w.A}") if x["status"] != "{s}" and x["{w.date}"] is not None and x["{w.date}"] < today()]',
         f'return sorted(rows, key=lambda x: x["{w.date}"])')


def qa_totals(w: World) -> None:
    w.say(f"Return {w.A} (how many there are), {w.flag} (how many are {w.flag}), and {w.num} (the sum of {w.num} over all of them).")
    w.do(f'rows = await db.find("{w.A}")', f'return {{"{w.A}": len(rows), "{w.flag}": len([x for x in rows if x["{w.flag}"]]), '
         f'"{w.num}": sum(x["{w.num}"] for x in rows)}}')


def qa_find(w: World) -> None:
    t = w.ask("text text required")
    w.say(f"List the {w.A} whose {w.name} contains {t}, ignoring upper and lower case, ordered by {w.name}.")
    w.do(f'rows = [x for x in await db.find("{w.A}") if {t}.lower() in x["{w.name}"].lower()]', f'return sorted(rows, key=lambda x: x["{w.name}"])')


def q_most(w: World) -> None:
    """A winner that only counts when nobody ties with it."""
    w.say(f"Return {w.c}: the id of the {w.c} that appears in the most of its {w.B}. It is null when there are no {w.B} or two {w.C} are tied.")
    w.do("counts = {}", f"for x in {w.children()}:", f'    counts[x["{w.c}"]] = counts.get(x["{w.c}"], 0) + 1', "best = max(counts.values(), default=0)",
         "leaders = [k for k, v in counts.items() if v == best]", f'return {{"{w.c}": leaders[0] if len(leaders) == 1 else None}}')


def q_percent(w: World) -> None:
    s = w.r.choice(w.bst)
    w.say(f"Return percent: the {w.qty} of its {s} {w.B} as a whole percent of the {w.qty} of all its {w.B}, rounded down, 0 when that is nothing.")
    w.do(f'every = sum(x["{w.qty}"] for x in {w.children()})', f'part = sum(x["{w.qty}"] for x in {w.B} if x["state"] == "{s}")',
         'return {"percent": part * 100 // every if every else 0}')


def qa_tally(w: World) -> None:
    s = w.r.choice(w.bst)
    w.say(f"Return one entry {{{w.a}, {w.name}, {s}}} per {w.flag} {w.a}: {w.a} is its id and {s} is how many {s} {w.B} it has. "
          f"Most first, then by {w.name}.")
    w.do("answer = []", f'for {w.a} in await db.find("{w.A}", {w.flag}=True):', f'    rows = await db.find("{w.B}", {w.a}={w.a}["id"], state="{s}")',
         f'    answer.append({{"{w.a}": {w.a}["id"], "{w.name}": {w.a}["{w.name}"], "{s}": len(rows)}})',
         f'return sorted(answer, key=lambda x: (-x["{s}"], x["{w.name}"]))')


def q_marks(w: World) -> None:
    none = w.r.choice(["0", "null"])
    live = w.r.random() < 0.5
    w.say(f"Return average (the average {w.mark} of its {w.B}{f' that are not {w.off}' if live else ''}, leaving out those without one, {none} when "
          f"none has one) and {w.mark} (how many have one).")
    cond = f'x["{w.mark}"] is not None' + (f' and not x["{w.off}"]' if live else "")
    w.do(f'marks = [x["{w.mark}"] for x in {w.children()} if {cond}]',
         f'return {{"average": sum(marks) / len(marks) if marks else {"0" if none == "0" else "None"}, "{w.mark}": len(marks)}}')


def q_spans(w: World) -> None:
    w.say(f"Return days (all days between {w.begin} and {w.end} of its {w.B}, added up) and {w.qty} (their total {w.qty}). {w.off.capitalize()} {w.B} don't count.",
          f"Return days and {w.qty} over the {w.B} that aren't {w.off}: the total number of days from {w.begin} to {w.end}, and the total {w.qty}.")
    w.do(f'live = [x for x in {w.children()} if not x["{w.off}"]]',
         f'return {{"days": sum((x["{w.end}"] - x["{w.begin}"]).days for x in live), "{w.qty}": sum(x["{w.qty}"] for x in live)}}')


def q_groups(w: World) -> None:
    """One entry per linked row, zero included."""
    ranked = w.r.random() < 0.6
    w.say(f"For every {w.c}{', most first and then by ' + w.cname + ',' if ranked else ', in id order,'} return {w.c} (its id), {w.cname} and {w.B} "
          f"(how many {w.B} of this {w.a} have it, 0 included).",
          f"Return one entry {{{w.c}, {w.cname}, {w.B}}} per {w.c}, also those without any: the id, the {w.cname} and the number of {w.B} it has on this {w.a}. "
          + (f"Highest number first, ties by {w.cname}." if ranked else "Lowest id first."))
    w.do("answer = []", f'for item in await db.find("{w.C}"):', f'    rows = await db.find("{w.B}", {w.a}={w.a}["id"], {w.c}=item["id"])',
         f'    answer.append({{"{w.c}": item["id"], "{w.cname}": item["{w.cname}"], "{w.B}": len(rows)}})',
         f'return sorted(answer, key=lambda x: (-x["{w.B}"], x["{w.cname}"]))' if ranked else "return answer")


def qa_linked(w: World) -> None:
    w.say(f"List the {w.C} whose {w.B} have less {w.qty} in total than the {w.c}'s {w.most}. Return {w.c} (its id), {w.qty} (that total) and "
          f"missing (the difference), most missing first, then by id.")
    w.do("answer = []", f'for item in await db.find("{w.C}"):', f'    total = sum(x["{w.qty}"] for x in await db.find("{w.B}", {w.c}=item["id"]))',
         f'    if total < item["{w.most}"]:', f'        answer.append({{"{w.c}": item["id"], "{w.qty}": total, "missing": item["{w.most}"] - total}})',
         f'return sorted(answer, key=lambda x: (-x["missing"], x["{w.c}"]))')


ONE = [q_marks, q_marks, q_spans, q_spans, q_groups, q_most, q_percent, q_states, q_sum, q_average, q_list, q_join, q_join, q_biggest]
ALL = [qa_linked, qa_linked, qa_tally, qa_tally, qa_over, qa_each, qa_each, qa_top, qa_late, qa_totals, qa_find]


# --- shared calculations -------------------------------------------------------------


def h_total(w: World) -> None:
    pct, floor = w.r.choice([5, 10, 15, 20, 25]), w.r.choice([10, 20, 50])
    rows = w.children()
    w.say(f"Add up {w.qty} times the {w.c}'s {w.price} over the {w.a}'s {w.B}.", f"Sum {w.price} times {w.qty} for every {w.b} of the {w.a}.")
    w.do("total = 0", f"for x in {rows}:", f'    item = await db.get("{w.C}", x["{w.c}"])', f'    total += item["{w.price}"] * x["{w.qty}"]')
    if w.r.random() < 0.6:
        w.say(f"If that is more than {floor}, take {pct} percent off, rounded down.", f"Above {floor} it drops by {pct} percent; round down.")
        w.do(f"if total > {floor}:", f"    total = total * {100 - pct} // 100")
    w.say("Return the number.", "Return the result.")
    w.do("return total")


def h_tier(w: World) -> None:
    n = w.ask(f"{w.qty} int required min 0")
    lo, hi = sorted(w.r.sample([2, 5, 10, 20], 2))
    x, y, z = w.r.sample([1, 2, 3, 4, 5, 8], 3)
    w.say(f"Returns {x} for {n} up to {lo}, {y} up to {hi}, and {z} above that.")
    w.do(f"if {n} <= {lo}:", f"    return {x}", f"if {n} <= {hi}:", f"    return {y}", f"return {z}")


def h_free(w: World) -> None:
    s = w.r.choice(w.bst)
    w.say(f"Returns {w.cap} minus the number of {s} {w.B} the {w.a} has, never below 0.")
    w.do(f'taken = await db.find("{w.B}", {w.a}={w.a}["id"], state="{s}")', f'return max(0, {w.a}["{w.cap}"] - len(taken))')


def h_days(w: World) -> None:
    w.say(f"Returns how many days the {w.a}'s {w.date} is in the past, 0 when it is not in the past or not set.")
    w.do(f'if {w.a}["{w.date}"] is None:', "    return 0", f'return max(0, (today() - {w.a}["{w.date}"]).days)')


def h_percent(w: World) -> None:
    s = w.r.choice(w.bst)
    w.say(f"Returns how much of the {w.a} is {s} as a whole percent: {w.qty} of its {s} {w.B} divided by {w.qty} of all of them, rounded down. "
          f"Without any it is 0.")
    w.do(f'every = sum(x["{w.qty}"] for x in {w.children()})', "if every == 0:", "    return 0",
         f'return sum(x["{w.qty}"] for x in {w.B} if x["state"] == "{s}") * 100 // every')


def h_clear(w: World) -> None:
    s = w.r.choice(w.bst)
    d = w.ask("day date required")
    w.say(f"Returns true when the {w.a} has no {s} {w.b} with {w.bdate} on that day, false otherwise.")
    w.do(f'return not any(x["state"] == "{s}" and x["{w.bdate}"] == {d} for x in {w.children()})')


def h_span(w: World) -> None:
    a, b = w.ask("first_day date required"), w.ask("last_day date required")
    w.say(f"Returns true when no {w.b} of the {w.a} overlaps {a} to {b}, false otherwise. {w.off.capitalize()} ones don't count, and one may begin on the "
          f"day another ends.", f"Returns true if the {w.a} is free from {a} to {b}: none of its {w.B} that aren't {w.off} covers any of those days. "
          f"Ending on the day the next begins is fine.")
    w.do(f"return not {clash(w, a, b)}")


HELPERS = [h_span, h_span, h_percent, h_clear, h_total, h_total, h_tier, h_free, h_days]


# --- whole tasks ------------------------------------------------------------------------


@dataclass
class Task:
    plan: BackendPlan
    brief: list[str]
    gold: dict[str, str]
    fn: str  # the operation to practise
    cases: list[Example]  # random inputs; what the solution answers is filled in by running it


def make(seed: int) -> Task:
    """One rule to practise, sometimes with a shared calculation it has to call."""
    r = random.Random(seed)
    w = World(r)
    ops, brief, gold = [], [f"A system for {w.A}.", *_entity_lines(w.entities)], {}
    helper = _helper(w, ops, brief, gold) if r.random() < 0.3 else None
    if helper and r.random() < 0.1:
        op = helper
    else:
        op = _operation(w, ops, brief, gold, helper)
    entities = _varied(w, r, brief, gold)
    return Task(BackendPlan(name=w.a, entities=entities, operations=ops), brief, gold, op.fn, _cases(w, r, op, entities))


def make_project(seed: int) -> Task:
    """A whole brief with two to six operations, for practising plans."""
    r = random.Random(f"project {seed}")
    w = World(r)
    ops, brief, gold = [], [r.choice(["A system for {}.", "Software that manages {}.", "{} and everything around them.", "The back office of a small company.",
                                       "A tracker.", "An internal tool for the team.", "A booking desk.", "A members' club."]).format(w.A), *_entity_lines(w.entities)], {}
    helper = _helper(w, ops, brief, gold) if r.random() < 0.6 else None
    for _ in range(r.choice([2, 3, 4, 5])):
        _operation(w, ops, brief, gold, helper)
    return Task(BackendPlan(name=w.a, entities=_varied(w, r, brief, gold, marks=True), operations=ops), brief, gold, ops[-1].fn, [])


def make_app(seed: int, rules: int, n: int = 40) -> tuple[Task, dict[str, list[Example]]]:
    """A whole brief with that many rules (and at most one shared calculation), with random situations for every rule."""
    r = random.Random(f"app {seed}")
    w = World(r)
    ops, brief, gold = [], [f"A system for {w.A}.", *_entity_lines(w.entities)], {}
    helper = _helper(w, ops, brief, gold) if rules > 1 and r.random() < 0.4 else None
    while len(ops) < rules:
        _operation(w, ops, brief, gold, helper)
    entities = _varied(w, r, brief, gold)
    return Task(BackendPlan(name=w.a, entities=entities, operations=ops), brief, gold, ops[-1].fn, []), {o.fn: _cases(w, r, o, entities, n) for o in ops}


def _varied(w: World, r: random.Random, brief: list[str], gold: dict[str, str], marks: bool = False) -> list[Entity]:
    """No two projects have the same columns: most of those no rule mentions are dropped, and tables and columns change places.
    Otherwise a model learns where a limit usually is instead of reading the table. `marks` also makes some columns readonly, unique or required, which only a plan has to get right."""
    used = " ".join([*gold.values(), *brief[4:]])
    out = []
    for e in w.entities:
        keep = [f for f in e.fields if " required" in f or re.search(rf"\b{f.split()[0]}\b", used) or r.random() < 0.25]
        r.shuffle(keep)
        if marks:
            keep = [f + (" readonly" if r.random() < 0.35 else "") if " required" not in f else
                    f + (" unique" if " text" in f and r.random() < 0.25 else "") for f in keep]
            keep = [f"{f} required" if f.endswith(" date") and r.random() < 0.3 else f for f in keep]
        out.append(Entity(name=e.name, fields=keep))
    r.shuffle(out)
    brief[1:4] = _entity_lines(out)
    return out


def _fresh(w: World) -> None:
    w.text, w.code, w.inputs, w.have, w.uses = [], [], [], set(), []


def _helper(w: World, ops: list[Operation], brief: list[str], gold: dict[str, str]) -> Operation:
    _fresh(w)
    w.r.choice(HELPERS)(w)
    name = w.r.choice(["compute", "work_out", "get"]) + "_" + w.r.choice(["total", "score", "share", "rest", "delay"])
    ops.append(_op(w, name, "helper", "one", brief, gold, []))
    return ops[-1]


def _operation(w: World, ops: list[Operation], brief: list[str], gold: dict[str, str], helper: Operation | None) -> Operation:
    r = w.r
    _fresh(w)
    kind = r.choices(["action", "one", "all", "child"], [6, 2, 2, 3])[0]
    if kind == "child":
        ask = r.random() < 0.2
        r.choice([bq_details, bq_place])(w) if ask else child(w)
        ops.append(_op(w, r.choice([x for x in (NOUNS if ask else VERBS) if x not in {o.name for o in ops}]), "query" if ask else "action", "one",
                       brief, gold, [], w.b))
        return ops[-1]
    if kind == "action":
        if helper and r.random() < 0.85:
            for g in r.sample(GUARDS[:9], r.choice([0, 1, 2])):
                g(w)
            args = "".join(f", {w.ask(x)}" for x in helper.inputs)
            call = f"await {helper.name}(db, {w.a}{args})"
            if "Returns true" in brief[-1] or "Returns true" in brief[helper.lines[0] - 1]:
                w.say(f"If {helper.name} says no answer 409.", f"When {helper.name} is false answer 409.")
                w.fail(f"not {call}", 409, "not possible")
            elif r.random() < 0.3:
                n = r.choice([1, 2, 5, 50])
                w.say(f"If {helper.name} is below {n} answer 409.", f"Answer 409 when {helper.name} is less than {n}.")
                w.fail(f"{call} < {n}", 409, "too low")
            else:
                w.once("set:num")
                w.say(f"Set {w.num} to {helper.name}.", f"{w.num} becomes what {helper.name} returns.")
                w.do(f'await db.update("{w.A}", {w.a}["id"], {w.num}={call})')
            w.uses = [helper.name]
        action(w)
        words, k, on = VERBS, "action", "one"
    else:
        r.choice(ONE if kind == "one" else ALL)(w)
        words, k, on = NOUNS, "query", kind
    taken = {o.name for o in ops}
    ops.append(_op(w, r.choice([x for x in words if x not in taken]), k, on, brief, gold, w.uses))
    return ops[-1]


def _entity_lines(entities: list[Entity]) -> list[str]:
    return [f"{e.name.replace('_', ' ').capitalize()}: " + "; ".join(_english(f) for f in e.fields) + "." for e in entities]


def _op(w: World, name: str, kind: str, on: str, brief: list[str], gold: dict[str, str], uses: list[str], entity: str = "") -> Operation:
    op = Operation(name=name, kind=kind, entity=entity or w.a, on=on, inputs=w.inputs, lines=[len(brief) + 1], uses=uses)
    path = op.path()
    head = f"{'GET' if kind == 'query' else 'POST'} {path}" if path else f"Shared calculation {name}"
    takes = f" takes {'; '.join(_english(f) for f in w.inputs)}." if w.inputs else "."
    brief.append(f"{head}{takes} {' '.join(w.text)}")
    gold[op.fn] = op.signature() + ":\n    " + "\n    ".join(w.code)
    return op


def _cases(w: World, r: random.Random, op: Operation, entities: list[Entity], n: int = 16) -> list[Example]:
    """Random situations, with small numbers so that limits are often met exactly."""
    today = datetime.date.today()

    def day() -> str:
        return (today + datetime.timedelta(days=r.choice([-40, -3, -1, 0, 1, 5]))).isoformat()

    out, columns = [], {e.name: {f.name for f in e.parsed()} for e in entities}
    for _ in range(n):
        def parent() -> dict:
            return {w.name: r.choice(["Alma", "alder", "Birch", "cedar mal"]), w.num: r.choice([0, 1, 2, 5, 9]), w.cap: r.choice([0, 1, 2, 3, 10]),
                    w.flag: r.random() < 0.5, "status": r.choice(w.st), w.date: r.choice([None, day(), day()])}

        def fit(name: str, values: dict) -> dict:
            return {k: v for k, v in values.items() if k in columns[name]}

        def kid() -> dict:
            begin = today + datetime.timedelta(days=r.choice([-3, -1, 0, 1, 5]))
            return {w.a: 1, w.c: r.choice([1, 2]), w.qty: r.choice([0, 1, 2, 4]), "state": r.choice(w.bst), w.bdate: day(),
                    w.begin: begin.isoformat(), w.end: (begin + datetime.timedelta(days=r.choice([1, 2, 4]))).isoformat(),
                    w.off: r.random() < 0.3, w.mark: r.choice([None, 0, 2, 3, 5]), w.prior: r.choice([None, 1, 1])}

        kids = r.choice([0, 1, 2, 3])
        related = [Related(entity=w.c, values={w.cname: x, w.price: r.choice([1, 3, 10, 30]), w.stock: r.choice([0, 1, 2, 5, 9]), w.cflag: r.random() < 0.75,
                                                        w.most: r.choice([0, 1, 2, 5])})
                   for x in ("first", "second")]
        related += [Related(entity=w.a, values=parent()) for _ in range(r.choice([0, 1, 2]) + (op.entity == w.b))]
        related += [Related(entity=w.b, values=kid()) for _ in range(kids)]
        values = {}
        for p in op.params():
            if p.name == w.c:
                values[p.name] = r.choice([1, 1, 1, 2, 2, 7])
            elif p.name == w.b:
                values[p.name] = r.choice([1, 1, 2, 9])
            elif p.name == "target":
                values[p.name] = r.choice([1, 2, 2, 2, 9])
            elif p.type == "date":
                values[p.name] = day()
            elif p.type == "text":
                values[p.name] = r.choice(["al", "CE", "zz"])
            else:
                values[p.name] = max(p.min or 0, r.choice([1, 1, 2, 3, 5, 12]))
        # a query over the whole table still needs a first row for the links to point at
        related = [Related(entity=x.entity, values=fit(x.entity, x.values)) for x in related]
        out.append(Example(row=fit(op.entity, kid() if op.entity == w.b else parent()), related=related, input=values, status=200))
    return out
