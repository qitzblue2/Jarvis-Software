# Architecture

```mermaid
flowchart LR
  subgraph Clients
    CLI[./jarvis CLI]
    Dash[Web dashboard - next phase]
    Mic[Voice client: mic + speaker]
  end
  subgraph Server["Home server (modular monolith)"]
    Brain[Brain / orchestrator - next phase]
    Keys[API key manager]
    Hub[DeviceHub]
    Voice[Voice: Piper TTS, faster-whisper STT, openWakeWord]
    Vision[Vision: YOLOX + motion, off by default]
    DB[(PostgreSQL + pgvector)]
    Broker[(Mosquitto MQTT)]
    Ollama[Ollama - native, GPU]
  end
  ESP[ESP32 panel / sensor / helmet]
  CLI --> Keys & Hub & Voice & Vision
  Dash -. websocket .-> Brain
  Mic --> Voice --> Brain
  Brain --> Ollama
  Brain --> Hub --> Broker <--> ESP
  Vision -- compact events --> Brain
  Brain --> DB
```

## Device command flow
```mermaid
sequenceDiagram
  participant U as You / Brain
  participant H as DeviceHub
  participant B as Mosquitto (ACL)
  participant D as ESP32
  U->>H: send(demo, led.set, {on:true})
  H->>H: device paired? command allowed? args valid?
  H->>B: publish command {id, expires}
  B->>D: deliver (only demo may read it)
  D->>D: dedupe, check expiry, apply
  D->>B: ack {id, ok, result} on its own event topic
  B->>H: deliver
  H-->>U: acked (44 ms) — or timeout / device_error / offline
```

## Voice flow
```mermaid
flowchart LR
  A[Mic 16 kHz, in memory] --> W{wake word or key}
  W -- no --> A
  W -- yes --> R[record until silence] --> S[faster-whisper] --> T[text] --> X[brain / echo] --> P[Piper TTS] --> O[speaker]
```

## Code layout
```
backend/app/
  core/       config (pydantic-settings), .env handling, redacting logs, paths
  keys/       provider catalog + key wizard
  devices/    protocol schemas, registry + Mosquitto credentials, hub, simulator, CLI
  voice/      voices catalog, tts, stt, wakeword, live loop, training/
  vision/     detector (YOLOX ONNX), motion zones, camera service, CLI
backend/tests/   pytest (real Mosquitto broker used where installed)
scripts/         doctor, discovery, shared shell helpers
firmware/        ESP32 sketches
config/mosquitto broker config (+ generated passwd/acl, git-ignored)
```
