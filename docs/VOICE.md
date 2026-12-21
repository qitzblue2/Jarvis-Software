# Voice

All speech processing is local:

| Part | Engine | License |
|---|---|---|
| Speech-to-text | faster-whisper (CTranslate2) with Whisper models | MIT |
| Text-to-speech | Piper (`piper-tts`, OHF-Voice/piper1-gpl) | GPL-3.0 (engine) + per-voice license |
| Wake word | openWakeWord runtime + **your own trained model** | Apache-2.0 (code, feature models) |
| End of speech | built-in adaptive energy endpointer; Silero VAD inside faster-whisper | MIT |

## Voices: free licenses only
`./jarvis voice voices` lists only voices whose model cards allow free use, commercial use
included: public domain, CC0, CC-BY, CC-BY-SA, Apache-2.0. Voices marked non-commercial or
"all rights reserved" are excluded, for example `en_GB-alan`, `en_US-ryan`, `semaine` and
`hfc_*`. The default is `en_GB-northern_english_male-medium` (CC-BY-SA-4.0). Switch voices
with `VOICE_NAME=` in `.env`.

## Speech-to-text on the Tesla T4
`STT_DEVICE=auto` uses CUDA float16 when CTranslate2 can see the GPU, and CPU int8 otherwise.
Suggested settings:

| Model | Accuracy | Speed | VRAM |
|---|---|---|---|
| `base.en` | good | fastest on CPU | ~0.5 GB |
| `small.en` | better | fast on T4 | ~1 GB |
| `distil-large-v3` / `large-v3-turbo` | best | fine on T4 | ~2–3 GB |

These are planning figures, not measurements: check yours with
`./jarvis voice roundtrip "your sentence"`. Leave room in the 16 GB for the chat model
(qwen3:8b is roughly 5–6 GB).

## Wake word: your own "Hey JARVIS"
openWakeWord's ready-made `hey_jarvis` model is CC BY-NC-SA (personal use only). JARVIS
includes its own trainer instead, so the model you end up with is unencumbered:
```bash
./jarvis voice train-wakeword
```
How it works:
1. Generates thousands of "hey jarvis" clips with 1,000+ freely licensed synthetic speakers
   (VCTK, LibriTTS-R, ARU and others), varying speed and tone.
2. Generates negatives: sound-alikes ("hey travis", "hey harvest"), everyday sentences and noise.
3. Mixes in background noise at random levels and timing.
4. Computes openWakeWord's speech embeddings and trains a small neural network in plain NumPy.
5. Exports it to ONNX and tests it on **two voices that were never used in training**. The
   report lands in `data/wakeword/hey_jarvis.report.json`.

**Honest expectations:** synthetic voices aren't real rooms. Your model will trigger falsely
more often than models trained on thousands of hours of real audio. The two biggest
improvements:
- Record 30–60 minutes of normal sound in your home (TV, music, conversation) as WAV files and
  retrain with `--negatives-dir that/folder`.
- Raise `WAKEWORD_THRESHOLD` (for example 0.7) in `.env`.

Push-to-talk always works as a fallback.

## Your own JARVIS voice
1. **Record** on any PC with a microphone:
   ```bash
   ./jarvis voice record-dataset --speaker me
   ```
   It shows sentences one at a time. Read each aloud and press Enter. You get Piper's
   `metadata.csv` and `wavs/` format. Aim for 300+ sentences (about 30 minutes); add your own
   with `--prompts myfile.txt`.
   **Use only your own voice or a voice actor who agreed in writing.** Don't clone actors or
   celebrities.
2. **Train** on the GPU server. Install Piper's training extras once:
   ```bash
   sudo apt install build-essential cmake ninja-build
   ```
   ```bash
   git clone https://github.com/OHF-Voice/piper1-gpl.git ~/piper1-gpl
   ```
   ```bash
   .venv/bin/pip install -e ~/piper1-gpl[train] && (cd ~/piper1-gpl && ./build_monotonic_align.sh)
   ```
   Download a medium base checkpoint from huggingface.co/datasets/rhasspy/piper-checkpoints to
   the path the command prints, then:
   ```bash
   ./jarvis voice train-voice --speaker me
   ```
   Start with `--dry-run` to see the exact command first. Training runs for hours on a T4. When
   it's done, export the checkpoint to ONNX as described in Piper's TRAINING.md, place it in
   `data/voices/`, and set `VOICE_NAME`.

**Status:** dataset recording and the training command are implemented. Training itself wasn't
run in the build environment (it has no GPU or microphone).

## Privacy
- The live loop only examines microphone audio in memory, 80 ms at a time, for the wake word.
- Recording starts after the wake word or a key press and stops at the end of speech.
- A `● REC` indicator is printed while recording. `m` mutes the microphone completely.
- Raw audio is **never saved** unless you set `KEEP_RAW_AUDIO=true` for debugging.

## Headless server without a sound card
That's fine. Use `./jarvis voice listen` on any Linux PC or Raspberry Pi with a microphone, or
wait for the browser voice client that comes with the dashboard.
