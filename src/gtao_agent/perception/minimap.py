"""Minimap analysis for navigation: objective blip, altimeter, map motion.

Assumes a heading-up minimap with the player arrow at ``layout.minimap_player``
(GTA's default radar).  All outputs are relative to the player's facing direction:
bearing 0 = straight ahead, positive = to the right (degrees).
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

import cv2
import numpy as np

from gtao_agent.capture.base import ImageBGR
from gtao_agent.perception.layout import HudLayout, PixelRect
from gtao_agent.perception.ocr import crop


def minimap_crop(image: ImageBGR, layout: HudLayout) -> tuple[ImageBGR, PixelRect]:
    h, w = image.shape[:2]
    rect = layout.minimap.to_px(w, h)
    return crop(image, rect), rect


@dataclass(frozen=True)
class Blip:
    bearing_deg: float  # relative to facing, +right
    distance_norm: float  # distance from player arrow / minimap half-size
    clamped: bool  # True when pinned to the minimap edge (target out of range)
    px: tuple[int, int]  # position in frame pixels


def find_objective_blip(image: ImageBGR, layout: HudLayout, min_area: int = 12) -> Blip | None:
    """Locate the most blip-like (compact, round) objective-coloured blob."""
    roi, rect = minimap_crop(image, layout)
    if roi.size == 0:
        return None
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    mask: np.ndarray = np.zeros(roi.shape[:2], np.uint8)
    for lo, hi in layout.blip_hsv:
        mask = cv2.bitwise_or(mask, cv2.inRange(hsv, np.array(lo, np.uint8), np.array(hi, np.uint8)))
    # remove thin route lines (~2% of radar height); blips (even partly covered at the
    # radar edge) survive this opening
    k = max(3, round(min(roi.shape[:2]) * 0.03)) | 1
    opened = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    contours, _ = cv2.findContours(opened, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best: tuple[float, float, float] | None = None
    for c in contours:
        area = cv2.contourArea(c)
        if area < min_area:
            continue
        per = cv2.arcLength(c, True)
        circularity = 4 * math.pi * area / (per * per) if per > 0 else 0
        if circularity < 0.5:
            continue
        m = cv2.moments(c)
        cx, cy = m["m10"] / m["m00"], m["m01"] / m["m00"]
        if best is None or area > best[2]:
            best = (cx, cy, area)
    if best is None:
        return None
    cx, cy, _ = best
    px = layout.minimap_player[0] * roi.shape[1]
    py = layout.minimap_player[1] * roi.shape[0]
    dx, dy = cx - px, cy - py
    half = min(roi.shape[:2]) / 2
    margin = 0.06 * min(roi.shape[:2])
    clamped = cx < margin or cy < margin or cx > roi.shape[1] - margin or cy > roi.shape[0] - margin
    return Blip(
        bearing_deg=(math.degrees(math.atan2(dx, -dy)) + 180) % 360 - 180,
        distance_norm=math.hypot(dx, dy) / half,
        clamped=clamped,
        px=(rect.x + round(cx), rect.y + round(cy)),
    )


def read_altimeter(image: ImageBGR, layout: HudLayout, min_v: int = 215) -> float | None:
    """Aircraft altimeter marker position: 0 = bottom (ground) .. 1 = top.  None if absent."""
    roi, rect = minimap_crop(image, layout)
    if roi.size == 0:
        return None
    a = layout.altimeter.to_px(rect.w, rect.h)
    bar = roi[a.y : a.y2, a.x : a.x2]
    if bar.size == 0:
        return None
    hsv = cv2.cvtColor(bar, cv2.COLOR_BGR2HSV)
    marker = (hsv[:, :, 2] >= min_v) & (hsv[:, :, 1] <= 50)
    rows = marker.mean(axis=1)
    if rows.max() < 0.5:
        return None
    ys = np.nonzero(rows >= 0.5)[0]
    y = float(ys.mean())
    return float(1.0 - y / max(1, bar.shape[0] - 1))


class MapMotion:
    """Mean absolute difference between the current minimap and one ``lag_frames`` ago.

    The heading-up radar scrolls/rotates whenever the player moves or turns, so a
    near-zero value while throttling means the vehicle is not moving (stuck).
    Comparing against an older frame (not the previous one) makes slow motion visible.
    """

    def __init__(self, size: tuple[int, int] = (128, 96), lag_frames: int = 6) -> None:
        self._size = size
        self._hist: deque[np.ndarray] = deque(maxlen=lag_frames + 1)

    def update(self, image: ImageBGR, layout: HudLayout) -> float | None:
        roi, _ = minimap_crop(image, layout)
        if roi.size == 0:
            return None
        g = cv2.resize(
            cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY), self._size, interpolation=cv2.INTER_AREA
        ).astype(np.float32)
        self._hist.append(g)
        if len(self._hist) < (self._hist.maxlen or 1):
            return None
        return float(np.mean(np.abs(g - self._hist[0])))

    def reset(self) -> None:
        self._hist.clear()
