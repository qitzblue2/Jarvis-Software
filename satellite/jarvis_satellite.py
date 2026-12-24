#!/usr/bin/env python3
"""JARVIS satellite: turns a Raspberry Pi (or any Linux box) with a mic + speaker into a JARVIS room.

- Listens for "Hey Jarvis" ON THE PI. Nothing is sent to the server until the wake
  word (or push-to-talk) is heard, and sending stops when you stop talking.
- Dials OUT to your JARVIS server over TLS, pinned to the server's certificate
  fingerprint from satellite.json. Works on your LAN and with a VPS on the internet.
- Plays JARVIS's spoken reply. Say "Hey Jarvis" again to interrupt.

Usage:
  python3 jarvis_satellite.py                       # normal mode (mic + speaker)
  python3 jarvis_satellite.py --list-devices        # show audio devices
  python3 jarvis_satellite.py --text "what time is it" --save-reply reply.wav   # test without a mic
  python3 jarvis_satellite.py --simulate-wav question.wav --save-reply reply.wav

Keys (normal mode, in a terminal): Enter = push-to-talk, m = mute/unmute, q = quit.
License: MIT (part of J.A.R.V.I.S.)
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import json
import logging
import math
import os
import queue
import signal
import ssl
import sys
import threading
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np

VERSION = "0.3.0"
MIC_RATE = 16000
CHUNK = 1280  # 80 ms, what openWakeWord expects
HERE = Path(__file__).resolve().parent
log = logging.getLogger("satellite")


def rms_db(x: np.ndarray) -> float:
    if x.size == 0:
        return -100.0
    v = float(np.sqrt(np.mean((x.astype(np.float32) / 32768.0) ** 2)))
    return 20 * math.log10(max(v, 1e-6))


def beep(rate: int, freq: float = 880, ms: int = 120, vol: float = 0.25) -> np.ndarray:
    t = np.arange(int(rate * ms / 1000)) / rate
    env = np.minimum(1, np.minimum(t, t[::-1]) * 60)
    return (np.sin(2 * np.pi * freq * t) * env * vol * 32767).astype(np.int16)


# ---------------------------------------------------------------- audio out
class Player:
    """Plays PCM in a background thread so the network loop never blocks."""

    def __init__(self, device: Any = None, volume: float = 1.0) -> None:
        self.device = device
        self.volume = volume
        self.q: queue.Queue[tuple[int, np.ndarray] | None] = queue.Queue()
        self.playing = threading.Event()
        self._stop = threading.Event()
        self._th = threading.Thread(target=self._run, daemon=True)
        self._th.start()

    def play(self, pcm: np.ndarray, rate: int) -> None:
        self._stop.clear()
        self.q.put((rate, pcm))

    def stop(self) -> None:
        """Barge-in: drop everything queued and cut the current sound."""
        self._stop.set()
        with contextlib.suppress(queue.Empty):
            while True:
                self.q.get_nowait()

    def busy(self) -> bool:
        return self.playing.is_set() or not self.q.empty()

    def _run(self) -> None:
        import sounddevice as sd

        stream = None
        rate_open = 0
        while True:
            item = self.q.get()
            if item is None:
                break
            rate, pcm = item
            if self._stop.is_set():
                continue
            try:
                if stream is None or rate != rate_open:
                    if stream is not None:
                        stream.close()
                    stream = sd.OutputStream(samplerate=rate, channels=1, dtype="int16", device=self.device)
                    stream.start()
                    rate_open = rate
                self.playing.set()
                data = np.clip(pcm.astype(np.float32) * self.volume, -32768, 32767).astype(np.int16)
                for i in range(0, len(data), rate // 10):
                    if self._stop.is_set():
                        break
                    stream.write(data[i:i + rate // 10])
            except Exception as exc:  # keep the satellite alive if the speaker hiccups
                log.warning("playback problem: %s", exc)
                stream = None
            finally:
                if self.q.empty():
                    self.playing.clear()


class WavSink:
    """--save-reply: collects the reply audio into a WAV file instead of a speaker."""

    def __init__(self, path: Path) -> None:
        self.path, self.rate, self.chunks = path, 22050, []  # type: ignore[var-annotated]

    def play(self, pcm: np.ndarray, rate: int) -> None:
        self.rate = rate
        self.chunks.append(pcm)

    def stop(self) -> None:
        pass

    def busy(self) -> bool:
        return False

    def save(self) -> float:
        pcm = np.concatenate(self.chunks) if self.chunks else np.zeros(0, dtype=np.int16)
        with wave.open(str(self.path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.rate)
            wf.writeframes(pcm.tobytes())
        return len(pcm) / self.rate


# ---------------------------------------------------------------- wake word
class WakeWord:
    def __init__(self, models_dir: Path, threshold: float) -> None:
        from openwakeword.model import Model

        os.environ.setdefault("OMP_NUM_THREADS", "1")
        self.model = Model(wakeword_models=[str(models_dir / "wakeword.onnx")], inference_framework="onnx",
                           melspec_model_path=str(models_dir / "melspec.onnx"),
                           embedding_model_path=str(models_dir / "embedding.onnx"))
        self.name = next(iter(self.model.models))
        self.threshold = threshold

    def score(self, chunk: np.ndarray) -> float:
        return float(self.model.predict(chunk)[self.name])

    def reset(self) -> None:
        self.model.reset()


# ---------------------------------------------------------------- the satellite
class Satellite:
    def __init__(self, cfg: dict[str, Any], args: argparse.Namespace) -> None:
        self.cfg, self.args = cfg, args
        self.models_dir = Path(args.models_dir)
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.player: Any = WavSink(Path(args.save_reply)) if args.save_reply else Player(args.output, args.volume)
        self.ws: Any = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.state = "idle"  # idle | listening | thinking
        self.muted = False
        self.wake: WakeWord | None = None
        self.want: dict[str, str] = {}
        self.listen_started = 0.0
        self.reply_rate = 22050
        self.file: dict[str, Any] | None = None
        self.in_audio = False
        self.done = asyncio.Event()
        self.quit = asyncio.Event()
        self.mic_q: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=200)
        self.led = Led(args.led_gpio)

    # ---------- connection ----------
    async def run(self) -> int:
        self.loop = asyncio.get_running_loop()
        delay = 1.0
        while not self.quit.is_set():
            for server in self.cfg["servers"]:
                try:
                    await self.session(server)
                    delay = 1.0
                except PinError as exc:
                    log.error("%s", exc)
                    return 2
                except AuthError as exc:
                    log.error("server refused this satellite: %s (re-pair with ./jarvis satellites rotate %s)",
                              exc, self.cfg["id"])
                    return 3
                except (TimeoutError, OSError) as exc:
                    log.warning("can't reach %s: %s", server, exc)
                except Exception as exc:
                    from websockets.exceptions import ConnectionClosed

                    if not isinstance(exc, ConnectionClosed):
                        raise
                    log.warning("connection to %s closed: %s", server, exc)
                if self.quit.is_set() or self.args.text or self.args.simulate_wav:
                    return 0 if self.done.is_set() else 1
            log.info("retrying in %.0fs", delay)
            try:
                await asyncio.wait_for(self.quit.wait(), timeout=delay)
            except TimeoutError:
                pass
            delay = min(delay * 2, 30)
        return 0

    async def session(self, server: str) -> None:
        from websockets.asyncio.client import connect

        host, _, port = server.rpartition(":")
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # we verify the exact certificate by fingerprint below
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        log.info("connecting to %s …", server)
        async with connect(f"wss://{host}:{port}/", ssl=ctx, max_size=8 * 2**20, open_timeout=10,
                           ping_interval=20, ping_timeout=20, compression=None) as ws:
            der = ws.transport.get_extra_info("ssl_object").getpeercert(binary_form=True)
            got = "sha256:" + hashlib.sha256(der).hexdigest()
            if got != self.cfg["fingerprint"]:
                raise PinError(f"server certificate fingerprint mismatch: expected {self.cfg['fingerprint']}, "
                               f"got {got}. Not sending the secret. (Reinstalled the server? Pair this Pi again.)")
            await ws.send(json.dumps({"type": "hello", "v": 1, "id": self.cfg["id"], "token": self.cfg["token"],
                                      "client": f"jarvis-satellite/{VERSION}"}))
            first = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
            if first.get("type") == "error":
                raise AuthError(first.get("message", "refused"))
            self.ws = ws
            log.info("connected to JARVIS as '%s'", first.get("name", self.cfg["id"]))
            await self.on_welcome(first)
            tasks = [asyncio.create_task(self.receiver(ws))]
            if self.args.text:
                tasks.append(asyncio.create_task(self.run_text(self.args.text)))
            elif self.args.simulate_wav:
                tasks.append(asyncio.create_task(self.run_wav(Path(self.args.simulate_wav))))
            else:
                tasks.append(asyncio.create_task(self.mic_loop()))
            done, pending = await asyncio.wait([*tasks, asyncio.create_task(self.quit.wait())],
                                               return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            for t in done:
                if t.exception():
                    raise t.exception()  # type: ignore[misc]
            self.ws = None

    async def send(self, obj: dict[str, Any]) -> None:
        if self.ws is not None:
            await self.ws.send(json.dumps(obj))

    async def on_welcome(self, w: dict[str, Any]) -> None:
        self.reply_rate = int(w.get("tts_rate", 22050))
        ww = w.get("wakeword") or {}
        if self.args.text or self.args.simulate_wav or self.args.no_wakeword:
            return
        if not ww.get("available"):
            log.warning("the server has no wake-word model yet: use push-to-talk (Enter). "
                        "Train one on the server: ./jarvis voice train-wakeword")
            return
        self.want = ww.get("files", {})
        if not self._have_all():
            log.info("downloading wake-word model from the server …")
            await self.send({"type": "get_wakeword"})
        else:
            self.load_wakeword()

    def _have_all(self) -> bool:
        return bool(self.want) and all(_sha(self.models_dir / f"{r}.onnx") == h for r, h in self.want.items())

    def load_wakeword(self) -> None:
        try:
            self.wake = WakeWord(self.models_dir, self.args.threshold)
            log.info("wake word ready (threshold %.2f). Say \"Hey Jarvis\".", self.args.threshold)
        except Exception as exc:
            log.warning("wake word unavailable (%s): push-to-talk only. Install: pip install openwakeword "
                        "--no-deps onnxruntime", exc)

    # ---------- receiving ----------
    async def receiver(self, ws: Any) -> None:
        async for msg in ws:
            if isinstance(msg, bytes):
                if self.file is not None:
                    self.file["buf"] += msg
                elif self.in_audio:
                    self.player.play(np.frombuffer(msg, dtype=np.int16).copy(), self.reply_rate)
                continue
            m = json.loads(msg)
            t = m.get("type")
            if t == "listen_stop" or t == "listen_cancel":
                if self.state == "listening":
                    self.state = "thinking" if t == "listen_stop" and m.get("reason") != "no_speech" else "idle"
                    self.led.set(self.state)
                    if t == "listen_cancel":
                        log.info("(another room is answering)")
            elif t == "transcript":
                print(f"\n  you:    {m.get('text', '')}", flush=True)
            elif t == "audio_start":
                self.reply_rate = int(m.get("rate", self.reply_rate))
                self.in_audio = True
            elif t == "reply":
                print(f"  jarvis: {m.get('text', '')}", flush=True)
            elif t == "audio_end":
                self.in_audio = False
            elif t == "done":
                self.state = "idle"
                self.led.set("idle")
                self.done.set()
            elif t == "file_start":
                self.file = {"role": m["role"], "sha": m["sha256"], "buf": bytearray()}
            elif t == "file_end" and self.file is not None:
                f, self.file = self.file, None
                if hashlib.sha256(f["buf"]).hexdigest() == f["sha"]:
                    (self.models_dir / f"{f['role']}.onnx").write_bytes(bytes(f["buf"]))
                    if self._have_all() and self.wake is None:
                        self.load_wakeword()
                else:
                    log.warning("wake-word file %s arrived damaged; ignoring", f["role"])
            elif t == "error":
                log.warning("server: %s", m.get("message"))

    # ---------- test modes ----------
    async def run_text(self, text: str) -> None:
        self.done.clear()
        await self.send({"type": "text", "text": text})
        await asyncio.wait_for(self.done.wait(), timeout=300)
        await self.finish_test()

    async def run_wav(self, path: Path) -> None:
        with wave.open(str(path)) as wf:
            rate, raw = wf.getframerate(), wf.readframes(wf.getnframes())
            pcm = np.frombuffer(raw, dtype=np.int16)
            if wf.getnchannels() == 2:
                pcm = pcm[::2]
        if rate != MIC_RATE:
            idx = np.arange(0, len(pcm), rate / MIC_RATE)
            pcm = np.interp(idx, np.arange(len(pcm)), pcm).astype(np.int16)
        pcm = np.concatenate([pcm, np.zeros(MIC_RATE * 2, dtype=np.int16)])  # trailing silence ends the turn
        self.done.clear()
        self.state = "listening"
        await self.send({"type": "wake", "score": 1.0, "level_db": rms_db(pcm)})
        for i in range(0, len(pcm), CHUNK):
            if self.state != "listening":
                break
            await self.ws.send(pcm[i:i + CHUNK].tobytes())
            await asyncio.sleep(CHUNK / MIC_RATE * 0.5)  # 2x real time
        await asyncio.wait_for(self.done.wait(), timeout=300)
        await self.finish_test()

    async def finish_test(self) -> None:
        if isinstance(self.player, WavSink):
            secs = self.player.save()
            print(f"\n  saved {secs:.1f}s of reply audio to {self.player.path}", flush=True)
        self.quit.set()

    # ---------- live microphone ----------
    async def mic_loop(self) -> None:
        import sounddevice as sd

        loop = asyncio.get_running_loop()

        def cb(indata: np.ndarray, frames: int, t: Any, status: Any) -> None:
            if self.muted:
                return
            chunk = indata[:, 0].copy()
            with contextlib.suppress(asyncio.QueueFull, RuntimeError):
                loop.call_soon_threadsafe(self.mic_q.put_nowait, chunk)

        threading.Thread(target=self.keyboard, daemon=True).start()
        with sd.InputStream(samplerate=MIC_RATE, channels=1, dtype="int16", blocksize=CHUNK, device=self.args.input,
                            callback=cb):
            log.info("listening%s. Enter = push-to-talk, m = mute, q = quit",
                     " for \"Hey Jarvis\"" if self.wake else " (push-to-talk only)")
            self.led.set("idle")
            await self.send({"type": "status", "muted": self.muted, "volume": int(self.args.volume * 100)})
            while True:
                chunk = await self.mic_q.get()
                if self.state == "listening":
                    await self.ws.send(chunk.tobytes())
                    if time.time() - self.listen_started > 20:
                        await self.send({"type": "audio_end"})
                        self.state = "thinking"
                    continue
                if self.wake is None:
                    continue
                score = self.wake.score(chunk)
                need = max(self.args.threshold, 0.8) if self.player.busy() else self.args.threshold
                if score >= need:
                    await self.start_listening(score, rms_db(chunk), wake=True)

    async def start_listening(self, score: float, level: float, wake: bool) -> None:
        self.player.stop()  # barge-in
        if wake and self.wake:
            self.wake.reset()
        self.player.play(beep(self.reply_rate), self.reply_rate)
        self.state = "listening"
        self.listen_started = time.time()
        self.led.set("listening")
        print("\n  ● listening…", flush=True)
        await self.send({"type": "wake", "score": round(score, 3), "level_db": round(level, 1)} if wake
                        else {"type": "ptt_start"})

    def keyboard(self) -> None:
        if not sys.stdin.isatty():
            return
        for line in sys.stdin:
            cmd = line.strip().lower()
            if self.loop is None:
                continue
            if cmd == "q":
                self.loop.call_soon_threadsafe(self.quit.set)
                return
            if cmd == "m":
                self.muted = not self.muted
                print(f"  microphone {'MUTED' if self.muted else 'on'}", flush=True)
                self.led.set("muted" if self.muted else "idle")
                asyncio.run_coroutine_threadsafe(self.send({"type": "status", "muted": self.muted}), self.loop)
            elif cmd == "":
                if self.state == "listening":
                    asyncio.run_coroutine_threadsafe(self.send({"type": "audio_end"}), self.loop)
                    self.state = "thinking"
                elif not self.muted:
                    asyncio.run_coroutine_threadsafe(self.start_listening(1.0, 0.0, wake=False), self.loop)


class Led:
    """Optional status LED on a GPIO pin (needs gpiozero). On = listening, blink = thinking."""

    def __init__(self, pin: int | None) -> None:
        self.led: Any = None
        if pin is None:
            return
        try:
            from gpiozero import LED

            self.led = LED(pin)
        except Exception as exc:
            log.warning("LED on GPIO %s unavailable: %s", pin, exc)

    def set(self, state: str) -> None:
        if self.led is None:
            return
        if state == "listening":
            self.led.on()
        elif state == "thinking":
            self.led.blink(0.15, 0.15)
        else:
            self.led.off()


class PinError(Exception):
    pass


class AuthError(Exception):
    pass


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else ""


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", default=str(HERE / "satellite.json"), help="pairing file from the server")
    p.add_argument("--models-dir", default=str(HERE / "models"))
    p.add_argument("--input", help="microphone device number or name (see --list-devices)")
    p.add_argument("--output", help="speaker device number or name")
    p.add_argument("--volume", type=float, default=1.0, help="0.0-2.0")
    p.add_argument("--threshold", type=float, default=0.5, help="wake-word sensitivity (higher = stricter)")
    p.add_argument("--no-wakeword", action="store_true", help="push-to-talk only")
    p.add_argument("--led-gpio", type=int, help="GPIO pin of a status LED (optional, needs gpiozero)")
    p.add_argument("--list-devices", action="store_true")
    p.add_argument("--text", help="test: send this text instead of using the microphone")
    p.add_argument("--simulate-wav", help="test: send this WAV file as if spoken after the wake word")
    p.add_argument("--save-reply", help="test: write the spoken reply to this WAV file instead of playing it")
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args()
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, format="%(asctime)s %(message)s",
                        datefmt="%H:%M:%S")
    for noisy in ("websockets", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if a.list_devices:
        import sounddevice as sd

        print(sd.query_devices())
        return 0
    for attr in ("input", "output"):
        v = getattr(a, attr)
        if v is not None and str(v).isdigit():
            setattr(a, attr, int(v))
    cfg_path = Path(a.config)
    if not cfg_path.exists():
        print(f"✗ {cfg_path} not found. On the server run: ./jarvis satellites pair <room>  and copy the file here.")
        return 1
    if cfg_path.stat().st_mode & 0o077:
        cfg_path.chmod(0o600)  # it holds this satellite's secret
    cfg = json.loads(cfg_path.read_text())
    sat = Satellite(cfg, a)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        return asyncio.run(sat.run())
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
