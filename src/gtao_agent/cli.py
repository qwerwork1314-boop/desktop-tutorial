"""Command line entry point: ``gtao-agent <command>``."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from gtao_agent.config import AgentConfig

log = logging.getLogger("gtao_agent")


def _cfg(args: argparse.Namespace) -> AgentConfig:
    cfg = AgentConfig.load(Path(args.config) if getattr(args, "config", None) else None)
    if getattr(args, "locale", None):
        cfg.locale = args.locale
    return cfg


def wire_safety(rt: Any) -> list[Any]:
    """Focus watchdog, global E-Stop hotkey and manual-takeover monitor."""
    from gtao_agent.safety.focus import FocusWatchdog, StaticFocusProvider, WindowsFocusProvider
    from gtao_agent.safety.hotkey import GlobalEStopHotkey
    from gtao_agent.safety.human_input import HumanInputMonitor

    started: list[Any] = []
    live = rt.cfg.capture in ("dxgi", "capture_card") or rt.cfg.actuator != "dry_run"
    provider = WindowsFocusProvider() if (live and sys.platform == "win32") else StaticFocusProvider()
    fw = FocusWatchdog(provider, rt.governor, (rt.cfg.safety.window_title,))
    fw.start()
    started.append(fw)
    hk = GlobalEStopHotkey(lambda: rt.emergency_stop("hotkey Ctrl+Shift+Backspace"))
    if hk.start():
        started.append(hk)
    if rt.cfg.actuator != "dry_run":
        him = HumanInputMonitor(
            rt.governor.notify_human_input, lambda: rt.actuator.last_injection_time, rt.clock.monotonic
        )
        if him.start():
            started.append(him)
    return started


def _start_mcp_http(rt: Any) -> threading.Thread:
    from gtao_agent.mcp_server.server import build_server
    from gtao_agent.mcp_server.skills import SkillFacade

    server = build_server(SkillFacade(rt))
    t = threading.Thread(
        target=lambda: server.run("streamable-http", host=rt.cfg.mcp_host, port=rt.cfg.mcp_port),
        name="mcp-http",
        daemon=True,
    )
    t.start()
    return t


def cmd_dashboard(args: argparse.Namespace) -> int:
    from gtao_agent.dashboard.app import Dashboard
    from gtao_agent.i18n import Translator
    from gtao_agent.runtime import build_runtime

    cfg = _cfg(args)
    rt = build_runtime(cfg)
    rt.start()
    wire_safety(rt)
    if args.mcp:
        _start_mcp_http(rt)
    try:
        Dashboard(rt, Translator(cfg.locale)).run()
    finally:
        rt.stop()
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from gtao_agent.mcp_server.server import build_server
    from gtao_agent.mcp_server.skills import SkillFacade
    from gtao_agent.runtime import build_runtime

    cfg = _cfg(args)
    rt = build_runtime(cfg)
    rt.start()
    wire_safety(rt)
    server = build_server(SkillFacade(rt))
    try:
        if args.transport == "stdio":
            server.run("stdio")
        else:
            server.run("streamable-http", host=cfg.mcp_host, port=cfg.mcp_port)
    finally:
        rt.stop()
    return 0


def cmd_calibrate(args: argparse.Namespace) -> int:
    import cv2

    from gtao_agent.capture.base import Frame
    from gtao_agent.perception.engine import PerceptionEngine
    from gtao_agent.perception.layout import HudLayout
    from gtao_agent.perception.ocr import make_default_ocr

    layout = HudLayout.load(Path(args.layout) if args.layout else None)
    img = cv2.imread(args.image, cv2.IMREAD_COLOR)
    if img is None:
        print(f"cannot read {args.image}", file=sys.stderr)
        return 2
    warn = layout.warn_aspect(img.shape[1], img.shape[0])
    obs = PerceptionEngine(layout, make_default_ocr()).analyze(
        Frame(img, 0.0, 0, "calibrate"), want_overlay=True
    )
    for b in obs.overlay:
        cv2.rectangle(img, (b.rect.x, b.rect.y), (b.rect.x2, b.rect.y2), b.color, 2)
        cv2.putText(
            img, b.label, (b.rect.x, max(14, b.rect.y - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, b.color, 1
        )
    cv2.imwrite(args.out, img)
    report = {k: v for k, v in obs.__dict__.items() if k not in ("overlay",)}
    report["aspect_warning"] = warn
    print(json.dumps(report, indent=1, default=str))
    if args.dump_layout:
        Path(args.dump_layout).write_text(layout.model_dump_json(indent=1), encoding="utf-8")
    return 0


def cmd_make_fixtures(args: argparse.Namespace) -> int:
    from gtao_agent.sim.synthetic import SyntheticHud, SyntheticMenu, write_fixture_set

    states = [
        SyntheticHud(health=0.8, armor=0.5, seed=1),
        SyntheticHud(
            health=0.3, armor=0.0, wanted=2, low_health_red=True, seed=2, objective="Go to the Kosatka."
        ),
        SyntheticHud(health=1.0, armor=1.0, wanted=5, spinner=True, route_heading_deg=45, seed=3),
        SyntheticHud(health=None, black_screen=True, spinner=True, spinner_text="Loading", seed=4),
        SyntheticHud(
            health=0.6,
            armor=0.2,
            route_heading_deg=200,
            route_color="yellow",
            seed=5,
            menu=SyntheticMenu("Inventory", ["Body Armor", "Snacks", "Parachutes", "Ammo"], selected=1),
        ),
    ]
    root = write_fixture_set(Path(args.out), states)
    print(f"wrote {len(states)} SYNTHETIC fixtures to {root}")
    return 0


def cmd_selftest(args: argparse.Namespace) -> int:
    from gtao_agent.config import AgentConfig
    from gtao_agent.core.clock import FakeClock
    from gtao_agent.mcp_server.skills import SkillFacade
    from gtao_agent.runtime import build_runtime

    if args.phase2:
        return _selftest_phase2()
    if args.phase3:
        return _run_sim_heist("cluckin_bell", limit=None, db=":memory:", resume=False, keyboard=False)
    cfg = AgentConfig(
        capture="sim", ocr="tesseract" if args.tesseract else "sim_oracle", db_path=Path(":memory:")
    )
    rt = build_runtime(cfg, FakeClock())
    rt.governor.resume(None)
    f = SkillFacade(rt)
    rt.tick()
    out = {
        "note": "SIMULATED game + dry-run actuator; this does not exercise the real game",
        "session_status": f.session_status()["session"],
        "invite_only": f.ensure_invite_only_session(300)["outcome"],
        "register_ceo": f.manage_org_and_vehicle("register_ceo")["outcome"],
        "eat_snack": f.eat_snack_or_armor("snack")["outcome"],
        "navigate_foot_stub": f.navigate_to_objective("foot", False, 10)["outcome"],
    }
    print(json.dumps(out, indent=1, default=str))
    return 0 if out["invite_only"] == "ok" and out["eat_snack"] == "ok" else 1


def _selftest_phase2() -> int:
    from gtao_agent.config import AgentConfig
    from gtao_agent.core.clock import FakeClock
    from gtao_agent.mcp_server.skills import SkillFacade
    from gtao_agent.runtime import build_runtime

    out: dict[str, Any] = {"note": "SIMULATED vehicles/minigame + dry-run actuator; not the real game"}
    ok = True
    runs: tuple[tuple[str, Callable[[SkillFacade], dict[str, Any]]], ...] = (
        ("sim_drive", lambda f: f.navigate_to_objective("drive", False, 240)),
        ("sim_heli", lambda f: f.navigate_to_objective("heli", False, 300)),
        ("sim_fingerprint", lambda f: f.solve_minigame("cayo_fingerprint", 120)),
    )
    for capture, call in runs:
        rt = build_runtime(AgentConfig(capture=capture, ocr="none", db_path=Path(":memory:")), FakeClock())
        rt.governor.resume(None)
        res = call(SkillFacade(rt))
        rt.stop()
        out[capture] = {"outcome": res["outcome"], "detail": res["detail"], "data": res["data"]}
        ok = ok and res["outcome"] == "ok"
    print(json.dumps(out, indent=1, default=str))
    return 0 if ok else 1


def _run_sim_heist(heist_id: str, limit: int | None, db: str, resume: bool, keyboard: bool) -> int:
    """Run the heist workflow against the SYNTHETIC mission simulator in virtual time."""
    import time

    from gtao_agent.actuation.dryrun import DryRunActuator
    from gtao_agent.config import AgentConfig
    from gtao_agent.core.clock import FakeClock
    from gtao_agent.mcp_server.skills import SkillFacade
    from gtao_agent.memory.db import Memory
    from gtao_agent.missions.definition import load_heist
    from gtao_agent.perception.layout import HudLayout
    from gtao_agent.runtime import AgentRuntime
    from gtao_agent.sim.mission_sim import MissionWorld, cluckin_bell_scripts
    from gtao_agent.sim.oracle_ocr import OracleOcr

    if heist_id != "cluckin_bell":
        print(json.dumps({"error": f"no simulator script for {heist_id!r}"}))
        return 2
    clock = FakeClock()
    backend = DryRunActuator(clock.monotonic, analog=not keyboard)
    scripts = cluckin_bell_scripts()[: limit or None]
    world = MissionWorld(clock.monotonic, backend, scripts)
    cfg = AgentConfig(capture="sim_mission", ocr="sim_oracle", db_path=Path(db))
    rt = AgentRuntime(cfg, clock, world, backend, OracleOcr(world), Memory(cfg.db_path), HudLayout())
    rt.governor.resume(None)
    facade = SkillFacade(rt)
    heist = load_heist(heist_id)
    if limit:  # run the first ``limit`` missions only (quick demo)
        heist = heist.model_copy(update={"missions": heist.missions[:limit]})
    wall = time.perf_counter()
    try:
        res = facade.run_heist(heist_id, resume=resume, definition=heist)
    finally:
        rt.stop()
    out = {
        "note": "SIMULATED mission flow + dry-run actuator; a simulator pass is NOT an in-game raid",
        "outcome": res["outcome"],
        "detail": res["detail"],
        "verification": res["verification"],
        "game_seconds": round(clock.monotonic() - 1000.0, 1),
        "wall_seconds": round(time.perf_counter() - wall, 1),
        "completed": res["data"].get("completed"),
        "payouts": res["data"].get("payouts"),
        "launches": dict(world.launches),
        "results_accepted": dict(world.results_accepted),
        "handoff": res["data"].get("handoff"),
    }
    print(json.dumps(out, indent=1, default=str))
    return 0 if res["outcome"] == "ok" else 1


def cmd_heist(args: argparse.Namespace) -> int:
    """Run a heist workflow: ``--sim`` in the simulator, ``--live`` on the configured game capture."""
    if args.sim:
        return _run_sim_heist(args.heist_id, args.limit, args.db or ":memory:", not args.fresh, args.keyboard)
    if not args.live:
        print(
            "choose --sim (simulator) or --live (real game: read docs/zh-TW/USER_GUIDE.md and the ToS warning first)"
        )
        return 2
    import time

    from gtao_agent.mcp_server.skills import SkillFacade
    from gtao_agent.runtime import build_runtime
    from gtao_agent.safety.governor import PAUSE_USER

    cfg = _cfg(args)
    if cfg.capture.startswith("sim"):
        print("--live needs a real capture source in --config (capture = dxgi / capture_card)")
        return 2
    print(
        "WARNING: automating GTA Online can violate Rockstar's Terms of Service and risk your account.\n"
        "Inputs are released on Ctrl+Shift+Backspace (E-Stop), focus loss, or any manual input."
    )
    rt = build_runtime(cfg)
    rt.start()
    wire_safety(rt)
    try:
        for i in range(args.countdown, 0, -1):
            print(f"starting in {i}s - switch to the game window")
            time.sleep(1)
        rt.governor.resume(PAUSE_USER)
        res = SkillFacade(rt).run_heist(args.heist_id, resume=not args.fresh)
        print(json.dumps(res, indent=1, default=str, ensure_ascii=False))
        return 0 if res["outcome"] == "ok" else 1
    finally:
        rt.stop()


def cmd_bench(args: argparse.Namespace) -> int:
    """Measure perception / OCR latency; with --config, on your real capture source."""
    import statistics
    import time

    from gtao_agent.capture.base import Frame
    from gtao_agent.perception.engine import PerceptionEngine
    from gtao_agent.perception.layout import HudLayout
    from gtao_agent.perception.ocr import NullOcr, make_default_ocr
    from gtao_agent.runtime import build_runtime
    from gtao_agent.sim.synthetic import SyntheticHud, SyntheticMenu, render

    cfg = _cfg(args)
    cfg.db_path = Path(":memory:")
    rt = build_runtime(cfg)
    report: dict[str, Any] = {"capture": cfg.capture}
    grab_ms, hud_ms = [], []
    for _ in range(args.frames):
        t0 = time.perf_counter()
        frame = rt.frames.grab()
        t1 = time.perf_counter()
        if frame is None:
            continue
        rt.perception.analyze(frame)
        grab_ms.append((t1 - t0) * 1000)
        hud_ms.append((time.perf_counter() - t1) * 1000)
    rt.stop()
    if hud_ms:
        report["grab_ms_median"] = round(statistics.median(grab_ms), 2)
        report["hud_analyze_ms_median"] = round(statistics.median(hud_ms), 2)
        report["hud_analyze_ms_p95"] = round(sorted(hud_ms)[int(0.95 * (len(hud_ms) - 1))], 2)
        report["max_tick_hz"] = round(
            1000 / max(1e-3, statistics.median(grab_ms) + statistics.median(hud_ms))
        )
    ocr = make_default_ocr()
    report["ocr_backend"] = ocr.name
    if not isinstance(ocr, NullOcr):
        items = [f"Menu item {i}" for i in range(10)]
        img, _ = render(SyntheticHud(menu=SyntheticMenu("Interaction Menu", items, selected=2)))
        eng = PerceptionEngine(HudLayout(), ocr)
        t0 = time.perf_counter()
        eng.read_menu(Frame(img, 0, 0, "bench"))
        report["menu_read_cold_ms"] = round((time.perf_counter() - t0) * 1000)
        t0 = time.perf_counter()
        eng.read_menu(Frame(img, 1, 1, "bench"))
        report["menu_read_cached_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    print(json.dumps(report, indent=1))
    return 0


def cmd_goal(args: argparse.Namespace) -> int:
    from gtao_agent.core.clock import SystemClock
    from gtao_agent.orchestrator.codex import CodexCli
    from gtao_agent.orchestrator.strategist import Strategist

    cfg = _cfg(args)
    runner = CodexCli(cfg.codex, SystemClock().monotonic) if args.codex else None
    goal, source = Strategist(runner).parse_goal(args.text)
    print(json.dumps({"source": source, "goal": goal.model_dump()}, indent=1, ensure_ascii=False))
    return 0


def cmd_codex_config(args: argparse.Namespace) -> int:
    cfg = _cfg(args)
    print(
        "# Add to ~/.codex/config.toml (then run: gtao-agent dashboard --mcp)\n"
        "[mcp_servers.gtao]\n"
        f'url = "{cfg.codex.mcp_url}"\n'
        "\n# Or let Codex spawn a headless runtime over stdio instead:\n"
        "# [mcp_servers.gtao]\n"
        '# command = "gtao-agent"\n'
        '# args = ["mcp", "--transport", "stdio", "--config", "C:/path/to/agent.toml"]\n'
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="gtao-agent", description=__doc__)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name: str, fn: Any, help_: str) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("--config", help="agent TOML config")
        sp.add_argument("--locale", choices=["en-US", "zh-TW"])
        sp.set_defaults(fn=fn)
        return sp

    d = add("dashboard", cmd_dashboard, "run runtime + desktop dashboard")
    d.add_argument("--mcp", action="store_true", help="also serve MCP over streamable HTTP")
    m = add("mcp", cmd_mcp, "run headless runtime + MCP server")
    m.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    c = add("calibrate", cmd_calibrate, "draw HUD regions/detections over a screenshot")
    c.add_argument("--image", required=True)
    c.add_argument("--out", default="calibration.png")
    c.add_argument("--layout")
    c.add_argument("--dump-layout", help="write the effective layout JSON here for editing")
    mf = add("make-fixtures", cmd_make_fixtures, "write a SYNTHETIC fixture set")
    mf.add_argument("out")
    st = add("selftest", cmd_selftest, "run macros against the built-in simulator")
    st.add_argument(
        "--tesseract", action="store_true", help="use real Tesseract OCR instead of the sim oracle"
    )
    st.add_argument(
        "--phase2", action="store_true", help="run driving, helicopter and fingerprint solver sims"
    )
    st.add_argument(
        "--phase3", action="store_true", help="run the Cluckin' Bell heist workflow in the mission simulator"
    )
    h = add("heist", cmd_heist, "run a heist workflow (setups -> finale -> results)")
    h.add_argument("heist_id", nargs="?", default="cluckin_bell")
    mode = h.add_mutually_exclusive_group()
    mode.add_argument("--sim", action="store_true", help="SYNTHETIC mission simulator in virtual time")
    mode.add_argument("--live", action="store_true", help="real game via the configured capture/actuator")
    h.add_argument("--fresh", action="store_true", help="ignore saved progress and start a new run")
    h.add_argument("--db", help="SQLite file for progress (sim default: in-memory)")
    h.add_argument("--limit", type=int, help="sim only: run the first N missions")
    h.add_argument("--keyboard", action="store_true", help="sim only: keyboard backend instead of a gamepad")
    h.add_argument("--countdown", type=int, default=5, help="live only: seconds before inputs start")
    b = add("bench", cmd_bench, "measure capture/perception/OCR latency (use --config for your real capture)")
    b.add_argument("--frames", type=int, default=120)
    g = add("goal", cmd_goal, "parse a natural-language command into a GoalContract")
    g.add_argument("text")
    g.add_argument("--codex", action="store_true", help="use Codex structured output (else rule-based)")
    add("codex-config", cmd_codex_config, "print the Codex MCP configuration snippet")

    args = p.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    return int(args.fn(args))


if __name__ == "__main__":
    raise SystemExit(main())
