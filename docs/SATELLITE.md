# Raspberry Pi speakers & microphones ("satellites")

Each Raspberry Pi with a microphone and a speaker becomes one **room** of JARVIS. The Pi
listens for "Hey Jarvis" itself and only then streams your voice to the JARVIS server. The
server turns it into text, thinks, and streams the spoken answer back.

```
  Raspberry Pi (kitchen)                                 JARVIS server (home PC or VPS)
  mic → "Hey Jarvis" detector ──(TLS, port 7443)──────▶  speech-to-text → brain → voice
  speaker ◀───────────────────────── reply audio ─────  (granite4 + Piper)
```

## Why this works both at home and with a VPS

**The Pi always dials out to the server.** The server never connects to the Pi. So:

| Server is… | What you do | Router port forwarding at home? |
|---|---|---|
| your **home PC** (same network as the Pi) | pair with the PC's LAN address, e.g. `192.168.1.20` | **no** |
| a **VPS** on the internet | pair with the VPS's public address, and allow TCP **7443** in the VPS firewall | **no** (the Pi dials out, like a browser does) |
| both (moving from one to the other) | list both addresses, see [Moving to a VPS](#moving-to-a-vps-later) | no |

Security for the internet case is built in. You don't need a VPN, but you can use one (see the end of this page).
- **Encrypted (TLS 1.2+).** The Pi checks the server's exact certificate (its fingerprint is
  in the pairing file) *before* it sends its secret. A fake server gets nothing.
- **One secret per Pi.** The server stores only a hash of it. A stolen secret can be cancelled with
  `./jarvis satellites rotate <room>` or `remove`.
- **Brute force is blocked.** 8 wrong secrets from one IP within 10 minutes and that IP is blocked.
- **The microphone stays at home until the wake word.** No audio leaves the Pi until it hears "Hey Jarvis"
  (or you press push-to-talk), and it stops when you stop talking: at most 20 seconds per question.
  Nothing is recorded to disk unless you set `KEEP_RAW_AUDIO=true` on the server.

## Setup (about 10 minutes)

### 1. On the JARVIS server
```bash
cd ~/jarvis
nano .env                         # set SATELLITE_BIND=0.0.0.0   (the installer can do this for you)
./stop.sh && ./start.sh
./jarvis satellites pair kitchen --host 192.168.1.20      # the address the Pi uses to reach the server
```
For a VPS, use its public IP as the `--host`, and open the port in the VPS provider's
firewall panel and/or `sudo ufw allow 7443/tcp`. JARVIS never changes firewalls for you.

`pair` prints the path of the Pi's pairing file, `data/satellites/kitchen/satellite.json`.
It contains the Pi's secret, so treat it like a password.

### 2. On the Raspberry Pi
Use **64-bit Raspberry Pi OS** (Bookworm or newer) for the wake word. A 32-bit OS works with push-to-talk only.
Pi 4 or Pi 5 recommended; a Pi 3B+ works but is slower to detect the wake word.

```bash
git clone https://github.com/qitzblue2/jarvis-software.git ~/jarvis-src
cp -r ~/jarvis-src/satellite ~/jarvis-satellite
scp USER@SERVER:~/jarvis/data/satellites/kitchen/satellite.json ~/jarvis-satellite/
cd ~/jarvis-satellite && ./install.sh
```
The installer:
- asks before installing `libportaudio2` and `python3-venv`;
- installs everything else into `~/jarvis-satellite/.venv` (nothing system-wide);
- lists your audio devices;
- offers to start the satellite automatically at boot (a systemd *user* service).

### 3. Test
```bash
~/jarvis-satellite/.venv/bin/python ~/jarvis-satellite/jarvis_satellite.py --text "what time is it"
~/jarvis-satellite/.venv/bin/python ~/jarvis-satellite/jarvis_satellite.py --list-devices
~/jarvis-satellite/.venv/bin/python ~/jarvis-satellite/jarvis_satellite.py      # live: say "Hey Jarvis"
```
In live mode in a terminal, **Enter** = push-to-talk, **m** = mute the microphone, **q** = quit.

Wrong microphone or speaker? Add `--input N --output N` (numbers from `--list-devices`) to
`ExecStart` in `~/.config/systemd/user/jarvis-satellite.service`, then
`systemctl --user daemon-reload && systemctl --user restart jarvis-satellite`.

## The wake word
The Pi downloads the wake-word model **from your server** when it connects, and checks every file.
So the server needs one:
- `./jarvis voice train-wakeword` trains your own (best, takes a while; see [VOICE.md](VOICE.md)), or
- `./jarvis voice wakeword-pretrained` downloads openWakeWord's ready-made "hey jarvis" (CC BY-NC-SA, personal use only).

Restart the server afterwards. Every Pi picks the model up the next time it connects. Too sensitive
or not sensitive enough? Add `--threshold 0.6` (stricter) or `--threshold 0.4` to the service.

## Several rooms
Pair one Pi per room: `./jarvis satellites pair kitchen`, `… pair living_room`, `… pair bedroom`.
- If two Pis hear "Hey Jarvis" at the same time, **the loudest one (closest to you) answers** and
  the others go quiet.
- Timers answer in the room where you set them: "Your pasta timer is done" plays in the kitchen.
- Say "Hey Jarvis" while it's talking to interrupt it.
- Announcements: "announce dinner is ready in the living room", or "…everywhere".

## Managing Pis
```bash
./jarvis satellites list
./jarvis satellites rotate kitchen                     # new secret: copy the new file to the Pi
./jarvis satellites rotate kitchen --host 51.79.124.195 # new secret + new server address(es)
./jarvis satellites disable kitchen | enable kitchen
./jarvis satellites remove kitchen
./jarvis satellites fingerprint                        # the server's certificate fingerprint
```
Which Pis are online, and what they're doing, is shown in the web page's sidebar.

## Moving to a VPS later
The pairing file holds the server's **certificate fingerprint** plus a list of addresses. To move
without re-pairing every Pi, the VPS must have the same certificate and secrets:
1. Copy `data/satellites/` from the home server to the VPS (`scp -r`). That folder holds the certificate and the secrets.
2. On the VPS, give each Pi the new address: `./jarvis satellites rotate kitchen --host <VPS-IP>`,
   then copy the new file to the Pi.

To be ready for both, pair with two addresses from the start:
`./jarvis satellites pair kitchen --host 192.168.1.20 --host 51.79.124.195`. The Pi tries them in
order and uses the first one that answers. (This only helps if the VPS has the copied `data/satellites/`.)

## Bandwidth and latency
- Upstream while you speak: about 32 KB/s (raw 16 kHz audio), only after the wake word.
- Downstream: the spoken reply, sentence by sentence, so it starts talking before the whole answer is ready.
- Measured in the build environment (4 CPU threads, no GPU, granite4, Pi on the same machine):

  | Question | Time until the reply has finished arriving |
  |---|---|
  | "Set a timer for ten seconds" (fast path) | 2.4 s |
  | "What is the capital of Japan?" (AI model) | 5.5 s |

  Over the internet, add your ping time.

## Troubleshooting
| Message on the Pi | Meaning / fix |
|---|---|
| `can't reach …: Connection refused` | Server not running, or `SATELLITE_BIND=127.0.0.1`, or the port isn't open in the firewall |
| `can't reach …: timed out` | Wrong address, or a firewall drops the traffic (VPS panel!) |
| `fingerprint mismatch … Not sending the secret` | You reinstalled the server or are talking to a different machine. Pair the Pi again |
| `server refused this satellite` | Secret rotated or Pi removed/disabled. Copy a fresh pairing file |
| `too many failed logins` | That IP sent wrong secrets 8 times. Wait 10 minutes |
| `server has no wake-word model yet` | See [The wake word](#the-wake-word). Push-to-talk works meanwhile |
| `playback problem: Error querying device` | No speaker found. Check `--list-devices` and set `--output` |

Logs: `journalctl --user -u jarvis-satellite -f` on the Pi, and `logs/jarvis.log` on the server.

## Optional: a private network instead of an open port
If you'd rather not open port 7443 on the VPS at all, put the server and the Pis on a private
WireGuard/Tailscale network and pair with the server's private address. JARVIS works the same.
