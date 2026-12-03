"""Simulator-only OCR oracle: returns the text the simulator drew in a region.

The lookup is by frame: the oracle answers for the image it is given, so a macro
that reads a stale frame gets that frame's text (as real OCR would).

Lets macro logic be tested quickly and deterministically without Tesseract.  Tests
that need to prove the *real* OCR path use ``TesseractOcr`` instead.
"""

from __future__ import annotations

from typing import Protocol

from gtao_agent.capture.base import ImageBGR
from gtao_agent.perception.layout import PixelRect
from gtao_agent.perception.ocr import OcrResult
from gtao_agent.sim.synthetic import TextRegion
from gtao_agent.status import Verification


class TextRegionSource(Protocol):
    def regions_for(self, image: ImageBGR) -> list[TextRegion]: ...


def _overlap(a: PixelRect, b: PixelRect) -> float:
    ix = max(0, min(a.x2, b.x2) - max(a.x, b.x))
    iy = max(0, min(a.y2, b.y2) - max(a.y, b.y))
    inter = ix * iy
    return inter / max(1, min(a.w * a.h, b.w * b.h))


class OracleOcr:
    name = "sim_oracle"
    verification = Verification.SYNTHETIC_VERIFIED

    def __init__(self, game: TextRegionSource) -> None:
        self.game = game

    def read_region(self, image: ImageBGR, rect: PixelRect) -> OcrResult:
        regions = self.game.regions_for(image)
        hits = [(r.rect.x, r.text) for r in regions if _overlap(r.rect, rect) > 0.5]
        hits.sort()
        return OcrResult(" ".join(t for _, t in hits), 1.0 if hits else 0.0)
