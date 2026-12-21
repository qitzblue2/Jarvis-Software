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
| Wake-word trainer | ✅ runs end to end | full run produced an ONNX model loaded by openWakeWord; quality numbers below |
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
WAKEWORD_RESULTS_PLACEHOLDER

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
