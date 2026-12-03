"""Controller validation beyond the demo route (SYNTHETIC: our simulators, not GTA).

Scenario sets come from ``gtao_agent.sim.scenarios`` with fixed seeds; the same cases
feed ``benchmarks/run_suite.py``.  These tests pin the properties the benchmark reports:
success, collisions, route deviation, arrival / landing error and released controls.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from gtao_agent.controllers.driving import DriveConfig
from gtao_agent.controllers.flight import FlightConfig
from gtao_agent.controllers.pid import PID
from gtao_agent.minigames.cayo_fingerprint import solve_cayo_fingerprint
from gtao_agent.perception.layout import HudLayout
from gtao_agent.perception.minimap import MapFlow, trace_route
from gtao_agent.sim.evaluate import run_drive_case, run_fingerprint_case, run_heli_case
from gtao_agent.sim.fingerprint_sim import FingerprintGame
from gtao_agent.sim.scenarios import drive_cases, heli_cases, route_distance
from gtao_agent.sim.vehicle_sim import DrivingSim, HeliSim
from phase2_helpers import rig

L = HudLayout()
DRIVE = {c.name: c for c in drive_cases()}
HELI = {c.name: c for c in heli_cases()}


# -- scenario generation -----------------------------------------------------------


def test_scenarios_are_deterministic_and_varied():
    a, b = drive_cases(), drive_cases()
    assert [c.route for c in a] == [c.route for c in b]
    assert [c.name for c in heli_cases()] == [c.name for c in heli_cases()]
    assert len(a) == 16 and len(HELI) == 9
    randoms = [c for c in a if "random" in c.name]
    assert len({tuple(c.route[1]) for c in randoms}) == len(randoms)  # distinct routes
    # walls stay off the road but close to it
    for c in a:
        for w in c.walls:
            assert route_distance((w.x, w.y), c.route) >= 9.0 + w.r - 1e-6


# -- driving ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "hairpin",  # 180-degree turn: the tracer must follow the line back
        "chicane",
        "straight_then_90",  # long straight into a walled 90: corner braking
        "wrong_way_start",  # starts facing away from the route
        "off_route_start",  # starts 30 m off the road
        "sports_hairpin",  # ~38 m/s car with an 8 m/s^2 grip limit
        "sports_straight_then_90",
        "random_2",
    ],
)
def test_drive_scenarios_balanced(name):
    r = run_drive_case(DRIVE[name], DriveConfig.balanced())
    assert r["ok"], r
    assert r["collisions"] == 0, r
    assert r["final_dist_m"] < 6.0, r  # stops at the blip, not 10 m short or past it
    assert r["max_dev_m"] < 13.0, r  # stays on (or right next to) the 18 m wide road
    assert r["released"]


def test_sports_car_without_corner_braking_crashes():
    """The scenario is genuinely hard: the legacy (no corner braking) controller hits the
    corner walls.  Guards against a scenario change that would make the test above moot."""
    legacy = run_drive_case(DRIVE["sports_demo"], DriveConfig.legacy())
    balanced = run_drive_case(DRIVE["sports_demo"], DriveConfig.balanced())
    assert legacy["collisions"] > 0 and balanced["collisions"] == 0


def test_corner_braking_actually_brakes():
    r = rig(
        lambda c, b: DrivingSim(
            c.monotonic, b, DRIVE["sports_straight_then_90"].route, max_speed=45.0, power=10.0, drag=0.25
        )
    )
    from gtao_agent.controllers.driving import drive_to_objective

    res = drive_to_objective(r.ctx, timeout_s=120)
    assert res.ok, res.detail
    assert res.data["brake_frames"] > 0
    # slowest point of the run (before the final stop) is in the corner
    xs = [(x, y, v) for x, y, v in r.sim.speed_log if 300 < y < 420 and x < 40]
    assert min(v for *_, v in xs) < max(v for *_, v in r.sim.speed_log) * 0.75


@pytest.mark.parametrize("name", ["sports_hairpin", "straight_then_90"])
def test_drive_scenarios_keyboard(name):
    """Keyboard (digital) control: throttle and steering are pulse-width modulated."""
    r = run_drive_case(DRIVE[name], DriveConfig.balanced(), analog=False)
    assert r["ok"] and r["collisions"] == 0, r
    assert r["released"]


def test_drive_presets():
    assert DriveConfig.preset("balanced") == DriveConfig()
    fast, cons = DriveConfig.preset("fast"), DriveConfig.preset("conservative")
    assert fast.corner_scale > 1.0 > cons.corner_scale
    assert cons.max_speed is not None and cons.decel < DriveConfig().decel
    assert DriveConfig.preset("legacy").corner_braking is False
    with pytest.raises(ValueError, match="unknown drive preset"):
        DriveConfig.preset("ludicrous")


def test_conservative_preset_is_slower_but_clean():
    case = DRIVE["sports_demo"]
    bal = run_drive_case(case, DriveConfig.balanced())
    cons = run_drive_case(case, DriveConfig.conservative())
    assert bal["ok"] and cons["ok"] and cons["collisions"] == 0
    assert cons["max_speed"] < bal["max_speed"]
    assert cons["game_s"] > bal["game_s"]


# -- helicopter --------------------------------------------------------------------


@pytest.mark.parametrize("name", ["d180_w3_4", "d320_w3_5", "d500_w4.5_6", "d800_w1.5_3"])
def test_heli_wind_and_distance_cases(name):
    """3-4.5 m/s steady wind, a rotating 1.5 m/s gust (d320_w3_5) and an 800 m leg."""
    r = run_heli_case(HELI[name], FlightConfig.balanced())
    assert r["ok"], r
    assert r["landing_error_m"] < 6.0, r
    assert r["max_alt_m"] < 120
    assert r["released"]


def test_heli_keyboard_in_wind():
    r = run_heli_case(HELI["d500_w4.5_6"], FlightConfig.balanced(), analog=False)
    assert r["ok"] and r["landing_error_m"] < 6.0, r


def test_heli_lands_precisely_using_dead_reckoning_under_the_arrow():
    r = rig(lambda c, b: HeliSim(c.monotonic, b, (250.0, 380.0), start_heading=200))
    from gtao_agent.controllers.flight import fly_to_objective

    res = fly_to_objective(r.ctx, timeout_s=200)
    assert res.ok, res.detail
    # the blip spends the last part of the approach (partly) under the player arrow
    assert res.data["dead_reckoned_frames"] > 30
    assert r.sim.distance_to_target < 3.0


def test_heli_falls_back_to_the_raw_blip_without_radar_texture():
    """Over a featureless radar (open water) there is no scroll to dead-reckon with: the
    controller must use the partly covered blip instead of a stale estimate."""
    from gtao_agent.controllers.flight import fly_to_objective

    r = rig(lambda c, b: HeliSim(c.monotonic, b, (0.0, 300.0)))
    r.sim._lm = np.empty((0, 2))  # no landmarks: flat radar
    res = fly_to_objective(r.ctx, timeout_s=200)
    assert res.ok, res.detail
    assert r.sim.distance_to_target < 10.0


def test_flight_presets():
    assert FlightConfig.preset("balanced") == FlightConfig()
    fast, cons = FlightConfig.preset("fast"), FlightConfig.preset("conservative")
    assert fast.descend_collective < FlightConfig().descend_collective < cons.descend_collective
    assert cons.hover_frames > FlightConfig().hover_frames
    with pytest.raises(ValueError, match="unknown flight preset"):
        FlightConfig.preset("yolo")


def test_pid_integral_zone_prevents_windup():
    far = PID(1.0, 1.0, 0.0, i_zone=0.1)
    for _ in range(100):
        far.step(0.5, 0.1)  # long approach, far from the target
    assert far.step(0.0, 0.1) == pytest.approx(0.0)  # nothing wound up
    near = PID(1.0, 1.0, 0.0, i_zone=0.1)
    for _ in range(10):
        near.step(0.05, 0.1)
    assert near.step(0.0, 0.1) > 0.0  # integrates close to the target (wind)


# -- radar flow and route tracing ----------------------------------------------------


@pytest.mark.parametrize(("vf", "vr"), [(1.0, 0.0), (6.0, 0.0), (12.0, 0.0), (0.0, 3.0), (2.0, -2.0)])
def test_map_flow_dead_reckons_slow_and_fast_motion(vf, vr):
    """Summed radar scroll matches the true displacement, including sub-pixel motion
    (1 m/s is ~0.04 px per frame at helicopter zoom)."""
    r = rig(lambda c, b: HeliSim(c.monotonic, b, (0.0, 300.0)))
    r.sim.alt = 80.0
    flow, total = MapFlow(), np.zeros(2)
    x0, y0 = r.sim.x, r.sim.y
    for _ in range(60):
        r.sim.vf, r.sim.vr = vf, vr
        flow.update(r.sim.grab().image, L, r.clock.monotonic())
        if flow.shift is not None:
            total += flow.shift
        r.clock.advance(1 / 15)
    moved_m = math.hypot(r.sim.x - x0, r.sim.y - y0)
    seen_m = float(np.hypot(*total)) * r.sim.meters_per_half
    assert seen_m == pytest.approx(moved_m, rel=0.12, abs=0.8)
    # direction: moving right scrolls the radar left, moving forward scrolls it down
    if vr > 0:
        assert total[0] < 0
    if vf > 0:
        assert total[1] > 0


def test_map_flow_reports_nothing_on_a_featureless_radar():
    r = rig(lambda c, b: HeliSim(c.monotonic, b, (0.0, 300.0)))
    r.sim._lm = np.empty((0, 2))
    flow = MapFlow()
    for _ in range(5):
        r.sim.vf = 5.0
        flow.update(r.sim.grab().image, L, r.clock.monotonic())
        r.clock.advance(1 / 15)
    assert flow.shift is None and flow.speed is None


def test_map_flow_rotation_gives_no_false_shift():
    r = rig(lambda c, b: DrivingSim(c.monotonic, b, [(0, 0), (0, 400)]))
    flow = MapFlow()
    flow.update(r.sim.grab().image, L, r.clock.monotonic())
    r.clock.advance(1 / 15)
    r.sim.heading = 25.0  # radar rotates 25 degrees in one frame
    flow.update(r.sim.grab().image, L, r.clock.monotonic())
    assert flow.shift is None or math.hypot(*flow.shift) < 0.05


def test_trace_route_follows_a_hairpin():
    route = DRIVE["hairpin"].route
    r = rig(lambda c, b: DrivingSim(c.monotonic, b, route, start=(0.0, 160.0)))
    tr = trace_route(r.sim.grab().image, L)
    assert tr is not None
    corners = tr.corners()
    total_turn = sum(t for _, t in corners)
    assert abs(total_turn) > 120  # the line was followed round the bend
    first_big = next(d for d, t in corners if abs(t) > 20)
    # the bend starts 40 m ahead = 0.67 radar half-sizes at driving zoom (60 m/half)
    assert 0.4 < first_big < 0.9


def test_trace_route_on_a_straight_has_no_corners():
    r = rig(lambda c, b: DrivingSim(c.monotonic, b, [(0, 0), (0, 400)]))
    tr = trace_route(r.sim.grab().image, L)
    assert tr is not None and tr.length > 1.0
    assert all(abs(t) < 15 for _, t in tr.corners())


# -- fingerprint ---------------------------------------------------------------------


def test_fingerprint_seed_sweep():
    rows = [run_fingerprint_case(seed, distort=True) for seed in range(6, 16)]
    assert all(r["ok"] and r["failed_submits"] == 0 for r in rows), rows


@pytest.mark.parametrize(
    "faults",
    [
        {"input_latency_s": 0.25},  # slow redraw: no press may be repeated
        {"drop_presses": {0, 3, 7}},  # lost presses: each is re-sent exactly once
        {"input_latency_s": 0.15, "drop_presses": {2, 5}},
    ],
)
def test_fingerprint_solver_under_input_faults(faults):
    clean = rig(lambda c, b: FingerprintGame(c.monotonic, seed=2, distort=True), on_key=True)
    assert solve_cayo_fingerprint(clean.ctx).ok
    r = rig(lambda c, b: FingerprintGame(c.monotonic, seed=2, distort=True, **faults), on_key=True)
    res = solve_cayo_fingerprint(r.ctx)
    assert res.ok, res.detail
    assert r.sim.solved and r.sim.failed_submits == 0
    dropped = len(faults.get("drop_presses", ()))
    assert r.sim.received == clean.sim.received + dropped  # no duplicate actions


def test_example_config_parses_with_control_presets():
    from pathlib import Path

    from gtao_agent.config import AgentConfig

    cfg = AgentConfig.load(Path(__file__).parent.parent / "config" / "agent.example.toml")
    assert cfg.control.drive_preset == "balanced" and cfg.control.flight_preset == "balanced"
    assert DriveConfig.preset(cfg.control.drive_preset) == DriveConfig()
    assert FlightConfig.preset(cfg.control.flight_preset) == FlightConfig()
