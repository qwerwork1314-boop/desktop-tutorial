"""ActuatorBackend interface + GuardedActuator safety wrapper.

All skills talk to a ``GuardedActuator``.  It checks the SafetyGovernor before every
primitive, enforces a dead-man limit on held keys, and guarantees ``release_all`` on
E-Stop / pause / takeover.
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod

from gtao_agent.actuation.types import Axis, Key
from gtao_agent.core.clock import Clock
from gtao_agent.safety.governor import Permit, SafetyGovernor
from gtao_agent.status import Verification


class ActuationBlocked(RuntimeError):
    """Raised when the SafetyGovernor refuses an actuation."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ActuatorBackend(ABC):
    name: str = "abstract"
    verification: Verification = Verification.STUB
    #: True when ``set_axis`` produces real analog input (gamepad); otherwise analog
    #: commands are converted to key pulses by ``actuation.control.ControlOutput``.
    supports_analog: bool = False

    @abstractmethod
    def key_down(self, key: Key) -> None: ...

    @abstractmethod
    def key_up(self, key: Key) -> None: ...

    @abstractmethod
    def set_axis(self, axis: Axis, value: float) -> None:
        """value in [-1, 1] for sticks, [0, 1] for triggers."""

    @abstractmethod
    def release_all(self) -> None: ...

    def close(self) -> None:
        self.release_all()


class GuardedActuator:
    def __init__(
        self,
        backend: ActuatorBackend,
        governor: SafetyGovernor,
        clock: Clock,
        max_hold_s: float = 10.0,
    ) -> None:
        self.backend = backend
        self._gov = governor
        self._clock = clock
        self._max_hold_s = max_hold_s
        self._lock = threading.RLock()
        self._held: dict[Key, float] = {}
        self._axes: set[Axis] = set()
        self.last_injection_time = 0.0
        governor.on_release_all(self.release_all)

    def _check(self) -> None:
        permit = self._gov.permit()
        if not permit.allowed:
            raise ActuationBlocked(permit.reason)

    def permit(self) -> Permit:
        """Current safety permit (read-only; used by passive waits)."""
        return self._gov.permit()

    def _mark(self) -> None:
        self.last_injection_time = self._clock.monotonic()

    def key_down(self, key: Key) -> None:
        with self._lock:
            self._check()
            self.backend.key_down(key)
            self._held[key] = self._clock.monotonic()
            self._mark()

    def key_up(self, key: Key) -> None:
        # Releasing is always allowed, even when blocked.
        with self._lock:
            self.backend.key_up(key)
            self._held.pop(key, None)
            self._mark()

    def tap(self, key: Key, hold_s: float = 0.06, settle_s: float = 0.12) -> None:
        """Press and release a key; ``settle_s`` gives the game UI time to redraw."""
        self.key_down(key)
        try:
            self._clock.sleep(hold_s)
        finally:
            self.key_up(key)
        self._clock.sleep(settle_s)
        self._check()

    def hold(self, key: Key, seconds: float) -> None:
        if seconds > self._max_hold_s:
            raise ValueError(f"hold {seconds}s exceeds dead-man limit {self._max_hold_s}s")
        self.key_down(key)
        try:
            remaining = seconds
            while remaining > 0:
                step = min(0.05, remaining)
                self._clock.sleep(step)
                remaining -= step
                self._check()  # abort mid-hold on estop/pause/takeover
        finally:
            self.key_up(key)

    def set_axis(self, axis: Axis, value: float) -> None:
        with self._lock:
            if value != 0.0:
                self._check()
            lo = 0.0 if axis in (Axis.LEFT_TRIGGER, Axis.RIGHT_TRIGGER) else -1.0
            self.backend.set_axis(axis, max(lo, min(1.0, value)))
            if value == 0.0:
                self._axes.discard(axis)
            else:
                self._axes.add(axis)
            self._mark()

    def enforce_deadman(self) -> list[Key]:
        """Release keys held longer than ``max_hold_s``; call from the tick loop."""
        now = self._clock.monotonic()
        with self._lock:
            stale = [k for k, t in self._held.items() if now - t > self._max_hold_s]
        for k in stale:
            self.key_up(k)
        return stale

    def release_all(self) -> None:
        with self._lock:
            self.backend.release_all()
            self._held.clear()
            self._axes.clear()

    @property
    def held_keys(self) -> frozenset[Key]:
        with self._lock:
            return frozenset(self._held)
