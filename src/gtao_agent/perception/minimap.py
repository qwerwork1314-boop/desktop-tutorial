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
    #: visible blob area in px; drops when the player arrow covers part of the blip,
    #: which also biases the centroid away from the arrow
    area: float = 0.0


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
    cx, cy, area = best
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
        area=area,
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


class MapFlow:
    """Radar scroll read from the heading-up radar, in radar half-sizes.

    Phase correlation of the radar area *ahead* of the player arrow against a keyframe:
    moving forward scrolls that area downwards.  Correlating against a keyframe (not the
    previous frame) keeps slow, sub-pixel motion from being lost frame by frame; the
    keyframe is renewed once the scroll exceeds ``rekey_frac`` of the patch or the
    correlation weakens.  While the radar rotates (turning) the response drops and the
    last good speed is held.  Units are radar-relative on purpose: GTA zooms the radar
    with vehicle speed, so a conversion to m/s would be a guess (UNVERIFIED either way).
    """

    def __init__(
        self,
        min_response: float = 0.4,
        smooth: float = 0.5,
        rekey_frac: float = 0.12,
        min_texture: float = 3.0,
    ) -> None:
        self.min_response = min_response
        #: grey-level standard deviation below which the radar is too featureless to
        #: track (open water, fog): no shift is reported rather than a false "not moving"
        self.min_texture = min_texture
        self.smooth = smooth
        self.rekey_frac = rekey_frac
        self.speed: float | None = None
        #: radar content shift since the previous frame, (right, down) in half-sizes;
        #: None when the correlation was weak (radar rotating, first frame).  Summing
        #: shifts dead-reckons a point that is hidden (e.g. a blip under the arrow).
        self.shift: tuple[float, float] | None = None
        self._key: np.ndarray | None = None
        self._key_offset = (0.0, 0.0)  # accumulated scroll (px) when the keyframe was taken
        self._offset = (0.0, 0.0)  # accumulated scroll (px) at the previous frame
        self._prev_t = 0.0
        self._win: np.ndarray | None = None

    def update(self, image: ImageBGR, layout: HudLayout, t: float) -> float | None:
        roi, _ = minimap_crop(image, layout)
        self.shift = None
        if roi.size == 0:
            return self.speed
        h, w = roi.shape[:2]
        py = round(layout.minimap_player[1] * h)
        area = roi[2 : max(8, py - 12), round(w * 0.2) : round(w * 0.8)]
        patch = cv2.cvtColor(area, cv2.COLOR_BGR2GRAY).astype(np.float32)
        # objective blips are not map texture: one pinned to the radar edge stays put
        # while the map scrolls and would read as "not moving"
        hsv = cv2.cvtColor(area, cv2.COLOR_BGR2HSV)
        blips = np.zeros(area.shape[:2], bool)
        for lo, hi in layout.blip_hsv:
            blips |= cv2.inRange(hsv, np.array(lo, np.uint8), np.array(hi, np.uint8)) > 0
        if blips.any():
            blips = cv2.dilate(blips.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0  # anti-aliased rim
            patch[blips] = float(np.median(patch[~blips])) if (~blips).any() else 0.0
        if self._win is None or self._win.shape != patch.shape:
            self._win = cv2.createHanningWindow((patch.shape[1], patch.shape[0]), cv2.CV_32F)
            self._key = None
        if float(patch.std()) < self.min_texture:
            self._key = None
            return self.speed
        if self._key is None or t <= self._prev_t:
            self._key, self._key_offset, self._prev_t = patch, self._offset, t
            return self.speed
        (dx, dy), response = cv2.phaseCorrelate(self._key, patch, self._win)
        if response < self.min_response:
            # rotating or a scene cut: no measurement this frame, start a new keyframe
            self._key, self._key_offset, self._prev_t = patch, self._offset, t
            return self.speed
        offset = (self._key_offset[0] + dx, self._key_offset[1] + dy)
        half = min(h, w) / 2
        sx, sy = offset[0] - self._offset[0], offset[1] - self._offset[1]
        self.shift = (sx / half, sy / half)
        v = sy / (t - self._prev_t) / half
        self.speed = v if self.speed is None else self.smooth * self.speed + (1 - self.smooth) * v
        self._offset, self._prev_t = offset, t
        if max(abs(dx) / patch.shape[1], abs(dy) / patch.shape[0]) > self.rekey_frac:
            self._key, self._key_offset = patch, offset
        return self.speed

    def reset(self) -> None:
        self.speed, self.shift, self._key = None, None, None
        self._offset = self._key_offset = (0.0, 0.0)


@dataclass(frozen=True)
class RouteTrace:
    """GPS route line traced outward from the player arrow.

    ``points`` are (right, forward) offsets in radar half-sizes, ordered along the
    route.  ``corners()`` turns them into (distance along the route, local turn angle).
    """

    points: tuple[tuple[float, float], ...]

    def corners(self, window: int = 2) -> list[tuple[float, float]]:
        pts = [(0.0, 0.0), *self.points]
        if len(pts) < 2 * window + 1:
            return []
        dist = [0.0]
        for a, b in zip(pts, pts[1:], strict=False):
            dist.append(dist[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))

        def heading(a: tuple[float, float], b: tuple[float, float]) -> float:
            return math.degrees(math.atan2(b[0] - a[0], b[1] - a[1]))

        out = []
        for i in range(window, len(pts) - window):
            turn = heading(pts[i], pts[i + window]) - heading(pts[i - window], pts[i])
            out.append((dist[i], (turn + 180.0) % 360.0 - 180.0))
        return out

    @property
    def length(self) -> float:
        pts = [(0.0, 0.0), *self.points]
        return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:], strict=False))


_R_GRID: dict[tuple[int, int, float, float], np.ndarray] = {}
_FAN = np.radians(np.linspace(-80.0, 80.0, 33))


def _route_mask(roi: ImageBGR, layout: HudLayout) -> np.ndarray:
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    mask: np.ndarray = np.zeros(roi.shape[:2], np.uint8)
    for lo, hi in layout.route_hsv:
        mask = cv2.bitwise_or(mask, cv2.inRange(hsv, np.array(lo, np.uint8), np.array(hi, np.uint8)))
    return mask


def trace_route(
    image: ImageBGR,
    layout: HudLayout,
    step: float = 0.08,
    start: float = 0.12,
    max_len: float = 2.2,
    min_pixels: int = 6,
) -> RouteTrace | None:
    """Follow the GPS route line outward from the player arrow.

    The first point is the route blob just outside the arrow; after that the tracer
    marches ``step`` half-sizes at a time, choosing among the line pixels in a +-80
    degree fan the direction closest to straight ahead.  Marching (rather than
    sampling rings) follows hairpins that turn back toward the player.  It stops where
    the line ends or leaves the radar.
    """
    roi, _ = minimap_crop(image, layout)
    if roi.size == 0:
        return None
    h, w = roi.shape[:2]
    mask = cv2.dilate(_route_mask(roi, layout), np.ones((3, 3), np.uint8)) > 0
    px, py = layout.minimap_player[0] * w, layout.minimap_player[1] * h
    half = min(h, w) / 2
    key = (h, w, px, py)
    r = _R_GRID.get(key)
    if r is None:
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        r = np.hypot(xx - px, yy - py) / half
        _R_GRID[key] = r
    ring = ((r >= start) & (r < start + step) & mask).astype(np.uint8)
    n, _, stats, cents = cv2.connectedComponentsWithStats(ring)
    comps = [i for i in range(1, n) if stats[i, cv2.CC_STAT_AREA] >= min_pixels]
    if not comps:
        return None
    # several blobs just outside the arrow (route ahead and behind): take the biggest
    first = max(comps, key=lambda i: int(stats[i, cv2.CC_STAT_AREA]))
    x, y = float(cents[first][0]), float(cents[first][1])
    direction = math.atan2(x - px, py - y)  # clockwise from up
    pts = [((x - px) / half, (py - y) / half)]
    radius = step * half
    travelled = start
    misses = 0
    while travelled < max_len:
        angles = direction + _FAN
        qx = x + radius * np.sin(angles)
        qy = y - radius * np.cos(angles)
        mx = x + 0.5 * radius * np.sin(angles)
        my = y - 0.5 * radius * np.cos(angles)
        inside = (
            (qx >= 0)
            & (qx < w - 1)
            & (qy >= 0)
            & (qy < h - 1)
            & (mx >= 0)
            & (mx < w - 1)
            & (my >= 0)
            & (my < h - 1)
        )
        if not inside.any():
            break
        hit = np.zeros(len(angles), bool)
        ix, iy = qx[inside].astype(int), qy[inside].astype(int)
        jx, jy = mx[inside].astype(int), my[inside].astype(int)
        hit[inside] = mask[iy, ix] & mask[jy, jx]
        if not hit.any():
            misses += 1
            if misses > 1:
                break
            x, y = x + radius * math.sin(direction), y - radius * math.cos(direction)  # bridge a gap
            travelled += step
            continue
        misses = 0
        # contiguous runs of hits; follow the one closest to straight ahead
        idx = np.flatnonzero(hit)
        runs = np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1)
        best = min(runs, key=lambda run: abs(float(_FAN[run].mean())))
        direction += float(_FAN[best].mean())
        x, y = x + radius * math.sin(direction), y - radius * math.cos(direction)
        travelled += step
        pts.append(((x - px) / half, (py - y) / half))
    return RouteTrace(tuple(pts))
