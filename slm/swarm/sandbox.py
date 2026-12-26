"""Runs a generated project for real: its own Postgres database, its own process, HTTP over a Unix socket.

The checks run out here and only talk to the app over HTTP and to the database as an administrator, so the code under
test never sees them. It runs without network access and can write only to its scratch folder, using the first of
bwrap (Linux), sandbox-exec (macOS) or unshare (Linux, no network only) that works. With none of them, set
SLM_SANDBOX=off to accept running generated code unprotected.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import glob
import json
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import asyncpg
import httpx

HOST = Path(__file__).parent / "_host.py"
BOOT_TIMEOUT_S = 30
CALL_TIMEOUT_S = 8.0


class SandboxUnavailable(RuntimeError):
    """The machine is missing something. Never a failure of the generated code."""


def pg_bin() -> Path:
    found = [os.environ["SLM_PG_BIN"]] if os.environ.get("SLM_PG_BIN") else []
    if shutil.which("initdb"):
        found.append(str(Path(shutil.which("initdb")).resolve().parent))
    found += sorted(glob.glob("/usr/lib/postgresql/*/bin"), reverse=True)
    found += sorted(glob.glob("/opt/homebrew/opt/postgresql*/bin"), reverse=True)
    for d in found:
        if (Path(d) / "initdb").exists() and (Path(d) / "postgres").exists():
            return Path(d)
    raise SandboxUnavailable("Postgres is not installed (apt install postgresql, brew install postgresql) and "
                             "SLM_PG_BIN is not set")


def _works(cmd: list[str]) -> bool:
    try:
        return subprocess.run([*cmd, "true"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@functools.cache
def _sandbox_kind() -> str:
    if os.environ.get("SLM_SANDBOX") == "off":
        return "off"
    if _works(["bwrap", "--ro-bind", "/", "/", "--unshare-net", "--unshare-pid", "--proc", "/proc", "--dev", "/dev"]):
        return "bwrap"
    if sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").exists():
        return "sandbox-exec"
    if _works(["unshare", "-n"]):
        return "unshare"
    if _works(["unshare", "-rn"]):
        return "unshare-user"
    raise SandboxUnavailable("no sandbox: install bubblewrap (apt install bubblewrap), or set SLM_SANDBOX=off")


def sandbox_command(work: Path) -> list[str]:
    kind = _sandbox_kind()
    if kind == "bwrap":
        return ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--bind", str(work), str(work),
                "--unshare-net", "--unshare-pid", "--die-with-parent"]
    if kind == "sandbox-exec":
        rules = (f'(version 1)(allow default)(deny network*)(allow network* (local unix))(allow network* (remote unix))'
                 f'(deny file-write*)(allow file-write* (subpath "{work}") (subpath "/dev"))')
        return ["/usr/bin/sandbox-exec", "-p", rules]
    return {"unshare": ["unshare", "-n"], "unshare-user": ["unshare", "-rn"], "off": []}[kind]


class Cluster:
    """A throwaway Postgres reachable only through a Unix socket. Durability is off: nothing here outlives the run."""

    def __init__(self, work: Path):
        self.work = work
        self.data = work / "pg"
        self.sock = work / "s"
        self.proc: subprocess.Popen | None = None

    def start(self) -> None:
        b = pg_bin()
        user = {}
        if os.geteuid() == 0:  # Postgres refuses to run as root
            name = "postgres" if _user_exists("postgres") else "nobody"
            user = {"user": name, "group": pwd.getpwnam(name).pw_gid, "extra_groups": []}
        for d in (self.data, self.sock):
            d.mkdir()
            d.chmod(0o777 if d is self.sock else 0o700)
            if user:
                os.chown(d, pwd.getpwnam(user["user"]).pw_uid, user["group"])
        r = subprocess.run([str(b / "initdb"), "-D", str(self.data), "-U", "admin", "-A", "trust", "-E", "UTF8", "--no-sync"],
                           capture_output=True, text=True, cwd="/", **user)
        if r.returncode:
            raise SandboxUnavailable(f"initdb failed: {r.stderr[-400:]}")
        self.proc = subprocess.Popen(
            [str(b / "postgres"), "-D", str(self.data), "-k", str(self.sock), "-c", "listen_addresses=", "-c", "fsync=off",
             "-c", "synchronous_commit=off", "-c", "full_page_writes=off", "-c", "max_connections=300"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd="/", **user)

    def dsn(self, db: str = "postgres") -> str:
        return f"postgresql://admin@/{db}?host={self.sock}"

    async def ready(self) -> None:
        for _ in range(200):
            try:
                await (await asyncpg.connect(self.dsn())).close()
                return
            except (OSError, asyncpg.PostgresError):
                await asyncio.sleep(0.05)
        raise SandboxUnavailable("Postgres did not start")

    def stop(self) -> None:
        if self.proc:
            self.proc.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(10)
            if self.proc.poll() is None:
                self.proc.kill()


def _user_exists(name: str) -> bool:
    try:
        return bool(pwd.getpwnam(name))
    except KeyError:
        return False


class App:
    """One running candidate."""

    def __init__(self, key: str, sock: Path, admin: asyncpg.Connection):
        self.key, self.admin = key, admin
        self.http = httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=str(sock)), base_url="http://app",
                                      timeout=CALL_TIMEOUT_S)
        self._users = 0
        self.scaffolded = True

    async def sign_up(self) -> tuple[dict, int | None]:
        """(headers, user id) for a new user, through the app's own endpoint."""
        self._users += 1
        email = f"user{self._users}@example.com"
        r = await self.http.post("/auth/signup", json={"email": email, "password": "correct horse"})
        token = r.json().get("token") if r.status_code < 300 else None
        if not token:
            raise AppBroken(f"sign-up answered {r.status_code}")
        try:
            uid = await self.admin.fetchval("SELECT id FROM app_users WHERE email = $1", email)
        except asyncpg.PostgresError:
            uid = None
        return {"Authorization": f"Bearer {token}"}, uid


class AppBroken(RuntimeError):
    """The generated app itself does not work."""


class Sandbox:
    """`async with Sandbox() as box`, then `async with box.app(files) as app`."""

    def __init__(self, slots: int = 4):
        self._slots = asyncio.Semaphore(slots)
        self._n = 0
        self._lock = asyncio.Lock()
        self._sql_lock = asyncio.Lock()

    async def __aenter__(self) -> Sandbox:
        self.kind = _sandbox_kind()
        base = "/private/tmp" if sys.platform == "darwin" else None
        self.work = Path(tempfile.mkdtemp(prefix="swarm-", dir=base)).resolve()
        self.work.chmod(0o755)
        self.cluster = Cluster(self.work)
        self.proc = None
        try:
            self.cluster.start()
            await self.cluster.ready()
            self.admin = await asyncpg.connect(self.cluster.dsn())
            await self._start_host()
        except BaseException:
            await self.__aexit__()
            raise
        return self

    async def _start_host(self) -> None:
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.work), "TMPDIR": str(self.work), "LANG": "C.UTF-8"}
        self.proc = await asyncio.create_subprocess_exec(
            *sandbox_command(self.work), sys.executable, "-I", str(HOST), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env, cwd=self.work)
        try:
            line = await asyncio.wait_for(self.proc.stdout.readline(), 60)
        except TimeoutError:
            line = b""
        if not line:
            err = (await self.proc.stderr.read()).decode()[-600:] if self.proc.returncode is not None else "timed out"
            raise SandboxUnavailable(f"the sandbox host did not start: {err}")

    async def _ask(self, msg: dict) -> dict:
        async with self._lock:
            self.proc.stdin.write((json.dumps(msg) + "\n").encode())
            await self.proc.stdin.drain()
            line = await asyncio.wait_for(self.proc.stdout.readline(), 60)
        if not line:
            raise SandboxUnavailable("the sandbox host died")
        return json.loads(line)

    async def _run_sql(self, sql: str) -> None:
        async with self._sql_lock:  # one connection runs one statement at a time
            await self.admin.execute(sql)

    async def _booted(self, key: str, sock: Path) -> None:
        why, t0, asked = Path(f"{sock}.why"), time.monotonic(), 0
        while True:
            try:
                _, w = await asyncio.open_unix_connection(str(sock))
                w.close()
                return
            except OSError:
                pass
            waited = time.monotonic() - t0
            if why.exists() and why.read_text():
                raise AppBroken(why.read_text())
            if waited > 1 + asked:  # killed by a limit, so it could not say why
                asked += 1
                if not (await self._ask({"alive": key}))["alive"] and not why.exists():
                    raise AppBroken("the app died while starting")
            if waited > BOOT_TIMEOUT_S:
                raise AppBroken(f"the app did not start in {BOOT_TIMEOUT_S} s")
            await asyncio.sleep(0.01)

    @contextlib.asynccontextmanager
    async def app(self, files: dict[str, str]):
        """Start a project. Raises AppBroken when its schema doesn't load or it doesn't boot."""
        from slm.swarm.scaffold import write_project

        async with self._slots:
            self._n += 1
            key = f"c{self._n}"
            tree = self.work / key
            sock = self.work / f"{key}.k"
            write_project(files, tree)
            await self._run_sql(f"CREATE DATABASE {key}")
            conn = await asyncpg.connect(self.cluster.dsn(key))
            app = None
            try:
                try:
                    await conn.execute(files.get("schema.sql", "") + "\n;SELECT 1")  # asyncpg crashes on a script without statements
                except asyncpg.PostgresError as e:
                    raise AppBroken(f"schema.sql: {type(e).__name__}: {e}") from None
                await self._ask({"start": key, "tree": str(tree), "sock": str(sock), "dsn": self.cluster.dsn(key)})
                await self._booted(key, sock)
                app = App(key, sock, conn)
                yield app
            finally:
                if app:
                    await app.http.aclose()
                await self._ask({"stop": key})
                await conn.close()
                await self._run_sql(f"DROP DATABASE {key} WITH (FORCE)")
                shutil.rmtree(tree, ignore_errors=True)
                sock.unlink(missing_ok=True)
                Path(f"{sock}.why").unlink(missing_ok=True)

    async def __aexit__(self, *exc) -> None:
        if self.proc and self.proc.returncode is None:
            self.proc.stdin.close()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.proc.wait(), 5)
            if self.proc.returncode is None:
                self.proc.kill()
        if getattr(self, "admin", None):
            await self.admin.close()
        self.cluster.stop()
        shutil.rmtree(self.work, ignore_errors=True)
