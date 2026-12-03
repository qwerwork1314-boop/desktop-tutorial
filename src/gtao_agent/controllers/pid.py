"""Small, deterministic control helpers."""

from __future__ import annotations

from dataclasses import dataclass


def wrap_deg(a: float) -> float:
    """Wrap an angle to (-180, 180]."""
    a = (a + 180.0) % 360.0 - 180.0
    return 180.0 if a == -180.0 else a


def clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


@dataclass
class PID:
    kp: float
    ki: float = 0.0
    kd: float = 0.0
    out_min: float = -1.0
    out_max: float = 1.0
    i_limit: float = 1.0
    #: integrate only while |error| <= i_zone (None: always).  Stops the integral from
    #: winding up during a long approach and then pushing the vehicle past the target.
    i_zone: float | None = None
    _i: float = 0.0
    _prev: float | None = None

    def step(self, error: float, dt: float) -> float:
        dt = max(dt, 1e-3)
        if self.i_zone is None or abs(error) <= self.i_zone:
            self._i = clamp(self._i + error * dt, -self.i_limit, self.i_limit)
        d = 0.0 if self._prev is None else (error - self._prev) / dt
        self._prev = error
        return clamp(self.kp * error + self.ki * self._i + self.kd * d, self.out_min, self.out_max)

    def reset(self) -> None:
        self._i, self._prev = 0.0, None
