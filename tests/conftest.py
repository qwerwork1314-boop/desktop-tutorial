from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from gtao_agent.actuation.base import GuardedActuator
from gtao_agent.actuation.dryrun import DryRunActuator
from gtao_agent.core.blackboard import Blackboard
from gtao_agent.core.clock import FakeClock
from gtao_agent.macros.base import MacroContext
from gtao_agent.perception.engine import PerceptionEngine
from gtao_agent.perception.layout import HudLayout
from gtao_agent.perception.ocr import OcrBackend, TesseractOcr
from gtao_agent.safety.governor import SafetyGovernor
from gtao_agent.sim.game import SimulatedGame
from gtao_agent.sim.oracle_ocr import OracleOcr

requires_tesseract = pytest.mark.skipif(not TesseractOcr.available(), reason="tesseract not installed")


@dataclass
class SimEnv:
    clock: FakeClock
    bb: Blackboard
    gov: SafetyGovernor
    game: SimulatedGame
    backend: DryRunActuator
    act: GuardedActuator
    ctx: MacroContext


def make_env(ocr: str = "oracle", **game_kw: Any) -> SimEnv:
    clock = FakeClock()
    bb = Blackboard(clock.monotonic)
    gov = SafetyGovernor(clock, bb)
    game = SimulatedGame(clock.monotonic, **game_kw)
    backend = DryRunActuator(clock.monotonic, game.on_key)
    act = GuardedActuator(backend, gov, clock)
    engine_ocr: OcrBackend | None = (
        OracleOcr(game) if ocr == "oracle" else TesseractOcr() if ocr == "tesseract" else None
    )
    ctx = MacroContext(act, game, PerceptionEngine(HudLayout(), engine_ocr), clock, bb)
    return SimEnv(clock, bb, gov, game, backend, act, ctx)


@pytest.fixture
def env() -> SimEnv:
    return make_env()
