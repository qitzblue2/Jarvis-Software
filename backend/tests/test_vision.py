import json
from pathlib import Path

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from app.vision.detector import COCO, Detection  # noqa: E402
from app.vision.motion import MotionDetector, parse_zone  # noqa: E402
from app.vision.service import CameraService, blur_people, status_file  # noqa: E402


def test_coco_has_no_identity_classes():
    assert len(COCO) == 80
    assert not any(w in c for c in COCO for w in ("face", "identity", "emotion"))


def test_parse_zone_validation():
    z = parse_zone("door:0,0;0.5,0;0.5,1")
    assert z.name == "door" and len(z.points) == 3
    with pytest.raises(ValueError):
        parse_zone("bad:0,0;2,2;1,1")


def _frames(n=60, w=320, h=240, move_from=30):
    for i in range(n):
        f = np.full((h, w, 3), 40, np.uint8)
        if i >= move_from:
            x = 20 + (i - move_from) * 6
            cv2.rectangle(f, (x, 60), (x + 60, 180), (255, 255, 255), -1)
        yield f


def test_motion_only_in_zone():
    left = parse_zone("left:0,0;0.5,0;0.5,1;0,1")
    right = parse_zone("right:0.9,0;1,0;1,1;0.9,1")
    md = MotionDetector([left, right])
    hits = set()
    for f in _frames():
        hits.update(z for z, _ in md.update(f))
    assert "left" in hits and "right" not in hits


def test_no_motion_on_static_scene():
    md = MotionDetector()
    assert all(not md.update(f) for f in _frames(move_from=10_000))


def test_blur_people_changes_only_person_boxes():
    img = (np.random.default_rng(0).integers(0, 255, (200, 200, 3))).astype(np.uint8)
    out = blur_people(img, [Detection("person", 0.9, (10, 10, 100, 100)), Detection("dog", 0.9, (120, 120, 190, 190))])
    assert not np.array_equal(out[10:100, 10:100], img[10:100, 10:100])
    assert np.array_equal(out[120:190, 120:190], img[120:190, 120:190])


def test_camera_service_status_and_no_snapshots_by_default(jarvis_env, tmp_path, monkeypatch):
    video = tmp_path / "v.avi"
    wr = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"MJPG"), 10, (320, 240))
    for f in _frames(40):
        wr.write(f)
    wr.release()

    class FakeDetector:
        provider = "fake"

        def __init__(self, *a, **k):
            pass

        def detect(self, frame, min_score, classes):
            return [Detection("person", 0.9, (10, 10, 50, 50))], 1.0

    import app.vision.service as svc

    monkeypatch.setattr(svc, "Detector", FakeDetector)
    events = []
    seen_active = []
    orig = svc.CameraService._write_status

    def spy(self, active, **extra):
        seen_active.append(active)
        orig(self, active, **extra)

    monkeypatch.setattr(svc.CameraService, "_write_status", spy)
    rc = CameraService(str(video), detect_every=1).run(on_event=events.append)
    assert rc == 0
    assert seen_active[0] is True and seen_active[-1] is False
    assert json.loads(status_file().read_text())["camera_active"] is False
    assert events and events[0]["objects"] == {"person": 1}
    assert "snapshot" not in events[0]
    assert not (Path(jarvis_env) / "data" / "vision" / "snapshots").exists()


@pytest.mark.slow
def test_real_yolox_on_synthetic_image(jarvis_env):
    """Downloads yolox_nano (3.6 MB). A blank image must produce no detections."""
    from app.vision.detector import Detector

    try:
        det = Detector("yolox_nano")
    except Exception as exc:  # offline
        pytest.skip(f"model unavailable: {exc}")
    dets, ms = det.detect(np.full((480, 640, 3), 128, np.uint8))
    assert dets == [] and ms > 0
