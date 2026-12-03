"""Phase 3 building blocks: mission-screen perception, objective rules, payout parsing,
progress persistence, and the on-foot / evade / combat skills (SYNTHETIC frames)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from conftest import requires_tesseract
from gtao_agent.actuation.types import Axis
from gtao_agent.capture.base import Frame
from gtao_agent.controllers.combat import clear_hostiles
from gtao_agent.controllers.evade import evade_wanted
from gtao_agent.controllers.on_foot import walk_to_objective
from gtao_agent.core.blackboard import SessionType
from gtao_agent.macros.base import Outcome
from gtao_agent.memory.db import Memory
from gtao_agent.missions.definition import available_heists, load_heist
from gtao_agent.missions.objectives import Action, classify_objective
from gtao_agent.missions.progress import HeistProgress, clear_progress, load_progress, save_progress
from gtao_agent.perception import detectors as det
from gtao_agent.perception.layout import HudLayout
from gtao_agent.perception.mission import MissionPerception, ScreenKind, parse_payout
from gtao_agent.sim.mission_sim import FAIL_ROWS, LOBBY_ROWS, Enemy, MissionScript, Step
from phase3_helpers import make_rig


def _screen(rig, frame: Frame | None = None):
    mp = MissionPerception(HudLayout(), rig.ocr, mission_titles=rig.heist.titles)
    return mp.read(frame or rig.world.grab())


def _rig_at(phase: str, **kw):
    rig = make_rig(["slush_fund"], **kw)
    w = rig.world
    if phase == "mission":
        w._set_body("foot", (0.0, 110.0), 0.0)  # missions start on foot, as after the intro
        w._go("mission")
        w._start_step()
    elif phase == "lobby":
        w.lobby_sel = w.lobby_initial_row
        w._go("lobby")
    elif phase == "loading":
        w._load(30.0, "cutscene")
    elif phase == "failed":
        w.fail_reason = "The van was destroyed."
        w._go("failed")
        rig.clock.advance(w.fail_menu_delay_s + 0.1)
    elif phase == "passed":
        w._go("passed")
        rig.clock.advance(w.results_delay_s + 0.1)
    else:
        w._go(phase)
    return rig


# -- classification on every screen kind ------------------------------------------------------------
@pytest.mark.parametrize(
    ("phase", "kind"),
    [
        ("freemode", ScreenKind.GAMEPLAY),
        ("phone", ScreenKind.PHONE),
        ("lobby", ScreenKind.LOBBY),
        ("loading", ScreenKind.LOADING),
        ("cutscene", ScreenKind.CUTSCENE),
        ("title", ScreenKind.TITLE_CARD),
        ("mission", ScreenKind.GAMEPLAY),
        ("passed", ScreenKind.PASSED),
        ("failed", ScreenKind.FAILED),
    ],
)
def test_screen_kinds_oracle(phase, kind):
    s = _screen(_rig_at(phase))
    assert s.kind is kind, s.summary()


def test_screen_details_oracle():
    s = _screen(_rig_at("lobby"))
    assert s.menu_title == "Slush Fund" and s.menu_rows == tuple(LOBBY_ROWS) and s.menu_selected == 1
    s = _screen(_rig_at("passed"))
    assert s.shard == "MISSION PASSED" and s.shard_sub == "Slush Fund" and s.payout == 25000
    s = _screen(_rig_at("failed"))
    assert (
        s.shard_sub == "The van was destroyed." and s.menu_rows == tuple(FAIL_ROWS) and s.menu_selected == 0
    )
    s = _screen(_rig_at("mission"))
    assert s.in_mission and s.objective == "Go to the laundering van." and s.hud_visible
    s = _screen(_rig_at("phone"))
    assert s.phone == "Vincent" and not s.in_mission
    s = _screen(_rig_at("title"))
    assert s.shard == "Slush Fund"


def test_passed_screen_before_results_has_no_payout_yet():
    rig = make_rig(["slush_fund"])
    rig.world._go("passed")
    s = _screen(rig)
    assert s.kind is ScreenKind.PASSED and s.payout is None


def test_unknown_screen_is_not_mistaken_for_gameplay():
    rig = make_rig(["slush_fund"], unknown_windows=[(0.0, 1e9)])
    s = _screen(rig)
    assert s.kind is ScreenKind.UNKNOWN and not s.hud_visible
    assert any("unavailable" in n for n in s.notes)


@pytest.mark.parametrize("grey", [20, 34, 48, 60, 80])
def test_flat_grey_screen_is_not_an_empty_health_bar(grey):
    """Regression: a dark grey screen used to read as 'HUD visible, health 0'."""
    img = np.full((1080, 1920, 3), grey, np.uint8)
    assert det.read_bar(img, HudLayout().health) is None


def test_real_empty_and_low_health_bars_still_read():
    L = HudLayout()
    for colour in (L.health.empty_bgr[0], L.health.empty_bgr[1]):
        img = np.full((1080, 1920, 3), 90, np.uint8)
        r = L.health.rect.to_px(1920, 1080)
        img[r.y : r.y2, r.x : r.x2] = colour
        bar = det.read_bar(img, L.health)
        assert bar is not None and bar.fill == 0.0


def test_threat_blips_wanted_reticle_and_altimeter():
    rig = _rig_at("mission")
    w = rig.world
    w.enemies = [Enemy(w.body.x + 10.0, w.body.y + 20.0)]
    w.police = [[w.body.x - 15.0, w.body.y - 10.0]]
    w.wanted = 3
    s = _screen(rig)
    assert s.wanted == 3
    assert len(s.enemies) == 1 and len(s.police) == 1
    e = s.enemies[0]
    assert e.bearing_deg == pytest.approx(math.degrees(math.atan2(10, 20)), abs=4)
    assert e.distance_norm == pytest.approx(math.hypot(10, 20) / 40.0, abs=0.06)
    p = s.police[0]
    assert p.bearing_deg == pytest.approx(math.degrees(math.atan2(-15, -10)), abs=5)
    assert not s.reticle_locked
    rig.backend.set_axis(Axis.LEFT_TRIGGER, 1.0)
    w.locked = w.enemies[0]
    assert _screen(rig).reticle_locked
    rig.backend.set_axis(Axis.LEFT_TRIGGER, 0.0)
    w._set_body("heli", (w.body.x, w.body.y), 0.0)
    assert _screen(rig).altimeter


@requires_tesseract
@pytest.mark.parametrize(
    ("phase", "kind"),
    [
        ("lobby", ScreenKind.LOBBY),
        ("passed", ScreenKind.PASSED),
        ("failed", ScreenKind.FAILED),
        ("title", ScreenKind.TITLE_CARD),
        ("mission", ScreenKind.GAMEPLAY),
    ],
)
def test_screen_kinds_with_real_tesseract(phase, kind):
    rig = _rig_at(phase, ocr="tesseract")
    s = _screen(rig)
    assert s.kind is kind, s.summary()
    if phase == "passed":
        assert s.payout == 25000 and "slush" in s.shard_sub.lower()
    if phase == "failed":
        assert any("quick" in r.lower() for r in s.menu_rows)
    if phase == "lobby":
        assert any("start" in r.lower() for r in s.menu_rows) and s.menu_selected == 1
    if phase == "mission":
        assert classify_objective(s.objective, "on_foot").action is Action.WALK, s.objective


# -- objective rules -----------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "mode", "action"),
    [
        ("Go to the laundering site.", "vehicle", Action.DRIVE),
        ("Go to the laundering site.", "on_foot", Action.WALK),
        ("Go to the laundering site.", "aircraft", Action.FLY),
        ("Deliver the cash to the lockup.", "vehicle", Action.DRIVE),
        ("Take the truck to the scrapyard.", "vehicle", Action.DRIVE),
        ("Get in the van.", "on_foot", Action.ENTER_VEHICLE),
        ("Get back in the truck.", "on_foot", Action.ENTER_VEHICLE),
        ("Steal the van.", "on_foot", Action.ENTER_VEHICLE),
        ("Fly to the farm.", "aircraft", Action.FLY),
        ("Collect the cash.", "on_foot", Action.INTERACT),
        ("Pick up the weapons.", "on_foot", Action.INTERACT),
        ("Lose the cops.", "vehicle", Action.EVADE),
        ("Lose your wanted level.", "vehicle", Action.EVADE),
        ("Take out the guards.", "on_foot", Action.COMBAT),
        ("Defend the farm.", "on_foot", Action.COMBAT),
        ("Keep the truck moving.", "vehicle", Action.HOLD_THROTTLE),
        ("Wait for Vincent.", "on_foot", Action.WAIT),
        ("Hack the security panel.", "on_foot", Action.MINIGAME),
        ("Dance with the mascot.", "on_foot", Action.HANDOFF),
        ("", "on_foot", Action.HANDOFF),
    ],
)
def test_objective_classifier(text, mode, action):
    assert classify_objective(text, mode).action is action


def test_ocr_noise_in_objective_still_classifies():
    assert classify_objective("  GO TO the Car Wash .", "vehicle").action is Action.DRIVE
    assert classify_objective("Collect  the  cash", "on_foot").action is Action.INTERACT


# -- payout / definitions / progress -------------------------------------------------------------------
@pytest.mark.parametrize(
    ("lines", "payout"),
    [
        (("Cash  $25,000", "RP 2,500"), 25000),
        (("RP  $1", "Cash $ 500,000"), 500000),  # prefers the cash line
        (("Time 04:12",), None),
        ((), None),
        (("Cash $1.250.000",), 1250000),
    ],
)
def test_parse_payout(lines, payout):
    assert parse_payout(lines) == payout


def test_heist_definition():
    assert "cluckin_bell" in available_heists()
    h = load_heist("cluckin_bell")
    assert len(h.missions) == 6 and h.missions[-1].kind == "finale"
    assert all(m.kind == "setup" for m in h.missions[:-1])
    assert h.verification == "UNVERIFIED" and h.sources
    m = h.by_title("MISSION PASSED Hit and Run")
    assert m is not None and m.id == "hit_and_run"
    m = h.by_title("Disorganised Crime")  # OCR / spelling variant
    assert m is not None and m.id == "disorganized_crime"
    assert h.by_title("Totally Different Job") is None
    assert h.by_title("") is None


def test_progress_roundtrip_and_clear():
    mem = Memory()
    assert load_progress(mem, "cluckin_bell") is None
    p = HeistProgress(
        "cluckin_bell", completed=["slush_fund"], current="breaking_and_entering", launched=True
    )
    p.payouts["slush_fund"] = 25000
    save_progress(mem, p, "2026-01-01T00:00:00+00:00")
    q = load_progress(mem, "cluckin_bell")
    assert q is not None and q == p
    clear_progress(mem, "cluckin_bell")
    assert load_progress(mem, "cluckin_bell") is None
    # unknown keys from a newer version are ignored, not fatal
    mem.kv_set(HeistProgress.key("cluckin_bell"), p.to_dict() | {"future_field": 1})
    assert load_progress(mem, "cluckin_bell") == p


# -- skills -----------------------------------------------------------------------------------------------
def _skill_rig(steps: list[Step], body: str = "foot", analog: bool = True):
    # a trailing step keeps the gameplay HUD up after the skill's objective completes
    steps = [*steps, Step("wait", "Wait here.", seconds=1e9)]
    script = MissionScript("slush_fund", "Slush Fund", (0.0, 0.0), steps, payout=1)
    rig = make_rig(["slush_fund"], scripts=[script], analog=analog)
    w = rig.world
    w._set_body(body, (0.0, 0.0), 20.0)
    w._go("mission")
    w._start_step()
    return rig


@pytest.mark.parametrize("analog", [True, False])
def test_walk_to_objective_on_foot(analog):
    rig = _skill_rig([Step("walk", "Go to the door.", (25.0, -30.0))], analog=analog)
    res = walk_to_objective(rig.new_ctx(), timeout_s=60)
    assert res.ok, res.detail
    assert rig.world.step_done[("slush_fund", 0)] == 1  # the sim saw the player arrive (< 5 m)
    assert rig.released()


def test_walk_without_a_blip_fails_cleanly():
    rig = _skill_rig([])
    res = walk_to_objective(rig.new_ctx(), timeout_s=30)
    assert res.outcome is Outcome.FAILED and "not visible" in res.detail
    assert rig.released()


def test_evade_loses_the_police():
    rig = _skill_rig([Step("evade", "Lose the cops.", count=2)], body="car")
    assert rig.world.wanted == 2 and rig.world.police
    res = evade_wanted(rig.new_ctx(), timeout_s=120)
    assert res.ok, res.detail
    assert rig.world.wanted == 0 and res.data["max_wanted"] == 2
    assert rig.released()


def test_combat_clears_npcs_with_lock_on_only_in_invite_only():
    rig = _skill_rig([Step("combat", "Take out the guards.", count=3)])
    ctx = rig.new_ctx()
    refused = clear_hostiles(ctx, timeout_s=60)
    assert refused.outcome is Outcome.FAILED and refused.data["refused"] == "session_not_invite_only"
    assert rig.world.kills == 0
    assert not [
        e for e in rig.backend.events if e.target in ("left_trigger", "right_trigger") and e.value > 0
    ]
    rig.bb.update("session", type=SessionType.INVITE_ONLY)
    res = clear_hostiles(rig.new_ctx(), timeout_s=60)
    assert res.ok, res.detail
    assert rig.world.kills == 3 and res.data["locks"] >= 3
    assert rig.released()  # both triggers released


def test_combat_on_keyboard_hands_off():
    rig = _skill_rig([Step("combat", "Take out the guards.", count=2)], analog=False)
    rig.bb.update("session", type=SessionType.INVITE_ONLY)
    res = clear_hostiles(rig.new_ctx(), timeout_s=60)
    assert res.outcome is Outcome.FAILED and res.data["handoff"] is True
    assert rig.world.kills == 0
