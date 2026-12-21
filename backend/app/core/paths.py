"""Filesystem locations. Everything lives inside the project folder by default."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(os.environ.get("JARVIS_ROOT", Path(__file__).resolve().parents[3])).resolve()


def data_dir() -> Path:
    return Path(os.environ.get("JARVIS_DATA_DIR", ROOT / "data")).resolve()


def config_dir() -> Path:
    return Path(os.environ.get("JARVIS_CONFIG_DIR", ROOT / "config")).resolve()


def env_file() -> Path:
    return Path(os.environ.get("JARVIS_ENV_FILE", ROOT / ".env")).resolve()


def ensure(path: Path, private: bool = False) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    if private:
        path.chmod(0o700)
    return path
