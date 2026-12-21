"""./jarvis vision - optional, local object/motion detection (OFF by default).

  download-model [name]            yolox_nano (default, fast), yolox_tiny, yolox_s (more accurate)
  detect image.jpg [--out a.jpg]   detect objects in a still image
  watch --source 0|rtsp://…        live camera: motion zones -> object events (needs VISION_ENABLED=true)
  stop                             stop a running camera immediately
  status                           is a camera active right now?
  cleanup                          delete snapshots older than the retention period

There is no face recognition, identity matching or person tracking - by design.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.core.config import get_settings


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="./jarvis vision", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("download-model").add_argument("name", nargs="?", default="yolox_nano")
    d = sub.add_parser("detect")
    d.add_argument("image", type=Path)
    d.add_argument("--out", type=Path)
    d.add_argument("--model", default="yolox_nano")
    d.add_argument("--blur-people", action="store_true")
    w = sub.add_parser("watch")
    w.add_argument("--source", required=True)
    w.add_argument("--zone", action="append", default=[], help="name:x,y;x,y;x,y (0-1 coords)")
    w.add_argument("--classes", default="person,cat,dog,car,bicycle")
    w.add_argument("--model", default="yolox_nano")
    w.add_argument("--i-understand", action="store_true", help="one-off test without VISION_ENABLED=true")
    for name in ("stop", "status", "cleanup"):
        sub.add_parser(name)
    a = p.parse_args(argv)
    s = get_settings()

    if a.cmd == "download-model":
        from .detector import download

        print(f"✓ {download(a.name)}")
        return 0
    if a.cmd == "detect":
        import cv2

        from .detector import Detector
        from .service import annotate, blur_people

        img = cv2.imread(str(a.image))
        if img is None:
            print(f"Can't read image {a.image}")
            return 1
        det = Detector(a.model)
        dets, ms = det.detect(img, s.vision_min_confidence)
        for x in dets:
            print(f"  {x.label:<14} {x.score:.2f}  box={x.box}")
        print(f"{len(dets)} objects in {ms} ms on {det.provider} ({a.model})")
        if a.out:
            out = blur_people(img, dets) if a.blur_people else img
            cv2.imwrite(str(a.out), annotate(out, dets))
            print(f"✓ wrote {a.out}")
        return 0
    if a.cmd == "watch":
        if not (s.vision_enabled or a.i_understand):
            print("Vision is disabled. Set VISION_ENABLED=true in .env to allow cameras,\n"
                  "or add --i-understand for a one-off test.")
            return 1
        from .motion import parse_zone
        from .service import CameraService

        svc = CameraService(a.source, [parse_zone(z) for z in a.zone] or None,
                            {c.strip() for c in a.classes.split(",") if c.strip()},
                            s.vision_min_confidence, s.vision_snapshots, s.vision_retention_hours, model=a.model)
        return svc.run()
    if a.cmd == "stop":
        from .service import status_file, stop_file

        stop_file().touch()
        st = json.loads(status_file().read_text()) if status_file().exists() else {}
        print("Stop signal sent." if st.get("camera_active") else "No camera is active.")
        return 0
    if a.cmd == "status":
        from .service import status_file

        st = json.loads(status_file().read_text()) if status_file().exists() else {"camera_active": False}
        print("● CAMERA ACTIVE: " + str(st.get("source")) if st.get("camera_active") else "Camera off.")
        return 0
    if a.cmd == "cleanup":
        from .service import cleanup

        print(f"Deleted {cleanup(s.vision_retention_hours)} old snapshots.")
        return 0
    return 1
