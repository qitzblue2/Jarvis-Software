"""./jarvis satellites - pair Raspberry Pi speakers/microphones with this server."""

from __future__ import annotations

import argparse

from app.core.config import get_settings

from . import tls
from .registry import SatelliteRegistry, guess_host


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="./jarvis satellites", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    pp = sub.add_parser("pair", help="create credentials for a new Pi")
    pp.add_argument("id", help="short room name, e.g. kitchen")
    pp.add_argument("--name", default="", help="friendly name, e.g. 'Kitchen'")
    pp.add_argument("--host", action="append", default=[],
                    help="address the Pi uses to reach this server (repeat for several, e.g. LAN IP and VPS IP)")
    sub.add_parser("list")
    for name in ("remove", "disable", "enable"):
        sub.add_parser(name).add_argument("id")
    rp = sub.add_parser("rotate", help="new secret (and optionally new server addresses) for a Pi")
    rp.add_argument("id")
    rp.add_argument("--host", action="append", default=[], help="server address(es) the Pi should use")
    sub.add_parser("fingerprint", help="show this server's certificate fingerprint")
    a = p.parse_args(argv)
    reg = SatelliteRegistry()
    s = get_settings()

    if a.cmd == "pair":
        sat, token = reg.pair(a.id, a.name)
        hosts = a.host or [guess_host()]
        out = reg.write_client_config(sat, token, hosts, s.satellite_port, tls.fingerprint())
        print(f"\n✓ Paired satellite '{sat.id}' ({sat.name}).\n")
        print(f"  Pi config file:  {out}")
        print(f"  Server address:  {', '.join(f'{h}:{s.satellite_port}' for h in hosts)}")
        print("\n  Copy it to the Pi (run this ON THE PI, replace USER@SERVER):")
        print(f"    scp USER@SERVER:{out} ~/jarvis-satellite/satellite.json")
        if s.satellite_bind in ("127.0.0.1", "localhost"):
            print("\n  ⚠ SATELLITE_BIND is 127.0.0.1, so a Pi can't reach this server yet.")
            print("    Set SATELLITE_BIND=0.0.0.0 in .env (and allow port "
                  f"{s.satellite_port}/tcp in your firewall or VPS panel), then restart: ./stop.sh && ./start.sh")
        print("\n  The file contains this Pi's secret: keep it private. Lost it? ./jarvis satellites rotate "
              + sat.id)
        return 0
    if a.cmd == "list":
        sats = reg.all()
        if not sats:
            print("No satellites paired. Pair one: ./jarvis satellites pair kitchen")
        for x in sats:
            print(f"  {x.id:<16} {x.name:<20} {'enabled' if x.enabled else 'DISABLED':<9} paired {x.created_at}")
        print(f"\n  Listening on {s.satellite_bind}:{s.satellite_port} (TLS). "
              "Which Pis are online: see the web page sidebar.")
        return 0
    if a.cmd == "remove":
        print("✓ removed" if reg.remove(a.id) else f"no satellite '{a.id}'")
        return 0
    if a.cmd == "rotate":
        token = reg.rotate(a.id)
        found = reg.get(a.id)
        if found is None:
            print(f"no satellite '{a.id}'")
            return 1
        cfg = reg.dir / a.id / "satellite.json"
        hosts = a.host or [guess_host()]
        if cfg.exists() and not a.host:
            import json

            old = json.loads(cfg.read_text())
            hosts = [h.rsplit(":", 1)[0] for h in old.get("servers", [])] or hosts
        out = reg.write_client_config(found, token, hosts, s.satellite_port, tls.fingerprint())
        print(f"✓ New secret for '{a.id}'. The old one no longer works.\n  Copy the new file to the Pi: {out}")
        return 0
    if a.cmd in ("disable", "enable"):
        reg.set_enabled(a.id, a.cmd == "enable")
        print(f"✓ {a.id} {a.cmd}d")
        return 0
    if a.cmd == "fingerprint":
        print(tls.fingerprint())
        return 0
    return 1
