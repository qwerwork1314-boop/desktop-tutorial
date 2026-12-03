"""Dry-run actuator: records every primitive, never touches the OS."""

from __future__ import annotations

import threading
from collections.abc import Callable

from gtao_agent.actuation.base import ActuatorBackend
from gtao_agent.actuation.types import Axis, InputEvent, Key
from gtao_agent.status import Verification


class DryRunActuator(ActuatorBackend):
    name = "dry_run"
    verification = Verification.SYNTHETIC_VERIFIED

    def __init__(
        self, now: Callable[[], float], on_key_down: Callable[[Key], None] | None = None, analog: bool = True
    ) -> None:
        self.supports_analog = analog
        #: called *before* any input changes (simulators integrate physics up to "now"
        #: with the previous inputs so no input interval is lost)
        self.pre_change: list[Callable[[], None]] = []
        self._now = now
        self._lock = threading.Lock()
        self.events: list[InputEvent] = []
        self.down: set[Key] = set()
        self.axes: dict[Axis, float] = {}
        #: notified after every key-down (simulated games react to presses here)
        self.key_listeners: list[Callable[[Key], None]] = [on_key_down] if on_key_down else []

    @property
    def _on_key_down(self) -> Callable[[Key], None] | None:
        """Single-listener view kept for older callers (tests, benchmark harness)."""
        return self.key_listeners[0] if self.key_listeners else None

    @_on_key_down.setter
    def _on_key_down(self, cb: Callable[[Key], None] | None) -> None:
        self.key_listeners = [cb] if cb is not None else []

    def key_down(self, key: Key) -> None:
        self._notify()
        with self._lock:
            self.events.append(InputEvent(self._now(), "down", key.value))
            self.down.add(key)
        for cb in list(self.key_listeners):
            cb(key)

    def key_up(self, key: Key) -> None:
        self._notify()
        with self._lock:
            self.events.append(InputEvent(self._now(), "up", key.value))
            self.down.discard(key)

    def set_axis(self, axis: Axis, value: float) -> None:
        self._notify()
        with self._lock:
            self.events.append(InputEvent(self._now(), "axis", axis.value, value))
            self.axes[axis] = value

    def release_all(self) -> None:
        self._notify()
        with self._lock:
            self.events.append(InputEvent(self._now(), "release_all", "*"))
            self.down.clear()
            self.axes = {a: 0.0 for a in self.axes}

    def _notify(self) -> None:
        for cb in self.pre_change:
            cb()

    def is_down(self, key: Key) -> bool:
        with self._lock:
            return key in self.down

    def axis(self, axis: Axis) -> float:
        with self._lock:
            return self.axes.get(axis, 0.0)

    def taps(self) -> list[str]:
        with self._lock:
            return [e.target for e in self.events if e.kind == "down"]
