# Installing J.A.R.V.I.S.

## Prerequisites
- Ubuntu Server 24.04 (tested target), 22.04 or Debian 12/13. x86_64 or arm64.
- A user with `sudo`. 16 GB RAM recommended. 30 GB+ free disk (models).
- Internet **once** for packages and model downloads. Afterwards everything runs offline.

## The guided install
```bash
./install.sh
```
- `./install.sh --dry-run` shows every command it *would* run and changes nothing.
- `./install.sh --mode demo` skips the mode question (`home`, `development`, `headless`, `demo`).
- Unattended: `JARVIS_ASSUME_YES=1 ./install.sh --mode home < /dev/null`. Without that variable,
  a non-interactive run answers **no** to every change.

What it does, in order (each step asks first):
1. Detects OS, CPU, RAM, disk, GPU, Docker, Ollama and busy ports, and prints a summary.
2. Installs missing apt packages (python3-venv, curl, git, libportaudio2, docker.io, docker-compose-v2).
3. Creates `.venv` and installs the Python packages (voice and vision are optional).
4. Creates `.env` from `.env.example` **only if it doesn't exist yet**, then generates missing
   secrets. Existing values are never overwritten.
5. Writes the MQTT broker's login and ACL files (`config/mosquitto/`).
6. Pulls the pinned PostgreSQL and Mosquitto containers.
7. Offers the official Ollama installer and the chat model download.
8. Offers the voice and vision model downloads.

It never touches disks, partitions, boot configuration, network interfaces or firewall rules.

## <a id="gpu"></a>NVIDIA Tesla T4 driver
The installer doesn't install drivers, because that needs a reboot and touches kernel modules.
Do it yourself once:
```bash
sudo ubuntu-drivers list
```
```bash
sudo ubuntu-drivers install
```
```bash
sudo reboot
```
After the reboot, check it worked:
```bash
nvidia-smi
```
You should see "Tesla T4" with 15360 MiB. NVIDIA's open kernel modules support the T4 (Turing).
On Ubuntu, pick a driver ending in `-open`, for example
`sudo apt install nvidia-driver-570-server-open`, if you prefer them. The CUDA user-space
libraries remain proprietary but free.

**Check that JARVIS uses the GPU:** run `./jarvis doctor`. Its GPU section should list CUDA for
speech-to-text. While a chat model is loaded, `ollama ps` shows `100% GPU`.

## Ollama (the local AI model)
Ollama runs natively, not in Docker. That gives it the most direct access to the T4, and you
end up with exactly one installation. It listens on `127.0.0.1:11434` only.
```bash
ollama pull qwen3:8b
```
```bash
ollama run qwen3:8b --think=false "Say hello in five words"
```

### No GPU (CPU-only servers)
Use a smaller model and set it in `.env` (`JARVIS_MODEL=...`, `STT_DEVICE=cpu`):

| Free RAM | Model |
|---|---|
| 8 GB or less | `qwen3:1.7b` |
| 8–16 GB | `qwen3:4b-instruct` |
| 16 GB or more | `qwen3:8b` (slow on CPU) |

Don't use plain `qwen3:4b`: on Ollama that tag is the thinking-only 2507 model, so it
reasons out loud before every answer even with `--think=false`. `qwen3:4b-instruct` is
the same size without the thinking.

## Docker without sudo
After the installer adds you to the `docker` group, **log out and back in** (or run `newgrp docker`).

## Letting ESP32s connect (LAN only)
By default MQTT only listens on 127.0.0.1. To let devices on your Wi-Fi connect, set your
server's LAN IP in `.env`:
```
MQTT_BIND=192.168.1.50
```
Then run `./stop.sh && ./start.sh`. **Never** port-forward 1883 on your router. For access from
outside your home, use a VPN such as WireGuard or Tailscale.

## Stop / restart
```bash
./stop.sh
```
```bash
./start.sh
```

## Update safely
```bash
./update.sh
```
This makes a backup, then runs `git pull --ff-only`, refreshes the Python packages and the
pinned images, and restarts the services. To roll back, check out the previous commit and run
`./restore.sh <backup>`.

## Uninstall without losing data
```bash
./backup.sh --with-models
```
```bash
./stop.sh
```
```bash
docker compose down
```
`docker compose down` removes the containers but **keeps** the database volume. Only
`docker compose down -v` deletes the database, so don't run that unless you mean it. Your
files in `data/` and `.env` stay until you delete the folder yourself. To remove Ollama:
`sudo systemctl disable --now ollama`.

## Rotating credentials
- **A device:** run `./jarvis devices rotate <id>`, then re-flash it.
- **The MQTT server password:** delete the `MQTT_PASSWORD=` value in `.env`, then run
  `./jarvis secrets init`, `./jarvis devices init-broker` and `./jarvis devices reload-broker`.
- **The database password:** it's set when the database is first created. To change it later,
  run `ALTER USER jarvis PASSWORD '…'` inside the container, then update `.env`.
- **API keys:** `./jarvis keys`, choose the service, then `r` to replace it.

## Completely disable device control or microphones/cameras
- **Devices:** run `./jarvis devices disable <id>` for each device, or `docker compose stop mosquitto`.
- **Camera:** keep `VISION_ENABLED=false` (the default). `./jarvis vision stop` stops a running camera immediately.
- **Microphone:** nothing listens unless you run `./jarvis voice listen`. Inside it, `m` mutes.
