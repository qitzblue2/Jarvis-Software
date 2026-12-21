# Build status

_Last updated: 2026-12-21 — phase "standalone apps" (v0.2.0)._

## Done and tested in the build environment
(Ubuntu 24.04 container, 4 CPU threads, **no GPU, no microphone, no speakers, no Docker daemon**)

| Area | Status | How it was verified |
|---|---|---|
| `./jarvis keys` API-key wizard | ✅ | unit tests + driven in a pseudo-terminal: add (hidden input), test against the real Groq/OpenAI endpoints (fake keys correctly rejected), replace, delete, cloud on/off; key never echoed |
| `.env` handling, secret generation, log redaction | ✅ | 12 unit tests (comments kept, mode 600, backups, no overwrite, newline injection blocked) |
| Device manager + simulator | ✅ | 14 tests, 7 of them against a **real Mosquitto 2.0.18** broker: auth required, ACK required, timeout, device fault, offline/last-will, malformed messages dropped, a device can't read or forge another device's commands/ACKs |
| Voice: TTS / STT / voices | ✅ | real Piper synthesis + faster-whisper transcription round trip (CPU); license allowlist tests |
| Wake-word trainer | ✅ | full run produced an ONNX model that openWakeWord loads: 82 % recall, 0 % false triggers on ordinary speech (unseen voices), details below |
| Live mic loop (`voice listen`) | ⚠️ written, **not run** | no microphone in the build environment |
| Custom voice recording / Piper training | ⚠️ written, **not run** | needs a mic and a GPU; the training command follows Piper's current TRAINING.md |
| Vision (YOLOX + motion + camera service) | ✅ | real YOLOX-nano detections on a test photo (dog/bicycle/car, 62 ms CPU); motion zones, blurring and camera-service tests on generated video |
| Installer | ✅ | `--dry-run`, plus a **real install** in a clean copy (venv, packages, .env, secrets, broker files, voice download + speech check); a re-run keeps `.env` unchanged |
| backup / restore | ✅ | files round trip verified (DB dump path not exercised: no Docker daemon) |
| start / stop / update | ⚠️ written, shellcheck-clean, **not run** | no Docker daemon in the build environment |
| doctor / discover | ✅ | run here: reports a missing GPU, Ollama and .env as warnings without crashing |
| docker-compose.yml | ✅ validated | `docker compose config`; image tags checked on Docker Hub |
| ESP32 firmware (3 sketches) | ✅ compiled | arduino-cli, ESP32 core 4.0.0, no errors or warnings; helmet also compiled with the OLED enabled. **Not flashed to real hardware.** |
| Lint / types | ✅ | ruff clean, mypy clean (33 files), shellcheck clean |

Test totals: **41 fast tests + 2 model-download tests, all passing** (`make test`, `make test-all`).

## Wake-word model quality (honest numbers)
Full training run in the build environment: 1,500 positive and 4,000 negative synthetic clips,
15 freely licensed voices (1,000+ speakers), about 35 min on 4 CPU threads. It was tested on **2
voices never used in training** (`en_US-joe`, `en_GB-cori`), 150 positive and 400 negative clips:

| Threshold | Recall ("hey jarvis" caught) | False triggers: sound-alikes ("hey travis") | False triggers: ordinary speech | False triggers: background noise |
|---|---|---|---|---|
| 0.3 | 88.7 % | 3.1 % | 0 % | 0 % |
| **0.5 (default)** | **82.0 %** | **2.5 %** | **0 %** | **0 %** |
| 0.7 | 77.3 % | 1.3 % | 0 % | 0 % |
| 0.9 | 63.3 % | 1.3 % | 0 % | 0 % |

Live check through the real openWakeWord detector, on unseen voices: "hey jarvis, what is the
server temperature" → detected (score 0.71); "hey travis, can you pass the salt" → not detected;
an ordinary sentence → not detected.

**Caveat:** all of this is synthetic speech. Real rooms, microphones and accents will score
lower. Retrain on your server with `--negatives-dir` (your own room audio) for best results.
The trained model file is not committed; each user trains their own.

## Not built yet (next phase, waiting for your go)
- FastAPI backend: auth (Argon2id, sessions, CSRF, rate limits), WebSockets, health/ready endpoints
- The brain: Ollama adapter with streaming, fast-path router, tool registry and permissions,
  confirmations, audit log
- Memory: PostgreSQL schema + Alembic migrations, sessions, explicit memories, export/delete
- React + TypeScript dashboard (from the prototype design), browser voice client
- Wiring the apps above into the brain (devices as tools, vision events, voice pipeline)
- MQTT over TLS

## Exact next task
Build Phase 1 of the brain: `backend/app/main.py` (FastAPI), auth and first-run setup, Ollama
streaming chat, and the fast-path router + tool registry (ported from `prototype/jarvis_core.py`)
using `DeviceHub` as the device tool. Then add `backend` and `frontend` services to
docker-compose.yml.
