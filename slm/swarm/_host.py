"""Runs inside the sandbox. Loads the web stack once, then forks one process per candidate app.

Protocol: one JSON object per line on stdin, one JSON reply per line on stdout.
  {"start": id, "tree": dir, "sock": path, "dsn": url}  -> {"started": id} or {"failed": id, "why": text}
  {"stop": id}                                           -> {"stopped": id}
Generated code never runs in this parent process, so a candidate that hangs or exits can't take it down.
"""

import json
import os
import resource
import signal
import socket
import sys
import time
import traceback

import asyncpg  # noqa: F401 - preloaded so each fork starts in milliseconds
import fastapi
import uvicorn
from fastapi.responses import JSONResponse

MEMORY = 2 * 1024**3
CPU_SECONDS = 60


def where(exc, tree):
    frames = [f for f in traceback.extract_tb(exc.__traceback__) if f.filename.startswith(tree)]
    if not frames:
        return ""
    f = next((f for f in reversed(frames) if "/operations/" in f.filename), frames[-1])
    return f" at `{(f.line or '').strip()}`"


def serve(job):
    tree = job["tree"]
    os.setsid()
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
    os.environ["DATABASE_URL"] = job["dsn"]
    os.chdir(tree)
    sys.path.insert(0, tree)
    sys.dont_write_bytecode = True
    from src.app import app

    @app.exception_handler(Exception)
    async def crash(request, exc):
        return JSONResponse({"crash": f"{type(exc).__name__}: {exc}{where(exc, tree)}"[:500]}, status_code=500,
                            headers={"connection": "close"})  # the server drops the connection after a crash, so say so

    if os.path.isdir(os.path.join(tree, "src/operations")):
        import importlib

        from src.app import clean
        from src.auth import current_user
        from src.db import user_db
        from src.errors import Fail
        from src.schema import TABLES
        from src import validate

        @app.post("/__helper__/{name}")
        async def helper(name: str, request: fastapi.Request, user=fastapi.Depends(current_user)):
            body = await request.json()
            run = getattr(importlib.import_module(f"src.operations.{name}"), name)
            inputs = validate.body(body["fields"], body["input"])
            async with user_db(request.app.state.pool, user) as db:
                args = []
                if body.get("table") in TABLES:
                    row = await db.get(body["table"], body["id"])
                    if row is None:
                        raise Fail(404, "not found")
                    args.append(row)
                return {"value": clean(db.current(await run(db, *args, **inputs)))}

    uvicorn.run(app, uds=job["sock"], log_level="error", access_log=False, timeout_keep_alive=120)


def start(job, children):
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(r)
            null = os.open(os.devnull, os.O_RDWR)
            for fd in (0, 1, 2):
                os.dup2(null, fd)
            serve(job)
        except BaseException as e:  # noqa: BLE001 - generated code can raise anything while importing
            os.write(w, f"{type(e).__name__}: {e}{where(e, job['tree'])}"[:600].encode())
        os._exit(0)
    os.close(w)
    children[job["start"]] = pid
    deadline = time.time() + 15
    why = "the app did not start in 15 s"
    while time.time() < deadline:
        s = socket.socket(socket.AF_UNIX)
        try:
            s.connect(job["sock"])
            os.close(r)
            return {"started": job["start"]}
        except OSError:
            pass
        finally:
            s.close()
        if os.waitpid(pid, os.WNOHANG)[0]:
            why = os.read(r, 600).decode(errors="replace") or "the app exited while starting"
            children.pop(job["start"])
            os.close(r)
            return {"failed": job["start"], "why": why}
        time.sleep(0.01)
    os.close(r)
    stop(job["start"], children)
    return {"failed": job["start"], "why": why}


def stop(key, children):
    pid = children.pop(key, None)
    if pid:
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        try:
            os.waitpid(pid, 0)
        except OSError:
            pass


def main():
    children = {}
    print(json.dumps({"ready": True}), flush=True)
    for line in sys.stdin:
        job = json.loads(line)
        if "start" in job:
            reply = start(job, children)
        else:
            stop(job["stop"], children)
            reply = {"stopped": job["stop"]}
        print(json.dumps(reply), flush=True)
    for key in list(children):
        stop(key, children)


main()
