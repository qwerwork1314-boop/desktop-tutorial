"""Lose a wanted level by driving away from the police blips.

Observable success: the wanted stars go out (and stay out for ``clear_hold_s``).  The
heading choice is the opposite of the inverse-distance-weighted police bearing on the
radar; with no police visible it keeps driving straight.  Map motion detects being
stuck (reverse with counter-steer, as the driving controller does).

Verification: SYNTHETIC (police blips in ``sim.mission_sim``).  UNVERIFIED in game:
police blip colours, the search-area mechanics and road following are not modelled
(this drives cross-country at the police-free bearing).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from gtao_agent.actuation.control import DRIVING_MAP, Channel, ControlOutput
from gtao_agent.controllers.pid import clamp, wrap_deg
from gtao_agent.macros.base import MacroContext, MacroError, MacroResult, Outcome, run_macro
from gtao_agent.perception import detectors as det
from gtao_agent.perception.minimap import MapMotion
from gtao_agent.perception.mission import radar_blips
from gtao_agent.status import Verification


@dataclass
class EvadeConfig:
    control_hz: float = 15.0
    steer_kp: float = 0.02
    throttle: float = 1.0
    turn_throttle: float = 0.6
    clear_hold_s: float = 1.0
    stuck_motion: float = 0.35
    stuck_s: float = 1.5
    reverse_s: float = 1.5
    max_unstuck: int = 4


def evade_wanted(ctx: MacroContext, timeout_s: float = 180.0, cfg: EvadeConfig | None = None) -> MacroResult:
    cfg = cfg or EvadeConfig()
    out = ControlOutput(ctx.actuator, DRIVING_MAP)

    def body() -> MacroResult:
        layout = ctx.perception.layout
        dt = 1.0 / cfg.control_hz
        start = ctx.clock.monotonic()
        clear_since: float | None = None
        stuck_since: float | None = None
        unstuck = 0
        motion = MapMotion()
        max_wanted = 0
        try:
            while True:
                ctx.check_cancel()
                now = ctx.clock.monotonic()
                if now - start > timeout_s:
                    raise MacroError(Outcome.TIMEOUT, f"wanted level not lost within {timeout_s:.0f}s")
                img = ctx.fresh_frame().image
                if det.read_bar(img, layout.health) is None:
                    if clear_since is not None:  # stars were out; the screen moved on (objective done)
                        out.neutral()
                        return MacroResult(
                            Outcome.OK,
                            "wanted level lost (screen changed)",
                            Verification.UNVERIFIED,
                            {"seconds": round(now - start, 1), "max_wanted": max_wanted, "unstuck": unstuck},
                        )
                    raise MacroError(Outcome.FAILED, "HUD not visible while evading")
                wanted = det.count_wanted_stars(img, layout)
                max_wanted = max(max_wanted, wanted)
                if wanted == 0:
                    clear_since = clear_since if clear_since is not None else now
                    if now - clear_since >= cfg.clear_hold_s:
                        out.neutral()
                        return MacroResult(
                            Outcome.OK,
                            "wanted level lost",
                            Verification.UNVERIFIED,
                            {"seconds": round(now - start, 1), "max_wanted": max_wanted, "unstuck": unstuck},
                        )
                else:
                    clear_since = None
                police = radar_blips(img, layout, layout.mission.police_hsv)
                steer = 0.0
                if police:
                    vx = sum(
                        math.sin(math.radians(p.bearing_deg)) / max(0.05, p.distance_norm) for p in police
                    )
                    vy = sum(
                        math.cos(math.radians(p.bearing_deg)) / max(0.05, p.distance_norm) for p in police
                    )
                    away = wrap_deg(math.degrees(math.atan2(vx, vy)) + 180.0)
                    steer = clamp(cfg.steer_kp * away, -1.0, 1.0)
                throttle = cfg.throttle if abs(steer) < 0.6 else cfg.turn_throttle
                mv = motion.update(img, layout)
                if mv is not None and mv < cfg.stuck_motion:
                    stuck_since = stuck_since if stuck_since is not None else now
                    if now - stuck_since >= cfg.stuck_s:
                        if unstuck >= cfg.max_unstuck:
                            raise MacroError(Outcome.FAILED, "stuck while evading the police")
                        unstuck += 1
                        _reverse(ctx, out, -1.0 if steer >= 0 else 1.0, cfg.reverse_s, dt)
                        motion.reset()
                        stuck_since = None
                        continue
                else:
                    stuck_since = None
                out.apply({Channel.STEER: steer, Channel.THROTTLE: throttle, Channel.BRAKE: 0.0})
                ctx.clock.sleep(dt)
        finally:
            out.neutral()

    return run_macro(ctx, "evade_wanted", body)


def _reverse(ctx: MacroContext, out: ControlOutput, steer: float, seconds: float, dt: float) -> None:
    end = ctx.clock.monotonic() + seconds
    while ctx.clock.monotonic() < end:
        ctx.check_cancel()
        out.apply({Channel.STEER: steer, Channel.THROTTLE: 0.0, Channel.BRAKE: 1.0})
        ctx.clock.sleep(dt)
