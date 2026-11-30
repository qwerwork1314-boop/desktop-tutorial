import math

import pytest

from gtao_agent.actuation.types import Axis
from gtao_agent.perception import detectors as det
from gtao_agent.perception.layout import HudLayout
from gtao_agent.perception.minimap import MapMotion, find_objective_blip, read_altimeter
from gtao_agent.sim.vehicle_sim import DrivingSim, HeliSim
from phase2_helpers import rig

L = HudLayout()


@pytest.mark.parametrize(("tx", "ty", "bearing"), [(0, 30, 0), (25, 25, 45), (-30, 0, -90), (0, -25, 180)])
def test_blip_bearing_and_distance_in_range(tx, ty, bearing):
    r = rig(lambda c, b: HeliSim(c.monotonic, b, (tx * 4, ty * 4)))
    blip = find_objective_blip(r.sim.grab().image, L)
    assert blip is not None and not blip.clamped
    assert abs((blip.bearing_deg - bearing + 180) % 360 - 180) < 4
    assert blip.distance_norm == pytest.approx(math.hypot(tx, ty) * 4 / 200, abs=0.05)


def test_blip_out_of_range_is_clamped_with_true_bearing():
    r = rig(lambda c, b: HeliSim(c.monotonic, b, (600, 900), start_heading=50))
    blip = find_objective_blip(r.sim.grab().image, L)
    expected = math.degrees(math.atan2(600, 900)) - 50
    assert blip is not None and blip.clamped
    assert abs(blip.bearing_deg - expected) < 4


def test_route_line_is_not_a_blip():
    r = rig(lambda c, b: DrivingSim(c.monotonic, b, [(0, 0), (0, 200)]))  # destination far away
    img = r.sim.grab().image
    blip = find_objective_blip(img, L)
    assert blip is not None and blip.clamped and abs(blip.bearing_deg) < 4  # only the pinned destination
    heading = det.gps_heading(img, L)
    assert heading is not None and abs((heading + 180) % 360 - 180) < 4


@pytest.mark.parametrize("alt", [0.0, 30.0, 90.0, 150.0, 290.0])
def test_altimeter(alt):
    r = rig(lambda c, b: HeliSim(c.monotonic, b, (100, 100)))
    r.sim.alt = alt
    reading = read_altimeter(r.sim.grab().image, L)
    assert reading == pytest.approx(alt / 300.0, abs=0.012)


def test_no_altimeter_on_ground_vehicle_minimap():
    r = rig(lambda c, b: DrivingSim(c.monotonic, b, [(0, 0), (0, 100)]))
    assert read_altimeter(r.sim.grab().image, L) is None


def test_map_motion_static_vs_moving():
    r = rig(lambda c, b: DrivingSim(c.monotonic, b, [(0, 0), (0, 400)]))
    mm = MapMotion(lag_frames=4)
    vals = []
    for _ in range(6):
        vals.append(mm.update(r.sim.grab().image, L))
        r.clock.advance(1 / 15)
    assert vals[-1] == pytest.approx(0.0, abs=1e-6)
    r.backend.set_axis(Axis.RIGHT_TRIGGER, 1.0)
    for _ in range(30):
        v = mm.update(r.sim.grab().image, L)
        r.clock.advance(1 / 15)
    assert v is not None and v > 1.0
