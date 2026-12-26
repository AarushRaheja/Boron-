"""Create, list, read, change and delete for every table in src/schema.py."""

import asyncpg
from fastapi import APIRouter, Depends, Request

from src import validate
from src.auth import current_user
from src.db import user_db
from src.errors import Fail
from src.schema import TABLES


async def read_json(request):
    try:
        return await request.json() if await request.body() else {}
    except ValueError:
        raise Fail(422, "send valid JSON") from None


def public(row):
    return {k: v for k, v in row.items() if k != "owner_id"}


def router_for(table):
    fields = TABLES[table]["fields"]
    r = APIRouter(prefix=f"/api/{table}", tags=[table])

    async def load(db, id):
        row = await db.get(table, id) if abs(id) < 2**63 else None
        if row is None:
            raise Fail(404, "not found")
        return row

    @r.post("", status_code=201)
    async def create(request: Request, user=Depends(current_user)):
        values = validate.body(fields, await read_json(request))
        async with user_db(request.app.state.pool, user) as db:
            return public(await db.insert(table, **{k: v for k, v in values.items() if v is not None}))

    @r.get("")
    async def index(request: Request, user=Depends(current_user)):
        where = validate.body({k: {**v, "readonly": False} for k, v in fields.items()}, dict(request.query_params),
                              partial=True, query=True)
        async with user_db(request.app.state.pool, user, lock=False) as db:
            return [public(x) for x in await db.find(table, **where)]

    @r.get("/{id}")
    async def read(id: int, request: Request, user=Depends(current_user)):
        async with user_db(request.app.state.pool, user, lock=False) as db:
            return public(await load(db, id))

    @r.patch("/{id}")
    async def change(id: int, request: Request, user=Depends(current_user)):
        values = validate.body(fields, await read_json(request), partial=True)
        async with user_db(request.app.state.pool, user) as db:
            await load(db, id)
            return public(await db.update(table, id, **values))

    @r.delete("/{id}", status_code=204)
    async def remove(id: int, request: Request, user=Depends(current_user)):
        async with user_db(request.app.state.pool, user) as db:
            await load(db, id)
            try:
                await db.delete(table, id)
            except asyncpg.ForeignKeyViolationError:
                raise Fail(409, "other records still point at this one") from None

    return r
