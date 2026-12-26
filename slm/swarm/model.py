"""Talks to any OpenAI-compatible server (llama.cpp, vLLM, Ollama, OpenRouter) and accounts for every token.

Workers answer in a plain code block, not JSON: small models write better code that way and escaping costs tokens.
Replies are cached on disk by the full request, seed included, and by what the server says is behind the model's name. A cached reply keeps the tokens and seconds it first
cost, so arms that share calls stay comparable and an interrupted sweep resumes for free.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx


class ModelUnavailable(RuntimeError):
    """The server failed. Never scored as a model mistake."""


@dataclass
class Reply:
    text: str
    tok_in: int
    tok_out: int
    seconds: float
    truncated: bool = False
    tok_cached: int = 0


@dataclass
class Call:
    role: str
    unit: str
    model: str
    tok_in: int
    tok_out: int
    seconds: float
    tok_cached: int = 0


@dataclass
class Ledger:
    """Every model call made for one project."""

    calls: list[Call] = field(default_factory=list)

    def add(self, role: str, unit: str, model: str, r: Reply) -> None:
        self.calls.append(Call(role, unit, model, r.tok_in, r.tok_out, r.seconds, r.tok_cached))

    def total(self, key: str, model: str | None = None) -> float:
        return sum(getattr(c, key) for c in self.calls if model in (None, c.model))

    def dump(self) -> list[dict]:
        return [asdict(c) for c in self.calls]


class Model:
    def __init__(self, name: str, base_url: str | None = None, *, cache: Path | None = Path("out/swarm/cache"),
                 parallel: int = 8, timeout_s: float = 1800, api_key: str | None = None,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.name = name
        self.base_url = (base_url or os.environ.get("SLM_SWARM_URL", "http://127.0.0.1:8080")).rstrip("/")
        self.cache = cache
        self._gate = asyncio.Semaphore(parallel)
        self._behind: asyncio.Task | None = None
        key = api_key or os.environ.get("SLM_SWARM_KEY")
        self._http = httpx.AsyncClient(timeout=timeout_s, transport=transport,
                                       headers={"Authorization": f"Bearer {key}"} if key else {})

    async def ask(self, system: str, user: str, *, seed: int = 0, temperature: float = 0.0, max_tokens: int = 700,
                  schema: dict | None = None) -> Reply:
        body: dict = {
            "model": self.name, "seed": seed, "temperature": temperature, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if temperature:
            body["top_p"] = 0.95
        if schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}}
        path = None
        if self.cache:
            self._behind = self._behind or asyncio.ensure_future(self._weights())
            key = hashlib.sha256((json.dumps(body, sort_keys=True) + await self._behind).encode()).hexdigest()[:32]
            path = self.cache / key[:2] / f"{key}.json"
        if path and path.exists():
            return Reply(**json.loads(path.read_text()))
        async with self._gate:
            reply = await self._send(body)
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(asdict(reply)))
            tmp.replace(path)
        return reply

    async def _weights(self) -> str:
        """Where the server loaded this model from. Two adapters served as `worker` are different models: without this, one
        adapter was once scored on another's cached answers. Empty when the server doesn't say."""
        try:
            models = (await self._http.get(f"{self.base_url}/v1/models")).json()["data"]
            root = next(str(m.get("root") or "") for m in models if m["id"] == self.name)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, StopIteration):
            return ""
        return "" if root == self.name else root

    async def _send(self, body: dict) -> Reply:
        last = ""
        for attempt in range(4):
            t0 = time.perf_counter()
            try:
                r = await self._http.post(f"{self.base_url}/v1/chat/completions", json=body)
                if r.status_code == 200:
                    d = r.json()
                    use = d.get("usage") or {}
                    choice = d["choices"][0]
                    return Reply(choice["message"].get("content") or "", use.get("prompt_tokens", 0),
                                 use.get("completion_tokens", 0), time.perf_counter() - t0,
                                 choice.get("finish_reason") == "length",
                                 (use.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
                last = f"HTTP {r.status_code}: {r.text[:300]}"
                if r.status_code not in (408, 409, 429) and r.status_code < 500:
                    break
            except httpx.HTTPError as e:
                last = f"{type(e).__name__}: {e}"
            await asyncio.sleep(2**attempt)
        raise ModelUnavailable(f"{self.base_url} ({self.name}): {last}")

    async def close(self) -> None:
        await self._http.aclose()
