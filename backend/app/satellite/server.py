"""Satellite server: Raspberry Pi speakers/mics connect here over TLS WebSockets.

The Pi always dials OUT to the server, so the same setup works on a home server
(LAN) and on a VPS (internet) without opening anything at home.

Protocol v1 (JSON text frames + binary frames; see docs/SATELLITE.md):
  Pi -> server: hello, wake, ptt_start, <PCM16 16 kHz mono audio>, audio_end, text, stop, status, get_wakeword
  server -> Pi: welcome, error, listen_cancel, listen_stop, transcript, audio_start, reply, <PCM16 audio>,
                audio_end, done, file_start, <file bytes>, file_end
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
import uuid
from collections import defaultdict, deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from app.brain.brain import Brain, SentenceSplitter, speakable
from app.brain.tools import ToolContext
from app.core.config import Settings
from app.voice.audio import Endpointer
from app.voice.engine import VoiceEngine

from . import tls
from .registry import SatelliteRegistry

log = logging.getLogger("jarvis.satellite")
PROTOCOL_VERSION = 1
MIC_RATE = 16000
FRAME_BYTES = MIC_RATE * 30 // 1000 * 2  # 30 ms of 16-bit audio for the endpointer
MAX_UTTERANCE_BYTES = MIC_RATE * 2 * 20  # 20 s hard cap
NO_SPEECH_S = 6.0
ELECTION_S = 0.35  # when several rooms hear "Hey Jarvis", the loudest one within this window answers
CONVERSATION_IDLE_S = 600
AUTH_FAIL_LIMIT, AUTH_FAIL_WINDOW_S = 8, 600


class Session:
    def __init__(self, server: SatelliteServer, ws: ServerConnection, sat_id: str, name: str, ip: str) -> None:
        self.server, self.ws, self.id, self.name, self.ip = server, ws, sat_id, name, ip
        self.state = "idle"  # idle | electing | listening | thinking
        self.audio = bytearray()
        self.fed = 0
        self.endpointer: Endpointer | None = None
        self.level = -99.0
        self.task: asyncio.Task[None] | None = None
        self.speak_lock = asyncio.Lock()
        self.conv_id = uuid.uuid4().hex
        self.last_active = time.time()
        self.connected_at = time.time()
        self.muted = False
        self.volume: int | None = None
        self.client = ""

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "ip": self.ip, "state": self.state, "muted": self.muted,
                "volume": self.volume, "client": self.client, "connected_s": round(time.time() - self.connected_at)}

    async def send(self, obj: dict[str, Any]) -> None:
        try:
            await self.ws.send(json.dumps(obj))
        except ConnectionClosed:
            pass

    async def send_bytes(self, data: bytes) -> None:
        try:
            await self.ws.send(data)
        except ConnectionClosed:
            pass

    def conversation(self) -> str:
        if time.time() - self.last_active > CONVERSATION_IDLE_S:
            self.conv_id = uuid.uuid4().hex
        self.last_active = time.time()
        return self.conv_id

    def cancel_task(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
        self.task = None

    # ---------- listening ----------
    def start_listening(self, level: float, elect: bool) -> None:
        self.cancel_task()  # barge-in: a new wake word interrupts the current answer
        self.audio = bytearray()
        self.fed = 0
        self.endpointer = Endpointer(sr=MIC_RATE)
        self.level = level
        self.state = "electing" if elect else "listening"
        if elect:
            self.server.arbiter.join(self, level)

    def election_result(self, won: bool) -> None:
        if self.state != "electing":
            return
        if won:
            self.state = "listening"
            self._feed()
        else:
            self.state, self.audio = "idle", bytearray()
            asyncio.get_running_loop().create_task(self.send({"type": "listen_cancel", "reason": "another room"}))

    async def on_audio(self, chunk: bytes) -> None:
        if self.state not in ("electing", "listening"):
            return  # audio outside a listening window is dropped, never stored
        self.audio += chunk
        if len(self.audio) > MAX_UTTERANCE_BYTES:
            await self.finish_listening()
            return
        if self.state == "listening":
            self._feed()

    def _feed(self) -> None:
        ep = self.endpointer
        if ep is None:
            return
        while self.fed + FRAME_BYTES <= len(self.audio):
            frame = np.frombuffer(bytes(self.audio[self.fed:self.fed + FRAME_BYTES]), dtype=np.int16)
            self.fed += FRAME_BYTES
            if ep.push(frame):
                asyncio.get_running_loop().create_task(self.finish_listening())
                return
            if not ep.heard_speech and ep.n * 0.03 > NO_SPEECH_S:
                self.state, self.audio = "idle", bytearray()
                asyncio.get_running_loop().create_task(self._no_speech())
                return

    async def _no_speech(self) -> None:
        await self.send({"type": "listen_stop", "reason": "no_speech"})
        await self.send({"type": "done", "reason": "no_speech"})

    async def finish_listening(self) -> None:
        if self.state not in ("listening", "electing"):
            return
        if self.state == "electing":
            return  # audio_end before the election finished: the result will arrive in a moment
        self.state = "thinking"
        pcm = bytes(self.audio)
        self.audio = bytearray()
        await self.send({"type": "listen_stop", "reason": "end_of_speech"})
        self.task = asyncio.get_running_loop().create_task(self.server.process_audio(self, pcm))


class Arbiter:
    """Picks one room when several satellites hear the wake word at once."""

    def __init__(self) -> None:
        self.candidates: list[tuple[Session, float]] | None = None

    def join(self, sess: Session, level: float) -> None:
        if self.candidates is None:
            self.candidates = []
            asyncio.get_running_loop().call_later(ELECTION_S, self._decide)
        self.candidates.append((sess, level))

    def _decide(self) -> None:
        cands, self.candidates = self.candidates or [], None
        live = [(s, lv) for s, lv in cands if s.state == "electing"]
        if not live:
            return
        winner = max(live, key=lambda c: c[1])[0]
        for s, _ in live:
            s.election_result(s is winner)


class SatelliteServer:
    def __init__(self, settings: Settings, brain: Brain, voice: VoiceEngine | Any,
                 registry: SatelliteRegistry | None = None) -> None:
        self.s = settings
        self.brain = brain
        self.voice = voice
        self.registry = registry or SatelliteRegistry()
        self.sessions: dict[str, Session] = {}
        self.arbiter = Arbiter()
        self._server: Server | None = None
        self._fails: dict[str, deque[float]] = defaultdict(deque)
        self.listeners: list[Callable[[str, dict[str, Any]], None]] = []

    # ---------- lifecycle ----------
    async def start(self) -> None:
        self._server = await serve(self._handler, self.s.satellite_bind, self.s.satellite_port,
                                   ssl=tls.server_context(), max_size=65536, ping_interval=20, ping_timeout=20,
                                   compression=None, open_timeout=10)
        log.info("satellite server listening on %s:%s (TLS)", self.s.satellite_bind, self.s.satellite_port)
        self._prep = asyncio.get_running_loop().create_task(asyncio.to_thread(self._prepare_wakeword))

    @staticmethod
    def _prepare_wakeword() -> None:
        """Satellites need the shared feature models too; fetch them once if a wake word exists."""
        try:
            from app.voice import wakeword

            if wakeword.find_model():
                wakeword.ensure_feature_models()
        except Exception as exc:  # no network / no openwakeword: satellites fall back to push-to-talk
            log.warning("wake word not available for satellites: %s", exc)

    async def stop(self) -> None:
        for sess in list(self.sessions.values()):
            sess.cancel_task()
        if self._server:
            self._server.close()
            await self._server.wait_closed()

    def online(self) -> list[str]:
        return sorted(s.name for s in self.sessions.values())

    def _emit(self, kind: str, data: dict[str, Any]) -> None:
        for fn in list(self.listeners):
            try:
                fn(kind, data)
            except Exception:
                log.exception("satellite listener failed")

    # ---------- connection ----------
    def _blocked(self, ip: str) -> bool:
        q = self._fails[ip]
        while q and time.time() - q[0] > AUTH_FAIL_WINDOW_S:
            q.popleft()
        return len(q) >= AUTH_FAIL_LIMIT

    async def _handler(self, ws: ServerConnection) -> None:
        ip = str((ws.remote_address or ("?",))[0])
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=10)
            hello = json.loads(raw) if isinstance(raw, str) else {}
        except (TimeoutError, ConnectionClosed, json.JSONDecodeError):
            await ws.close(4400, "expected hello")
            return
        sat = None
        if hello.get("type") == "hello" and isinstance(hello.get("id"), str) and isinstance(hello.get("token"), str):
            sat = self.registry.verify(hello["id"], hello["token"])
        if sat is None and self._blocked(ip):
            await ws.close(4429, "too many failed logins, try later")
            return
        if sat is None:
            self._fails[ip].append(time.time())
            log.warning("satellite login refused from %s (id=%r)", ip, hello.get("id"))
            await ws.send(json.dumps({"type": "error", "code": "auth", "message": "unknown satellite or bad token"}))
            await ws.close(4401, "unauthorized")
            return
        old = self.sessions.get(sat.id)
        if old is not None:
            old.cancel_task()
            await old.ws.close(4000, "replaced by a new connection")
        sess = Session(self, ws, sat.id, sat.name, ip)
        sess.client = str(hello.get("client", ""))[:64]
        self.sessions[sat.id] = sess
        log.info("satellite %s connected from %s", sat.id, ip)
        self._emit("connected", sess.public())
        await sess.send({"type": "welcome", "v": PROTOCOL_VERSION, "id": sat.id, "name": sat.name,
                         "voice": self.voice.available, "tts_rate": self.voice.sample_rate,
                         "wakeword": self._wakeword_info()})
        try:
            async for msg in ws:
                if isinstance(msg, bytes):
                    await sess.on_audio(msg)
                else:
                    await self._on_message(sess, msg)
        except ConnectionClosed:
            pass
        finally:
            sess.cancel_task()
            if self.sessions.get(sat.id) is sess:
                del self.sessions[sat.id]
            log.info("satellite %s disconnected", sat.id)
            self._emit("disconnected", {"id": sat.id})

    async def _on_message(self, sess: Session, raw: str) -> None:
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            return
        kind = msg.get("type")
        if kind == "wake":
            level = float(msg.get("level_db", -40)) if isinstance(msg.get("level_db"), int | float) else -40.0
            sess.start_listening(level, elect=True)
        elif kind == "ptt_start":
            sess.start_listening(0.0, elect=False)
        elif kind == "audio_end":
            await sess.finish_listening()
        elif kind == "text" and isinstance(msg.get("text"), str):
            sess.cancel_task()
            sess.state = "thinking"
            sess.task = asyncio.get_running_loop().create_task(self.process_text(sess, msg["text"][:1000]))
        elif kind == "stop":
            sess.cancel_task()
            sess.state = "idle"
        elif kind == "status":
            sess.muted = bool(msg.get("muted", sess.muted))
            vol = msg.get("volume")
            sess.volume = int(vol) if isinstance(vol, int | float) else sess.volume
        elif kind == "get_wakeword":
            await self._send_wakeword(sess)

    # ---------- the voice turn ----------
    async def process_audio(self, sess: Session, pcm: bytes) -> None:
        try:
            if not self.voice.available:
                await self._reply(sess, "Speech recognition isn't available on the server.")
                return
            text, ms = await self.voice.transcribe(pcm, MIC_RATE)
            await sess.send({"type": "transcript", "text": text, "stt_ms": ms})
            self._emit("transcript", {"id": sess.id, "text": text})
            if not text.strip() or len(text.strip()) < 2:
                await self._reply(sess, "Sorry, I didn't catch that.")
                return
            await self.process_text(sess, text)
        except asyncio.CancelledError:
            await sess.send({"type": "done", "reason": "cancelled"})
            raise
        except Exception as exc:
            log.exception("voice turn failed")
            await sess.send({"type": "error", "code": "server", "message": str(exc)[:200]})
            await sess.send({"type": "done", "reason": "error"})
        finally:
            if sess.state == "thinking":
                sess.state = "idle"

    async def process_text(self, sess: Session, text: str) -> None:
        ctx = ToolContext(f"satellite:{sess.id}", sess.conversation(), sess.id)
        splitter = SentenceSplitter()
        stop = False
        try:
            async with sess.speak_lock:
                started = False

                async def say(sentence: str) -> None:
                    nonlocal started
                    if not started:
                        await self._audio_start(sess)
                        started = True
                    await self._speak_sentence(sess, sentence)

                async for ev in self.brain.handle(text, ctx):
                    if ev.type in ("text", "error"):
                        for sentence in splitter.feed(ev.text if ev.type == "text" else ev.text + "\n"):
                            await say(sentence)
                    elif ev.type == "action" and ev.text == "stop":
                        stop = True
                    elif ev.type == "done":
                        for sentence in splitter.flush():
                            await say(sentence)
                        self._emit("reply", {"id": sess.id, "text": ev.text, "route": ev.data.get("route")})
                if started:
                    await sess.send({"type": "audio_end"})
            await sess.send({"type": "done", "reason": "stopped" if stop else "ok"})
        except asyncio.CancelledError:
            await sess.send({"type": "audio_end"})
            await sess.send({"type": "done", "reason": "cancelled"})
            raise
        finally:
            if sess.state == "thinking":
                sess.state = "idle"

    async def _audio_start(self, sess: Session) -> None:
        await sess.send({"type": "audio_start", "rate": self.voice.sample_rate, "format": "s16le", "channels": 1,
                         "voice": self.voice.available})

    async def _speak_sentence(self, sess: Session, sentence: str) -> None:
        await sess.send({"type": "reply", "text": sentence})
        if not self.voice.available:
            return
        spoken = speakable(sentence)
        if not spoken:
            return
        pcm, _rate = await self.voice.synthesize(spoken)
        for i in range(0, len(pcm), 32768):
            await sess.send_bytes(pcm[i:i + 32768])

    async def _reply(self, sess: Session, text: str) -> None:
        async with sess.speak_lock:
            await self._audio_start(sess)
            await self._speak_sentence(sess, text)
            await sess.send({"type": "audio_end"})
        await sess.send({"type": "done", "reason": "ok"})

    # ---------- announcements (timers, "tell the kitchen dinner is ready") ----------
    async def announce(self, text: str, room: str | None = None) -> list[str]:
        key = (room or "").strip().lower().replace(" ", "_")
        targets = [s for s in self.sessions.values()
                   if not key or key in (s.id, s.name.lower().replace(" ", "_"))]
        reached = []
        for sess in targets:
            try:
                await self._reply(sess, text)
                reached.append(sess.name)
            except Exception:
                log.exception("announce to %s failed", sess.id)
        return reached

    async def notify(self, text: str, satellite_id: str | None) -> None:
        """Timer finished: speak in the room that set it, or everywhere if that room is gone."""
        if satellite_id and satellite_id in self.sessions:
            await self.announce(text, satellite_id)
        else:
            await self.announce(text)

    # ---------- wake word distribution ----------
    def _wakeword_files(self) -> list[tuple[str, Path]]:
        try:
            from app.voice import wakeword
        except ImportError:
            return []
        found = wakeword.find_model()
        if not found:
            return []
        feat = wakeword.feature_models_dir()
        files = [("wakeword", found[0]), ("melspec", feat / "melspectrogram.onnx"),
                 ("embedding", feat / "embedding_model.onnx")]
        return files if all(p.exists() for _, p in files) else []  # all three or nothing

    def _wakeword_info(self) -> dict[str, Any]:
        files = self._wakeword_files()
        if not files:
            return {"available": False}
        return {"available": True, "files": {role: hashlib.sha256(p.read_bytes()).hexdigest() for role, p in files}}

    async def _send_wakeword(self, sess: Session) -> None:
        files = self._wakeword_files()
        if not files:
            await sess.send({"type": "error", "code": "no_wakeword",
                             "message": "no wake-word model on the server yet (./jarvis voice train-wakeword)"})
            return
        async with sess.speak_lock:
            for role, path in files:
                data = path.read_bytes()
                await sess.send({"type": "file_start", "role": role, "name": path.name, "size": len(data),
                                 "sha256": hashlib.sha256(data).hexdigest()})
                for i in range(0, len(data), 49152):
                    await sess.send_bytes(data[i:i + 49152])
                await sess.send({"type": "file_end", "role": role})
