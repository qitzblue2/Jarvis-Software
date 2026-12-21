"""Make your OWN J.A.R.V.I.S. voice with Piper fine-tuning.

Step 1 (here, any PC with a mic):   ./jarvis voice record-dataset --speaker me
   Shows sentences one by one; you read them aloud. Creates data/voice_dataset/<speaker>/
   with wavs/ + metadata.csv in the exact format Piper's trainer expects.
   Use YOUR voice or a voice actor who has agreed in writing. Do not clone real people
   (actors, celebrities) without consent.
Step 2 (the server with the T4):     ./jarvis voice train-voice --speaker me
   Downloads a freely-licensed base checkpoint and runs `python -m piper_tts.train fit`
   (from the OHF-Voice/piper1-gpl project). Needs the training extras - see docs/VOICE.md.
Step 3:                              ./jarvis voice export-voice ... then set VOICE_NAME in .env
"""

from __future__ import annotations

import csv
import random
import shutil
import subprocess
import sys
import wave
from pathlib import Path

from app.core import paths

PROMPTS = [
    "Good evening. All systems are online.",
    "The server temperature is forty two degrees Celsius.",
    "I have turned on the workshop lights.",
    "You have three new messages and one reminder.",
    "Shall I start the diagnostic sequence?",
    "The helmet battery is at sixty percent.",
    "I could not reach that device. It appears to be offline.",
    "Of course. I will remind you at seven tomorrow morning.",
    "The weather today is cloudy with a light breeze.",
    "Memory usage is normal, and the graphics card is idle.",
    "I am sorry, I did not quite catch that.",
    "Would you like me to read the summary aloud?",
    "Your next meeting starts in fifteen minutes.",
    "Running a quick check of the network now.",
    "That action needs your confirmation before I continue.",
    "The backup finished successfully at three in the morning.",
    "Welcome home. The living room is twenty one degrees.",
    "I have saved that note to your project file.",
    "Shutting down the demo lights now.",
    "Everything looks quiet. No new events in the last hour.",
]
# A long, phonetically varied extra list makes a better voice; Piper recommends 1,000+ sentences
# for a fine-tune of high quality, but a few hundred already works when warm-starting.
FILLER = ("Please call Stella. Ask her to bring these things with her from the store. Six spoons of fresh snow "
          "peas, five thick slabs of blue cheese, and maybe a snack for her brother Bob. We also need a small "
          "plastic snake and a big toy frog for the kids. She can scoop these things into three red bags, and "
          "we will go meet her Wednesday at the train station.").split(". ")

BASE_CHECKPOINTS = {
    # medium-quality checkpoints from rhasspy/piper-checkpoints (choose a freely-licensed dataset)
    "en_GB-northern_english_male-medium": "en/en_GB/northern_english_male/medium",
    "en_US-lessac-medium": "en/en_US/lessac/medium",
}


def dataset_dir(speaker: str) -> Path:
    return paths.ensure(paths.data_dir() / "voice_dataset" / speaker)


def _record(seconds_max: float, sr: int = 22050) -> bytes:
    try:
        import numpy as np
        import sounddevice as sd
    except ImportError as exc:
        raise SystemExit("Recording needs: pip install sounddevice  (and `sudo apt install libportaudio2`)") from exc
    print("  ● recording… press Enter when you finish the sentence")
    frames: list = []

    def cb(indata, n, t, status):  # noqa: ANN001
        frames.append(indata.copy())

    with sd.InputStream(samplerate=sr, channels=1, dtype="int16", callback=cb):
        input()
    audio = np.concatenate(frames)[:, 0] if frames else np.zeros(0, dtype="int16")
    import io

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(audio.tobytes())
    return buf.getvalue()


def record_dataset(speaker: str, extra_prompts: Path | None = None) -> Path:
    d = dataset_dir(speaker)
    wavs = paths.ensure(d / "wavs")
    meta = d / "metadata.csv"
    prompts = PROMPTS + [s.strip() + "." for s in FILLER if s.strip()]
    if extra_prompts:
        prompts += [line.strip() for line in extra_prompts.read_text().splitlines() if line.strip()]
    done = set()
    if meta.exists():
        done = {row[0] for row in csv.reader(meta.open(), delimiter="|")}
    print(f"Recording into {d}. Quiet room, same distance from the mic each time. Ctrl+C to stop any time.")
    with meta.open("a", newline="") as fh:
        w = csv.writer(fh, delimiter="|")
        for i, text in enumerate(prompts):
            name = f"{speaker}_{i:04d}.wav"
            if name in done:
                continue
            print(f"\n[{i + 1}/{len(prompts)}] Read aloud:\n  “{text}”")
            if input("  Press Enter to start (s = skip): ").strip().lower() == "s":
                continue
            (wavs / name).write_bytes(_record(20))
            w.writerow([name, text])
            fh.flush()
    print(f"\n✓ Dataset at {d}  ({sum(1 for _ in meta.open())} clips)")
    return d


def train_command(speaker: str, base: str, epochs: int, batch_size: int, espeak_voice: str) -> list[str]:
    d = dataset_dir(speaker)
    ckpt = paths.data_dir() / "voice_training" / "base" / f"{base}.ckpt"
    return [
        sys.executable, "-m", "piper_tts.train", "fit",
        "--data.voice_name", f"jarvis_{speaker}",
        "--data.csv_path", str(d / "metadata.csv"),
        "--data.audio_dir", str(d / "wavs"),
        "--model.sample_rate", "22050",
        "--data.espeak_voice", espeak_voice,
        "--data.cache_dir", str(paths.ensure(paths.data_dir() / "voice_training" / speaker / "cache")),
        "--data.config_path", str(paths.data_dir() / "voices" / f"en_GB-jarvis_{speaker}-medium.onnx.json"),
        "--data.batch_size", str(batch_size),
        "--trainer.max_epochs", str(epochs),
        "--model.warmstart_ckpt", str(ckpt),
    ]


def run_training(speaker: str, base: str, epochs: int, batch_size: int, espeak_voice: str, dry_run: bool) -> int:
    d = dataset_dir(speaker)
    if not (d / "metadata.csv").exists():
        print(f"No dataset at {d}. Run ./jarvis voice record-dataset --speaker {speaker} first.")
        return 1
    n = sum(1 for _ in (d / "metadata.csv").open())
    if n < 100:
        print(f"⚠ Only {n} clips. Expect a rough voice; 300+ clips (about 30 minutes) is a good minimum.")
    cmd = train_command(speaker, base, epochs, batch_size, espeak_voice)
    ckpt = Path(cmd[cmd.index("--model.warmstart_ckpt") + 1])
    print("Training command:\n  " + " ".join(cmd))
    if dry_run:
        return 0
    try:
        import piper_tts.train  # noqa: F401
    except ImportError:
        print("\nPiper's training extras are not installed. On the GPU server:\n"
              "  sudo apt install build-essential cmake ninja-build\n"
              "  git clone https://github.com/OHF-Voice/piper1-gpl.git ~/piper1-gpl\n"
              "  .venv/bin/pip install -e '~/piper1-gpl[train]' && (cd ~/piper1-gpl && ./build_monotonic_align.sh)\n"
              "Then run this command again.")
        return 1
    if not ckpt.exists():
        print(f"Base checkpoint missing: download a medium checkpoint for '{base}' from\n"
              "  https://huggingface.co/datasets/rhasspy/piper-checkpoints/tree/main/"
              f"{BASE_CHECKPOINTS.get(base, '')}\n"
              f"and save it as {ckpt}")
        return 1
    if not shutil.which("nvidia-smi"):
        print("⚠ No NVIDIA GPU detected - training on CPU will take days.")
    return subprocess.call(cmd)


def shuffle_check(speaker: str) -> list[str]:
    """Return a few random lines for a quick sanity check of the dataset."""
    rows = list(csv.reader(dataset_dir(speaker).joinpath("metadata.csv").open(), delimiter="|"))
    return [" | ".join(r) for r in random.sample(rows, min(3, len(rows)))]
