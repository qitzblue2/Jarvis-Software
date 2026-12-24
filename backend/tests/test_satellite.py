"""Satellite link: TLS + pairing + auth, voice turn, timers announced back, multi-room arbitration, barge-in.

Uses the real brain (fast path, no LLM), real TLS WebSockets and a fake voice engine.
"""

import asyncio
import json
import os
import ssl

import numpy as np
import pytest

from tests.conftest import _free_port


class FakeVoice:
    available = True
    sample_rate = 16000
    error = ""

    def __init__(self, heard="what time is it", synth_delay=0.0):
        self.heard = heard
        self.synth_delay = synth_delay
        self.loaded = asyncio.Event()
        self.loaded.set()

    async def transcribe(self, pcm16, sr=16000):
        return self.heard, 1.0

    async def synthesize(self, text):
        await asyncio.sleep(self.synth_delay)
        return (np.sin(np.arange(1600) / 5) * 8000).astype(np.int16).tobytes(), 16000


def client_ctx():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


async def start(jarvis_env, voice=None):
    from app.brain.brain import Brain
    from app.brain.builtin import Services
    from app.brain.timers import TimerService
    from app.core.config import Settings
    from app.db.store import Store
    from app.satellite.registry import SatelliteRegistry
    from app.satellite.server import SatelliteServer

    s = Settings(_env_file=None, satellite_bind="127.0.0.1", satellite_port=_free_port())
    store = Store(f"sqlite:///{jarvis_env / 'j.db'}")
    timers = TimerService()
    svc = Services(settings=s, store=store, timers=timers)
    brain = Brain(svc, llm=None)
    sat = SatelliteServer(s, brain, voice or FakeVoice(), SatelliteRegistry())
    await sat.start()
    svc.announcer, svc.satellites_online, timers.notify = sat.announce, sat.online, sat.notify
    return sat, s


async def connect(s, sat_id, token):
    from websockets.asyncio.client import connect as ws_connect

    ws = await ws_connect(f"wss://127.0.0.1:{s.satellite_port}/", ssl=client_ctx(), max_size=8 * 2**20)
    await ws.send(json.dumps({"type": "hello", "v": 1, "id": sat_id, "token": token}))
    return ws, json.loads(await ws.recv())


async def until(ws, kind, timeout=5.0):
    """Collect messages until one of `kind` arrives; returns (that message, all JSON messages, audio bytes)."""
    seen, audio = [], 0
    async with asyncio.timeout(timeout):
        while True:
            m = await ws.recv()
            if isinstance(m, bytes):
                audio += len(m)
                continue
            m = json.loads(m)
            seen.append(m)
            if m["type"] == kind:
                return m, seen, audio


def test_pairing_file_and_tokens(jarvis_env):
    from app.satellite import tls
    from app.satellite.registry import SatelliteRegistry

    reg = SatelliteRegistry()
    sat, token = reg.pair("kitchen")
    out = reg.write_client_config(sat, token, ["192.168.1.10", "203.0.113.5"], 7443, tls.fingerprint())
    cfg = json.loads(out.read_text())
    assert oct(os.stat(out).st_mode & 0o777) == "0o600"
    assert cfg["servers"] == ["192.168.1.10:7443", "203.0.113.5:7443"]
    assert cfg["fingerprint"].startswith("sha256:") and len(cfg["fingerprint"]) == 71
    assert token not in reg.file.read_text()  # only the hash is stored
    assert reg.verify("kitchen", token) and not reg.verify("kitchen", "nope")
    new = reg.rotate("kitchen")
    assert not reg.verify("kitchen", token) and reg.verify("kitchen", new)
    with pytest.raises(ValueError):
        reg.pair("Bad Name!")


def test_auth_and_lockout(jarvis_env):
    async def run():
        from app.satellite.registry import SatelliteRegistry

        _, token = SatelliteRegistry().pair("kitchen")
        sat, s = await start(jarvis_env)
        try:
            ws, welcome = await connect(s, "kitchen", token)
            assert welcome["type"] == "welcome" and welcome["name"] == "Kitchen"
            await ws.close()
            for _ in range(8):
                ws, reply = await connect(s, "kitchen", "wrong")
                assert reply["type"] == "error" and reply["code"] == "auth"
                await ws.close()
            from websockets.exceptions import ConnectionClosed

            with pytest.raises(ConnectionClosed) as exc:  # now blocked: wrong tokens get cut off at once
                ws, _ = await connect(s, "kitchen", "wrong")
                await ws.recv()
            assert exc.value.rcvd.code == 4429
            ws, welcome = await connect(s, "kitchen", token)  # the real satellite still gets in
            assert welcome["type"] == "welcome"
            await ws.close()
        finally:
            await sat.stop()

    asyncio.run(run())


def test_voice_turn_and_timer_announcement(jarvis_env):
    async def run():
        from app.satellite.registry import SatelliteRegistry

        _, token = SatelliteRegistry().pair("kitchen")
        sat, s = await start(jarvis_env, FakeVoice(heard="set a timer for 1 second"))
        try:
            ws, _ = await connect(s, "kitchen", token)
            await ws.send(json.dumps({"type": "wake", "score": 0.9, "level_db": -20}))
            loud = (np.sin(np.arange(16000) / 3) * 12000).astype(np.int16)
            silence = np.zeros(16000, dtype=np.int16)
            for chunk in np.split(np.concatenate([silence[:8000], loud, silence]), 25):
                await ws.send(chunk.tobytes())
            done, seen, audio = await until(ws, "done")
            kinds = [m["type"] for m in seen]
            assert "listen_stop" in kinds and "transcript" in kinds and "audio_start" in kinds
            replies = [m["text"] for m in seen if m["type"] == "reply"]
            assert replies == ["Timer set for 1 second."] and audio > 0
            # ...and one second later JARVIS says so in this room, unprompted
            _done, seen, audio = await until(ws, "done", timeout=4)
            assert [m["text"] for m in seen if m["type"] == "reply"] == ["Your 1 second timer is done."]
            await ws.close()
        finally:
            await sat.stop()

    asyncio.run(run())


def test_loudest_room_answers(jarvis_env):
    async def run():
        from app.satellite.registry import SatelliteRegistry

        reg = SatelliteRegistry()
        _, t1 = reg.pair("kitchen")
        _, t2 = reg.pair("hall")
        sat, s = await start(jarvis_env)
        try:
            k, _ = await connect(s, "kitchen", t1)
            h, _ = await connect(s, "hall", t2)
            await k.send(json.dumps({"type": "wake", "level_db": -35}))
            await h.send(json.dumps({"type": "wake", "level_db": -18}))  # closer to the speaker
            cancel, _, _ = await until(k, "listen_cancel")
            assert cancel["reason"] == "another room"
            await asyncio.sleep(0.5)
            assert sat.sessions["hall"].state == "listening"
            await k.close()
            await h.close()
        finally:
            await sat.stop()

    asyncio.run(run())


def test_text_and_barge_in(jarvis_env):
    async def run():
        from app.satellite.registry import SatelliteRegistry

        _, token = SatelliteRegistry().pair("kitchen")
        sat, s = await start(jarvis_env, FakeVoice(synth_delay=1.0))
        try:
            ws, _ = await connect(s, "kitchen", token)
            await ws.send(json.dumps({"type": "text", "text": "what is 6 times 7"}))
            await until(ws, "reply")
            await ws.send(json.dumps({"type": "stop"}))  # user interrupts while JARVIS is still speaking
            done, _, _ = await until(ws, "done")
            assert done["reason"] == "cancelled"
            await ws.close()
        finally:
            await sat.stop()

    asyncio.run(run())


def test_announce_api_targets_rooms(jarvis_env):
    async def run():
        from app.satellite.registry import SatelliteRegistry

        reg = SatelliteRegistry()
        _, t1 = reg.pair("kitchen")
        _, t2 = reg.pair("hall")
        sat, s = await start(jarvis_env)
        try:
            k, _ = await connect(s, "kitchen", t1)
            h, _ = await connect(s, "hall", t2)
            assert await sat.announce("Dinner is ready", "kitchen") == ["Kitchen"]
            reply, _, _ = await until(k, "reply")
            assert reply["text"] == "Dinner is ready"
            assert sorted(await sat.announce("Goodnight")) == ["Hall", "Kitchen"]
            assert await sat.announce("hello", "garage") == []
            await k.close()
            await h.close()
        finally:
            await sat.stop()

    asyncio.run(run())
