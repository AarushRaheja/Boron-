"""Data access. Each request gets one `Db`: one transaction, limited by Postgres to the signed-in user's rows.

A row you hold keeps the values it was read with, so you can still see what they were after an update. When an operation
returns a row, the client gets its current state: `return order` after `db.update("orders", order["id"], ...)` is right.
"""

import datetime
import re
from contextlib import asynccontextmanager

import asyncpg
from src.errors import Fail
from src.schema import TABLES

SYSTEM = {"id", "owner_id", "created_at"}
FAMILIAR = False  # also accept what other database libraries call things: price__gte=5, order_by="-day", limit=3
COMPARE = {"gt": ">", "gte": ">=", "ge": ">=", "lt": "<", "lte": "<=", "le": "<="}
NEGATED = {"ne": "eq", "neq": "eq", "not": "eq", "is_not": "eq", "isnot": "eq", "not_in": "in", "notin": "in"}
EMPTY = {"isnull": True, "is_null": True, "is_none": True, "notnull": False, "not_null": False, "isnotnull": False, "is_not_null": False}
TEXT = {"contains": ("LIKE", "%{}%"), "startswith": ("LIKE", "{}%"), "endswith": ("LIKE", "%{}"), "iexact": ("ILIKE", "{}"),
        "icontains": ("ILIKE", "%{}%"), "istartswith": ("ILIKE", "{}%"), "iendswith": ("ILIKE", "%{}")}


class Row(dict):
    __slots__ = ("key",)

    def __missing__(self, name):
        table = self.key[0]
        near = [f'await db.find("{t}", {c}=row["id"])' for t, m in TABLES.items() for c, f in m["fields"].items()
                if f.get("ref") == TABLES[table]["entity"]]
        hint = f"; rows linked to it: {', '.join(near)}" if near else ""
        raise LookupError(f"a row of {table} has no {name!r}, only id, {', '.join(TABLES[table]['fields'])}{hint}")


class Db:
    def __init__(self, conn, lock=True):
        self._conn, self._lock = conn, " FOR UPDATE" if lock else ""
        self._rows = {}

    def _row(self, table, record):
        if record is None:
            return None
        row = Row(record)
        row.key = (table, record["id"])
        self._rows[row.key] = record
        return row

    def current(self, answer):
        """The answer with every row in it brought up to date."""
        if isinstance(answer, Row):
            return {**answer, **self._rows[answer.key]}
        if isinstance(answer, dict):
            return {k: self.current(v) for k, v in answer.items()}
        if isinstance(answer, (list, tuple)):
            return [self.current(x) for x in answer]
        return answer

    def _table(self, table):
        if table not in TABLES:
            raise LookupError(f"no table {table!r}; tables are {', '.join(TABLES)}")
        return TABLES[table]["fields"]

    def _columns(self, table, values):
        fields = self._table(table)
        for name in values:
            if name not in fields and name not in SYSTEM:
                raise LookupError(f"table {table} has no column {name!r}; columns are id, {', '.join(fields)}")
        return fields

    async def _check_refs(self, table, values):
        for name, spec in self._table(table).items():
            if "ref" in spec and values.get(name) is not None:
                target = next(t for t, m in TABLES.items() if m["entity"] == spec["ref"])
                if await self.get(target, values[name]) is None:
                    raise Fail(422, f"{name} does not exist")

    async def get(self, table, id):
        """One row by id, or None. A request that may write locks the row until it ends."""
        self._table(table)
        return self._row(table, await self._conn.fetchrow(f'SELECT * FROM "{table}" WHERE id = $1{self._lock}', id))

    def _condition(self, table, key, value, args):
        """One `column=value`, or `column__gte=value`, as SQL."""
        name, _, how = key.partition("__") if FAMILIAR and key not in self._table(table) else (key, "", "")
        self._columns(table, [name] if how in {"", "eq", "exact", "in", "range", "between", *COMPARE, *NEGATED, *EMPTY, *TEXT} else [key])

        def arg(x):
            args.append(x)
            return f"${len(args)}"

        if how in EMPTY:
            return f'"{name}" IS {"" if EMPTY[how] == (value is not False) else "NOT "}NULL'
        no, how = how in NEGATED, NEGATED.get(how, how)
        if how in COMPARE:
            return f'"{name}" {COMPARE[how]} {arg(value)}'
        if how in TEXT:
            word, shape = TEXT[how]
            plain = re.sub(r"([\\%_])", r"\\\1", str(value))
            return f'"{name}" {word} {arg(shape.format(plain))}'
        if how in ("range", "between"):
            return f'"{name}" BETWEEN {arg(value[0])} AND {arg(value[1])}'
        if how == "in" or FAMILIAR and isinstance(value, (list, tuple, set)):
            return f'({"NOT " if no else ""}COALESCE("{name}" = ANY({arg(list(value))}), false))'
        if value is None:
            return f'"{name}" IS {"NOT " if no else ""}NULL'
        return f'"{name}" {"IS DISTINCT FROM" if no else "="} {arg(value)}'

    def _order(self, table, order):
        """`"name"`, `"-day"`, `"day desc"` or a list of them. Rows without a value come last, ties go by id."""
        parts = []
        for x in [order] if isinstance(order, str) else order or []:
            for one in x.split(","):
                name, _, way = one.strip().partition(" ")
                self._columns(table, [name.lstrip("-")])
                down = name.startswith("-") or way.strip().lower() == "desc"
                parts.append(f'"{name.lstrip("-")}"{" DESC" if down else ""} NULLS LAST')
        return ", ".join([*parts, "id"])

    async def find(self, table, **where):
        """Every row whose columns equal the given values, oldest first."""
        fields = self._table(table)
        extra = {k: where.pop(k) for k in ("order_by", "order", "sort", "limit") if FAMILIAR and k in where and k not in fields}
        order = self._order(table, next((v for k, v in extra.items() if k != "limit"), None))
        args = []
        parts = [self._condition(table, k, v, args) for k, v in where.items()]
        sql = f'SELECT * FROM "{table}"' + (" WHERE " + " AND ".join(parts) if parts else "") + f" ORDER BY {order}"
        if extra.get("limit") is not None:
            sql += f" LIMIT {int(extra['limit'])}"
        return [self._row(table, r) for r in await self._conn.fetch(sql, *args)]

    async def insert(self, table, **values):
        self._columns(table, values)
        await self._check_refs(table, values)
        names = [f'"{n}"' for n in values]
        cols = f"({', '.join(names)}) VALUES ({', '.join(f'${i + 1}' for i in range(len(names)))})" if names \
            else "DEFAULT VALUES"
        return self._row(table, await self._conn.fetchrow(f'INSERT INTO "{table}" {cols} RETURNING *', *values.values()))

    async def update(self, table, id, **values):
        """Change columns of one row and return the new row."""
        self._columns(table, values)
        await self._check_refs(table, values)
        if not values:
            return await self.get(table, id)
        sets = ", ".join(f'"{k}" = ${i + 2}' for i, k in enumerate(values))
        return self._row(table, await self._conn.fetchrow(f'UPDATE "{table}" SET {sets} WHERE id = $1 RETURNING *', id, *values.values()))

    async def delete(self, table, id=None, **where):
        self._table(table)
        if where and FAMILIAR:
            for row in await self.find(table, **where | ({} if id is None else {"id": id})):
                await self.delete(table, row["id"])
            return
        if where or id is None:
            raise TypeError("db.delete takes a table and one id")
        await self._conn.execute(f'DELETE FROM "{table}" WHERE id = $1', id)

    async def today(self):
        if not FAMILIAR:
            raise AttributeError("'Db' object has no attribute 'today'")
        return today()

    async def fetch(self, sql, *args):
        """Rows from your own SELECT, with $1, $2 for values."""
        return [dict(r) for r in await self._conn.fetch(sql, *args)]


def today():
    return datetime.date.today()


@asynccontextmanager
async def user_db(pool, user_id, lock=True):
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.user_id', $1, true)", str(user_id))
            await conn.execute("SET LOCAL ROLE app_tenant")  # row-level security applies from here on
            yield Db(conn, lock)


async def connect(dsn):
    return await asyncpg.create_pool(dsn, min_size=1, max_size=8)
