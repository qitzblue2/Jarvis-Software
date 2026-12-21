# Troubleshooting

Start with `./doctor.sh`. Every warning comes with a `→` hint.

| Symptom | Cause | Fix |
|---|---|---|
| `JARVIS isn't installed yet (no .venv)` | installer not run | `./install.sh` |
| `permission denied … docker.sock` | not in the docker group yet | log out/in, or `newgrp docker` |
| `Can't connect to the MQTT broker` | broker not running | `./start.sh`; `docker compose logs mosquitto` |
| Device `rc=5` / `not authorised` | wrong password, or broker not reloaded | `./jarvis devices reload-broker`; `./jarvis devices rotate <id>` and re-flash |
| ESP32 never connects | MQTT only on 127.0.0.1 | set `MQTT_BIND=<server LAN IP>` in `.env`, `./stop.sh && ./start.sh` |
| `timeout: no acknowledgement` | device offline, busy or wrong firmware | check the serial monitor; `./jarvis devices monitor` |
| Mosquitto warns "world readable permissions" | expected: the file holds only salted hashes and must be readable by the container user | none needed |
| `nvidia-smi: command not found` | no driver | docs/INSTALL.md#gpu |
| `nvidia-smi` fails after an update | kernel updated, module not rebuilt | `sudo reboot` |
| Speech-to-text runs on CPU despite a GPU | CTranslate2 can't see CUDA libs | `./jarvis doctor`; make sure the driver works; set `STT_DEVICE=cuda` to get a clear error |
| `Microphone support isn't installed` | PortAudio missing | `sudo apt install libportaudio2 && .venv/bin/pip install sounddevice` |
| Wake word triggers too often | synthetic-only training | raise `WAKEWORD_THRESHOLD`; retrain with `--negatives-dir` |
| `tflite-runtime` pip error | openWakeWord pin | install with `--no-deps` (the installer does this) |
| Ollama not responding | service stopped | `sudo systemctl start ollama`; `journalctl -u ollama -e` |
| Port already in use | another program | `./doctor.sh` lists ports; change `POSTGRES_PORT` / `MQTT_PORT` in `.env` |
| Forgot what's in a backup | — | `tar -tzf backups/<file>` |
