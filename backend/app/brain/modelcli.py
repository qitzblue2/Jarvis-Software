"""./jarvis model - find the AI model already running on this machine (Ollama or LM Studio), test it, use it."""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from dataclasses import dataclass
from typing import Any

import httpx

# (name, how to ask it for its models, backend, base URL JARVIS uses)
KNOWN = [
    ("Ollama", "http://127.0.0.1:11434/api/tags", "ollama", "http://127.0.0.1:11434"),
    ("LM Studio", "http://127.0.0.1:1234/v1/models", "openai", "http://127.0.0.1:1234/v1"),
    ("llama.cpp server", "http://127.0.0.1:8080/v1/models", "openai", "http://127.0.0.1:8080/v1"),
]


@dataclass
class Server:
    name: str
    backend: str
    base: str
    models: list[str]


def _models(r: httpx.Response) -> list[str]:
    js = r.json()
    if "models" in js:  # Ollama
        return [m.get("name", "") for m in js["models"]]
    return [m.get("id", "") for m in js.get("data", [])]  # OpenAI style (LM Studio, llama.cpp)


def detect(url: str = "") -> list[Server]:
    probes = KNOWN
    if url:
        u = url.rstrip("/").removesuffix("/v1")
        probes = [("Ollama", f"{u}/api/tags", "ollama", u), ("OpenAI-compatible server", f"{u}/v1/models",
                                                              "openai", f"{u}/v1")]
    found = []
    for name, probe, backend, base in probes:
        try:
            r = httpx.get(probe, timeout=3)
            if r.status_code == 200:
                found.append(Server(name, backend, base, [m for m in _models(r) if m]))
        except (httpx.HTTPError, ValueError):
            continue
    return found


def pick(models: list[str]) -> str | None:
    """Prefer granite 4 tiny (= granite4:7b-a1b-h), then any granite, then nothing."""
    low = [(m, m.lower()) for m in models]
    for want in ("granite-4.0-h-tiny", "granite4:7b-a1b-h", "granite-4.0-h", "granite4", "granite"):
        for m, lm in low:
            if want in lm and "embed" not in lm:
                return m
    return None


async def test_model(backend: str, base: str, model: str) -> dict[str, Any]:
    from app.brain.llm import LLMClient, LLMError
    from app.core.config import get_settings

    s = get_settings().model_copy(update={"llm_backend": backend, "llm_base_url": base if backend == "openai"
                                          else "", "ollama_url": base if backend == "ollama" else
                                          get_settings().ollama_url, "jarvis_model": model})
    out: dict[str, Any] = {}
    try:
        llm = LLMClient(s)
    except LLMError as exc:
        return {"error": str(exc)}
    try:
        t0 = time.perf_counter()
        text, stats = "", {}
        msgs = [{"role": "user", "content": "In one sentence: what is a home assistant?"}]
        async for ev in llm.chat(msgs):
            if ev.type == "text":
                text += ev.text
            elif ev.type == "done":
                stats = ev.stats
        out["reply"] = text.strip()
        out["seconds"] = round(time.perf_counter() - t0, 1)
        out["tok_s"] = stats.get("tok_s")
        tool = {"type": "function", "function": {
            "name": "calculate", "description": "Evaluate a maths expression.",
            "parameters": {"type": "object", "properties": {"expression": {"type": "string"}},
                           "required": ["expression"]}}}
        calls = []
        async for ev in llm.chat([{"role": "user", "content": "What is 1234 * 5678? Use the calculate tool."}],
                                 [tool]):
            if ev.type == "tool_calls":
                calls = ev.tool_calls
        out["tools_ok"] = bool(calls) and calls[0].name == "calculate"
    except LLMError as exc:
        out["error"] = str(exc)
    finally:
        await llm.close()
    return out


def _print_test(res: dict[str, Any]) -> bool:
    if res.get("error"):
        print(f"  ✗ {res['error']}")
        return False
    speed = f"{res['tok_s']} tokens/s" if res.get("tok_s") else "speed unknown"
    load = " (includes loading the model into memory the first time)" if res["seconds"] > 30 else ""
    print(f"  ✓ answered in {res['seconds']} s{load}, {speed}: {res['reply'][:100]}")
    if res.get("tok_s") and res["tok_s"] < 8:
        print("  ⚠ that's slow for voice (aim for 15+). A smaller model or a better CPU helps.")
    print("  ✓ tool calling works" if res.get("tools_ok") else
          "  ⚠ the model didn't call the tool: actions (timers, devices) will be unreliable with it")
    return True


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="./jarvis model", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("setup", help="find the model server on this machine, test it and use it")
    sp.add_argument("--url", default="", help="model server address if it isn't found automatically")
    sp.add_argument("--model", default="", help="exact model name to use")
    sp.add_argument("--yes", action="store_true", help="don't ask, just save")
    sub.add_parser("test", help="test the model JARVIS is configured to use")
    sub.add_parser("list", help="list model servers and models found on this machine")
    a = p.parse_args(argv)
    from app.core.config import get_settings

    s = get_settings()
    if a.cmd == "test":
        base = s.ollama_url if s.llm_backend == "ollama" else s.llm_base_url
        print(f"Testing {s.jarvis_model} via {s.llm_backend} at {base} …")
        return 0 if _print_test(asyncio.run(test_model(s.llm_backend, base, s.jarvis_model))) else 1

    servers = detect(getattr(a, "url", ""))
    if a.cmd == "list":
        if not servers:
            print("No model server found (looked for Ollama :11434, LM Studio :1234, llama.cpp :8080).")
        for srv in servers:
            print(f"{srv.name} at {srv.base}: {', '.join(srv.models) or 'no models'}")
        return 0

    if not servers:
        print("✗ No model server found on this machine.\n"
              "  LM Studio: start its server (Developer tab → Start server, or `lms server start`)\n"
              "             and load the model (`lms load ibm-granite/granite-4.0-h-tiny`).\n"
              "  Ollama:    sudo systemctl start ollama && ollama pull granite4:7b-a1b-h\n"
              "  Elsewhere: ./jarvis model setup --url http://ADDRESS:PORT")
        return 1
    choice: tuple[Server, str] | None = None
    for srv in servers:
        m = a.model if a.model in srv.models else pick(srv.models)
        if m:
            choice = (srv, m)
            break
    if choice is None:
        srv = servers[0]
        print(f"Found {srv.name}, but no granite model in it: {', '.join(srv.models) or 'none loaded'}")
        if not srv.models:
            print("  Load one first (LM Studio: `lms load ibm-granite/granite-4.0-h-tiny`), then run this again.")
            return 1
        if not sys.stdin.isatty():
            return 1
        for i, m in enumerate(srv.models, 1):
            print(f"  {i}. {m}")
        n = input("Use which number? ").strip()
        if not n.isdigit() or not 1 <= int(n) <= len(srv.models):
            return 1
        choice = (srv, srv.models[int(n) - 1])
    srv, model = choice
    print(f"Found {srv.name} at {srv.base} with {model}. Testing it (takes a few seconds) …")
    if not _print_test(asyncio.run(test_model(srv.backend, srv.base, model))):
        return 1
    if not a.yes and sys.stdin.isatty() and input("Use this model for JARVIS? [Y/n] ").strip().lower().startswith("n"):
        return 0
    from app.core.envfile import EnvFile

    upd: dict[str, str | None] = {"LLM_BACKEND": srv.backend, "JARVIS_MODEL": model}
    if srv.backend == "ollama":
        upd["OLLAMA_URL"] = srv.base
    else:
        upd["LLM_BASE_URL"] = srv.base
    EnvFile().update(upd)
    print(f"✓ Saved. JARVIS now uses {model} via {srv.name}. Restart it: ./stop.sh && ./start.sh")
    if srv.name == "LM Studio":
        print("  Tip: keep the model loaded and the server running after reboots:\n"
              "       lms server start  and  lms load ibm-granite/granite-4.0-h-tiny  (or LM Studio's settings)")
    return 0
