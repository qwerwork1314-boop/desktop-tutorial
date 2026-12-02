import numpy as np
import pytest

from gtao_agent.macros.base import Outcome
from gtao_agent.minigames.cayo_fingerprint import read_screen, solve_cayo_fingerprint, strip_similarity
from gtao_agent.perception.layout import HudLayout
from gtao_agent.sim.fingerprint_sim import FingerprintGame, make_print
from gtao_agent.sim.vehicle_sim import DrivingSim
from phase2_helpers import rig


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("distort", [False, True])
def test_solver_clones_print(seed, distort):
    r = rig(lambda c, b: FingerprintGame(c.monotonic, seed=seed, distort=distort), on_key=True)
    res = solve_cayo_fingerprint(r.ctx)
    assert res.ok, res.detail
    assert r.sim.solved and r.sim.failed_submits == 0
    assert res.data["presses"] <= 8 * 8 + 8  # never more than one full cycle per strip
    assert res.data["seconds"] < 4.0  # presses advance as soon as the strip redraws


def test_selected_row_detection_tracks_navigation():
    r = rig(lambda c, b: FingerprintGame(c.monotonic, seed=3), on_key=True)
    L = HudLayout().fingerprint
    assert read_screen(r.sim.grab().image, L).selected_row == 0
    r.sim.selected = 5
    assert read_screen(r.sim.grab().image, L).selected_row == 5


def test_not_on_screen_fails_cleanly():
    r = rig(lambda c, b: DrivingSim(c.monotonic, b, [(0, 0), (0, 10)]))
    res = solve_cayo_fingerprint(r.ctx)
    assert res.outcome is Outcome.FAILED and "not on the fingerprint" in res.detail


def test_estop_blocks_solver():
    r = rig(lambda c, b: FingerprintGame(c.monotonic, seed=1), on_key=True)
    r.gov.trip_estop("test")
    res = solve_cayo_fingerprint(r.ctx)
    assert res.outcome is Outcome.BLOCKED and not r.sim.solved


def test_strip_similarity_discriminates():
    a, b = make_print(200, 300, 1), make_print(200, 300, 2)
    band = slice(100, 140)
    assert strip_similarity(a[band], a[band]) == pytest.approx(1.0, abs=1e-4)
    assert strip_similarity(a[band], b[band]) < 0.5
    noisy = np.clip(
        a[band].astype(np.int16) + np.random.default_rng(0).normal(0, 20, a[band].shape), 0, 255
    ).astype(np.uint8)
    assert strip_similarity(a[band], noisy) > 0.8
