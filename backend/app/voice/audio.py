"""Audio helpers: WAV I/O, resampling, simple energy VAD. No audio is written to disk here."""

from __future__ import annotations

import io
import wave
from math import gcd
from pathlib import Path

import numpy as np

TARGET_SR = 16000


def read_wav(src: Path | bytes) -> tuple[np.ndarray, int]:
    """Return mono int16 samples and sample rate."""
    with wave.open(io.BytesIO(src) if isinstance(src, bytes) else str(src)) as wf:
        sr, ch, width = wf.getframerate(), wf.getnchannels(), wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if width != 2:
        raise ValueError("only 16-bit PCM WAV is supported")
    x = np.frombuffer(raw, dtype=np.int16)
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1).astype(np.int16)
    return x, sr


def resample(x: np.ndarray, sr: int, target: int = TARGET_SR) -> np.ndarray:
    if sr == target:
        return x
    from scipy.signal import resample_poly

    g = gcd(sr, target)
    y = resample_poly(x.astype(np.float32), target // g, sr // g)
    return np.clip(y, -32768, 32767).astype(np.int16)


def to_wav_bytes(x: np.ndarray, sr: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(x.astype(np.int16).tobytes())
    return buf.getvalue()


def rms_db(frame: np.ndarray) -> float:
    if frame.size == 0:
        return -120.0
    rms = np.sqrt(np.mean((frame.astype(np.float32) / 32768.0) ** 2))
    return float(20 * np.log10(max(rms, 1e-6)))


class Endpointer:
    """Decides when the user has finished speaking (energy-based, adaptive noise floor)."""

    def __init__(self, sr: int = TARGET_SR, frame_ms: int = 30, silence_ms: int = 700,
                 max_s: float = 15.0, margin_db: float = 10.0) -> None:
        self.frame = sr * frame_ms // 1000
        self.silence_frames = silence_ms // frame_ms
        self.max_frames = int(max_s * 1000 / frame_ms)
        self.margin = margin_db
        self.floor = -60.0
        self.heard_speech = False
        self.quiet = 0
        self.n = 0

    def push(self, frame: np.ndarray) -> bool:
        """Feed one frame; returns True when the utterance is complete."""
        self.n += 1
        level = rms_db(frame)
        if not self.heard_speech:
            self.floor = 0.95 * self.floor + 0.05 * level if level < self.floor + self.margin else self.floor
        speech = level > self.floor + self.margin
        if speech:
            self.heard_speech = True
            self.quiet = 0
        elif self.heard_speech:
            self.quiet += 1
        return (self.heard_speech and self.quiet >= self.silence_frames) or self.n >= self.max_frames
