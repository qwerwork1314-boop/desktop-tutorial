"""On-foot travel to the objective blip.

On foot, GTA moves the character relative to the camera and the radar is drawn
heading-up relative to that camera.  So the blip's (right, forward) offset on the radar
maps directly onto strafe / forward input, with no camera turning: the left stick on a
gamepad, or proportionally pulsed WASD on a keyboard.

Verification: SYNTHETIC (``sim.mission_sim.FootSim``).  UNVERIFIED in game; in
particular the radar zoom on foot and whether the camera drifts while running.  There is
no obstacle or pedestrian avoidance: it walks straight at the blip.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from gtao_agent.actuation.control import FOOT_MAP, Channel, ControlOutput
from gtao_agent.macros.base import MacroContext, MacroError, MacroResult, Outcome, run_macro
from gtao_agent.perception.minimap import find_objective_blip
from gtao_agent.status import Verification


@dataclass
class FootConfig:
    control_hz: float = 15.0
    arrive_dist_norm: float = 0.09  # radar half-sizes
    slow_dist_norm: float = 0.25  # scale the stick down inside this distance
    min_stick: float = 0.35
    lost_blip_s: float = 3.0
    #: no progress towards the blip for this long while pushing => stuck
    stuck_s: float = 4.0
    stuck_progress_norm: float = 0.02


def walk_to_objective(
    ctx: MacroContext, timeout_s: float = 90.0, cfg: FootConfig | None = None
) -> MacroResult:
    cfg = cfg or FootConfig()
    out = ControlOutput(ctx.actuator, FOOT_MAP)

    def body() -> MacroResult:
        layout = ctx.perception.layout
        dt = 1.0 / cfg.control_hz
        start = ctx.clock.monotonic()
        last_seen = start
        last_dist: float | None = None
        best = (math.inf, start)  # closest distance so far and when it was reached
        frames = 0
        try:
            while True:
                ctx.check_cancel()
                now = ctx.clock.monotonic()
                if now - start > timeout_s:
                    raise MacroError(
                        Outcome.TIMEOUT, f"did not reach the blip on foot within {timeout_s:.0f}s"
                    )
                blip = find_objective_blip(ctx.fresh_frame().image, layout)
                frames += 1
                if blip is None:
                    if last_dist is not None and last_dist < 2 * cfg.arrive_dist_norm:
                        out.neutral()  # the player arrow is drawn over the blip: arrived
                        return _done(ctx, start, frames, last_dist)
                    if now - last_seen > cfg.lost_blip_s:
                        raise MacroError(Outcome.FAILED, "objective blip not visible on the minimap")
                    out.apply({Channel.MOVE_X: 0.0, Channel.MOVE_Y: 0.0})
                    ctx.clock.sleep(dt)
                    continue
                last_seen = now
                dist = blip.distance_norm
                last_dist = None if blip.clamped else dist
                if not blip.clamped and dist <= cfg.arrive_dist_norm:
                    out.neutral()
                    return _done(ctx, start, frames, dist)
                if dist < best[0] - cfg.stuck_progress_norm:
                    best = (dist, now)
                elif now - best[1] > cfg.stuck_s:
                    raise MacroError(Outcome.FAILED, "not getting closer to the blip on foot (blocked?)")
                b = math.radians(blip.bearing_deg)
                mag = 1.0 if blip.clamped else max(cfg.min_stick, min(1.0, dist / cfg.slow_dist_norm))
                out.apply({Channel.MOVE_X: mag * math.sin(b), Channel.MOVE_Y: mag * math.cos(b)})
                ctx.clock.sleep(dt)
        finally:
            out.neutral()

    return run_macro(ctx, "walk_to_objective", body)


def _done(ctx: MacroContext, start: float, frames: int, dist: float | None) -> MacroResult:
    return MacroResult(
        Outcome.OK,
        "reached the blip on foot",
        Verification.UNVERIFIED,
        {
            "seconds": round(ctx.clock.monotonic() - start, 1),
            "frames": frames,
            "final_blip_distance_norm": None if dist is None else round(dist, 3),
        },
    )
