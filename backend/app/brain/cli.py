"""./jarvis serve | chat | admin - run and talk to the JARVIS brain."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import logging
import os
import sys
import uuid


def serve(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="./jarvis serve", description="Run the JARVIS brain (API, web page, "
                                "speaker link). Use ./start.sh to run it in the background.")
    p.add_argument("--no-voice", action="store_true", help="don't load speech models (text only)")
    p.add_argument("--no-satellites", action="store_true", help="don't start the Raspberry Pi speaker link")
    a = p.parse_args(argv)
    import uvicorn

    from app.api.app import create_app
    from app.core import logging as jlog
    from app.core.config import get_settings

    jlog.setup(os.environ.get("JARVIS_LOG_LEVEL_SERVER", "INFO"))
    s = get_settings()
    try:
        app = create_app(s, satellites=not a.no_satellites, voice=not a.no_voice)
    except RuntimeError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1
    ssl_args: dict[str, str] = {}
    if s.jarvis_api_tls:
        from app.satellite import tls

        cert, key = tls.ensure_cert()
        ssl_args = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}
    scheme = "https" if ssl_args else "http"
    print(f"JARVIS brain on {scheme}://{s.jarvis_api_host}:{s.jarvis_api_port}  (model {s.jarvis_model})", flush=True)
    if s.jarvis_api_host not in ("127.0.0.1", "localhost", "::1"):
        print("  ⚠ The web page/API is reachable from your network. Keep a strong password.", flush=True)
        if not ssl_args:
            print("  ⚠ ...and it is NOT encrypted. For the internet use ./jarvis app enable (HTTPS).", flush=True)
    uvicorn.run(app, host=s.jarvis_api_host, port=s.jarvis_api_port, log_config=None, access_log=False,
                proxy_headers=False, server_header=False, **ssl_args)  # type: ignore[arg-type]
    return 0


def chat(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="./jarvis chat", description="Talk to JARVIS in the terminal.")
    p.add_argument("message", nargs="*", help="send one message and exit")
    a = p.parse_args(argv)
    logging.getLogger("jarvis").setLevel(logging.WARNING)
    return asyncio.run(_chat(" ".join(a.message)))


async def _chat(once: str) -> int:
    from app import runtime
    from app.brain.tools import ToolContext
    from app.core.config import get_settings

    s = get_settings()
    rt = await runtime.build(s, satellites=False, voice=False)
    conv = uuid.uuid4().hex
    if not once:
        print(f"JARVIS ({s.jarvis_model}, {rt.store.kind}). Type a message, or 'exit'.")
        if rt.llm_error:
            print(f"  ⚠ {rt.llm_error}")
    try:
        while True:
            try:
                text = once or input("\nyou › ").strip()
            except EOFError:
                break
            if text.lower() in ("exit", "quit", "q"):
                break
            if not text:
                continue
            print("jarvis › ", end="", flush=True)
            async for ev in rt.brain.handle(text, ToolContext("cli", conv)):
                if ev.type in ("text", "error"):
                    print(ev.text, end="", flush=True)
                elif ev.type == "tool":
                    mark = {"done": "✓", "needs_confirmation": "?"}.get(ev.data.get("status", ""), "✗")
                    print(f"\n   [{mark} {ev.data.get('tool')}: {ev.text}]\n         ", end="", flush=True)
                elif ev.type == "done":
                    d = ev.data
                    speed = f", {d['llm']['tok_s']} tok/s" if d.get("llm", {}).get("tok_s") else ""
                    print(f"\n   ({d.get('route')}, {d.get('ms', 0) / 1000:.1f}s{speed})")
            if once:
                break
    finally:
        await rt.close()
    return 0


def admin(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="./jarvis admin", description="Manage web login accounts.")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create", help="create a login for the web page")
    c.add_argument("username")
    r = sub.add_parser("password", help="set a new password")
    r.add_argument("username")
    a = p.parse_args(argv)
    from app.core.config import database_url, get_settings
    from app.db.store import Store

    store = Store(database_url(get_settings()))
    if sys.stdin.isatty():
        pw = getpass.getpass("New password (10+ characters): ")
        if getpass.getpass("Repeat it: ") != pw:
            print("✗ passwords don't match")
            return 1
    else:
        pw = sys.stdin.readline().rstrip("\n")
    if a.cmd == "create":
        store.create_user(a.username, pw)
        print(f"✓ created '{a.username.lower()}'. Log in on the web page.")
    else:
        store.set_password(a.username, pw)
        print(f"✓ password changed for '{a.username.lower()}'")
    return 0
