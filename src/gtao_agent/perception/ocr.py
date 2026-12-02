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


def read_regions(ocr: OcrBackend, image: ImageBGR, rects: list[PixelRect]) -> list[OcrResult]:
    """Read several regions, in one batched call when the backend supports it."""
    batch = getattr(ocr, "read_regions", None)
    if callable(batch):
        out: list[OcrResult] = batch(image, rects)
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


class TesseractOcr:
    name = "tesseract"
    verification = Verification.SYNTHETIC_VERIFIED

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
    def read_regions(self, image: ImageBGR, rects: list[PixelRect]) -> list[OcrResult]:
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
            p = prepare_for_ocr(roi)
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
