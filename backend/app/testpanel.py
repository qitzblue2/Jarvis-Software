"""./jarvis testpanel - one small web page with a button per test.

Listens on 127.0.0.1 only. Open it from your own PC through SSH:
  ssh -t -L 8765:127.0.0.1:8765 user@server "cd ~/jarvis && ./jarvis testpanel"
then open the link it prints. Every button runs a fixed, built-in test: the page
cannot send its own commands, and a secret token in the link blocks other websites
from pressing the buttons for you.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from app.core import paths

WORK = paths.data_dir() / "testpanel"
SAMPLE_URL = "https://raw.githubusercontent.com/pjreddie/darknet/master/data/dog.jpg"
DEVICE = "testpanel"
ANSI = re.compile(r"\x1b\[[0-9;]*m")
Result = dict[str, Any]


def _jarvis(*args: str, timeout: float = 300) -> tuple[int, str]:
    """Run our own CLI (fixed argument lists only) and return (exit code, text)."""
    env = {**os.environ, "PYTHONPATH": str(paths.ROOT / "backend")}
    try:
        p = subprocess.run([sys.executable, "-P", "-m", "app.cli", *args], cwd=paths.ROOT, env=env,  # noqa: S603
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout:.0f}s"
    return p.returncode, ANSI.sub("", (p.stdout + p.stderr).strip())


def t_doctor() -> Result:
    rc, out = _jarvis("doctor", timeout=120)
    return {"ok": rc == 0, "output": out}


def t_voice() -> Result:
    WORK.mkdir(parents=True, exist_ok=True)
    wav = WORK / "voice.wav"
    text = "Good evening. All systems are online."
    rc, out = _jarvis("voice", "say", text, "--out", str(wav))
    if rc != 0:
        return {"ok": False, "output": out}
    rc2, heard = _jarvis("voice", "transcribe", str(wav))
    ok = rc2 == 0 and "all systems are online" in heard.lower()
    return {"ok": ok, "output": f"{out}\n\nSpeech-to-text heard:\n{heard}", "audio": "voice.wav"}


def t_wakeword() -> Result:
    WORK.mkdir(parents=True, exist_ok=True)
    lines = []
    ok = True
    for name, text, expect in (("wake_yes.wav", "Hey Jarvis, turn on the lights.", True),
                               ("wake_no.wav", "Hey Travis, what time is it?", False)):
        rc, out = _jarvis("voice", "say", text, "--out", str(WORK / name))
        if rc != 0:
            return {"ok": False, "output": out}
        rc, out = _jarvis("voice", "wakeword-test", str(WORK / name))
        if rc != 0:
            return {"ok": False, "output": out + "\n\nNo wake-word model yet? Train one in SSH (about an hour on CPU):"
                    "\n  nohup ./jarvis voice train-wakeword > train.log 2>&1 &"}
        hit = "'hey jarvis' at" in out
        good = hit == expect
        ok &= good
        lines.append(f'{"✓" if good else "✗"} "{text}" → {"detected" if hit else "not detected"}'
                     f' (expected {"detected" if expect else "not detected"})\n   {out}')
    return {"ok": ok, "output": "\n".join(lines)}


def t_vision() -> Result:
    WORK.mkdir(parents=True, exist_ok=True)
    img, out_img = WORK / "sample.jpg", WORK / "detected.jpg"
    if not img.exists():
        import httpx

        r = httpx.get(SAMPLE_URL, timeout=30, follow_redirects=True)
        r.raise_for_status()
        img.write_bytes(r.content)
    rc, out = _jarvis("vision", "detect", str(img), "--out", str(out_img))
    return {"ok": rc == 0 and "dog" in out, "output": out, "image": "detected.jpg"}


def t_chat() -> Result:
    import httpx

    from app.core.config import Settings

    s = Settings()
    body = {"model": s.jarvis_model, "stream": False, "think": False, "options": {"num_predict": 80},
            "messages": [{"role": "user", "content": "Say hello as JARVIS in one short sentence."}]}
    t0 = time.time()
    try:
        r = httpx.post(f"{s.ollama_url}/api/chat", json=body, timeout=180)
    except httpx.HTTPError as exc:
        return {"ok": False, "output": f"Can't reach Ollama at {s.ollama_url}: {exc}"}
    if r.status_code != 200:
        hint = f"\nTry: ollama pull {s.jarvis_model}" if r.status_code == 404 else ""
        return {"ok": False, "output": f"Ollama answered {r.status_code}: {r.text[:300]}{hint}"}
    data = r.json()
    reply = data.get("message", {}).get("content", "").strip()
    toks, dur = data.get("eval_count", 0), data.get("eval_duration", 0) / 1e9
    speed = f", {toks / dur:.1f} tokens/s" if dur else ""
    return {"ok": bool(reply), "output": f"model {s.jarvis_model}: {time.time() - t0:.1f}s total{speed}\n\n{reply}"}


def t_devices() -> Result:
    from app.devices.registry import DeviceRegistry

    log = []
    if DeviceRegistry().get(DEVICE) is None:
        rc, out = _jarvis("devices", "pair", DEVICE, "--type", "esp32_status_panel", "--name", "Test panel")
        log.append("Paired a test device 'testpanel'." if rc == 0 else out)
        if rc != 0:
            return {"ok": False, "output": "\n".join(log)}
        time.sleep(1)
    env = {**os.environ, "PYTHONPATH": str(paths.ROOT / "backend")}
    sim = subprocess.Popen([sys.executable, "-P", "-m", "app.cli", "simulate", DEVICE, "--interval", "1"],  # noqa: S603
                           cwd=paths.ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    steps: list[tuple[str, list[str], bool]] = [
        ("LED on", ["led.set", "on=true"], True),
        ("LED colour red", ["led.color", "r=255", "g=0", "b=0"], True),
        ("Unsafe value rejected (brightness 500)", ["led.brightness", "level=500"], False),
        ("Command not allowed (motor.spin)", ["motor.spin"], False),
    ]
    ok = True
    try:
        time.sleep(2.5)
        for label, args, expect_ok in steps:
            rc, out = _jarvis("devices", "send", DEVICE, *args, timeout=30)
            good = (rc == 0) == expect_ok
            ok &= good
            log.append(f"{'✓' if good else '✗'} {label}\n   {out.splitlines()[0] if out else ''}")
    finally:
        sim.terminate()
        try:
            sim.wait(5)
        except subprocess.TimeoutExpired:
            sim.kill()
    time.sleep(1)
    rc, out = _jarvis("devices", "send", DEVICE, "led.set", "on=true", "--timeout", "2", timeout=30)
    good = rc != 0
    ok &= good
    log.append(f"{'✓' if good else '✗'} Device switched off → no fake success\n   {out.splitlines()[0] if out else ''}")
    return {"ok": ok, "output": "\n".join(log)}


def t_keys() -> Result:
    rc, out = _jarvis("keys", "list", timeout=30)
    return {"ok": rc == 0, "output": out + "\n\nAdd keys in SSH with: ./jarvis keys  (none are required)"}


def t_unit() -> Result:
    try:
        p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-m", "not slow", "-p", "no:cacheprovider"],  # noqa: S603
                           cwd=paths.ROOT / "backend", capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        return {"ok": False, "output": "timed out"}
    out = ANSI.sub("", p.stdout + p.stderr).strip()
    return {"ok": p.returncode == 0, "output": "\n".join(out.splitlines()[-25:])}


TESTS: dict[str, tuple[str, str, Callable[[], Result]]] = {
    "doctor": ("System check", "Services, config, ports, models", t_doctor),
    "voice": ("Voice", "Speak a sentence, then transcribe it back", t_voice),
    "chat": ("Chat model", "One reply from your local Ollama model", t_chat),
    "devices": ("Devices", "Simulated ESP32: commands, safety limits, offline", t_devices),
    "vision": ("Vision", "Find objects in a sample photo", t_vision),
    "wakeword": ("Wake word", '"Hey Jarvis" yes, "Hey Travis" no', t_wakeword),
    "keys": ("API keys", "Which optional keys are set (values hidden)", t_keys),
    "unit": ("Unit tests", "The automated test suite (~1 min)", t_unit),
}
FILES = {"voice.wav": "audio/wav", "detected.jpg": "image/jpeg"}

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>JARVIS test panel</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><style>
body{margin:0;font:14px system-ui,sans-serif;background:#0b1118;color:#d8e6f0}
header{padding:18px 22px;border-bottom:1px solid #1d2b38;display:flex;gap:12px;align-items:center}
h1{font-size:18px;margin:0;letter-spacing:.15em;color:#5cc8ff}main{padding:18px;display:grid;gap:12px;
grid-template-columns:repeat(auto-fill,minmax(330px,1fr))}.card{background:#111a24;border:1px solid #1d2b38;
border-radius:10px;padding:14px}.top{display:flex;justify-content:space-between;align-items:center;gap:8px}
b{font-size:15px}small{color:#7d93a6;display:block;margin-top:2px}button{background:#14334a;color:#bfe7ff;
border:1px solid #2a5a7a;border-radius:7px;padding:7px 14px;cursor:pointer;font-weight:600}
button:disabled{opacity:.5;cursor:wait}.st{font-weight:700;margin-left:6px}.ok{color:#4ade80}.bad{color:#f87171}
.run{color:#fbbf24}pre{white-space:pre-wrap;background:#0b1118;border-radius:6px;padding:8px;margin:10px 0 0;
max-height:260px;overflow:auto;font-size:12px;display:none}img,audio{width:100%;margin-top:8px;border-radius:6px}
#all{margin-left:auto;background:#1b4d2e;border-color:#2f7a4a;color:#c7f5d6}</style></head><body>
<header><h1>J.A.R.V.I.S.</h1><span>test panel</span><button id="all" onclick="runAll()">Run all</button></header>
<main id="m"></main><script>
const T=new URLSearchParams(location.search).get("t"), tests=__TESTS__;
const m=document.getElementById("m");
for(const [id,[name,desc]] of Object.entries(tests)){m.insertAdjacentHTML("beforeend",
`<div class="card"><div class="top"><div><b>${name}</b><span class="st" id="s-${id}"></span><small>${desc}</small>
</div><button id="b-${id}" onclick="run('${id}')">Test</button></div>
<pre id="o-${id}"></pre><div id="x-${id}"></div></div>`)}
async function run(id){const b=document.getElementById("b-"+id),s=document.getElementById("s-"+id),
o=document.getElementById("o-"+id),x=document.getElementById("x-"+id);b.disabled=true;s.className="st run";
s.textContent="running…";x.innerHTML="";const t0=Date.now();
try{const r=await fetch("/api/run/"+id,{method:"POST",headers:{"X-Token":T}});const d=await r.json();
s.className="st "+(d.ok?"ok":"bad");s.textContent=(d.ok?"PASS":"FAIL")+" · "+((Date.now()-t0)/1000).toFixed(1)+"s";
o.textContent=d.output||"";o.style.display="block";const q="?t="+T+"&v="+Date.now();
if(d.audio)x.innerHTML=`<audio controls src="/files/${d.audio}${q}"></audio>`;
if(d.image)x.innerHTML=`<img src="/files/${d.image}${q}">`;}
catch(e){s.className="st bad";s.textContent="ERROR";o.textContent=String(e);o.style.display="block"}
b.disabled=false}
async function runAll(){const a=document.getElementById("all");a.disabled=true;
for(const id of Object.keys(tests))await run(id);a.disabled=false}
</script></body></html>"""


def make_handler(token: str, port: int) -> type[BaseHTTPRequestHandler]:
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self, from_query: bool) -> bool:
            if self.headers.get("Host", "") not in allowed_hosts:  # blocks DNS-rebinding tricks
                return False
            given = self.headers.get("X-Token", "")
            if from_query and "?" in self.path:
                from urllib.parse import parse_qs, urlsplit

                given = parse_qs(urlsplit(self.path).query).get("t", [""])[0]
            return secrets.compare_digest(given, token)

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if not self._authorized(from_query=True):
                self._send(403, b"Forbidden: open the full link printed in the terminal (it has ?t=...)",
                           "text/plain; charset=utf-8")
            elif path == "/":
                page = PAGE.replace("__TESTS__", json.dumps({k: v[:2] for k, v in TESTS.items()}))
                self._send(200, page.encode(), "text/html; charset=utf-8")
            elif path.startswith("/files/") and path[7:] in FILES and (WORK / path[7:]).is_file():
                self._send(200, (WORK / path[7:]).read_bytes(), FILES[path[7:]])
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self) -> None:  # noqa: N802
            test_id = self.path.removeprefix("/api/run/")
            if not self._authorized(from_query=False):
                self._send(403, b'{"ok":false,"output":"forbidden"}', "application/json")
                return
            if test_id not in TESTS:
                self._send(404, b'{"ok":false,"output":"unknown test"}', "application/json")
                return
            print(f"  running: {TESTS[test_id][0]}", flush=True)
            try:
                res = TESTS[test_id][2]()
            except Exception as exc:  # show the problem on the page instead of a dead button
                res = {"ok": False, "output": f"{type(exc).__name__}: {exc}"}
            print(f"  {'PASS' if res.get('ok') else 'FAIL'}: {TESTS[test_id][0]}", flush=True)
            self._send(200, json.dumps(res).encode(), "application/json")

    return Handler


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="./jarvis testpanel", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=8765)
    a = p.parse_args(argv)
    token = secrets.token_urlsafe(16)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(token, a.port))
    except OSError:
        print(f"✗ Port {a.port} is busy. Is another test panel still running?  Try: pkill -f 'app.cli testpanel'")
        return 1
    print("\nJ.A.R.V.I.S. test panel is running (local only, press Ctrl+C to stop).\n")
    print(f"  Open this link in your browser:\n\n    http://127.0.0.1:{a.port}/?t={token}\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()
    return 0
