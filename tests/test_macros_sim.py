import threading

import pytest

from conftest import make_env, requires_tesseract
from gtao_agent.actuation.types import Key
from gtao_agent.core.blackboard import SessionType
from gtao_agent.macros.base import MacroResult, Outcome, run_macro
from gtao_agent.macros.menu_nav import MenuNavigator, interaction_menu_action
from gtao_agent.macros.session import ensure_invite_only_session
from gtao_agent.macros.survival import execute_survival_action
from gtao_agent.perception.ocr import NullOcr


def test_eat_snack_updates_game_and_blackboard(env):
    env.game.s.health = 0.3
    res = execute_survival_action(env.ctx, "eat_snack")
    assert res.ok, res.detail
    assert env.game.s.snacks["EgoChaser"] == 11
    assert env.game.s.health == pytest.approx(0.5)
    assert env.game.s.mode == "freemode"  # menu closed afterwards
    assert env.bb.snapshot().player.snacks == 11
    assert env.backend.down == set()


def test_equip_armor(env):
    res = execute_survival_action(env.ctx, "equip_armor")
    assert res.ok and env.game.s.armor == 1.0 and env.game.s.armor_items["Super Heavy Armor"] == 4


def test_register_ceo_and_request_kosatka(env):
    assert interaction_menu_action(env.ctx, "register_ceo").ok
    assert env.game.s.org == "ceo"
    assert interaction_menu_action(env.ctx, "spawn_kosatka").ok
    assert "Request Kosatka" in env.game.s.requested


def _select_only(env, label, **nav_kw):
    nav = MenuNavigator(env.ctx, **nav_kw)

    def body():
        nav.ensure_open_at_root()
        nav.select(label)
        return MacroResult(Outcome.OK)

    return run_macro(env.ctx, f"select:{label}", body)


def test_navigation_scrolls_to_offscreen_item(env):
    res = _select_only(env, "Kill Yourself")
    assert res.ok
    page, sel, scroll = env.game.s.stack[-1]
    assert page == "Interaction Menu" and sel == 11 and scroll > 0


def test_navigation_recovers_when_menu_open_on_subpage(env):
    env.ctx.actuator.tap(Key.INTERACTION_MENU)
    env.ctx.actuator.tap(Key.MENU_DOWN)
    env.ctx.actuator.tap(Key.MENU_ACCEPT)  # now inside "Inventory"
    assert env.game.s.stack[-1][0] == "Inventory"
    assert interaction_menu_action(env.ctx, "eat_snack").ok


def test_invite_only_session_flow(env):
    res = ensure_invite_only_session(env.ctx)
    assert res.ok, res.trace
    assert env.game.s.session == "invite_only"
    assert env.bb.snapshot().session.type is SessionType.INVITE_ONLY
    again = ensure_invite_only_session(env.ctx)
    assert again.ok and again.data["changed"] is False


def test_session_refuses_without_hud(env):
    env.game.s.mode = "loading"
    env.game.s.loading_until = 1e12
    res = ensure_invite_only_session(env.ctx)
    assert res.outcome is Outcome.FAILED and "HUD" in res.detail


def test_paused_governor_blocks_macro_without_any_keypress(env):
    env.gov.pause()
    res = execute_survival_action(env.ctx, "eat_snack")
    assert res.outcome is Outcome.BLOCKED
    assert env.backend.taps() == []


def test_estop_mid_macro_stops_and_releases(env):
    calls = {"n": 0}
    orig = env.game.on_key

    def on_key(k):
        calls["n"] += 1
        if calls["n"] == 3:
            env.gov.trip_estop("test")
        orig(k)

    env.backend._on_key_down = on_key
    res = run_macro(env.ctx, "eat", lambda: interaction_menu_action(env.ctx, "eat_snack"))
    assert res.outcome is Outcome.BLOCKED and "estop" in res.detail
    assert calls["n"] == 3
    assert env.backend.down == set()


def test_cancel_event(env):
    env.ctx.cancel.set()
    res = run_macro(env.ctx, "x", lambda: interaction_menu_action(env.ctx, "eat_snack"))
    assert res.outcome is Outcome.CANCELLED


def test_null_ocr_fails_loudly():
    e = make_env(ocr="null")
    e.ctx.perception.ocr = NullOcr()
    res = run_macro(e.ctx, "x", lambda: interaction_menu_action(e.ctx, "eat_snack"))
    assert res.outcome is Outcome.FAILED and "OCR" in res.detail


def test_unknown_action(env):
    assert interaction_menu_action(env.ctx, "fly_to_moon").outcome is Outcome.FAILED


def test_item_not_found(env):
    res = _select_only(env, "Teleport", max_scroll_presses=15)
    assert res.outcome is Outcome.FAILED and "not found" in res.detail


@requires_tesseract
def test_eat_snack_with_real_tesseract_ocr():
    e = make_env(ocr="tesseract")
    e.game.s.health = 0.3
    res = execute_survival_action(e.ctx, "eat_snack")
    assert res.ok, res.trace
    assert e.game.s.snacks["EgoChaser"] == 11


def test_macros_are_thread_safe_against_tick_reads(env):
    stop = threading.Event()

    def reader():
        while not stop.is_set():
            env.bb.snapshot()

    t = threading.Thread(target=reader)
    t.start()
    try:
        assert execute_survival_action(env.ctx, "eat_snack").ok
    finally:
        stop.set()
        t.join()
