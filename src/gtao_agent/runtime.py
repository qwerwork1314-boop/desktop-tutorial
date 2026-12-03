"""AgentRuntime: wires System 1 (perception/safety/actuation/macros) together.

* a tick thread runs perception + watchdog + survival policy at ``tick_hz``;
* a single skill slot executes macros (one at a time, never concurrently);
* everything observable goes to the Blackboard; notable events go to a ring buffer.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from gtao_agent.actuation.base import ActuatorBackend, GuardedActuator
from gtao_agent.actuation.dryrun import DryRunActuator
from gtao_agent.capture.base import Frame, FrameSource
from gtao_agent.config import AgentConfig
from gtao_agent.core.blackboard import Blackboard
from gtao_agent.core.clock import Clock, SystemClock
from gtao_agent.macros.base import MacroContext, MacroResult, Outcome
from gtao_agent.macros.survival import SurvivalConfig, SurvivalPolicy, execute_survival_action
from gtao_agent.memory.db import Memory
from gtao_agent.perception.engine import HudObservation, PerceptionEngine, publish
from gtao_agent.perception.layout import HudLayout
from gtao_agent.perception.ocr import NullOcr, OcrBackend, TesseractOcr, make_default_ocr
from gtao_agent.perception.watchdog import SessionWatchdog, WatchdogConfig, WatchdogEvent
from gtao_agent.safety.governor import PAUSE_USER, SafetyGovernor

PAUSE_SHUTDOWN = "shutdown"

log = logging.getLogger(__name__)


class LockedFrameSource(FrameSource):
    """Serialises access to a FrameSource shared by the tick loop and macros."""

    def __init__(self, inner: FrameSource) -> None:
        self.inner = inner
        self.name = inner.name
        self.verification = inner.verification
        self._lock = threading.Lock()
        self.latest: Frame | None = None

    def grab(self) -> Frame | None:
        with self._lock:
            f = self.inner.grab()
            if f is not None:
                self.latest = f
            return f

    def close(self) -> None:
        self.inner.close()


@dataclass
class RuntimeEvent:
    t: float
    kind: str
    detail: str
    data: dict[str, Any] = field(default_factory=dict)


class AgentRuntime:
    def __init__(
        self,
        cfg: AgentConfig,
        clock: Clock,
        frames: FrameSource,
        backend: ActuatorBackend,
        ocr: OcrBackend | None,
        memory: Memory,
        layout: HudLayout | None = None,
    ) -> None:
        self.cfg = cfg
        self.clock = clock
        self.blackboard = Blackboard(clock.monotonic)
        self.governor = SafetyGovernor(
            clock, self.blackboard, cfg.safety.takeover_hold_s, cfg.safety.auto_resume_on_focus
        )
        self.frames = LockedFrameSource(frames)
        self.actuator = GuardedActuator(backend, self.governor, clock, cfg.safety.max_hold_s)
        self.perception = PerceptionEngine(layout or HudLayout(), ocr)
        self.memory = memory
        w = cfg.watchdog
        self.watchdog = SessionWatchdog(
            self.blackboard, WatchdogConfig(w.spinner_stall_s, w.black_stall_s, w.hud_lost_s, w.afk_warn_s)
        )
        s = cfg.survival
        self.survival = SurvivalPolicy(
            SurvivalConfig(
                s.enabled,
                s.health_threshold,
                s.armor_threshold,
                cooldown_s=s.cooldown_s,
                max_actions_per_min=s.max_actions_per_min,
            )
        )
        self.events: deque[RuntimeEvent] = deque(maxlen=500)
        self.tool_history: deque[dict[str, Any]] = deque(maxlen=200)
        self.last_obs: HudObservation | None = None
        self.tick_stats: dict[str, float] = {"fps": 0.0, "last_tick_ms": 0.0}
        self._skill_lock = threading.Lock()
        self._skill_cancel = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._listeners: list[Callable[[RuntimeEvent], None]] = []
        self.governor.on_estop(lambda reason: self._skill_cancel.set())
        if cfg.safety.start_paused:
            self.governor.pause(PAUSE_USER)

    # -- events -----------------------------------------------------------------------
    def emit(self, kind: str, detail: str = "", **data: Any) -> RuntimeEvent:
        ev = RuntimeEvent(self.clock.monotonic(), kind, detail, data)
        self.events.append(ev)
        for cb in list(self._listeners):
            try:
                cb(ev)
            except Exception:
                log.exception("event listener failed")
        return ev

    def on_event(self, cb: Callable[[RuntimeEvent], None]) -> None:
        self._listeners.append(cb)

    # -- skills ----------------------------------------------------------------------------
    @property
    def skill_busy(self) -> bool:
        return self._skill_lock.locked()

    def new_context(self) -> MacroContext:
        return MacroContext(
            self.actuator, self.frames, self.perception, self.clock, self.blackboard, self._skill_cancel
        )

    def run_skill(self, name: str, fn: Callable[[MacroContext], MacroResult]) -> MacroResult:
        if not self._skill_lock.acquire(blocking=False):
            active = self.blackboard.snapshot().controller.active_skill
            return MacroResult(Outcome.BUSY, f"another skill is running: {active}")
        try:
            self._skill_cancel.clear()
            self.blackboard.update("controller", active_skill=name, skill_status="running")
            self.emit("skill_started", name)
            try:
                result = fn(self.new_context())
            except Exception as e:  # defensive: a bug in a skill must not kill the runtime
                log.exception("skill %s crashed", name)
                self.actuator.release_all()
                result = MacroResult(Outcome.FAILED, f"skill crashed: {e!r}")
            self.blackboard.update(
                "controller",
                active_skill=None,
                skill_status=result.outcome.value,
                last_result=result.to_dict(),
            )
            self.emit("skill_finished", f"{name}: {result.outcome.value}", result=result.to_dict())
            return result
        finally:
            self._skill_lock.release()

    def cancel_skill(self) -> None:
        self._skill_cancel.set()

    def emergency_stop(self, reason: str) -> None:
        self.governor.trip_estop(reason)
        self._skill_cancel.set()
        self.emit("estop", reason)

    # -- tick loop -------------------------------------------------------------------------
    def tick(self) -> HudObservation | None:
        t0 = self.clock.monotonic()
        frame = self.frames.grab()
        if frame is None:
            return None
        obs = self.perception.analyze(frame)
        self.last_obs = obs
        publish(self.blackboard, obs)
        last_activity = max(self.actuator.last_injection_time, self._last_human_activity())
        for ev in self.watchdog.observe(obs, last_activity):
            self._on_watchdog(ev)
        self.actuator.enforce_deadman()
        self._maybe_survive(obs)
        self.tick_stats["last_tick_ms"] = (self.clock.monotonic() - t0) * 1000
        return obs

    def _last_human_activity(self) -> float:
        until = self.blackboard.snapshot().safety.manual_takeover_until
        return (until - self.governor.takeover_hold_s) if until else 0.0

    def _on_watchdog(self, ev: WatchdogEvent) -> None:
        self.emit(f"watchdog:{ev.kind}", ev.detail)
        if ev.kind in ("spinner_stalled", "black_screen_stalled") and self.cfg.watchdog.pause_on_stall:
            self.governor.pause("watchdog_" + ev.kind)
            self.cancel_skill()

    def _maybe_survive(self, obs: HudObservation) -> None:
        if not self.governor.permit().allowed:
            return
        action = self.survival.decide(self.blackboard.snapshot().player, obs.t, busy=self.skill_busy)
        if action is None:
            return
        self.survival.record(obs.t)
        threading.Thread(
            target=self.run_skill,
            args=(f"survival:{action}", lambda ctx: execute_survival_action(ctx, action)),
            daemon=True,
        ).start()

    def start(self) -> None:
        period = 1.0 / self.cfg.tick_hz

        def loop() -> None:
            frames, t_window = 0, self.clock.monotonic()
            while not self._stop.is_set():
                start = self.clock.monotonic()
                try:
                    if self.tick() is not None:
                        frames += 1
                except Exception:
                    log.exception("tick failed")
                now = self.clock.monotonic()
                if now - t_window >= 1.0:
                    self.tick_stats["fps"] = frames / (now - t_window)
                    frames, t_window = 0, now
                self._stop.wait(max(0.0, period - (now - start)))

        self._thread = threading.Thread(target=loop, name="system1-tick", daemon=True)
        self._thread.start()

    def stop(self, skill_timeout_s: float = 5.0) -> bool:
        """Shut down: block all actuation first, cancel the skill, wait for it, release.

        Blocking before cancelling closes the race where a skill thread presses a key
        between ``release_all`` and noticing the cancel flag.  Returns False if the
        skill did not finish within ``skill_timeout_s`` (inputs are released anyway).
        """
        self.governor.pause(PAUSE_SHUTDOWN)
        self._stop.set()
        self.cancel_skill()
        finished = self._skill_lock.acquire(timeout=skill_timeout_s)
        if finished:
            self._skill_lock.release()
        else:
            log.error("skill did not stop within %.1fs; inputs released anyway", skill_timeout_s)
        if self._thread:
            self._thread.join(timeout=2)
        self.actuator.release_all()
        self.frames.close()
        return finished


def build_runtime(cfg: AgentConfig, clock: Clock | None = None) -> AgentRuntime:
    """Factory used by the CLI/dashboard/MCP server."""
    clock = clock or SystemClock()
    is_sim = cfg.capture.startswith("sim")
    if is_sim and cfg.actuator != "dry_run":
        raise ValueError("simulated capture sources require actuator='dry_run'")
    if cfg.ocr == "sim_oracle" and cfg.capture not in ("sim", "sim_mission"):
        raise ValueError("ocr='sim_oracle' is only valid with capture='sim' or 'sim_mission'")
    layout = HudLayout.load(cfg.layout_path)
    frames: FrameSource
    on_key = None
    ocr: OcrBackend | None
    if cfg.ocr in ("none", "sim_oracle"):
        ocr = NullOcr()
    elif cfg.ocr == "tesseract":
        ocr = TesseractOcr()
    else:
        ocr = make_default_ocr()

    sim_backend: DryRunActuator | None = None
    if cfg.capture in ("sim_drive", "sim_heli"):
        from gtao_agent.sim.vehicle_sim import DrivingSim, HeliSim, demo_route

        sim_backend = DryRunActuator(clock.monotonic, analog=True)
        if cfg.capture == "sim_drive":
            frames = DrivingSim(clock.monotonic, sim_backend, demo_route().route, layout)
        else:
            frames = HeliSim(clock.monotonic, sim_backend, (450.0, 700.0), layout, start_heading=160.0)
    elif cfg.capture == "sim_mission":
        from gtao_agent.sim.mission_sim import MissionWorld

        sim_backend = DryRunActuator(clock.monotonic, analog=True)
        world = MissionWorld(clock.monotonic, sim_backend, layout=layout)
        frames = world
        if cfg.ocr == "sim_oracle":
            from gtao_agent.sim.oracle_ocr import OracleOcr

            ocr = OracleOcr(world)
    elif cfg.capture == "sim_fingerprint":
        from gtao_agent.sim.fingerprint_sim import FingerprintGame

        fp = FingerprintGame(clock.monotonic, layout, distort=True)
        frames, on_key = fp, fp.on_key
    elif cfg.capture == "sim":
        from gtao_agent.sim.game import SimulatedGame

        game = SimulatedGame(clock.monotonic, layout)
        frames, on_key = game, game.on_key
        if cfg.ocr == "sim_oracle":
            from gtao_agent.sim.oracle_ocr import OracleOcr

            ocr = OracleOcr(game)
    elif cfg.capture == "replay":
        from gtao_agent.capture.replay import FixtureSet, ReplayFrameSource

        if cfg.replay_dir is None:
            raise ValueError("capture='replay' requires replay_dir")
        frames = ReplayFrameSource(FixtureSet.load(cfg.replay_dir), clock.monotonic, loop=True)
    elif cfg.capture == "dxgi":
        from gtao_agent.capture.live import DxgiFrameSource

        frames = DxgiFrameSource(clock.monotonic)
    else:
        from gtao_agent.capture.live import CaptureCardFrameSource

        frames = CaptureCardFrameSource(clock.monotonic, cfg.capture_device)

    backend: ActuatorBackend
    if sim_backend is not None:
        backend = sim_backend
    elif cfg.actuator == "vgamepad":
        from gtao_agent.actuation.vgamepad_backend import VGamepadActuator

        backend = VGamepadActuator()
    elif cfg.actuator == "win_sendinput":
        from gtao_agent.actuation.win_sendinput import WindowsSendInputActuator

        backend = WindowsSendInputActuator()
    else:
        backend = DryRunActuator(clock.monotonic, on_key)

    return AgentRuntime(cfg, clock, frames, backend, ocr, Memory(cfg.db_path), layout)
