# Changelog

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
