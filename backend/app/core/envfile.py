"""Safe reading and writing of the .env file.

- Keeps comments and unknown lines intact.
- Writes atomically (temp file + rename) with permissions 0600.
- Keeps timestamped backups (last 5) before every change.
- Never logs or prints values.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import secrets
import tempfile
from pathlib import Path

from . import paths

_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")
_SAFE_VALUE = re.compile(r"^[A-Za-z0-9_\-.:/+=@,~]*$")
MAX_BACKUPS = 5


def _unquote(raw: str) -> str:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        inner = raw[1:-1]
        if raw[0] == '"':
            inner = inner.replace('\\"', '"').replace("\\\\", "\\")
        return inner
    # strip trailing inline comment for unquoted values ("KEY=   # comment" means empty)
    if raw.startswith("#"):
        return ""
    if " #" in raw:
        raw = raw.split(" #", 1)[0].rstrip()
    return raw


def _quote(value: str) -> str:
    if "\n" in value or "\r" in value or "\x00" in value:
        raise ValueError("values may not contain newlines or NUL bytes")
    if _SAFE_VALUE.match(value):
        return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


class EnvFile:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or paths.env_file()

    def read(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        out: dict[str, str] = {}
        for line in self.path.read_text(encoding="utf-8").splitlines():
            m = _LINE_RE.match(line)
            if m and not line.lstrip().startswith("#"):
                out[m.group(1)] = _unquote(m.group(2))
        return out

    def get(self, key: str) -> str | None:
        v = self.read().get(key)
        return v if v else None

    def _backup(self) -> None:
        if not self.path.exists():
            return
        bdir = paths.ensure(paths.data_dir() / "backups" / "env", private=True)
        stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%S%fZ")
        target = bdir / f"env-{stamp}"
        target.write_bytes(self.path.read_bytes())
        target.chmod(0o600)
        old = sorted(bdir.glob("env-*"))
        for f in old[:-MAX_BACKUPS]:
            f.unlink(missing_ok=True)

    def update(self, changes: dict[str, str | None]) -> None:
        """Set (str) or remove (None) keys, preserving everything else."""
        for k in changes:
            if not _KEY_RE.match(k):
                raise ValueError(f"invalid variable name: {k!r}")
        lines = self.path.read_text(encoding="utf-8").splitlines() if self.path.exists() else []
        remaining = dict(changes)
        new_lines: list[str] = []
        for line in lines:
            m = _LINE_RE.match(line)
            if m and not line.lstrip().startswith("#") and m.group(1) in remaining:
                val = remaining.pop(m.group(1))
                if val is not None:
                    new_lines.append(f"{m.group(1)}={_quote(val)}")
                continue
            new_lines.append(line)
        for k, v in remaining.items():
            if v is not None:
                new_lines.append(f"{k}={_quote(v)}")
        self._backup()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".env.tmp-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write("\n".join(new_lines).strip("\n") + "\n" if any(x.strip() for x in new_lines) else "")
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)


def mask(value: str | None) -> str:
    if not value:
        return "not set"
    if len(value) <= 8:
        return "•" * len(value)
    return f"{value[:3]}…{value[-4:]}"


def new_secret(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


LOCAL_SECRETS = {
    "JARVIS_SECRET_KEY": "signs login sessions",
    "POSTGRES_PASSWORD": "database password",
    "MQTT_PASSWORD": "JARVIS server's login to the MQTT broker",
}


def init_local_secrets(env: EnvFile | None = None) -> list[str]:
    """Generate any missing local secrets. Never overwrites an existing value."""
    env = env or EnvFile()
    current = env.read()
    missing = {k: new_secret() for k in LOCAL_SECRETS if not current.get(k)}
    if missing:
        env.update(dict(missing))
    return sorted(missing)
