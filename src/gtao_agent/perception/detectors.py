"""Cheap per-frame HUD detectors (target: well under 5 ms each at 1080p on CPU).

All functions are pure: ``(image, layout) -> observation``.  They return ``None`` /
``visible=False`` rather than guessing when the HUD element is not present.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from gtao_agent.capture.base import ImageBGR
from gtao_agent.perception.layout import BarSpec, HudLayout, NRect, PixelRect
from gtao_agent.perception.ocr import crop


@dataclass(frozen=True)
class BarReading:
    fill: float  # 0..1
    confidence: float  # fraction of bar columns that matched a reference colour


def _column_colors(roi: ImageBGR) -> np.ndarray:
    # median over the central rows of the bar to ignore anti-aliased edges
    h = roi.shape[0]
    core = roi[max(0, h // 4) : max(1, h - h // 4) or 1]
    return np.median(core.astype(np.float32), axis=0)  # (W, 3)


def _min_dist(cols: np.ndarray, refs: list[tuple[int, int, int]]) -> np.ndarray:
    r = np.asarray(refs, dtype=np.float32)  # (R, 3)
    d = np.linalg.norm(cols[:, None, :] - r[None, :, :], axis=2)  # (W, R)
    out: np.ndarray = d.min(axis=1)
    return out


def read_bar(image: ImageBGR, spec: BarSpec) -> BarReading | None:
    h, w = image.shape[:2]
    roi = crop(image, spec.rect.to_px(w, h))
    if roi.size == 0 or roi.shape[1] < 4:
        return None
    cols = _column_colors(roi)
    d_fill = _min_dist(cols, spec.filled_bgr)
    d_empty = _min_dist(cols, spec.empty_bgr)
    is_fill = (d_fill <= spec.tolerance) & (d_fill <= d_empty)
    is_empty = (d_empty <= spec.tolerance) & ~is_fill
    matched = is_fill | is_empty
    coverage = float(matched.mean())
    if coverage < 0.6:
        return None  # bar not visible (menu / cutscene / loading)
    # bars fill from the left: fill boundary = position that best separates fill|empty
    n = len(is_fill)
    best_k, best_score = 0, -1
    fill_cum = np.concatenate([[0], np.cumsum(is_fill)])
    empty_cum = np.concatenate([[0], np.cumsum(is_empty)])
    for k in range(n + 1):
        score = fill_cum[k] + (empty_cum[n] - empty_cum[k])
        if score > best_score:
            best_k, best_score = k, int(score)
    if best_k == 0 and not _tinted_like(cols, spec.empty_bgr):
        # an all-"empty" reading on a neutral grey patch is a dark screen (menu, error,
        # night sky), not an empty bar: the bar's empty colour is tinted
        return None
    return BarReading(fill=best_k / n, confidence=coverage)


def _tinted_like(cols: np.ndarray, refs: list[tuple[int, int, int]], min_chroma: float = 12.0) -> bool:
    """True if the strip's average colour has (roughly) the hue cast of a reference."""
    mean = cols.reshape(-1, 3).mean(axis=0)
    chroma = float(mean.max() - mean.min())
    if chroma < min_chroma:
        return False
    for ref in refs:
        r = np.asarray(ref, np.float32)
        if float(r.max() - r.min()) >= min_chroma and int(np.argmax(r)) == int(np.argmax(mean)):
            return True
    return False


def count_wanted_stars(image: ImageBGR, layout: HudLayout, min_lit_frac: float = 0.12) -> int:
    h, w = image.shape[:2]
    rect = layout.wanted.to_px(w, h)
    roi = crop(image, rect)
    if roi.size == 0:
        return 0
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    bright = (hsv[:, :, 2] >= 200) & (hsv[:, :, 1] <= 70)
    slots = np.array_split(bright, layout.wanted_slots, axis=1)
    return sum(1 for s in slots if s.size and float(s.mean()) >= min_lit_frac)


@dataclass(frozen=True)
class SpinnerReading:
    visible: bool
    center: tuple[int, int] | None = None
    radius: int = 0


def detect_spinner(image: ImageBGR, layout: HudLayout) -> SpinnerReading:
    """Find the ring-shaped busy indicator in the bottom-right corner."""
    h, w = image.shape[:2]
    rect = layout.spinner.to_px(w, h)
    roi = crop(image, rect)
    if roi.size == 0:
        return SpinnerReading(False)
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    _, mask = cv2.threshold(gray, 200, 255, cv2.THRESH_BINARY)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    rh = roi.shape[0]
    for c in contours:
        x, y, cw, ch = cv2.boundingRect(c)
        if not (0.35 * rh <= ch <= 0.95 * rh):
            continue
        if not (0.75 <= cw / max(ch, 1) <= 1.33):
            continue
        sub = mask[y : y + ch, x : x + cw] > 0
        fill = float(sub.mean())
        cy, cx = ch / 2, cw / 2
        r_in = 0.3 * min(cw, ch)
        yy, xx = np.ogrid[:ch, :cw]
        inner = (yy - cy) ** 2 + (xx - cx) ** 2 < r_in**2
        inner_fill = float(sub[inner].mean()) if inner.any() else 1.0
        if 0.15 <= fill <= 0.7 and inner_fill < 0.1:  # ring/arc: hollow centre
            return SpinnerReading(True, (rect.x + x + cw // 2, rect.y + y + ch // 2), max(cw, ch) // 2)
    return SpinnerReading(False)


def gps_heading(
    image: ImageBGR,
    layout: HudLayout,
    min_pixels: int = 25,
    ring: tuple[float, float] = (0.06, 0.30),
    near_weighted: bool = True,
) -> float | None:
    """Direction of the GPS route leaving the player arrow, degrees clockwise from up."""
    h, w = image.shape[:2]
    rect = layout.minimap.to_px(w, h)
    roi = crop(image, rect)
    if roi.size == 0:
        return None
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    mask = np.zeros(roi.shape[:2], dtype=bool)
    for lo, hi in layout.route_hsv:
        mask |= cv2.inRange(hsv, np.array(lo, np.uint8), np.array(hi, np.uint8)) > 0
    px, py = layout.minimap_player[0] * roi.shape[1], layout.minimap_player[1] * roi.shape[0]
    size = min(roi.shape[:2])
    yy, xx = np.nonzero(mask)
    if len(xx) == 0:
        return None
    dx, dy = xx - px, yy - py
    r = np.hypot(dx, dy)
    sel = (r > ring[0] * size) & (r < ring[1] * size)
    if int(sel.sum()) < min_pixels:
        return None
    # nearer pixels describe the immediate turn best; the far ring is used for look-ahead
    wts = 1.0 / (r[sel] + 1.0) if near_weighted else np.ones(int(sel.sum()))
    vx = float(np.sum(dx[sel] * wts))
    vy = float(np.sum(dy[sel] * wts))
    return math.degrees(math.atan2(vx, -vy)) % 360.0


@dataclass(frozen=True)
class ScreenClass:
    black_fraction: float
    is_black: bool  # loading / transition / alert background


def classify_screen(image: ImageBGR, black_v: int = 22, black_frac: float = 0.85) -> ScreenClass:
    small = cv2.resize(image, (160, 90), interpolation=cv2.INTER_AREA)
    v = small.max(axis=2)
    frac = float((v <= black_v).mean())
    return ScreenClass(frac, frac >= black_frac)


def region_px(image: ImageBGR, r: NRect) -> PixelRect:
    h, w = image.shape[:2]
    return r.to_px(w, h)


def selected_tab_rect(image: ImageBGR, layout: HudLayout, min_v: int = 200) -> PixelRect | None:
    """Locate the highlighted (white) tab in the pause-menu tab bar."""
    h, w = image.shape[:2]
    tr = layout.pause_tabs.to_px(w, h)
    roi = crop(image, tr)
    if roi.size == 0:
        return None
    v = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)[:, :, 2]
    bright_cols = np.median(v, axis=0) >= min_v
    best: tuple[int, int] | None = None
    start: int | None = None
    for i, b in enumerate([*bright_cols.tolist(), False]):
        if b and start is None:
            start = i
        elif not b and start is not None:
            if best is None or (i - start) > (best[1] - best[0]):
                best = (start, i)
            start = None
    if best is None or best[1] - best[0] < 0.03 * tr.w:
        return None
    return PixelRect(tr.x + best[0], tr.y, best[1] - best[0], tr.h)
