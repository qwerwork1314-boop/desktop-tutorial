"""Automatic snack / armor policy (decision) + execution through the Interaction Menu."""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field

from gtao_agent.core.blackboard import PlayerState
from gtao_agent.macros.base import MacroContext, MacroResult, Outcome, run_macro
from gtao_agent.macros.menu_nav import interaction_menu_action

_QTY = re.compile(r"(\d{1,3})\s*/\s*(\d{1,3})")


@dataclass
class SurvivalConfig:
    enabled: bool = True
    health_threshold: float = 0.45
    armor_threshold: float = 0.20
    min_confidence: float = 0.6
    cooldown_s: float = 3.0  # between any two survival actions
    max_actions_per_min: int = 8
    block_when_wanted_at_least: int | None = None  # e.g. 4 to avoid menu use under heavy fire


@dataclass
class SurvivalPolicy:
    cfg: SurvivalConfig = field(default_factory=SurvivalConfig)
    _last_action_t: float = -1e9
    _history: deque[float] = field(default_factory=lambda: deque(maxlen=64))

    def decide(self, player: PlayerState, now: float, busy: bool) -> str | None:
        c = self.cfg
        if not c.enabled or busy:
            return None
        if player.health is None or player.perception_confidence < c.min_confidence:
            return None  # HUD not trustworthy -> do nothing
        if now - self._last_action_t < c.cooldown_s:
            return None
        recent = [t for t in self._history if now - t < 60.0]
        if len(recent) >= c.max_actions_per_min:
            return None
        if (
            c.block_when_wanted_at_least is not None
            and (player.wanted_level or 0) >= c.block_when_wanted_at_least
        ):
            return None
        if player.health < c.health_threshold and player.snacks != 0:
            return "eat_snack"
        if player.armor is not None and player.armor < c.armor_threshold and player.armor_items != 0:
            return "equip_armor"
        return None

    def record(self, now: float) -> None:
        self._last_action_t = now
        self._history.append(now)


def parse_quantity(row_text: str) -> int | None:
    m = _QTY.search(row_text)
    return int(m.group(1)) if m else None


def execute_survival_action(ctx: MacroContext, action: str) -> MacroResult:
    def body() -> MacroResult:
        res = interaction_menu_action(ctx, action)
        if res.ok:
            qty = parse_quantity(str(res.data.get("selected_row_text", "")))
            field_name = "snacks" if action == "eat_snack" else "armor_items"
            if qty is not None:
                # quantity shown before the item was consumed
                ctx.blackboard.update("player", **{field_name: max(0, qty - 1)})
                res.data["remaining_estimate"] = max(0, qty - 1)
        return res

    if action not in ("eat_snack", "equip_armor"):
        return MacroResult(Outcome.FAILED, f"unknown survival action {action}")
    return run_macro(ctx, f"survival:{action}", body)
