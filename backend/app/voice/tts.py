"""Local text-to-speech with Piper. Nothing leaves the machine."""

from __future__ import annotations

import io
import logging
import time
import wave
from dataclasses import dataclass
from pathlib import Path

from . import voices

log = logging.getLogger("jarvis.voice.tts")


@dataclass
class SpeechResult:
    wav_bytes: bytes
    sample_rate: int
    seconds: float
    synth_ms: float


class Speaker:
    def __init__(self, voice_id: str, use_cuda: bool = False) -> None:
        from piper_tts import PiperVoice  # imported lazily: optional dependency

        self.voice_id = voice_id
        path = voices.ensure(voice_id)
        self.voice = PiperVoice.load(path, use_cuda=use_cuda)
        self.sample_rate = self.voice.config.sample_rate
        self.num_speakers = getattr(self.voice.config, "num_speakers", 1)

    def synthesize(self, text: str, speaker_id: int | None = None, length_scale: float | None = None,
                   noise_scale: float | None = None, noise_w_scale: float | None = None) -> SpeechResult:
        from piper_tts import SynthesisConfig

        text = text.strip()
        if not text:
            raise ValueError("nothing to say")
        if len(text) > 2000:
            raise ValueError("text too long for one utterance (max 2000 characters)")
        cfg = SynthesisConfig(speaker_id=speaker_id, length_scale=length_scale, noise_scale=noise_scale,
                              noise_w_scale=noise_w_scale)
        buf = io.BytesIO()
        t0 = time.perf_counter()
        with wave.open(buf, "wb") as wf:
            self.voice.synthesize_wav(text, wf, syn_config=cfg)
        ms = (time.perf_counter() - t0) * 1000
        data = buf.getvalue()
        with wave.open(io.BytesIO(data)) as wf:
            secs = wf.getnframes() / wf.getframerate()
        return SpeechResult(data, self.sample_rate, secs, round(ms, 1))

    def to_file(self, text: str, out: Path, **kw: float | int | None) -> SpeechResult:
        res = self.synthesize(text, **kw)  # type: ignore[arg-type]
        out.write_bytes(res.wav_bytes)
        return res
