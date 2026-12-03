import math
import threading

import pytest

from gtao_agent.controllers.driving import DriveConfig, drive_to_objective
from gtao_agent.controllers.flight import fly_to_objective
from gtao_agent.macros.base import Outcome
from gtao_agent.sim.vehicle_sim import DrivingSim, HeliSim, Wall, demo_route
from phase2_helpers import cross_track, rig


@pytest.mark.parametrize("analog", [True, False])
def test_drive_demo_route(analog):
    sc = demo_route()
    r = rig(lambda c, b: DrivingSim(c.monotonic, b, sc.route), analog=analog)
    res = drive_to_objective(r.ctx, timeout_s=120)
    assert res.ok, res.detail
    assert r.sim.distance_to_goal < 5  # stops at the blip (was < 15 before corner/stop planning)
    assert r.sim.collisions == 0
    assert cross_track(r.sim.path, sc.route) < 8.0
    # full throttle on straights, brakes for the final 90-degree corner.  The legacy
    # preset (no corner braking) is ~22 s here but crashes in the grip-limited
    # scenario suite; keyboard runs at 0.8x target speeds (pulse-width throttle).
    assert res.data["seconds"] < (26 if analog else 29)
    assert not r.backend.down and all(v == 0 for v in r.backend.axes.values())


def test_drive_recovers_from_being_stuck():
    route = [(0, 0), (30, 30), (80, 60)]
    r = rig(lambda c, b: DrivingSim(c.monotonic, b, route, walls=[Wall(0, 6, 4)]))
    res = drive_to_objective(r.ctx, timeout_s=90)
    assert res.ok, res.trace
    assert res.data["unstuck_maneuvers"] >= 1


def test_drive_gives_up_when_boxed_in():
    walls = [
        Wall(7 * math.cos(a), 7 * math.sin(a), 3) for a in (i * math.pi / 6 for i in range(12))
    ]  # closed ring
    r = rig(lambda c, b: DrivingSim(c.monotonic, b, [(0, 0), (50, 50)], walls=walls))
    res = drive_to_objective(r.ctx, timeout_s=90, cfg=DriveConfig(max_unstuck=2))
    assert res.outcome is Outcome.FAILED and "stuck" in res.detail


def test_drive_timeout():
    r = rig(lambda c, b: DrivingSim(c.monotonic, b, [(0, 0), (0, 2000)]))
    res = drive_to_objective(r.ctx, timeout_s=5)
    assert res.outcome is Outcome.TIMEOUT


def test_drive_estop_releases_controls():
    sc = demo_route()
    r = rig(lambda c, b: DrivingSim(c.monotonic, b, sc.route))
    timer_hit = {"n": 0}
    orig = r.clock.sleep

    def sleep(s):  # type: ignore[no-untyped-def]
        timer_hit["n"] += 1
        if timer_hit["n"] == 40:
            r.gov.trip_estop("test")
        orig(s)

    r.clock.sleep = sleep  # type: ignore[method-assign]
    res = drive_to_objective(r.ctx, timeout_s=120)
    assert res.outcome is Outcome.BLOCKED
    assert not r.backend.down and all(v == 0 for v in r.backend.axes.values())


@pytest.mark.parametrize(
    ("analog", "wind"), [(True, (0.0, 0.0)), (False, (0.0, 0.0)), (True, (1.5, -1.0)), (True, (3.0, 2.0))]
)
def test_heli_takeoff_fly_and_land(analog, wind):
    r = rig(lambda c, b: HeliSim(c.monotonic, b, (250.0, 380.0), start_heading=200, wind=wind), analog=analog)
    res = fly_to_objective(r.ctx, timeout_s=200)
    assert res.ok, res.detail
    assert [p for _, p in res.data["phases"]] == ["takeoff", "cruise", "approach", "descend", "landed"]
    assert r.sim.distance_to_target < 8.0
    assert r.sim.alt < 2.0
    assert res.data["seconds"] < 55  # takeoff overlaps cruise; fast descent
    assert max(a for _, _, a in r.sim.trace) < 120  # held a sane cruise altitude


def test_heli_hover_without_landing():
    r = rig(lambda c, b: HeliSim(c.monotonic, b, (0.0, 250.0)))
    res = fly_to_objective(r.ctx, timeout_s=200, land=False)
    assert res.ok and res.detail.startswith("hovering")
    assert r.sim.alt > 60 and r.sim.distance_to_target < 15


def test_heli_fails_without_altimeter():
    r = rig(lambda c, b: DrivingSim(c.monotonic, b, [(0, 0), (0, 100)]))
    res = fly_to_objective(r.ctx, timeout_s=30)
    assert res.outcome is Outcome.FAILED and "altimeter" in res.detail


def test_sim_is_thread_safe_under_concurrent_grabs():
    sc = demo_route()
    r = rig(lambda c, b: DrivingSim(c.monotonic, b, sc.route))
    stop = threading.Event()

    def grabber():  # type: ignore[no-untyped-def]
        while not stop.wait(0.002):  # like the runtime tick loop: frequent, not a busy spin
            r.sim.grab()

    t = threading.Thread(target=grabber)
    t.start()
    try:
        assert drive_to_objective(r.ctx, timeout_s=120).ok
    finally:
        stop.set()
        t.join()
