"""Frame sources.  Perception never sees anything except pixels from these."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import numpy.typing as npt

from gtao_agent.status import Verification

#: HxWx3 BGR uint8 image.  Typed loosely because OpenCV stubs return generic arrays.
ImageBGR = npt.NDArray[Any]


@dataclass(frozen=True)
class Frame:
    image: ImageBGR  # HxWx3 BGR uint8
    t: float  # monotonic capture time
    frame_id: int
    source: str

    @property
    def size(self) -> tuple[int, int]:
        h, w = self.image.shape[:2]
        return w, h


class FrameSource(ABC):
    name: str = "abstract"
    verification: Verification = Verification.STUB

    @abstractmethod
    def grab(self) -> Frame | None:
        """Return the newest frame, or None if none is available yet."""

    def close(self) -> None:  # noqa: B027 - optional hook
        pass
