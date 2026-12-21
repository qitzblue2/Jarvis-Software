# J.A.R.V.I.S. — Just A Rather Very Intelligent System

A private, **local-first** personal assistant for your own home server (target: Ubuntu 24.04 +
NVIDIA Tesla T4 16 GB, but it runs CPU-only too). Nothing leaves your machine unless you
deliberately turn on an optional cloud service.

> **Build status:** the standalone *apps* are built and tested (keys, devices, voice, vision,
> installer, diagnostics, firmware). The **web dashboard and the JARVIS brain** (chat, memory,
> tools, the AI orchestrator) are the next phase. See [BUILD_STATUS.md](BUILD_STATUS.md).

## What you can use today

| App | Command | What it does |
|---|---|---|
| Installer | `./install.sh` | Detects your hardware, asks before every change, sets everything up |
| Doctor | `./doctor.sh` | Health check: OS, GPU/driver/CUDA, Ollama, DB, MQTT, ports, config |
| API keys | `./jarvis keys` | Menu to add/test/remove optional keys (hidden input, file mode 600) |
| Devices | `./jarvis devices …` | Pair ESP32s, per-device logins + ACLs, send commands that must be ACKed |
| Simulator | `./jarvis simulate <id>` | Fake LED panel / sensor / helmet speaking the real protocol |
| Voice | `./jarvis voice …` | Local text-to-speech (Piper), speech-to-text (faster-whisper), wake word |
| Wake-word trainer | `./jarvis voice train-wakeword` | Builds **your own** "Hey JARVIS" model |
| Voice trainer | `./jarvis voice record-dataset` / `train-voice` | Make a custom JARVIS voice from your recordings |
| Vision | `./jarvis vision …` | Optional object/motion detection (YOLOX), **off by default**, no face ID |
| Ops | `./start.sh ./stop.sh ./backup.sh ./restore.sh ./update.sh` | Run, back up and update safely |
| Firmware | `firmware/` | ESP32 status panel, sensor demo, helmet controller (status + LEDs only) |

## Quick start

```bash
git clone <your-repo-url> jarvis
```

```bash
cd jarvis
```

```bash
./install.sh
```

The installer shows what it found, asks which mode you want (Home server is recommended) and
asks before installing anything. It writes a log to `logs/install-*.log`. Then:

```bash
./doctor.sh
```

```bash
./start.sh
```

**Want to try things right away?** Follow [docs/TESTING_THE_APPS.md](docs/TESTING_THE_APPS.md)
— a 15-minute walkthrough of every app, no hardware needed.

## What still needs you (honest list)

- **NVIDIA driver**: the installer never installs drivers or reboots for you — see [docs/INSTALL.md](docs/INSTALL.md#gpu).
- **Docker group**: after the installer adds you to the `docker` group, log out and back in once.
- **Model downloads**: the chat model (~5 GB), Whisper and voices need internet once; after that everything works offline.
- **ESP32 flashing**: done from a PC with a USB cable (Arduino IDE or arduino-cli) — see [docs/HARDWARE.md](docs/HARDWARE.md).
- **Wake word**: train your own (about 20–40 min on CPU) or use push-to-talk.

## Documentation

| Topic | File |
|---|---|
| Test every app step by step | [docs/TESTING_THE_APPS.md](docs/TESTING_THE_APPS.md) |
| Install, GPU drivers, uninstall | [docs/INSTALL.md](docs/INSTALL.md) |
| API keys | [docs/API_KEYS.md](docs/API_KEYS.md) |
| Voice, wake word & custom voice training | [docs/VOICE.md](docs/VOICE.md) |
| Vision & privacy | [docs/VISION.md](docs/VISION.md) |
| Device protocol (MQTT) | [docs/DEVICE_PROTOCOL.md](docs/DEVICE_PROTOCOL.md) |
| Helmet design & safety | [docs/HELMET.md](docs/HELMET.md) |
| Wiring & flashing ESP32s | [docs/HARDWARE.md](docs/HARDWARE.md) |
| Architecture diagrams | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Open-source components & licenses | [docs/LICENSES.md](docs/LICENSES.md) |
| Troubleshooting | [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) |
| Security policy | [SECURITY.md](SECURITY.md) |

## Safety & privacy by design

Local by default · no default passwords · every device has its own login and can only use its
own MQTT topics · commands only count as done when the device acknowledges them · no motor,
weapon, lock or alarm control · no face recognition · microphone and camera are off unless you
start them, with a visible indicator · no raw audio or camera frames stored by default ·
LLM output is never executed as code.

## License

MIT for this project's own code ([LICENSE](LICENSE)). Third-party components keep their own
licenses — notably Piper TTS is GPL-3.0. See [docs/LICENSES.md](docs/LICENSES.md).
