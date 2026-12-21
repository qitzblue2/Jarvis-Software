# Testing the apps (no hardware needed)

Every step shows the command, what it does and what you should see. Stop any running command
with **Ctrl+C**. Run everything from the `jarvis` folder.

## Fastest: the test panel (one page, one button per app)
From your own PC (Windows, macOS or Linux), one command connects, starts the panel and
forwards it to your browser over SSH. Nothing is opened to the internet:
```bash
ssh -t -L 8765:127.0.0.1:8765 root@YOUR_SERVER "cd ~/jarvis && ./jarvis testpanel"
```
Then open the `http://127.0.0.1:8765/?t=...` link it prints, and press **Run all**.
Press Ctrl+C in that window to stop it.

## 0. Install and check

```bash
./install.sh
```

Answer the questions (Enter accepts the default shown in capitals). At the end you see
`✓ Install finished`.

```bash
./doctor.sh
```

Shows ✓ / ⚠ / ✗ per check with a `→` hint for anything missing. Warnings for Ollama or the
GPU are fine for now.

## 1. API keys (optional)

```bash
./jarvis keys
```

You get a numbered menu of services. Type a number, open the link it shows, paste the key
(your typing stays hidden), and answer **Y** to "Test it now?". You'll see
`✓ key accepted` or a clear reason it failed. Keys go into `.env` (permissions 600). The old
file is backed up to `data/backups/env/` first. Type `c` to turn cloud AI on or off (it's off by
default), and `q` to quit.

Without the menu:

```bash
./jarvis keys list
```

```bash
./jarvis keys test
```

## 2. Devices + simulator

Start the MQTT broker (and the database):

```bash
./start.sh
```

Pair a pretend LED panel. Its login is created and shown **once**:

```bash
./jarvis devices pair demo --type esp32_status_panel
```

In a **second terminal**, start the fake device:

```bash
./jarvis simulate demo
```

It prints `[demo] online as simulated esp32_status_panel`. Back in the first terminal:

```bash
./jarvis devices list
```

```bash
./jarvis devices send demo led.set on=true
```

Expected: `✓ acked: acknowledged by device in ~40 ms` plus the device's new state.

Try things that must fail honestly:

```bash
./jarvis devices send demo led.brightness level=500
```

→ `✗ rejected: invalid argument level…`

```bash
./jarvis devices send demo shell.exec cmd=ls
```

→ `✗ rejected: 'shell.exec' is not allowed`

Stop the simulator (Ctrl+C), then:

```bash
./jarvis devices send demo ping
```

→ `✗ offline`. Now restart the simulator with `--no-ack` and send again: you get `✗ timeout`.
JARVIS never claims success without a reply from the device.

Helmet:

```bash
./jarvis devices pair helmet --type helmet_v0
```

```bash
./jarvis simulate helmet --interval 2
```

```bash
./jarvis devices send helmet hud.notify "text=Server at 42C"
```

The simulator prints `HUD ▶ Server at 42C`. Watch all traffic live:

```bash
./jarvis devices monitor
```

## 3. Voice

```bash
./jarvis voice voices
```

This lists the freely licensed voices. Then check the whole speech chain (it downloads about
200 MB the first time):

```bash
./jarvis voice roundtrip "Good evening. All systems are online."
```

Expected: timings for text-to-speech and speech-to-text, and the text read back.

```bash
./jarvis voice say "Hello, I am JARVIS" --out hello.wav
```

```bash
./jarvis voice transcribe hello.wav
```

With a microphone and speakers attached (`sudo apt install libportaudio2` first):

```bash
./jarvis voice devices
```

```bash
./jarvis voice listen --ptt
```

Press Enter, speak, then pause. JARVIS replies with what it heard. Type `m` + Enter to mute
and `q` + Enter to quit.

## 4. Your own wake word

```bash
./jarvis voice train-wakeword
```

This takes about 20–40 minutes on CPU (less on a fast machine). It prints progress and finally
a table of recall and false-accept rates **measured on voices it never trained on**. Then:

```bash
./jarvis voice say "hey jarvis, what time is it" --out ww.wav
```

```bash
./jarvis voice wakeword-test ww.wav
```

You can lower false triggers by recording 30–60 minutes of normal room sound (TV, talking,
music), saving it as WAV files in a folder, and retraining:

```bash
./jarvis voice train-wakeword --negatives-dir ~/room-audio
```

## 5. Vision (optional)

```bash
./jarvis vision detect some-photo.jpg --out annotated.jpg
```

This lists objects and writes a copy of the photo with boxes drawn on it. Live camera
(disabled by default):

```bash
./jarvis vision watch --source 0 --i-understand
```

It prints `● CAMERA ACTIVE`. Stop it with Ctrl+C or, from another terminal:

```bash
./jarvis vision stop
```

## 6. Backup / restore

```bash
./backup.sh
```

```bash
./restore.sh backups/jarvis-YYYYmmdd-HHMMSS.tar.gz
```

## 7. Automated tests (for the curious)

```bash
make test
```

Runs the whole test suite (around 1 minute; the slow model-download tests are skipped unless
you run `make test-all`).
