import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture
def jarvis_env(tmp_path, monkeypatch):
    """Isolated .env, data and config directories for each test."""
    monkeypatch.setenv("JARVIS_ENV_FILE", str(tmp_path / ".env"))
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("JARVIS_CONFIG_DIR", str(tmp_path / "config"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def broker(jarvis_env):
    """A real Mosquitto broker using the passwd/acl files that JARVIS generates."""
    if not shutil.which("mosquitto"):
        pytest.skip("mosquitto binary not installed")
    from app.devices.registry import DeviceRegistry

    port = _free_port()
    reg = DeviceRegistry()
    server_pw = "server-test-password"
    reg.init_broker(server_pw)
    conf = jarvis_env / "mosquitto.conf"
    lines = [f"listener {port} 127.0.0.1", "allow_anonymous false",
             f"password_file {reg.passwd}", f"acl_file {reg.acl}"]
    if os.geteuid() == 0:
        lines.insert(0, "user root")
    conf.write_text("\n".join(lines) + "\n")
    proc = subprocess.Popen(["mosquitto", "-c", str(conf)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.1).close()
            break
        except OSError:
            time.sleep(0.05)

    class B:
        pass

    b = B()
    b.port, b.registry, b.server_pw, b.proc = port, reg, server_pw, proc

    def reload():
        proc.send_signal(1)  # SIGHUP: re-read passwd/acl
        time.sleep(0.3)

    b.reload = reload
    yield b
    proc.terminate()
    proc.wait(5)
