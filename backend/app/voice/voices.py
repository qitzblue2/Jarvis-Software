"""Curated Piper voices with licenses that allow free use (commercial included).

Licenses were read from each voice's MODEL_CARD on huggingface.co/rhasspy/piper-voices
(Dec 2026). Voices marked non-commercial or "all rights reserved" (e.g. en_GB-alan,
en_US-ryan, semaine, hfc_*) are deliberately NOT listed.
"""

from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from app.core import paths

HF_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"


@dataclass(frozen=True)
class VoiceInfo:
    id: str
    license: str
    description: str
    speakers: int = 1

    @property
    def lang(self) -> str:
        return self.id.split("-")[0]

    @property
    def remote_dir(self) -> str:
        lang, name, quality = self.id.split("-")
        return f"{lang.split('_')[0]}/{lang}/{name}/{quality}"


CURATED: list[VoiceInfo] = [
    VoiceInfo("en_GB-northern_english_male-medium", "CC-BY-SA-4.0", "British male, calm (default)"),
    VoiceInfo("en_GB-alba-medium", "CC-BY-4.0", "Scottish female"),
    VoiceInfo("en_GB-aru-medium", "CC-BY-4.0", "British, 12 speakers", 12),
    VoiceInfo("en_GB-cori-high", "Public domain", "British female, high quality"),
    VoiceInfo("en_GB-vctk-medium", "CC-BY-4.0", "British accents, 109 speakers", 109),
    VoiceInfo("en_GB-southern_english_female-low", "CC-BY-SA-4.0", "British female (low quality, fast)"),
    VoiceInfo("en_US-bryce-medium", "Public domain", "American male"),
    VoiceInfo("en_US-john-medium", "Public domain", "American male"),
    VoiceInfo("en_US-norman-medium", "Public domain", "American male, deep"),
    VoiceInfo("en_US-kristin-medium", "Public domain", "American female"),
    VoiceInfo("en_US-ljspeech-high", "Public domain", "American female, high quality"),
    VoiceInfo("en_US-joe-medium", "CC0", "American male"),
    VoiceInfo("en_US-mike-medium", "CC0", "American male"),
    VoiceInfo("en_US-reza_ibrahim-medium", "CC0", "Male"),
    VoiceInfo("en_US-kathleen-low", "CC0", "American female (fast)"),
    VoiceInfo("en_US-libritts_r-medium", "CC-BY-4.0", "American, 904 speakers", 904),
    VoiceInfo("en_US-hifi_tts_92-medium", "CC-BY-4.0", "American female"),
    VoiceInfo("en_US-sam-medium", "Apache-2.0", "Non-binary voice"),
]
BY_ID = {v.id: v for v in CURATED}


def voices_dir() -> Path:
    return paths.ensure(paths.data_dir() / "voices")


def model_path(voice_id: str) -> Path:
    return voices_dir() / f"{voice_id}.onnx"


def is_installed(voice_id: str) -> bool:
    return model_path(voice_id).exists() and Path(str(model_path(voice_id)) + ".json").exists()


def _download(url: str, dest: Path, timeout: float = 60) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    if not url.startswith(HF_BASE + "/"):
        raise ValueError("refusing to download from an unexpected URL")
    req = urllib.request.Request(url, headers={"User-Agent": "jarvis-voice-downloader"})  # noqa: S310
    with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as fh:  # noqa: S310 (fixed https host)
        while chunk := r.read(1 << 16):
            fh.write(chunk)
    tmp.replace(dest)


def download(voice_id: str) -> Path:
    info = BY_ID.get(voice_id)
    if info is None:
        raise ValueError(f"'{voice_id}' is not in the curated, freely-licensed list (./jarvis voice voices)")
    dest = model_path(voice_id)
    base = f"{HF_BASE}/{info.remote_dir}/{voice_id}"
    if not dest.exists():
        _download(base + ".onnx", dest)
    cfg = Path(str(dest) + ".json")
    if not cfg.exists():
        _download(base + ".onnx.json", cfg)
    json.loads(cfg.read_text())  # sanity check
    (voices_dir() / f"{voice_id}.LICENSE.txt").write_text(
        f"{voice_id}\nLicense: {info.license}\nSource: {HF_BASE}/{info.remote_dir}/MODEL_CARD\n")
    return dest


def ensure(voice_id: str) -> Path:
    if not is_installed(voice_id):
        # Custom-trained voices live in data/voices too; only curated ones can be auto-downloaded.
        if voice_id not in BY_ID:
            raise FileNotFoundError(f"voice '{voice_id}' not found in {voices_dir()}")
        return download(voice_id)
    return model_path(voice_id)
