"""Macro framework: context, results, and closed-loop waiting helpers."""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, TypeVar

import cv2
import numpy as np

from gtao_agent.actuation.base import ActuationBlocked, GuardedActuator
from gtao_agent.actuation.types import Key
from gtao_agent.capture.base import Frame, FrameSource, ImageBGR
from gtao_agent.core.blackboard import Blackboard
from gtao_agent.core.clock import Clock
from gtao_agent.perception.engine import PerceptionEngine
from gtao_agent.perception.layout import PixelRect
from gtao_agent.perception.ocr import crop
from gtao_agent.status import Verification

T = TypeVar("T")


class Outcome(StrEnum):
    OK = "ok"
    FAILED = "failed"
    TIMEOUT = "timeout"
    BLOCKED = "blocked"  # safety governor refused actuation
    CANCELLED = "cancelled"
    STUB = "stub"
    BUSY = "busy"


@dataclass
class MacroResult:
    outcome: Outcome
    detail: str = ""
    verification: Verification = Verification.UNVERIFIED
    data: dict[str, Any] = field(default_factory=dict)
    trace: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.outcome is Outcome.OK

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome.value,
            "ok": self.ok,
            "detail": self.detail,
            "verification": self.verification.value,
            "data": self.data,
            "trace": self.trace[-40:],
        }


class MacroError(Exception):
    def __init__(self, outcome: Outcome, detail: str) -> None:
        super().__init__(detail)
        self.outcome = outcome
        self.detail = detail


class UnexpectedState(MacroError):
    """A press produced neither the expected state nor left the screen unchanged.

    Callers that can re-plan from the current screen (menu navigation) catch this;
    everyone else lets it end the macro.  It is never retried blindly.
    """

    def __init__(self, detail: str) -> None:
        super().__init__(Outcome.FAILED, detail)


@dataclass
class MacroContext:
    actuator: GuardedActuator
    frames: FrameSource
    perception: PerceptionEngine
    clock: Clock
    blackboard: Blackboard
    cancel: threading.Event = field(default_factory=threading.Event)
    poll_s: float = 1 / 60  # one frame at 60 fps
    trace: list[str] = field(default_factory=list)
    _last_frame_id: int = -1
    _last_size: tuple[int, int] | None = None

    def log(self, msg: str) -> None:
        self.trace.append(f"{self.clock.monotonic():.2f} {msg}")

    def check_cancel(self) -> None:
        if self.cancel.is_set():
            raise MacroError(Outcome.CANCELLED, "cancelled")

    def require_permit(self) -> None:
        """Cancel check + safety check for loops that may wait a long time without pressing.

        Pressing would raise ``ActuationBlocked`` anyway; this makes passive waits
        (loading screens, cutscenes) also stop promptly on pause / E-Stop / focus loss.
        """
        self.check_cancel()
        permit = self.actuator.permit()
        if not permit.allowed:
            raise ActuationBlocked(permit.reason)

    def fresh_frame(self, timeout_s: float = 2.0) -> Frame:
        deadline = self.clock.monotonic() + timeout_s
        while True:
            self.check_cancel()
            f = self.frames.grab()
            if f is not None and f.frame_id != self._last_frame_id:
                self._last_frame_id = f.frame_id
                self._last_size = f.size
                return f
            if self.clock.monotonic() >= deadline:
                raise MacroError(Outcome.TIMEOUT, "no new frame from capture source")
            self.clock.sleep(self.poll_s)

    def frame_size(self) -> tuple[int, int]:
        return self._last_size or self.fresh_frame().size

    def tap_and_watch(
        self, key: Key, rect: PixelRect, timeout_s: float = 0.6, hold_s: float = 0.04, min_diff: float = 2.0
    ) -> bool:
        """Tap ``key`` and return as soon as the pixels in ``rect`` change.

        Any pixel change counts, including unrelated animation behind a translucent
        menu, so this is only a latency hint.  Workflow progress must use
        :meth:`press_until`, which waits for the *expected* state.
        """
        before = _signature(self.fresh_frame().image, rect)
        self.actuator.tap(key, hold_s=hold_s, settle_s=0.0)
        deadline = self.clock.monotonic() + timeout_s
        while True:
            after = _signature(self.fresh_frame().image, rect)
            if float(np.mean(np.abs(after - before))) >= min_diff:
                return True
            if self.clock.monotonic() >= deadline:
                return False
            self.clock.sleep(self.poll_s)

    def poll(self, probe: Callable[[Frame], T | None], duration_s: float) -> tuple[T | None, Frame]:
        """Poll fresh frames for up to ``duration_s``; return (value or None, last frame)."""
        deadline = self.clock.monotonic() + duration_s
        while True:
            frame = self.fresh_frame()
            value = probe(frame)
            if value is not None or self.clock.monotonic() >= deadline:
                return value, frame
            self.clock.sleep(self.poll_s)

    def press_until(
        self,
        key: Key,
        expect: Callable[[Frame], T | None],
        *,
        unchanged: Callable[[Frame], bool] | None = None,
        timeout_s: float = 0.6,
        recheck_s: float = 0.4,
        retries: int = 2,
        hold_s: float = 0.04,
        what: str = "",
    ) -> T:
        """Press ``key`` and wait for the *expected* state (``expect`` returns non-None).

        On timeout the screen is re-checked for ``recheck_s`` more before anything
        else happens, so a slow game response is accepted instead of answered with a
        second press.  The key is pressed again only when ``unchanged`` confirms the
        screen still shows the pre-press state (the press was lost), at most
        ``retries`` times.  Any other state raises :class:`UnexpectedState`.  Without
        an ``unchanged`` predicate the press is treated as non-idempotent and is never
        repeated.
        """
        label = what or key.value
        presses = 0
        while True:
            self.check_cancel()
            self.actuator.tap(key, hold_s=hold_s, settle_s=0.0)
            presses += 1
            value, frame = self.poll(expect, timeout_s)
            if value is not None:
                return value
            value, frame = self.poll(expect, recheck_s)
            if value is not None:
                self.log(f"{label}: late response accepted (no second press)")
                return value
            if unchanged is None:
                raise MacroError(Outcome.TIMEOUT, f"{label}: expected state not reached; press not repeated")
            if not unchanged(frame):
                raise UnexpectedState(f"{label}: screen changed to an unexpected state")
            if presses > retries:
                raise MacroError(Outcome.TIMEOUT, f"{label}: no response after {presses} presses")
            self.log(f"{label}: press was not registered; pressing again ({presses}/{retries})")

    def wait_until(self, probe: Callable[[Frame], T | None], timeout_s: float, what: str) -> T:
        """Poll fresh frames until ``probe`` returns a non-None value."""
        deadline = self.clock.monotonic() + timeout_s
        while True:
            value = probe(self.fresh_frame())
            if value is not None:
                return value
            if self.clock.monotonic() >= deadline:
                raise MacroError(Outcome.TIMEOUT, f"timed out waiting for {what}")
            self.clock.sleep(self.poll_s)


def _signature(image: ImageBGR, rect: PixelRect) -> np.ndarray:
    roi = crop(image, rect)
    if roi.size == 0:
        return np.zeros((1, 1), np.float32)
    grey = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    return cv2.resize(grey, (48, 24), interpolation=cv2.INTER_AREA).astype(np.float32)


def run_macro(ctx: MacroContext, name: str, body: Callable[[], MacroResult]) -> MacroResult:
    """Execute ``body`` translating safety blocks/errors into structured results."""
    ctx.log(f"begin {name}")
    try:
        result = body()
    except ActuationBlocked as e:
        result = MacroResult(Outcome.BLOCKED, f"actuation blocked: {e.reason}")
    except MacroError as e:
        result = MacroResult(e.outcome, e.detail)
    finally:
        with contextlib.suppress(Exception):
            ctx.actuator.release_all()
    ctx.log(f"end {name}: {result.outcome.value} {result.detail}")
    result.trace = list(ctx.trace)
    return result
