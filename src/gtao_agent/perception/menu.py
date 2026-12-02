"""List-menu parser for GTA's Interaction Menu and pause-menu lists.

Structure assumed (UNVERIFIED against real captures, calibrate via HudLayout):
a title bar, then fixed-height rows; unselected rows are dark translucent, the
selected row is drawn on a near-white background.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

import cv2
import numpy as np

from gtao_agent.capture.base import ImageBGR
from gtao_agent.perception.layout import MenuLayout, PixelRect
from gtao_agent.perception.ocr import OcrBackend, crop, read_regions


@dataclass(frozen=True)
class MenuRow:
    rect: PixelRect
    selected: bool
    text: str = ""


@dataclass(frozen=True)
class MenuObservation:
    open: bool
    title: str = ""
    rows: tuple[MenuRow, ...] = ()
    selected: int | None = None  # index within the visible rows
    counter: tuple[int, int] | None = None  # ("selected absolute" 1-based, total) from "3/12"
    text_read: bool = False

    @property
    def items(self) -> list[str]:
        return [r.text for r in self.rows]


def _title_rect(layout: MenuLayout, width: int, height: int) -> PixelRect:
    return PixelRect(
        round(layout.x * width),
        round(layout.title_y * height),
        round(layout.width * width),
        round(layout.title_h * height),
    )


def _row_rects(layout: MenuLayout, width: int, height: int) -> list[PixelRect]:
    x = round(layout.x * width)
    w = round(layout.width * width)
    rh = layout.row_h * height
    top = layout.rows_top * height
    return [PixelRect(x, round(top + i * rh), w, max(1, round(rh) - 1)) for i in range(layout.max_rows)]


def detect_menu_rows(image: ImageBGR, layout: MenuLayout) -> tuple[list[PixelRect], int | None]:
    """Return the contiguous run of menu rows from the top and the selected index."""
    h, w = image.shape[:2]
    title = crop(image, _title_rect(layout, w, h))
    if title.size == 0 or float(np.median(title.max(axis=2))) > layout.row_max_v:
        return [], None  # every list menu has a dark title bar above its rows
    rects = _row_rects(layout, w, h)
    rows: list[PixelRect] = []
    selected: int | None = None
    for i, r in enumerate(rects):
        roi = crop(image, r)
        if roi.size == 0:
            break
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        v = hsv[:, :, 2]
        median_v = float(np.median(v))
        if median_v >= layout.selected_min_v:
            if float(np.median(hsv[:, :, 1])) > 60:
                break  # highlight is white/grey, not a saturated colour
            if selected is not None:
                break  # two "selected" rows => not a menu
            selected = i
            rows.append(r)
        elif median_v <= layout.row_max_v:
            # dark row must still look uniform-ish (translucent black, text only on a minority)
            if float((v > 160).mean()) > 0.45:
                break
            rows.append(r)
        else:
            break
    if selected is None:
        return [], None
    return rows, selected


_COUNTER = re.compile(r"(\d{1,3})\s*/\s*(\d{1,3})\s*$")


def split_title(raw: str) -> tuple[str, tuple[int, int] | None]:
    """'Interaction Menu 3/12' -> ('Interaction Menu', (3, 12))."""
    m = _COUNTER.search(raw)
    if not m:
        return raw.strip(), None
    a, b = int(m.group(1)), int(m.group(2))
    counter = (a, b) if 1 <= a <= b else None
    return raw[: m.start()].strip(), counter


def parse_menu(
    image: ImageBGR, layout: MenuLayout, ocr: OcrBackend | None, read_rows: bool = True
) -> MenuObservation:
    """Detect the menu; OCR the title always (if OCR given) and rows when ``read_rows``."""
    rects, selected = detect_menu_rows(image, layout)
    if not rects or selected is None:
        return MenuObservation(open=False)
    h, w = image.shape[:2]
    texts = [""] * len(rects)
    title, counter = "", None
    if ocr is not None:
        regions = [_title_rect(layout, w, h), *(rects if read_rows else [])]
        results = read_regions(ocr, image, regions)
        title, counter = split_title(results[0].text)
        if read_rows:
            texts = [r.text.strip() for r in results[1:]]
    rows = tuple(MenuRow(r, i == selected, t) for i, (r, t) in enumerate(zip(rects, texts, strict=True)))
    return MenuObservation(True, title, rows, selected, counter, text_read=ocr is not None and read_rows)


_NORM = re.compile(r"[^a-z0-9]+")


def normalize_label(s: str) -> str:
    return _NORM.sub(" ", s.lower()).strip()


_TRAILING_NUMS = re.compile(r"(?:\s+\d+)+$")


def fuzzy_index(items: list[str], target: str, cutoff: float = 0.72) -> int | None:
    """Index of the item that best matches ``target`` (OCR-noise tolerant).

    Trailing quantities such as "12/30" are ignored, and a row is also compared on its
    leading characters so right-aligned extras do not sink the score.
    """
    t = normalize_label(target)
    best_i, best = None, cutoff
    for i, it in enumerate(items):
        n = normalize_label(it)
        if not n or not t:
            continue
        core = _TRAILING_NUMS.sub("", n)
        candidates = {n, core, n[: len(t)]}
        score = max(difflib.SequenceMatcher(None, c, t).ratio() for c in candidates if c)
        if score > best:
            best_i, best = i, score
    return best_i
