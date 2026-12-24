"""Shared speech engine for the server: one Whisper + one Piper, loaded once.

CPU work is serialised with a lock so a small VPS never runs two heavy jobs at
the same time. If the voice extras are not installed, `available` is False and
the satellites fall back to text only.
"""

from __future__ import annotations

import asyncio
import io
import logging
import time
import wave
from typing import Any

import numpy as np

from app.core.config import Settings

log = logging.getLogger("jarvis.voice.engine")


class VoiceEngine:
    def __init__(self, settings: Settings) -> None:
        self.s = settings
        self.stt: Any = None
        self.tts: Any = None
        self.error: str = ""
        self.loaded = asyncio.Event()
        self._lock = asyncio.Lock()

    @property
    def available(self) -> bool:
        return self.stt is not None and self.tts is not None

    @property
    def sample_rate(self) -> int:
        return int(self.tts.sample_rate) if self.tts else 22050

    async def load(self) -> None:
        """Load models in a thread (takes a few seconds); the API is usable meanwhile."""
        try:
            await asyncio.to_thread(self._load)
        except Exception as exc:  # missing extras or models: run without voice, say why
            self.error = f"{type(exc).__name__}: {exc}"
            log.warning("voice disabled: %s", self.error)
        finally:
            self.loaded.set()

    def _load(self) -> None:
        from .stt import Transcriber
        from .tts import Speaker

        t0 = time.perf_counter()
        self.tts = Speaker(self.s.voice_name)
        self.stt = Transcriber(self.s.stt_model, self.s.stt_device)
        log.info("voice ready in %.1fs (STT %s on %s, voice %s)", time.perf_counter() - t0, self.s.stt_model,
                 self.stt.device, self.s.voice_name)

    async def transcribe(self, pcm16: bytes, sr: int = 16000) -> tuple[str, float]:
        if self.stt is None:
            raise RuntimeError(self.error or "speech-to-text is not loaded")
        audio = np.frombuffer(pcm16, dtype=np.int16)
        async with self._lock:
            t = await asyncio.to_thread(self.stt.transcribe, audio, sr)
        return t.text, t.stt_ms

    async def synthesize(self, text: str) -> tuple[bytes, int]:
        """Returns raw 16-bit mono PCM and its sample rate."""
        if self.tts is None:
            raise RuntimeError(self.error or "text-to-speech is not loaded")
        async with self._lock:
            res = await asyncio.to_thread(self.tts.synthesize, text)
        with wave.open(io.BytesIO(res.wav_bytes)) as wf:
            return wf.readframes(wf.getnframes()), wf.getframerate()
