"""./jarvis devices - manage ESP32 / helmet devices.

  init-broker                      create the server's broker login + ACL file
  pair <id> --type T [--name N]    register a device and create its credentials
  list                             devices with live online/offline state
  send <id> <command> [k=v ...]    send a command and wait for the device's ACK
  monitor                          live view of all device messages (Ctrl+C to stop)
  rotate <id>                      new password for a device
  disable <id> | enable <id>       block/unblock a device at the broker
  remove <id>                      delete a device and its login
  reload-broker                    tell Mosquitto to re-read logins/ACLs
  types                            list device types and their allowed commands
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import time
from typing import Any

from app.core.config import get_settings
from app.core.paths import ROOT

from .hub import DeviceHub
from .protocol import DEVICE_TYPES
from .registry import DeviceRegistry


def _parse_kv(items: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for it in items:
        if "=" not in it:
            raise SystemExit(f"argument '{it}' must look like key=value")
        k, v = it.split("=", 1)
        if v.lower() in ("true", "on", "yes"):
            out[k] = True
        elif v.lower() in ("false", "off", "no"):
            out[k] = False
        elif v.lstrip("-").isdigit():
            out[k] = int(v)
        else:
            out[k] = v
    return out


def reload_broker() -> bool:
    """Send SIGHUP to the compose-managed mosquitto. Fixed argument list - no shell."""
    if shutil.which("docker"):
        r = subprocess.run(["docker", "compose", "kill", "-s", "SIGHUP", "mosquitto"], cwd=ROOT,
                           capture_output=True, text=True, timeout=20)
        if r.returncode == 0:
            print("✓ Mosquitto reloaded its logins and ACLs.")
            return True
    print("Could not signal the Docker mosquitto container. If you run Mosquitto natively:\n"
          "  sudo systemctl reload mosquitto")
    return False


def _hub() -> DeviceHub | None:
    s = get_settings()
    if not s.mqtt_password:
        print("MQTT_PASSWORD is not set. Run ./jarvis secrets init")
        return None
    hub = DeviceHub(s.mqtt_host, s.mqtt_port, s.mqtt_password)
    if not hub.start():
        print(f"Can't connect to the MQTT broker at {s.mqtt_host}:{s.mqtt_port}. Is it running? (./start.sh)")
        return None
    time.sleep(0.6)  # receive retained status messages
    return hub


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="./jarvis devices", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-broker")
    pp = sub.add_parser("pair")
    pp.add_argument("id")
    pp.add_argument("--type", required=True, choices=sorted(DEVICE_TYPES))
    pp.add_argument("--name", default="")
    pp.add_argument("--mqtt-host", help="address the ESP32 should connect to (your server's LAN IP)")
    sub.add_parser("list")
    sp = sub.add_parser("send")
    sp.add_argument("id")
    sp.add_argument("command")
    sp.add_argument("args", nargs="*")
    sp.add_argument("--timeout", type=float)
    sub.add_parser("monitor")
    for name in ("rotate", "disable", "enable", "remove"):
        sub.add_parser(name).add_argument("id")
    sub.add_parser("reload-broker")
    sub.add_parser("types")
    a = p.parse_args(argv)
    reg = DeviceRegistry()
    s = get_settings()

    if a.cmd == "types":
        for t, cmds in DEVICE_TYPES.items():
            print(f"{t:<20} {', '.join(sorted(cmds))}")
        return 0
    if a.cmd == "init-broker":
        if not s.mqtt_password:
            print("MQTT_PASSWORD is not set. Run ./jarvis secrets init first.")
            return 1
        reg.init_broker(s.mqtt_password)
        print(f"✓ Broker login for the JARVIS server and ACLs written to {reg.mq_dir}")
        return 0
    if a.cmd == "pair":
        try:
            dev, pw = reg.add(a.id, a.type, a.name)
        except ValueError as exc:
            print(f"✗ {exc}")
            return 1
        host = a.mqtt_host or "YOUR_SERVER_LAN_IP"
        hdr = reg.write_secrets_header(dev, pw, host, s.mqtt_port)
        print(f"✓ Paired '{dev.id}' ({dev.type}). Allowed commands: {', '.join(dev.allowed_commands)}")
        print(f"\n  MQTT username: {dev.id}\n  MQTT password: {pw}   ← shown once\n")
        print(f"  Firmware credentials file: {hdr}")
        print("  1. Copy it next to the .ino file, fill in your Wi-Fi name/password"
              + ("" if a.mqtt_host else " and MQTT_HOST"))
        print("  2. Flash the ESP32, then DELETE the copy.")
        print(f"  3. Test without hardware:  ./jarvis simulate {dev.id}")
        reload_broker()
        return 0
    if a.cmd in ("rotate", "disable", "enable", "remove"):
        if not reg.get(a.id):
            print(f"✗ no device '{a.id}'")
            return 1
        if a.cmd == "rotate":
            pw = reg.rotate(a.id)
            rdev = reg.get(a.id)
            assert rdev is not None
            old_hdr = reg.dir / a.id / "secrets.h"
            m = re.search(r'#define MQTT_HOST\s+"([^"]+)"', old_hdr.read_text()) if old_hdr.exists() else None
            hdr = reg.write_secrets_header(rdev, pw, m.group(1) if m else "YOUR_SERVER_LAN_IP", s.mqtt_port)
            print(f"✓ New password for {a.id}: {pw}  (shown once)\n  Updated {hdr} - re-flash the device.")
        elif a.cmd == "remove":
            if input(f"Remove '{a.id}' and its login? type 'yes': ").strip() != "yes":
                return 1
            reg.remove(a.id)
            print(f"✓ Removed {a.id}")
        else:
            reg.set_enabled(a.id, a.cmd == "enable")
            print(f"✓ {a.id} {a.cmd}d")
        reload_broker()
        return 0
    if a.cmd == "reload-broker":
        return 0 if reload_broker() else 1

    devices = reg.all()
    if a.cmd == "list" and not devices:
        print("No devices paired yet. Try: ./jarvis devices pair demo --type esp32_status_panel")
        return 0
    hub = _hub()
    if a.cmd == "list":
        print(f"{'ID':<14} {'TYPE':<20} {'STATE':<9} {'LAST SEEN':<11} TELEMETRY")
        for d in devices:
            st = hub.state.get(d.id) if hub else None
            if not d.enabled:
                state = "disabled"
            elif st is None:
                state = "unknown" if hub is None else "never"
            else:
                state = "online" if st.online else "offline"
            seen = f"{int(time.time() - st.last_seen)}s ago" if st and st.last_seen else "-"
            tel = json.dumps(st.telemetry)[:60] if st and st.telemetry else "-"
            sim = " (simulated)" if st and st.simulated else ""
            print(f"{d.id:<14} {d.type:<20} {state:<9} {seen:<11} {tel}{sim}")
        if hub:
            hub.stop()
        return 0
    if hub is None:
        return 1
    try:
        if a.cmd == "send":
            res = hub.send(a.id, a.command, _parse_kv(a.args), timeout=a.timeout or s.device_command_timeout_s)
            mark = "✓" if res.ok else "✗"
            rtt = f" in {res.rtt_ms} ms" if res.rtt_ms is not None else ""
            print(f"{mark} {res.status}: {res.message}{rtt}")
            if res.result:
                print(f"  device state: {json.dumps(res.result)}")
            return 0 if res.ok else 2
        if a.cmd == "monitor":
            print("Watching device messages - Ctrl+C to stop.")
            hub.listeners.append(lambda dev, ch, body: print(f"{time.strftime('%H:%M:%S')} {dev:<12} {ch:<9} "
                                                             f"{json.dumps(body)[:120]}"))
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                print()
            return 0
    finally:
        hub.stop()
    return 1
