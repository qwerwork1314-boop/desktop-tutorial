"""Injectable clocks so every timeout/cooldown path is testable deterministically."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    def monotonic(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...

    def utcnow(self) -> datetime: ...


class SystemClock:
    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)

    def utcnow(self) -> datetime:
        return datetime.now(UTC)


class FakeClock:
    """Manually advanced clock.  ``sleep`` advances time instantly."""

    def __init__(self, start: float = 1000.0, utc_start: datetime | None = None) -> None:
        self._t = start
        self._t0 = start
        self._utc0 = utc_start or datetime(2026, 1, 1, tzinfo=UTC)
        self._lock = threading.Lock()

    def monotonic(self) -> float:
        with self._lock:
            return self._t

    def sleep(self, seconds: float) -> None:
        self.advance(max(0.0, seconds))

    def advance(self, seconds: float) -> None:
        with self._lock:
            self._t += seconds

    def utcnow(self) -> datetime:
        with self._lock:
            return self._utc0 + timedelta(seconds=self._t - self._t0)
