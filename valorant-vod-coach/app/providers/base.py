"""Provider interface. Each provider builds its OWN request format; nothing is shared on the wire."""
from __future__ import annotations

import base64
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import httpx

from ..config import Settings
from ..schema import MatchMeta, PreparedSegment, Usage


@dataclass
class ModelInfo:
    id: str
    label: str
    modes: list[str]                      # "video" and/or "frames"
    input_usd_per_m: Optional[float]      # None = price unknown
    output_usd_per_m: Optional[float]
    price_source: str = ""                # where/when the price was checked


@dataclass
class AnalysisRequest:
    project_dir: Path
    prepared: list[PreparedSegment]
    meta: MatchMeta
    mode: str
    model: str
    max_frames: int = 48


@dataclass
class ProviderResult:
    text: str
    usage: Usage = field(default_factory=Usage)
    raw_status: str = ""


class ProviderError(RuntimeError):
    def __init__(self, message: str, retryable: bool = False, status: int | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.status = status


def b64_file(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


def b64_len(n_bytes: int) -> int:
    return 4 * math.ceil(n_bytes / 3)


def select_frames(req: AnalysisRequest):
    """Pick frames for image mode: crops + dense frames + context, capped evenly at max_frames."""
    out = []
    for p in req.prepared:
        out.extend(p.frames)
    if len(out) <= req.max_frames:
        return out
    crops = [f for f in out if f.kind != "full"]
    full = [f for f in out if f.kind == "full"]
    budget = max(0, req.max_frames - len(crops))
    if budget == 0:
        return crops[: req.max_frames]
    step = len(full) / budget
    chosen = [full[int(i * step)] for i in range(budget)]
    return sorted(chosen + crops, key=lambda f: (f.segment_index, f.t_rel, f.kind))


class Provider:
    name: str = ""
    label: str = ""
    is_mock: bool = False

    def __init__(self, settings: Settings):
        self.settings = settings

    # --- metadata
    def models(self) -> list[ModelInfo]:
        raise NotImplementedError

    def default_model(self) -> str:
        return self.models()[0].id

    def model_info(self, model: str) -> ModelInfo:
        for m in self.models():
            if m.id == model:
                return m
        # user-configured model id we have no data for
        return ModelInfo(id=model, label=model, modes=["video", "frames"], input_usd_per_m=None,
                         output_usd_per_m=None, price_source="未知模型：價格與能力未確認")

    def configured(self) -> bool:
        return True

    def request_size_limit_mb(self, mode: str) -> float:
        return 1e9

    # --- request
    def estimate(self, req: AnalysisRequest) -> dict:
        raise NotImplementedError

    def build_payload(self, req: AnalysisRequest) -> dict:
        raise NotImplementedError

    async def send(self, client: httpx.AsyncClient, payload: dict, model: str) -> ProviderResult:
        raise NotImplementedError

    # --- helpers
    def cost(self, model: str, in_tok: Optional[int], out_tok: Optional[int]) -> tuple[Optional[float], str]:
        info = self.model_info(model)
        if info.input_usd_per_m is None or info.output_usd_per_m is None:
            return None, "價格未知"
        if in_tok is None and out_tok is None:
            return None, "沒有用量資料"
        c = (in_tok or 0) / 1e6 * info.input_usd_per_m + (out_tok or 0) / 1e6 * info.output_usd_per_m
        return round(c, 5), f"依 {info.price_source} 計算（付費層牌價，未含稅與免費額度）"


def http_error(resp: httpx.Response, provider_label: str) -> ProviderError:
    retryable = resp.status_code in (408, 409, 429, 500, 502, 503, 504)
    detail = ""
    try:
        j = resp.json()
        detail = (j.get("error") or {}).get("message") if isinstance(j.get("error"), dict) else str(j.get("error") or "")
        if not detail and isinstance(j.get("base_resp"), dict):
            detail = j["base_resp"].get("status_msg", "")
    except Exception:
        detail = resp.text[:300]
    return ProviderError(f"{provider_label} API 錯誤 HTTP {resp.status_code}：{detail or '無訊息'}",
                         retryable=retryable, status=resp.status_code)
