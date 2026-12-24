# Changelog

## 0.5.0 — 2026-12-24 — access to your computer
- The desktop app can let JARVIS use the computer it runs on: files (find, read, create, move, delete to the Recycle Bin), open apps/files/websites, volume, media keys, lock, screenshots, clipboard, system info, and shell commands. Off by default; per-category switches; native Allow/Deny popup before risky actions (always before commands). The server only asks: settings, hard limits (no passwords/keys/browser data, no system folders, no disk/boot/firewall/admin commands) and approval all run on the computer itself. Only works while chatting from the app on that computer. Local activity log.
- Honesty: replies that claim an action without a tool call are held back and the model is asked to really do it; tool calls written as text are run properly instead of being shown; empty replies are retried with tools before falling back.

## 0.4.0 — 2026-12-24 — desktop app + VPS
- Desktop app (Electron) for Windows, macOS and Linux: streaming chat with saved conversations, push-to-talk and spoken replies, a tests tab, live status, notes and audit log. Talks to the server over HTTPS pinned to the server's certificate (connection code). GitHub Actions builds the downloads.
- `./jarvis model setup|test|list`: finds LM Studio, Ollama or llama.cpp on the machine, tests speed and tool calling, saves the settings.
- `./jarvis app enable|code|disable`: HTTPS access for the app with a one-line connection code.
- API: conversations, speech-to-text, text-to-speech, self-tests (`/api/tests`).
- OpenAI-compatible backend (LM Studio) now reports speed and checks that the model is loaded.

## 0.3.0 — 2026-12-24 — the brain
- Brain: fast-path router (no AI needed for timers, time, lights, maths, notes, weather), granite4 via Ollama (or any OpenAI-compatible server), permissioned tool registry with confirmations and audit log, honesty guards.
- Tools: time, calculator, timers, notes/memory, device commands, announcements, weather, server status.
- Database: SQLAlchemy + Alembic, SQLite by default, PostgreSQL supported.
- Web API + built-in web page with login; `./jarvis serve`, `./jarvis chat`, `./jarvis admin`.
- Raspberry Pi satellites: TLS WebSocket link with certificate pinning and one secret per Pi, works on LAN and from a VPS; wake word on the Pi; loudest-room arbitration; barge-in; room announcements; `./jarvis satellites`; Pi client with its own installer and systemd service.
- `./start.sh` runs the brain in the background; doctor checks the brain and the Pi link; installer offers granite4, the Pi link and the web login.
- Fixed: scripts stopped silently when a setting was missing from `.env`.

## 0.2.0 — 2026-12-21 — standalone apps
- `./jarvis` CLI with: `keys` (easy API-key wizard), `secrets`, `devices`, `simulate`, `voice`, `vision`, `doctor`, `discover`.
- Device manager: MQTT protocol v1, registry, per-device Mosquitto logins/ACLs, ACK-based commands, simulator (panel, sensor, helmet).
- Voice: Piper TTS (freely licensed voices only), faster-whisper STT, openWakeWord runtime, own wake-word trainer, custom-voice dataset recorder + Piper training wrapper, live mic loop.
- Vision: YOLOX (Apache-2.0) detection, motion zones, opt-in camera service with status file, people blurring.
- Installer with dry-run, modes and a log; start/stop/update/backup/restore scripts; doctor and hardware discovery.
- ESP32 firmware: status LED panel, DHT22 sensor demo, helmet controller v0 (compiled for ESP32 core 4.0.0).
- Docker Compose for PostgreSQL 17 + pgvector and Mosquitto 2.0.22 (pinned).

## 0.1.0 — 2026-12-21 — prototypes
- Clickable dashboard mock-up and a fast-path router/tool-registry prototype (`prototype/`).
