"""Heist progress persisted in the SQLite kv store after every stage transition.

What is persisted is exactly what is needed to never repeat a completed step after a
restart: finished missions, whether the current mission was launched, whether its
MISSION PASSED screen was seen (so the payout is recorded once), restart counters and
the objective log.  The game screen stays the authority for *where* we are; this
record says what has already been done.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from gtao_agent.memory.db import Memory


@dataclass
class HeistProgress:
    heist_id: str
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    completed: list[str] = field(default_factory=list)
    #: subset of ``completed`` credited from screen evidence (a later mission was on offer)
    #: rather than from a MISSION PASSED screen this agent saw: no payout was recorded
    inferred: list[str] = field(default_factory=list)
    current: str | None = None
    stage: str = "start"
    launched: bool = False  # lobby "start" was confirmed by the screen for ``current``
    passed_seen: bool = False  # MISSION PASSED observed for ``current``
    payout_recorded: bool = False
    preflight_done: bool = False
    session_verified: bool = False
    attempt_id: int | None = None
    payouts: dict[str, int | None] = field(default_factory=dict)
    restarts: dict[str, int] = field(default_factory=dict)
    quits: dict[str, int] = field(default_factory=dict)
    objective_log: list[dict[str, Any]] = field(default_factory=list)
    handoff: dict[str, Any] | None = None
    done: bool = False
    updated: str = ""

    @staticmethod
    def key(heist_id: str) -> str:
        return f"heist:{heist_id}:progress"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HeistProgress:
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)


def load_progress(memory: Memory, heist_id: str) -> HeistProgress | None:
    data = memory.kv_get(HeistProgress.key(heist_id))
    return HeistProgress.from_dict(data) if data else None


def save_progress(memory: Memory, progress: HeistProgress, now_iso: str) -> None:
    progress.updated = now_iso
    progress.objective_log = progress.objective_log[-200:]
    memory.kv_set(HeistProgress.key(progress.heist_id), progress.to_dict())


def clear_progress(memory: Memory, heist_id: str) -> None:
    memory.kv_set(HeistProgress.key(heist_id), None)
