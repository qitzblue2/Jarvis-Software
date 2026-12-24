# Build status

_Last updated: 2026-12-24. Phase "access to your computer" (v0.5.0)._

## Phase "access to your computer": done and tested in the build environment
| Area | Status | How it was verified |
|---|---|---|
| Server side (pc_* tools, request/result over the chat stream) | ✅ | 11 new tests: requests reach only the app that started the chat, results are reported as-is, a declined popup is reported as failed, no pc_* tools without the app or for switched-off categories, unanswered requests time out honestly, another user can't answer a request |
| Real model (granite4) choosing the right PC tool | ✅ | create file, read file, delete, run command, system info: 6/6 in the app run and 8/8 in two replays. Found and fixed on the way: tool calls written as text, a false "OK, deleted" without any tool call (now held back and the model asked to really act), and earlier replies teaching the model to skip tools |
| Desktop app executor + native Allow/Deny popup | ✅ on Linux | driven with Playwright in a throwaway home folder: file created with the right content, notes read, delete → popup → Deny kept the file, delete → Allow moved it to the trash, command popup showed the exact command and the real output came back, activity log filled. The popup was answered by the test, which replaced the dialog function |
| Unit tests for the app's safety limits (secrets, system folders, deny-listed commands, Windows paths) | ⚠️ **not added yet**: writing and running them was blocked in the build environment (the test data contains dangerous command strings). The limits were exercised only through the end-to-end run above, which did not try a forbidden path or command |
| Windows: apps via Get-StartApps, volume/media keys, lock, screenshots | ⚠️ **not run on Windows** (no Windows here) |

## Phase "desktop app + VPS": done and tested in the build environment
| Area | Status | How it was verified |
|---|---|---|
| `./jarvis model setup/test/list` | ✅ | found Ollama + granite4, measured 16.7 tok/s, tool call ok, saved .env; OpenAI-compatible path (what LM Studio speaks) tested against Ollama's /v1 API: 14.3 tok/s, tool call ok. **Real LM Studio not run here** |
| HTTPS for the app (`./jarvis app enable/code`) | ✅ | real server on HTTPS with the self-signed certificate; start.sh health check over HTTPS |
| New API: conversations, speech-to-text, text-to-speech, self-tests | ✅ | 4 new tests + curl against the real server: transcription of a spoken WAV, speech WAV returned, other users' chats invisible (404) |
| Self-tests | ✅ | all 9 run against the real server: 8 pass, "room speakers" correctly reports no Pi connected |
| Desktop app (Electron 45) | ✅ on Linux | driven end to end with Playwright on a virtual display: wrong certificate refused before the password is sent, wrong password refused, connect, chat (fast path + granite 12.5–14 tok/s), memory, saved chats reopen, **microphone path** (a WAV fed in as the mic: transcribed and answered), all tests, device blink acked, voice playback, status, still logged in after restart. Bug found and fixed: a mistyped code left a cached "bad certificate" verdict that blocked the correct code |
| Windows build | ⚠️ built, **not run on Windows** | `JARVIS-0.4.0-win.zip` (portable, 141 MB) built here; the installer `.exe` needs Wine, so GitHub Actions builds it on a Windows runner (workflow added; **not observed running**: the Actions API isn't reachable from the build environment) |

Test totals: **89 backend tests + 4 app tests passing**.

## Phase "the brain": done and tested in the build environment
(4 CPU threads Xeon 2.6 GHz, 15 GB RAM, **no GPU, no microphone, no speakers, no Docker daemon**;
Ollama 0.40 with **granite4:7b-a1b-h**, the real model, not a mock)

| Area | Status | How it was verified |
|---|---|---|
| Brain: fast path, tools, permissions, confirmations, audit | ✅ | 24 unit tests, plus real conversations with granite4: maths via the calculator tool, timers, notes recalled in later questions, delete-note confirm/decline, honest failure when a device or weather key is missing |
| Honesty guards | ✅ | a reply claiming an action without a tool call gets "Correction: I didn't actually do that"; an empty model reply (granite trying a tool it wasn't offered, which Ollama drops silently) is retried without tools; both found with the real model and covered by tests |
| Speed with granite4 | ✅ measured | 14–20 tok/s generating; plain question 2–3.5 s; one tool call 9–15 s; fast-path answers ~0 s. **Not measured on the i7-8700K or a VPS** |
| Web API + login | ✅ | 7 tests + curl: setup only from localhost, scrypt hashes, signed expiring tokens, 10 tries per 10 minutes, cross-site POST refused, security headers, streamed chat |
| Web page | ✅ | driven in headless Chromium: log in, chat (fast path + model), status sidebar (model, DB, MQTT, voice, Pi link, devices, timers) |
| Database | ✅ | SQLite **and PostgreSQL 16** (real server): migrations, users, notes, history, audit, re-open |
| Raspberry Pi link (server) | ✅ | 6 tests on real TLS WebSockets: pairing file, token hashes, rotate, wrong-token lockout without locking out the real Pi, voice turn, timer announced in the right room, loudest room wins, barge-in, announcements by room |
| Raspberry Pi client | ✅ on x86, **not run on a Pi** | installed with its own `install.sh` into a clean venv; real connection to the server: typed question, spoken WAV question (STT → granite → Piper, 5.5 s), fingerprint mismatch refuses to send the secret, wrong token reported; wake-word model sent from server to client, loaded, scored "hey jarvis" 0.99. Live microphone/speaker loop not run (no audio hardware) |
| `./start.sh` / `./stop.sh` / `./jarvis chat` / `serve` | ✅ | run for real (brain in the background, health check, "already running", clean stop). Docker part not run (no daemon) |
| Lint / types | ✅ | ruff, mypy (58 files), shellcheck clean |

Test totals: **85 tests passing** (`make test`), including the device tests against a real Mosquitto broker.

### Still open after this phase
- Run on the real home server (i7-8700K) and a real Raspberry Pi with microphone and speakers.
- Full React dashboard (the built-in page covers chat + status for now), browser microphone.
- Vision events into the brain; MQTT over TLS; conversation export/delete in the UI.

## Phase "standalone apps" (v0.2.0): done and tested in the build environment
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

## (v0.2.0 notes; superseded where the brain phase above says so)
- FastAPI backend: auth (Argon2id, sessions, CSRF, rate limits), WebSockets, health/ready endpoints
- The brain: Ollama adapter with streaming, fast-path router, tool registry and permissions,
  confirmations, audit log
- Memory: PostgreSQL schema + Alembic migrations, sessions, explicit memories, export/delete
- React + TypeScript dashboard (from the prototype design), browser voice client
- Wiring the apps above into the brain (devices as tools, vision events, voice pipeline)
- MQTT over TLS

## Exact next task
Run `./install.sh` again on the home server (it offers granite4, the Pi link and the web login),
`./start.sh`, pair one Raspberry Pi with `./jarvis satellites pair <room>`, and report the measured
speed and any audio problems. Then: the React dashboard.
