"""Helicopter point-to-blip flight controller (Sparrow / generic heli).

Phases: TAKEOFF -> CRUISE (yaw onto the blip bearing, hold altitude, pitch forward)
-> APPROACH (slow down as the blip nears the player arrow) -> DESCEND (hold position
over the blip, lower collective) -> LANDED.

Inputs: minimap objective blip (bearing/distance) and the aircraft altimeter on the
minimap edge.  Landing-zone *safety* detection (slopes, water, buildings) is NOT
implemented; the controller descends vertically onto the blip position.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from gtao_agent.actuation.control import HELI_MAP, Channel, ControlOutput
from gtao_agent.controllers.pid import PID, clamp
from gtao_agent.macros.base import MacroContext, MacroError, MacroResult, Outcome, run_macro
from gtao_agent.perception.minimap import Blip, find_objective_blip, read_altimeter
from gtao_agent.status import Verification


class Phase(StrEnum):
    TAKEOFF = "takeoff"
    CRUISE = "cruise"
    APPROACH = "approach"
    DESCEND = "descend"
    LANDED = "landed"


@dataclass
class FlightConfig:
    control_hz: float = 15.0
    cruise_alt: float = 0.30  # altimeter fraction
    alt_kp: float = 6.0
    yaw_kp: float = 0.03  # yaw command per degree of bearing error
    cruise_pitch: float = 1.0
    cruise_entry_alt: float = 0.5  # fraction of cruise_alt: start flying forward while still climbing
    align_deg: float = 15.0  # only pitch forward at full when bearing error is below this
    approach_dist: float = 0.45  # unclamped blip distance (minimap half-size) to start slowing
    approach_kp: float = 2.2
    approach_kd: float = 2.5  # damping on distance rate
    hover_dist: float = 0.06
    hover_speed: float = 0.012  # |d distance / dt| (half-sizes/s) below this counts as hovering
    descend_collective: float = -0.9
    flare_alt: float = 0.06  # slow the descent below this altimeter fraction
    position_kp: float = 3.0
    position_ki: float = 0.8
    position_kd: float = 2.0
    landed_alt: float = 0.006
    landed_frames: int = 8
    lost_blip_s: float = 5.0
    lost_alt_s: float = 2.0


@dataclass
class FlightTelemetry:
    phases: list[tuple[float, str]] = field(default_factory=list)
    frames: int = 0


def fly_to_objective(
    ctx: MacroContext, timeout_s: float = 300.0, land: bool = True, cfg: FlightConfig | None = None
) -> MacroResult:
    cfg = cfg or FlightConfig()
    out = ControlOutput(ctx.actuator, HELI_MAP)
    tel = FlightTelemetry()

    def body() -> MacroResult:
        layout = ctx.perception.layout
        dt = 1.0 / cfg.control_hz
        alt_pid = PID(cfg.alt_kp, 0.4, 0.0, i_limit=0.3)
        start = ctx.clock.monotonic()
        phase = Phase.TAKEOFF
        tel.phases.append((0.0, phase.value))
        last_blip_t = last_alt_t = start
        prev_dist: float | None = None
        landed_count = 0
        hold_fwd = PID(cfg.position_kp, cfg.position_ki, cfg.position_kd, -0.6, 0.6, i_limit=0.4)
        hold_right = PID(cfg.position_kp, cfg.position_ki, cfg.position_kd, -0.6, 0.6, i_limit=0.4)
        try:
            while True:
                ctx.check_cancel()
                now = ctx.clock.monotonic()
                if now - start > timeout_s:
                    raise MacroError(
                        Outcome.TIMEOUT, f"flight not completed within {timeout_s:.0f}s (phase {phase})"
                    )
                img = ctx.fresh_frame().image
                tel.frames += 1
                alt = read_altimeter(img, layout)
                blip = find_objective_blip(img, layout)
                if alt is None:
                    if now - last_alt_t > cfg.lost_alt_s:
                        raise MacroError(Outcome.FAILED, "altimeter not visible (not in an aircraft?)")
                    out.apply(
                        {Channel.COLLECTIVE: 0.0, Channel.PITCH: 0.0, Channel.ROLL: 0.0, Channel.YAW: 0.0}
                    )
                    ctx.clock.sleep(dt)
                    continue
                last_alt_t = now
                if blip is None and prev_dist is not None and prev_dist < 2 * cfg.hover_dist:
                    # directly overhead: the player arrow is drawn on top of the blip
                    blip = Blip(0.0, 0.0, False, (0, 0))
                if blip is None:
                    if now - last_blip_t > cfg.lost_blip_s:
                        raise MacroError(Outcome.FAILED, "objective blip not visible on the minimap")
                else:
                    last_blip_t = now

                cmd = {Channel.COLLECTIVE: 0.0, Channel.PITCH: 0.0, Channel.ROLL: 0.0, Channel.YAW: 0.0}
                hold_alt = alt_pid.step(cfg.cruise_alt - alt, dt)
                dist = None if blip is None or blip.clamped else blip.distance_norm
                ddist = 0.0 if dist is None or prev_dist is None else (dist - prev_dist) / dt
                prev_dist = dist

                new_phase = phase
                if phase is Phase.TAKEOFF:
                    cmd[Channel.COLLECTIVE] = 1.0
                    if blip is not None and alt > 0.05:  # clear of the ground: start turning
                        cmd[Channel.YAW] = clamp(cfg.yaw_kp * blip.bearing_deg, -1, 1)
                    if alt >= cfg.cruise_alt * cfg.cruise_entry_alt:
                        new_phase = Phase.CRUISE
                elif phase in (Phase.CRUISE, Phase.APPROACH) and blip is not None:
                    bearing = blip.bearing_deg
                    cmd[Channel.COLLECTIVE] = hold_alt
                    cmd[Channel.YAW] = clamp(cfg.yaw_kp * bearing, -1, 1)
                    align = (
                        1.0
                        if abs(bearing) < cfg.align_deg
                        else max(0.0, 1 - (abs(bearing) - cfg.align_deg) / 45)
                    )
                    if dist is None or dist > cfg.approach_dist:
                        cmd[Channel.PITCH] = cfg.cruise_pitch * align
                    else:
                        new_phase = Phase.APPROACH
                        cmd[Channel.PITCH] = (
                            clamp(cfg.approach_kp * dist + cfg.approach_kd * ddist, -1, 1) * align
                        )
                        if dist < cfg.hover_dist and abs(ddist) < cfg.hover_speed:
                            if not land:
                                out.neutral()
                                return _done(ctx, tel, start, "hovering over objective", dist)
                            new_phase = Phase.DESCEND
                elif phase is Phase.DESCEND:
                    cmd[Channel.COLLECTIVE] = cfg.descend_collective if alt > cfg.flare_alt else -0.4
                    if blip is not None and dist is not None:
                        # PID position hold in body axes; the integral cancels steady wind drift
                        b = math.radians(blip.bearing_deg)
                        cmd[Channel.PITCH] = hold_fwd.step(dist * math.cos(b), dt)
                        cmd[Channel.ROLL] = hold_right.step(dist * math.sin(b), dt)
                    if alt <= cfg.landed_alt:
                        landed_count += 1
                        if landed_count >= cfg.landed_frames:
                            new_phase = Phase.LANDED
                    else:
                        landed_count = 0
                if new_phase is not phase:
                    phase = new_phase
                    tel.phases.append((round(now - start, 1), phase.value))
                    ctx.log(f"flight phase -> {phase.value}")
                if phase is Phase.LANDED:
                    out.neutral()
                    return _done(ctx, tel, start, "landed at objective", dist)
                out.apply(cmd)
                ctx.clock.sleep(dt)
        finally:
            out.neutral()

    return run_macro(ctx, "fly_to_objective", body)


def _done(
    ctx: MacroContext, tel: FlightTelemetry, start: float, detail: str, final_dist: float | None
) -> MacroResult:
    data: dict[str, Any] = {
        "seconds": round(ctx.clock.monotonic() - start, 1),
        "frames": tel.frames,
        "phases": tel.phases,
        "final_blip_distance_norm": None if final_dist is None else round(final_dist, 3),
    }
    return MacroResult(Outcome.OK, detail, Verification.UNVERIFIED, data)
