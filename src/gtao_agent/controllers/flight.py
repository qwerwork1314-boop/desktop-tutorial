"""Helicopter point-to-blip flight controller (Sparrow / generic heli).

Phases: TAKEOFF -> CRUISE (yaw onto the blip bearing, hold altitude, pitch forward)
-> APPROACH (slow down as the blip nears the player arrow) -> DESCEND (hold position
over the blip, lower collective) -> LANDED.

Inputs: minimap objective blip (bearing/distance) and the aircraft altimeter on the
minimap edge.  Near the blip the player arrow covers it (first partly, which biases the
centroid outward, then completely); from then on the blip's offset is dead-reckoned
from the radar's own scroll (``MapFlow.shift``) and the position hold works on that
estimate, so the final metres of the landing are not flown blind.  Landing-zone *safety* detection (slopes, water, buildings) is NOT
implemented; the controller descends vertically onto the blip position.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from gtao_agent.actuation.control import HELI_MAP, Channel, ControlOutput
from gtao_agent.controllers.pid import PID, clamp
from gtao_agent.macros.base import MacroContext, MacroError, MacroResult, Outcome, run_macro
from gtao_agent.perception.minimap import Blip, MapFlow, find_objective_blip, read_altimeter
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
    position_kp: float = 7.0
    position_ki: float = 0.8
    position_kd: float = 3.5
    landed_alt: float = 0.006
    landed_frames: int = 8
    lost_blip_s: float = 5.0
    lost_alt_s: float = 2.0
    #: inside this distance the approach switches from "brake + cancel drift" to the full
    #: PID position hold (its integrals cancel steady wind)
    yaw_hold_dist: float = 0.15
    hover_frames: int = 8  # frames inside hover_dist (and slower than hover_speed) before descending
    hold_limit: float = 0.6  # max pitch/roll used by the position hold
    hold_i_zone: float = 0.08  # the hold integrates (wind) only this close to the blip
    descend_dist: float = 1.5  # descent rate tapers to zero at this many hover_dists off the blip
    lateral_kp: float = 3.0  # roll per half-size of sideways offset while still approaching
    lateral_kd: float = 2.0
    #: a blip whose visible area is below this fraction of its unobstructed area is
    #: partly under the player arrow: its position is not trusted
    occluded_area_frac: float = 0.93

    @classmethod
    def fast(cls) -> FlightConfig:
        return cls(descend_collective=-1.0, approach_dist=0.40, hover_frames=6)

    @classmethod
    def balanced(cls) -> FlightConfig:
        return cls()

    @classmethod
    def conservative(cls) -> FlightConfig:
        """Slower cruise and descent, longer settle over the blip: first real-game runs."""
        return cls(
            cruise_pitch=0.8, descend_collective=-0.6, flare_alt=0.09, hover_frames=15, approach_dist=0.55
        )

    @classmethod
    def preset(cls, name: str) -> FlightConfig:
        presets = {"fast": cls.fast, "balanced": cls.balanced, "conservative": cls.conservative}
        if name not in presets:
            raise ValueError(f"unknown flight preset {name!r} (choose from {sorted(presets)})")
        return presets[name]()


@dataclass
class FlightTelemetry:
    phases: list[tuple[float, str]] = field(default_factory=list)
    frames: int = 0
    dead_reckoned: int = 0  # frames where the blip offset came from the radar scroll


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
        hover_count = 0
        lim = cfg.hold_limit
        gains = (cfg.position_kp, cfg.position_ki, cfg.position_kd, -lim, lim)
        hold_fwd = PID(*gains, i_limit=0.4, i_zone=cfg.hold_i_zone)
        hold_right = PID(*gains, i_limit=0.4, i_zone=cfg.hold_i_zone)
        side = PID(cfg.lateral_kp, 0.0, cfg.lateral_kd, -lim, lim)
        history: deque[tuple[float, tuple[float, float]]] = deque()
        flow = MapFlow()
        full_area = 0.0  # unobstructed blip area, learnt while the blip is well clear of the arrow
        #: estimated blip offset from the arrow, (right, down) in radar half-sizes
        est: tuple[float, float] | None = None
        last_shift = (0.0, 0.0)
        flow_lost = 0  # consecutive frames without a radar-scroll measurement
        tel.dead_reckoned = 0

        def hold(cmd: dict[Channel, float]) -> None:
            """Body-axis position hold over the (estimated) blip: forward = pitch, right = roll."""
            if est is None:
                return
            cmd[Channel.PITCH] = hold_fwd.step(-est[1], dt)
            cmd[Channel.ROLL] = hold_right.step(est[0], dt)

        def drift_speed(now: float) -> float:
            """|d est / dt| over the last ~0.5 s (pixel quantisation averages out)."""
            if est is None:
                return math.inf
            history.append((now, est))
            while len(history) > 2 and now - history[0][0] > 0.5:
                history.popleft()
            (t0, e0) = history[0]
            span = now - t0
            return math.inf if span < 0.3 else math.hypot(est[0] - e0[0], est[1] - e0[1]) / span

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
                flow.update(img, layout, now)
                flow_lost = 0 if flow.shift is not None else flow_lost + 1
                # without radar scroll (featureless radar, e.g. over water) a partly
                # covered blip, biased by a few metres, beats a stale estimate
                trusted = (
                    blip is not None
                    and not blip.clamped
                    and (
                        full_area == 0.0 or blip.area >= cfg.occluded_area_frac * full_area or flow_lost >= 3
                    )
                )
                if blip is not None and not blip.clamped and blip.distance_norm > 0.25:
                    full_area = max(full_area, blip.area)
                if trusted and blip is not None:
                    b = math.radians(blip.bearing_deg)
                    est = (blip.distance_norm * math.sin(b), -blip.distance_norm * math.cos(b))
                elif est is not None and phase in (Phase.APPROACH, Phase.DESCEND):
                    # blip (partly) under the arrow: carry the last good offset along
                    # with the radar scroll (the previous frame's scroll if this frame's
                    # correlation is weak).  No yaw while doing this: a rotating radar
                    # would invalidate the estimate.
                    if flow_lost < 3:
                        shift = flow.shift if flow.shift is not None else last_shift
                        est = (est[0] + shift[0], est[1] + shift[1])
                        tel.dead_reckoned += 1
                    elif blip is None and math.hypot(*est) < 2 * cfg.hover_dist:
                        # no radar scroll at all and the blip vanished right next to the
                        # arrow: it is under it (the original, less precise assumption)
                        est = (0.0, 0.0)
                    d = math.hypot(*est)
                    blip = Blip(
                        (math.degrees(math.atan2(est[0], -est[1])) + 180) % 360 - 180, d, False, (0, 0)
                    )
                if flow.shift is not None:
                    last_shift = flow.shift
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
                elif phase is Phase.CRUISE and blip is not None:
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
                elif phase is Phase.APPROACH and blip is not None:
                    cmd[Channel.COLLECTIVE] = hold_alt
                    # no yaw from here on: a rotating radar would invalidate the
                    # dead-reckoned offset, and a helicopter can translate sideways
                    if dist is not None and dist > cfg.yaw_hold_dist and est is not None:
                        # still closing in: brake on distance + closing rate (forward)
                        # and cancel sideways drift (crosswind) with roll
                        fwd = -est[1]
                        cmd[Channel.PITCH] = clamp(cfg.approach_kp * fwd + cfg.approach_kd * ddist, -1, 1)
                        cmd[Channel.ROLL] = side.step(est[0], dt)
                    else:
                        hold(cmd)
                    slow = drift_speed(now) < cfg.hover_speed
                    near = dist is not None and dist < cfg.hover_dist
                    hover_count = hover_count + 1 if near and slow else 0
                    if hover_count >= cfg.hover_frames:
                        if not land:
                            out.neutral()
                            return _done(ctx, tel, start, "hovering over objective", dist)
                        new_phase = Phase.DESCEND
                elif phase is Phase.DESCEND:
                    if alt > cfg.flare_alt:
                        # descend only while over the blip: blown off target, stop
                        # sinking and let the hold bring it back first
                        off = 0.0 if dist is None else dist / (cfg.descend_dist * cfg.hover_dist)
                        cmd[Channel.COLLECTIVE] = cfg.descend_collective * clamp(1.0 - off, 0.0, 1.0)
                    else:
                        cmd[Channel.COLLECTIVE] = -0.4
                    hold(cmd)  # integrals carry over from the approach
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
        "dead_reckoned_frames": tel.dead_reckoned,
        "phases": tel.phases,
        "final_blip_distance_norm": None if final_dist is None else round(final_dist, 3),
    }
    return MacroResult(Outcome.OK, detail, Verification.UNVERIFIED, data)
