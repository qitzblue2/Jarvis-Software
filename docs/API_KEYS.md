# API keys — the easy way

**JARVIS needs no API keys.** Chat runs on your local Ollama model; voice and vision run locally.
Keys are only for optional extras.

```bash
./jarvis keys
```

```
J.A.R.V.I.S. - API keys   file: /home/you/jarvis/.env
Cloud AI providers: DISABLED (local Ollama is always the default)

  Cloud AI (optional - JARVIS uses your local model by default)
    1. OpenAI                   not set        optional cloud chat model
    2. Anthropic (Claude)       set sk-…a1b2   optional cloud chat model
  ...
Pick a number to add/change a key, t=test all, c=turn cloud AI on, q=quit:
```

1. Type the number of a service. JARVIS shows where to get the key and its privacy note.
2. Paste the key. Your typing is hidden.
3. Press **Enter** to test it: JARVIS makes one harmless read-only request, such as listing
   models, and tells you whether the key was accepted, rejected, or the service couldn't be reached.

| Service | Used for | Variable |
|---|---|---|
| OpenAI, Anthropic, Gemini, Groq, OpenRouter, Mistral | optional cloud chat models (only when cloud AI is ON) | `OPENAI_API_KEY`, … |
| OpenWeatherMap | weather answers | `OPENWEATHER_API_KEY` |
| Hugging Face | gated model downloads (most models need none) | `HF_TOKEN` |
| Home Assistant (local) | your existing smart-home devices | `HOME_ASSISTANT_URL`, `HOME_ASSISTANT_TOKEN` |

## Scripted use
```bash
./jarvis keys list
```
```bash
echo "sk-..." | ./jarvis keys set openai
```
```bash
./jarvis keys test openai
```
```bash
./jarvis keys remove openai
```
```bash
./jarvis keys cloud off
```

## Where keys live and how they're protected
- They live only in `.env` in the project folder. That file has permissions `600` (only you can
  read it) and is listed in `.gitignore`.
- Before each change, the old file is copied to `data/backups/env/` (the last 5 are kept).
- Keys are never printed in full (`sk-…a1b2`) and logs redact anything that looks like a key or token.
- **Cloud AI stays off even when a key is saved**, until you turn it on (`c` in the menu). JARVIS
  never falls back to the cloud silently.
- Don't paste keys into chats, issues or screenshots. If one leaks, revoke it on the provider's
  site and replace it here.
