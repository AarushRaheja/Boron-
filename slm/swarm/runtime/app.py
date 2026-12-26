import os
from contextlib import asynccontextmanager

import asyncpg
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from src import auth, crud, validate
from src.db import connect, user_db
from src.errors import Fail
from src.operations import OPERATIONS
from src.schema import TABLES


@asynccontextmanager
async def lifespan(app):
    app.state.pool = await connect(os.environ["DATABASE_URL"])
    yield
    await app.state.pool.close()


app = FastAPI(title=os.environ.get("APP_NAME", "backend"), lifespan=lifespan)
app.include_router(auth.router)


@app.exception_handler(Fail)
async def _fail(request, exc):
    return JSONResponse({"error": exc.message}, status_code=exc.status)


@app.exception_handler(asyncpg.UniqueViolationError)
async def _duplicate(request, exc):
    return JSONResponse({"error": "a record with that value already exists"}, status_code=409)


def clean(answer):
    """owner_id is internal, wherever it appears in an answer."""
    if isinstance(answer, dict):
        return {k: clean(v) for k, v in answer.items() if k != "owner_id"}
    if isinstance(answer, (list, tuple)):
        return [clean(x) for x in answer]
    return answer


def add_operation(op):
    async def call(request, user, id=None):
        query = op["method"] == "GET"
        raw = dict(request.query_params) if query else await crud.read_json(request)
        inputs = validate.body(op["inputs"], raw, query=query)
        async with user_db(request.app.state.pool, user, lock=not query) as db:
            args = []
            if op["on"] == "one":
                row = await db.get(op["table"], id) if abs(id) < 2**63 else None
                if row is None:
                    raise Fail(404, "not found")
                args.append(row)
            return clean(db.current(await op["run"](db, *args, **inputs)))

    if op["on"] == "one":
        async def one(id: int, request: Request, user=Depends(current)):
            return await call(request, user, id)
        app.add_api_route(op["path"], one, methods=[op["method"]], name=op["name"])
    else:
        async def every(request: Request, user=Depends(current)):
            return await call(request, user)
        app.add_api_route(op["path"], every, methods=[op["method"]], name=op["name"])


current = auth.current_user
for _op in OPERATIONS:  # before the CRUD routes, so /api/orders/summary is not read as an id
    add_operation(_op)
for _table in TABLES:
    app.include_router(crud.router_for(_table))
