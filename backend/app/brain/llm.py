"""Streaming chat client for the local model.

Two backends, same interface:
- "ollama": Ollama's /api/chat (default).
- "openai": any OpenAI-compatible server, e.g. llama.cpp's llama-server.

A cloud endpoint (not localhost / a private address) is refused unless
JARVIS_CLOUD_ENABLED=true, so nothing leaves the house by accident.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.core.config import Settings

log = logging.getLogger("jarvis.llm")


class LLMError(RuntimeError):
    pass


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]
    id: str = ""


@dataclass
class LLMEvent:
    type: str  # "text" | "tool_calls" | "done"
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)


def is_local_url(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    if host in ("localhost", "host.docker.internal") or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local


def _parse_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            val = json.loads(raw)
            return val if isinstance(val, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


class LLMClient:
    def __init__(self, settings: Settings) -> None:
        self.s = settings
        self.backend = settings.llm_backend
        self.model = settings.jarvis_model
        if self.backend == "ollama":
            self.base = settings.ollama_url.rstrip("/")
        else:
            if not settings.llm_base_url:
                raise LLMError("LLM_BACKEND=openai needs LLM_BASE_URL (e.g. http://127.0.0.1:8080/v1)")
            self.base = settings.llm_base_url.rstrip("/")
        if not is_local_url(self.base) and not settings.jarvis_cloud_enabled:
            raise LLMError(f"{self.base} is not on this machine or your LAN. Turn cloud on deliberately "
                           "(./jarvis keys -> c) if you really want to send conversations there.")
        self._caps: set[str] | None = None
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(settings.llm_timeout_s, connect=5.0))

    async def close(self) -> None:
        await self._client.aclose()

    async def capabilities(self) -> set[str]:
        """Model capabilities as Ollama reports them (tools, thinking, vision...)."""
        if self._caps is not None:
            return self._caps
        caps: set[str] = {"tools"}
        if self.backend == "ollama":
            try:
                r = await self._client.post(f"{self.base}/api/show", json={"model": self.model})
                if r.status_code == 200:
                    caps = set(r.json().get("capabilities") or ["completion"])
            except httpx.HTTPError:
                pass
        self._caps = caps
        return caps

    async def health(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        try:
            if self.backend == "ollama":
                r = await self._client.get(f"{self.base}/api/tags", timeout=5)
                names = [m.get("name", "") for m in r.json().get("models", [])] if r.status_code == 200 else []
                present = any(n == self.model or n == f"{self.model}:latest" for n in names)
                return {"ok": r.status_code == 200 and present, "reachable": r.status_code == 200,
                        "model_present": present, "ms": round((time.perf_counter() - t0) * 1000)}
            r = await self._client.get(f"{self.base}/models", headers=self._headers(), timeout=5)
            ids = [m.get("id", "") for m in r.json().get("data", [])] if r.status_code == 200 else []
            present = self.model in ids
            out: dict[str, Any] = {"ok": r.status_code == 200 and present, "reachable": r.status_code == 200,
                                   "model_present": present, "ms": round((time.perf_counter() - t0) * 1000)}
            if r.status_code == 200 and not present:
                out["error"] = f"model '{self.model}' not loaded; server has: {', '.join(ids) or 'none'}"
            return out
        except httpx.HTTPError as exc:
            return {"ok": False, "reachable": False, "error": str(exc)}

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.s.llm_api_key}"} if self.s.llm_api_key else {}

    async def warm_up(self) -> None:
        """Load the model into memory so the first real question is fast."""
        if self.backend != "ollama":
            return
        try:
            await self._client.post(f"{self.base}/api/generate", json={
                "model": self.model, "prompt": "", "keep_alive": self.s.llm_keep_alive}, timeout=300)
        except httpx.HTTPError as exc:
            log.warning("model warm-up failed: %s", exc)

    async def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
                   ) -> AsyncIterator[LLMEvent]:
        if self.backend == "ollama":
            async for ev in self._chat_ollama(messages, tools):
                yield ev
        else:
            async for ev in self._chat_openai(messages, tools):
                yield ev

    async def _chat_ollama(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None
                           ) -> AsyncIterator[LLMEvent]:
        caps = await self.capabilities()
        body: dict[str, Any] = {
            "model": self.model, "messages": messages, "stream": True, "keep_alive": self.s.llm_keep_alive,
            "options": {"num_ctx": self.s.llm_context, "num_predict": self.s.llm_max_reply_tokens,
                        "temperature": 0.4},
        }
        if tools and "tools" in caps:
            body["tools"] = tools
        if "thinking" in caps:
            body["think"] = False  # fast replies for voice; never stream hidden reasoning
        calls: list[ToolCall] = []
        stats: dict[str, Any] = {}
        try:
            async with self._client.stream("POST", f"{self.base}/api/chat", json=body) as r:
                if r.status_code != 200:
                    detail = (await r.aread()).decode(errors="replace")[:300]
                    hint = f" (try: ollama pull {self.model})" if r.status_code == 404 else ""
                    raise LLMError(f"Ollama answered {r.status_code}: {detail}{hint}")
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    chunk = json.loads(line)
                    if chunk.get("error"):
                        raise LLMError(str(chunk["error"]))
                    msg = chunk.get("message") or {}
                    if msg.get("content"):
                        yield LLMEvent("text", text=msg["content"])
                    for tc in msg.get("tool_calls") or []:
                        fn = tc.get("function") or {}
                        calls.append(ToolCall(fn.get("name", ""), _parse_args(fn.get("arguments")), tc.get("id", "")))
                    if chunk.get("done"):
                        dur = chunk.get("eval_duration") or 0
                        stats = {"tokens": chunk.get("eval_count", 0),
                                 "tok_s": round(chunk.get("eval_count", 0) / (dur / 1e9), 1) if dur else None,
                                 "prompt_tokens": chunk.get("prompt_eval_count", 0)}
        except httpx.ConnectError as exc:
            raise LLMError(f"Can't reach Ollama at {self.base}. Is it running? ({exc})") from exc
        except httpx.TimeoutException as exc:
            raise LLMError("The model took too long to answer.") from exc
        if calls:
            yield LLMEvent("tool_calls", tool_calls=calls)
        yield LLMEvent("done", stats=stats)

    async def _chat_openai(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None
                           ) -> AsyncIterator[LLMEvent]:
        body: dict[str, Any] = {"model": self.model, "messages": _to_openai(messages), "stream": True,
                                "max_tokens": self.s.llm_max_reply_tokens, "temperature": 0.4,
                                "stream_options": {"include_usage": True}}
        if tools:
            body["tools"] = tools
        parts: dict[int, dict[str, Any]] = {}
        usage: dict[str, Any] = {}
        chunks = 0
        first: float | None = None
        try:
            async with self._client.stream("POST", f"{self.base}/chat/completions", json=body,
                                           headers=self._headers()) as r:
                if r.status_code != 200:
                    raise LLMError(f"LLM server answered {r.status_code}: "
                                   f"{(await r.aread()).decode(errors='replace')[:300]}")
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    obj = json.loads(data)
                    usage = obj.get("usage") or usage
                    choice = (obj.get("choices") or [{}])[0]
                    delta = choice.get("delta") or {}
                    if delta.get("content") or delta.get("tool_calls"):
                        chunks += 1
                        first = first or time.perf_counter()
                    if delta.get("content"):
                        yield LLMEvent("text", text=delta["content"])
                    for tc in delta.get("tool_calls") or []:
                        p = parts.setdefault(tc.get("index", 0), {"id": "", "name": "", "args": ""})
                        p["id"] = tc.get("id") or p["id"]
                        fn = tc.get("function") or {}
                        p["name"] += fn.get("name") or ""
                        p["args"] += fn.get("arguments") or ""
        except httpx.ConnectError as exc:
            raise LLMError(f"Can't reach the LLM server at {self.base} ({exc})") from exc
        except httpx.TimeoutException as exc:
            raise LLMError("The model took too long to answer.") from exc
        if parts:
            yield LLMEvent("tool_calls", tool_calls=[ToolCall(p["name"], _parse_args(p["args"]), p["id"])
                                                    for _, p in sorted(parts.items())])
        tokens = int(usage.get("completion_tokens") or chunks)
        secs = time.perf_counter() - first if first else 0
        yield LLMEvent("done", stats={"tokens": tokens, "prompt_tokens": usage.get("prompt_tokens"),
                                      "tok_s": round(tokens / secs, 1) if secs > 0.05 and tokens > 1 else None})


def _to_openai(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert our (Ollama-style) history into OpenAI chat format."""
    out: list[dict[str, Any]] = []
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"):
            out.append({"role": "assistant", "content": m.get("content") or None, "tool_calls": [
                {"id": tc.get("id") or f"call_{i}", "type": "function",
                 "function": {"name": tc["function"]["name"], "arguments": json.dumps(tc["function"]["arguments"])}}
                for i, tc in enumerate(m["tool_calls"])]})
        elif m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": m.get("tool_call_id") or "call_0", "content": m["content"]})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out
