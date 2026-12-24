# JARVIS on a VPS + the desktop app for your laptop

This page gets you from "a VPS that runs the model" to "talking to JARVIS from my laptop"
in about 15 minutes.

```
 your laptop                                   your VPS
 JARVIS app  ──── HTTPS (encrypted, pinned) ──▶ JARVIS brain ──▶ granite model (LM Studio or Ollama)
 chat · voice · tests                            port 8000        same machine, 127.0.0.1 only
```

## 1. On the VPS: connect JARVIS to the model you already run
JARVIS works with the model in **LM Studio** (`ibm-granite/granite-4.0-h-tiny`) or **Ollama**
(`granite4:7b-a1b-h`). It's the same model either way.

If JARVIS is already installed on the VPS:
```bash
cd ~/jarvis && git pull && ./update.sh
```
Otherwise install it first:
```bash
git clone https://github.com/qitzblue2/jarvis-software.git ~/jarvis && cd ~/jarvis && ./install.sh
```
Then let JARVIS find and test your model:
```bash
./jarvis model setup
```
It looks for LM Studio (port 1234), Ollama (11434) and llama.cpp (8080), picks the granite model,
measures the speed, checks that tool calling works, and saves the settings. Example output:
```
Found LM Studio at http://127.0.0.1:1234/v1 with ibm-granite/granite-4.0-h-tiny. Testing it …
  ✓ answered in 3.5 s, 14.3 tokens/s: A home assistant is …
  ✓ tool calling works
✓ Saved. JARVIS now uses ibm-granite/granite-4.0-h-tiny via LM Studio.
```
**LM Studio** must have its server running with the model loaded: in the app, Developer tab → *Start server*,
or headless with `lms server start` and `lms load ibm-granite/granite-4.0-h-tiny`. To have it
survive reboots, enable LM Studio's "start server on login" setting (or run those two commands at boot).

## 2. On the VPS: turn on access for the app
```bash
./jarvis admin create yourname        # your login (skip if you already made one)
./jarvis app enable                   # HTTPS on port 8000, prints your connection code
./stop.sh && ./start.sh
```
**Open TCP port 8000** in the VPS provider's firewall panel (and `sudo ufw allow 8000/tcp` if you use
ufw). JARVIS never changes firewalls itself.

Lost the code? `./jarvis app code`. Turn remote access off again: `./jarvis app disable`.

## 3. On your laptop: install the app
| Laptop | File | How |
|---|---|---|
| Windows | `JARVIS-0.5.0-win.zip` | Unzip anywhere, run `JARVIS.exe`. Windows may warn "unknown publisher": click *More info → Run anyway* (the app isn't code-signed). |
| Windows (installer) | `JARVIS-Setup-0.5.0.exe` | From GitHub Actions (below) |
| macOS | `JARVIS-0.5.0.dmg` | From GitHub Actions. First start: right-click → *Open* (unsigned app) |
| Linux | `JARVIS-0.5.0.AppImage` | From GitHub Actions. `chmod +x` and run |

**Where to download:** GitHub → your repository → *Actions* → **Desktop app** → newest run →
*Artifacts* at the bottom. GitHub builds it automatically whenever the app's code changes.

Build it yourself instead: `cd desktop && npm install && npm run dist:win` (or `dist:mac`, `dist:linux`).

## 4. Connect
Paste the connection code, type your username and password, then click **Connect**. The app remembers you; the login
token is stored encrypted with your operating system's keychain.

## What's in the app
- **Chat:** like a normal AI assistant. Answers stream in; chats are saved on your server and listed
  on the left; you can delete them. JARVIS can also *do* things here: timers, notes ("remember
  that…"), devices, announcements to rooms, weather, server status. Every action shows as a green
  (done), yellow (needs your OK) or red (failed) line under the reply.
- **Voice:** click 🎤 (or press Space in the empty message box), talk, click again. The server
  transcribes it and JARVIS answers. Click 🔇 to make JARVIS speak its replies (it starts talking after the
  first sentence). Pick your microphone in *Settings*.
- **Tests:** *Run all tests* checks the server, database, AI model (with speed), tools, memory, voice,
  wake word, devices and room speakers on the real server. Interactive checks: blink an ESP32 LED,
  speak a message on a Raspberry Pi, record your mic and see the transcript, play the voice.
- **Your computer** (off until you turn it on in *Settings*): files, apps, volume and media,
  screenshots, clipboard, and commands you approve one by one. See [PC_ACCESS.md](PC_ACCESS.md).
- **Status:** live view of the model, database, device link, voice, rooms, devices (with sensor readings),
  timers, saved notes (you can delete them), and the audit log of every action JARVIS took or refused.

## Security
- The connection is HTTPS with your server's own certificate. The connection code contains that
  certificate's fingerprint and the app trusts **only that certificate**, so a fake server can't
  read your password.
- Login: scrypt-hashed passwords, 10 wrong tries per 10 minutes per IP, then it waits.
- The first account can only be created on the server itself (`./jarvis admin create`).
- Turn it off any time: `./jarvis app disable`. Revoke a stolen laptop: `./jarvis admin password yourname`
  changes your password. Tokens expire after 30 days.

## Troubleshooting
| The app says | Fix |
|---|---|
| Can't reach the JARVIS server | `./start.sh` on the VPS; `./jarvis app enable` done?; port 8000 open in the VPS firewall? |
| certificate does not match | You reinstalled the server or pasted an old code: `./jarvis app code` and connect again |
| Wrong username or password | `./jarvis admin password yourname` on the server |
| AI model test fails | `./jarvis model test` on the VPS; is LM Studio's server running with the model loaded? |
| Voice test fails | The server needs the voice packages: `./install.sh` (answer *yes* to voice) |
| Microphone not available | Allow microphone access for JARVIS in your OS privacy settings |
