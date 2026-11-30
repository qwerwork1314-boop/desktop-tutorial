import math

import numpy as np
import pytest

from gtao_agent.capture.base import Frame
from gtao_agent.perception import detectors as det
from gtao_agent.perception.engine import PerceptionEngine
from gtao_agent.perception.layout import HudLayout, NRect
from gtao_agent.perception.menu import detect_menu_rows, fuzzy_index, normalize_label, split_title
from gtao_agent.sim.synthetic import SyntheticHud, SyntheticMenu, render

L = HudLayout()


def img(**kw):
    return render(SyntheticHud(**kw), L)[0]


@pytest.mark.parametrize("fill", [0.0, 0.1, 0.33, 0.5, 0.77, 1.0])
@pytest.mark.parametrize("seed", [0, 3])
def test_health_and_armor_fill(fill, seed):
    im = img(health=fill, armor=1 - fill, seed=seed)
    h = det.read_bar(im, L.health)
    a = det.read_bar(im, L.armor)
    assert h is not None and a is not None
    assert h.fill == pytest.approx(fill, abs=0.03)
    assert a.fill == pytest.approx(1 - fill, abs=0.05)


def test_low_health_red_bar():
    r = det.read_bar(img(health=0.2, low_health_red=True), L.health)
    assert r is not None and r.fill == pytest.approx(0.2, abs=0.03)


def test_bars_absent_when_hud_hidden():
    assert det.read_bar(img(health=None), L.health) is None
    assert det.read_bar(img(health=None, black_screen=True), L.health) is None


@pytest.mark.parametrize("stars", range(6))
def test_wanted_stars(stars):
    assert det.count_wanted_stars(img(wanted=stars, seed=stars), L) == stars


def test_spinner_detection():
    assert det.detect_spinner(img(spinner=True), L).visible
    assert not det.detect_spinner(img(spinner=False), L).visible
    assert det.detect_spinner(img(health=None, black_screen=True, spinner=True), L).visible


@pytest.mark.parametrize("angle", [0, 45, 90, 135, 180, 225, 270, 315])
@pytest.mark.parametrize("color", ["purple", "yellow"])
def test_gps_heading(angle, color):
    got = det.gps_heading(img(route_heading_deg=angle, route_color=color, seed=angle), L)
    assert got is not None
    diff = (got - angle + 180) % 360 - 180
    assert abs(diff) < 8


def test_gps_heading_none_without_route():
    assert det.gps_heading(img(route_heading_deg=None), L) is None


def test_black_screen_classification():
    assert det.classify_screen(img(health=None, black_screen=True)).is_black
    assert not det.classify_screen(img()).is_black


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("selected", [0, 4, 11])
def test_menu_rows_and_selection(dark, selected):
    items = [f"Item {i}" for i in range(12)]
    m = SyntheticMenu("Interaction Menu", items, selected=selected)
    im = img(menu=m, dark_background=dark)
    rows, sel = detect_menu_rows(im, L.interaction_menu)
    assert len(rows) == 10
    assert sel == selected - m.scroll


def test_no_menu_detected_on_plain_frame():
    rows, sel = detect_menu_rows(img(seed=9), L.interaction_menu)
    assert sel is None and rows == []


def test_engine_full_observation_and_overlay():
    eng = PerceptionEngine(L, ocr=None)
    im = img(health=0.5, armor=0.25, wanted=2, spinner=True, route_heading_deg=90)
    obs = eng.analyze(Frame(im, 1.0, 1, "t"), want_overlay=True)
    assert obs.hud_visible and obs.wanted_level == 2 and obs.spinner and not obs.menu_open
    assert obs.health == pytest.approx(0.5, abs=0.03)
    assert obs.objective_text is None  # no OCR backend
    assert {b.label.split()[0] for b in obs.overlay} >= {"minimap", "hp", "wanted"}
    assert sum(obs.timings_ms.values()) < 1000


def test_layout_px_and_aspect_warning():
    r = NRect(x=0.5, y=0.5, w=0.1, h=0.1).to_px(1920, 1080)
    assert (r.x, r.y, r.w, r.h) == (960, 540, 192, 108)
    assert L.warn_aspect(1920, 1080) is None
    assert "calibrate" in (L.warn_aspect(3440, 1440) or "")


def test_layout_roundtrip_json(tmp_path):
    p = tmp_path / "layout.json"
    p.write_text(L.model_dump_json(), encoding="utf-8")
    assert HudLayout.load(p) == L


def test_menu_text_helpers():
    assert split_title("Interaction Menu 3/12") == ("Interaction Menu", (3, 12))
    assert split_title("Snacks") == ("Snacks", None)
    assert split_title("Bad 9/3")[1] is None
    assert normalize_label("P's & Q's") == "p s q s"
    items = ["Quick GPS", "Inventory", "Sn4cks 12/30", "Body Armor"]
    assert fuzzy_index(items, "Snacks") == 2
    assert fuzzy_index(items, "Inventory") == 1
    assert fuzzy_index(items, "Kosatka") is None
    assert fuzzy_index(["Super Light Armor", "Super Heavy Armor"], "Super Heavy Armor") == 1


def test_detectors_ignore_random_noise():
    rng = np.random.default_rng(0)
    noise = rng.integers(0, 256, (1080, 1920, 3), dtype=np.uint8)
    assert det.read_bar(noise, L.health) is None
    assert detect_menu_rows(noise, L.interaction_menu)[1] is None
    assert not math.isnan(det.classify_screen(noise).black_fraction)
