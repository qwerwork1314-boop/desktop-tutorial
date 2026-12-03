"""Kinematic driving / helicopter simulators rendering a heading-up minimap.

SYNTHETIC test harness only: arcade physics loosely shaped like GTA vehicles, used to
close the loop perception -> controller -> actuation in CI.  Passing here shows the
controllers are stable against *this* model; tuning on the real game is still needed.

Inputs are read from a ``DryRunActuator`` (analog axes or key state), physics is
integrated lazily on every ``grab()`` from the elapsed clock time.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

import cv2
import numpy as np

from gtao_agent.actuation.dryrun import DryRunActuator
from gtao_agent.actuation.types import Axis, Key
from gtao_agent.capture.base import Frame, FrameSource, ImageBGR
from gtao_agent.perception.layout import HudLayout, PixelRect
from gtao_agent.status import Verification

PURPLE = (200, 60, 170)
YELLOW = (60, 200, 240)
WHITE = (240, 240, 240)
MAP_BG = (58, 66, 56)
GRID = (110, 116, 108)
WALL = (30, 30, 30)

Vec = tuple[float, float]


@dataclass
class Wall:
    x: float
    y: float
    r: float


class _MinimapSim(FrameSource):
    verification = Verification.SYNTHETIC_VERIFIED

    def __init__(
        self,
        now: Callable[[], float],
        backend: DryRunActuator,
        layout: HudLayout | None,
        meters_per_half: float,
        size: tuple[int, int],
        seed: int,
    ) -> None:
        self._now = now
        self.backend = backend
        self.layout = layout or HudLayout()
        self.size = size
        self.meters_per_half = meters_per_half
        self._last_t = now()
        self._frame_id = 0
        self._lock = threading.RLock()
        backend.pre_change.append(self._advance_locked)
        rng = np.random.default_rng(seed)
        self.landmarks = [(float(x), float(y)) for x, y in rng.uniform(-700, 700, (4000, 2))]
        self._lm = np.asarray(self.landmarks)
        self.x = self.y = 0.0
        self.heading = 0.0  # degrees clockwise from north (+y)

    # -- input helpers -------------------------------------------------------------
    def _pair(self, neg: Key, pos: Key) -> float:
        return (1.0 if self.backend.is_down(pos) else 0.0) - (1.0 if self.backend.is_down(neg) else 0.0)

    # -- geometry ------------------------------------------------------------------
    def _mm(self) -> tuple[PixelRect, float, float, float]:
        w, h = self.size
        r = self.layout.minimap.to_px(w, h)
        px = r.x + self.layout.minimap_player[0] * r.w
        py = r.y + self.layout.minimap_player[1] * r.h
        scale = (min(r.w, r.h) / 2) / self.meters_per_half  # px per metre
        return r, px, py, scale

    def to_screen(self, wx: float, wy: float) -> tuple[float, float]:
        _, px, py, scale = self._mm()
        dx, dy = wx - self.x, wy - self.y
        h = math.radians(self.heading)
        fwd = dx * math.sin(h) + dy * math.cos(h)
        right = dx * math.cos(h) - dy * math.sin(h)
        return px + right * scale, py - fwd * scale

    def _draw_base(self) -> tuple[ImageBGR, PixelRect]:
        w, h = self.size
        img = np.full((h, w, 3), 70, np.uint8)
        r, _, _, scale = self._mm()
        mm = np.zeros((r.h, r.w, 3), np.uint8)
        mm[:] = MAP_BG
        # landmark texture so the map visibly scrolls/rotates when moving; the 1400 m
        # tile repeats so long flights never leave the textured area
        _, px, py, _ = self._mm()
        d = (self._lm - (self.x, self.y) + 700.0) % 1400.0 - 700.0
        hd = math.radians(self.heading)
        fwd = d[:, 0] * math.sin(hd) + d[:, 1] * math.cos(hd)
        right = d[:, 0] * math.cos(hd) - d[:, 1] * math.sin(hd)
        sx, sy = px - r.x + right * scale, py - r.y - fwd * scale
        keep = (sx > -5) & (sx < r.w + 5) & (sy > -5) & (sy < r.h + 5)
        rad = max(2, round(2.0 * scale))
        for x, y in zip(np.round(sx[keep]).astype(int), np.round(sy[keep]).astype(int), strict=True):
            cv2.circle(mm, (int(x), int(y)), rad, GRID, -1)
        img[r.y : r.y2, r.x : r.x2] = mm
        return img, r

    def _finish(self, img: ImageBGR, r: PixelRect) -> Frame:
        _, px, py, _ = self._mm()
        cv2.fillPoly(img, [np.array([(px, py - 7), (px - 5, py + 5), (px + 5, py + 5)], np.int32)], WHITE)
        # health bar so the HUD reads as visible
        hb = self.layout.health.rect.to_px(*self.size)
        cv2.rectangle(img, (hb.x, hb.y), (hb.x2 - 1, hb.y2 - 1), self.layout.health.filled_bgr[0], -1)
        self._frame_id += 1
        return Frame(img, self._now(), self._frame_id, self.name)

    def _clip_draw(self, img: ImageBGR, r: PixelRect, draw: Callable[[ImageBGR], None]) -> None:
        """Draw onto a minimap-sized layer so nothing spills outside the radar."""
        layer = img[r.y : r.y2, r.x : r.x2].copy()
        full = np.zeros_like(img)
        full[r.y : r.y2, r.x : r.x2] = layer
        draw(full)
        img[r.y : r.y2, r.x : r.x2] = full[r.y : r.y2, r.x : r.x2]

    def _blip(self, img: ImageBGR, r: PixelRect, tx: float, ty: float, radius_px: int) -> None:
        """Draw the objective blip; out-of-range targets are pinned to the radar edge
        along the true bearing (vector scaled to fit), as a heading-up radar does."""
        _, px, py, _ = self._mm()
        sx, sy = self.to_screen(tx, ty)
        m = 0.045 * min(r.w, r.h)  # pinned blips sit inside the detector's edge margin
        dx, dy = sx - px, sy - py
        limits = []
        if dx > 0:
            limits.append((r.x2 - m - px) / dx)
        elif dx < 0:
            limits.append((r.x + m - px) / dx)
        if dy > 0:
            limits.append((r.y2 - m - py) / dy)
        elif dy < 0:
            limits.append((r.y + m - py) / dy)
        k = min([1.0, *limits])
        cv2.circle(img, (round(px + dx * k), round(py + dy * k)), radius_px, YELLOW, -1, cv2.LINE_AA)

    def _advance_locked(self) -> None:
        with self._lock:
            self._advance()

    def _advance(self) -> None:
        now = self._now()
        dt_total = max(0.0, now - self._last_t)
        self._last_t = now
        steps = max(1, math.ceil(dt_total / 0.02))
        for _ in range(steps):
            self.step(dt_total / steps)

    def step(self, dt: float) -> None:  # pragma: no cover - overridden
        raise NotImplementedError


class DrivingSim(_MinimapSim):
    """Bicycle-model car following a purple GPS route to a yellow destination blip."""

    name = "sim_drive"

    def __init__(
        self,
        now: Callable[[], float],
        backend: DryRunActuator,
        route: list[Vec],
        layout: HudLayout | None = None,
        walls: list[Wall] | None = None,
        start_heading: float = 0.0,
        size: tuple[int, int] = (1920, 1080),
        seed: int = 0,
        grip: float | None = None,
        start: Vec | None = None,
        power: float = 7.0,
        drag: float = 0.35,
        max_speed: float = 28.0,
    ) -> None:
        """``grip`` (m/s^2, opt-in) caps lateral acceleration: above the speed a corner
        allows, the car understeers onto a wider arc, so corners must be braked for.
        ``None`` keeps the original arcade model (turn radius independent of speed)."""
        super().__init__(now, backend, layout, meters_per_half=60.0, size=size, seed=seed)
        self.route = route
        self.walls = walls or []
        self.grip = grip
        self.power, self.drag, self.max_speed = power, drag, max_speed
        self.x, self.y = start if start is not None else route[0]
        self.heading = start_heading
        self.speed = 0.0
        self.max_speed_seen = 0.0
        self.collisions = 0
        #: mission simulators hide the GPS route / blip when no destination is set
        self.show_route = True
        self.show_blip = True
        self.path: list[Vec] = [(self.x, self.y)]
        self.speed_log: list[tuple[float, float, float]] = []  # (x, y, speed)

    def controls(self) -> tuple[float, float, float]:
        b = self.backend
        if b.supports_analog:
            return b.axis(Axis.LEFT_X), b.axis(Axis.RIGHT_TRIGGER), b.axis(Axis.LEFT_TRIGGER)
        return (
            self._pair(Key.VEH_LEFT, Key.VEH_RIGHT),
            1.0 if b.is_down(Key.VEH_ACCEL) else 0.0,
            1.0 if b.is_down(Key.VEH_BRAKE) else 0.0,
        )

    def step(self, dt: float) -> None:
        steer, throttle, brake = self.controls()
        if brake > 0 and self.speed > 0.5:
            self.speed -= 12.0 * brake * dt
        elif brake > 0:
            self.speed = max(-5.0, self.speed - 4.0 * brake * dt)  # reverse
        self.speed += self.power * throttle * dt
        self.speed -= self.drag * self.speed * dt + (
            0.5 * math.copysign(1, self.speed) * dt if abs(self.speed) > 0.1 else 0
        )
        self.speed = max(-5.0, min(self.max_speed, self.speed))
        angle = math.radians(32.0) * max(-1.0, min(1.0, steer))
        curvature = math.tan(angle) / 2.8
        if self.grip is not None and abs(self.speed) > 1.0:
            k_max = self.grip / (self.speed * self.speed)
            if abs(curvature) > k_max:  # understeer: tyres saturate, arc widens, speed scrubs
                curvature = math.copysign(k_max, curvature)
                self.speed -= math.copysign(1.5 * dt, self.speed)
        heading = (self.heading + math.degrees(self.speed * curvature) * dt) % 360
        h = math.radians(heading)
        nx, ny = self.x + self.speed * math.sin(h) * dt, self.y + self.speed * math.cos(h) * dt
        if any(math.hypot(nx - w.x, ny - w.y) < w.r for w in self.walls):
            if abs(self.speed) > 0.5:
                self.collisions += 1
            self.speed = 0.0
            return
        self.x, self.y, self.heading = nx, ny, heading
        self.max_speed_seen = max(self.max_speed_seen, self.speed)
        if not self.path or math.hypot(self.x - self.path[-1][0], self.y - self.path[-1][1]) > 1.0:
            self.path.append((self.x, self.y))
            self.speed_log.append((self.x, self.y, self.speed))

    @property
    def distance_to_goal(self) -> float:
        gx, gy = self.route[-1]
        return math.hypot(self.x - gx, self.y - gy)

    def _remaining_route(self) -> list[Vec]:
        best_i, best_d, best_p = 0, float("inf"), self.route[0]
        for i in range(len(self.route) - 1):
            (ax, ay), (bx, by) = self.route[i], self.route[i + 1]
            vx, vy = bx - ax, by - ay
            L2 = vx * vx + vy * vy or 1e-9
            t = max(0.0, min(1.0, ((self.x - ax) * vx + (self.y - ay) * vy) / L2))
            p = (ax + t * vx, ay + t * vy)
            d = math.hypot(self.x - p[0], self.y - p[1])
            if d < best_d:
                best_i, best_d, best_p = i, d, p
        return [(self.x, self.y), best_p, *self.route[best_i + 1 :]]

    def grab(self) -> Frame | None:
        with self._lock:
            self._advance()
            img, r = self._draw_base()

            def draw(layer: ImageBGR) -> None:
                for w in self.walls:
                    sx, sy = self.to_screen(w.x, w.y)
                    cv2.circle(layer, (round(sx), round(sy)), max(2, round(w.r * self._mm()[3])), WALL, -1)
                if self.show_route and self.distance_to_goal > 6.0:
                    pts = np.array([self.to_screen(*p) for p in self._remaining_route()], np.int32)
                    cv2.polylines(layer, [pts], False, PURPLE, 4, cv2.LINE_AA)

            self._clip_draw(img, r, draw)
            if self.show_blip:
                self._blip(img, r, *self.route[-1], radius_px=7)
            return self._finish(img, r)


class HeliSim(_MinimapSim):
    """Arcade helicopter with an altimeter bar and a yellow landing blip."""

    name = "sim_heli"
    max_alt_m = 300.0

    def __init__(
        self,
        now: Callable[[], float],
        backend: DryRunActuator,
        target: Vec,
        layout: HudLayout | None = None,
        start: Vec = (0.0, 0.0),
        start_heading: float = 0.0,
        wind: Vec = (0.0, 0.0),
        size: tuple[int, int] = (1920, 1080),
        seed: int = 0,
        gust: float = 0.0,
    ) -> None:
        """``gust`` (m/s, opt-in) adds a slowly rotating wind component on top of ``wind``."""
        super().__init__(now, backend, layout, meters_per_half=200.0, size=size, seed=seed)
        self.target = target
        self.x, self.y = start
        self.heading = start_heading
        self.alt = 0.0
        self.vf = self.vr = 0.0  # body-frame velocities (m/s)
        self.wind = wind
        self.gust = gust
        self._t = 0.0
        self.trace: list[tuple[float, float, float]] = []
        self.show_blip = True

    def controls(self) -> dict[str, float]:
        b = self.backend
        yaw = self._pair(Key.HELI_YAW_LEFT, Key.HELI_YAW_RIGHT)
        if b.supports_analog:
            return {
                "coll": b.axis(Axis.RIGHT_TRIGGER) - b.axis(Axis.LEFT_TRIGGER),
                "yaw": yaw,
                "pitch": b.axis(Axis.LEFT_Y),
                "roll": b.axis(Axis.LEFT_X),
            }
        return {
            "coll": self._pair(Key.HELI_DOWN, Key.HELI_UP),
            "yaw": yaw,
            "pitch": self._pair(Key.HELI_PITCH_BACK, Key.HELI_PITCH_FWD),
            "roll": self._pair(Key.HELI_ROLL_LEFT, Key.HELI_ROLL_RIGHT),
        }

    def step(self, dt: float) -> None:
        c = self.controls()
        self.alt = max(0.0, min(self.max_alt_m, self.alt + 9.0 * c["coll"] * dt))
        airborne = self.alt > 0.3
        if airborne:
            self.heading = (self.heading + 75.0 * c["yaw"] * dt) % 360
            self.vf += (11.0 * c["pitch"] - 0.55 * self.vf) * dt
            self.vr += (8.0 * c["roll"] - 0.55 * self.vr) * dt
        else:
            self.vf = self.vr = 0.0
        h = math.radians(self.heading)
        self._t += dt
        wx, wy = self.wind if airborne else (0.0, 0.0)
        if airborne and self.gust:
            wx += self.gust * math.sin(0.21 * self._t)
            wy += self.gust * math.cos(0.13 * self._t + 1.0)
        self.x += (self.vf * math.sin(h) + self.vr * math.cos(h) + wx) * dt
        self.y += (self.vf * math.cos(h) - self.vr * math.sin(h) + wy) * dt
        self.trace.append((self.x, self.y, self.alt))

    @property
    def distance_to_target(self) -> float:
        return math.hypot(self.x - self.target[0], self.y - self.target[1])

    def grab(self) -> Frame | None:
        with self._lock:
            self._advance()
            img, r = self._draw_base()
            if self.show_blip:
                self._blip(img, r, *self.target, radius_px=8)
            # altimeter (drawn on top of blips): dark bar on the radar's left edge, white marker
            a = self.layout.altimeter.to_px(r.w, r.h)
            cv2.rectangle(img, (r.x + a.x, r.y + a.y), (r.x + a.x2 - 1, r.y + a.y2 - 1), (25, 25, 25), -1)
            frac = self.alt / self.max_alt_m
            my = r.y + a.y + round((1 - frac) * (a.h - 1))
            cv2.rectangle(
                img, (r.x + a.x, max(r.y, my - 1)), (r.x + a.x2 - 1, min(r.y2 - 1, my + 1)), WHITE, -1
            )
            return self._finish(img, r)


@dataclass
class DriveScenario:
    route: list[Vec]
    walls: list[Wall] = field(default_factory=list)
    start_heading: float = 0.0


def demo_route() -> DriveScenario:
    """An L-shaped route with a gentle S-bend: ~330 m."""
    return DriveScenario(route=[(0, 0), (0, 120), (40, 170), (40, 220), (160, 220)])
