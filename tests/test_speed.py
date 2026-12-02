"""Speed-path tests: batched/cached OCR, screen-reactive key presses, throttle policy."""

import time

import pytest

from conftest import make_env, requires_tesseract
from gtao_agent.actuation.types import Key
from gtao_agent.capture.base import Frame
from gtao_agent.controllers.driving import DriveConfig, _throttle
from gtao_agent.perception.engine import PerceptionEngine
from gtao_agent.perception.layout import HudLayout, PixelRect
from gtao_agent.perception.menu import fuzzy_index
from gtao_agent.perception.ocr import NullOcr, TesseractOcr, read_regions
from gtao_agent.sim.synthetic import SyntheticHud, SyntheticMenu, render

ITEMS = [
    "Quick GPS",
    "Inventory",
    "Style",
    "Vehicles",
    "Services",
    "Appearance",
    "Walk Style",
    "Passive Mode",
    "SecuroServ CEO",
    "Motorcycle Club",
]


@requires_tesseract
def test_batched_ocr_reads_every_row_and_caches():
    img, _ = render(
        SyntheticHud(menu=SyntheticMenu("Interaction Menu", ITEMS, selected=4, right_text={4: "12/30"}))
    )
    eng = PerceptionEngine(HudLayout(), TesseractOcr())
    t0 = time.perf_counter()
    menu = eng.read_menu(Frame(img, 0, 0, "t"))
    cold = time.perf_counter() - t0
    assert menu.title == "Interaction Menu" and menu.counter == (5, 10)
    assert [fuzzy_index(menu.items, label) for label in ITEMS] == list(range(10))
    assert menu.items[4].endswith("12/30")
    t0 = time.perf_counter()
    again = eng.read_menu(Frame(img, 1, 1, "t"))
    warm = time.perf_counter() - t0
    assert again.items == menu.items
    assert warm < cold / 5  # cache hit: no Tesseract call


def test_read_regions_falls_back_to_single_calls():
    img, _ = render(SyntheticHud())
    out = read_regions(NullOcr(), img, [PixelRect(0, 0, 10, 10), PixelRect(5, 5, 10, 10)])
    assert [r.text for r in out] == ["", ""]


def test_tap_and_watch_returns_on_first_change_and_times_out_otherwise(env):
    env.ctx.actuator.tap(Key.INTERACTION_MENU)
    menu_rect = PixelRect(28, 113, 432, 320)
    t0 = env.clock.monotonic()
    assert env.ctx.tap_and_watch(Key.MENU_DOWN, menu_rect)
    assert env.clock.monotonic() - t0 < 0.1  # reacted within a few frames, no fixed delay
    t0 = env.clock.monotonic()
    assert not env.ctx.tap_and_watch(Key.JUMP, menu_rect, timeout_s=0.3)  # nothing changes
    assert env.clock.monotonic() - t0 == pytest.approx(0.3 + 0.04, abs=0.05)


def test_menu_macro_is_fast_in_game_time():
    e = make_env()
    e.game.s.health = 0.3
    from gtao_agent.macros.survival import execute_survival_action

    t0 = e.clock.monotonic()
    assert execute_survival_action(e.ctx, "eat_snack").ok
    assert e.clock.monotonic() - t0 < 1.0  # was ~1.4 s with fixed 180 ms per press


def test_throttle_policy():
    cfg = DriveConfig()
    assert _throttle(cfg, 0.0, 0.0) == 1.0
    assert _throttle(cfg, 0.0, None) == 1.0
    assert _throttle(cfg, 90.0, 0.0) == cfg.turn_throttle
    assert cfg.turn_throttle < _throttle(cfg, 35.0, 0.0) < 1.0
    assert _throttle(cfg, 0.0, 90.0) == cfg.turn_throttle  # sharp bend ahead
    assert _throttle(cfg, 0.0, 20.0) == 1.0  # gentle bend: no slowdown
