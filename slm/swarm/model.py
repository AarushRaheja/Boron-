"""Talks to any OpenAI-compatible server (llama.cpp, vLLM, Ollama, OpenRouter) and accounts for every token.

Workers answer in a plain code block, not JSON: small models write better code that way and escaping costs tokens.
Replies are cached on disk by the full request, seed included, and by what the server says is behind the model's name. A cached reply keeps the tokens and seconds it first
cost, so arms that share calls stay comparable and an interrupted sweep resumes for free.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass, field, replace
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
    thought: str = ""  # what it reasoned first, where the server gives that apart from the answer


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
        self.think = 0  # tokens it may spend on reasoning before each answer, 0 for none
        self.sampling: dict = {}  # settings from the model's own card, used for every call, the first one included
        self._gate = asyncio.Semaphore(parallel)
        self._behind: asyncio.Task | None = None
        key = api_key or os.environ.get("SLM_SWARM_KEY")
        self._http = httpx.AsyncClient(timeout=timeout_s, transport=transport,
                                       headers={"Authorization": f"Bearer {key}"} if key else {})

    def thinking(self, budget: int, **sampling: float) -> Model:
        """The same model on the same server, but it reasons before it answers. With a budget of 0 only the sampling changes."""
        other = copy.copy(self)
        other.think, other.sampling = budget, sampling
        return other

    async def ask(self, system: str, user: str, *, seed: int = 0, temperature: float = 0.0, max_tokens: int = 700,
                  schema: dict | None = None) -> Reply:
        body: dict = {
            "model": self.name, "seed": seed, "temperature": temperature, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "chat_template_kwargs": {"enable_thinking": bool(self.think)},
        }
        if self.think:  # greedy reasoning tends to go round in circles
            body |= {"max_tokens": max_tokens + self.think, "temperature": max(temperature, 0.6)}
        if body["temperature"]:
            body["top_p"] = 0.95
        body |= self.sampling
        # Models switch their reasoning in their own ways, and some reason in every call, so the settings and the room for it come from outside.
        body |= json.loads(os.environ.get("SLM_BODY", "{}"))
        body["max_tokens"] += int(os.environ.get("SLM_ROOM", 0))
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
        if self.think:
            reply = await self._after_thinking(reply, body, max_tokens)
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(asdict(reply)))
            tmp.replace(path)
        return reply

    async def _after_thinking(self, reply: Reply, body: dict, max_tokens: int) -> Reply:
        """Only the answer. If it was still reasoning when the budget ran out, it is asked again to answer at once, and both calls are paid for."""
        _, done, answer = reply.text.rpartition("</think>")
        if done or not reply.truncated:
            return replace(reply, text=answer.strip())
        async with self._gate:
            again = await self._send(body | {"max_tokens": max_tokens, "chat_template_kwargs": {"enable_thinking": False}})
        return replace(again, tok_in=reply.tok_in + again.tok_in, tok_out=reply.tok_out + again.tok_out,
                       tok_cached=reply.tok_cached + again.tok_cached, seconds=reply.seconds + again.seconds)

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
                                 (use.get("prompt_tokens_details") or {}).get("cached_tokens") or 0,
                                 choice["message"].get("reasoning_content") or choice["message"].get("reasoning") or "")
                last = f"HTTP {r.status_code}: {r.text[:300]}"
                if r.status_code not in (408, 409, 429) and r.status_code < 500:
                    break
            except httpx.HTTPError as e:
                last = f"{type(e).__name__}: {e}"
            await asyncio.sleep(2**attempt)
        raise ModelUnavailable(f"{self.base_url} ({self.name}): {last}")

    async def close(self) -> None:
        await self._http.aclose()
