"""Run one SYNTHETIC scenario closed-loop and return metrics (used by tests and benchmarks).

Deliberately uses only long-standing public APIs (MacroContext, controllers, sims) so
the benchmark harness can run it against older commits with identical scenarios.
"""

from __future__ import annotations

import math
import time
from typing import Any

from gtao_agent.actuation.base import GuardedActuator
from gtao_agent.actuation.dryrun import DryRunActuator
from gtao_agent.core.blackboard import Blackboard
from gtao_agent.core.clock import FakeClock
from gtao_agent.macros.base import MacroContext
from gtao_agent.perception.engine import PerceptionEngine
from gtao_agent.perception.layout import HudLayout
from gtao_agent.safety.governor import SafetyGovernor
from gtao_agent.sim.scenarios import DriveCase, HeliCase, route_distance


def _context(clock: FakeClock, backend: DryRunActuator, frames: Any) -> MacroContext:
    bb = Blackboard(clock.monotonic)
    gov = SafetyGovernor(clock, bb)
    return MacroContext(
        GuardedActuator(backend, gov, clock), frames, PerceptionEngine(HudLayout(), None), clock, bb
    )


def run_drive_case(case: DriveCase, cfg: Any = None, analog: bool = True) -> dict[str, Any]:
    from gtao_agent.controllers.driving import drive_to_objective
    from gtao_agent.sim.vehicle_sim import DrivingSim

    clock = FakeClock()
    backend = DryRunActuator(clock.monotonic, analog=analog)
    sim = DrivingSim(
        clock.monotonic,
        backend,
        case.route,
        walls=case.walls,
        start_heading=case.start_heading,
        grip=case.grip,
        start=case.start,
        power=case.car[0],
        drag=case.car[1],
        max_speed=case.car[2],
    )
    ctx = _context(clock, backend, sim)
    wall0 = time.perf_counter()
    res = (
        drive_to_objective(ctx, timeout_s=case.timeout_s, cfg=cfg)
        if cfg
        else drive_to_objective(ctx, timeout_s=case.timeout_s)
    )
    # route deviation is measured once the car has joined the route (off-route starts
    # are judged on how they rejoin, not on where they began)
    joined = [p for p in sim.path if route_distance(p, case.route) < 12.0]
    after = sim.path[sim.path.index(joined[0]) :] if joined else sim.path
    devs = [route_distance(p, case.route) for p in after] or [0.0]
    return {
        "case": case.name,
        "outcome": res.outcome.value,
        "ok": res.ok and sim.distance_to_goal < 20.0,
        "game_s": round(clock.monotonic() - 1000.0, 2),
        "wall_ms": round((time.perf_counter() - wall0) * 1000),
        "collisions": sim.collisions,
        "max_dev_m": round(max(devs), 2),
        "mean_dev_m": round(sum(devs) / len(devs), 2),
        "final_dist_m": round(sim.distance_to_goal, 1),
        "max_speed": round(sim.max_speed_seen, 1),
        "unstuck": res.data.get("unstuck_maneuvers"),
        "released": not backend.down and all(v == 0 for v in backend.axes.values()),
    }


def run_heli_case(case: HeliCase, cfg: Any = None, analog: bool = True, land: bool = True) -> dict[str, Any]:
    from gtao_agent.controllers.flight import fly_to_objective
    from gtao_agent.sim.vehicle_sim import HeliSim

    clock = FakeClock()
    backend = DryRunActuator(clock.monotonic, analog=analog)
    kwargs: dict[str, Any] = {"start_heading": case.start_heading, "wind": case.wind}
    if case.gust:
        kwargs["gust"] = case.gust
    sim = HeliSim(clock.monotonic, backend, case.target, **kwargs)
    ctx = _context(clock, backend, sim)
    wall0 = time.perf_counter()
    res = (
        fly_to_objective(ctx, timeout_s=case.timeout_s, land=land, cfg=cfg)
        if cfg
        else fly_to_objective(ctx, timeout_s=case.timeout_s, land=land)
    )
    landed = sim.alt < 2.0
    err = sim.distance_to_target
    return {
        "case": case.name,
        "outcome": res.outcome.value,
        "ok": res.ok and landed == land and err < 10.0,
        "game_s": round(clock.monotonic() - 1000.0, 2),
        "wall_ms": round((time.perf_counter() - wall0) * 1000),
        "landing_error_m": round(err, 2),
        "max_alt_m": round(max((a for _, _, a in sim.trace), default=0.0), 1),
        "released": not backend.down and all(v == 0 for v in backend.axes.values()),
        "wind": [round(case.wind[0], 2), round(case.wind[1], 2)],
        "gust": case.gust,
        "distance_m": round(math.hypot(*case.target)),
    }


def run_fingerprint_case(seed: int, distort: bool = True, cfg: Any = None) -> dict[str, Any]:
    from gtao_agent.minigames.cayo_fingerprint import solve_cayo_fingerprint
    from gtao_agent.sim.fingerprint_sim import FingerprintGame

    clock = FakeClock()
    backend = DryRunActuator(clock.monotonic)
    game = FingerprintGame(clock.monotonic, seed=seed, distort=distort)
    backend._on_key_down = game.on_key
    ctx = _context(clock, backend, game)
    wall0 = time.perf_counter()
    res = solve_cayo_fingerprint(ctx, cfg=cfg) if cfg else solve_cayo_fingerprint(ctx)
    return {
        "case": f"seed{seed}{'_distort' if distort else ''}",
        "outcome": res.outcome.value,
        "ok": res.ok and game.solved,
        "game_s": round(clock.monotonic() - 1000.0, 2),
        "wall_ms": round((time.perf_counter() - wall0) * 1000),
        "presses": game.presses,
        "failed_submits": game.failed_submits,
    }
