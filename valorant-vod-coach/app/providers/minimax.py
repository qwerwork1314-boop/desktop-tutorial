"""MiniMax via its OpenAI-compatible Chat Completions endpoint.

Checked against https://platform.minimax.io/docs on 2026-12-04:
- base URL https://api.minimax.io/v1 , POST /chat/completions , ``Authorization: Bearer <API key>``
- models with image+video input on this endpoint: MiniMax-M4, MiniMax-M3.1-Flash, MiniMax-M3
- video: content part {"type": "video_url", "video_url": {"url": ..., "detail": low|default|high, "fps": 0.2–5}}
  URL or base64 up to 50 MB per video, request body up to 128 MB, max 20 videos / 200 images
- image: {"type": "image_url", "image_url": {"url": ..., "detail": ...}}
- structured output (response_format json_schema) is documented only for MiniMax-Text-01 on the
  native API, so for M-series models the JSON schema is put in the prompt and validated locally
- M4 / M3.1-Flash always think; ``reasoning_effort`` low..max; thinking returned in reasoning_content
- temperature / top_p are fixed by the server
Not documented explicitly: the exact base64 data-URL form for video_url. We send
``data:video/mp4;base64,...`` (same convention as images). NOT verified with a real key.
"""
from __future__ import annotations

import os

import httpx

from ..prompts import build_prompt
from ..schema import Usage
from ..secrets_store import get_api_key
from .base import (AnalysisRequest, ModelInfo, Provider, ProviderError, ProviderResult, b64_file, b64_len,
                   http_error, select_frames)

PRICE_SRC = "MiniMax 官方價目表（2026-12-04 查核）"
DETAIL_LONG_SIDE = {"low": 504, "default": 672, "high": 1288}


class MiniMaxProvider(Provider):
    name = "minimax"
    label = "MiniMax"

    def models(self) -> list[ModelInfo]:
        known = [
            ModelInfo("MiniMax-M3.1-Flash", "MiniMax-M3.1-Flash", ["video", "frames"], 0.15, 0.60, PRICE_SRC),
            ModelInfo("MiniMax-M4", "MiniMax-M4", ["video", "frames"], 0.80, 3.10, PRICE_SRC),
        ]
        cfg = self.settings.minimax_model
        if cfg not in {m.id for m in known}:
            known.insert(0, ModelInfo(cfg, f"{cfg}（.env 設定）", ["video", "frames"], None, None,
                                      "未知：請自行查核價格"))
        else:
            known.sort(key=lambda m: m.id != cfg)
        return known

    def configured(self) -> bool:
        return bool(get_api_key("minimax"))

    def request_size_limit_mb(self, mode: str) -> float:
        return 50.0 if mode == "video" else 128.0

    def estimate(self, req: AnalysisRequest) -> dict:
        detail = self.settings.minimax_detail
        side = DETAIL_LONG_SIDE.get(detail, 672)
        if req.mode == "video":
            fps = self.settings.minimax_video_fps
            in_tok = 2500
            media = 0
            frames_total = 0
            for p in req.prepared:
                n = max(2, round(p.segment.duration * fps / 2) * 2)
                frames_total += n
                scale = side / max(p.width, p.height, 1)
                w, h = p.width * min(1, scale), p.height * min(1, scale)
                in_tok += int(w * h * n / 2 / (28 * 28))
                media += p.clip_bytes
            basis = (f"{frames_total} 個取樣影格（官方公式 round(秒數×fps/2)×2，fps={fps:g}，detail={detail}）；"
                     "每影格 token 數為本工具粗估，官方未公布")
        else:
            frames = select_frames(req)
            in_tok = 2500 + 30 * len(frames) + 1500 * len(frames)
            media = sum((req.project_dir / f.path).stat().st_size for f in frames)
            basis = f"{len(frames)} 張影格 × 約 1,500 tokens（官方 detail=default 粗估 1k–3k）"
        return {"input_tokens": in_tok, "output_tokens_range": [1500, 10000], "media_bytes": media,
                "request_bytes": b64_len(media) + 40_000, "basis": basis,
                "output_note": "M 系列一定會思考，思考 tokens 計入輸出"}

    def build_payload(self, req: AnalysisRequest) -> dict:
        prompt = build_prompt(req.meta, req.prepared, req.mode, schema_inline=True)
        content: list[dict] = [{"type": "text", "text": prompt}]
        detail = self.settings.minimax_detail
        if req.mode == "video":
            for p in req.prepared:
                content.append({"type": "text", "text": f"片段 {p.segment.index}（長度 {p.segment.duration:.1f} 秒）："})
                content.append({"type": "video_url", "video_url": {
                    "url": "data:video/mp4;base64," + b64_file(req.project_dir / p.clip_path),
                    "detail": detail, "fps": self.settings.minimax_video_fps}})
        else:
            for f in select_frames(req):
                content.append({"type": "text", "text": f"影格 {f.id}｜片段 {f.segment_index}｜{f.t_rel:.2f}s｜{f.kind}"})
                content.append({"type": "image_url", "image_url": {
                    "url": "data:image/jpeg;base64," + b64_file(req.project_dir / f.path), "detail": detail}})
        return {
            "model": req.model,
            "messages": [
                {"role": "system", "content": "你是嚴謹的 VALORANT 錄像教練，只輸出 JSON。"},
                {"role": "user", "content": content},
            ],
            "reasoning_effort": self.settings.minimax_reasoning_effort,
            "max_completion_tokens": 16000,
        }

    async def send(self, client: httpx.AsyncClient, payload: dict, model: str) -> ProviderResult:
        key = get_api_key("minimax")
        if not key:
            raise ProviderError("尚未設定 MINIMAX_API_KEY（環境變數或系統憑證庫）")
        url = os.environ.get("MINIMAX_BASE_URL", self.settings.minimax_base_url).rstrip("/") + "/chat/completions"
        try:
            resp = await client.post(url, json=payload, headers={
                "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        except httpx.TimeoutException as e:
            raise ProviderError("MiniMax 連線逾時", retryable=True) from e
        except httpx.TransportError as e:
            raise ProviderError(f"MiniMax 連線失敗：{type(e).__name__}", retryable=True) from e
        if resp.status_code >= 400:
            raise http_error(resp, "MiniMax")
        try:
            data = resp.json()
        except ValueError as e:
            raise ProviderError("MiniMax 回應不是 JSON") from e
        br = data.get("base_resp") or {}
        if br.get("status_code") not in (None, 0):
            code = br.get("status_code")
            raise ProviderError(f"MiniMax 錯誤 {code}：{br.get('status_msg', '')}", retryable=code in (1000, 1001, 1002))
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError("MiniMax 沒有回傳 choices")
        msg = choices[0].get("message") or {}
        text = msg.get("content") or ""
        if choices[0].get("finish_reason") == "length" and not text.strip():
            raise ProviderError("MiniMax 輸出被截斷（思考 tokens 用盡 max_completion_tokens）")
        u = data.get("usage") or {}
        in_tok, out_tok = u.get("prompt_tokens"), u.get("completion_tokens")
        cost, note = self.cost(model, in_tok, out_tok)
        return ProviderResult(text=text, raw_status=choices[0].get("finish_reason", ""),
                              usage=Usage(input_tokens=in_tok, output_tokens=out_tok,
                                          total_tokens=u.get("total_tokens"), cost_usd=cost, cost_note=note))
