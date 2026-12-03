"""Objective line -> skill plan, from editable regex rules (``data/objective_rules.json``).

The classifier only decides *which local skill* fits the objective text; progress is
judged afterwards from the screen (the objective line changing, a shard appearing),
never from the skill having run.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from importlib import resources
from pathlib import Path

from gtao_agent.missions.definition import Mode
from gtao_agent.perception.menu import normalize_label


class Action(StrEnum):
    DRIVE = "drive"
    FLY = "fly"
    WALK = "walk"
    ENTER_VEHICLE = "enter_vehicle"
    INTERACT = "interact"
    EVADE = "evade"
    COMBAT = "combat"
    HOLD_THROTTLE = "hold_throttle"
    WAIT = "wait"
    MINIGAME = "minigame"
    HANDOFF = "handoff"


#: rule actions that depend on how the player is currently travelling
_TRAVEL = "travel"


@dataclass(frozen=True)
class ObjectiveRule:
    id: str
    pattern: re.Pattern[str]
    action: str
    note: str = ""


@dataclass(frozen=True)
class ObjectivePlan:
    action: Action
    rule_id: str
    text: str
    note: str = ""


def _compile(data: dict[str, object]) -> tuple[ObjectiveRule, ...]:
    rules = []
    for r in data["rules"]:  # type: ignore[attr-defined]
        rules.append(
            ObjectiveRule(r["id"], re.compile(r["pattern"], re.IGNORECASE), r["action"], r.get("note", ""))
        )
    for r in rules:
        if r.action != _TRAVEL and r.action not in Action.__members__.values():
            raise ValueError(f"objective rule {r.id!r}: unknown action {r.action!r}")
    return tuple(rules)


@cache
def default_rules() -> tuple[ObjectiveRule, ...]:
    raw = resources.files("gtao_agent").joinpath("data/objective_rules.json").read_text(encoding="utf-8")
    return _compile(json.loads(raw))


def load_rules(path: Path) -> tuple[ObjectiveRule, ...]:
    return _compile(json.loads(path.read_text(encoding="utf-8")))


def classify_objective(
    text: str, mode: Mode, rules: tuple[ObjectiveRule, ...] | None = None
) -> ObjectivePlan:
    t = normalize_label(text)
    for rule in rules if rules is not None else default_rules():
        if rule.pattern.search(t):
            if rule.action == _TRAVEL:
                action = {"vehicle": Action.DRIVE, "aircraft": Action.FLY, "on_foot": Action.WALK}[mode]
            else:
                action = Action(rule.action)
            return ObjectivePlan(action, rule.id, text, rule.note)
    return ObjectivePlan(Action.HANDOFF, "unmatched", text, "no rule matches this objective")
