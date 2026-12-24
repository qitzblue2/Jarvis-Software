#!/usr/bin/env python3
"""J.A.R.V.I.S. doctor - read-only health check. Standard library only; never crashes on a
missing optional component (reports a warning instead). Usage: ./doctor.sh [--json]"""

from __future__ import annotations

import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(os.environ.get("JARVIS_ROOT", Path(__file__).resolve().parents[1]))
OK, WARN, FAIL, INFO = "ok", "warn", "fail", "info"
results: list[dict] = []


def add(group: str, name: str, status: str, detail: str, hint: str = "") -> None:
    results.append({"group": group, "check": name, "status": status, "detail": detail, "hint": hint})


def run(cmd: list[str], timeout: float = 8) -> tuple[int, str]:
    if not shutil.which(cmd[0]):
        return 127, ""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


def http_json(url: str, timeout: float = 3) -> dict | None:
    import ssl

    ctx = ssl._create_unverified_context() if url.startswith("https://127.0.0.1") else None  # own local server
    try:
        with urllib.request.urlopen(url, timeout=timeout, context=ctx) as r:  # noqa: S310 - local URLs only
            return json.loads(r.read() or b"{}")
    except Exception:
        return None


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def read_env() -> dict[str, str]:
    f = ROOT / ".env"
    out: dict[str, str] = {}
    if f.exists():
        for line in f.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.split(" #")[0].strip().strip("\"'")
    return out


def check(fn):  # noqa: ANN001
    try:
        fn()
    except Exception as exc:  # the doctor must never crash
        add("doctor", fn.__name__, WARN, f"check failed: {exc}")
    return fn


@check
def system() -> None:
    os_name = platform.platform()
    try:
        rel = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines() if "=" in line)
        os_name = rel.get("PRETTY_NAME", os_name).strip('"')
        ok = rel.get("ID") in ("ubuntu", "debian")
        add("system", "OS", OK if ok else WARN, os_name, "" if ok else "Ubuntu 24.04 is the tested target")
    except OSError:
        add("system", "OS", WARN, os_name, "not Linux - only development mode is supported")
    add("system", "Architecture", OK if platform.machine() in ("x86_64", "aarch64") else WARN, platform.machine())
    v = sys.version_info
    add("system", "Python", OK if v >= (3, 11) else FAIL, platform.python_version(),
        "" if v >= (3, 11) else "Python 3.11+ required (sudo apt install python3)")
    cpu = platform.processor() or "unknown"
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    add("system", "CPU", INFO, f"{cpu} ({os.cpu_count()} threads)")
    try:
        mem = {k: int(v.split()[0]) for k, v in (l.split(":", 1) for l in Path("/proc/meminfo").read_text().splitlines())}
        total, avail = mem["MemTotal"] / 1048576, mem["MemAvailable"] / 1048576
        st = OK if total >= 15 else WARN
        add("system", "RAM", st, f"{total:.1f} GB total, {avail:.1f} GB available",
            "" if st == OK else "16 GB+ recommended for LLM + voice")
    except (OSError, KeyError, ValueError):
        add("system", "RAM", WARN, "could not read /proc/meminfo")
    du = shutil.disk_usage(ROOT)
    free = du.free / 1e9
    add("system", "Disk free", OK if free > 30 else (WARN if free > 10 else FAIL),
        f"{free:.0f} GB free of {du.total / 1e9:.0f} GB at {ROOT}", "models need ~10-25 GB" if free <= 30 else "")


@check
def gpu() -> None:
    rc, out = run(["nvidia-smi", "--query-gpu=name,driver_version,memory.total,memory.used,temperature.gpu,"
                   "utilization.gpu", "--format=csv,noheader,nounits"])
    if rc == 127:
        add("gpu", "NVIDIA driver", WARN, "nvidia-smi not found",
            "Install the driver: sudo ubuntu-drivers install  (then reboot). CPU-only works, slower.")
        return
    if rc != 0:
        add("gpu", "NVIDIA driver", FAIL, out.splitlines()[0] if out else "nvidia-smi failed",
            "Driver installed but not working - often fixed by a reboot after a kernel update")
        return
    for line in out.splitlines():
        name, drv, total, used, temp, util = [x.strip() for x in line.split(",")]
        add("gpu", "GPU", OK, f"{name}, driver {drv}, {used}/{total} MiB used, {temp}°C, {util}% util")
    try:
        import ctranslate2  # available inside the JARVIS venv

        n = ctranslate2.get_cuda_device_count()
        add("gpu", "CUDA (speech-to-text)", OK if n else WARN, f"{n} CUDA device(s) visible to CTranslate2")
    except Exception:
        add("gpu", "CUDA (speech-to-text)", INFO, "not tested (run via ./jarvis doctor inside the venv)")
    try:
        import onnxruntime as ort

        prov = ort.get_available_providers()
        add("gpu", "CUDA (vision/onnx)", OK if "CUDAExecutionProvider" in prov else INFO, ", ".join(prov),
            "" if "CUDAExecutionProvider" in prov else "CPU is fine for yolox_nano; pip install onnxruntime-gpu for CUDA")
    except Exception:
        pass


@check
def services() -> None:
    env = read_env()
    url = env.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
    tags = http_json(url + "/api/tags")
    if tags is None:
        hint = ("Install: curl -fsSL https://ollama.com/install.sh | sh" if not shutil.which("ollama")
                else "Start it: sudo systemctl start ollama")
        add("services", "Ollama", WARN, f"not responding at {url}", hint)
    else:
        models = [m["name"] for m in tags.get("models", [])]
        want = env.get("JARVIS_MODEL", "granite4:7b-a1b-h")
        has = any(m == want or m.startswith(want + ":") or m == want + ":latest" for m in models)
        add("services", "Ollama", OK, f"{len(models)} model(s): {', '.join(models) or 'none'}")
        add("services", "Chat model", OK if has else WARN, want, "" if has else f"Download: ollama pull {want}")
        ps = http_json(url + "/api/ps") or {}
        for m in ps.get("models", []):
            vram, size = m.get("size_vram", 0), m.get("size", 1)
            add("services", f"Loaded: {m.get('name')}", INFO, f"{100 * vram / max(size, 1):.0f}% on GPU "
                f"({vram / 1e9:.1f} GB VRAM)")
    db_url = env.get("DATABASE_URL", "")
    if db_url.startswith("postgresql"):
        pg = int(env.get("POSTGRES_PORT", 5432))
        up = port_open(pg)
        add("services", "PostgreSQL", OK if up else WARN, f"port {pg} {'open' if up else 'closed'}",
            "" if up else "./start.sh starts it (Docker)")
    else:
        add("services", "Database", OK, "SQLite file data/jarvis.db")
    mq = int(env.get("MQTT_PORT", 1883))
    add("services", "MQTT broker", OK if port_open(mq) else WARN, f"port {mq} {'open' if port_open(mq) else 'closed'}",
        "" if port_open(mq) else "./start.sh starts it (Docker)")
    api = int(env.get("JARVIS_API_PORT", 8000))
    scheme = "https" if env.get("JARVIS_API_TLS", "false").lower() == "true" else "http"
    h = http_json(f"{scheme}://127.0.0.1:{api}/api/health")
    add("services", "JARVIS brain", OK if h else WARN, "running" if h else "not running",
        "" if h else "./start.sh (log: logs/jarvis.log)")
    sp = int(env.get("SATELLITE_PORT", 7443))
    sb = env.get("SATELLITE_BIND", "127.0.0.1")
    if h:
        add("services", "Raspberry Pi link", OK if port_open(sp) else WARN,
            f"port {sp} on {sb}" + (" (this machine only)" if sb in ("127.0.0.1", "localhost") else ""),
            "set SATELLITE_BIND=0.0.0.0 in .env so Pis can connect" if sb in ("127.0.0.1", "localhost") else "")
    rc, out = run(["docker", "compose", "version"])
    add("services", "Docker Compose", OK if rc == 0 else WARN, out.splitlines()[0] if rc == 0 and out else "not found",
        "" if rc == 0 else "sudo apt install docker.io docker-compose-v2")
    if rc == 0:
        rc2, out2 = run(["docker", "info", "--format", "{{.ServerVersion}}"])
        add("services", "Docker daemon", OK if rc2 == 0 else WARN, out2 if rc2 == 0 else "not reachable",
            "" if rc2 == 0 else "sudo systemctl start docker; add yourself: sudo usermod -aG docker $USER (re-login)")


@check
def config() -> None:
    env_f = ROOT / ".env"
    if not env_f.exists():
        add("config", ".env", FAIL, "missing", "Run ./install.sh (or cp .env.example .env && ./jarvis secrets init)")
        return
    mode = oct(env_f.stat().st_mode & 0o777)
    add("config", ".env permissions", OK if mode == "0o600" else WARN, mode,
        "" if mode == "0o600" else "chmod 600 .env")
    env = read_env()
    for k in ("JARVIS_SECRET_KEY", "POSTGRES_PASSWORD", "MQTT_PASSWORD"):
        add("config", k, OK if env.get(k) else FAIL, "set" if env.get(k) else "empty",
            "" if env.get(k) else "./jarvis secrets init")
    host = env.get("JARVIS_API_HOST", "127.0.0.1")
    tls_on = env.get("JARVIS_API_TLS", "false").lower() == "true"
    local = host in ("127.0.0.1", "localhost")
    add("config", "API bind", OK if local or tls_on else WARN, host + (" (HTTPS)" if tls_on else ""),
        "" if local or tls_on else "reachable from the network WITHOUT encryption: ./jarvis app enable")
    add("config", "Cloud AI", OK if env.get("JARVIS_CLOUD_ENABLED", "false") != "true" else INFO,
        "disabled" if env.get("JARVIS_CLOUD_ENABLED", "false") != "true" else "ENABLED (opt-in)")
    pw = ROOT / "config" / "mosquitto" / "passwd"
    add("config", "MQTT logins", OK if pw.exists() else WARN, "present" if pw.exists() else "missing",
        "" if pw.exists() else "./jarvis devices init-broker")
    for d in ("data", "logs", "config"):
        p = ROOT / d
        add("config", f"writable {d}/", OK if p.exists() and os.access(p, os.W_OK) else FAIL, str(p))


@check
def audio() -> None:
    rc, out = run(["arecord", "-l"])
    if rc == 127:
        add("audio", "Microphones", INFO, "alsa-utils not installed (fine for a headless server)")
    else:
        n = out.count("card ")
        add("audio", "Microphones", OK if n else INFO, f"{n} capture device(s)" if n else "none (use the browser client)")
    rc, out = run(["aplay", "-l"])
    if rc != 127:
        n = out.count("card ")
        add("audio", "Speakers", OK if n else INFO, f"{n} playback device(s)" if n else "none")


@check
def ports() -> None:
    env = read_env()
    for name, port in (("API", int(env.get("JARVIS_API_PORT", 8000))),
                       ("Pi link", int(env.get("SATELLITE_PORT", 7443))),
                       ("PostgreSQL", int(env.get("POSTGRES_PORT", 5432))), ("MQTT", int(env.get("MQTT_PORT", 1883))),
                       ("Ollama", 11434)):
        add("ports", f"{port} ({name})", INFO, "in use" if port_open(port) else "free")


@check
def models() -> None:
    d = ROOT / "data"
    ww = d / "wakeword" / "hey_jarvis.onnx"
    pre = d / "wakeword" / "pretrained" / "hey_jarvis_v0.1.onnx"
    detail = "custom model present" if ww.exists() else ("pre-trained (personal use)" if pre.exists() else "none")
    add("models", "Wake word", OK if ww.exists() or pre.exists() else INFO, detail,
        "" if ww.exists() or pre.exists() else
        "./jarvis voice train-wakeword or ./jarvis voice wakeword-pretrained (Pis use push-to-talk without it)")
    voices = sorted(p.stem for p in (d / "voices").glob("*.onnx")) if (d / "voices").exists() else []
    add("models", "Voices", OK if voices else INFO, ", ".join(voices) or "none yet",
        "" if voices else "downloaded automatically on first use")


def main() -> int:
    as_json = "--json" in sys.argv
    if as_json:
        print(json.dumps(results, indent=2))
        return 0
    color = sys.stdout.isatty()
    sym = {OK: ("\033[32m✓\033[0m" if color else "OK  "), WARN: ("\033[33m⚠\033[0m" if color else "WARN"),
           FAIL: ("\033[31m✗\033[0m" if color else "FAIL"), INFO: ("\033[36m·\033[0m" if color else "info")}
    print("J.A.R.V.I.S. doctor\n")
    group = None
    for r in results:
        if r["group"] != group:
            group = r["group"]
            print(f"\n[{group}]")
        print(f"  {sym[r['status']]} {r['check']:<24} {r['detail']}")
        if r["hint"]:
            print(f"      → {r['hint']}")
    n = {s: sum(1 for r in results if r["status"] == s) for s in (OK, WARN, FAIL)}
    print(f"\n{n[OK]} ok, {n[WARN]} warnings, {n[FAIL]} problems")
    return 1 if n[FAIL] else 0


if __name__ == "__main__":
    raise SystemExit(main())
