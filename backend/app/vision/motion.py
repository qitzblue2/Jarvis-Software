"""Motion detection with zones. Produces compact events, never stores frames itself."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Zone:
    name: str
    points: list[tuple[float, float]]  # normalized 0..1 polygon

    def mask(self, w: int, h: int) -> np.ndarray:
        import cv2

        m = np.zeros((h, w), np.uint8)
        pts = np.array([[int(x * w), int(y * h)] for x, y in self.points], np.int32)
        cv2.fillPoly(m, [pts], 255)
        return m

    def contains(self, x: float, y: float, w: int, h: int) -> bool:
        import cv2

        pts = np.array([[px * w, py * h] for px, py in self.points], np.float32)
        return cv2.pointPolygonTest(pts, (float(x), float(y)), False) >= 0


FULL_FRAME = Zone("full_frame", [(0, 0), (1, 0), (1, 1), (0, 1)])


def parse_zone(spec: str) -> Zone:
    """'door:0.1,0.2;0.5,0.2;0.5,0.9;0.1,0.9'"""
    name, _, pts = spec.partition(":")
    points = [tuple(float(v) for v in p.split(",")) for p in pts.split(";") if p]
    if len(points) < 3 or not all(len(p) == 2 and 0 <= p[0] <= 1 and 0 <= p[1] <= 1 for p in points):
        raise ValueError("zone needs >=3 points 'x,y' between 0 and 1, separated by ';'")
    return Zone(name or "zone", points)  # type: ignore[arg-type]


class MotionDetector:
    def __init__(self, zones: list[Zone] | None = None, min_area_pct: float = 0.5) -> None:
        import cv2

        self.bg = cv2.createBackgroundSubtractorMOG2(history=300, varThreshold=32, detectShadows=False)
        self.zones = zones or [FULL_FRAME]
        self.min_area_pct = min_area_pct
        self._masks: dict[str, np.ndarray] = {}
        self.frames = 0

    def update(self, bgr: np.ndarray) -> list[tuple[str, float]]:
        """Returns [(zone, % of zone moving)] for zones with motion above the threshold."""
        import cv2

        self.frames += 1
        small = cv2.GaussianBlur(cv2.resize(bgr, (320, int(320 * bgr.shape[0] / bgr.shape[1]))), (5, 5), 0)
        fg = self.bg.apply(small)
        if self.frames < 15:  # learning the background
            return []
        fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        h, w = fg.shape
        out = []
        for z in self.zones:
            m = self._masks.get(z.name)
            if m is None or m.shape != fg.shape:
                m = self._masks[z.name] = z.mask(w, h)
            area = max(1, int((m > 0).sum()))
            pct = 100.0 * int(((fg > 0) & (m > 0)).sum()) / area
            if pct >= self.min_area_pct:
                out.append((z.name, round(pct, 2)))
        return out
