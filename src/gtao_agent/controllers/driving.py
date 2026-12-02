"""Ground driving controller: follow the minimap GPS route to the objective.

Perception inputs (per frame, minimap only): GPS route heading relative to facing,
objective blip, and map motion (for stuck detection).  Outputs steer/throttle/brake
through ``ControlOutput`` (analog on a gamepad, sigma-delta key pulses on keyboard).

Scope: route following + recovery from being stuck.  It does NOT avoid traffic or
pedestrians (no object detection yet) - see docs/LIMITATIONS.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from gtao_agent.actuation.control import DRIVING_MAP, Channel, ControlOutput
from gtao_agent.controllers.pid import PID, clamp, wrap_deg
from gtao_agent.macros.base import MacroContext, MacroError, MacroResult, Outcome, run_macro
from gtao_agent.perception import detectors as det
from gtao_agent.perception.minimap import MapMotion, find_objective_blip
from gtao_agent.status import Verification


@dataclass
class DriveConfig:
    control_hz: float = 15.0
    kp: float = 0.022  # steer per degree of heading error
    kd: float = 0.002
    cruise_throttle: float = 1.0
    turn_throttle: float = 0.35  # floor while turning hard
    slow_error_deg: float = 70.0  # throttle falls linearly to the floor at this heading error
    lookahead_ring: tuple[float, float] = (0.30, 0.48)  # far route ring (minimap half-size units)
    lookahead_free_deg: float = 25.0  # upcoming bend smaller than this: no slowdown
    lookahead_slow_deg: float = 60.0  # bend at which throttle reaches the floor
    arrive_dist_norm: float = 0.22  # blip distance (minimap half-size units) to call it arrived
    arrive_frames: int = 3
    route_lost_s: float = 4.0  # no route and no blip for this long => fail
    stuck_motion: float = 0.35  # mean abs grey diff below this while throttling => not moving
    stuck_s: float = 1.5
    reverse_s: float = 1.6
    max_unstuck: int = 3


@dataclass
class DriveTelemetry:
    frames: int = 0
    unstuck_maneuvers: int = 0
    max_abs_error: float = 0.0
    log: list[dict[str, Any]] = field(default_factory=list)


def drive_to_objective(
    ctx: MacroContext, timeout_s: float = 300.0, cfg: DriveConfig | None = None
) -> MacroResult:
    cfg = cfg or DriveConfig()
    out = ControlOutput(ctx.actuator, DRIVING_MAP)
    tel = DriveTelemetry()

    def body() -> MacroResult:
        layout = ctx.perception.layout
        pid = PID(cfg.kp, 0.0, cfg.kd)
        motion = MapMotion()
        dt = 1.0 / cfg.control_hz
        start = ctx.clock.monotonic()
        last_seen = start
        stuck_since: float | None = None
        arrived_count = 0
        try:
            while True:
                ctx.check_cancel()
                now = ctx.clock.monotonic()
                if now - start > timeout_s:
                    raise MacroError(Outcome.TIMEOUT, f"did not reach objective within {timeout_s:.0f}s")
                img = ctx.fresh_frame().image
                tel.frames += 1
                heading = det.gps_heading(img, layout)
                far = det.gps_heading(img, layout, ring=cfg.lookahead_ring, near_weighted=False)
                blip = find_objective_blip(img, layout)
                mv = motion.update(img, layout)

                if blip is not None and not blip.clamped and blip.distance_norm <= cfg.arrive_dist_norm:
                    arrived_count += 1
                    if arrived_count >= cfg.arrive_frames:
                        out.apply({Channel.THROTTLE: 0.0, Channel.STEER: 0.0, Channel.BRAKE: 1.0})
                        ctx.clock.sleep(0.8)
                        out.neutral()
                        return MacroResult(
                            Outcome.OK,
                            "arrived at objective blip",
                            Verification.UNVERIFIED,
                            _summary(tel, ctx.clock.monotonic() - start),
                        )
                else:
                    arrived_count = 0

                if heading is None and blip is not None:
                    heading = blip.bearing_deg  # no GPS route drawn: steer straight at the blip
                if heading is None:
                    if now - last_seen > cfg.route_lost_s:
                        raise MacroError(Outcome.FAILED, "lost GPS route and objective blip")
                    out.apply({Channel.THROTTLE: 0.0, Channel.STEER: 0.0, Channel.BRAKE: 0.3})
                    ctx.clock.sleep(dt)
                    continue
                last_seen = now
                err = wrap_deg(heading)
                tel.max_abs_error = max(tel.max_abs_error, abs(err))
                steer = pid.step(err, dt)
                throttle = _throttle(cfg, err, None if far is None else wrap_deg(far - heading))

                # stuck detection: throttling but the map is not moving
                if mv is not None and mv < cfg.stuck_motion and throttle > 0.2:
                    stuck_since = stuck_since if stuck_since is not None else now
                    if now - stuck_since >= cfg.stuck_s:
                        if tel.unstuck_maneuvers >= cfg.max_unstuck:
                            raise MacroError(Outcome.FAILED, "vehicle stuck; recovery attempts exhausted")
                        tel.unstuck_maneuvers += 1
                        ctx.log(f"stuck -> reversing (attempt {tel.unstuck_maneuvers})")
                        _reverse(ctx, out, -1.0 if err > 0 else 1.0, cfg.reverse_s, dt)
                        motion.reset()
                        pid.reset()
                        stuck_since = None
                        continue
                else:
                    stuck_since = None

                out.apply({Channel.STEER: steer, Channel.THROTTLE: throttle, Channel.BRAKE: 0.0})
                if len(tel.log) < 4000:
                    tel.log.append(
                        {
                            "t": round(now - start, 2),
                            "err": round(err, 1),
                            "steer": round(steer, 2),
                            "motion": None if mv is None else round(mv, 2),
                        }
                    )
                ctx.clock.sleep(dt)
        finally:
            out.neutral()

    return run_macro(ctx, "drive_to_objective", body)


def _throttle(cfg: DriveConfig, err: float, bend: float | None) -> float:
    """Full speed on straights; slow for the current heading error and the bend ahead."""
    span = cfg.cruise_throttle - cfg.turn_throttle
    t = cfg.cruise_throttle - span * min(1.0, abs(err) / cfg.slow_error_deg)
    if bend is not None and abs(bend) > cfg.lookahead_free_deg:
        k = min(1.0, (abs(bend) - cfg.lookahead_free_deg) / (cfg.lookahead_slow_deg - cfg.lookahead_free_deg))
        t = min(t, cfg.cruise_throttle - span * k)
    return clamp(t, cfg.turn_throttle, cfg.cruise_throttle)


def _reverse(ctx: MacroContext, out: ControlOutput, steer: float, seconds: float, dt: float) -> None:
    """Back up with the wheels turned *away* from the target so the nose swings toward it."""
    t_end = ctx.clock.monotonic() + seconds
    while ctx.clock.monotonic() < t_end:
        ctx.check_cancel()
        out.apply({Channel.THROTTLE: 0.0, Channel.BRAKE: 1.0, Channel.STEER: clamp(steer, -1, 1)})
        ctx.clock.sleep(dt)
    out.apply({Channel.THROTTLE: 0.0, Channel.BRAKE: 0.0, Channel.STEER: 0.0})


def _summary(tel: DriveTelemetry, seconds: float) -> dict[str, Any]:
    return {
        "seconds": round(seconds, 1),
        "frames": tel.frames,
        "unstuck_maneuvers": tel.unstuck_maneuvers,
        "max_abs_heading_error": round(tel.max_abs_error, 1),
    }
