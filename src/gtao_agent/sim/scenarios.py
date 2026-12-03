"""Deterministic SYNTHETIC scenario sets for controller validation and benchmarks.

Everything here is generated from fixed seeds, so the same list of cases can be run
against two different commits and compared one-to-one.  These are tests of the
controllers against *our* simulators, not of GTA's handling.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from gtao_agent.sim.vehicle_sim import Vec, Wall, demo_route

ROAD_HALF_WIDTH = 9.0  # metres: walls sit this far from the route centre line
GRIP = 8.0  # m/s^2 lateral grip for the "realistic" cases (~0.8 g)
#: default arcade car tops out near 18 m/s; the sports profile reaches ~38 m/s, where
#: an 8 m/s^2 grip limit makes every sharp corner a braking problem
SPORTS = (10.0, 0.25, 45.0)


@dataclass(frozen=True)
class DriveCase:
    name: str
    route: list[Vec]
    walls: list[Wall] = field(default_factory=list)
    start_heading: float = 0.0
    start: Vec | None = None
    grip: float | None = None
    timeout_s: float = 180.0
    #: car profile: (power m/s^2 at full throttle, drag 1/s, top speed m/s)
    car: tuple[float, float, float] = (7.0, 0.35, 28.0)


@dataclass(frozen=True)
class HeliCase:
    name: str
    target: Vec
    start_heading: float = 0.0
    wind: Vec = (0.0, 0.0)
    gust: float = 0.0
    timeout_s: float = 300.0


def _seg_dist(p: Vec, a: Vec, b: Vec) -> float:
    vx, vy = b[0] - a[0], b[1] - a[1]
    L2 = vx * vx + vy * vy or 1e-9
    t = max(0.0, min(1.0, ((p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / L2))
    return math.hypot(p[0] - a[0] - t * vx, p[1] - a[1] - t * vy)


def route_distance(p: Vec, route: list[Vec]) -> float:
    return min(_seg_dist(p, route[i], route[i + 1]) for i in range(len(route) - 1))


def heading_of(a: Vec, b: Vec) -> float:
    """Compass heading (deg, clockwise from +y) from a to b."""
    return math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 360


def corner_walls(route: list[Vec], half_width: float = ROAD_HALF_WIDTH, radius: float = 2.5) -> list[Wall]:
    """Walls around each interior corner, just outside the road: overshooting a corner
    (too fast for the grip) ends in a collision instead of a silent wide line."""
    walls: list[Wall] = []
    for px, py in route[1:-1]:
        for ring in (half_width + radius + 0.5, half_width + radius + 5.5):
            for k in range(24):
                a = 2 * math.pi * k / 24
                c = (px + ring * math.sin(a), py + ring * math.cos(a))
                if route_distance(c, route) < half_width + radius:
                    continue  # would block the road itself
                if any(math.hypot(c[0] - w.x, c[1] - w.y) < radius * 1.6 for w in walls):
                    continue
                walls.append(Wall(c[0], c[1], radius))
    return walls


def _random_route(rng: np.random.Generator, min_gap: float) -> list[Vec]:
    for _ in range(200):
        pts: list[Vec] = [(0.0, 0.0)]
        heading = float(rng.uniform(0, 360))
        for i in range(int(rng.integers(4, 7))):
            if i > 0:
                heading += float(rng.choice([-1, 1]) * rng.uniform(20, 120))
            length = float(rng.uniform(45, 140))
            h = math.radians(heading)
            x, y = pts[-1]
            pts.append((x + length * math.sin(h), y + length * math.cos(h)))
        ok = True
        for i in range(len(pts) - 1):  # non-adjacent segments must stay well apart
            for j in range(i + 2, len(pts) - 1):
                samples = [
                    (pts[j][0] + t * (pts[j + 1][0] - pts[j][0]), pts[j][1] + t * (pts[j + 1][1] - pts[j][1]))
                    for t in np.linspace(0, 1, 12)
                ]
                if min(_seg_dist(s, pts[i], pts[i + 1]) for s in samples) < min_gap:
                    ok = False
        if ok:
            return pts
    raise RuntimeError("could not generate a non-overlapping route")


def drive_cases(n_random: int = 6, seed: int = 2024) -> list[DriveCase]:
    """Fixed hand-made cases plus ``n_random`` seeded random routes (grip-limited, walled)."""
    demo = demo_route().route
    hairpin = [(0.0, 0.0), (0.0, 200.0), (25.0, 222.0), (50.0, 200.0), (50.0, 70.0)]
    chicane = [(0.0, 0.0), (0.0, 100.0), (22.0, 122.0), (22.0, 150.0), (0.0, 172.0), (0.0, 270.0)]
    straight_90 = [(0.0, 0.0), (0.0, 400.0), (150.0, 400.0)]
    w = corner_walls
    cases = [
        DriveCase("demo", demo),
        DriveCase("demo_grip_walls", demo, w(demo), grip=GRIP),
        DriveCase("hairpin", hairpin, w(hairpin), grip=GRIP),
        DriveCase("chicane", chicane, w(chicane), grip=GRIP),
        DriveCase("straight_then_90", straight_90, w(straight_90), grip=GRIP),
        DriveCase("wrong_way_start", demo, start_heading=180.0, grip=GRIP),
        DriveCase("off_route_start", demo, start=(30.0, 40.0), start_heading=90.0, grip=GRIP),
        DriveCase("sports_demo", demo, w(demo), grip=GRIP, car=SPORTS),
        DriveCase("sports_hairpin", hairpin, w(hairpin), grip=GRIP, car=SPORTS),
        DriveCase("sports_straight_then_90", straight_90, w(straight_90), grip=GRIP, car=SPORTS),
    ]
    rng = np.random.default_rng(seed)
    for i in range(n_random):
        route = _random_route(rng, min_gap=3 * ROAD_HALF_WIDTH)
        cases.append(
            DriveCase(
                f"random_{i}" if i % 2 == 0 else f"sports_random_{i}",
                route,
                w(route),
                start_heading=heading_of(route[0], route[1]),
                grip=GRIP,
                timeout_s=240.0,
                car=(7.0, 0.35, 28.0) if i % 2 == 0 else SPORTS,
            )
        )
    return cases


def heli_cases(n: int = 8, seed: int = 7) -> list[HeliCase]:
    rng = np.random.default_rng(seed)
    out = [HeliCase("demo", (250.0, 380.0), start_heading=200.0)]
    for i in range(n):
        dist = float([180, 320, 500, 800][i % 4])
        bearing = float(rng.uniform(0, 360))
        speed = float([0.0, 1.5, 3.0, 4.5][(i // 2) % 4])
        wdir = math.radians(float(rng.uniform(0, 360)))
        b = math.radians(bearing)
        out.append(
            HeliCase(
                f"d{int(dist)}_w{speed:g}_{i}",
                (dist * math.sin(b), dist * math.cos(b)),
                start_heading=float(rng.uniform(0, 360)),
                wind=(speed * math.sin(wdir), speed * math.cos(wdir)),
                gust=1.5 if i % 3 == 2 else 0.0,
            )
        )
    return out
