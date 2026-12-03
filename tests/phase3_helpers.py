"""Shared rig for the Phase 3 heist workflow tests (SYNTHETIC mission simulator)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from gtao_agent.actuation.base import GuardedActuator
from gtao_agent.actuation.dryrun import DryRunActuator
from gtao_agent.core.blackboard import Blackboard
from gtao_agent.core.clock import FakeClock
from gtao_agent.macros.base import MacroContext, MacroResult
from gtao_agent.memory.db import Memory
from gtao_agent.missions.definition import HeistDef, MissionDef, load_heist
from gtao_agent.missions.runner import HANDOFF_PAUSE, HeistRunner, RunnerConfig
from gtao_agent.perception.engine import PerceptionEngine
from gtao_agent.perception.layout import HudLayout
from gtao_agent.perception.ocr import OcrBackend
from gtao_agent.safety.governor import SafetyGovernor
from gtao_agent.sim.mission_sim import MissionScript, MissionWorld, cluckin_bell_scripts
from gtao_agent.sim.oracle_ocr import OracleOcr


class ScheduledClock(FakeClock):
    """FakeClock that fires ``when(predicate, action)`` hooks as virtual time passes.

    Lets a test interrupt the agent at an exact *game state* (e.g. three seconds into a
    given mission step) from inside the single-threaded simulation.
    """

    def __init__(self) -> None:
        super().__init__()
        self._hooks: list[tuple[Callable[[], bool], Callable[[], None]]] = []
        self.fired: list[float] = []

    def when(self, predicate: Callable[[], bool], action: Callable[[], None]) -> None:
        self._hooks.append((predicate, action))

    def sleep(self, seconds: float) -> None:
        super().sleep(seconds)
        for hook in list(self._hooks):
            pred, action = hook
            if pred():
                self._hooks.remove(hook)
                self.fired.append(self.monotonic())
                action()


@dataclass
class HeistRig:
    clock: ScheduledClock
    bb: Blackboard
    gov: SafetyGovernor
    backend: DryRunActuator
    act: GuardedActuator
    world: MissionWorld
    memory: Memory
    heist: HeistDef
    ocr: OcrBackend
    events: list[tuple[float, str, str, dict[str, Any]]] = field(default_factory=list)
    human_requests: list[str] = field(default_factory=list)
    ctx: MacroContext | None = None

    def new_ctx(self) -> MacroContext:
        self.ctx = MacroContext(
            self.act, self.world, PerceptionEngine(HudLayout(), self.ocr), self.clock, self.bb
        )
        return self.ctx

    def runner(self, cfg: RunnerConfig | None = None, **kw: Any) -> HeistRunner:
        ctx = self.new_ctx()

        def request_human(reason: str) -> None:
            self.human_requests.append(reason)
            self.gov.pause(HANDOFF_PAUSE)

        return HeistRunner(
            ctx,
            self.memory,
            self.heist,
            cfg or RunnerConfig(),
            now_utc=self.clock.utcnow,
            on_event=lambda k, d, data: self.events.append((self.clock.monotonic(), k, d, data)),
            request_human=request_human,
            **kw,
        )

    def run(self, cfg: RunnerConfig | None = None, resume: bool = True, **kw: Any) -> MacroResult:
        return self.runner(cfg, **kw).run(resume=resume)

    def kinds(self) -> list[str]:
        return [k for _, k, _, _ in self.events]

    def released(self) -> bool:
        return not self.backend.down and all(v == 0 for v in self.backend.axes.values())

    def in_step(self, mission_id: str, step: int, after_s: float = 0.0) -> Callable[[], bool]:
        w = self.world

        def pred() -> bool:
            s = w.script
            return (
                w.phase == "mission"
                and s is not None
                and s.id == mission_id
                and w.step_idx == step
                and self.clock.monotonic() - w.step_t >= after_s
            )

        return pred


def subset(
    ids: list[str] | None = None, scripts: list[MissionScript] | None = None
) -> tuple[HeistDef, list[MissionScript]]:
    """Heist definition + simulator scripts restricted to ``ids`` (default: all six)."""
    heist = load_heist("cluckin_bell")
    all_scripts = scripts if scripts is not None else cluckin_bell_scripts()
    if ids is None:
        return heist, all_scripts
    missions = [m for m in heist.missions if m.id in ids] or [
        MissionDef(id=s.id, title=s.title) for s in all_scripts if s.id in ids
    ]
    return heist.model_copy(update={"missions": missions}), [s for s in all_scripts if s.id in ids]


def make_rig(
    ids: list[str] | None = None,
    *,
    analog: bool = True,
    scripts: list[MissionScript] | None = None,
    heist: HeistDef | None = None,
    ocr: str = "oracle",
    memory: Memory | None = None,
    **world_kw: Any,
) -> HeistRig:
    clock = ScheduledClock()
    bb = Blackboard(clock.monotonic)
    gov = SafetyGovernor(clock, bb)
    backend = DryRunActuator(clock.monotonic, analog=analog)
    h, sc = subset(ids, scripts)
    world = MissionWorld(clock.monotonic, backend, sc, **world_kw)
    act = GuardedActuator(backend, gov, clock)
    engine_ocr: OcrBackend
    if ocr == "tesseract":
        from gtao_agent.perception.ocr import TesseractOcr

        engine_ocr = TesseractOcr()
    else:
        engine_ocr = OracleOcr(world)
    return HeistRig(clock, bb, gov, backend, act, world, memory or Memory(), heist or h, engine_ocr)
