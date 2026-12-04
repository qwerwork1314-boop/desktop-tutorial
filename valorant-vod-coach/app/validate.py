"""Validate structured model output before it is shown as advice.

A finding is only shown as valid if:
- it parses against the schema,
- its segment exists and its time range lies inside the segment clip (small tolerance),
- it has visible evidence (non-empty observation; in frames mode at least one real frame ID
  close to the stated time),
- it is not a duplicate of an earlier finding.
Anything else goes to ``rejected`` with a reason.
"""
from __future__ import annotations

import json
import re
from difflib import SequenceMatcher

from pydantic import ValidationError

from .schema import (CATEGORY_ZH, CONFIDENCE_ZH, Drill, Finding, PreparedSegment, Priority, RawDrill,
                     RawFinding, RawPriority, RejectedFinding)

TIME_TOLERANCE = 0.5      # seconds past the clip end still accepted (then clamped)
FRAME_TIME_SLACK = 2.5    # evidence frame must be within this many seconds of the finding range
UNDETERMINABLE_HINTS = ("按鍵", "停槍", "急停", "隊友意圖", "敵人位置")
SCORE_KEYS = ("score", "overall_score", "rating", "grade", "總分")


class OutputParseError(ValueError):
    pass


def extract_json(text: str) -> dict:
    """Parse model text into a JSON object; tolerate ```json fences and <think> blocks only."""
    if text is None:
        raise OutputParseError("模型沒有回傳內容")
    s = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", s, flags=re.S)
    if fence:
        s = fence.group(1)
    try:
        obj = json.loads(s)
    except json.JSONDecodeError:
        start, end = s.find("{"), s.rfind("}")
        if start == -1 or end <= start:
            raise OutputParseError("模型輸出不是 JSON")
        try:
            obj = json.loads(s[start:end + 1])
        except json.JSONDecodeError as e:
            raise OutputParseError(f"模型輸出的 JSON 格式錯誤：{e.msg}（第 {e.lineno} 行）") from e
    if not isinstance(obj, dict):
        raise OutputParseError("模型輸出的 JSON 不是物件")
    return obj


def _dup(a: Finding, b: Finding) -> bool:
    if a.segment_index != b.segment_index or a.category != b.category:
        return False
    inter = min(a.clip_end, b.clip_end) - max(a.clip_start, b.clip_start)
    span = max(min(a.clip_end - a.clip_start, b.clip_end - b.clip_start), 0.5)
    overlap = inter / span if inter > -0.5 else 0
    text_sim = SequenceMatcher(None, a.observation, b.observation).ratio()
    return (overlap >= 0.5 and text_sim >= 0.5) or text_sim >= 0.9


def validate_output(obj: dict, prepared: list[PreparedSegment], mode: str, id_prefix: str = "f"):
    warnings: list[str] = []
    for k in SCORE_KEYS:
        if k in obj:
            warnings.append(f"模型回傳了總分欄位「{k}」，已忽略（本工具不提供沒有依據的總分）")
    raw_findings = obj.get("findings")
    if not isinstance(raw_findings, list):
        raise OutputParseError("缺少 findings 陣列")

    segs = {p.segment.index: p for p in prepared}
    valid: list[Finding] = []
    rejected: list[RejectedFinding] = []
    index_map: dict[int, str] = {}   # raw index -> finding id

    for i, rf in enumerate(raw_findings):
        raw_dict = rf if isinstance(rf, dict) else {"value": rf}
        try:
            f = RawFinding.model_validate(rf)
        except ValidationError as e:
            fields = ", ".join(sorted({".".join(str(x) for x in err["loc"]) for err in e.errors()}))
            rejected.append(RejectedFinding(reason=f"欄位缺漏或格式錯誤：{fields}", raw=raw_dict))
            continue
        p = segs.get(f.segment_index)
        if p is None:
            rejected.append(RejectedFinding(reason=f"片段編號 {f.segment_index} 不存在", raw=raw_dict))
            continue
        dur = p.segment.duration
        if f.start_sec < -TIME_TOLERANCE or f.end_sec > dur + TIME_TOLERANCE or f.start_sec > dur:
            rejected.append(RejectedFinding(
                reason=f"時間 {f.start_sec:.1f}–{f.end_sec:.1f}s 超出片段範圍 0–{dur:.1f}s", raw=raw_dict))
            continue
        start = max(0.0, min(f.start_sec, dur))
        end = max(start, min(max(f.end_sec, f.start_sec), dur))
        if not f.observation.strip() or not f.next_action.strip():
            rejected.append(RejectedFinding(reason="缺少可見證據或具體動作", raw=raw_dict))
            continue

        frame_index = {fr.id: fr for fr in p.frames}
        good_frames = [fid for fid in f.evidence_frames
                       if fid in frame_index
                       and start - FRAME_TIME_SLACK <= frame_index[fid].t_rel <= end + FRAME_TIME_SLACK]
        if f.evidence_frames and len(good_frames) < len(f.evidence_frames):
            bad = [x for x in f.evidence_frames if x not in good_frames]
            warnings.append(f"第 {i} 條發現引用了不存在或時間不符的影格：{', '.join(bad[:5])}（已移除）")
        if mode == "frames" and not good_frames:
            rejected.append(RejectedFinding(reason="影格模式下沒有可對應的證據影格", raw=raw_dict))
            continue

        cannot = [c for c in f.cannot_determine if c.strip()]
        cause = f.possible_cause.strip() or "無法判斷"
        confidence = f.confidence
        # A cause that leans on things a recording cannot show is downgraded, never shown as high confidence.
        if any(h in cause for h in UNDETERMINABLE_HINTS) and "無法判斷" not in cause and confidence == "high":
            confidence = "medium"
            warnings.append(f"第 {i} 條發現的原因涉及錄像無法確認的面向，信心由「高」降為「中」")

        candidate = Finding(
            id=f"{id_prefix}{len(valid) + 1}", segment_index=f.segment_index,
            clip_start=round(start, 3), clip_end=round(end, 3),
            t_original=round(p.segment.start + start, 3), t_original_end=round(p.segment.start + end, 3),
            category=f.category, category_zh=CATEGORY_ZH[f.category],
            observation=f.observation.strip(), possible_cause=cause,
            confidence=confidence, confidence_zh=CONFIDENCE_ZH[confidence],
            next_action=f.next_action.strip(), evidence_frames=good_frames, cannot_determine=cannot,
        )
        if any(_dup(candidate, v) for v in valid):
            rejected.append(RejectedFinding(reason="與前面的發現重複", raw=raw_dict))
            continue
        valid.append(candidate)
        index_map[i] = candidate.id

    priorities: list[Priority] = []
    raw_prios = obj.get("priorities") or []
    if not isinstance(raw_prios, list):
        warnings.append("priorities 不是陣列，已略過")
        raw_prios = []
    for item in raw_prios:
        try:
            rp = RawPriority.model_validate(item)
        except ValidationError:
            warnings.append("有一個優先問題格式錯誤，已略過")
            continue
        ids = [index_map[k] for k in rp.finding_indices if k in index_map]
        if not ids:
            warnings.append(f"優先問題「{rp.title}」沒有對應到有效發現，已略過")
            continue
        priorities.append(Priority(title=rp.title.strip(), finding_ids=ids, why=rp.why.strip()))
    if len(priorities) > 3:
        warnings.append("優先問題超過 3 個，只保留前 3 個")
        priorities = priorities[:3]

    drill = None
    d = None
    if obj.get("drill"):
        try:
            d = RawDrill.model_validate(obj["drill"])
        except ValidationError:
            warnings.append("練習建議格式錯誤，已略過")
    if d is not None:
        if not priorities:
            warnings.append("沒有有證據的優先問題，略過練習建議")
        elif not (5 <= d.minutes <= 10):
            warnings.append(f"練習時間 {d.minutes} 分鐘不在 5–10 分鐘範圍，已調整")
            drill = Drill(focus=d.focus, minutes=min(10, max(5, d.minutes)), steps=d.steps, self_check=d.self_check)
        else:
            drill = Drill(focus=d.focus, minutes=d.minutes, steps=d.steps, self_check=d.self_check)

    notes = str(obj.get("notes", "") or "")
    return valid, rejected, priorities, drill, notes, warnings
