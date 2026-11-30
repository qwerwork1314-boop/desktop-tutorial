"""Macro framework: context, results, and closed-loop waiting helpers."""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, TypeVar

from gtao_agent.actuation.base import ActuationBlocked, GuardedActuator
from gtao_agent.capture.base import Frame, FrameSource
from gtao_agent.core.blackboard import Blackboard
from gtao_agent.core.clock import Clock
from gtao_agent.perception.engine import PerceptionEngine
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


@dataclass
class MacroContext:
    actuator: GuardedActuator
    frames: FrameSource
    perception: PerceptionEngine
    clock: Clock
    blackboard: Blackboard
    cancel: threading.Event = field(default_factory=threading.Event)
    poll_s: float = 0.05
    trace: list[str] = field(default_factory=list)
    _last_frame_id: int = -1

    def log(self, msg: str) -> None:
        self.trace.append(f"{self.clock.monotonic():.2f} {msg}")

    def check_cancel(self) -> None:
        if self.cancel.is_set():
            raise MacroError(Outcome.CANCELLED, "cancelled")

    def fresh_frame(self, timeout_s: float = 2.0) -> Frame:
        deadline = self.clock.monotonic() + timeout_s
        while True:
            self.check_cancel()
            f = self.frames.grab()
            if f is not None and f.frame_id != self._last_frame_id:
                self._last_frame_id = f.frame_id
                return f
            if self.clock.monotonic() >= deadline:
                raise MacroError(Outcome.TIMEOUT, "no new frame from capture source")
            self.clock.sleep(self.poll_s)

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
