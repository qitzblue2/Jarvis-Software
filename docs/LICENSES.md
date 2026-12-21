# Open-source components and licenses

Everything JARVIS needs is free. This table shows exactly what each part is and whether it has
any limit.

| Component | Role | License | Notes |
|---|---|---|---|
| Python, FastAPI (next phase), Pydantic, httpx, psutil | backend | PSF / MIT / BSD | |
| paho-mqtt | MQTT client | EPL-2.0 / EDL-1.0 | |
| Eclipse Mosquitto 2.0.22 | MQTT broker | EPL-2.0 / EDL-1.0 | Docker image |
| PostgreSQL 17 + pgvector 0.8.1 | database | PostgreSQL License | Docker image |
| Ollama | runs local LLMs | MIT | native install |
| Qwen3 (default chat model) | LLM | Apache-2.0 | |
| faster-whisper / CTranslate2 / Whisper models | speech-to-text | MIT | |
| Piper TTS (`piper-tts`, piper1-gpl) | text-to-speech engine | **GPL-3.0** | fine for personal use; if you *distribute* JARVIS bundled with Piper, GPL terms apply |
| Piper voices | voices | per voice | only freely licensed voices are offered (see VOICE.md) |
| openWakeWord (code + feature models) | wake-word runtime | Apache-2.0 | installed `--no-deps` (its tflite pin has no Py3.12 wheels) |
| openWakeWord pre-trained `hey_jarvis` | wake word | **CC BY-NC-SA 4.0** | *not used by default*; replaced by your own trained model |
| YOLOX (Megvii) | object detection | Apache-2.0 | chosen over Ultralytics (AGPL) |
| OpenCV, ONNX Runtime, ONNX, NumPy, SciPy | vision/ML | Apache-2.0 / MIT / BSD | |
| Arduino-ESP32 core, PubSubClient, ArduinoJson | firmware | LGPL-2.1 / MIT / MIT | |
| Adafruit NeoPixel / DHT / SSD1306 | firmware libs | LGPL-3.0 / MIT / BSD | |
| NVIDIA driver (open kernel modules) / CUDA | GPU | MIT/GPL modules; CUDA proprietary but free | no open CUDA replacement works on a T4 |
| Docker Engine | containers | Apache-2.0 | Docker *Desktop* (paid for large firms) is not used |

JARVIS's own code is MIT-licensed.
