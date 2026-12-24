# Changelog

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
