"""Phase 3: the Cluckin' Bell Farm Raid workflow, end to end in the SYNTHETIC mission sim.

A pass here means the workflow logic, the stage engine and the closed-loop skills work
against *simulated* screens; it is not evidence of an in-game raid.
"""

from __future__ import annotations

from typing import Any

import pytest

from gtao_agent.actuation.types import Key
from gtao_agent.core.blackboard import SessionType
from gtao_agent.macros.base import Outcome
from gtao_agent.missions.progress import HeistProgress, load_progress, save_progress
from gtao_agent.missions.runner import HANDOFF_PAUSE, RunnerConfig
from gtao_agent.safety.governor import PAUSE_FOCUS, PAUSE_USER
from gtao_agent.sim.mission_sim import MissionScript, Step, cluckin_bell_scripts
from gtao_agent.status import Verification
from phase3_helpers import HeistRig, make_rig

TWO = ["slush_fund", "breaking_and_entering"]


def income(rig: HeistRig) -> list[tuple[int, str, int]]:
    rows = rig.memory._exec("SELECT amount, source, verified FROM income ORDER BY id").fetchall()
    return [(r["amount"], r["source"], r["verified"]) for r in rows]


def attempts(rig: HeistRig) -> list[tuple[str, str, str | None]]:
    return [(a.phase, a.outcome, a.failure_signature) for a in reversed(rig.memory.attempts(rig.heist.id))]


def assert_each_once(rig: HeistRig, ids: list[str]) -> None:
    w = rig.world
    for script in w.scripts:
        if script.id not in ids:
            continue
        assert w.launches[script.id] == 1, (script.id, dict(w.launches))
        assert w.results_accepted[script.id] == 1, (script.id, dict(w.results_accepted))
        for i in range(len(script.steps)):
            assert w.step_done[(script.id, i)] == 1, (script.id, i, dict(w.step_done))


# -- end-to-end success -------------------------------------------------------------------------
def test_full_heist_end_to_end_success():
    rig = make_rig()
    res = rig.run()
    assert res.ok, (res.detail, res.trace[-20:])
    assert res.verification is Verification.SYNTHETIC_VERIFIED  # a simulator pass, never "verified in game"
    ids = [m.id for m in rig.heist.missions]
    assert ids == [
        "slush_fund",
        "breaking_and_entering",
        "concealed_weapons",
        "hit_and_run",
        "disorganized_crime",
        "scene_of_the_crime",
    ]
    assert res.data["completed"] == ids
    assert_each_once(rig, ids)
    payouts = {s.id: s.payout for s in cluckin_bell_scripts()}
    assert res.data["payouts"] == payouts  # read from the results screen, not assumed
    assert income(rig) == [(payouts[i], f"cluckin_bell:{i}", 1) for i in ids]
    assert attempts(rig) == [(f"prep:{i}", "success", None) for i in ids[:-1]] + [("finale", "success", None)]
    # preflight really switched the (simulated) session before any combat
    assert rig.world.menus.s.session == "invite_only"
    assert rig.bb.snapshot().session.type is SessionType.INVITE_ONLY
    prog = load_progress(rig.memory, "cluckin_bell")
    assert prog is not None and prog.done and prog.handoff is None
    actions = {e["action"] for e in prog.objective_log}
    assert actions >= {
        "walk",
        "enter_vehicle",
        "drive",
        "interact",
        "combat",
        "evade",
        "fly",
        "wait",
        "hold_throttle",
    }
    assert all(e["progressed"] for e in prog.objective_log), [
        e for e in prog.objective_log if not e["progressed"]
    ]
    assert rig.world.phase in ("loading", "done") and rig.released()
    assert rig.world.kills == 7 and not rig.human_requests


# -- slow loading ---------------------------------------------------------------------------------
def test_slow_loading_is_waited_out_without_extra_presses():
    rig = make_rig(["slush_fund"], mission_load_s={"slush_fund": 150.0})
    res = rig.run(RunnerConfig(transition_timeout_s=180.0))
    assert res.ok, res.detail
    assert_each_once(rig, ["slush_fund"])
    assert [k for phase, k in rig.world.key_log if phase == "loading"] == []


def test_loading_longer_than_timeout_hands_off_then_resumes_without_relaunch():
    rig = make_rig(["slush_fund"], mission_load_s={"slush_fund": 400.0})
    res = rig.run(RunnerConfig(transition_timeout_s=180.0))
    assert res.outcome is Outcome.FAILED
    assert res.data["handoff"]["reason"].startswith("stuck on a loading screen")
    assert HANDOFF_PAUSE in rig.gov.pause_reasons and rig.released()
    prog = load_progress(rig.memory, rig.heist.id)
    assert prog is not None and prog.current == "slush_fund" and prog.launched and prog.handoff
    # the human gets past the load and presses Resume: the run continues, nothing is relaunched
    rig.clock.advance(300.0)
    rig.gov.resume(HANDOFF_PAUSE)
    res = rig.run(RunnerConfig(transition_timeout_s=180.0))
    assert res.ok, res.detail
    assert_each_once(rig, ["slush_fund"])
    assert len(income(rig)) == 1


# -- unrecognized screens ------------------------------------------------------------------------
def test_transient_unknown_screen_is_waited_out():
    rig = make_rig(["slush_fund"], unknown_at={("slush_fund", 2): 8.0})
    res = rig.run()
    assert res.ok, res.detail
    assert_each_once(rig, ["slush_fund"])


def test_persistent_unknown_screen_hands_off_without_pressing_anything():
    rig = make_rig(["slush_fund"], unknown_at={("slush_fund", 0): 10_000.0})
    res = rig.run(RunnerConfig(unknown_grace_s=20.0))
    assert res.outcome is Outcome.FAILED
    assert res.data["handoff"]["reason"] == "unrecognized screen"
    assert HANDOFF_PAUSE in rig.gov.pause_reasons and rig.human_requests == ["unrecognized screen"]
    t_unknown = rig.world.step_t
    assert not [
        e for e in rig.backend.events if e.t > t_unknown and e.kind in ("down", "axis") and e.value != 0
    ]
    assert rig.released()


# -- interruption and resume ---------------------------------------------------------------------
def _passed_seen(rig: HeistRig) -> bool:
    """MISSION PASSED + payout persisted (fires while "continue" is being pressed)."""
    p = load_progress(rig.memory, rig.heist.id)
    return p is not None and p.passed_seen


POINTS: dict[str, Any] = {
    "mid_drive": lambda rig: rig.in_step("slush_fund", 2, after_s=3.0),
    "mid_interact_walk": lambda rig: rig.in_step("slush_fund", 3, after_s=0.5),
    "after_lobby_accept": lambda rig: (
        lambda: rig.world.launches["slush_fund"] == 1 and rig.world.phase == "loading"
    ),
    "results_after_continue": lambda rig: lambda: _passed_seen(rig),
    "mid_combat": lambda rig: rig.in_step("breaking_and_entering", 2, after_s=1.0),
}


@pytest.mark.parametrize("point", list(POINTS))
def test_cancel_midway_then_resume_repeats_nothing(point):
    rig = make_rig(TWO)
    rig.clock.when(POINTS[point](rig), lambda: rig.ctx.cancel.set())
    first = rig.run()
    assert rig.clock.fired, "interruption point never reached"
    assert first.outcome is Outcome.CANCELLED, first.detail
    assert rig.released()
    assert load_progress(rig.memory, rig.heist.id) is not None
    second = rig.run()  # new runner, same database: resume
    assert second.ok, (second.detail, second.trace[-20:])
    assert "heist:resume" in rig.kinds()
    assert_each_once(rig, TWO)
    assert [a for _, a, _ in income(rig)] == ["cluckin_bell:slush_fund", "cluckin_bell:breaking_and_entering"]
    assert [o for _, o, _ in attempts(rig)] == ["success", "success"]


def test_cancel_on_results_screen_before_continue_registers():
    """Stopped with MISSION PASSED still on screen and its payout already recorded."""
    rig = make_rig(["slush_fund"], drop={("passed", Key.MENU_ACCEPT): 1})
    rig.clock.when(lambda: _passed_seen(rig), lambda: rig.ctx.cancel.set())
    first = rig.run()
    assert first.outcome is Outcome.CANCELLED and rig.world.phase == "passed"
    assert len(income(rig)) == 1  # recorded before pressing continue
    second = rig.run()
    assert second.ok, second.detail
    assert rig.world.results_accepted["slush_fund"] == 1
    assert len(income(rig)) == 1 and [o for _, o, _ in attempts(rig)] == ["success"]


@pytest.mark.parametrize("how", ["estop", "pause", "focus_loss"])
def test_safety_stop_midway_releases_inputs_and_resume_continues(how):
    rig = make_rig(["slush_fund"])

    def stop() -> None:
        if how == "estop":
            rig.gov.trip_estop("test")
        elif how == "pause":
            rig.gov.pause(PAUSE_USER)
        else:
            rig.gov.set_focus(False)

    rig.clock.when(rig.in_step("slush_fund", 2, after_s=3.0), stop)
    first = rig.run()
    assert first.outcome is Outcome.BLOCKED, first.detail
    assert rig.released()
    # while blocked, a resumed run must not press anything
    n_events = len(rig.backend.events)
    blocked = rig.run()
    assert blocked.outcome is Outcome.BLOCKED
    assert not [e for e in rig.backend.events[n_events:] if e.kind == "down"]
    if how == "estop":
        rig.gov.reset_estop()
    elif how == "pause":
        rig.gov.resume(PAUSE_USER)
    else:
        rig.gov.set_focus(True)
        rig.gov.resume(PAUSE_FOCUS)
    final = rig.run()
    assert final.ok, final.detail
    assert_each_once(rig, ["slush_fund"])
    assert len(income(rig)) == 1


def test_never_relaunches_a_completed_mission():
    rig = make_rig(TWO)
    save_progress(
        rig.memory,
        HeistProgress("cluckin_bell", completed=["slush_fund"], preflight_done=True),
        "2026-01-01T00:00:00+00:00",
    )
    # the (simulated) game offers Slush Fund again
    res = rig.run()
    assert res.outcome is Outcome.FAILED
    assert "already completed" in res.data["handoff"]["reason"]
    assert rig.world.lobby_opens["slush_fund"] == 1 and rig.world.launches["slush_fund"] == 0
    assert rig.world.phase == "freemode"  # backed out of the lobby


# -- failures -------------------------------------------------------------------------------------------
def test_mission_failed_quick_restart_from_checkpoint():
    rig = make_rig(["slush_fund"], fail_at={("slush_fund", 2): "The van was destroyed."})
    res = rig.run()
    assert res.ok, res.detail
    assert rig.world.fail_choices == ["Quick Restart"]
    assert rig.world.launches["slush_fund"] == 1 and rig.world.failures["slush_fund"] == 1
    assert attempts(rig) == [
        ("prep:slush_fund", "failed", "The van was destroyed."),
        ("prep:slush_fund", "success", None),
    ]
    prog = load_progress(rig.memory, rig.heist.id)
    assert prog is not None and prog.restarts == {"slush_fund:quick": 1}
    assert len(income(rig)) == 1


def test_repeated_failures_escalate_to_restart_then_quit_and_hand_off():
    rig = make_rig(["slush_fund"], fail_at={("slush_fund", 1): ["A", "B", "C"]})
    res = rig.run(RunnerConfig(quick_restarts=1, full_restarts=1))
    assert res.outcome is Outcome.FAILED
    assert rig.world.fail_choices == ["Quick Restart", "Restart", "Quit"]
    assert "failed repeatedly" in res.data["handoff"]["reason"]
    assert HANDOFF_PAUSE in rig.gov.pause_reasons
    rig.clock.advance(rig.world.load_time_s + 1)
    rig.world.grab()
    assert rig.world.phase == "freemode" and rig.world.launches["slush_fund"] == 1
    assert [o for _, o, _ in attempts(rig)] == ["failed", "failed", "failed"]
    assert income(rig) == []


def test_failure_menu_that_never_appears_hands_off_without_pressing():
    rig = make_rig(["slush_fund"], fail_at={("slush_fund", 1): "You died."}, fail_menu_delay_s=10_000.0)
    res = rig.run()
    assert res.outcome is Outcome.FAILED
    assert res.data["handoff"]["reason"] == "MISSION FAILED options did not appear"
    assert [k for phase, k in rig.world.key_log if phase == "failed"] == []
    assert rig.world.fail_choices == [] and rig.released()
    assert rig.clock.monotonic() - rig.world.phase_t < 60.0  # bounded, not max_iterations


def test_lost_lobby_press_is_repeated_only_because_the_lobby_did_not_change():
    rig = make_rig(["slush_fund"], drop={("lobby", Key.MENU_ACCEPT): 1})
    res = rig.run()
    assert res.ok, res.detail
    assert rig.world.dropped == [("lobby", Key.MENU_ACCEPT)]
    assert [k for phase, k in rig.world.key_log if phase == "lobby"].count(Key.MENU_ACCEPT) == 2
    assert rig.world.launches["slush_fund"] == 1


def test_lost_results_press_does_not_double_count_income():
    rig = make_rig(["slush_fund"], drop={("passed", Key.MENU_ACCEPT): 1})
    res = rig.run()
    assert res.ok, res.detail
    assert rig.world.results_accepted["slush_fund"] == 1 and len(income(rig)) == 1


# -- handoffs ---------------------------------------------------------------------------------------------
def test_combat_is_refused_without_a_verified_invite_only_session():
    rig = make_rig(["breaking_and_entering"])
    res = rig.run(RunnerConfig(preflight_invite_only=False))
    assert res.outcome is Outcome.FAILED
    assert "Invite-Only" in res.data["handoff"]["reason"]
    # never aimed or fired (the triggers were only used as brake / throttle while driving)
    assert rig.world.aim_s == 0 and rig.world.kills == 0
    assert rig.world.step_done[("breaking_and_entering", 1)] == 1


def test_keyboard_backend_hands_combat_to_the_player():
    rig = make_rig(["breaking_and_entering"], analog=False)
    res = rig.run()
    assert res.outcome is Outcome.FAILED
    assert "gamepad" in res.data["handoff"]["reason"]
    w = rig.world
    assert w.step_done[("breaking_and_entering", 0)] == 1 and w.step_done[("breaking_and_entering", 1)] == 1
    assert w.kills == 0 and w.aim_s == 0 and rig.released()


def _hack_script(objective: str = "Hack the security panel.") -> list[MissionScript]:
    return [
        MissionScript(
            "slush_fund",
            "Slush Fund",
            (0.0, 110.0),
            [
                Step("walk", "Go to the office.", (10.0, 126.0)),
                Step("hack", objective),
                Step("walk", "Go to the exit.", (0.0, 140.0)),
            ],
            payout=1000,
        )
    ]


def test_minigame_is_handed_off_and_the_run_continues_after_the_human_resumes():
    rig = make_rig(["slush_fund"], scripts=_hack_script())

    def human() -> None:
        rig.world.human_complete()
        rig.gov.resume(HANDOFF_PAUSE)

    rig.clock.when(lambda: HANDOFF_PAUSE in rig.gov.pause_reasons, human)
    res = rig.run(RunnerConfig(handoff_wait_s=300.0))
    assert res.ok, res.detail
    assert "heist:handoff" in rig.kinds() and "heist:handoff_resumed" in rig.kinds()
    assert len(rig.human_requests) == 1 and "Hack the security panel." in rig.human_requests[0]
    assert_each_once(rig, ["slush_fund"])


def test_unrecognised_objective_hands_off_then_a_new_run_resumes():
    rig = make_rig(["slush_fund"], scripts=_hack_script("Dance with the mascot."))
    res = rig.run()
    assert res.outcome is Outcome.FAILED
    assert "no rule matches" in res.data["handoff"]["reason"]
    assert res.data["handoff"]["action"] == "handoff"
    rig.world.human_complete()  # the player does it by hand
    rig.gov.resume(HANDOFF_PAUSE)
    res = rig.run()
    assert res.ok, res.detail
    assert_each_once(rig, ["slush_fund"])


def test_mission_finished_by_the_human_while_stopped_is_credited_not_repeated():
    """After a handoff the player finishes the whole mission (results included) by hand;
    the resumed run sees the *next* mission's lobby, credits the earlier one as
    completed (inferred, no payout invented) and never waits for or relaunches it."""
    b_and_e = next(s for s in cluckin_bell_scripts() if s.id == "breaking_and_entering")
    rig = make_rig(TWO, scripts=[*_hack_script(), b_and_e])
    res = rig.run()
    assert res.outcome is Outcome.FAILED and "minigame" in res.data["handoff"]["action"]
    w = rig.world
    with w._lock:  # the player hacks the panel, walks out, and the mission passes
        assert w.script is not None
        w.step_idx = len(w.script.steps)
        w._start_step()
    rig.clock.advance(w.results_delay_s)
    rig.world.grab()
    w.on_key(Key.MENU_ACCEPT)  # the player's own button press on the results screen
    rig.gov.resume(HANDOFF_PAUSE)

    res = rig.run()
    assert res.ok, res.detail
    prog = load_progress(rig.memory, rig.heist.id)
    assert prog is not None
    assert prog.completed == TWO and prog.inferred == ["slush_fund"]
    assert dict(w.launches) == {"slush_fund": 1, "breaking_and_entering": 1}
    assert w.results_accepted["breaking_and_entering"] == 1
    assert "heist:mission_inferred_complete" in rig.kinds()
    # income is recorded only for the PASSED screen the agent actually saw
    assert income(rig) == [(b_and_e.payout, "cluckin_bell:breaking_and_entering", 1)]
    assert [a[:2] for a in attempts(rig)] == [
        ("prep:slush_fund", "success"),
        ("prep:breaking_and_entering", "success"),
    ]


def test_no_mission_start_hands_off_after_the_await_timeout():
    rig = make_rig(["slush_fund"], call_delay_s=1e9)  # the contact never calls
    res = rig.run(RunnerConfig(await_start_timeout_s=60.0))
    assert res.outcome is Outcome.FAILED
    assert res.data["handoff"]["reason"].startswith("no mission start appeared")
    assert res.data["handoff"]["next_mission"] == "Slush Fund"
    assert rig.world.launches["slush_fund"] == 0


def test_injected_skill_failure_is_bounded_by_objective_attempts():
    from gtao_agent.controllers.driving import drive_to_objective
    from gtao_agent.macros.base import MacroResult

    rig = make_rig(["slush_fund"])
    calls: list[str] = []

    def drive_breaks_in_missions(ctx: Any, **kw: Any) -> MacroResult:
        if rig.world.phase != "mission":
            return drive_to_objective(ctx, **kw)  # freemode travel to the corona works
        calls.append("drive")
        return MacroResult(Outcome.FAILED, "engine stalled")

    res = rig.run(RunnerConfig(objective_attempts=3), skills={"drive": drive_breaks_in_missions})
    assert res.outcome is Outcome.FAILED
    reason = res.data["handoff"]["reason"]
    assert "after 3 attempts" in reason and "Go to the car wash." in reason
    assert calls == ["drive"] * 3  # bounded: never a fourth try
    assert rig.released()


def test_unreachable_mission_start_hands_off_after_travel_retries():
    from gtao_agent.macros.base import MacroResult

    rig = make_rig(["slush_fund"])
    calls: list[str] = []

    def no_route(ctx: Any, **kw: Any) -> MacroResult:
        calls.append("drive")
        return MacroResult(Outcome.FAILED, "lost GPS route and objective blip")

    res = rig.run(RunnerConfig(travel_retries=2), skills={"drive": no_route})
    assert res.outcome is Outcome.FAILED
    assert (
        res.data["handoff"]["reason"]
        == "could not reach the mission start: lost GPS route and objective blip"
    )
    assert calls == ["drive"] * 3
