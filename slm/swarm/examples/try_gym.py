"""Uses a built gym project over HTTP, the way a front end would: python slm/swarm/examples/try_gym.py out/gym"""

import asyncio
import sys
from pathlib import Path

from slm.swarm.sandbox import Sandbox


async def main(root: Path) -> int:
    files = {str(p.relative_to(root)): p.read_text() for p in root.rglob("*") if p.suffix in (".py", ".sql")}
    wrong = 0
    async with Sandbox() as box, box.app(files) as app:
        me, _ = await app.sign_up()
        other, _ = await app.sign_up()

        async def step(what: str, method: str, path: str, status: int, want: object = None, who: dict = me, **body: object) -> dict:
            nonlocal wrong
            r = await app.http.request(method, path, headers=who, json=body or None)
            got = r.json() if r.content else None
            fine = r.status_code == status and (want is None or got == want or isinstance(want, dict) and want.items() <= got.items())
            wrong += not fine
            print(f"{'ok   ' if fine else 'WRONG'} {what}: {r.status_code} {got}")
            return got

        ada = await step("add Ada with 10 credits", "POST", "/api/members", 201, name="Ada", credits=10)
        bob = await step("add Bob with 3 credits", "POST", "/api/members", 201, name="Bob", credits=3)
        cat = await step("add Cat, banned", "POST", "/api/members", 201, name="Cat", credits=50, banned=True)
        s = await step("add a session with 1 place for 4", "POST", "/api/sessions", 201, title="Ropes", day="2027-01-05", places=1, price=4)
        book = f"/api/sessions/{s['id']}/book"
        await step("nobody has that id", "POST", book, 404, member=999)
        await step("Cat is banned", "POST", book, 403, member=cat["id"])
        await step("Bob can't pay", "POST", book, 402, member=bob["id"])
        b = await step("Ada books", "POST", book, 200, {"member": ada["id"], "state": "booked"}, member=ada["id"])
        await step("Ada paid", "GET", f"/api/members/{ada['id']}", 200, {"credits": 6})
        await step("the session is full", "POST", book, 409, member=bob["id"])
        await step("guests", "GET", f"/api/sessions/{s['id']}/guests", 200, [{"name": "Ada"}])
        await step("spending", "GET", "/api/members/spending", 200, [{"name": "Ada", "bookings": 1, "spent": 4}])
        await step("another customer sees none of it", "GET", f"/api/sessions/{s['id']}/guests", 404, who=other)
        await step("Ada cancels", "POST", f"/api/bookings/{b['id']}/cancel", 200, {"state": "cancelled"})
        await step("only once", "POST", f"/api/bookings/{b['id']}/cancel", 409)
        await step("Ada has her credits back", "GET", f"/api/members/{ada['id']}", 200, {"credits": 10})
    print(f"{wrong} wrong" if wrong else "everything works")
    return wrong


if __name__ == "__main__":
    sys.exit(bool(asyncio.run(main(Path(sys.argv[1])))))
