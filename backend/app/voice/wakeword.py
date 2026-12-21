"""Wake-word detection with openWakeWord (ONNX runtime, CPU, very light).

Model choice, in order:
  1. Your own trained model: data/wakeword/hey_jarvis.onnx  (./jarvis voice train-wakeword)
  2. The openWakeWord pre-trained 'hey_jarvis' model - ONLY if you explicitly download it with
     ./jarvis voice wakeword-pretrained   (its license is CC BY-NC-SA 4.0: personal use only)
If neither exists, JARVIS uses push-to-talk.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.core import paths

from .audio import TARGET_SR, read_wav, resample

CHUNK = 1280  # 80 ms at 16 kHz - what openWakeWord expects


def wakeword_dir() -> Path:
    return paths.ensure(paths.data_dir() / "wakeword")


def feature_models_dir() -> Path:
    return paths.ensure(paths.data_dir() / "models" / "openwakeword")


def ensure_feature_models() -> tuple[str, str]:
    """Download the shared melspectrogram + embedding models (Apache-2.0)."""
    import openwakeword.utils as owu

    d = feature_models_dir()
    mel, emb = d / "melspectrogram.onnx", d / "embedding_model.onnx"
    if not (mel.exists() and emb.exists()):
        owu.download_models(model_names=["__none__"], target_directory=str(d))
    if not (mel.exists() and emb.exists()):
        raise FileNotFoundError("could not download openWakeWord feature models")
    return str(mel), str(emb)


def find_model() -> tuple[Path, str] | None:
    custom = wakeword_dir() / "hey_jarvis.onnx"
    if custom.exists():
        return custom, "custom (yours)"
    pre = wakeword_dir() / "pretrained" / "hey_jarvis_v0.1.onnx"
    if pre.exists():
        return pre, "openWakeWord pre-trained (CC BY-NC-SA, personal use)"
    return None


def download_pretrained() -> Path:
    import openwakeword.utils as owu

    d = paths.ensure(wakeword_dir() / "pretrained")
    owu.download_models(model_names=["hey_jarvis"], target_directory=str(d))
    for f in d.glob("*.tflite"):
        f.unlink()
    path = d / "hey_jarvis_v0.1.onnx"
    if not path.exists():
        raise FileNotFoundError("download failed")
    return path


@dataclass
class Detection:
    time_s: float
    score: float


class WakeWordDetector:
    def __init__(self, model_path: Path | None = None, threshold: float = 0.5) -> None:
        from openwakeword.model import Model

        found = (model_path, "given") if model_path else find_model()
        if not found or not found[0]:
            raise FileNotFoundError(
                "no wake-word model - train one (./jarvis voice train-wakeword) or use push-to-talk")
        self.path, self.source = Path(found[0]), found[1]
        mel, emb = ensure_feature_models()
        os.environ.setdefault("OMP_NUM_THREADS", "1")
        self.model = Model(wakeword_models=[str(self.path)], inference_framework="onnx",
                           melspec_model_path=mel, embedding_model_path=emb)
        self.name = next(iter(self.model.models))
        self.threshold = threshold

    def reset(self) -> None:
        self.model.reset()

    def process(self, chunk: np.ndarray) -> float:
        """Feed 80 ms of 16 kHz int16 audio; returns the wake-word score 0..1."""
        return float(self.model.predict(chunk)[self.name])

    def scan(self, audio: np.ndarray, sr: int = TARGET_SR, refractory_s: float = 1.5) -> list[Detection]:
        audio = resample(audio, sr)
        audio = np.concatenate([np.zeros(TARGET_SR, dtype=np.int16), audio, np.zeros(TARGET_SR // 2, dtype=np.int16)])
        self.reset()
        hits: list[Detection] = []
        last = -1e9
        for i in range(0, len(audio) - CHUNK + 1, CHUNK):
            score = self.process(audio[i:i + CHUNK])
            t = i / TARGET_SR - 1.0
            if score >= self.threshold and t - last > refractory_s:
                hits.append(Detection(round(t, 2), round(score, 3)))
                last = t
        return hits

    def scan_file(self, path: Path) -> list[Detection]:
        x, sr = read_wav(path)
        return self.scan(x, sr)
