"""Object detection with YOLOX (Apache-2.0, Megvii) running on ONNX Runtime.

Detects object CLASSES (person, dog, car, ...). It cannot and does not identify who a person is:
there is no face recognition, no biometric matching and no tracking of individuals.
"""

from __future__ import annotations

import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.core import paths

MODELS = {
    # name: (input size, url) - official YOLOX release assets, Apache-2.0
    "yolox_nano": (416, "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_nano.onnx"),
    "yolox_tiny": (416, "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_tiny.onnx"),
    "yolox_s": (640, "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx"),
}

COCO = ("person bicycle car motorcycle airplane bus train truck boat traffic_light fire_hydrant stop_sign "
        "parking_meter bench bird cat dog horse sheep cow elephant bear zebra giraffe backpack umbrella handbag "
        "tie suitcase frisbee skis snowboard sports_ball kite baseball_bat baseball_glove skateboard surfboard "
        "tennis_racket bottle wine_glass cup fork knife spoon bowl banana apple sandwich orange broccoli carrot "
        "hot_dog pizza donut cake chair couch potted_plant bed dining_table toilet tv laptop mouse remote keyboard "
        "cell_phone microwave oven toaster sink refrigerator book clock vase scissors teddy_bear hair_drier "
        "toothbrush").split()


def model_path(name: str) -> Path:
    return paths.ensure(paths.data_dir() / "models" / "yolox") / f"{name}.onnx"


def download(name: str = "yolox_nano") -> Path:
    if name not in MODELS:
        raise ValueError(f"unknown model; choose {', '.join(MODELS)}")
    dest = model_path(name)
    if not dest.exists():
        tmp = dest.with_suffix(".part")
        url = MODELS[name][1]  # fixed https URL from the table above
        req = urllib.request.Request(url, headers={"User-Agent": "jarvis-vision"})  # noqa: S310
        with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as fh:  # noqa: S310
            while chunk := r.read(1 << 16):
                fh.write(chunk)
        tmp.replace(dest)
    return dest


@dataclass
class Detection:
    label: str
    score: float
    box: tuple[int, int, int, int]  # x1, y1, x2, y2 in pixels

    @property
    def center(self) -> tuple[float, float]:
        return ((self.box[0] + self.box[2]) / 2, (self.box[1] + self.box[3]) / 2)


def _letterbox(img: np.ndarray, size: int) -> tuple[np.ndarray, float]:
    import cv2

    h, w = img.shape[:2]
    r = min(size / h, size / w)
    resized = cv2.resize(img, (int(w * r), int(h * r)), interpolation=cv2.INTER_LINEAR)
    padded = np.full((size, size, 3), 114, dtype=np.uint8)
    padded[: resized.shape[0], : resized.shape[1]] = resized
    return padded, r


def _decode(out: np.ndarray, size: int) -> np.ndarray:
    grids, strides = [], []
    for stride in (8, 16, 32):
        n = size // stride
        xv, yv = np.meshgrid(np.arange(n), np.arange(n))
        grids.append(np.stack((xv, yv), 2).reshape(-1, 2))
        strides.append(np.full((n * n, 1), stride))
    g, s = np.concatenate(grids), np.concatenate(strides)
    out = out.copy()
    out[:, :2] = (out[:, :2] + g) * s
    out[:, 2:4] = np.exp(out[:, 2:4]) * s
    return out


class Detector:
    def __init__(self, model: str = "yolox_nano", use_gpu: bool = True) -> None:
        import onnxruntime as ort

        path = model_path(model)
        if not path.exists():
            path = download(model)
        self.size = MODELS[model][0]
        providers = ["CPUExecutionProvider"]
        if use_gpu and "CUDAExecutionProvider" in ort.get_available_providers():
            providers.insert(0, "CUDAExecutionProvider")
        self.session = ort.InferenceSession(str(path), providers=providers)
        self.input = self.session.get_inputs()[0].name
        self.provider = self.session.get_providers()[0]

    def detect(self, bgr: np.ndarray, min_score: float = 0.4, classes: set[str] | None = None,
               nms: float = 0.45) -> tuple[list[Detection], float]:
        import cv2

        t0 = time.perf_counter()
        img, ratio = _letterbox(bgr, self.size)
        blob = img.transpose(2, 0, 1)[None].astype(np.float32)  # YOLOX >=0.1.1rc0: BGR 0-255, no normalization
        raw = self.session.run(None, {self.input: blob})[0][0]
        pred = _decode(raw, self.size)
        scores_all = pred[:, 4:5] * pred[:, 5:]
        cls = scores_all.argmax(1)
        score = scores_all[np.arange(len(cls)), cls]
        keep = score >= min_score
        boxes, cls, score = pred[keep, :4], cls[keep], score[keep]
        xyxy = np.empty_like(boxes)
        xyxy[:, 0] = boxes[:, 0] - boxes[:, 2] / 2
        xyxy[:, 1] = boxes[:, 1] - boxes[:, 3] / 2
        xyxy[:, 2] = boxes[:, 0] + boxes[:, 2] / 2
        xyxy[:, 3] = boxes[:, 1] + boxes[:, 3] / 2
        xyxy /= ratio
        dets: list[Detection] = []
        if len(score):
            idx = cv2.dnn.NMSBoxesBatched(
                [[float(a), float(b), float(c - a), float(d - b)] for a, b, c, d in xyxy],
                score.astype(float).tolist(), cls.astype(int).tolist(), min_score, nms)
            h, w = bgr.shape[:2]
            for i in np.array(idx).flatten():
                label = COCO[int(cls[i])]
                if classes and label not in classes:
                    continue
                x1, y1, x2, y2 = xyxy[i]
                dets.append(Detection(label, round(float(score[i]), 3),
                                      (max(0, int(x1)), max(0, int(y1)), min(w - 1, int(x2)), min(h - 1, int(y2)))))
        return dets, round((time.perf_counter() - t0) * 1000, 1)
