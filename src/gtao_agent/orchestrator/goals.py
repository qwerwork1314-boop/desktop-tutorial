"""Goal Contracts: structured form of natural-language operator commands."""

from __future__ import annotations

import re
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

Mode = Literal["online_solo_heist", "online_coop_heist", "online_rotation", "story", "training"]
ActivityId = Literal[
    "cayo_perico",
    "cluckin_bell",
    "vip_contract",
    "auto_shop_contract",
    "salvage_yard",
    "diamond_casino",
    "doomsday",
    "apartment_heist",
    "survival_refill",
    "session_setup",
]


class GoalStep(BaseModel):
    activity: ActivityId
    approach: str | None = None
    stop_before: str | None = None  # e.g. "finale_lobby"


class GoalContract(BaseModel):
    goal_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    raw_text: str
    mode: Mode
    require_invite_only: bool = True
    steps: list[GoalStep] = Field(default_factory=list)
    duration_hours: float | None = None
    optimize: Literal["gta_per_hour", "completion", "none"] = "none"
    pause_for_humans: bool = False
    notes: str = ""

    @classmethod
    def json_schema_for_codex(cls) -> dict[str, Any]:
        """Strict JSON schema (all properties required, no extras) for ``--output-schema``."""
        schema: dict[str, Any] = _strictify(cls.model_json_schema())
        return schema


def _strictify(node: Any) -> Any:
    if isinstance(node, dict):
        node = {k: _strictify(v) for k, v in node.items() if k not in ("default", "title")}
        if node.get("type") == "object" and "properties" in node:
            node["required"] = list(node["properties"].keys())
            node["additionalProperties"] = False
        return node
    if isinstance(node, list):
        return [_strictify(v) for v in node]
    return node


_HOURS = re.compile(r"(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hour|hours)\b", re.I)


def parse_goal_rule_based(text: str) -> GoalContract:
    """Deterministic offline fallback parser (used when Codex is disabled/unavailable)."""
    t = text.lower()
    steps: list[GoalStep] = []
    if "refill" in t or "snack" in t or "armor" in t or "armour" in t:
        steps.append(GoalStep(activity="survival_refill"))
    if "cayo" in t:
        steps.append(GoalStep(activity="cayo_perico", approach="stealth" if "stealth" in t else None))
    if "cluckin" in t:
        steps.append(GoalStep(activity="cluckin_bell"))
    if "casino" in t:
        approach = (
            "big_con"
            if "big con" in t
            else "silent_sneaky"
            if "silent" in t
            else "aggressive"
            if "aggressive" in t
            else None
        )
        steps.append(
            GoalStep(
                activity="diamond_casino",
                approach=approach,
                stop_before="finale_lobby" if "pause" in t or "friends" in t else None,
            )
        )
    if "doomsday" in t:
        steps.append(GoalStep(activity="doomsday"))
    if "contract" in t and "dre" in t:
        steps.append(GoalStep(activity="vip_contract"))
    hours = _HOURS.search(t)
    if "story" in t:
        mode: Mode = "story"
    elif "calibrat" in t or "training" in t:
        mode = "training"
    elif "maximi" in t or "rotat" in t or "per hour" in t or "/hour" in t:
        mode = "online_rotation"
    elif any(s.activity in ("diamond_casino", "doomsday", "apartment_heist") for s in steps) or "friend" in t:
        mode = "online_coop_heist"
    else:
        mode = "online_solo_heist"
    return GoalContract(
        raw_text=text,
        mode=mode,
        require_invite_only=mode != "story" and "public" not in t,
        steps=steps,
        duration_hours=float(hours.group(1)) if hours else None,
        optimize="gta_per_hour" if mode == "online_rotation" else "completion" if steps else "none",
        pause_for_humans="friend" in t or "pause at" in t,
    )
