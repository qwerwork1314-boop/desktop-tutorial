"""Phase 3 wiring: runtime (capture="sim_mission"), MCP facade/tools, CLI commands."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from gtao_agent.cli import main
from gtao_agent.config import AgentConfig
from gtao_agent.core.clock import FakeClock
from gtao_agent.mcp_server.skills import SkillFacade
from gtao_agent.missions.definition import load_heist
from gtao_agent.runtime import build_runtime
from gtao_agent.sim.mission_sim import MissionWorld


@pytest.fixture
def rt():
    cfg = AgentConfig(capture="sim_mission", ocr="sim_oracle", db_path=Path(":memory:"))
    r = build_runtime(cfg, FakeClock())
    yield r
    r.stop()


def _world(rt) -> MissionWorld:
    w = rt.frames.inner
    assert isinstance(w, MissionWorld)
    return w


def test_sim_oracle_rejected_for_other_captures():
    with pytest.raises(ValueError, match="sim_oracle"):
        build_runtime(
            AgentConfig(capture="sim_drive", ocr="sim_oracle", db_path=Path(":memory:")), FakeClock()
        )


def test_run_heist_is_blocked_until_the_human_resumes(rt):
    f = SkillFacade(rt)
    res = f.run_heist("cluckin_bell")
    assert res["outcome"] == "blocked"
    assert _world(rt).launches == {}


def test_run_heist_via_facade_records_progress_and_events(rt):
    rt.governor.resume(None)
    f = SkillFacade(rt)
    heist = load_heist("cluckin_bell")
    one = heist.model_copy(update={"missions": heist.missions[:1]})
    res = f.run_heist("cluckin_bell", resume=True, definition=one)
    assert res["outcome"] == "ok", res["detail"]
    assert res["verification"] == "SYNTHETIC_VERIFIED" and res["data"]["source"] == "sim_mission"
    prog = f.heist_progress("cluckin_bell")
    statuses = {m["id"]: m["status"] for m in prog["missions"]}
    assert statuses["slush_fund"] == "completed" and statuses["scene_of_the_crime"] == "pending"
    assert prog["progress"]["completed"] == ["slush_fund"]
    kinds = {e.kind for e in rt.events}
    assert {"heist:start", "heist:launched", "heist:objective", "heist:passed", "heist:done"} <= kinds
    assert rt.tool_history[-1]["tool"] == "run_heist"
    assert rt.memory.heist_summary("cluckin_bell")["successes"] == 1


def test_run_heist_rejects_unknown_heist(rt):
    rt.governor.resume(None)
    res = SkillFacade(rt).run_heist("pacific_standard")
    assert res["outcome"] == "failed" and "unknown heist" in res["detail"]
    assert "error" in SkillFacade(rt).heist_progress("pacific_standard")


def test_handle_mission_failure_reads_and_acts_on_the_failed_screen(rt):
    rt.governor.resume(None)
    w = _world(rt)
    w._set_body("foot", (0.0, 110.0), 0.0)
    w._go("mission")
    w._start_step()
    w.fail_reason = "The van was destroyed."
    w._go("failed")
    rt.clock.advance(w.fail_menu_delay_s + 0.1)
    f = SkillFacade(rt)
    plan = f.handle_mission_failure("replan")
    assert plan["outcome"] == "ok"
    assert plan["data"]["reason"] == "The van was destroyed."
    assert plan["data"]["options"] == ["Quick Restart", "Restart", "Quit"]
    assert w.fail_choices == []  # replan never presses anything
    res = f.handle_mission_failure("abort_to_freemode")
    assert res["outcome"] == "ok", res["detail"]
    assert w.fail_choices == ["Quit"]


def test_mcp_run_heist_tool_and_progress_resource(rt):
    from gtao_agent.mcp_server.server import build_server

    server = build_server(SkillFacade(rt))

    async def go():
        tools = {t.name: t for t in await server.list_tools()}
        assert "run_heist" in tools and "handle_mission_failure" in tools
        res = await server.call_tool("run_heist", {"heist_id": "cluckin_bell"})
        assert json.loads(res.content[0].text)["outcome"] == "blocked"  # runtime starts paused
        contents = list(await server.read_resource("gtao://heist/progress/cluckin_bell"))
        data = json.loads(contents[0].content)
        assert data["name"] == "The Cluckin' Bell Farm Raid" and data["verification"] == "UNVERIFIED"

    asyncio.run(go())


def test_cli_heist_sim_one_mission(capsys):
    assert main(["heist", "--sim", "--limit", "1"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["outcome"] == "ok" and out["completed"] == ["slush_fund"]
    assert out["launches"] == {"slush_fund": 1} and out["results_accepted"] == {"slush_fund": 1}
    assert "NOT an in-game raid" in out["note"]


def test_cli_heist_requires_an_explicit_mode(capsys):
    assert main(["heist"]) == 2
    assert main(["heist", "--live"]) == 2  # default config captures from the simulator
    assert "--live needs a real capture source" in capsys.readouterr().out


def test_cli_heist_sim_resume_uses_the_database(tmp_path, capsys):
    db = str(tmp_path / "progress.sqlite3")
    assert main(["heist", "--sim", "--limit", "1", "--db", db]) == 0
    capsys.readouterr()
    # a second invocation on the same database sees the heist as done and starts fresh
    assert main(["heist", "--sim", "--limit", "1", "--db", db]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["completed"] == ["slush_fund"]


def test_cli_selftest_phase3(capsys):
    assert main(["selftest", "--phase3"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["outcome"] == "ok" and len(out["completed"]) == 6
    assert all(v == 1 for v in out["launches"].values())
