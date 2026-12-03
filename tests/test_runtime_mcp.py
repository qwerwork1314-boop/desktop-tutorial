import asyncio
import base64
import json
import threading
from pathlib import Path

import pytest

from gtao_agent.config import AgentConfig
from gtao_agent.core.blackboard import OrgStatus
from gtao_agent.core.clock import FakeClock
from gtao_agent.macros.base import MacroResult, Outcome
from gtao_agent.mcp_server.skills import SkillFacade
from gtao_agent.runtime import build_runtime

SPEC_TOOLS = {
    "ensure_invite_only_session",
    "manage_org_and_vehicle",
    "navigate_to_objective",
    "execute_combat_or_stealth",
    "solve_minigame",
    "configure_heist_board",
    "handle_mission_failure",
    "run_heist",
    "emergency_stop",
}


@pytest.fixture
def rt():
    cfg = AgentConfig(capture="sim", ocr="sim_oracle", db_path=Path(":memory:"))
    r = build_runtime(cfg, FakeClock())
    yield r
    r.stop()


def test_runtime_starts_paused_and_tick_publishes(rt):
    assert not rt.governor.permit().allowed  # start_paused default
    obs = rt.tick()
    assert obs is not None and obs.hud_visible
    assert rt.blackboard.snapshot().player.health == pytest.approx(1.0, abs=0.03)


def test_skills_blocked_until_human_resumes(rt):
    f = SkillFacade(rt)
    assert f.manage_org_and_vehicle("register_ceo")["outcome"] == "blocked"
    rt.governor.resume(None)
    res = f.manage_org_and_vehicle("register_ceo")
    assert res["outcome"] == "ok" and res["verification"] == "UNVERIFIED"
    assert rt.blackboard.snapshot().session.org is OrgStatus.CEO
    assert rt.tool_history[-1]["tool"] == "manage_org_and_vehicle"


def test_stubs_are_explicit(rt):
    f = SkillFacade(rt)
    for res in (
        f.navigate_to_objective("foot", False, 10),
        f.navigate_to_objective("drive", True, 10),
        f.solve_minigame("casino_fingerprint", 10),
        f.configure_heist_board("cayo_perico", "stealth", "{}", "{}"),
        f.manage_org_and_vehicle("call_mechanic"),
    ):
        assert res["outcome"] == "stub" and res["verification"] == "STUB" and not res["ok"]


def test_mission_failure_tool_is_implemented_and_reads_the_screen(rt):
    f = SkillFacade(rt)
    assert f.handle_mission_failure("quick_restart")["outcome"] == "blocked"  # still paused
    rt.governor.resume(None)
    res = f.handle_mission_failure("replan")
    assert res["outcome"] == "failed" and "not on a MISSION FAILED screen" in res["detail"]
    assert f.handle_mission_failure("explode")["outcome"] == "failed"


def test_combat_stub_toggles_auto_snacks(rt):
    f = SkillFacade(rt)
    assert rt.survival.cfg.enabled is False
    assert f.execute_combat_or_stealth("combat_cover", True, 10)["outcome"] == "stub"
    assert rt.survival.cfg.enabled is True


def test_emergency_stop_latches(rt):
    rt.governor.resume(None)
    f = SkillFacade(rt)
    assert f.emergency_stop("looks wrong")["ok"]
    assert rt.governor.estopped
    assert f.eat_snack_or_armor("snack")["outcome"] == "blocked"


def test_single_skill_slot(rt):
    started, release = threading.Event(), threading.Event()

    def slow(ctx):
        started.set()
        release.wait(5)
        return MacroResult(Outcome.OK)

    t = threading.Thread(target=rt.run_skill, args=("slow", slow))
    t.start()
    started.wait(5)
    assert rt.run_skill("other", lambda c: MacroResult(Outcome.OK)).outcome is Outcome.BUSY
    release.set()
    t.join()


def test_crashing_skill_is_contained(rt):
    res = rt.run_skill("boom", lambda ctx: 1 / 0)  # type: ignore[arg-type,return-value]
    assert res.outcome is Outcome.FAILED and "ZeroDivisionError" in res.detail
    assert rt.blackboard.snapshot().controller.active_skill is None


def test_resources(rt):
    rt.tick()
    f = SkillFacade(rt)
    st = f.session_status()
    assert st["capture"]["source"] == "simulated_game" and st["actuator"]["backend"] == "dry_run"
    frame = f.vision_frame(max_width=320)
    assert frame["available"] and base64.b64decode(frame["png_base64"])[:4] == b"\x89PNG"
    assert f.heist_schedule()["cooldowns"] == []
    assert f.history("cayo_perico")["attempts"] == 0


def test_survival_policy_runs_from_tick(rt):
    rt.governor.resume(None)
    rt.survival.cfg.enabled = True
    rt.frames.inner.s.health = 0.2  # type: ignore[attr-defined]
    rt.tick()
    for _ in range(200):
        if not rt.skill_busy and rt.frames.inner.s.snacks["EgoChaser"] == 11:  # type: ignore[attr-defined]
            break
        threading.Event().wait(0.01)
    assert rt.frames.inner.s.snacks["EgoChaser"] == 11  # type: ignore[attr-defined]


def test_watchdog_stall_pauses_runtime(rt):
    rt.governor.resume(None)
    game = rt.frames.inner
    game.s.mode = "loading"  # type: ignore[attr-defined]
    game.s.loading_until = 1e12  # type: ignore[attr-defined]
    rt.tick()
    rt.clock.advance(rt.cfg.watchdog.black_stall_s + 1)  # type: ignore[attr-defined]
    rt.tick()
    assert "watchdog_black_screen_stalled" in rt.governor.pause_reasons
    assert any(e.kind == "watchdog:black_screen_stalled" for e in rt.events)


def test_mcp_server_contract(rt):
    pytest.importorskip("mcp")
    from gtao_agent.mcp_server.server import build_server

    server = build_server(SkillFacade(rt))

    async def go():
        tools = {t.name for t in await server.list_tools()}
        assert tools >= SPEC_TOOLS
        resources = {str(r.uri) for r in await server.list_resources()}
        assert {
            "gtao://session/status",
            "gtao://player/state",
            "gtao://heist/schedule",
            "gtao://vision/frame",
        } <= resources
        templates = {t.uri_template for t in await server.list_resource_templates()}
        assert "gtao://memory/history/{heist_id}" in templates
        assert "gtao://heist/progress/{heist_id}" in templates
        prog = json.loads(list(await server.read_resource("gtao://heist/progress/cluckin_bell"))[0].content)
        assert prog["progress"] is None and len(prog["missions"]) == 6
        res = await server.call_tool("solve_minigame", {"type": "casino_fingerprint"})
        payload = json.loads(res.content[0].text)
        assert payload["outcome"] == "stub"
        res = await server.call_tool("manage_org_and_vehicle", {"action": "spawn_kosatka"})
        assert json.loads(res.content[0].text)["outcome"] == "blocked"  # runtime still paused
        contents = list(await server.read_resource("gtao://memory/history/cayo_perico"))
        assert json.loads(contents[0].content)["heist_id"] == "cayo_perico"
        status = json.loads(list(await server.read_resource("gtao://session/status"))[0].content)
        assert status["safety"]["paused"] is True

    asyncio.run(go())


@pytest.mark.parametrize(
    ("capture", "call"),
    [
        ("sim_drive", lambda f: f.navigate_to_objective("drive", False, 240)),
        ("sim_heli", lambda f: f.navigate_to_objective("heli", False, 300)),
        ("sim_fingerprint", lambda f: f.solve_minigame("cayo_fingerprint", 120)),
    ],
)
def test_phase2_skills_through_facade(capture, call):
    r = build_runtime(AgentConfig(capture=capture, ocr="none", db_path=Path(":memory:")), FakeClock())
    try:
        f = SkillFacade(r)
        assert call(f)["outcome"] == "blocked"  # runtime starts paused
        r.governor.resume(None)
        res = call(f)
        assert res["outcome"] == "ok", res["detail"]
        assert res["verification"] == "UNVERIFIED"
    finally:
        r.stop()


def test_sim_capture_requires_dry_run():
    with pytest.raises(ValueError):
        build_runtime(AgentConfig(capture="sim_drive", actuator="win_sendinput", db_path=Path(":memory:")))
