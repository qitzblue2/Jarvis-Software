# Vision (optional, off by default)

- **Detector:** YOLOX (Megvii, **Apache-2.0**) on ONNX Runtime. Ultralytics YOLO isn't used,
  because its AGPL license imposes strict sharing terms.
- **What it detects:** object classes from the COCO set (person, cat, dog, car, …). It never
  identifies *who* someone is. There is no face recognition, biometric matching, emotion
  inference or tracking of people across cameras.
- **Motion:** OpenCV background subtraction, limited to the zones you draw.
- **Snapshots:** off unless `VISION_SNAPSHOTS=true`. People are blurred in them, and they're
  deleted after `VISION_RETENTION_HOURS`.
- **Visible state:** `data/vision/status.json` says whether a camera is open. The CLI prints
  `● CAMERA ACTIVE`, and the dashboard will show a red indicator.
- **Stop immediately:** press Ctrl+C or run `./jarvis vision stop`.

## Enabling
In `.env`:
```
VISION_ENABLED=true
```
```bash
./jarvis vision watch --source 0 --zone "door:0.1,0.2;0.5,0.2;0.5,0.95;0.1,0.95"
```
`--source` takes a USB camera number or an RTSP URL from your own camera. The output is one
JSON event per detection: `{"type":"vision.detection","zones":["door"],"objects":{"person":1}}`.

## Models
| Model | Input | Notes |
|---|---|---|
| `yolox_nano` (default) | 416 | 3.6 MB, about 60 ms per frame on a 4-core CPU (measured in the build environment) |
| `yolox_tiny` | 416 | more accurate |
| `yolox_s` | 640 | best of the three; use the GPU (`pip install onnxruntime-gpu`) |

Camera frames are never sent to the language model. The future brain only receives the
compact events, plus a single still frame when you explicitly ask "what do you see?".
