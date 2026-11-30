"""Thread-safe World State Blackboard shared by System 2 (Codex) and System 1.

Writers replace whole immutable section snapshots; readers get consistent copies.
Each section carries the monotonic timestamp of its last update so consumers can
reject stale perception.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum
from typing import Any, TypeVar


class SessionType(StrEnum):
    UNKNOWN = "unknown"
    INVITE_ONLY = "invite_only"
    PUBLIC = "public"
    STORY = "story"
    LOADING = "loading"
    DISCONNECTED = "disconnected"


class NetworkHealth(StrEnum):
    UNKNOWN = "unknown"
    OK = "ok"
    SPINNER = "spinner"  # loading / transaction pending spinner visible
    STALLED = "stalled"  # spinner visible longer than the configured threshold
    ERROR = "error"  # alert / error screen detected


class OrgStatus(StrEnum):
    UNKNOWN = "unknown"
    NONE = "none"
    CEO = "ceo"
    MC = "mc"


@dataclass(frozen=True)
class SessionState:
    type: SessionType = SessionType.UNKNOWN
    network: NetworkHealth = NetworkHealth.UNKNOWN
    org: OrgStatus = OrgStatus.UNKNOWN
    players: int | None = None
    spinner_since: float | None = None
    updated_at: float = 0.0


@dataclass(frozen=True)
class PlayerState:
    health: float | None = None  # 0..1 fraction of bar
    armor: float | None = None  # 0..1
    wanted_level: int | None = None  # 0..5
    snacks: int | None = None  # tracked by memory, not perceivable from HUD
    armor_items: int | None = None
    cash: int | None = None
    bank: int | None = None
    objective_text: str = ""
    location_zone: str = ""
    in_vehicle: bool | None = None
    minimap_visible: bool | None = None
    gps_heading_deg: float | None = None  # route direction relative to minimap "up"
    perception_confidence: float = 0.0
    updated_at: float = 0.0


@dataclass(frozen=True)
class ControllerState:
    active_skill: str | None = None
    skill_status: str = "idle"
    last_result: dict[str, Any] = field(default_factory=dict)
    updated_at: float = 0.0


@dataclass(frozen=True)
class SafetySnapshot:
    estopped: bool = False
    estop_reason: str = ""
    paused: bool = False
    pause_reasons: tuple[str, ...] = ()
    focus_ok: bool | None = None
    manual_takeover_until: float | None = None
    updated_at: float = 0.0


@dataclass(frozen=True)
class WorldState:
    session: SessionState = field(default_factory=SessionState)
    player: PlayerState = field(default_factory=PlayerState)
    controller: ControllerState = field(default_factory=ControllerState)
    safety: SafetySnapshot = field(default_factory=SafetySnapshot)
    version: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


S = TypeVar("S", SessionState, PlayerState, ControllerState, SafetySnapshot)
Listener = Callable[[WorldState], None]

_SECTIONS = ("session", "player", "controller", "safety")


class Blackboard:
    def __init__(self, now: Callable[[], float]) -> None:
        self._now = now
        self._state = WorldState()
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._listeners: list[Listener] = []

    def snapshot(self) -> WorldState:
        with self._lock:
            return self._state

    def update(self, section: str, **changes: Any) -> WorldState:
        """Atomically replace fields of one section; stamps ``updated_at``."""
        if section not in _SECTIONS:
            raise KeyError(f"unknown blackboard section {section!r}")
        with self._cond:
            current = getattr(self._state, section)
            new_section = replace(current, **changes, updated_at=self._now())
            self._state = replace(self._state, **{section: new_section}, version=self._state.version + 1)
            state = self._state
            listeners = list(self._listeners)
            self._cond.notify_all()
        for cb in listeners:
            with contextlib.suppress(Exception):  # listener bugs must never break writers
                cb(state)
        return state

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return unsubscribe

    def wait_for_version(self, version: int, timeout: float) -> WorldState:
        """Block until the state version exceeds ``version`` (real time) or timeout."""
        with self._cond:
            self._cond.wait_for(lambda: self._state.version > version, timeout=timeout)
            return self._state

    def is_fresh(self, section: str, max_age_s: float) -> bool:
        sec = getattr(self.snapshot(), section)
        ts: float = sec.updated_at
        return ts > 0 and (self._now() - ts) <= max_age_s
