"""OCR backends behind one interface.

``read_region`` takes the full frame and a pixel rectangle so that alternative
backends (GPU OCR, VLM fallback, simulator oracle) can share the same call sites.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
from collections import OrderedDict
from dataclasses import dataclass
from typing import Protocol

import cv2
import numpy as np

from gtao_agent.capture.base import ImageBGR
from gtao_agent.perception.layout import PixelRect
from gtao_agent.status import Verification

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class OcrResult:
    text: str
    confidence: float  # 0..1, -1 when backend cannot estimate


class OcrBackend(Protocol):
    name: str

    def read_region(self, image: ImageBGR, rect: PixelRect) -> OcrResult: ...


def read_regions(
    ocr: OcrBackend, image: ImageBGR, rects: list[PixelRect], *, overlay: bool = False
) -> list[OcrResult]:
    """Read several regions, in one batched call when the backend supports it.

    ``overlay=True`` marks HUD text drawn over the 3-D scene (objective line, centre
    shards, help boxes) rather than text on a menu's flat background; backends that
    support it (``supports_overlay``) binarise it differently and skip regions without
    glyph evidence instead of reading scene texture as letters.
    """
    batch = getattr(ocr, "read_regions", None)
    if callable(batch):
        if overlay and getattr(ocr, "supports_overlay", False):
            out: list[OcrResult] = batch(image, rects, overlay=True)
        else:
            out = batch(image, rects)
        return out
    return [ocr.read_region(image, r) for r in rects]


class NullOcr:
    """No OCR available: always empty.  Macros that need text fail loudly."""

    name = "null"
    verification = Verification.STUB

    def read_region(self, image: ImageBGR, rect: PixelRect) -> OcrResult:
        return OcrResult("", 0.0)


def crop(image: ImageBGR, rect: PixelRect) -> ImageBGR:
    h, w = image.shape[:2]
    x1, y1 = max(0, rect.x), max(0, rect.y)
    x2, y2 = min(w, rect.x2), min(h, rect.y2)
    out: ImageBGR = image[y1:y2, x1:x2]
    return out


def prepare_for_ocr(img: ImageBGR, scale: float = 2.0) -> np.ndarray:
    """Grayscale, upscale, binarise and force dark-text-on-light (Tesseract's preference)."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    if scale != 1.0:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if float(np.mean(bw)) < 127:  # mostly dark => light text on dark background
        bw = cv2.bitwise_not(bw)
    return cv2.copyMakeBorder(bw, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)


def prepare_overlay_text(
    img: ImageBGR, target_h: int = 64, min_text_frac: float = 0.004
) -> np.ndarray | None:
    """Binarise HUD text drawn over the game scene; None if the region holds no glyphs.

    GTA draws on-scene text bright (white objectives, gold/red shards) with a dark
    outline or drop shadow.  Bright connected components that mostly touch dark pixels
    are kept; smooth bright areas of the scene (sky, lamps, bright walls) are not.  An
    empty result means "no text here", so OCR is not run and cannot hallucinate letters
    from texture.  The crop is rescaled so the line is ``target_h`` pixels tall.
    """
    h, w = img.shape[:2]
    if h < 4 or w < 4:
        return None
    v = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)[:, :, 2]
    bright = (v >= 170).astype(np.uint8)
    dark = (v <= 90).astype(np.uint8)
    k = max(3, (h // 10) | 1)
    near_dark = cv2.dilate(dark, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(bright, connectivity=8)
    if n <= 1:
        return None
    lab = np.asarray(labels, np.int64).ravel()
    touch = np.bincount(lab, weights=near_dark.ravel().astype(np.float64), minlength=n)
    area = np.asarray(stats[:, cv2.CC_STAT_AREA], np.float64)
    keep = (area >= 4) & (touch >= 0.3 * np.maximum(area, 1))
    big = (stats[:, cv2.CC_STAT_HEIGHT] >= 0.95 * h) & (stats[:, cv2.CC_STAT_WIDTH] >= 0.5 * w)
    keep &= ~big  # a bright slab spanning the region is scene, not a glyph
    keep[0] = False
    mask = keep[labels]
    if float(mask.mean()) < min_text_frac:
        return None
    out: np.ndarray = np.where(mask, 0, 255).astype(np.uint8)
    scale = max(0.5, min(3.0, target_h / h))
    if scale != 1.0:
        interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
        resized = cv2.resize(out, None, fx=scale, fy=scale, interpolation=interp)
        _, binary = cv2.threshold(resized, 127, 255, cv2.THRESH_BINARY)
        out = np.asarray(binary, np.uint8)
    bordered: np.ndarray = cv2.copyMakeBorder(out, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
    return bordered


class TesseractOcr:
    name = "tesseract"
    verification = Verification.SYNTHETIC_VERIFIED
    supports_overlay = True

    def __init__(self, psm: int = 7, lang: str = "eng") -> None:
        import pytesseract

        if shutil.which("tesseract") is None and not getattr(pytesseract.pytesseract, "tesseract_cmd", ""):
            raise RuntimeError("tesseract binary not found on PATH")
        self._tess = pytesseract
        self._config = f"--psm {psm} --oem 1"
        self._lang = lang
        self._cache: OrderedDict[bytes, OcrResult] = OrderedDict()
        self._cache_size = 512

    @staticmethod
    def available() -> bool:
        try:
            import pytesseract  # noqa: F401
        except ImportError:
            return False
        return shutil.which("tesseract") is not None

    # -- single region -------------------------------------------------------------
    def read_region(self, image: ImageBGR, rect: PixelRect) -> OcrResult:
        return self.read_regions(image, [rect])[0]

    # -- batched ---------------------------------------------------------------------
    def read_regions(self, image: ImageBGR, rects: list[PixelRect], overlay: bool = False) -> list[OcrResult]:
        """OCR many single-line regions with ONE Tesseract call.

        Each region is binarised, then all are stacked into one tall canvas with blank
        gutters; words are assigned back to regions by their vertical position.  This
        removes the per-call process start-up cost that dominates Tesseract latency.
        Results are cached by the binarised pixels, so unchanged rows (e.g. while only
        the highlight moves) cost nothing.
        """
        results: list[OcrResult | None] = [None] * len(rects)
        prepared: list[tuple[int, np.ndarray, bytes]] = []
        for i, r in enumerate(rects):
            roi = crop(image, r)
            if roi.size == 0:
                results[i] = OcrResult("", 0.0)
                continue
            prep = prepare_overlay_text(roi) if overlay else prepare_for_ocr(roi)
            if prep is None:  # no glyph evidence: nothing to read
                results[i] = OcrResult("", 0.0)
                continue
            p = prep
            key = hashlib.blake2b(p.tobytes(), digest_size=16).digest() + bytes(str(p.shape), "ascii")
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                results[i] = hit
            else:
                prepared.append((i, p, key))
        if prepared:
            for (i, _, key), res in zip(
                prepared, self._run_stacked([p for _, p, _ in prepared]), strict=True
            ):
                results[i] = res
                self._cache[key] = res
                if len(self._cache) > self._cache_size:
                    self._cache.popitem(last=False)
        return [r if r is not None else OcrResult("", 0.0) for r in results]

    def _run_stacked(self, images: list[np.ndarray]) -> list[OcrResult]:
        gutter = 24
        width = max(img.shape[1] for img in images)
        spans: list[tuple[int, int]] = []
        rows: list[np.ndarray] = []
        y = 0
        for img in images:
            pad = np.full((img.shape[0], width - img.shape[1]), 255, np.uint8)
            rows.append(np.hstack([img, pad]))
            spans.append((y, y + img.shape[0]))
            rows.append(np.full((gutter, width), 255, np.uint8))
            y += img.shape[0] + gutter
        canvas = np.vstack(rows)
        config = self._config if len(images) == 1 else "--psm 6 --oem 1"
        data = self._tess.image_to_data(
            canvas, lang=self._lang, config=config, output_type=self._tess.Output.DICT
        )
        words: list[list[tuple[int, str, float]]] = [[] for _ in images]
        for txt, conf, top, h, left in zip(
            data["text"], data["conf"], data["top"], data["height"], data["left"], strict=False
        ):
            txt = str(txt).strip()
            c = float(conf)
            if not txt or c < 0:
                continue
            cy = int(top) + int(h) // 2
            for k, (y0, y1) in enumerate(spans):
                if y0 <= cy < y1:
                    words[k].append((int(left), txt, c / 100.0))  # regions are single lines
                    break
        out = []
        for ws in words:
            ws.sort()
            out.append(
                OcrResult(" ".join(w[1] for w in ws), float(np.mean([w[2] for w in ws])) if ws else 0.0)
            )
        return out


def make_default_ocr() -> OcrBackend:
    if TesseractOcr.available():
        try:
            return TesseractOcr()
        except Exception as e:  # pragma: no cover - environment specific
            log.warning("tesseract unavailable: %s", e)
    log.warning("no OCR backend available; text-dependent macros will fail")
    return NullOcr()
