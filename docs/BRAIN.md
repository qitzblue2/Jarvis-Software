# The brain

The brain is what answers you: from the web page, `./jarvis chat`, or a Raspberry Pi in any room.
It runs as one program, `./jarvis serve`, which `./start.sh` starts in the background.

## How a question is answered
```
"Hey Jarvis, set a pasta timer for 10 minutes"
   │
   ├─ 1. Waiting for a yes/no?   ("Delete note 3?" → "yes")
   ├─ 2. Fast path               timers, time/date, lights on/off, simple maths, "remember that…",
   │                              weather, stop. Answers in ~0 s, no AI model needed.
   └─ 3. AI model (granite4)     everything else. It can use tools; every tool call is checked,
                                  permission-gated and written to the audit log.
```
- **Tools:** time, calculator (safe, no code execution), timers, notes/memory, device commands
  (through the MQTT device manager, success only when the device confirms), announcements to rooms,
  weather (needs `OPENWEATHER_API_KEY` + `JARVIS_LOCATION`), and server status.
- **Permissions:** reading things is free. Small reversible actions (light, timer, note) just run.
  Deleting a note asks "are you sure?" first. Locks, alarms, weapons or shell commands don't exist
  as tools at all, so the model can't call them.
- **Honesty:** the model is only told something worked if the tool result says `OK`. If it
  claims an action without calling a tool, JARVIS adds "Correction: I didn't actually do that." If a
  device doesn't confirm, you hear that it failed.
- **Memory:** "remember that my wife is called Ana" saves a note. Notes are given to the model
  with every question, so "what's my wife called?" works. "Delete note 1" asks for confirmation.
  The last few messages of a conversation are remembered too (follow-up questions work).

## The model: granite4:7b-a1b-h
A 7-billion-parameter "mixture of experts" model that only uses about 1 billion parameters per
word. That's why it's fast on an ordinary CPU. 4.2 GB download, Apache-2.0 license, built for tools.

| Machine | Speed (measured) |
|---|---|
| Build environment: 4 CPU threads (Xeon 2.6 GHz), 15 GB RAM, no GPU | 14–20 words/s generating; a typical answer in 2–6 s |
| Your i7-8700K, 16 GB | not measured yet. Expect at least the same (6 cores / 12 threads) |
| A VPS like the test one (3 EPYC threads, 9.7 GB) | not measured. Expect a bit slower; it fits in RAM |

Tips for speed:
- Keep the model loaded: `LLM_KEEP_ALIVE=30m` (the default) or `-1` for always.
- A short question with no tools needed is fastest. JARVIS only sends the tool descriptions a
  question plausibly needs, because reading them costs time on a CPU.
- On CPU, prompt reading runs at about 70 words/s here. Long histories make answers slower; JARVIS keeps only the last 6 messages.

**Already running the model in LM Studio** (`ibm-granite/granite-4.0-h-tiny` is the same model)?
Run `./jarvis model setup`: it finds LM Studio or Ollama on this machine, tests speed and tool
calling, and saves the settings. `./jarvis model test` re-checks it any time.

Other models: set `JARVIS_MODEL=` in `.env`, then `ollama pull <model>` and restart.
`qwen3:4b-instruct` is smaller but was slower here (6.7 words/s). Avoid "thinking" models for voice.
Using llama.cpp instead of Ollama: `LLM_BACKEND=openai` and `LLM_BASE_URL=http://127.0.0.1:8080/v1`.

## Using it
| Where | How |
|---|---|
| Terminal | `./jarvis chat` (or `./jarvis chat "what time is it"` for one question) |
| Browser | `./start.sh` prints the address. From your PC: `ssh -L 8000:127.0.0.1:8000 you@server`, then open http://127.0.0.1:8000 |
| Laptop app | see [DESKTOP_APP.md](DESKTOP_APP.md) |
| Rooms | Raspberry Pis, see [SATELLITE.md](SATELLITE.md) |

**Web login:** the first account is created by the installer, with `./jarvis admin create NAME`,
or on the web page itself, but only when you open it from the server (or through the SSH tunnel).
Forgot the password: `./jarvis admin password NAME`.

The web page and API listen on `127.0.0.1` only (`JARVIS_API_HOST`). To use it from other
devices at home set `JARVIS_API_HOST=0.0.0.0`. Login is required for everything, wrong
passwords are limited to 10 per 10 minutes per IP, and sessions are signed cookies (HttpOnly, SameSite=Strict).
Don't expose it to the internet without HTTPS (e.g. a reverse proxy); use the SSH tunnel instead.

## Database
- Default: **SQLite**, one file `data/jarvis.db`. Nothing to run, ideal for a VPS.
- **PostgreSQL** (the Docker container): set
  `DATABASE_URL=postgresql+psycopg://jarvis:<POSTGRES_PASSWORD>@127.0.0.1:5432/jarvis` in `.env`
  and `./stop.sh && ./start.sh`. The tables are created automatically.
Both were tested (users, notes, conversation history, audit log, re-opening).
Passwords are stored as scrypt hashes, never in plain text.

## API (for your own scripts)
All endpoints need a login (cookie, or `Authorization: Bearer <token>` from `/api/login`).

| Endpoint | What it does |
|---|---|
| `POST /api/login` `{username, password}` | returns a token (valid 30 days) |
| `POST /api/chat` `{text, conversation_id?}` | streams the answer as JSON lines: `start`, `text`, `tool`, `done` |
| `GET /api/status` | model, database, MQTT, voice, Pi link, rooms online, devices, timers |
| `GET /api/notes`, `DELETE /api/notes/{id}` | your saved notes |
| `GET /api/audit` | every tool call: who, what, allowed/denied, result |
| `GET /api/tools` | the tools and their permission level |
| `POST /api/say` `{text, room?}` | speak a message on one room's Pi, or all of them |
| `GET /api/conversations`, `GET`/`DELETE /api/conversations/{id}` | your saved chats |
| `POST /api/voice/transcribe` (WAV body) | speech to text |
| `POST /api/voice/speak` `{text}` | text to speech, returns WAV |
| `GET /api/tests`, `POST /api/tests/{name}` | the self-tests the desktop app runs |
| `GET /api/health` | no login; for monitoring |
