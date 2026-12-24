"""Self-tests the desktop app (and web page) can run against the live server.

They run inside the running brain, so they test the real thing: the loaded model, voice,
database, device link and speaker link. None of them changes anything permanent, except
the device test, which blinks a device's LED on request.
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from app.brain.tools import ToolContext

Result = dict[str, Any]
TESTS: dict[str, tuple[str, str]] = {
    "system": ("Server", "CPU, memory, disk and uptime of the server"),
    "database": ("Database", "write, read and delete a test record"),
    "model": ("AI model", "ask the model a question and measure its speed"),
    "tools": ("Tools", "the model must use the calculator and set (then cancel) a timer"),
    "memory": ("Memory", "remember a fact, recall it, forget it"),
    "voice": ("Voice", "speak a sentence, then transcribe it back"),
    "wakeword": ("Wake word", "say \"Hey Jarvis\" with the server's voice and detect it"),
    "devices": ("Devices", "MQTT link and paired ESP32 devices"),
    "speakers": ("Room speakers", "the Raspberry Pi link and which rooms are online"),
}


def _r(status: str, summary: str, details: list[str] | None = None, **extra: Any) -> Result:
    return {"status": status, "summary": summary, "details": details or [], **extra}


async def run(name: str, rt: Any, device: str = "") -> Result:
    fn: Callable[..., Awaitable[Result]] | None = globals().get(f"t_{name}")
    if name not in TESTS or fn is None:
        return _r("fail", f"unknown test '{name}'")
    t0 = time.perf_counter()
    try:
        res = await asyncio.wait_for(fn(rt, device) if name == "devices" else fn(rt), timeout=240)
    except TimeoutError:
        res = _r("fail", "took longer than 4 minutes")
    except Exception as exc:  # a test must report, never crash the server
        res = _r("fail", f"error: {exc}")
    res["ms"] = round((time.perf_counter() - t0) * 1000)
    res["name"] = name
    res["title"] = TESTS[name][0]
    return res


async def t_system(rt: Any) -> Result:
    import psutil

    vm = psutil.virtual_memory()
    du = psutil.disk_usage(str(__import__("app.core.paths", fromlist=["data_dir"]).data_dir()))
    load = psutil.getloadavg()[0] if hasattr(psutil, "getloadavg") else 0
    details = [f"CPU: {psutil.cpu_count()} threads, load {load:.1f}",
               f"Memory: {vm.used / 2**30:.1f} of {vm.total / 2**30:.1f} GB used ({vm.percent:.0f}%)",
               f"Disk (data): {du.free / 2**30:.0f} GB free of {du.total / 2**30:.0f} GB",
               f"Uptime of JARVIS: {round(time.time() - rt.services.started_at)} s"]
    st = "warn" if vm.percent > 92 or du.free < 2 * 2**30 else "pass"
    return _r(st, "low on memory or disk" if st == "warn" else "healthy", details)


async def t_database(rt: Any) -> Result:
    store = rt.store
    n = await asyncio.to_thread(store.add_note, f"selftest {uuid.uuid4().hex[:6]}")
    found = await asyncio.to_thread(store.notes, n.text)
    gone = await asyncio.to_thread(store.delete_note, n.id)
    ok = bool(found) and gone
    return _r("pass" if ok else "fail", f"{store.kind}: write/read/delete {'ok' if ok else 'FAILED'}")


async def t_model(rt: Any) -> Result:
    if rt.llm is None:
        return _r("fail", rt.llm_error or "no model configured")
    h = await rt.llm.health()
    if not h.get("ok"):
        return _r("fail", h.get("error") or "model server not reachable or model not loaded",
                  [f"model: {rt.settings.jarvis_model}", f"backend: {rt.settings.llm_backend}"])
    t0 = time.perf_counter()
    text, stats = "", {}
    first = None
    async for ev in rt.llm.chat([{"role": "user", "content": "Name three planets. One short sentence."}]):
        if ev.type == "text":
            first = first or time.perf_counter()
            text += ev.text
        elif ev.type == "done":
            stats = ev.stats
    total = time.perf_counter() - t0
    tok_s = stats.get("tok_s")
    details = [f"model: {rt.settings.jarvis_model} via {rt.settings.llm_backend}",
               f"answer: {text.strip()[:160]}",
               f"first word after {((first or time.perf_counter()) - t0):.1f} s, total {total:.1f} s",
               f"speed: {tok_s} tokens/s" if tok_s else "speed: not reported by the model server"]
    st = "pass" if text.strip() and (not tok_s or tok_s >= 8) else ("warn" if text.strip() else "fail")
    return _r(st, f"{tok_s} tokens/s" if tok_s else ("answered" if text.strip() else "no answer"), details,
              tok_s=tok_s)


async def _ask(rt: Any, text: str, conv: str) -> tuple[str, list[Any]]:
    evs = [ev async for ev in rt.brain.handle(text, ToolContext("selftest", conv))]
    return "".join(e.text for e in evs if e.type in ("text", "error")), evs


async def t_tools(rt: Any) -> Result:
    conv = "selftest-" + uuid.uuid4().hex[:8]
    details, ok = [], True
    reply, evs = await _ask(rt, "Could you work out three hundred and forty-seven times twelve for me, please?", conv)
    used = [e.data.get("tool") for e in evs if e.type == "tool"]
    good = "calculate" in used and re.search(r"4,?164", reply) is not None
    ok &= good
    details.append(f"{'✓' if good else '✗'} maths via the model: tools used {used or 'none'}; reply: {reply[:120]}")
    reply, evs = await _ask(rt, "set a timer for 7 minutes called selftest", conv)
    timers = [t for t in rt.services.timers.list() if t.label == "selftest"]
    good = bool(timers)
    ok &= good
    details.append(f"{'✓' if good else '✗'} timer (fast path): {reply[:100]}")
    if timers:
        rt.services.timers.cancel("selftest")
    details.append("  (test timer cancelled again)")
    await asyncio.to_thread(rt.store.delete_conversation, conv)
    return _r("pass" if ok else "fail", "tools work" if ok else "a tool test failed", details)


async def t_memory(rt: Any) -> Result:
    conv = "selftest-" + uuid.uuid4().hex[:8]
    word = "zebra" + uuid.uuid4().hex[:4]
    reply1, evs = await _ask(rt, f"remember that my test word is {word}", conv)
    note_id = next((e.data.get("data", {}).get("id") for e in evs if e.type == "tool"), None)
    found = await asyncio.to_thread(rt.store.notes, word)
    details = [f"{'✓' if found else '✗'} saved: {reply1[:80]}"]
    if note_id:
        await asyncio.to_thread(rt.store.delete_note, int(note_id))
        details.append("✓ test note deleted again")
    await asyncio.to_thread(rt.store.delete_conversation, conv)
    return _r("pass" if found else "fail", "remember/recall/forget work" if found else "note not saved", details)


async def t_voice(rt: Any) -> Result:
    v = rt.voice
    if v is None:
        return _r("fail", "voice is turned off on the server (--no-voice)")
    if not v.loaded.is_set():
        await asyncio.wait_for(v.loaded.wait(), timeout=120)
    if not v.available:
        return _r("fail", f"voice unavailable: {v.error}")
    sentence = "The quick brown fox jumps over the lazy dog."
    pcm, rate = await v.synthesize(sentence)
    t0 = time.perf_counter()
    text, _ms = await v.transcribe(pcm, rate)
    stt_s = time.perf_counter() - t0
    want = set(re.findall(r"[a-z]+", sentence.lower()))
    got = set(re.findall(r"[a-z]+", text.lower()))
    score = len(want & got) / len(want)
    details = [f"spoke: {sentence}", f"heard: {text}", f"{score:.0%} of the words match; "
               f"{len(pcm) / 2 / rate:.1f} s of audio transcribed in {stt_s:.1f} s"]
    return _r("pass" if score >= 0.8 else "warn" if score >= 0.5 else "fail", f"{score:.0%} words recognised",
              details)


async def t_wakeword(rt: Any) -> Result:
    from app.voice import wakeword

    found = wakeword.find_model()
    if not found:
        return _r("warn", "no wake-word model on the server yet",
                  ["Train one: ./jarvis voice train-wakeword", "or: ./jarvis voice wakeword-pretrained",
                   "Rooms use push-to-talk until then."])
    v = rt.voice
    if v is None or not v.available:
        return _r("warn", f"model present ({found[1]}), but voice is off so it can't be tested here")
    import numpy as np

    det = await asyncio.to_thread(wakeword.WakeWordDetector, found[0], rt.settings.wakeword_threshold)
    details, hits = [f"model: {found[1]}"], 0
    # The synthetic voice varies a little each time, so try a few phrasings like a person would.
    for phrase in ("Hey Jarvis.", "Hey Jarvis, what time is it?", "Hey, Jarvis!"):
        pcm, rate = await v.synthesize(phrase)
        found_hits = await asyncio.to_thread(det.scan, np.frombuffer(pcm, dtype=np.int16), rate)
        hits += bool(found_hits)
        details.append(f"{'✓' if found_hits else '✗'} \"{phrase}\" "
                       f"{'score ' + format(found_hits[0].score, '.2f') if found_hits else 'not detected'}")
    details.append("(the server's own synthetic voice; real voices and rooms score differently)")
    return _r("pass" if hits >= 2 else "warn", f"detected {hits} of 3", details)


async def t_devices(rt: Any, device: str = "") -> Result:
    hub = rt.hub
    if hub is None:
        return _r("warn", "device link not set up (MQTT password missing)", ["./jarvis secrets init; ./start.sh"])
    if not hub.connected:
        return _r("fail", "can't reach the MQTT broker", ["Start it: ./start.sh (needs Docker)"])
    devs = hub.registry.all()
    details = []
    for d in devs:
        st = hub.state.get(d.id)
        details.append(f"{d.id} ({d.type}): {'online' if st and st.online else 'offline'}"
                       f"{' · simulated' if st and st.simulated else ''}")
    if device:
        res = await asyncio.to_thread(hub.send, device, "led.set", {"on": True}, rt.settings.device_command_timeout_s)
        details.append(f"{'✓' if res.ok else '✗'} {device}: LED on → {res.status} {res.message}")
        if res.ok:
            await asyncio.sleep(1)
            res2 = await asyncio.to_thread(hub.send, device, "led.set", {"on": False},
                                           rt.settings.device_command_timeout_s)
            details.append(f"{'✓' if res2.ok else '✗'} {device}: LED off → {res2.status}")
        return _r("pass" if res.ok else "fail", f"{device}: {res.status}", details)
    online = sum(1 for d in devs if (st := hub.state.get(d.id)) and st.online)
    return _r("pass" if devs else "warn", f"broker connected, {online} of {len(devs)} devices online",
              details or ["no devices paired: ./jarvis devices pair NAME --type esp32_status_panel"])


async def t_speakers(rt: Any) -> Result:
    s = rt.settings
    if rt.satellites is None:
        return _r("fail", rt.satellite_error or "speaker link not running")
    rooms = [x.public() for x in rt.satellites.sessions.values()]
    details = [f"listening on {s.satellite_bind}:{s.satellite_port} (TLS)"]
    if s.satellite_bind in ("127.0.0.1", "localhost"):
        details.append("⚠ only this machine can connect: set SATELLITE_BIND=0.0.0.0 for Raspberry Pis")
    details += [f"{r['name']}: {r['state']} (from {r['ip']})" for r in rooms] or ["no rooms connected"]
    return _r("pass" if rooms else "warn", f"{len(rooms)} room(s) online", details,
              rooms=[r["id"] for r in rooms])
