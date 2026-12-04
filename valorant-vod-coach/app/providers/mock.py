"""Mock provider: no network, no key. Builds findings from the LOCAL scan results so that the
whole flow (timestamps, evidence frames, click-to-seek, export) can be exercised end-to-end.
Every text it produces is prefixed with 【Mock】 so it is never mistaken for real coaching.

Scenarios (MOCK_SCENARIO env or per-request option):
  normal | bad_json | slow | invalid | flaky | empty
"""
from __future__ import annotations

import asyncio
import json

import httpx

from ..schema import Usage
from .base import AnalysisRequest, ModelInfo, Provider, ProviderError, ProviderResult, select_frames

SCENARIOS = ("normal", "bad_json", "slow", "invalid", "flaky", "empty")


class MockProvider(Provider):
    name = "mock"
    label = "Mock（離線測試）"
    is_mock = True

    def __init__(self, settings):
        super().__init__(settings)
        self.scenario = settings.mock_scenario if settings.mock_scenario in SCENARIOS else "normal"
        self.calls = 0

    def models(self) -> list[ModelInfo]:
        return [ModelInfo("mock-coach-v1", "Mock 教練（規則產生，非 AI）", ["video", "frames"], 0.0, 0.0, "Mock 不計費")]

    def estimate(self, req: AnalysisRequest) -> dict:
        if req.mode == "video":
            media = sum(p.clip_bytes for p in req.prepared)
        else:
            media = sum((req.project_dir / f.path).stat().st_size for f in select_frames(req))
        return {"input_tokens": 0, "output_tokens_range": [0, 0], "media_bytes": media, "request_bytes": 0,
                "basis": "Mock 不送出任何資料、不計費", "output_note": ""}

    def build_payload(self, req: AnalysisRequest) -> dict:
        frames = select_frames(req) if req.mode == "frames" else [f for p in req.prepared for f in p.frames]
        return {
            "mode": req.mode,
            "segments": [{"index": p.segment.index, "start": p.segment.start, "duration": p.segment.duration,
                          "candidates": [c.model_dump() for c in p.candidates]} for p in req.prepared],
            "frames": [{"id": f.id, "segment_index": f.segment_index, "t_rel": f.t_rel, "kind": f.kind,
                        "candidate_index": f.candidate_index} for f in frames],
        }

    def _normal_output(self, payload: dict) -> dict:
        findings = []
        for seg in payload["segments"]:
            for ci, c in enumerate(seg["candidates"]):
                peak_rel = round(c["peak_original"] - seg["start"], 2)
                ev = [f["id"] for f in payload["frames"]
                      if f["segment_index"] == seg["index"] and f["candidate_index"] == ci
                      and abs(f["t_rel"] - peak_rel) <= 1.5][:4]
                pre = [f["id"] for f in payload["frames"]
                       if f["segment_index"] == seg["index"] and f["candidate_index"] == ci
                       and peak_rel - 3.0 <= f["t_rel"] <= peak_rel - 1.0 and f["kind"] == "full"][:3]
                findings.append({
                    "segment_index": seg["index"],
                    "start_sec": max(0.0, peak_rel - 1.0), "end_sec": min(seg["duration"], peak_rel + 0.5),
                    "category": "crosshair_timing",
                    "observation": f"【Mock】本機掃描在片段第 {peak_rel:.1f} 秒偵測到畫面中央大幅變化／閃光（疑似交火）。",
                    "possible_cause": "無法判斷",
                    "confidence": "low",
                    "next_action": "【Mock】回看這一秒前後，確認接敵前準星是否已放在頭線高度。",
                    "evidence_frames": ev,
                    "cannot_determine": ["是否停槍", "敵人位置"],
                })
                if pre:
                    findings.append({
                        "segment_index": seg["index"],
                        "start_sec": max(0.0, peak_rel - 3.0), "end_sec": max(0.0, peak_rel - 1.0),
                        "category": "positioning_duel",
                        "observation": f"【Mock】交火前 {peak_rel - 3.0:.1f}–{peak_rel - 1.0:.1f} 秒的畫面供檢查站位與預瞄角度。",
                        "possible_cause": "無法判斷",
                        "confidence": "low",
                        "next_action": "【Mock】下次在進點前先決定只對一個角度，其餘角度用技能或隊友處理。",
                        "evidence_frames": pre,
                        "cannot_determine": ["隊友意圖"],
                    })
        prios = []
        if findings:
            prios.append({"title": "【Mock】交火前的準星預瞄", "finding_indices": [0], "why": "Mock：示範優先問題對應到發現"})
        drill = None
        if prios:
            drill = {"focus": "【Mock】頭線預瞄", "minutes": 8,
                     "steps": ["靶場開啟 Bot，準星固定在頭線高度橫移 3 分鐘", "自訂房間走固定路線，每轉角停 0.5 秒檢查準星高度"],
                     "self_check": ["下一場回看 3 次交火，準星在接敵前是否已在頭線"]}
        return {"findings": findings, "priorities": prios, "drill": drill,
                "notes": "【Mock】此結果由本機規則產生，不是 AI 分析，只用來驗證流程。"}

    async def send(self, client: httpx.AsyncClient, payload: dict, model: str) -> ProviderResult:
        self.calls += 1
        scenario = payload.get("_scenario") or self.scenario
        delay = 3600.0 if scenario == "slow" else self.settings.mock_delay_seconds
        await asyncio.sleep(delay)          # cancellable, like a real network call
        usage = Usage(input_tokens=0, output_tokens=0, total_tokens=0, cost_usd=0.0, cost_note="Mock 不計費")
        if scenario == "flaky" and self.calls == 1:
            raise ProviderError("Mock 模擬 503 暫時性錯誤", retryable=True, status=503)
        if scenario == "bad_json":
            return ProviderResult(text='{"findings": [ {"segment_index": 0, "start_sec": 1.0,, }', usage=usage)
        if scenario == "empty":
            return ProviderResult(text=json.dumps({"findings": [], "priorities": [], "notes": "【Mock】證據不足"}), usage=usage)
        out = self._normal_output(payload)
        if scenario == "invalid":
            seg = payload["segments"][0]
            good = out["findings"][0] if out["findings"] else None
            extra = [
                {**(good or {}), "start_sec": seg["duration"] + 30, "end_sec": seg["duration"] + 31,
                 "observation": "【Mock】超出片段範圍的發現"},
                {"segment_index": 0, "start_sec": 1, "end_sec": 2, "category": "utility_team",
                 "observation": "", "possible_cause": "x", "confidence": "high", "next_action": "",
                 "evidence_frames": [], "cannot_determine": []},
                {"segment_index": 99, "start_sec": 1, "end_sec": 2, "category": "utility_team",
                 "observation": "【Mock】不存在的片段", "possible_cause": "x", "confidence": "low",
                 "next_action": "x", "evidence_frames": [], "cannot_determine": []},
            ]
            if good:
                extra.append(dict(good))   # exact duplicate
            out["findings"].extend(extra)
            out["score"] = 87
            out["priorities"] = out["priorities"] + [
                {"title": f"多餘 {i}", "finding_indices": [0], "why": ""} for i in range(4)]
            if out.get("drill"):
                out["drill"]["minutes"] = 30
        return ProviderResult(text=json.dumps(out, ensure_ascii=False), usage=usage, raw_status="completed")
