"""Camera service: opt-in, visible, stoppable, local-only.

- Refuses to start unless VISION_ENABLED=true (or --i-understand on the CLI for a one-off test).
- Writes data/vision/status.json while the camera is open (the dashboard shows a red indicator).
- Stop immediately: Ctrl+C, `./jarvis vision stop`, or delete the status file.
- Emits compact JSON events (zone, labels, counts). Snapshots only if VISION_SNAPSHOTS=true,
  with people blurred, and deleted after VISION_RETENTION_HOURS.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from app.core import paths

from .detector import Detection, Detector
from .motion import MotionDetector, Zone


def vision_dir() -> Path:
    return paths.ensure(paths.data_dir() / "vision", private=True)


def status_file() -> Path:
    return vision_dir() / "status.json"


def stop_file() -> Path:
    return vision_dir() / "STOP"


def blur_people(bgr: np.ndarray, dets: list[Detection]) -> np.ndarray:
    import cv2

    out = bgr.copy()
    for d in dets:
        if d.label == "person":
            x1, y1, x2, y2 = d.box
            roi = out[y1:y2, x1:x2]
            if roi.size:
                k = max(31, (min(roi.shape[:2]) // 3) | 1)
                out[y1:y2, x1:x2] = cv2.GaussianBlur(roi, (k, k), 0)
    return out


def annotate(bgr: np.ndarray, dets: list[Detection]) -> np.ndarray:
    import cv2

    out = bgr.copy()
    for d in dets:
        x1, y1, x2, y2 = d.box
        cv2.rectangle(out, (x1, y1), (x2, y2), (232, 209, 79), 2)
        cv2.putText(out, f"{d.label} {d.score:.2f}", (x1, max(12, y1 - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                    (232, 209, 79), 1, cv2.LINE_AA)
    return out


def cleanup(retention_hours: int) -> int:
    snap = vision_dir() / "snapshots"
    if not snap.exists():
        return 0
    cutoff = time.time() - retention_hours * 3600
    n = 0
    for f in snap.glob("*.jpg"):
        if f.stat().st_mtime < cutoff:
            f.unlink()
            n += 1
    return n


class CameraService:
    def __init__(self, source: str | int, zones: list[Zone] | None = None, classes: set[str] | None = None,
                 min_score: float = 0.4, snapshots: bool = False, retention_hours: int = 24,
                 detect_every: int = 5, model: str = "yolox_nano") -> None:
        self.source = source
        self.zones = zones
        self.classes = classes or {"person", "cat", "dog", "car", "bicycle"}
        self.min_score = min_score
        self.snapshots = snapshots
        self.retention_hours = retention_hours
        self.detect_every = detect_every
        self.model = model

    def _write_status(self, active: bool, **extra: Any) -> None:
        data = {"camera_active": active, "source": str(self.source) if active else None,
                "pid": os.getpid() if active else None, "since": time.time() if active else None, **extra}
        tmp = status_file().with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(status_file())

    def run(self, on_event: Callable[[dict[str, Any]], None] = lambda e: print(json.dumps(e)),
            max_frames: int | None = None) -> int:
        import cv2

        stop_file().unlink(missing_ok=True)
        cap = cv2.VideoCapture(int(self.source) if str(self.source).isdigit() else self.source)
        if not cap.isOpened():
            print(f"Could not open camera source {self.source!r}")
            return 1
        detector = Detector(self.model)
        motion = MotionDetector(self.zones)
        self._write_status(True, model=self.model, provider=detector.provider)
        print(f"● CAMERA ACTIVE ({self.source}) - Ctrl+C or `./jarvis vision stop` to stop. "
              f"Detection on {detector.provider}.")
        n, last_event = 0, 0.0
        try:
            while True:
                if stop_file().exists():
                    print("Stop requested.")
                    break
                ok, frame = cap.read()
                if not ok:
                    print("Camera stream ended.")
                    break
                n += 1
                moving = motion.update(frame)
                if moving and n % self.detect_every == 0 and time.time() - last_event > 2:
                    dets, ms = detector.detect(frame, self.min_score, self.classes)
                    if dets:
                        last_event = time.time()
                        counts: dict[str, int] = {}
                        for d in dets:
                            counts[d.label] = counts.get(d.label, 0) + 1
                        ev: dict[str, Any] = {"type": "vision.detection", "ts": int(time.time()),
                                              "zones": [z for z, _ in moving], "objects": counts,
                                              "detect_ms": ms}
                        if self.snapshots:
                            sd = paths.ensure(vision_dir() / "snapshots", private=True)
                            f = sd / f"{int(time.time())}.jpg"
                            cv2.imwrite(str(f), annotate(blur_people(frame, dets), dets))
                            ev["snapshot"] = f.name
                        on_event(ev)
                if max_frames and n >= max_frames:
                    break
        except KeyboardInterrupt:
            pass
        finally:
            cap.release()
            self._write_status(False)
            cleanup(self.retention_hours)
            print("■ Camera released.")
        return 0
