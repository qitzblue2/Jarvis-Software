"""Paired satellites (Raspberry Pi speakers/mics). Tokens are stored only as SHA-256 hashes."""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
from dataclasses import asdict, dataclass
from pathlib import Path

from app.core import paths

ID_PATTERN = r"[a-z0-9][a-z0-9_-]{0,31}"


@dataclass
class Satellite:
    id: str
    name: str
    token_sha256: str
    created_at: str
    enabled: bool = True


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def guess_host() -> str:
    """This machine's main address (no packet is sent). On a VPS this is usually its public IP."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))  # TEST-NET address: only picks the outgoing interface
        return str(s.getsockname()[0])
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class SatelliteRegistry:
    def __init__(self, data_dir: Path | None = None) -> None:
        self.dir = paths.ensure((data_dir or paths.data_dir()) / "satellites", private=True)
        self.file = self.dir / "registry.json"

    def all(self) -> list[Satellite]:
        if not self.file.exists():
            return []
        raw = json.loads(self.file.read_text(encoding="utf-8"))
        return [Satellite(**s) for s in raw.get("satellites", [])]

    def get(self, sat_id: str) -> Satellite | None:
        return next((s for s in self.all() if s.id == sat_id), None)

    def _save(self, sats: list[Satellite]) -> None:
        tmp = self.file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "satellites": [asdict(s) for s in sats]}, f, indent=2)
        os.replace(tmp, self.file)

    def pair(self, sat_id: str, name: str = "") -> tuple[Satellite, str]:
        if not re.fullmatch(ID_PATTERN, sat_id):
            raise ValueError("satellite id: 1-32 lowercase letters, digits, '-' or '_' (e.g. kitchen)")
        sats = self.all()
        if any(s.id == sat_id for s in sats):
            raise ValueError(f"'{sat_id}' is already paired. Use: ./jarvis satellites rotate {sat_id}")
        token = secrets.token_urlsafe(32)
        sat = Satellite(sat_id, name or sat_id.replace("_", " ").title(), _hash(token),
                        dt.datetime.now(dt.UTC).isoformat(timespec="seconds"))
        self._save([*sats, sat])
        return sat, token

    def rotate(self, sat_id: str) -> str:
        sats = self.all()
        for s in sats:
            if s.id == sat_id:
                token = secrets.token_urlsafe(32)
                s.token_sha256 = _hash(token)
                self._save(sats)
                return token
        raise ValueError(f"no satellite '{sat_id}'")

    def remove(self, sat_id: str) -> bool:
        sats = self.all()
        keep = [s for s in sats if s.id != sat_id]
        if len(keep) == len(sats):
            return False
        self._save(keep)
        cfg = self.dir / sat_id / "satellite.json"
        if cfg.exists():
            cfg.unlink()
        return True

    def set_enabled(self, sat_id: str, enabled: bool) -> None:
        sats = self.all()
        for s in sats:
            if s.id == sat_id:
                s.enabled = enabled
                self._save(sats)
                return
        raise ValueError(f"no satellite '{sat_id}'")

    def verify(self, sat_id: str, token: str) -> Satellite | None:
        sat = self.get(sat_id)
        good = sat is not None and sat.enabled and hmac.compare_digest(sat.token_sha256, _hash(token))
        return sat if good else None

    def write_client_config(self, sat: Satellite, token: str, hosts: list[str], port: int, fingerprint: str
                            ) -> Path:
        """The one file a Pi needs. Mode 0600: it contains the satellite's secret."""
        out_dir = paths.ensure(self.dir / sat.id, private=True)
        out = out_dir / "satellite.json"
        fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"v": 1, "id": sat.id, "name": sat.name, "servers": [f"{h}:{port}" for h in hosts],
                       "token": token, "fingerprint": fingerprint}, f, indent=2)
        return out
