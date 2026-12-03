"""Cayo Perico fingerprint cloner solver (local CV, no game access).

Screen model (UNVERIFIED against real captures; positions in ``FingerprintLayout``):
a target print on the right; on the left a print cut into ``rows`` horizontal
strips, each cyclable through ``variants`` candidates with Left/Right; Up/Down moves
the selected strip (shown by a bright marker); Enter submits.

Solver: for each strip, compare the visible candidate with the matching band of the
target using normalised cross-correlation, cycle until a confident match (or take the
best of all variants), verify, move on; finally submit and confirm the screen closed.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from gtao_agent.actuation.types import Key
from gtao_agent.capture.base import Frame, ImageBGR
from gtao_agent.macros.base import MacroContext, MacroError, MacroResult, Outcome, run_macro
from gtao_agent.perception.layout import FingerprintLayout, PixelRect
from gtao_agent.perception.ocr import crop
from gtao_agent.status import Verification


def _band(rect: PixelRect, row: int, rows: int, inset: float = 0.08) -> PixelRect:
    h = rect.h / rows
    pad = round(h * inset)
    return PixelRect(rect.x, round(rect.y + row * h) + pad, rect.w, max(1, round(h) - 2 * pad))


def _gray(img: ImageBGR, size: tuple[int, int]) -> np.ndarray:
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return cv2.resize(g, size, interpolation=cv2.INTER_AREA).astype(np.float32)


def strip_similarity(a: ImageBGR, b: ImageBGR) -> float:
    """Normalised cross-correlation in [-1, 1] between two strips (resized to match)."""
    size = (max(8, a.shape[1] // 2), max(4, a.shape[0] // 2))
    ga, gb = _gray(a, size), _gray(b, size)
    ga -= ga.mean()
    gb -= gb.mean()
    denom = float(np.sqrt((ga * ga).sum() * (gb * gb).sum()))
    return 0.0 if denom < 1e-6 else float((ga * gb).sum() / denom)


@dataclass(frozen=True)
class FingerprintScreen:
    visible: bool
    selected_row: int | None


def read_screen(image: ImageBGR, fl: FingerprintLayout) -> FingerprintScreen:
    h, w = image.shape[:2]
    target = crop(image, fl.target.to_px(w, h))
    if target.size == 0 or float(target.std()) < 20:  # a print has strong ridge texture
        return FingerprintScreen(False, None)
    sel = crop(image, fl.selector.to_px(w, h))
    v = cv2.cvtColor(sel, cv2.COLOR_BGR2HSV)[:, :, 2]
    bands = np.array_split(v, fl.rows, axis=0)
    means = [float(b.mean()) for b in bands]
    best = int(np.argmax(means))
    others = sorted(means)[-2] if len(means) > 1 else 0.0
    row = best if means[best] > 150 and means[best] - others > 60 else None
    return FingerprintScreen(True, row)


@dataclass
class SolverConfig:
    accept_score: float = 0.80  # stop cycling as soon as a candidate scores this
    min_score: float = 0.45  # best candidate must at least score this
    change_timeout_s: float = 0.5  # max wait for the strip to redraw after a press
    nav_retries: int = 3


def solve_cayo_fingerprint(
    ctx: MacroContext, timeout_s: float = 120.0, cfg: SolverConfig | None = None
) -> MacroResult:
    cfg = cfg or SolverConfig()
    fl = ctx.perception.layout.fingerprint

    def frame_img() -> ImageBGR:
        img: ImageBGR = ctx.fresh_frame().image
        return img

    def rects(img: ImageBGR) -> tuple[PixelRect, PixelRect]:
        h, w = img.shape[:2]
        return fl.target.to_px(w, h), fl.clone.to_px(w, h)

    def score_row(img: ImageBGR, row: int) -> float:
        t, c = rects(img)
        return strip_similarity(crop(img, _band(c, row, fl.rows)), crop(img, _band(t, row, fl.rows)))

    def selected(f: Frame) -> int | None:
        scr = read_screen(f.image, fl)
        if not scr.visible:
            raise MacroError(Outcome.FAILED, "fingerprint screen disappeared")
        return scr.selected_row

    def goto_row(row: int) -> None:
        for _ in range(fl.rows * cfg.nav_retries):
            ctx.check_cancel()
            current = selected(ctx.fresh_frame())
            if current == row:
                return
            if current is None:
                raise MacroError(Outcome.FAILED, "cannot see which strip is selected")
            nxt = (current + (1 if row > current else -1)) % fl.rows

            def arrived(f: Frame, nxt: int = nxt) -> bool | None:
                return True if selected(f) == nxt else None

            def stayed(f: Frame, cur: int = current) -> bool:
                return selected(f) == cur

            ctx.press_until(
                Key.MENU_DOWN if row > current else Key.MENU_UP,
                arrived,
                unchanged=stayed,
                timeout_s=cfg.change_timeout_s,
                what=f"select strip {nxt}",
            )
        raise MacroError(Outcome.FAILED, f"could not select strip {row}")

    def cycle(row: int) -> None:
        """Show the next candidate: the strip must redraw (a lost press is re-sent, so
        the press count used to return to the best candidate stays exact)."""
        w, h = ctx.frame_size()
        band = _band(fl.clone.to_px(w, h), row, fl.rows)
        before = crop(ctx.fresh_frame().image, band).copy()

        def redrawn(f: Frame) -> bool | None:
            return True if strip_similarity(crop(f.image, band), before) < 0.98 else None

        ctx.press_until(
            Key.MENU_RIGHT,
            redrawn,
            unchanged=lambda f: not redrawn(f),
            timeout_s=cfg.change_timeout_s,
            what=f"cycle strip {row}",
        )

    def body() -> MacroResult:
        start = ctx.clock.monotonic()
        first = read_screen(frame_img(), fl)
        if not first.visible:
            raise MacroError(Outcome.FAILED, "not on the fingerprint cloner screen")
        row_scores: list[float] = []
        presses = 0
        for row in range(fl.rows):
            goto_row(row)
            scores: list[float] = []
            for _k in range(fl.variants):
                if ctx.clock.monotonic() - start > timeout_s:
                    raise MacroError(Outcome.TIMEOUT, "fingerprint solve timed out")
                s = score_row(frame_img(), row)
                scores.append(s)
                if s >= cfg.accept_score:
                    break
                cycle(row)
                presses += 1
            if scores[-1] < cfg.accept_score:
                # cycled through every variant (now back at the first): go to the best one
                best = int(np.argmax(scores))
                for _ in range(best):
                    cycle(row)
                    presses += 1
                final = score_row(frame_img(), row)
                if final < cfg.min_score or final < max(scores) - 0.1:
                    raise MacroError(
                        Outcome.FAILED, f"strip {row}: no confident match (best {max(scores):.2f})"
                    )
                row_scores.append(final)
            else:
                row_scores.append(scores[-1])
            ctx.log(f"strip {row} matched ({row_scores[-1]:.2f})")
        ctx.actuator.tap(Key.MENU_ACCEPT, settle_s=0.3)
        ctx.wait_until(
            lambda f: True if not read_screen(f.image, fl).visible else None, 5.0, "cloner screen to close"
        )
        return MacroResult(
            Outcome.OK,
            "fingerprint cloned",
            Verification.UNVERIFIED,
            {
                "seconds": round(ctx.clock.monotonic() - start, 1),
                "presses": presses,
                "min_row_score": round(min(row_scores), 3),
            },
        )

    return run_macro(ctx, "solve_cayo_fingerprint", body)
