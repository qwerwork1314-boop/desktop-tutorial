"""System 2 strategic loop (Codex).  Runs at <= 0.1 Hz; never touches per-frame control."""

from __future__ import annotations

import json
import logging
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from gtao_agent.orchestrator.codex import CodexRun, CodexRunner
from gtao_agent.orchestrator.goals import GoalContract, parse_goal_rule_based

log = logging.getLogger(__name__)

SYSTEM_PREAMBLE = """\
You are the strategic orchestrator (System 2) for an external, screen-only GTA V agent.
Hard rules:
- Use only the MCP server "gtao" (resources gtao://..., macro tools). Do not edit files or run shell commands.
- Never attempt per-frame driving, aiming, flight or minigame timing; those are local controllers.
- A tool result with outcome "stub" means the capability does not exist yet. Report it; do not pretend.
- If session status shows estopped or paused, do nothing except report status.
- Prefer stopping (emergency_stop) over guessing when the screen state is unclear.
"""


class StrategyDecision(BaseModel):
    status: Literal["continue", "done", "blocked", "need_human"]
    summary: str
    actions_taken: list[str]
    next_step: str
    blockers: list[str]


@dataclass
class StrategistRecord:
    goal_id: str
    decision: StrategyDecision | None
    run_ok: bool
    error: str
    usage: dict[str, int]
    duration_s: float
    tool_calls: list[dict[str, Any]] = field(default_factory=list)


class Strategist:
    def __init__(self, runner: CodexRunner | None) -> None:
        self.runner = runner
        self.history: deque[StrategistRecord] = deque(maxlen=100)

    def parse_goal(self, text: str) -> tuple[GoalContract, str]:
        """NL -> GoalContract via Codex structured output; falls back to rules offline."""
        if self.runner is not None:
            prompt = (
                "Convert the operator command into a GoalContract JSON object. Do not call any tools.\n"
                f"Command: {text!r}"
            )
            run = self.runner.run(prompt, GoalContract.json_schema_for_codex())
            if run.ok:
                try:
                    data = run.parsed()
                    data["raw_text"] = text
                    return GoalContract.model_validate(data), "codex"
                except (ValidationError, json.JSONDecodeError, TypeError) as e:
                    log.warning("codex goal output invalid (%s); using rule-based parser", e)
            else:
                log.warning("codex goal parse failed: %s", run.error)
        return parse_goal_rule_based(text), "rules"

    def build_prompt(self, goal: GoalContract, recent: list[str]) -> str:
        return (
            SYSTEM_PREAMBLE
            + "\nGoal contract:\n"
            + goal.model_dump_json(indent=1)
            + "\nRecent local events:\n"
            + ("\n".join(recent[-20:]) or "(none)")
            + "\n\nRead gtao://session/status and gtao://player/state, take at most a few macro-level tool "
            "actions toward the goal, then answer with the StrategyDecision JSON."
        )

    def step(self, goal: GoalContract, recent_events: list[str]) -> StrategistRecord:
        if self.runner is None:
            rec = StrategistRecord(goal.goal_id, None, False, "codex disabled", {}, 0.0)
            self.history.append(rec)
            return rec
        run: CodexRun = self.runner.run(self.build_prompt(goal, recent_events), _decision_schema())
        decision = None
        error = run.error
        if run.ok:
            try:
                decision = StrategyDecision.model_validate_json(run.final_message)
            except ValidationError as e:
                error = f"invalid decision JSON: {e.errors()[:2]}"
        rec = StrategistRecord(
            goal.goal_id,
            decision,
            run.ok and decision is not None,
            error,
            run.usage,
            run.duration_s,
            run.tool_calls,
        )
        self.history.append(rec)
        return rec


def _decision_schema() -> dict[str, Any]:
    from gtao_agent.orchestrator.goals import _strictify

    schema: dict[str, Any] = _strictify(StrategyDecision.model_json_schema())
    return schema
