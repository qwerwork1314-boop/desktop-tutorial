from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from gtao_agent.actuation.base import GuardedActuator
from gtao_agent.actuation.dryrun import DryRunActuator
from gtao_agent.core.blackboard import Blackboard
from gtao_agent.core.clock import FakeClock
from gtao_agent.macros.base import MacroContext
from gtao_agent.perception.engine import PerceptionEngine
from gtao_agent.perception.layout import HudLayout
from gtao_agent.safety.governor import SafetyGovernor


@dataclass
class Rig:
    clock: FakeClock
    gov: SafetyGovernor
    backend: DryRunActuator
    ctx: MacroContext
    sim: Any


def rig(make_sim, analog: bool = True, on_key: bool = False) -> Rig:  # type: ignore[no-untyped-def]
    clock = FakeClock()
    bb = Blackboard(clock.monotonic)
    gov = SafetyGovernor(clock, bb)
    backend = DryRunActuator(clock.monotonic, analog=analog)
    sim = make_sim(clock, backend)
    if on_key:
        backend._on_key_down = sim.on_key
    ctx = MacroContext(
        GuardedActuator(backend, gov, clock), sim, PerceptionEngine(HudLayout(), None), clock, bb
    )
    return Rig(clock, gov, backend, ctx, sim)


def cross_track(path: list[tuple[float, float]], route: list[tuple[float, float]]) -> float:
    def seg_dist(p, a, b):  # type: ignore[no-untyped-def]
        vx, vy = b[0] - a[0], b[1] - a[1]
        L2 = vx * vx + vy * vy or 1e-9
        t = max(0.0, min(1.0, ((p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / L2))
        return math.hypot(p[0] - a[0] - t * vx, p[1] - a[1] - t * vy)

    return max(min(seg_dist(p, route[i], route[i + 1]) for i in range(len(route) - 1)) for p in path)
