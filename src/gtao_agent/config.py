"""Agent configuration (TOML file -> validated pydantic model)."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class SurvivalSettings(BaseModel):
    enabled: bool = False  # opt-in: actuates without being asked
    health_threshold: float = Field(0.45, ge=0, le=1)
    armor_threshold: float = Field(0.20, ge=0, le=1)
    cooldown_s: float = 3.0
    max_actions_per_min: int = 8


class WatchdogSettings(BaseModel):
    spinner_stall_s: float = 90.0
    black_stall_s: float = 240.0
    hud_lost_s: float = 30.0
    afk_warn_s: float = 720.0
    pause_on_stall: bool = True


class SafetySettings(BaseModel):
    takeover_hold_s: float = 5.0
    auto_resume_on_focus: bool = False
    window_title: str = "Grand Theft Auto V"
    max_hold_s: float = 10.0
    start_paused: bool = True  # a human must press Resume before anything actuates


class CodexSettings(BaseModel):
    enabled: bool = False
    binary: str = "codex"
    model: str | None = None
    min_interval_s: float = 10.0  # hard floor between strategic calls (System 2 <= 0.1 Hz)
    timeout_s: float = 600.0
    sandbox: Literal["read-only", "workspace-write"] = "read-only"
    mcp_url: str = "http://127.0.0.1:8765/mcp"
    extra_args: list[str] = Field(default_factory=list)


class ControlSettings(BaseModel):
    """Controller presets (see docs/zh-TW/BENCHMARKS.md for the measured trade-offs).

    ``conservative`` is recommended for the first real-game runs: every preset is tuned
    on SYNTHETIC simulators only."""

    drive_preset: Literal["fast", "balanced", "conservative", "legacy"] = "balanced"
    flight_preset: Literal["fast", "balanced", "conservative"] = "balanced"


class HeistSettings(BaseModel):
    """Phase 3 heist workflow (``gtao_agent.missions.runner.RunnerConfig``).

    Every timeout is a recovery trigger, not a pacing timer: stages end on what the
    screen shows.  Defaults are guesses for the real game (UNVERIFIED)."""

    unknown_grace_s: float = Field(20.0, gt=0)
    transition_timeout_s: float = Field(180.0, gt=0)
    await_start_timeout_s: float = Field(600.0, gt=0)
    travel_timeout_s: float = Field(300.0, gt=0)
    objective_attempts: int = Field(3, ge=1, le=10)
    quick_restarts: int = Field(2, ge=0, le=10)
    full_restarts: int = Field(1, ge=0, le=5)
    #: 0 = stop and return on a handoff; > 0 = wait this long for the human to press Resume
    handoff_wait_s: float = Field(0.0, ge=0)
    #: switch to an Invite-Only session before the first mission (required for combat)
    preflight_invite_only: bool = True


class AgentConfig(BaseModel):
    locale: Literal["en-US", "zh-TW"] = "en-US"
    capture: Literal[
        "sim", "sim_drive", "sim_heli", "sim_fingerprint", "sim_mission", "replay", "dxgi", "capture_card"
    ] = "sim"
    replay_dir: Path | None = None
    capture_device: int = 0
    actuator: Literal["dry_run", "win_sendinput", "vgamepad"] = "dry_run"
    layout_path: Path | None = None
    db_path: Path = Path("gtao_agent.sqlite3")
    tick_hz: float = Field(30.0, gt=0, le=120)
    #: sim_oracle only with capture="sim" or "sim_mission"
    ocr: Literal["auto", "tesseract", "none", "sim_oracle"] = "auto"
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8765
    survival: SurvivalSettings = Field(default_factory=SurvivalSettings)
    watchdog: WatchdogSettings = Field(default_factory=WatchdogSettings)
    safety: SafetySettings = Field(default_factory=SafetySettings)
    codex: CodexSettings = Field(default_factory=CodexSettings)
    control: ControlSettings = Field(default_factory=ControlSettings)
    heist: HeistSettings = Field(default_factory=HeistSettings)

    @classmethod
    def load(cls, path: Path | None) -> AgentConfig:
        if path is None:
            return cls()
        with path.open("rb") as fh:
            return cls.model_validate(tomllib.load(fh))
