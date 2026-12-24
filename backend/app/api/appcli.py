"""./jarvis app - let the JARVIS desktop app on your laptop connect to this server."""

from __future__ import annotations

import argparse
import base64
import json

PREFIX = "JARVIS1-"


def make_code(url: str, fingerprint: str) -> str:
    raw = json.dumps({"u": url, "f": fingerprint}, separators=(",", ":")).encode()
    return PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def read_code(code: str) -> dict[str, str]:
    body = code.strip().removeprefix(PREFIX)
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))  # type: ignore[no-any-return]


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="./jarvis app", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("enable", help="turn on encrypted access for the desktop app (HTTPS on all interfaces)")
    e.add_argument("--host", default="", help="address the laptop uses to reach this server (default: guessed)")
    c = sub.add_parser("code", help="show the connection code to paste into the desktop app")
    c.add_argument("--host", default="")
    sub.add_parser("disable", help="back to this machine only (plain HTTP on 127.0.0.1)")
    a = p.parse_args(argv)

    from app.core.config import database_url, get_settings
    from app.core.envfile import EnvFile
    from app.satellite import tls
    from app.satellite.registry import guess_host

    if a.cmd == "disable":
        EnvFile().update({"JARVIS_API_HOST": "127.0.0.1", "JARVIS_API_TLS": "false"})
        print("✓ The web page/API is back to this machine only. Restart: ./stop.sh && ./start.sh")
        return 0
    if a.cmd == "enable":
        EnvFile().update({"JARVIS_API_HOST": "0.0.0.0", "JARVIS_API_TLS": "true"})  # noqa: S104 - deliberate
        get_settings.cache_clear()
    s = get_settings()
    if not s.jarvis_api_tls:
        print("✗ Desktop-app access is off. Turn it on with: ./jarvis app enable")
        return 1
    tls.ensure_cert()
    host = a.host or guess_host()
    code = make_code(f"https://{host}:{s.jarvis_api_port}", tls.fingerprint())
    if a.cmd == "enable":
        print("✓ Encrypted access for the desktop app is ON (HTTPS, port "
              f"{s.jarvis_api_port}, login required).")
        print(f"  If this server has a firewall (ufw or the VPS provider's panel), allow TCP {s.jarvis_api_port}"
              " yourself - JARVIS never changes firewalls.")
        print("  Restart JARVIS to apply: ./stop.sh && ./start.sh\n")
    print("Paste this connection code into the JARVIS desktop app:\n")
    print(f"  {code}\n")
    print(f"  (server {host}:{s.jarvis_api_port}, certificate {tls.fingerprint()[:23]}…)")
    if host.startswith(("10.", "192.168.", "172.")):
        print(f"  ⚠ {host} is a private address. From outside your network use --host <public IP>.")
    from app.db.store import Store

    if Store(database_url(s)).user_count() == 0:
        print("\n  You have no login yet. Create one: ./jarvis admin create YOURNAME")
    return 0
