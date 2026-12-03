"""Hardening tests: OCR cache correctness, expected-state presses, slow / lossy / animated
games, frozen capture, focus loss and shutdown.  All against the SYNTHETIC simulator."""

from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from pathlib import Path

import numpy as np
import pytest

from conftest import make_env, requires_tesseract
from gtao_agent.actuation.types import Axis, Key
from gtao_agent.capture.base import Frame
from gtao_agent.config import AgentConfig
from gtao_agent.controllers.driving import drive_to_objective
from gtao_agent.core.clock import FakeClock
from gtao_agent.macros.base import MacroError, MacroResult, Outcome, UnexpectedState, run_macro
from gtao_agent.macros.menu_nav import MenuNavigator, interaction_menu_action, read_cursor
from gtao_agent.macros.session import ensure_invite_only_session
from gtao_agent.macros.survival import execute_survival_action
from gtao_agent.perception.engine import PerceptionEngine
from gtao_agent.perception.layout import HudLayout
from gtao_agent.perception.menu import _title_rect, fuzzy_index
from gtao_agent.perception.ocr import OcrResult, TesseractOcr
from gtao_agent.runtime import build_runtime
from gtao_agent.sim.synthetic import SyntheticHud, SyntheticMenu, render
from gtao_agent.sim.vehicle_sim import DrivingSim, demo_route
from phase2_helpers import rig

L = HudLayout()
NAMES = ["Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot", "Golf", "Hotel", "India", "Juliet", "Kilo"]
ITEMS = [f"Option {name}" for name in [*NAMES, "Lima"]]


def _menu_img(selected: int, items: list[str] = ITEMS, **kw) -> np.ndarray:  # type: ignore[no-untyped-def]
    return render(SyntheticHud(menu=SyntheticMenu("Interaction Menu", items, selected=selected, **kw)), L)[0]


def _only_counter_changed(selected_a: int, selected_b: int) -> tuple[np.ndarray, np.ndarray]:
    """Frame A, and frame B identical to A except the title bar (counter) of B's state."""
    a, b = _menu_img(selected_a), _menu_img(selected_b)
    h, w = a.shape[:2]
    t = _title_rect(L.interaction_menu, w, h)
    c = a.copy()
    c[t.y : t.y2, t.x : t.x2] = b[t.y : t.y2, t.x : t.x2]
    return a, c


# -- OCR cache ------------------------------------------------------------------------------
class CountingOcr(TesseractOcr):
    """TesseractOcr with the Tesseract call replaced by a pixel hash (no binary needed)."""

    def __init__(self) -> None:  # noqa: D107 - deliberately skips the binary check
        self._cache = OrderedDict()
        self._cache_size = 512
        self.batches: list[int] = []

    def _run_stacked(self, images):  # type: ignore[no-untyped-def,override]
        self.batches.append(len(images))
        return [OcrResult(hashlib.sha1(i.tobytes()).hexdigest()[:10], 1.0) for i in images]


def test_cache_is_keyed_on_pixels_so_a_counter_change_is_a_miss():
    a, c = _only_counter_changed(9, 8)
    ocr = CountingOcr()
    title = _title_rect(L.interaction_menu, a.shape[1], a.shape[0])
    first = ocr.read_region(a, title)
    assert ocr.batches == [1]
    assert ocr.read_region(a, title) == first and ocr.batches == [1]  # hit: no new call
    changed = ocr.read_region(c, title)
    assert changed != first and ocr.batches == [1, 1]  # miss: re-read
    assert ocr.read_region(a, title) == first and ocr.batches == [1, 1]  # A still cached


@requires_tesseract
def test_counter_10_to_9_is_not_served_from_cache():
    a, c = _only_counter_changed(9, 8)
    eng = PerceptionEngine(L, TesseractOcr())
    first = eng.read_menu(Frame(a, 0, 0, "t"), read_rows=False)
    assert first.counter == (10, 12)
    again = eng.read_menu(Frame(a, 1, 1, "t"), read_rows=False)
    assert again.counter == (10, 12)
    after = eng.read_menu(Frame(c, 2, 2, "t"), read_rows=False)
    assert after.counter == (9, 12)  # regression: must not return the cached 10
    back = eng.read_menu(Frame(a, 3, 3, "t"), read_rows=False)
    assert back.counter == (10, 12)


@requires_tesseract
@pytest.mark.parametrize("selected", [0, 4, 9, 11])
def test_row_order_counter_and_selection_with_tesseract(selected):
    m = SyntheticMenu("Interaction Menu", ITEMS, selected=selected, right_text={3: "12/30", 10: "4/5"})
    img = render(SyntheticHud(menu=m, seed=selected), L)[0]
    obs = PerceptionEngine(L, TesseractOcr()).read_menu(Frame(img, 0, 0, "t"))
    visible = [label for _, label in m.visible()]
    assert obs.open and obs.selected == selected - m.scroll
    assert obs.counter == (selected + 1, len(ITEMS))
    assert [fuzzy_index(obs.items, label) for label in visible] == list(range(len(visible)))


@pytest.mark.parametrize("dark", [False, True])
def test_cursor_signature_ignores_background_but_sees_quantity(dark):
    base = SyntheticMenu("Snacks", ["EgoChaser", "Sprunk"], selected=0, right_text={0: "12/30"})
    one = render(SyntheticHud(menu=base, seed=1, dark_background=dark), L)[0]
    other_bg = render(SyntheticHud(menu=base, seed=5, dark_background=dark), L)[0]
    fewer = SyntheticMenu("Snacks", ["EgoChaser", "Sprunk"], selected=0, right_text={0: "11/30"})
    eaten = render(SyntheticHud(menu=fewer, seed=1, dark_background=dark), L)[0]
    c1, c2, c3 = (read_cursor(Frame(i, 0, 0, "t"), L.interaction_menu) for i in (one, other_bg, eaten))
    assert c1.same_as(c2)  # scene behind the menu moved: same state
    assert not c1.same_as(c3)  # quantity changed: different state


# -- expected-state presses -------------------------------------------------------------------
def test_animation_fools_pixel_watch_but_not_expected_state():
    e = make_env(animate=True)
    e.act.tap(Key.INTERACTION_MENU)
    nav = MenuNavigator(e.ctx)
    rect = nav.menu_rect()
    assert e.ctx.tap_and_watch(Key.JUMP, rect)  # JUMP does nothing in a menu, yet "changed"
    with pytest.raises(MacroError) as err:
        e.ctx.press_until(
            Key.JUMP,
            lambda f: True if read_cursor(f, L.interaction_menu).selected != 0 else None,
            unchanged=lambda f: read_cursor(f, L.interaction_menu).selected == 0,
            retries=1,
        )
    assert err.value.outcome is Outcome.TIMEOUT
    assert nav.step(Key.MENU_DOWN).selected == 1


def test_late_response_is_accepted_without_a_second_press():
    e = make_env(input_latency_s=0.8)  # slower than the 0.6 s press timeout
    e.act.tap(Key.INTERACTION_MENU, settle_s=1.0)
    nav = MenuNavigator(e.ctx)
    before = len(e.game.key_log)
    assert nav.step(Key.MENU_DOWN).selected == 1
    assert e.game.key_log[before:] == [Key.MENU_DOWN]  # one press only
    assert e.game.s.stack[-1][1] == 1


def test_lost_press_is_resent_once():
    e = make_env(drop_presses={1})  # press #0 opens the menu, press #1 is lost
    e.act.tap(Key.INTERACTION_MENU)
    nav = MenuNavigator(e.ctx)
    assert nav.step(Key.MENU_DOWN).selected == 1
    assert e.game.key_log[1:] == [Key.MENU_DOWN, Key.MENU_DOWN]
    assert e.game.s.stack[-1][1] == 1  # moved exactly one row


def test_unexpected_state_is_never_answered_with_another_press():
    e = make_env()
    e.act.tap(Key.INTERACTION_MENU)
    before = len(e.game.key_log)
    with pytest.raises(UnexpectedState):
        e.ctx.press_until(
            Key.INTERACTION_MENU,  # closes the menu: neither expected nor unchanged
            lambda f: None,
            unchanged=lambda f: read_cursor(f, L.interaction_menu).open,
        )
    assert len(e.game.key_log) == before + 1


def test_non_idempotent_press_is_not_repeated_without_unchanged_predicate():
    e = make_env()
    before = len(e.game.key_log)
    with pytest.raises(MacroError) as err:
        e.ctx.press_until(Key.JUMP, lambda f: None)
    assert err.value.outcome is Outcome.TIMEOUT and "not repeated" in err.value.detail
    assert len(e.game.key_log) == before + 1


# -- whole macros under bad conditions -----------------------------------------------------------
@pytest.mark.parametrize(
    "kw",
    [
        {"animate": True},
        {"input_latency_s": 0.3},
        {"input_latency_s": 0.25, "accept_latency_s": 0.9, "animate": True},
        {"drop_presses": {2, 7}},
    ],
    ids=["animated", "slow", "slow-accept-animated", "lost-presses"],
)
def test_eat_snack_exactly_once_under_bad_conditions(kw):
    e = make_env(**kw)
    e.game.s.health = 0.3
    res = execute_survival_action(e.ctx, "eat_snack")
    assert res.ok, res.trace
    assert e.game.s.snacks["EgoChaser"] == 11  # one snack, never two
    assert e.game.s.mode == "freemode"
    assert e.game.applied.count(Key.MENU_ACCEPT) == 3  # Inventory, Snacks, EgoChaser
    assert e.backend.down == set()


@pytest.mark.parametrize("kw", [{"animate": True, "input_latency_s": 0.2}, {"drop_presses": {3}}])
def test_invite_only_flow_under_bad_conditions(kw):
    e = make_env(load_time_s=20, **kw)
    res = ensure_invite_only_session(e.ctx)
    assert res.ok, res.trace
    assert e.game.s.session == "invite_only"
    assert [r for r in e.game.s.requested if r.startswith("session:")] == ["session:Invite Only Session"]


def test_game_ignoring_input_fails_with_bounded_presses():
    e = make_env(drop_presses=set(range(1000)))
    t0 = e.clock.monotonic()
    res = execute_survival_action(e.ctx, "eat_snack")
    assert res.outcome is Outcome.TIMEOUT
    assert len(e.game.key_log) <= 3  # opening the menu: 1 press + 2 bounded retries
    assert e.clock.monotonic() - t0 < 10
    assert e.backend.down == set()


def test_short_capture_stall_is_tolerated():
    e = make_env(stall_windows=[(1000.1, 1000.9)])
    assert e.clock.monotonic() == pytest.approx(1000.0)
    res = execute_survival_action(e.ctx, "eat_snack")
    assert res.ok, res.trace
    assert e.game.s.snacks["EgoChaser"] == 11


def test_long_capture_stall_times_out_cleanly():
    e = make_env(stall_windows=[(1000.2, 1100.0)])
    res = execute_survival_action(e.ctx, "eat_snack")
    assert res.outcome is Outcome.TIMEOUT and "no new frame" in res.detail
    assert e.backend.down == set()


# -- focus loss / interruption / shutdown -------------------------------------------------------
def test_focus_loss_mid_menu_blocks_and_releases():
    e = make_env()
    orig = e.game.on_key

    def on_key(k):  # type: ignore[no-untyped-def]
        orig(k)
        if len(e.game.key_log) == 3:
            e.gov.set_focus(False)

    e.backend._on_key_down = on_key
    res = execute_survival_action(e.ctx, "eat_snack")
    assert res.outcome is Outcome.BLOCKED and "focus_lost" in res.detail
    assert len(e.game.key_log) == 3  # nothing pressed after focus was lost
    assert e.backend.down == set()
    assert e.bb.snapshot().safety.pause_reasons == ("focus_lost",)


def test_focus_loss_mid_drive_centres_every_axis():
    sc = demo_route()
    r = rig(lambda c, b: DrivingSim(c.monotonic, b, sc.route))
    n = {"sleeps": 0}
    orig = r.clock.sleep

    def sleep(s):  # type: ignore[no-untyped-def]
        n["sleeps"] += 1
        if n["sleeps"] == 60:
            r.gov.set_focus(False)
        orig(s)

    r.clock.sleep = sleep  # type: ignore[method-assign]
    res = drive_to_objective(r.ctx, timeout_s=120)
    assert res.outcome is Outcome.BLOCKED
    assert all(r.backend.axis(a) == 0 for a in Axis) and not r.backend.down


def test_passive_wait_stops_promptly_when_paused():
    e = make_env(load_time_s=200)
    orig = e.game.on_key
    paused_at: dict[str, float] = {}

    def on_key(k):  # type: ignore[no-untyped-def]
        orig(k)
        if e.game.s.mode == "loading" and "t" not in paused_at:
            paused_at["t"] = e.clock.monotonic()
            e.gov.pause("user")

    e.backend._on_key_down = on_key
    res = ensure_invite_only_session(e.ctx, timeout_s=300)
    assert res.outcome is Outcome.BLOCKED
    assert e.clock.monotonic() - paused_at["t"] < 3.0  # did not sit out the 200 s load


def test_runtime_stop_mid_skill_releases_and_stops_input(tmp_path: Path):
    cfg = AgentConfig(capture="sim_drive", ocr="none", db_path=Path(":memory:"))
    rt = build_runtime(cfg, FakeClock())
    rt.governor.resume(None)
    backend = rt.actuator.backend
    started = threading.Event()
    gate = threading.Event()
    real_sleep = rt.clock.sleep

    def slow_sleep(s):  # type: ignore[no-untyped-def]
        started.set()
        gate.wait(0.002)  # let the test thread interleave with the skill loop
        real_sleep(s)

    rt.clock.sleep = slow_sleep  # type: ignore[method-assign]
    out: dict[str, MacroResult] = {}
    t = threading.Thread(
        target=lambda: out.setdefault("r", rt.run_skill("drive", lambda c: drive_to_objective(c, 300)))
    )
    t.start()
    assert started.wait(5)
    assert rt.stop() is True
    t.join(5)
    n_events = len(backend.events)
    assert out["r"].outcome in (Outcome.CANCELLED, Outcome.BLOCKED)
    assert not backend.down and all(v == 0 for v in backend.axes.values())
    assert backend.events[-1].kind == "release_all"
    assert len(backend.events) == n_events  # nothing pressed after shutdown
    assert "shutdown" in rt.governor.pause_reasons


def test_cancel_mid_macro_returns_cancelled_and_releases():
    e = make_env()
    orig = e.game.on_key

    def on_key(k):  # type: ignore[no-untyped-def]
        orig(k)
        if len(e.game.key_log) == 4:
            e.ctx.cancel.set()

    e.backend._on_key_down = on_key
    res = run_macro(e.ctx, "x", lambda: interaction_menu_action(e.ctx, "eat_snack"))
    assert res.outcome is Outcome.CANCELLED
    assert e.backend.down == set()
    assert len(e.game.key_log) == 4
