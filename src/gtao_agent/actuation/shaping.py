"""Analog control shaping for controller quality (not for disguise).

Smooth, rate-limited analog commands make steering/flight controllers stable and
avoid bang-bang oscillation.  This module is deterministic by design: it contains no
randomised "humanisation" or timing jitter.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


def response_curve(x: float, expo: float = 0.4, deadzone: float = 0.05) -> float:
    """Expo curve: fine control near centre, full authority at the extremes."""
    x = max(-1.0, min(1.0, x))
    if abs(x) <= deadzone:
        return 0.0
    sign = math.copysign(1.0, x)
    mag = (abs(x) - deadzone) / (1.0 - deadzone)
    return sign * ((1.0 - expo) * mag + expo * mag**3)


@dataclass
class SlewLimiter:
    """Limits how fast an analog command can change (units per second)."""

    rate_per_s: float = 4.0
    value: float = 0.0

    def step(self, target: float, dt: float) -> float:
        max_delta = self.rate_per_s * max(dt, 0.0)
        delta = max(-max_delta, min(max_delta, target - self.value))
        self.value += delta
        return self.value

    def reset(self) -> None:
        self.value = 0.0
