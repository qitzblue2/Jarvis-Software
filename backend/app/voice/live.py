"""Live microphone loop: wake word (or push-to-talk) -> record -> transcribe -> speak.

Privacy:
  - The microphone stream is only examined in memory, 80 ms at a time, by the wake-word model.
  - Recording starts only after the wake word / key press, and stops at end of speech.
  - Nothing is written to disk unless KEEP_RAW_AUDIO=true.
  - A clear ● REC indicator is printed while recording; `m` + Enter mutes completely.

Until the JARVIS brain exists, the loop answers with what it heard, so you can test the audio chain.
"""

from __future__ import annotations

import queue
import sys
import threading
import time
from collections.abc import Callable

import numpy as np

from app.core import paths
from app.core.config import get_settings

from .audio import TARGET_SR, Endpointer, read_wav, to_wav_bytes

CHUNK = 1280


def list_devices() -> str:
    try:
        import sounddevice as sd
    except (ImportError, OSError) as exc:
        return (f"Audio I/O unavailable ({exc}). "
                "Install: sudo apt install libportaudio2 && .venv/bin/pip install sounddevice")
    return str(sd.query_devices())


def play(wav: bytes, device: int | str | None = None) -> None:
    import sounddevice as sd

    x, sr = read_wav(wav)
    sd.play(x, sr, device=device)
    sd.wait()


def run(respond: Callable[[str], str] | None = None, input_device: int | str | None = None,
        output_device: int | str | None = None, push_to_talk: bool = False) -> int:
    try:
        import sounddevice as sd
    except (ImportError, OSError) as exc:
        print(f"Microphone support isn't installed ({exc}).\n"
              "  sudo apt install libportaudio2\n  .venv/bin/pip install sounddevice\n"
              "On a headless server without a mic, use the browser voice client (coming with the dashboard).")
        return 1
    from .stt import Transcriber
    from .tts import Speaker
    from .wakeword import WakeWordDetector, find_model

    s = get_settings()
    respond = respond or (lambda text: f"I heard: {text}" if text else "Sorry, I didn't catch that.")
    detector = None
    if not push_to_talk:
        if find_model() is None:
            print("No wake-word model yet → using push-to-talk. (Train one: ./jarvis voice train-wakeword)")
            push_to_talk = True
        else:
            detector = WakeWordDetector(threshold=s.wakeword_threshold)
            print(f"Wake word: 'Hey JARVIS' [{detector.source}], threshold {s.wakeword_threshold}")
    print("Loading speech models…")
    stt, tts = Transcriber(s.stt_model, s.stt_device), Speaker(s.voice_name)
    print(f"Ready. STT={s.stt_model} on {stt.device}, voice={s.voice_name}.")
    print("Commands: Enter = talk (push-to-talk), m = mute/unmute, q = quit")

    audio_q: queue.Queue[np.ndarray] = queue.Queue(maxsize=200)  # bounded: drop audio rather than lag
    muted = threading.Event()
    talk = threading.Event()
    stop = threading.Event()

    def keys() -> None:
        for line in sys.stdin:
            c = line.strip().lower()
            if c == "q":
                stop.set()
                return
            if c == "m":
                if muted.is_set():
                    muted.clear()
                    print("🎤 microphone UNMUTED")
                else:
                    muted.set()
                    print("🔇 microphone MUTED - nothing is being listened to")
            else:
                talk.set()

    threading.Thread(target=keys, daemon=True).start()

    def cb(indata, frames, t, status):  # noqa: ANN001
        if muted.is_set():
            return
        try:
            audio_q.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass

    with sd.InputStream(samplerate=TARGET_SR, channels=1, dtype="int16", blocksize=CHUNK,
                        device=input_device, callback=cb):
        while not stop.is_set():
            try:
                chunk = audio_q.get(timeout=0.2)
            except queue.Empty:
                continue
            triggered = False
            if talk.is_set():
                talk.clear()
                triggered = True
            elif detector is not None:
                t0 = time.perf_counter()
                score = detector.process(chunk)
                if score >= s.wakeword_threshold:
                    triggered = True
                    print(f"wake word ({score:.2f}, {1000 * (time.perf_counter() - t0):.1f} ms)")
            if not triggered:
                continue
            print("● REC", flush=True)
            ep, frames = Endpointer(), []
            t_rec = time.perf_counter()
            while not stop.is_set():
                try:
                    c = audio_q.get(timeout=1)
                except queue.Empty:
                    break
                frames.append(c)
                done = False
                for i in range(0, len(c), ep.frame):
                    if ep.push(c[i:i + ep.frame]):
                        done = True
                        break
                if done:
                    break
            print(f"■ stopped ({time.perf_counter() - t_rec:.1f}s)")
            utt = np.concatenate(frames) if frames else np.zeros(0, np.int16)
            if s.keep_raw_audio:
                out = paths.ensure(paths.data_dir() / "audio_debug") / f"utt-{int(time.time())}.wav"
                out.write_bytes(to_wav_bytes(utt, TARGET_SR))
                print(f"(KEEP_RAW_AUDIO=true → saved {out})")
            tr = stt.transcribe(utt, TARGET_SR)
            print(f"You: {tr.text!r}  [stt {tr.stt_ms} ms]")
            reply = respond(tr.text)
            sp = tts.synthesize(reply)
            print(f"JARVIS: {reply}  [tts {sp.synth_ms} ms]")
            play(sp.wav_bytes, output_device)
            if detector:
                detector.reset()
            with audio_q.mutex:
                audio_q.queue.clear()  # don't react to our own voice
    return 0


