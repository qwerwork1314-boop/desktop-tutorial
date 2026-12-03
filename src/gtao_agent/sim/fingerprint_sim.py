"""SYNTHETIC fingerprint-cloner minigame for testing the solver (not the game's art)."""

from __future__ import annotations

import threading
from collections.abc import Callable

import cv2
import numpy as np

from gtao_agent.actuation.types import Key
from gtao_agent.capture.base import Frame, FrameSource, ImageBGR
from gtao_agent.perception.layout import HudLayout
from gtao_agent.status import Verification


def make_print(w: int, h: int, seed: int) -> ImageBGR:
    """Procedural ridge pattern: distorted concentric loops (distinct per seed)."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    cx, cy = w * rng.uniform(0.35, 0.65), h * rng.uniform(0.35, 0.6)
    a, b = rng.uniform(0.8, 1.3), rng.uniform(0.8, 1.3)
    r = np.sqrt(((xx - cx) / a) ** 2 + ((yy - cy) / b) ** 2)
    theta = np.arctan2(yy - cy, xx - cx)
    warp = rng.uniform(3, 9) * np.sin(theta * rng.integers(2, 5) + rng.uniform(0, 6.28))
    warp += rng.uniform(2, 6) * np.sin(yy / h * rng.uniform(3, 8) + rng.uniform(0, 6.28))
    freq = rng.uniform(0.28, 0.4)
    ridges = np.sin((r + warp) * freq)
    img = np.where(ridges > 0.15, 215, 25).astype(np.uint8)
    # oval mask like a fingertip
    mask = (((xx - w / 2) / (w * 0.47)) ** 2 + ((yy - h / 2) / (h * 0.49)) ** 2) <= 1
    img = np.where(mask, img, 15).astype(np.uint8)
    out: ImageBGR = cv2.merge([img, (img * 0.9).astype(np.uint8), (img * 0.55).astype(np.uint8)])
    return out


class FingerprintGame(FrameSource):
    name = "sim_fingerprint"
    verification = Verification.SYNTHETIC_VERIFIED

    def __init__(
        self,
        now: Callable[[], float],
        layout: HudLayout | None = None,
        seed: int = 0,
        size: tuple[int, int] = (1920, 1080),
        distort: bool = False,
        input_latency_s: float = 0.0,
        drop_presses: set[int] | None = None,
    ) -> None:
        """``distort`` renders clone strips blurred, noisy, brighter and shifted by a
        pixel, so solver tests do not rely on pixel-identical strips.

        Fault injection: ``input_latency_s`` delays every key's effect (a slow redraw);
        ``drop_presses`` lists 0-based press indices the game never registers."""
        self._now = now
        self.input_latency_s = input_latency_s
        self.drop_presses = drop_presses or set()
        self._pending: list[tuple[float, Key]] = []
        self.received = 0  # every press sent, including dropped ones
        self.layout = layout or HudLayout()
        self.size = size
        fl = self.layout.fingerprint
        rng = np.random.default_rng(seed)
        w, h = size
        t = fl.target.to_px(w, h)
        self.tw, self.th = t.w, t.h
        self.target = make_print(t.w, t.h, seed * 100 + 1)
        decoys = [make_print(t.w, t.h, seed * 100 + 2 + i) for i in range(fl.variants - 1)]
        self.rows, self.variants = fl.rows, fl.variants
        self.correct = [int(rng.integers(0, fl.variants)) for _ in range(fl.rows)]
        self.current = [int(rng.integers(0, fl.variants)) for _ in range(fl.rows)]
        # options[row][k] = strip image
        self.options: list[list[ImageBGR]] = []
        for row in range(fl.rows):
            opts: list[ImageBGR] = []
            d = 0
            for k in range(fl.variants):
                src = self.target if k == self.correct[row] else decoys[(d + row) % len(decoys)]
                if k != self.correct[row]:
                    d += 1
                strip = self._strip(src, row)
                if distort:
                    strip = self._distort(strip, rng)
                opts.append(strip)
            self.options.append(opts)
        self.selected = 0
        self.solved = False
        self.failed_submits = 0
        self.presses = 0
        self._lock = threading.Lock()
        self._frame_id = 0

    @staticmethod
    def _distort(strip: ImageBGR, rng: np.random.Generator) -> ImageBGR:
        out = cv2.GaussianBlur(strip, (5, 5), 1.2).astype(np.float32)
        out = out * rng.uniform(0.75, 1.15) + rng.uniform(-15, 15)
        out += rng.normal(0, 12, out.shape)
        out = np.roll(out, int(rng.integers(-2, 3)), axis=1)
        result: ImageBGR = np.clip(out, 0, 255).astype(np.uint8)
        return result

    def _strip(self, img: ImageBGR, row: int) -> ImageBGR:
        y0 = round(row * self.th / self.rows)
        y1 = round((row + 1) * self.th / self.rows)
        return img[y0:y1].copy()

    def on_key(self, key: Key) -> None:
        with self._lock:
            index = self.received
            self.received += 1
            if index in self.drop_presses:
                return
            if self.input_latency_s > 0:
                self._pending.append((self._now() + self.input_latency_s, key))
                return
            self._apply(key)

    def _flush(self) -> None:
        while self._pending and self._pending[0][0] <= self._now():
            self._apply(self._pending.pop(0)[1])

    def _apply(self, key: Key) -> None:
        if self.solved:
            return
        self.presses += 1
        if key is Key.MENU_DOWN:
            self.selected = (self.selected + 1) % self.rows
        elif key is Key.MENU_UP:
            self.selected = (self.selected - 1) % self.rows
        elif key is Key.MENU_RIGHT:
            self.current[self.selected] = (self.current[self.selected] + 1) % self.variants
        elif key is Key.MENU_LEFT:
            self.current[self.selected] = (self.current[self.selected] - 1) % self.variants
        elif key is Key.MENU_ACCEPT:
            if self.current == self.correct:
                self.solved = True
            else:
                self.failed_submits += 1

    def grab(self) -> Frame | None:
        with self._lock:
            self._flush()
            w, h = self.size
            img = np.full((h, w, 3), (40, 30, 20), np.uint8)
            if not self.solved:
                fl = self.layout.fingerprint
                t, c, s = fl.target.to_px(w, h), fl.clone.to_px(w, h), fl.selector.to_px(w, h)
                img[t.y : t.y + self.th, t.x : t.x + self.tw] = self.target
                for row in range(self.rows):
                    y0 = c.y + round(row * self.th / self.rows)
                    strip = self.options[row][self.current[row]]
                    img[y0 : y0 + strip.shape[0], c.x : c.x + strip.shape[1]] = strip
                    cv2.line(img, (c.x, y0), (c.x2, y0), (60, 50, 40), 1)
                sy0 = s.y + round(self.selected * s.h / self.rows)
                sy1 = s.y + round((self.selected + 1) * s.h / self.rows)
                cv2.rectangle(img, (s.x, sy0 + 2), (s.x2 - 1, sy1 - 3), (240, 240, 240), -1)
            self._frame_id += 1
            return Frame(img, self._now(), self._frame_id, self.name)
