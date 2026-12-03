"""Benchmark one commit's agent code against a fixed set of SYNTHETIC simulators.

Usage (normally driven by ``benchmarks/compare.py``)::

    python benchmarks/run_suite.py --agent-src SRC --sim-src SIMDIR --label NAME --out FILE [--quick]

``--agent-src`` is the ``src`` directory of the commit under test: its controllers,
macros, perception and OCR are what gets measured.  ``--sim-src`` is the simulator
package directory (``.../gtao_agent/sim``) used for **every** label, so the baseline and
the final commit face byte-identical worlds, routes, menus and seeds.  The simulator
modules are loaded by path and registered as ``gtao_agent.sim.*`` before anything
imports them.

Everything measured here is SYNTHETIC: simulator frames, simulator physics, simulator
menus.  Nothing in this file says anything about the real game.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

SIM_MODULES = [
    "synthetic",
    "game",
    "oracle_ocr",
    "vehicle_sim",
    "fingerprint_sim",
    "scenarios",
    "evaluate",
    "mission_sim",
]


# -- loading -----------------------------------------------------------------------------
def install(agent_src: Path, sim_dir: Path) -> dict[str, str]:
    """Import ``gtao_agent`` from ``agent_src`` and swap in the shared simulator modules."""
    sys.path.insert(0, str(agent_src))
    import gtao_agent
    import gtao_agent.sim as simpkg

    where = Path(gtao_agent.__file__).resolve()
    if agent_src.resolve() not in where.parents:
        raise SystemExit(f"gtao_agent imported from {where}, expected under {agent_src}")
    skipped: dict[str, str] = {}
    for name in SIM_MODULES:
        full = f"gtao_agent.sim.{name}"
        spec = importlib.util.spec_from_file_location(full, sim_dir / f"{name}.py")
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[full] = mod
        try:
            spec.loader.exec_module(mod)
        except ImportError as e:  # e.g. mission_sim needs agent modules a baseline lacks
            del sys.modules[full]
            skipped[name] = f"{type(e).__name__}: {e}"
            continue
        setattr(simpkg, name, mod)
    return skipped


# -- statistics --------------------------------------------------------------------------
def pctl(xs: list[float], q: float) -> float:
    """Nearest-rank percentile (q in 0..100); stable for small samples."""
    if not xs:
        return float("nan")
    s = sorted(xs)
    k = max(0, min(len(s) - 1, int(-(-q * len(s) // 100)) - 1))
    return s[k]


def stats(xs: list[float], digits: int = 2) -> dict[str, Any]:
    if not xs:
        return {"n": 0}
    return {
        "n": len(xs),
        "median": round(statistics.median(xs), digits),
        "p95": round(pctl(xs, 95), digits),
        "min": round(min(xs), digits),
        "max": round(max(xs), digits),
    }


def timed(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> tuple[Any, float]:
    """``(fn(*args, **kwargs), elapsed wall ms)``."""
    t0 = time.perf_counter()
    out = fn(*args, **kwargs)
    return out, (time.perf_counter() - t0) * 1000.0


# -- 1. HUD perception -------------------------------------------------------------------
def bench_hud(n_frames: int, repeats: int) -> dict[str, Any]:
    import numpy as np

    from gtao_agent.capture.base import Frame
    from gtao_agent.perception.engine import PerceptionEngine
    from gtao_agent.perception.layout import HudLayout
    from gtao_agent.sim.synthetic import SyntheticHud, render

    rng = np.random.default_rng(1234)
    frames, truth = [], []
    for i in range(n_frames):
        hud = SyntheticHud(
            health=float(rng.uniform(0.05, 1.0)),
            armor=float(rng.uniform(0.0, 1.0)),
            wanted=int(rng.integers(0, 6)),
            route_heading_deg=float(rng.uniform(0, 360)),
            seed=i,
            dark_background=bool(i % 4 == 0),
        )
        img, _ = render(hud)
        frames.append(Frame(img, float(i), i, "bench"))
        truth.append(hud)
    eng = PerceptionEngine(HudLayout(), None)
    ms: list[float] = []
    h_err: list[float] = []
    stars_ok = 0
    for r in range(repeats):
        for f, t in zip(frames, truth, strict=True):
            obs, dt = timed(eng.analyze, f)
            ms.append(dt)
            if r == 0:
                h_err.append(abs((obs.health if obs.health is not None else -1.0) - float(t.health or 0)))
                stars_ok += int(obs.wanted_level == t.wanted)
    return {
        "analyze_ms": stats(ms),
        "health_abs_err": stats(h_err, 3),
        "wanted_exact": f"{stars_ok}/{len(truth)}",
    }


# -- 2. menu OCR (real Tesseract) -----------------------------------------------------------
def bench_menu_ocr(n_cold: int, n_cached: int) -> dict[str, Any]:
    from gtao_agent.capture.base import Frame
    from gtao_agent.perception.engine import PerceptionEngine
    from gtao_agent.perception.layout import HudLayout
    from gtao_agent.perception.menu import normalize_label
    from gtao_agent.perception.ocr import TesseractOcr
    from gtao_agent.sim.synthetic import SyntheticHud, SyntheticMenu, render

    if not TesseractOcr.available():
        return {"skipped": "tesseract binary not installed"}
    labels = [
        "Inventory",
        "Snacks",
        "Armor",
        "Style",
        "Vehicles",
        "Services",
        "Walk Style",
        "Objectives",
        "Mood",
        "Kill Yourself",
        "Register as a Boss",
        "Health and Ammo",
    ]
    menus = []
    for k in range(6):
        items = labels[k : k + 10]
        menu = SyntheticMenu("Interaction Menu", items, selected=k % 10)
        img, _ = render(SyntheticHud(menu=menu, seed=k))
        menus.append((img, items, k % 10))

    def read(ocr: Any, img: Any, fid: int) -> Any:
        return PerceptionEngine(HudLayout(), ocr).read_menu(Frame(img, float(fid), fid, "bench"))

    cold: list[float] = []
    rows_ok = rows_total = sel_ok = 0
    for i in range(n_cold):
        img, items, sel = menus[i % len(menus)]
        ocr = TesseractOcr()  # fresh instance: empty cache, so this is a true cold read
        obs, dt = timed(read, ocr, img, i)
        cold.append(dt)
        got = [normalize_label(t) for t in obs.items]
        rows_total += len(items)
        rows_ok += sum(1 for a, b in zip(got, items, strict=False) if a == normalize_label(b))
        sel_ok += int(obs.selected == sel)
    warm_ocr = TesseractOcr()
    for img, _, _ in menus:
        read(warm_ocr, img, 0)
    cached: list[float] = []
    for i in range(n_cached):
        img, _, _ = menus[i % len(menus)]
        _, dt = timed(read, warm_ocr, img, 1000 + i)
        cached.append(dt)
    return {
        "cold_read_ms": stats(cold, 1),
        "cached_read_ms": stats(cached, 2),
        "rows_exact": f"{rows_ok}/{rows_total}",
        "selection_exact": f"{sel_ok}/{n_cold}",
    }


# -- 3. menu macros in SimulatedGame ------------------------------------------------------
MACRO_CONDITIONS: dict[str, dict[str, Any]] = {
    "clean": {},
    "latency": {"input_latency_s": 0.12, "accept_latency_s": 0.35},
    "dropped_presses": {"drop_presses": {1, 4}},
    "animated_and_stall": {"animate": True, "stall_windows": [(1000.25, 1000.9)]},
}


def _macro_env(ocr_kind: str, **game_kw: Any) -> tuple[Any, Any, Any, Any]:
    from gtao_agent.actuation.base import GuardedActuator
    from gtao_agent.actuation.dryrun import DryRunActuator
    from gtao_agent.core.blackboard import Blackboard
    from gtao_agent.core.clock import FakeClock
    from gtao_agent.macros.base import MacroContext
    from gtao_agent.perception.engine import PerceptionEngine
    from gtao_agent.perception.layout import HudLayout
    from gtao_agent.perception.ocr import TesseractOcr
    from gtao_agent.safety.governor import SafetyGovernor
    from gtao_agent.sim.game import SimulatedGame
    from gtao_agent.sim.oracle_ocr import OracleOcr

    clock = FakeClock()
    bb = Blackboard(clock.monotonic)
    gov = SafetyGovernor(clock, bb)
    gov.resume(None)
    game = SimulatedGame(clock.monotonic, load_time_s=3.0, **game_kw)
    backend = DryRunActuator(clock.monotonic, game.on_key)
    ocr = OracleOcr(game) if ocr_kind == "oracle" else TesseractOcr()
    ctx = MacroContext(
        GuardedActuator(backend, gov, clock), game, PerceptionEngine(HudLayout(), ocr), clock, bb
    )
    return clock, game, backend, ctx


def bench_macros(ocr_kind: str, runs: int, conditions: list[str]) -> dict[str, Any]:
    from gtao_agent.macros.session import ensure_invite_only_session
    from gtao_agent.macros.survival import execute_survival_action

    out: dict[str, Any] = {}
    for cond in conditions:
        kw = MACRO_CONDITIONS[cond]
        for name in ("eat_snack", "invite_only"):
            game_s, wall, presses = [], [], []
            ok = correct = 0
            details: set[str] = set()
            for _ in range(runs):
                clock, game, backend, ctx = _macro_env(ocr_kind, **kw)
                before = sum(game.s.snacks.values())
                t0 = clock.monotonic()
                t_wall = time.perf_counter()
                try:
                    if name == "eat_snack":
                        res, dt = timed(execute_survival_action, ctx, "eat_snack")
                        good = (
                            res.ok and sum(game.s.snacks.values()) == before - 1 and game.s.mode == "freemode"
                        )
                    else:
                        res, dt = timed(ensure_invite_only_session, ctx, 120.0)
                        good = res.ok and game.s.session == "invite_only" and game.s.mode == "freemode"
                    reported, detail = res.ok, res.detail
                except Exception as e:  # a crash is a failure of the commit under test, not of the harness
                    dt = (time.perf_counter() - t_wall) * 1000.0
                    reported, good, detail = False, False, f"crashed: {type(e).__name__}: {e}"
                    ctx.actuator.release_all()
                ok += int(reported)
                correct += int(good)
                if not reported or not good:
                    details.add(
                        (detail if not reported else f"reported ok but wrong end state: {detail}")[:120]
                    )
                game_s.append(clock.monotonic() - t0)
                wall.append(dt)
                presses.append(float(len(game.key_log)))
            out[f"{name}/{cond}"] = {
                "reported_ok": f"{ok}/{runs}",
                "verified_correct": f"{correct}/{runs}",
                "game_s": stats(game_s),
                "wall_ms": stats(wall, 1),
                "presses": stats(presses, 0),
                "failures": sorted(details),
            }
    return out


# -- 4/5/6. controllers --------------------------------------------------------------------
def _suite(rows: list[dict[str, Any]], extra: list[str]) -> dict[str, Any]:
    ok = [r for r in rows if r["ok"]]
    summary: dict[str, Any] = {
        "success": f"{len(ok)}/{len(rows)}",
        "game_s_all": stats([r["game_s"] for r in rows if r["game_s"] == r["game_s"]]),
        "game_s_successful": stats([r["game_s"] for r in ok]),
        "wall_ms": stats([float(r["wall_ms"]) for r in rows], 0),
        "failed_cases": [r["case"] for r in rows if not r["ok"]],
        "released_all": all(r.get("released", True) for r in rows),
    }
    for key in extra:
        vals = [float(r[key]) for r in rows if r.get(key) is not None]
        summary[key] = stats(vals)
        if key == "collisions":
            summary["collisions_total"] = int(sum(vals))
    summary["cases"] = rows
    return summary


def _safe(case: str, fn: Callable[..., dict[str, Any]], *args: Any, **kwargs: Any) -> dict[str, Any]:
    t0 = time.perf_counter()
    try:
        return fn(*args, **kwargs)
    except Exception as e:  # recorded as a failed case of the commit under test
        return {
            "case": case,
            "outcome": f"crashed: {type(e).__name__}: {e}"[:160],
            "ok": False,
            "game_s": float("nan"),
            "wall_ms": round((time.perf_counter() - t0) * 1000),
        }


def _cfg(kind: str, preset: str | None) -> Any:
    if preset is None:
        return None
    if kind == "drive":
        from gtao_agent.controllers.driving import DriveConfig

        return DriveConfig.preset(preset) if hasattr(DriveConfig, "preset") else None
    from gtao_agent.controllers.flight import FlightConfig

    return FlightConfig.preset(preset) if hasattr(FlightConfig, "preset") else None


def bench_drive(presets: list[str | None], analog_modes: list[bool], quick: bool) -> dict[str, Any]:
    from gtao_agent.sim.evaluate import run_drive_case
    from gtao_agent.sim.scenarios import drive_cases

    cases = drive_cases()
    if quick:
        cases = cases[:4]
    out: dict[str, Any] = {}
    for preset in presets:
        cfg = _cfg("drive", preset)
        if preset is not None and cfg is None:
            out[f"preset={preset}"] = {"skipped": "this commit has no drive presets"}
            continue
        for analog in analog_modes:
            rows = [_safe(c.name, run_drive_case, c, cfg=cfg, analog=analog) for c in cases]
            out[f"preset={preset or 'default'}/{'analog' if analog else 'keyboard'}"] = _suite(
                rows, ["collisions", "max_dev_m", "mean_dev_m", "final_dist_m"]
            )
    return out


def bench_heli(presets: list[str | None], analog_modes: list[bool], quick: bool) -> dict[str, Any]:
    from gtao_agent.sim.evaluate import run_heli_case
    from gtao_agent.sim.scenarios import heli_cases

    cases = heli_cases()
    if quick:
        cases = cases[:3]
    out: dict[str, Any] = {}
    for preset in presets:
        cfg = _cfg("heli", preset)
        if preset is not None and cfg is None:
            out[f"preset={preset}"] = {"skipped": "this commit has no flight presets"}
            continue
        for analog in analog_modes:
            rows = [_safe(c.name, run_heli_case, c, cfg=cfg, analog=analog) for c in cases]
            out[f"preset={preset or 'default'}/{'analog' if analog else 'keyboard'}"] = _suite(
                rows, ["landing_error_m", "max_alt_m"]
            )
    return out


def bench_fingerprint(seeds: list[int]) -> dict[str, Any]:
    from gtao_agent.sim.evaluate import run_fingerprint_case

    rows = [_safe(f"seed{s}", run_fingerprint_case, s, distort=True) for s in seeds]
    return _suite(rows, ["presses", "failed_submits"])


# -- 7. heist end to end ------------------------------------------------------------------
def _heist_conditions() -> dict[str, dict[str, Any]]:
    from gtao_agent.actuation.types import Key

    return {
        "clean": {},
        # every fault the workflow must absorb in one run: slow loads, an unknown screen
        # mid-mission, lost lobby / results presses and one forced mission failure
        "faults": {
            "mission_load_s": {"slush_fund": 60.0, "scene_of_the_crime": 90.0},
            "unknown_at": {("concealed_weapons", 1): 5.0},
            "drop": {("lobby", Key.MENU_ACCEPT): 1, ("passed", Key.MENU_ACCEPT): 1},
            "fail_at": {("hit_and_run", 1): "You died."},
        },
    }


def bench_heist(runs: int, conditions: list[str]) -> dict[str, Any]:
    try:
        from gtao_agent.missions.definition import load_heist
        from gtao_agent.missions.runner import HeistRunner, RunnerConfig
        from gtao_agent.sim.mission_sim import MissionWorld
    except ImportError as e:
        return {"skipped": f"not implemented in this commit ({e})"}
    from gtao_agent.actuation.base import GuardedActuator
    from gtao_agent.actuation.dryrun import DryRunActuator
    from gtao_agent.core.blackboard import Blackboard
    from gtao_agent.core.clock import FakeClock
    from gtao_agent.macros.base import MacroContext
    from gtao_agent.memory.db import Memory
    from gtao_agent.perception.engine import PerceptionEngine
    from gtao_agent.perception.layout import HudLayout
    from gtao_agent.safety.governor import SafetyGovernor
    from gtao_agent.sim.oracle_ocr import OracleOcr

    heist = load_heist("cluckin_bell")
    all_conditions = _heist_conditions()
    out: dict[str, Any] = {}
    for cond in conditions:
        game_s, wall_s = [], []
        ok = correct = 0
        handoffs: list[str] = []
        for seed in range(runs):
            clock = FakeClock()
            bb = Blackboard(clock.monotonic)
            gov = SafetyGovernor(clock, bb)
            gov.resume(None)
            backend = DryRunActuator(clock.monotonic, analog=True)
            world = MissionWorld(clock.monotonic, backend, seed=seed, **all_conditions[cond])
            ctx = MacroContext(
                GuardedActuator(backend, gov, clock),
                world,
                PerceptionEngine(HudLayout(), OracleOcr(world)),
                clock,
                bb,
            )
            runner = HeistRunner(ctx, Memory(), heist, RunnerConfig(), now_utc=clock.utcnow)
            t0 = clock.monotonic()
            res, dt = timed(runner.run, resume=False)
            ids = [m.id for m in heist.missions]
            good = (
                res.ok
                and res.data.get("completed") == ids
                and all(world.launches.get(i) == 1 for i in ids)
                and all(world.results_accepted.get(i) == 1 for i in ids)
            )
            ok += int(res.ok)
            correct += int(good)
            if not res.ok:
                handoffs.append(res.detail[:160])
            game_s.append(clock.monotonic() - t0)
            wall_s.append(dt / 1000.0)
        out[cond] = {
            "reported_ok": f"{ok}/{runs}",
            "verified_correct": f"{correct}/{runs}",
            "game_s": stats(game_s, 1),
            "wall_s": stats(wall_s, 2),
            "failures": handoffs,
        }
    return out


# -- environment -------------------------------------------------------------------------
def environment() -> dict[str, Any]:
    import cv2
    import numpy as np

    env: dict[str, Any] = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "numpy": np.__version__,
        "opencv": cv2.__version__,
    }
    try:
        with open("/proc/cpuinfo") as fh:
            names = [ln.split(":", 1)[1].strip() for ln in fh if ln.startswith("model name")]
        env["cpu"] = names[0] if names else platform.processor()
    except OSError:
        env["cpu"] = platform.processor()
    try:
        v = subprocess.run(["tesseract", "--version"], capture_output=True, text=True, timeout=10)
        env["tesseract"] = (v.stdout or v.stderr).splitlines()[0]
    except (OSError, subprocess.SubprocessError):
        env["tesseract"] = None
    return env


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent-src", type=Path, required=True)
    ap.add_argument("--sim-src", type=Path, required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--commit", default="")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--quick", action="store_true", help="small samples (smoke test of the harness)")
    ap.add_argument("--only", nargs="*", help="run only these sections")
    a = ap.parse_args(argv)

    skipped_sims = install(a.agent_src, a.sim_src)
    q = a.quick
    sections: dict[str, Callable[[], Any]] = {
        "hud": lambda: bench_hud(20 if q else 60, 1 if q else 5),
        "menu_ocr": lambda: bench_menu_ocr(4 if q else 18, 12 if q else 60),
        "macros_oracle": lambda: bench_macros("oracle", 2 if q else 10, list(MACRO_CONDITIONS)),
        "macros_tesseract": lambda: bench_macros("tesseract", 1 if q else 3, ["clean", "dropped_presses"]),
        "drive": lambda: bench_drive([None, "conservative", "fast", "legacy"], [True, False], q),
        "heli": lambda: bench_heli([None, "conservative", "fast"], [True, False], q),
        "fingerprint": lambda: bench_fingerprint(list(range(4 if q else 12))),
        "heist": lambda: bench_heist(1 if q else 3, ["clean", "faults"]),
    }
    from gtao_agent.perception.ocr import TesseractOcr

    report: dict[str, Any] = {
        "label": a.label,
        "commit": a.commit,
        "agent_src": str(a.agent_src),
        "sim_src": str(a.sim_src),
        "skipped_sim_modules": skipped_sims,
        "quick": q,
        "environment": environment(),
        "results": {},
        "section_wall_s": {},
    }
    for name, fn in sections.items():
        if a.only and name not in a.only:
            continue
        if name == "macros_tesseract" and not TesseractOcr.available():
            report["results"][name] = {"skipped": "tesseract binary not installed"}
            continue
        print(f"[{a.label}] {name} ...", file=sys.stderr, flush=True)
        t0 = time.perf_counter()
        report["results"][name] = fn()
        report["section_wall_s"][name] = round(time.perf_counter() - t0, 1)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(report, indent=1, default=str, ensure_ascii=False))
    print(f"[{a.label}] wrote {a.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
