"""Local speech-to-text with faster-whisper (CTranslate2). Uses the T4 when available."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.core import paths

from .audio import TARGET_SR, read_wav, resample

log = logging.getLogger("jarvis.voice.stt")
MODELS = ["tiny.en", "base.en", "small.en", "medium.en", "distil-large-v3", "large-v3-turbo", "large-v3"]


def pick_device(pref: str = "auto") -> tuple[str, str]:
    if pref == "cpu":
        return "cpu", "int8"
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda", "float16"  # Tesla T4: fp16 tensor cores
    except Exception:  # noqa: S110 - any CUDA probing problem means CPU
        pass
    if pref == "cuda":
        raise RuntimeError("CUDA requested but no NVIDIA GPU is visible to CTranslate2")
    return "cpu", "int8"


@dataclass
class Transcript:
    text: str
    language: str
    audio_s: float
    stt_ms: float
    device: str


class Transcriber:
    def __init__(self, model: str = "base.en", device: str = "auto") -> None:
        from faster_whisper import WhisperModel

        self.device, compute = pick_device(device)
        self.model_name = model
        t0 = time.perf_counter()
        root = str(paths.ensure(paths.data_dir() / "models" / "whisper"))
        try:  # already downloaded: load without asking the Hugging Face Hub again
            self.model = WhisperModel(model, device=self.device, compute_type=compute,
                                      download_root=root, local_files_only=True)
        except Exception:  # first run (or incomplete download): fetch it
            self.model = WhisperModel(model, device=self.device, compute_type=compute, download_root=root)
        self.load_ms = round((time.perf_counter() - t0) * 1000)

    def transcribe(self, audio: np.ndarray | Path, sr: int = TARGET_SR) -> Transcript:
        if isinstance(audio, Path):
            audio, sr = read_wav(audio)
        audio = resample(audio, sr)
        f32 = audio.astype(np.float32) / 32768.0
        t0 = time.perf_counter()
        segments, info = self.model.transcribe(f32, beam_size=1, vad_filter=True, language="en"
                                               if self.model_name.endswith(".en") else None)
        text = " ".join(s.text.strip() for s in segments).strip()
        return Transcript(text, info.language, round(len(f32) / TARGET_SR, 2),
                          round((time.perf_counter() - t0) * 1000, 1), self.device)
