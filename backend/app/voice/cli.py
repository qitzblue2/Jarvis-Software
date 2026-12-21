"""./jarvis voice - local speech tools.

  voices                         freely-licensed voices you can use (and which are installed)
  download <voice>               download a voice
  say "text" [--out f.wav]       speak (plays if speakers are available, else writes a WAV)
  transcribe file.wav            speech-to-text
  roundtrip "text"               TTS -> STT check of the whole chain, with timings
  devices                        list microphones and speakers
  listen [--ptt]                 live loop: wake word / push-to-talk -> transcribe -> answer
  wakeword-test file.wav         run the wake-word detector on a recording
  train-wakeword [options]       build your own "Hey JARVIS" model
  wakeword-pretrained            download openWakeWord's model (CC BY-NC-SA, personal use only)
  record-dataset --speaker NAME  record sentences for a custom voice
  train-voice --speaker NAME     fine-tune a Piper voice on your recordings (GPU server)
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.core.config import get_settings


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="./jarvis voice", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("voices")
    sub.add_parser("download").add_argument("voice")
    sp = sub.add_parser("say")
    sp.add_argument("text")
    sp.add_argument("--out", type=Path)
    sp.add_argument("--voice")
    sp.add_argument("--speaker", type=int)
    sub.add_parser("transcribe").add_argument("file", type=Path)
    rt = sub.add_parser("roundtrip")
    rt.add_argument("text")
    sub.add_parser("devices")
    li = sub.add_parser("listen")
    li.add_argument("--ptt", action="store_true", help="push-to-talk only (no wake word)")
    li.add_argument("--input", help="microphone device number/name")
    li.add_argument("--output", help="speaker device number/name")
    sub.add_parser("wakeword-test").add_argument("file", type=Path)
    tw = sub.add_parser("train-wakeword")
    tw.add_argument("--positives", type=int, default=1500)
    tw.add_argument("--negatives", type=int, default=4000)
    tw.add_argument("--epochs", type=int, default=60)
    tw.add_argument("--negatives-dir", type=Path, help="folder of WAVs of normal room audio (no wake word)")
    tw.add_argument("--out", type=Path)
    sub.add_parser("wakeword-pretrained")
    rd = sub.add_parser("record-dataset")
    rd.add_argument("--speaker", required=True)
    rd.add_argument("--prompts", type=Path, help="extra sentences, one per line")
    tv = sub.add_parser("train-voice")
    tv.add_argument("--speaker", required=True)
    tv.add_argument("--base", default="en_GB-northern_english_male-medium")
    tv.add_argument("--epochs", type=int, default=1000)
    tv.add_argument("--batch-size", type=int, default=16)
    tv.add_argument("--espeak-voice", default="en-gb")
    tv.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    s = get_settings()

    if a.cmd == "voices":
        from . import voices

        print(f"{'VOICE':<38} {'LICENSE':<14} {'':<10} DESCRIPTION")
        for v in voices.CURATED:
            mark = "installed" if voices.is_installed(v.id) else ""
            default = "  ← default" if v.id == s.voice_name else ""
            print(f"{v.id:<38} {v.license:<14} {mark:<10} {v.description}{default}")
        return 0
    if a.cmd == "download":
        from . import voices

        print(f"✓ {voices.download(a.voice)}")
        return 0
    if a.cmd == "say":
        from .tts import Speaker

        spk = Speaker(a.voice or s.voice_name)
        res = spk.synthesize(a.text, speaker_id=a.speaker)
        if a.out:
            a.out.write_bytes(res.wav_bytes)
            print(f"✓ wrote {a.out} ({res.seconds:.1f}s audio, synthesized in {res.synth_ms} ms)")
            return 0
        try:
            from .live import play

            play(res.wav_bytes)
            print(f"(synthesized in {res.synth_ms} ms)")
        except (ImportError, OSError):
            out = Path("jarvis-say.wav").resolve()
            out.write_bytes(res.wav_bytes)
            print(f"No speakers available here - wrote {out} instead ({res.synth_ms} ms)")
        return 0
    if a.cmd == "transcribe":
        from .stt import Transcriber

        t = Transcriber(s.stt_model, s.stt_device)
        r = t.transcribe(a.file)
        print(r.text)
        print(f"[{s.stt_model} on {r.device}: {r.audio_s}s audio in {r.stt_ms} ms]")
        return 0
    if a.cmd == "roundtrip":
        from .stt import Transcriber
        from .tts import Speaker

        spk = Speaker(s.voice_name)
        res = spk.synthesize(a.text)
        t = Transcriber(s.stt_model, s.stt_device)
        from .audio import read_wav

        x, sr = read_wav(res.wav_bytes)
        r = t.transcribe(x, sr)
        print(f"TTS  {s.voice_name}: {res.seconds:.2f}s audio in {res.synth_ms} ms")
        print(f"STT  {s.stt_model} on {r.device}: {r.stt_ms} ms (model load {t.load_ms} ms)")
        print(f"In : {a.text}\nOut: {r.text}")
        return 0
    if a.cmd == "devices":
        from .live import list_devices

        print(list_devices())
        return 0
    if a.cmd == "listen":
        from .live import run

        conv = lambda v: int(v) if v and v.isdigit() else v  # noqa: E731
        return run(input_device=conv(a.input), output_device=conv(a.output), push_to_talk=a.ptt)
    if a.cmd == "wakeword-test":
        from .wakeword import WakeWordDetector

        d = WakeWordDetector(threshold=s.wakeword_threshold)
        hits = d.scan_file(a.file)
        print(f"model: {d.source}  threshold {d.threshold}")
        print("\n".join(f"  'hey jarvis' at {h.time_s}s (score {h.score})" for h in hits) or "  no wake word detected")
        return 0
    if a.cmd == "train-wakeword":
        from .training.wakeword_trainer import TrainConfig, train

        rep = train(TrainConfig(positives=a.positives, negatives=a.negatives, epochs=a.epochs,
                                negatives_dir=a.negatives_dir, out=a.out))
        print(json.dumps(rep["holdout"], indent=2))
        return 0
    if a.cmd == "wakeword-pretrained":
        print("openWakeWord's pre-trained 'hey_jarvis' model is licensed CC BY-NC-SA 4.0:\n"
              "free for personal, non-commercial use only. Your own trained model (train-wakeword)\n"
              "takes priority whenever it exists.")
        if input("Download it? type 'yes': ").strip() != "yes":
            return 1
        from .wakeword import download_pretrained

        print(f"✓ {download_pretrained()}")
        return 0
    if a.cmd == "record-dataset":
        from .training.voice_trainer import record_dataset

        record_dataset(a.speaker, a.prompts)
        return 0
    if a.cmd == "train-voice":
        from .training.voice_trainer import run_training

        return run_training(a.speaker, a.base, a.epochs, a.batch_size, a.espeak_voice, a.dry_run)
    return 1
