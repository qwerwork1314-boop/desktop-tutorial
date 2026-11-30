"""OCR backends behind one interface.

``read_region`` takes the full frame and a pixel rectangle so that alternative
backends (GPU OCR, VLM fallback, simulator oracle) can share the same call sites.
"""

from __future__ import annotations

import logging
import shutil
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

    @staticmethod
    def available() -> bool:
        try:
            import pytesseract  # noqa: F401
        except ImportError:
            return False
        return shutil.which("tesseract") is not None

    def read_region(self, image: ImageBGR, rect: PixelRect) -> OcrResult:
        roi = crop(image, rect)
        if roi.size == 0:
            return OcrResult("", 0.0)
        prepared = prepare_for_ocr(roi)
        data = self._tess.image_to_data(
            prepared, lang=self._lang, config=self._config, output_type=self._tess.Output.DICT
        )
        words: list[str] = []
        confs: list[float] = []
        for txt, conf in zip(data["text"], data["conf"], strict=False):
            txt = str(txt).strip()
            c = float(conf)
            if txt and c >= 0:
                words.append(txt)
                confs.append(c / 100.0)
        text = " ".join(words)
        return OcrResult(text, float(np.mean(confs)) if confs else 0.0)


def make_default_ocr() -> OcrBackend:
    if TesseractOcr.available():
        try:
            return TesseractOcr()
        except Exception as e:  # pragma: no cover - environment specific
            log.warning("tesseract unavailable: %s", e)
    log.warning("no OCR backend available; text-dependent macros will fail")
    return NullOcr()
