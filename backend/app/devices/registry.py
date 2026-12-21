"""Device registry and Mosquitto credential/ACL management.

The registry is a small JSON file (data/devices/registry.json). It moves into
PostgreSQL when the JARVIS brain/backend is built; the format maps 1:1.

Passwords are stored ONLY as Mosquitto PBKDF2-SHA512 hashes in config/mosquitto/passwd.
The plain password is shown once at pairing time and written to a one-time
secrets.h for flashing (permissions 600) which you should delete afterwards.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.core import paths

from .protocol import DEVICE_ID_PATTERN, DEVICE_TYPES, TOPIC_ROOT

SERVER_USER = "jarvis-server"
PBKDF2_ITERATIONS = 101  # mosquitto_passwd default for $7$


def mosquitto_hash(password: str, salt: bytes | None = None, iterations: int = PBKDF2_ITERATIONS) -> str:
    """Produce a Mosquitto 2.x compatible `$7$` PBKDF2-SHA512 password hash."""
    salt = salt or secrets.token_bytes(12)
    dk = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, iterations, dklen=64)
    return f"$7${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_mosquitto_hash(password: str, stored: str) -> bool:
    try:
        _, seven, it, salt_b64, dk_b64 = stored.split("$")
        if seven != "7":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
    except ValueError:
        return False
    dk = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, int(it), dklen=len(expected))
    return secrets.compare_digest(dk, expected)


@dataclass
class Device:
    id: str
    name: str
    type: str
    created_at: str
    enabled: bool = True
    notes: str = ""
    allowed_commands: list[str] = field(default_factory=list)


def _atomic_write(path: Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


class DeviceRegistry:
    def __init__(self, data_dir: Path | None = None, mosquitto_dir: Path | None = None) -> None:
        self.dir = paths.ensure((data_dir or paths.data_dir()) / "devices", private=True)
        self.file = self.dir / "registry.json"
        self.mq_dir = mosquitto_dir or paths.config_dir() / "mosquitto"
        self.passwd = self.mq_dir / "passwd"
        self.acl = self.mq_dir / "acl"

    # ---------- registry ----------
    def all(self) -> list[Device]:
        if not self.file.exists():
            return []
        raw = json.loads(self.file.read_text(encoding="utf-8"))
        return [Device(**d) for d in raw.get("devices", [])]

    def get(self, device_id: str) -> Device | None:
        return next((d for d in self.all() if d.id == device_id), None)

    def _save(self, devices: list[Device]) -> None:
        _atomic_write(self.file, json.dumps({"version": 1, "devices": [asdict(d) for d in devices]}, indent=2))

    def add(self, device_id: str, device_type: str, name: str = "") -> tuple[Device, str]:
        if not re.fullmatch(DEVICE_ID_PATTERN, device_id):
            raise ValueError("device id must be 1-32 characters: lowercase letters, digits, '-' or '_'")
        if device_id == SERVER_USER:
            raise ValueError("that id is reserved")
        if device_type not in DEVICE_TYPES:
            raise ValueError(f"unknown type; choose one of: {', '.join(DEVICE_TYPES)}")
        devices = self.all()
        if any(d.id == device_id for d in devices):
            raise ValueError(f"device '{device_id}' already exists (use 'rotate' for a new password)")
        dev = Device(
            id=device_id, name=name or device_id, type=device_type,
            created_at=dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            allowed_commands=sorted(DEVICE_TYPES[device_type]),
        )
        password = secrets.token_urlsafe(18)
        devices.append(dev)
        self._save(devices)
        self._set_password(device_id, password)
        self.write_acl()
        return dev, password

    def remove(self, device_id: str) -> bool:
        devices = self.all()
        keep = [d for d in devices if d.id != device_id]
        if len(keep) == len(devices):
            return False
        self._save(keep)
        self._set_password(device_id, None)
        self.write_acl()
        return True

    def rotate(self, device_id: str) -> str:
        if not self.get(device_id):
            raise KeyError(device_id)
        password = secrets.token_urlsafe(18)
        self._set_password(device_id, password)
        return password

    def set_enabled(self, device_id: str, enabled: bool) -> None:
        devices = self.all()
        for d in devices:
            if d.id == device_id:
                d.enabled = enabled
        self._save(devices)
        self.write_acl()

    # ---------- mosquitto files ----------
    def _read_passwd(self) -> dict[str, str]:
        if not self.passwd.exists():
            return {}
        out = {}
        for line in self.passwd.read_text(encoding="utf-8").splitlines():
            if ":" in line:
                u, h = line.split(":", 1)
                out[u] = h
        return out

    def _set_password(self, user: str, password: str | None) -> None:
        users = self._read_passwd()
        if password is None:
            users.pop(user, None)
        else:
            users[user] = mosquitto_hash(password)
        # 0644 so the mosquitto container user can read it; it contains only salted hashes.
        _atomic_write(self.passwd, "".join(f"{u}:{h}\n" for u, h in sorted(users.items())), mode=0o644)

    def init_broker(self, server_password: str) -> None:
        """Ensure the JARVIS server account exists with the given password, and write ACLs."""
        users = self._read_passwd()
        if not (SERVER_USER in users and verify_mosquitto_hash(server_password, users[SERVER_USER])):
            self._set_password(SERVER_USER, server_password)
        self.write_acl()

    def write_acl(self) -> None:
        lines = [
            "# Generated by ./jarvis devices - edits will be overwritten.",
            "# Each device may only publish its own status/telemetry/event and read its own commands.",
            f"user {SERVER_USER}",
            f"topic readwrite {TOPIC_ROOT}/#",
            "",
        ]
        for d in self.all():
            if not d.enabled:
                lines += [f"# {d.id} disabled", ""]
                continue
            base = f"{TOPIC_ROOT}/{d.id}"
            lines += [
                f"user {d.id}",
                f"topic write {base}/status",
                f"topic write {base}/telemetry",
                f"topic write {base}/event",
                f"topic read {base}/command",
                "",
            ]
        _atomic_write(self.acl, "\n".join(lines), mode=0o644)

    def write_secrets_header(self, dev: Device, password: str, mqtt_host: str, mqtt_port: int) -> Path:
        out = paths.ensure(self.dir / dev.id, private=True) / "secrets.h"
        _atomic_write(out, f"""// One-time credentials for JARVIS device '{dev.id}'. DELETE this file after flashing.
// Copy into the firmware folder next to the .ino file. Never commit it.
#pragma once
#define WIFI_SSID      "YOUR_WIFI_NAME"
#define WIFI_PASSWORD  "YOUR_WIFI_PASSWORD"
#define MQTT_HOST      "{mqtt_host}"
#define MQTT_PORT      {mqtt_port}
#define DEVICE_ID      "{dev.id}"
#define MQTT_USER      "{dev.id}"
#define MQTT_PASSWORD  "{password}"
""")
        return out
