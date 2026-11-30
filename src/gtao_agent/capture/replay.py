"""Replay frames from a fixture directory (PNG/JPG + optional manifest.json).

This is how CI runs the perception stack without the game.  A fixture set may carry
ground-truth labels in ``manifest.json``::

    {"origin": "synthetic" | "recorded",
     "frames": [{"file": "0001.png", "labels": {"health": 0.62, "wanted_level": 2}}]}

``origin`` is mandatory so synthetic fixtures can never be reported as real captures.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2

from gtao_agent.capture.base import Frame, FrameSource
from gtao_agent.status import Verification

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp"}


@dataclass
class FixtureFrame:
    path: Path
    labels: dict[str, Any] = field(default_factory=dict)


@dataclass
class FixtureSet:
    root: Path
    origin: str
    frames: list[FixtureFrame]

    @classmethod
    def load(cls, root: Path) -> FixtureSet:
        manifest = root / "manifest.json"
        if manifest.exists():
            data = json.loads(manifest.read_text(encoding="utf-8"))
            origin = data.get("origin")
            if origin not in ("synthetic", "recorded"):
                raise ValueError(f"{manifest}: 'origin' must be 'synthetic' or 'recorded'")
            frames = [FixtureFrame(root / f["file"], dict(f.get("labels", {}))) for f in data["frames"]]
        else:
            origin = "recorded"
            frames = [FixtureFrame(p) for p in sorted(root.iterdir()) if p.suffix.lower() in IMAGE_SUFFIXES]
        return cls(root, origin, frames)


class ReplayFrameSource(FrameSource):
    name = "replay"
    verification = Verification.SYNTHETIC_VERIFIED

    def __init__(self, fixtures: FixtureSet, now: Callable[[], float], loop: bool = False) -> None:
        self.fixtures = fixtures
        self._now = now
        self._loop = loop
        self._i = 0

    def grab(self) -> Frame | None:
        if self._i >= len(self.fixtures.frames):
            if not self._loop or not self.fixtures.frames:
                return None
            self._i = 0
        ff = self.fixtures.frames[self._i]
        img = cv2.imread(str(ff.path), cv2.IMREAD_COLOR)
        if img is None:
            raise OSError(f"cannot read fixture {ff.path}")
        frame = Frame(img, self._now(), self._i, f"replay:{ff.path.name}")
        self._i += 1
        return frame
