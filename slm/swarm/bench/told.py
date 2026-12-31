"""Five of the tuning briefs again in free words, to work on briefs that are not in the usual format. The held-out ones like this are in new.py."""

from dataclasses import replace

from slm.swarm.bench.core import Brief
from slm.swarm.bench.fresh_more import FRESH


def _told(id: str, *head: str) -> Brief:
    b = next(b for b in FRESH if b.id == id)
    said = [*head, *(f"{h} {op.rule}" for h, op in zip(HEADS[id], b.ops, strict=True))]
    assert len(said) == len(b.lines()), id
    return replace(b, id=f"{id}_told", split="told", said=said)


HEADS = {
    "blood": ["POST /api/donors/{id}/donate needs the day (a date).",
              "POST /api/bags/issue is sent the blood type (a, b, ab or o), the count (1 or more) and the day (a date), all three required.",
              "GET /api/bags/stock?day= needs a day as well."],
    "charging": ["There is a shared calculation charge_cost for a station. It gets kwh and idle, two whole numbers that aren't negative.",
                 "POST /api/stations/{id}/start with the plate (text) of a car.",
                 "POST /api/charges/{id}/stop with kwh and idle, whole numbers from 0 up that must be sent."],
    "lost": ["POST /api/things/{id}/claim: they must send person and colour as text and lost_on, a date.",
             "POST /api/claims/{id}/accept.",
             "GET /api/things/unclaimed asks with a day (date) and a number of days (whole, not negative)."],
    "raffle": ["POST /api/raffles/{id}/sell with a buyer (text) and a count of at least 1.",
               "POST /api/raffles/{id}/draw with a number, whole and at least 1.",
               "GET /api/raffles/{id}/chances."],
    "theatre": ["Shared calculation ticket_price for a play: it gets the kind (adult, child or senior) and the count, a whole number from 1.",
                "POST /api/plays/{id}/reserve is sent guest (text), kind (adult, child or senior) and count (at least 1).",
                "GET /api/plays/takings."],
}
TOLD = [
    _told("blood", "We run a blood bank.",
          "Donors have a name, a blood type (a, b, ab or o) and a weight in whole kilos, at least 1. We need all of these. The system remembers the date they last gave, "
          "last_given.",
          "Every bag of blood comes from a donor. It has the blood type (a, b, ab or o) and the date it expires, both needed, and the system marks it used; a new one is not."),
    _told("charging", "Charging stations for electric cars, with money in whole cents.",
          "A station has a name and a number of plugs, 1 or more, both required. Its rate and its idle_fee are whole numbers, 0 or more, 0 unless we set them. It can be broken, "
          "normally not. The system adds up what it sold, a whole number from 0.",
          "A charge happens at a station for a car with some plate (text), both required. The rest is kept by the system: active, true at first, and kwh and cost, whole numbers "
          "that start at 0."),
    _told("lost", "The lost and found desk of a railway.",
          "A thing that was found has a kind and a colour, both text, and a date found_on. All are required. Whether it was returned is up to the system, at first no.",
          "A claim is made on one thing by one person (text). Its state is open, accepted or refused. It starts open and the system changes it."),
    _told("raffle", "A raffle for the school fair.",
          "Each raffle has a prize (text) and a size, the number of tickets, at least 1. The system notes if it was drawn, first false, and the winner, a text.",
          "Tickets belong to a raffle. A ticket has a buyer (text) and a number of 1 or higher, and nothing may be left out."),
    _told("theatre", "A small theatre sells seats. Money is in whole cents.",
          "Every play needs a title, a price (whole number, not negative) and how many seats there are, at least one.",
          "A reservation is for a play and a guest (text). It also needs a kind, which is adult, child or senior, and a count of 1 or more. The system sets its cost, 0 at first, and "
          "whether it is cancelled, false at first."),
]
