"""Ground driving controller: follow the minimap GPS route to the objective.

Perception inputs (per frame, minimap only):

* GPS route heading near the player (steering), and the route line traced outward
  (``trace_route``) to find each corner ahead and its distance;
* the objective blip (arrival, and steering when no route is drawn);
* radar scroll speed (``MapFlow``, radar half-sizes per second) for corner braking;
* map motion (stuck detection).

Speed policy: every frame a *target speed* is derived from every corner seen ahead
(corner speed plus the braking distance still available), from the distance to the
destination blip and from an optional cap; the
controller throttles below it and brakes above it.  Without a speed reading (start
of the drive, radar hidden) it falls back to the throttle-only policy of earlier
versions.  Outputs go through ``ControlOutput`` (analog on a gamepad, sigma-delta
key pulses on keyboard).

Scope: route following, corner braking, rejoining the route, recovery from being
stuck.  It does NOT avoid traffic or pedestrians (no object detection) - see
docs/LIMITATIONS.md.  Speeds are in radar units and were tuned on the simulator only.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Any

from gtao_agent.actuation.control import DRIVING_MAP, Channel, ControlOutput
from gtao_agent.controllers.pid import PID, clamp, wrap_deg
from gtao_agent.macros.base import MacroContext, MacroError, MacroResult, Outcome, run_macro
from gtao_agent.perception import detectors as det
from gtao_agent.perception.minimap import MapFlow, MapMotion, find_objective_blip, trace_route
from gtao_agent.status import Verification


@dataclass
class DriveConfig:
    control_hz: float = 15.0
    kp: float = 0.022  # steer per degree of heading error
    kd: float = 0.002
    cruise_throttle: float = 1.0
    turn_throttle: float = 0.35  # floor while turning hard
    slow_error_deg: float = 70.0  # throttle falls linearly to the floor at this heading error
    lookahead_ring: tuple[float, float] = (0.30, 0.48)  # bend ring for the throttle-only fallback
    lookahead_free_deg: float = 25.0  # upcoming bend smaller than this: no slowdown
    lookahead_slow_deg: float = 60.0  # bend at which throttle reaches the floor
    # -- speed-aware corner braking (radar half-sizes per second; tuned on the sim) ----
    corner_braking: bool = True
    #: the closest a corner can be measured is ~0.24 half-sizes (tracer start + window),
    #: so a corner reported that close is already being driven through
    corner_margin: float = 0.20
    #: (local turn degrees as measured by ``RouteTrace.corners``, target speed) pairs,
    #: linearly interpolated; turns below the first entry are unlimited
    #: measured turns read ~15-20% low (window smoothing), so 62 here is a ~75 deg corner;
    #: speeds follow v = sqrt(grip * radius) for a road ~18 m wide at 0.8 g (simulator)
    corner_speeds: tuple[tuple[float, float], ...] = (
        (20.0, 0.55),
        (37.0, 0.37),
        (52.0, 0.26),
        (62.0, 0.21),
        (75.0, 0.18),
        (120.0, 0.14),
    )
    corner_scale: float = 1.0  # multiplies every corner speed (presets)
    #: keyboard steering is pulsed (sigma-delta) and lags; on a digital backend corner
    #: speeds and planned deceleration are scaled by this (sim: 5 -> 0 collisions)
    keyboard_scale: float = 0.8
    max_speed: float | None = None  # hard cap, radar half-sizes per second
    decel: float = 0.16  # deceleration the plan may rely on (half-sizes / s^2)
    brake_decel_full: float = 0.20  # deceleration at full brake (calibrate per game/vehicle)
    arrive_speed: float = 0.18  # target speed when reaching the stop distance (the final stop brakes hard)
    stop_dist_norm: float = 0.06  # plan to be at arrive_speed this close to the blip
    arrive_close_norm: float = 0.11  # with a speed reading: arrived once this close
    speed_hysteresis: float = 0.02
    arrive_dist_norm: float = 0.22  # blip distance (minimap half-size units) to call it arrived
    arrive_frames: int = 3
    route_lost_s: float = 4.0  # no route and no blip for this long => fail
    stuck_motion: float = 0.35  # mean abs grey diff below this while throttling => not moving
    stuck_s: float = 1.5
    reverse_s: float = 1.6
    max_unstuck: int = 3

    # -- presets -------------------------------------------------------------------------
    @classmethod
    def fast(cls) -> DriveConfig:
        """Higher corner speeds and later braking.  ~3% quicker over the scenario suite
        but the margin is thin: in one tuning revision it hit the sports-hairpin walls
        where ``balanced`` stayed clean, so it is not the default."""
        return cls(corner_scale=1.15, decel=0.18)

    @classmethod
    def balanced(cls) -> DriveConfig:
        return cls()

    @classmethod
    def conservative(cls) -> DriveConfig:
        """Lower speeds everywhere and earlier braking: for first runs on the real game."""
        return cls(cruise_throttle=0.85, corner_scale=0.8, decel=0.12, max_speed=0.45, arrive_speed=0.10)

    @classmethod
    def legacy(cls) -> DriveConfig:
        """The throttle-only policy of earlier versions (no speed reading, no braking)."""
        return cls(corner_braking=False)

    @classmethod
    def preset(cls, name: str) -> DriveConfig:
        presets = {
            "fast": cls.fast,
            "balanced": cls.balanced,
            "conservative": cls.conservative,
            "legacy": cls.legacy,
        }
        if name not in presets:
            raise ValueError(f"unknown drive preset {name!r} (choose from {sorted(presets)})")
        return presets[name]()

    def with_(self, **changes: Any) -> DriveConfig:
        return replace(self, **changes)


@dataclass
class DriveTelemetry:
    frames: int = 0
    unstuck_maneuvers: int = 0
    max_abs_error: float = 0.0
    brake_frames: int = 0
    max_speed_seen: float = 0.0
    log: list[dict[str, Any]] = field(default_factory=list)


def drive_to_objective(
    ctx: MacroContext, timeout_s: float = 300.0, cfg: DriveConfig | None = None
) -> MacroResult:
    cfg = cfg or DriveConfig()
    out = ControlOutput(ctx.actuator, DRIVING_MAP)
    if not out.analog and cfg.keyboard_scale != 1.0:
        cfg = cfg.with_(
            corner_scale=cfg.corner_scale * cfg.keyboard_scale,
            decel=cfg.decel * cfg.keyboard_scale,
            keyboard_scale=1.0,
        )
    tel = DriveTelemetry()

    def body() -> MacroResult:
        layout = ctx.perception.layout
        pid = PID(cfg.kp, 0.0, cfg.kd)
        motion = MapMotion()
        flow = MapFlow()
        dt = 1.0 / cfg.control_hz
        start = ctx.clock.monotonic()
        last_seen = start
        stuck_since: float | None = None
        arrived_count = 0
        braking = False
        last_blip_dist: float | None = None
        try:
            while True:
                ctx.check_cancel()
                now = ctx.clock.monotonic()
                if now - start > timeout_s:
                    raise MacroError(Outcome.TIMEOUT, f"did not reach objective within {timeout_s:.0f}s")
                frame = ctx.fresh_frame()
                img = frame.image
                tel.frames += 1
                heading = det.gps_heading(img, layout)
                blip = find_objective_blip(img, layout)
                mv = motion.update(img, layout)
                speed = flow.update(img, layout, frame.t) if cfg.corner_braking else None
                if speed is not None:
                    tel.max_speed_seen = max(tel.max_speed_seen, speed)

                near_blip = (
                    blip is not None and not blip.clamped and blip.distance_norm <= cfg.arrive_dist_norm
                )
                if near_blip and speed is not None and blip is not None:
                    # with a speed reading: crawl in until close (or level with it), don't stop short
                    near_blip = blip.distance_norm <= cfg.arrive_close_norm or abs(blip.bearing_deg) > 70
                if (
                    blip is None
                    and last_blip_dist is not None
                    and last_blip_dist <= cfg.arrive_close_norm + 0.04
                ):
                    near_blip = True  # the player arrow is drawn over the blip when on top of it
                if blip is not None:
                    last_blip_dist = None if blip.clamped else blip.distance_norm
                if near_blip:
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

                brake = 0.0
                if cfg.corner_braking and speed is not None:
                    route = trace_route(img, layout)
                    dist = None if blip is None or blip.clamped else blip.distance_norm
                    target, need = speed_plan(cfg, route.corners() if route else [], dist, err, speed)
                    if speed > 0.06 and (need > 0.5 * cfg.decel or (braking and need > 0.0)):
                        # brake as hard as the most demanding constraint requires
                        braking = True
                        brake = clamp(need / cfg.brake_decel_full, 0.3, 1.0)
                        throttle = 0.0
                        tel.brake_frames += 1
                    elif speed > target + cfg.speed_hysteresis:
                        braking = False
                        throttle = 0.0  # coast down to the target
                    else:
                        braking = False
                        throttle = _throttle(cfg, err, None)
                        if speed > target * 0.9:  # close to the limit: hold speed, don't push
                            throttle = min(throttle, 0.45)
                else:
                    far_legacy = det.gps_heading(img, layout, ring=cfg.lookahead_ring, near_weighted=False)
                    throttle = _throttle(
                        cfg, err, None if far_legacy is None else wrap_deg(far_legacy - heading)
                    )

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
                        flow.reset()
                        pid.reset()
                        stuck_since = None
                        continue
                else:
                    stuck_since = None

                out.apply({Channel.STEER: steer, Channel.THROTTLE: throttle, Channel.BRAKE: brake})
                if len(tel.log) < 4000:
                    tel.log.append(
                        {
                            "t": round(now - start, 2),
                            "err": round(err, 1),
                            "steer": round(steer, 2),
                            "speed": None if speed is None else round(speed, 3),
                            "brake": round(brake, 2),
                            "motion": None if mv is None else round(mv, 2),
                        }
                    )
                ctx.clock.sleep(dt)
        finally:
            out.neutral()

    return run_macro(ctx, "drive_to_objective", body)


def _corner_speed(cfg: DriveConfig, bend: float) -> float:
    pts = cfg.corner_speeds
    b = abs(bend)
    if b <= pts[0][0]:
        return math.inf
    for (b0, v0), (b1, v1) in zip(pts, pts[1:], strict=False):
        if b <= b1:
            return (v0 + (v1 - v0) * (b - b0) / (b1 - b0)) * cfg.corner_scale
    return pts[-1][1] * cfg.corner_scale


def speed_plan(
    cfg: DriveConfig,
    corners: list[tuple[float, float]],
    blip_dist: float | None,
    err: float,
    speed: float,
) -> tuple[float, float]:
    """Return (target speed, required deceleration) in radar units.

    The target is the highest speed from which the plan's deceleration still reaches
    every visible corner's speed (``(distance, turn)`` pairs), the destination blip's
    stop speed, and a speed suited to the current heading error.  The required
    deceleration is the hardest braking any of those constraints needs right now.
    """
    target = cfg.max_speed if cfg.max_speed is not None else math.inf
    need = 0.0
    limits: list[tuple[float, float]] = []  # (speed to reach, distance available)
    for dist, turn in corners:
        v = _corner_speed(cfg, turn)
        if math.isfinite(v):
            limits.append((v, max(0.0, dist - cfg.corner_margin)))
    if blip_dist is not None:
        limits.append((cfg.arrive_speed, max(0.0, blip_dist - cfg.stop_dist_norm)))
    v_err = _corner_speed(cfg, err)  # already pointing the wrong way: slow down now
    if math.isfinite(v_err):
        limits.append((v_err, 0.05))
    for v, d in limits:
        target = min(target, math.sqrt(v * v + 2 * cfg.decel * d))
        if speed > v:
            need = max(need, (speed * speed - v * v) / (2 * max(d, 0.03)))
    if cfg.max_speed is not None and speed > cfg.max_speed:
        need = max(need, cfg.decel)
    return max(target, 0.06), need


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
        "brake_frames": tel.brake_frames,
        "max_radar_speed": round(tel.max_speed_seen, 3),
    }
