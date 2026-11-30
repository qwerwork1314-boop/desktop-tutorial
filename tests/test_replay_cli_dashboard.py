import json
import os
import sys

import pytest

from gtao_agent.capture.replay import FixtureSet, ReplayFrameSource
from gtao_agent.cli import main
from gtao_agent.config import AgentConfig
from gtao_agent.core.clock import FakeClock
from gtao_agent.dashboard.viewmodel import RED, build_view
from gtao_agent.i18n import Translator
from gtao_agent.perception.engine import PerceptionEngine
from gtao_agent.perception.layout import HudLayout
from gtao_agent.runtime import build_runtime


def test_fixture_set_roundtrip_through_perception(tmp_path):
    assert main(["make-fixtures", str(tmp_path / "fx")]) == 0
    fs = FixtureSet.load(tmp_path / "fx")
    assert fs.origin == "synthetic" and len(fs.frames) == 5
    src = ReplayFrameSource(fs, FakeClock().monotonic)
    eng = PerceptionEngine(HudLayout(), None)
    for ff in fs.frames:
        obs = eng.analyze(src.grab())
        lab = ff.labels
        if lab["health"] is None:
            assert not obs.hud_visible
        else:
            assert obs.health == pytest.approx(lab["health"], abs=0.03)
            assert obs.wanted_level == lab["wanted"]
        assert obs.spinner == lab["spinner"]
    assert src.grab() is None


def test_fixture_manifest_requires_origin(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps({"frames": []}))
    with pytest.raises(ValueError):
        FixtureSet.load(tmp_path)


def test_cli_goal_and_codex_config(capsys):
    assert main(["goal", "run cayo perico stealth"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["source"] == "rules" and out["goal"]["steps"][0]["activity"] == "cayo_perico"
    assert main(["codex-config"]) == 0
    assert "[mcp_servers.gtao]" in capsys.readouterr().out


def test_cli_selftest(capsys):
    assert main(["selftest"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["invite_only"] == "ok" and out["navigate_foot_stub"] == "stub"


def test_cli_calibrate(tmp_path, capsys):
    import cv2

    from gtao_agent.sim.synthetic import SyntheticHud, render

    img, _ = render(SyntheticHud(health=0.4, wanted=1))
    cv2.imwrite(str(tmp_path / "shot.png"), img)
    rc = main(
        [
            "calibrate",
            "--image",
            str(tmp_path / "shot.png"),
            "--out",
            str(tmp_path / "cal.png"),
            "--dump-layout",
            str(tmp_path / "layout.json"),
        ]
    )
    assert rc == 0 and (tmp_path / "cal.png").exists() and (tmp_path / "layout.json").exists()
    report = json.loads(capsys.readouterr().out)
    assert report["wanted_level"] == 1 and report["aspect_warning"] is None


def test_viewmodel_locales_and_estop():
    rt = build_runtime(AgentConfig(capture="sim", ocr="none", db_path=":memory:"), FakeClock())  # type: ignore[arg-type]
    rt.tick()
    rt.memory.start_cooldown("cayo_perico_solo", rt.clock.utcnow())
    en = build_view(rt, Translator("en-US"))
    assert en.session.text == "Session: Unknown" and "Paused" in en.safety.text
    assert en.cooldown_lines[0][1] == "144 min remaining"
    rt.emergency_stop("test")
    zh = build_view(rt, Translator("zh-TW"))
    assert zh.safety.color == RED and "緊急停止已啟動" in zh.safety.text
    assert zh.buttons["lang"] == "English"
    rt.stop()


def _tk_ok() -> bool:
    try:
        import tkinter  # noqa: F401
    except ImportError:
        return False
    return sys.platform == "win32" or bool(os.environ.get("DISPLAY"))


@pytest.mark.skipif(not _tk_ok(), reason="needs tkinter and a display")
def test_dashboard_builds_and_refreshes():
    from gtao_agent.dashboard.app import Dashboard

    rt = build_runtime(AgentConfig(capture="sim", ocr="none", db_path=":memory:"), FakeClock())  # type: ignore[arg-type]
    rt.tick()
    d = Dashboard(rt, Translator("en-US"))
    d.refresh()
    d.toggle_language()
    assert d.btn_lang.cget("text") == "English"
    d.btn_estop.invoke()
    assert rt.governor.estopped
    d.root.destroy()
    rt.stop()
