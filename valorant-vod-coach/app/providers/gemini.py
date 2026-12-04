"""Google Gemini via the Interactions API.

Checked against https://ai.google.dev/gemini-api/docs (served from aistudio.google.com/docs) on 2026-12-04:
- POST {base}/interactions, header ``x-goog-api-key`` (never a URL query param)
- video input: {"type": "video", "data": <base64>, "mime_type": "video/mp4",
  "processing": {"type": "static", "fps": <(0,24]>, "content_layers": ["frames"]}}
- inline requests must stay under 20 MB total; larger needs the Files API (not used in this MVP)
- image input: {"type": "image", "data": <base64>, "mime_type": "image/jpeg"}
- structured output: "response_format": {"type": "text", "mime_type": "application/json", "schema": {...}}
- "store": false to opt out of server-side storage of the interaction
- response: steps[] -> {"type": "model_output", "content": [{"type": "text", "text": ...}]}, usage.total_*_tokens
- video tokens (static mode): 258 tokens per sampled frame (66 at low media resolution);
  images: 258 tokens per 768x768 tile
NOT verified with a real key from this environment.
"""
from __future__ import annotations

import math
import os

import httpx

from ..prompts import OUTPUT_SCHEMA, build_prompt
from ..schema import Usage
from ..secrets_store import get_api_key
from .base import (AnalysisRequest, ModelInfo, Provider, ProviderError, ProviderResult, b64_file, b64_len,
                   http_error, select_frames)

PRICE_SRC = "Gemini 官方價目表（2026-12-04 查核）"


class GeminiProvider(Provider):
    name = "gemini"
    label = "Google Gemini"

    def models(self) -> list[ModelInfo]:
        known = [
            ModelInfo("gemini-4-hydrogen", "Gemini 4 Hydrogen", ["video", "frames"], 1.50, 7.50, PRICE_SRC),
        ]
        cfg = self.settings.gemini_model
        if cfg not in {m.id for m in known}:
            known.insert(0, ModelInfo(cfg, f"{cfg}（.env 設定）", ["video", "frames"], None, None,
                                      "未知：請自行查核價格"))
        else:
            known.sort(key=lambda m: m.id != cfg)
        return known

    def configured(self) -> bool:
        return bool(get_api_key("gemini"))

    def request_size_limit_mb(self, mode: str) -> float:
        return 20.0

    def _image_tokens(self, w: int, h: int) -> int:
        if w <= 384 and h <= 384:
            return 258
        return 258 * math.ceil(w / 768) * math.ceil(h / 768)

    def estimate(self, req: AnalysisRequest) -> dict:
        fps = self.settings.gemini_video_fps
        if req.mode == "video":
            secs = sum(p.segment.duration for p in req.prepared)
            in_tok = int(secs * fps * 258) + 2500
            media = sum(p.clip_bytes for p in req.prepared)
            basis = f"影片 {secs:.1f} 秒 × {fps:g} fps × 258 tokens/影格（官方靜態模式公式）+ 提示詞約 2,500"
        else:
            frames = select_frames(req)
            in_tok = 2500 + 30 * len(frames)
            media = 0
            for f in frames:
                p = next(x for x in req.prepared if x.segment.index == f.segment_index)
                w, h = (p.width, p.height) if f.kind == "full" else (p.width // 2, p.height // 2)
                in_tok += self._image_tokens(w, h)
                media += (req.project_dir / f.path).stat().st_size
            basis = f"{len(frames)} 張影格，依官方 768×768 分塊、每塊 258 tokens 估算"
        return {"input_tokens": in_tok, "output_tokens_range": [1500, 8000], "media_bytes": media,
                "request_bytes": b64_len(media) + 40_000, "basis": basis,
                "output_note": "輸出含思考 tokens，實際量依模型而定"}

    def build_payload(self, req: AnalysisRequest) -> dict:
        prompt = build_prompt(req.meta, req.prepared, req.mode, schema_inline=False)
        items: list[dict] = [{"type": "text", "text": prompt}]
        if req.mode == "video":
            for p in req.prepared:
                items.append({"type": "text", "text": f"片段 {p.segment.index}（長度 {p.segment.duration:.1f} 秒）："})
                items.append({"type": "video", "data": b64_file(req.project_dir / p.clip_path),
                              "mime_type": "video/mp4",
                              "processing": {"type": "static", "fps": self.settings.gemini_video_fps,
                                             "content_layers": ["frames"]}})
        else:
            for f in select_frames(req):
                items.append({"type": "text",
                              "text": f"影格 {f.id}｜片段 {f.segment_index}｜{f.t_rel:.2f}s｜{f.kind}"})
                items.append({"type": "image", "data": b64_file(req.project_dir / f.path), "mime_type": "image/jpeg"})
        return {
            "model": req.model,
            "input": items,
            "response_format": {"type": "text", "mime_type": "application/json", "schema": OUTPUT_SCHEMA},
            "store": False,
        }

    async def send(self, client: httpx.AsyncClient, payload: dict, model: str) -> ProviderResult:
        key = get_api_key("gemini")
        if not key:
            raise ProviderError("尚未設定 GEMINI_API_KEY（環境變數或系統憑證庫）")
        url = os.environ.get("GEMINI_BASE_URL", self.settings.gemini_base_url).rstrip("/") + "/interactions"
        try:
            resp = await client.post(url, json=payload, headers={
                "x-goog-api-key": key, "Content-Type": "application/json",
                "Api-Revision": self.settings.gemini_api_revision})
        except httpx.TimeoutException as e:
            raise ProviderError("Gemini 連線逾時", retryable=True) from e
        except httpx.TransportError as e:
            raise ProviderError(f"Gemini 連線失敗：{type(e).__name__}", retryable=True) from e
        if resp.status_code >= 400:
            raise http_error(resp, "Gemini")
        try:
            data = resp.json()
        except ValueError as e:
            raise ProviderError("Gemini 回應不是 JSON") from e
        status = data.get("status", "")
        if status and status not in ("completed",):
            raise ProviderError(f"Gemini 互動狀態為 {status}", retryable=status in ("in_progress",))
        texts = []
        for step in data.get("steps", []) or []:
            if step.get("type") == "model_output":
                for c in step.get("content", []) or []:
                    if c.get("type") == "text":
                        texts.append(c.get("text", ""))
        if not texts and data.get("output_text"):
            texts.append(data["output_text"])
        u = data.get("usage") or {}
        in_tok, out_tok, th = u.get("total_input_tokens"), u.get("total_output_tokens"), u.get("total_thought_tokens")
        billable_out = (out_tok or 0) + (th or 0) if (out_tok is not None or th is not None) else None
        cost, note = self.cost(model, in_tok, billable_out)
        return ProviderResult(text="".join(texts), raw_status=status,
                              usage=Usage(input_tokens=in_tok, output_tokens=out_tok, thought_tokens=th,
                                          total_tokens=u.get("total_tokens"), cost_usd=cost, cost_note=note))
