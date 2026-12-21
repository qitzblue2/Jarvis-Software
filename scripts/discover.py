#!/usr/bin/env python3
"""Non-sensitive hardware discovery. Collects NO hostnames, IP/MAC addresses, serial numbers,
usernames, keys or file contents. Usage: ./jarvis discover [--save]"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ.get("JARVIS_ROOT", Path(__file__).resolve().parents[1]))


def _cpu() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def _ram_gb() -> float | None:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal"):
                return round(int(line.split()[1]) / 1048576, 1)
    except OSError:
        pass
    return None


def _disks() -> list[dict]:
    out, seen = [], set()
    try:
        mounts = Path("/proc/mounts").read_text().splitlines()
    except OSError:
        mounts = []
    for line in mounts:
        dev, mnt, fs = line.split()[:3]
        if fs not in ("ext4", "xfs", "btrfs", "zfs", "vfat", "f2fs") or dev in seen:
            continue
        seen.add(dev)
        try:
            du = shutil.disk_usage(mnt)
        except OSError:
            continue
        if du.total < 1e9:
            continue
        out.append({"mount": mnt, "fs": fs, "size_gb": round(du.total / 1e9), "free_gb": round(du.free / 1e9)})
    return out


def _gpus() -> list[dict]:
    if not shutil.which("nvidia-smi"):
        return []
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version,compute_cap",
                            "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return []
    gpus = []
    for line in r.stdout.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 3:
            gpus.append({"name": parts[0], "vram_mib": int(float(parts[1])), "driver": parts[2],
                         "compute_capability": parts[3] if len(parts) > 3 else None})
    return gpus


def discover() -> dict:
    osr = {}
    try:
        osr = dict(l.split("=", 1) for l in Path("/etc/os-release").read_text().splitlines() if "=" in l)
    except OSError:
        pass
    return {
        "os": osr.get("PRETTY_NAME", platform.platform()).strip('"'),
        "kernel": platform.release(),
        "arch": platform.machine(),
        "python": platform.python_version(),
        "cpu": _cpu(),
        "cpu_threads": os.cpu_count(),
        "ram_gb": _ram_gb(),
        "disks": _disks(),
        "gpus": _gpus(),
        "docker": bool(shutil.which("docker")),
        "ollama": bool(shutil.which("ollama")),
    }


def recommend(info: dict) -> list[str]:
    tips = []
    vram = max((g["vram_mib"] for g in info["gpus"]), default=0)
    if vram >= 15000:
        tips.append("GPU has ~16 GB: qwen3:8b (Q4_K_M, ~5-6 GB) fits with room for Whisper small/medium on GPU.")
        tips.append("Try qwen3:14b (~9-10 GB) only after benchmarking; keep one large model loaded at a time.")
    elif vram:
        tips.append(f"GPU has {vram} MiB: prefer qwen3:4b-instruct or qwen3:8b with a short context.")
    else:
        tips.append("No NVIDIA GPU visible: use qwen3:4b-instruct (CPU; plain qwen3:4b is a thinking-only model) and Whisper base.en int8. Expect slower replies.")
    if (info.get("ram_gb") or 0) < 16:
        tips.append("Less than 16 GB RAM: run either voice or vision workers, not both.")
    return tips


if __name__ == "__main__":
    info = discover()
    info["recommendations"] = recommend(info)
    text = json.dumps(info, indent=2)
    print(text)
    if "--save" in sys.argv:
        (ROOT / "data").mkdir(exist_ok=True)
        (ROOT / "data" / "discovery.json").write_text(text)
        print(f"saved to {ROOT / 'data' / 'discovery.json'}", file=sys.stderr)
