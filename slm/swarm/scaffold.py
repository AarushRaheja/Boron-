"""Everything in the product that needs no model: schema, auth, CRUD, routing, validation, isolation.

`project_files(plan, code)` returns a complete FastAPI + Postgres project. `code` maps an operation's function name to
the module a worker wrote for it. An operation with no code yet answers 501, so the app always starts.
"""

from __future__ import annotations

import pprint
from pathlib import Path

from slm.swarm.spec import SQL_TYPE, BackendPlan, Field, Operation

RUNTIME = Path(__file__).parent / "runtime"
RUNTIME_FILES = ("app.py", "auth.py", "crud.py", "db.py", "errors.py", "validate.py")
OP_IMPORTS = ("import datetime\nimport math\nfrom datetime import date, timedelta\n\n"
              "from src.db import today\nfrom src.errors import Fail\n")

# Roles belong to the whole server, so another project may be creating this one at the same moment.
TENANT_SQL = """DO $$ BEGIN
  BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_tenant') THEN CREATE ROLE app_tenant NOLOGIN; END IF;
  EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL;
  END;
  IF NOT pg_has_role(CURRENT_USER, 'app_tenant', 'MEMBER') THEN EXECUTE format('GRANT app_tenant TO %I', CURRENT_USER); END IF;
END $$;
"""


def q(name: str) -> str:
    """Quoted, because a customer may well have a column called order."""
    return f'"{name}"'


def _literal(f: Field) -> str:
    if isinstance(f.default, bool):
        return "true" if f.default else "false"
    if isinstance(f.default, (int, float)):
        return str(f.default)
    return "'" + str(f.default).replace("'", "''") + "'"


def column(plan: BackendPlan, f: Field) -> str:
    parts = [q(f.name), SQL_TYPE[f.type]]
    if f.required:
        parts.append("NOT NULL")
    if f.default is not None:
        parts.append(f"DEFAULT {_literal(f)}")
    if f.ref:
        parts.append(f"REFERENCES {q(plan.entity(f.ref).table)} (id)")
    if f.values:
        parts.append(f"CHECK ({q(f.name)} IN ({', '.join(repr(v) for v in f.values)}))")
    if f.min is not None:
        parts.append(f"CHECK ({q(f.name)} >= {f.min})")
    if f.max is not None:
        parts.append(f"CHECK ({q(f.name)} <= {f.max})")
    return "  " + " ".join(parts)


def table_order(plan: BackendPlan) -> tuple[list[str], list[tuple[str, Field]]]:
    """Entities sorted so references come first, plus the references a cycle forces us to add afterwards."""
    left = {e.name: {f.ref for f in e.parsed() if f.ref and f.ref != e.name} for e in plan.entities}
    order: list[str] = []
    while left:
        ready = [n for n, deps in left.items() if deps <= set(order)] or [next(iter(left))]
        order.append(ready[0])
        del left[ready[0]]
    late = [(n, f) for i, n in enumerate(order) for f in plan.entity(n).parsed()
            if f.ref and f.ref != n and f.ref not in order[:i]]
    return order, late


def schema_sql(plan: BackendPlan) -> str:
    order, late = table_order(plan)
    late_names = {(n, f.name) for n, f in late}
    out = [TENANT_SQL, """CREATE TABLE app_users (
  id BIGSERIAL PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  salt TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE app_sessions (
  token_hash TEXT PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES app_users (id) ON DELETE CASCADE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""]
    for name in order:
        e = plan.entity(name)
        t, fields = e.table, e.parsed()
        cols = ["  id BIGSERIAL PRIMARY KEY",
                "  owner_id BIGINT NOT NULL DEFAULT current_setting('app.user_id')::bigint REFERENCES app_users (id)"]
        for f in fields:
            line = column(plan, f)
            cols.append(line.split(" REFERENCES")[0] if (name, f.name) in late_names else line)
        cols.append("  created_at TIMESTAMPTZ NOT NULL DEFAULT now()")
        cols += [f"  UNIQUE (owner_id, {q(f.name)})" for f in fields if f.unique]
        out.append(f"CREATE TABLE {q(t)} (\n" + ",\n".join(cols) + "\n);")
        out.append(f"CREATE INDEX {t}_owner_idx ON {q(t)} (owner_id);")
        out += [f"CREATE INDEX {t}_{f.name}_idx ON {q(t)} ({q(f.name)});" for f in fields if f.ref]
        out.append(f"""ALTER TABLE {q(t)} ENABLE ROW LEVEL SECURITY;
CREATE POLICY {t}_owner ON {q(t)} TO app_tenant
  USING (owner_id = current_setting('app.user_id')::bigint) WITH CHECK (owner_id = current_setting('app.user_id')::bigint);
GRANT SELECT, INSERT, UPDATE, DELETE ON {q(t)} TO app_tenant;
GRANT USAGE ON SEQUENCE {t}_id_seq TO app_tenant;
""")
    for name, f in late:
        out.append(f"ALTER TABLE {q(plan.entity(name).table)} ADD FOREIGN KEY ({q(f.name)}) REFERENCES {q(plan.entity(f.ref).table)} (id);")
    return "\n".join(out)


def op_module(op: Operation, body: str | None) -> str:
    """The file one worker owns. Its imports are written here, so a worker never has to get them right."""
    uses = "".join(f"from src.operations.{u} import {u}\n" for u in op.uses)
    code = body or f"{op.signature()}:\n    raise Fail(501, \"not built yet\")\n"
    return f"{OP_IMPORTS}{uses}\n\n{code.strip()}\n"


def operations_index(plan: BackendPlan) -> str:
    routed = [op for op in plan.operations if op.kind != "helper"]
    lines = [f"from src.operations.{op.fn} import {op.fn}" for op in routed]
    lines += ["", "OPERATIONS = ["]
    for op in routed:
        inputs = {p.name: p.meta() for p in op.params()}
        lines.append(f"    {{'name': {op.fn!r}, 'method': {op.method!r}, 'path': {op.path()!r}, 'on': {op.on!r},\n"
                     f"     'table': {plan.entity(op.entity).table!r}, 'inputs': {inputs!r}, 'run': {op.fn}}},")
    return "\n".join([*lines, "]", ""])


def readme(plan: BackendPlan) -> str:
    rows = [f"- `{op.method} {op.path()}`" for op in plan.operations if op.path()]
    return "\n".join([
        f"# {plan.name}", "", "FastAPI and Postgres. Each user sees only their own rows (enforced by Postgres row-level security).",
        "", "```sh", "pip install -r requirements.txt", "psql \"$DATABASE_URL\" -f schema.sql", "uvicorn src.app:app", "```", "",
        "Sign up with `POST /auth/signup` and send the token as `Authorization: Bearer <token>`.", "",
        "Every table has create, list, read, change and delete under `/api/<table>`. Business rules:", *rows, ""])


def project_files(plan: BackendPlan, code: dict[str, str] | None = None, familiar: bool = False) -> dict[str, str]:
    """`familiar` makes the database also accept filters and sorting the way other libraries write them."""
    code = code or {}
    files = {f"src/{n}": (RUNTIME / n).read_text() for n in RUNTIME_FILES}
    if familiar:
        files["src/db.py"] = files["src/db.py"].replace("\nFAMILIAR = False", "\nFAMILIAR = True")
    files["src/__init__.py"] = ""
    files["src/schema.py"] = "TABLES = " + pprint.pformat(plan.meta(), sort_dicts=False, width=110) + "\n"
    files["src/operations/__init__.py"] = operations_index(plan)
    for op in plan.operations:
        files[f"src/operations/{op.fn}.py"] = op_module(op, code.get(op.fn))
    files["schema.sql"] = schema_sql(plan)
    files["requirements.txt"] = "fastapi>=0.110\nuvicorn>=0.29\nasyncpg>=0.29\n"
    files["README.md"] = readme(plan)
    return files


def write_project(files: dict[str, str], out: Path) -> None:
    for path, text in files.items():
        target = (out / path).resolve()
        if not target.is_relative_to(out.resolve()):
            raise ValueError(f"{path} leaves the project folder")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
