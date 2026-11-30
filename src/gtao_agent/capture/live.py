"""Live capture backends.

* ``DxgiFrameSource`` - Windows DXGI Desktop Duplication through the ``dxcam`` package
  (captures the composited desktop output; no access to the game process).
* ``CaptureCardFrameSource`` - HDMI capture card / UVC device through OpenCV.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable
from typing import Any

import cv2
import numpy as np

from gtao_agent.capture.base import Frame, FrameSource
from gtao_agent.status import Verification


class DxgiFrameSource(FrameSource):  # pragma: no cover - Windows only
    name = "dxgi"
    verification = Verification.UNVERIFIED

    def __init__(
        self,
        now: Callable[[], float],
        output_idx: int = 0,
        region: tuple[int, int, int, int] | None = None,
        target_fps: int = 60,
    ) -> None:
        try:
            import dxcam
        except ImportError as e:
            raise RuntimeError("pip install 'gtao-agent[windows]' for DXGI capture") from e
        self._cam: Any = dxcam.create(output_idx=output_idx, output_color="BGR")
        self._cam.start(region=region, target_fps=target_fps, video_mode=True)
        self._now = now
        self._ids = itertools.count()

    def grab(self) -> Frame | None:
        img = self._cam.get_latest_frame()
        if img is None:
            return None
        return Frame(np.ascontiguousarray(img), self._now(), next(self._ids), "dxgi")

    def close(self) -> None:
        self._cam.stop()


class CaptureCardFrameSource(FrameSource):
    name = "capture_card"
    verification = Verification.UNVERIFIED

    def __init__(
        self, now: Callable[[], float], device: int = 0, width: int = 1920, height: int = 1080
    ) -> None:
        self._cap = cv2.VideoCapture(device)
        self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        if not self._cap.isOpened():
            raise RuntimeError(f"capture device {device} could not be opened")
        self._now = now
        self._ids = itertools.count()

    def grab(self) -> Frame | None:
        ok, img = self._cap.read()
        if not ok:
            return None
        return Frame(img, self._now(), next(self._ids), "capture_card")

    def close(self) -> None:
        self._cap.release()
