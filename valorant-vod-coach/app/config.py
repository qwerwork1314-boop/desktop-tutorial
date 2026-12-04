"""Runtime settings. Everything is read from environment variables (optionally via .env).

API keys are NOT stored here; see app/secrets_store.py.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env", override=False)

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


def _f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _i(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(os.environ.get("VOD_DATA_DIR", PROJECT_ROOT / "data")))
    host: str = field(default_factory=lambda: os.environ.get("VOD_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: _i("VOD_PORT", 8765))
    ffmpeg: str = field(default_factory=lambda: os.environ.get("FFMPEG_BIN", "ffmpeg"))
    ffprobe: str = field(default_factory=lambda: os.environ.get("FFPROBE_BIN", "ffprobe"))

    # Upload / analysis limits
    max_segments: int = field(default_factory=lambda: _i("VOD_MAX_SEGMENTS", 4))
    max_segment_seconds: float = field(default_factory=lambda: _f("VOD_MAX_SEGMENT_SECONDS", 45))
    max_total_upload_seconds: float = field(default_factory=lambda: _f("VOD_MAX_TOTAL_UPLOAD_SECONDS", 120))
    max_upload_mb: float = field(default_factory=lambda: _f("VOD_MAX_UPLOAD_MB", 18))
    analysis_timeout_seconds: float = field(default_factory=lambda: _f("VOD_ANALYSIS_TIMEOUT_SECONDS", 180))
    max_retries: int = field(default_factory=lambda: min(_i("VOD_MAX_RETRIES", 1), 3))

    # Preprocessing
    clip_max_height: int = field(default_factory=lambda: _i("VOD_CLIP_MAX_HEIGHT", 720))
    scan_fps: float = field(default_factory=lambda: _f("VOD_SCAN_FPS", 1.0))
    dense_fps: float = field(default_factory=lambda: _f("VOD_DENSE_FPS", 4.0))
    dense_window_before: float = field(default_factory=lambda: _f("VOD_DENSE_BEFORE", 3.0))
    dense_window_after: float = field(default_factory=lambda: _f("VOD_DENSE_AFTER", 2.0))
    max_candidates_per_segment: int = field(default_factory=lambda: _i("VOD_MAX_CANDIDATES", 3))
    max_frames_per_request: int = field(default_factory=lambda: _i("VOD_MAX_FRAMES", 48))

    # Provider endpoints / models (verified against official docs on 2026-12-04; override if they change)
    gemini_base_url: str = field(default_factory=lambda: os.environ.get(
        "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta"))
    gemini_model: str = field(default_factory=lambda: os.environ.get("GEMINI_MODEL", "gemini-4-hydrogen"))
    gemini_api_revision: str = field(default_factory=lambda: os.environ.get("GEMINI_API_REVISION", "2026-05-20"))
    gemini_video_fps: float = field(default_factory=lambda: _f("GEMINI_VIDEO_FPS", 2.0))
    minimax_base_url: str = field(default_factory=lambda: os.environ.get("MINIMAX_BASE_URL", "https://api.minimax.io/v1"))
    minimax_model: str = field(default_factory=lambda: os.environ.get("MINIMAX_MODEL", "MiniMax-M3.1-Flash"))
    minimax_reasoning_effort: str = field(default_factory=lambda: os.environ.get("MINIMAX_REASONING_EFFORT", "medium"))
    minimax_video_fps: float = field(default_factory=lambda: _f("MINIMAX_VIDEO_FPS", 2.0))
    minimax_detail: str = field(default_factory=lambda: os.environ.get("MINIMAX_DETAIL", "default"))

    mock_scenario: str = field(default_factory=lambda: os.environ.get("MOCK_SCENARIO", "normal"))
    mock_delay_seconds: float = field(default_factory=lambda: _f("MOCK_DELAY_SECONDS", 0.3))

    def ensure_dirs(self) -> None:
        (self.data_dir / "projects").mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    s = Settings()
    s.ensure_dirs()
    return s
