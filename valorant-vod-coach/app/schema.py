"""Data models shared by the API, the providers and the validator."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

Category = Literal["crosshair_timing", "positioning_duel", "utility_team"]
Confidence = Literal["high", "medium", "low"]
AnalysisMode = Literal["video", "frames"]

CATEGORY_ZH = {
    "crosshair_timing": "準星／開槍時機",
    "positioning_duel": "站位／對槍選擇",
    "utility_team": "技能／隊友配合",
}
CONFIDENCE_ZH = {"high": "高", "medium": "中", "low": "低"}
MODE_ZH = {"video": "影片模式（送出去音軌短片）", "frames": "影格模式（送出帶時間戳的影格）"}


class MatchMeta(BaseModel):
    map: str = ""
    agent: str = ""
    side: Literal["", "attack", "defense"] = ""
    rank: str = ""


class Segment(BaseModel):
    """A user-selected range, in ORIGINAL video seconds."""
    index: int
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    label: str = ""

    @property
    def duration(self) -> float:
        return self.end - self.start


class FrameInfo(BaseModel):
    id: str                 # e.g. "s0_f012"
    segment_index: int
    t_original: float       # seconds in the ORIGINAL video
    t_rel: float            # seconds relative to segment start
    path: str               # relative to project dir
    kind: Literal["full", "crosshair", "minimap"] = "full"
    candidate_index: Optional[int] = None


class Candidate(BaseModel):
    """A time window that looked worth reviewing (from the low-frequency scan)."""
    segment_index: int
    peak_original: float
    start_original: float
    end_original: float
    score: float
    reason: str


class PreparedSegment(BaseModel):
    segment: Segment
    clip_path: str          # relative to project dir; audio removed
    clip_bytes: int
    clip_has_audio: bool
    width: int
    height: int
    scan: list[tuple[float, float]] = []   # (t_original, activity score)
    candidates: list[Candidate] = []
    frames: list[FrameInfo] = []


class Project(BaseModel):
    id: str
    name: str
    source_path: str
    source_duration: float
    source_width: int = 0
    source_height: int = 0
    source_has_audio: bool = False
    is_short_import: bool = False
    meta: MatchMeta = MatchMeta()
    segments: list[Segment] = []
    prepared: list[PreparedSegment] = []
    prepared_signature: str = ""
    ground_truth: list["GroundTruthEvent"] = []
    created_at: float = 0


class GroundTruthEvent(BaseModel):
    """User-marked reference moment, used to compare providers' timestamp accuracy."""
    t_original: float
    note: str = ""


# ---------------------------------------------------------------- model output
class RawFinding(BaseModel):
    """What the model must return for each finding (times relative to the segment clip)."""
    model_config = ConfigDict(extra="ignore")
    segment_index: int
    start_sec: float
    end_sec: float
    category: Category
    observation: str = Field(description="畫面看到什麼（只寫可見事實）")
    possible_cause: str = Field(description="可能原因；無法從錄像確認時寫「無法判斷」")
    confidence: Confidence
    next_action: str
    evidence_frames: list[str] = []
    cannot_determine: list[str] = Field(default_factory=list, description="無法從畫面判斷的面向")


class RawPriority(BaseModel):
    model_config = ConfigDict(extra="ignore")
    title: str
    finding_indices: list[int]
    why: str = ""


class RawDrill(BaseModel):
    model_config = ConfigDict(extra="ignore")
    focus: str
    minutes: int
    steps: list[str]
    self_check: list[str]


class RawModelOutput(BaseModel):
    model_config = ConfigDict(extra="ignore")
    findings: list[RawFinding]
    priorities: list[RawPriority] = []
    drill: Optional[RawDrill] = None
    notes: str = ""


# ---------------------------------------------------------------- validated report
class Finding(BaseModel):
    id: str
    segment_index: int
    clip_start: float           # relative to segment clip
    clip_end: float
    t_original: float           # seconds in ORIGINAL video (jump target)
    t_original_end: float
    category: Category
    category_zh: str
    observation: str
    possible_cause: str
    confidence: Confidence
    confidence_zh: str
    next_action: str
    evidence_frames: list[str]
    cannot_determine: list[str]
    user_flag: Literal["", "correct", "wrong"] = ""


class RejectedFinding(BaseModel):
    reason: str
    raw: dict


class Priority(BaseModel):
    title: str
    finding_ids: list[str]
    why: str


class Drill(BaseModel):
    focus: str
    minutes: int
    steps: list[str]
    self_check: list[str]


class Usage(BaseModel):
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    thought_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    cost_usd: Optional[float] = None
    cost_note: str = ""


class Analysis(BaseModel):
    id: str
    project_id: str
    provider: str
    model: str
    mode: AnalysisMode
    status: Literal["queued", "running", "done", "failed", "cancelled", "timeout"] = "queued"
    error: str = ""
    created_at: float = 0
    finished_at: float = 0
    latency_seconds: Optional[float] = None
    attempts: int = 0
    plan: dict = {}
    usage: Usage = Usage()
    findings: list[Finding] = []
    rejected: list[RejectedFinding] = []
    priorities: list[Priority] = []
    drill: Optional[Drill] = None
    notes: str = ""
    warnings: list[str] = []
    is_mock: bool = False


Project.model_rebuild()
