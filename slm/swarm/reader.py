"""Reads what a brief states outright, without a model.

A line such as `Order: total (whole number, starts as 0); customer (the id of a customer, required).` or
`POST /api/orders/{id}/pay takes amount (whole number, required). ...` has one meaning, so code reads it: it costs nothing and is the same every
time. A line in other words is left to the manager. Nothing is guessed: a line with one part that makes no sense is not read at all.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from slm.swarm.spec import FIELD_PATTERN, RESERVED, plural

ROUTE = re.compile(r"\b(GET|POST) /api/(\w+)(/\{\w+\})?/(\w+)(?![\w/{])")
THING = re.compile(r"([A-Z]\w*(?: \w+){0,2}): (?=[a-z]\w* \()")
ITEM = re.compile(r"\s*([A-Za-z]\w*) \(([^()]*)\)")
TYPES = [(r"(?:short |long )?(?:text|string)", "text"), (r"(?:whole number|integer|int)", "int"), (r"(?:decimal )?number|decimal", "number"),
         (r"true or false|yes or no|boolean|bool", "bool"), (r"(?:a )?date", "date")]
WORDS = {"yes": "true", "no": "false"}


@dataclass
class Read:
    """What was found. `calls` are the operations with a route, `calcs` the shared calculations, whose thing the brief doesn't always name."""

    things: dict[str, list[str]] = field(default_factory=dict)
    calls: list[dict] = field(default_factory=list)
    calcs: list[dict] = field(default_factory=list)
    unread: list[int] = field(default_factory=list)  # numbers of the lines that were left over
    open: list[dict] = field(default_factory=list)  # routes in those lines: certain, but what they take is told in other words


def read_field(name: str, about: str) -> str | None:
    """`total`, `whole number, at least 0, starts as 0` -> `total int default 0 min 0`"""
    first, *rest = [x.strip() for x in about.split(",")]
    typ = next((t for pattern, t in TYPES if re.fullmatch(pattern, first, re.IGNORECASE)), None)
    if m := re.fullmatch(r"(?:the )?id of (?:a|an|the) (\w+(?: \w+){0,2})", first):
        typ = f"ref({m.group(1).lower().replace(' ', '_')})"
    values = [m.group(1)] if (m := re.fullmatch(r"one of (\w+)", first)) else []
    opts: dict[str, str] = {}
    for x in rest:
        if x in ("required", "readonly"):
            opts[x] = x
        elif x in ("optional", "may be empty"):
            continue
        elif x in ("set by the system", "read only"):
            opts["readonly"] = "readonly"
        elif re.fullmatch(r"unique(?: per user)?", x):
            opts["unique"] = "unique"
        elif m := re.fullmatch(r"(?:starts as|default) ([\w.-]+)", x):
            opts["default"] = f"default {WORDS.get(m.group(1), m.group(1)) if typ == 'bool' else m.group(1)}"
        elif m := re.fullmatch(r"at (least|most) (-?\d+)", x):
            opts["min" if m.group(1) == "least" else "max"] = f"{'min' if m.group(1) == 'least' else 'max'} {m.group(2)}"
        elif values and not opts and (m := re.fullmatch(r"(?:or )?(\w+)", x)):
            values.append(m.group(1))
        else:
            return None
    if values:
        typ = f"enum({','.join(values)})"
    line = " ".join([name, typ or "?", *opts.values()])
    return line if typ and re.match(FIELD_PATTERN, line) else None


def read_fields(text: str) -> tuple[list[str], str] | None:
    """`a (text); b (date). The rest.` -> the fields and the rest, or None if one of them can't be read."""
    out, at = [], 0
    while m := ITEM.match(text, at):
        line = read_field(m.group(1), m.group(2))
        if line is None:
            return None
        out.append(line)
        at = m.end()
        if not (sep := re.compile(r"\s*(?:;|,|and\b)(?=\s+(?:and )?\w+ \()\s*(?:and\b)?").match(text, at)):
            break
        at = sep.end()
    return (out, text[at:]) if out and re.match(r"\s*(?:\.|$)", text[at:]) else None


def _call(m: re.Match, line: int) -> dict:
    method, things, one, name = m.groups()
    return {"name": name, "kind": "query" if method == "GET" else "action", "things": things, "on": "one" if one else "all", "lines": [line]}


def read_brief(brief: list[str]) -> Read:
    got = Read()
    for i, line in enumerate(brief, 1):
        _read_line(got, i, line)
    seen = {(c["name"], c["things"]) for c in got.calls}
    for i in got.unread:
        for c in (_call(m, i) for m in ROUTE.finditer(brief[i - 1])):
            if (c["name"], c["things"]) not in seen:
                seen.add((c["name"], c["things"]))
                got.open.append(c)
    return got


def _read_line(got: Read, i: int, line: str) -> None:
    calc = re.match(r"Shared calculation (\w+)", line)
    routes = list(ROUTE.finditer(line))
    if calc or routes:
        start = calc or routes[0]
        if start.start() > 0 or len(routes) > 1:  # told in other words, or two routes in one line
            got.unread.append(i)
            return
        rest, inputs = line[start.end():], []
        if m := re.match(r":? takes ", rest):
            fields = read_fields(rest[m.end():])
            if fields is None:
                got.unread.append(i)
                return
            inputs = fields[0]
        elif not re.match(r"\s*(?:\.|$)", rest) or re.search(r"\b(?:send|sends|pass|is sent|are sent)\b", rest, re.IGNORECASE):
            got.unread.append(i)
            return
        if calc:
            got.calcs.append({"name": calc.group(1), "kind": "helper", "inputs": inputs, "lines": [i]})
        else:
            got.calls.append(_call(start, i) | {"inputs": inputs})
    elif m := THING.match(line):
        fields = read_fields(line[m.end():])
        if fields is None or any(f.split(" ")[0] in RESERVED for f in fields[0]):
            got.unread.append(i)
        else:
            got.things[m.group(1).lower().replace(" ", "_")] = fields[0]
    else:
        got.unread.append(i)


def thing_of(calc: dict, brief: list[str], things: dict[str, list[str]]) -> str | None:
    """The thing a shared calculation is about. "The price of the play" says it. Otherwise it is the only thing whose fields the rule uses,
    and None when that isn't clear either."""
    text = brief[calc["lines"][0] - 1]
    at = {name: m.start() for name in things if (m := re.search(rf"\bthe {name.replace('_', ' ')}\b", text, re.IGNORECASE))}
    if at:
        return min(at, key=at.get)
    words = set(re.findall(r"\w+", text)) - {f.split(" ")[0] for f in calc["inputs"]}
    using = [name for name, fields in things.items() if words & {f.split(" ")[0] for f in fields if " ref(" not in f}]
    return using[0] if len(using) == 1 else None


def singular_of(table: str) -> str:
    """`crossing` for `crossings`, when nothing but the route is known."""
    ways = (re.sub("ies$", "y", table), re.sub("es$", "", table), re.sub("s$", "", table))
    return next((x for x in ways if x != table and plural(x) == table), table)


def sent_part(line: str) -> str:
    """The part of a rule in other words that can say what the caller sends: the clause with the route, and every sentence that speaks of sending."""
    parts = re.split(r"(?<=[.;:])\s+", re.sub(r"\{[^{}]*\}", "", line))
    verbs = r"\b(?:send|sends|sent|pass|passes|takes|gets|gives|given|needs?|with|asks?|asked|must|required|called with)\b"
    return " ".join(x for x in parts if ROUTE.search(re.sub(r"(/api/\w+)/{2,}", r"\1/", x)) or "/api/" in x or re.search(verbs, x, re.IGNORECASE))


def singular(name: str, things: list[str]) -> str:
    """`raffles` where the table is `raffle`."""
    return next((x for x in things if name not in things and plural(x) == name), name)


def named_by_routes(got: Read, things: list[str]) -> dict[str, str]:
    """New names for things whose routes call them something shorter: `charging_station` is `station` when the routes say `/api/stations`."""
    out = {}
    for c in got.calls + got.open:
        if singular(c["things"], things) not in things:
            longer = [x for x in things if "_" in x and plural(x).endswith(f"_{c['things']}")]
            if len(longer) == 1:
                out[longer[0]] = next(x for i in range(len(longer[0])) if plural(x := longer[0][i:]) == c["things"])
    return out


def _word(name: str) -> str:
    return rf"\b{name.replace('_', '[ _]')}\b"


def kept_by_system(line: str, names: list[str]) -> list[str]:
    """The fields a line in other words leaves to the system: those named after "the system" in that sentence, or else the last one named before it.
    "It can be broken, and it can be out, which only the system changes" is about `out` alone."""
    out, last = [], None
    for sentence in re.split(r"(?<=[.;])\s+", line):
        before, system, after = re.split(r"(the system)", sentence, maxsplit=1, flags=re.IGNORECASE) if re.search("the system", sentence, re.IGNORECASE) else (sentence, "", "")
        later = [n for n in names if re.search(_word(n), after, re.IGNORECASE)]
        at = {n: m.start() for n in names for m in re.finditer(_word(n), before, re.IGNORECASE)}
        nearest = max(at, key=at.get) if at else last  # "Its state is open or shut. It starts open and the system changes it."
        out += later or ([nearest] if system and nearest else [])
        last = later[-1] if later else nearest
    return out


def told_field(line: str, name: str, names: list[str] | None = None) -> str | None:
    """What a line in other words says about one of its fields (`names` are all of them): "readonly" if the system keeps it, "optional" if it may be left
    out, "sent" if it is named and neither holds. None if the line doesn't name it."""
    if name in kept_by_system(line, names or [name]):
        return "readonly"
    clauses = [x for x in re.split(r"[.;,]\s|\band\b", line) if re.search(_word(name), x, re.IGNORECASE)]
    if any(re.search(r"\b(?:optional|may|maybe|perhaps|can (?:be|have)|not needed)\b|\bif (?:any|given|known|there is one)\s*(?:[),.;]|$)", x, re.IGNORECASE) for x in clauses):
        return "optional"
    return "sent" if clauses else None


def as_rules_say(name: str, brief: list[str], taken: set[str]) -> str:
    """The word the brief uses for something a manager gave a longer name: `metres` for `deck_metres`, `voice` for `voice_id`. A name the brief contains stays,
    and so does one with two words that would do. `taken` are names that mean something else."""
    text, short = " ".join(brief), name.removesuffix("_id")
    rules = " ".join(x for x in brief if ROUTE.search(x) or re.search("shared calculation", x, re.IGNORECASE))
    for x in (name, short):
        if re.search(rf"\b{x}\b", text, re.IGNORECASE) or re.search(_word(x), rules, re.IGNORECASE):
            return x
    fit = [x for x in dict.fromkeys(short.split("_")) if x not in taken and x not in RESERVED and len(x) > 2 and re.search(rf"\b{x}\b", rules)]
    return fit[0] if len(fit) == 1 else name


def line_of(thing: str, brief: list[str], lines: list[int]) -> str:
    """The line that describes a thing in other words: the one that names it first. The title doesn't count."""
    at = {i: m.start() for i in lines if i > 1 and not ROUTE.search(brief[i - 1])
          and (m := re.search(rf"\b(?:{thing}|{plural(thing)})\b".replace("_", " "), brief[i - 1], re.IGNORECASE))}
    return brief[min(at, key=at.get) - 1] if at else ""


def named_in(line: str, field: str) -> bool:
    """Whether a line speaks of a field at all: one that starts like a part of its name, so `expiry` is in "the date it expires"."""
    return any(re.search(rf"\b{part[:4]}", line, re.IGNORECASE) for part in field.split("_") if len(part) > 2) or len(field) < 3


def belongs_to(line: str, things: list[str]) -> list[str]:
    """The things a line in other words says this one hangs on: "comes from a donor", "is for one bike"."""
    return [x for x in things if re.search(rf"\b(?:for|from|to|of|at|on|by|in) (?:a|an|one|the|its) {x.replace('_', ' ')}\b", line, re.IGNORECASE)]


def settle(got: Read, brief: list[str], known: tuple[str, ...] = ()) -> tuple[list[dict], bool]:
    """The operations that are certain, and whether that is the whole brief. The title may say anything, as long as it names no route.
    `known` are things that are told in other words, so somebody else had to name them."""
    names, ops, whole = [*got.things, *known], [], True
    for c in got.calls:
        entity = singular(c["things"], names)
        if entity in names:
            ops.append({k: v for k, v in c.items() if k != "things"} | {"entity": entity})
        else:
            whole = False
    for c in got.calcs:
        entity = thing_of(c, brief, got.things) if len(got.things) else None
        if entity:
            ops.append(c | {"entity": entity, "on": "one"})
        else:
            whole = False
    refs = {m for fields in got.things.values() for f in fields for m in re.findall(r"ref\((\w+)\)", f)}
    title = bool(brief) and not re.search(r"/api/|Shared calculation", brief[0])
    return ops, whole and bool(names) and refs <= set(names) and not set(got.unread) - ({1} if title else set())
