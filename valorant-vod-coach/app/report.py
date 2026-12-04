"""Markdown / JSON export and provider comparison."""
from __future__ import annotations

import json

from .prompts import SIDE_ZH
from .schema import Analysis, Project

STATUS_ZH = {"queued": "排隊中", "running": "分析中", "done": "完成", "failed": "失敗", "cancelled": "已取消",
             "timeout": "逾時"}


def fmt_t(sec: float) -> str:
    sec = max(0.0, sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}" if h >= 1 else f"{int(m):02d}:{s:05.2f}"


def to_json(project: Project, a: Analysis) -> str:
    return json.dumps({
        "tool": "VALORANT VOD Coach",
        "project": {"id": project.id, "name": project.name, "meta": project.meta.model_dump(),
                    "segments": [s.model_dump() for s in project.segments]},
        "analysis": a.model_dump(),
        "time_base": "t_original = 原片秒數；clip_start/clip_end = 相對片段開頭秒數",
    }, ensure_ascii=False, indent=2)


def to_markdown(project: Project, a: Analysis) -> str:
    m = project.meta
    L: list[str] = []
    L.append(f"# VALORANT VOD Coach 報告：{project.name}")
    L.append("")
    if a.is_mock:
        L.append("> ⚠️ 這份報告由 **Mock** 產生（本機規則，非 AI 判斷），只用於驗證流程。")
        L.append("")
    L.append(f"- 地圖：{m.map or '未填'}｜角色：{m.agent or '未填'}｜攻守：{SIDE_ZH.get(m.side, '未填')}｜段位：{m.rank or '未填'}")
    L.append(f"- 供應商／模型：{a.provider} / {a.model}｜分析模式：{a.plan.get('mode_zh', a.mode)}")
    L.append(f"- 狀態：{STATUS_ZH.get(a.status, a.status)}｜耗時：{a.latency_seconds or 0:.1f} 秒｜嘗試次數：{a.attempts}")
    u = a.usage
    L.append(f"- 用量：輸入 {u.input_tokens if u.input_tokens is not None else '未知'} / 輸出 "
             f"{u.output_tokens if u.output_tokens is not None else '未知'} tokens"
             + (f"（思考 {u.thought_tokens}）" if u.thought_tokens else "")
             + f"｜費用：{'US$%.4f' % u.cost_usd if u.cost_usd is not None else '未知'} {u.cost_note}")
    L.append("- 片段（原片時間）：" + "、".join(
        f"#{s.index} {fmt_t(s.start)}–{fmt_t(s.end)}" for s in project.segments))
    L.append("- 本工具不提供總分；以下每條意見都附原片時間，可回看驗證。")
    L.append("")
    if a.error:
        L.append(f"**錯誤：** {a.error}")
        L.append("")

    byid = {f.id: f for f in a.findings}
    L.append("## 優先改進（最多 3 項）")
    if not a.priorities:
        L.append("證據不足，暫不列出優先問題。")
    for i, p in enumerate(a.priorities, 1):
        refs = "、".join(f"{fid}（{fmt_t(byid[fid].t_original)}）" for fid in p.finding_ids if fid in byid)
        L.append(f"{i}. **{p.title}** — {p.why}（依據：{refs}）")
    L.append("")
    if a.drill:
        d = a.drill
        L.append(f"## 練習：{d.focus}（{d.minutes} 分鐘）")
        L += [f"{i}. {s}" for i, s in enumerate(d.steps, 1)]
        L.append("")
        L.append("**下一場自查標準：**")
        L += [f"- [ ] {s}" for s in d.self_check]
        L.append("")

    L.append("## 發現")
    if not a.findings:
        L.append("沒有通過驗證的發現。")
    for f in a.findings:
        L.append(f"### {f.id}｜原片 {fmt_t(f.t_original)}–{fmt_t(f.t_original_end)}｜{f.category_zh}｜信心：{f.confidence_zh}"
                 + ("｜使用者標記：錯誤" if f.user_flag == "wrong" else "｜使用者標記：正確" if f.user_flag == "correct" else ""))
        L.append(f"- 片段 #{f.segment_index}，片段內 {f.clip_start:.2f}–{f.clip_end:.2f} 秒")
        L.append(f"- **畫面看到：** {f.observation}")
        L.append(f"- **可能原因：** {f.possible_cause}")
        if f.cannot_determine:
            L.append(f"- **無法判斷：** {'、'.join(f.cannot_determine)}")
        L.append(f"- **下次要做：** {f.next_action}")
        if f.evidence_frames:
            L.append(f"- 證據影格：{', '.join(f.evidence_frames)}")
        L.append("")
    if a.rejected:
        L.append("## 未通過驗證（不視為有效建議）")
        for r in a.rejected:
            L.append(f"- {r.reason}：`{json.dumps(r.raw, ensure_ascii=False)[:200]}`")
        L.append("")
    if a.warnings:
        L.append("## 驗證警告")
        L += [f"- {w}" for w in a.warnings]
        L.append("")
    if a.notes:
        L.append("## 模型備註")
        L.append(a.notes)
        L.append("")
    return "\n".join(L)


MATCH_WINDOW = 5.0


def compare(project: Project, analyses: list[Analysis]) -> dict:
    gt = sorted(project.ground_truth, key=lambda g: g.t_original)
    rows = []
    for a in analyses:
        errs = []
        matched_gt = 0
        for g in gt:
            best = None
            for f in a.findings:
                d = 0.0 if f.t_original <= g.t_original <= f.t_original_end else min(
                    abs(f.t_original - g.t_original), abs(f.t_original_end - g.t_original))
                best = d if best is None else min(best, d)
            if best is not None and best <= MATCH_WINDOW:
                matched_gt += 1
                errs.append(best)
        unmatched = sum(1 for f in a.findings if gt and all(
            min(abs(f.t_original - g.t_original), abs(f.t_original_end - g.t_original)) > MATCH_WINDOW
            and not (f.t_original <= g.t_original <= f.t_original_end) for g in gt))
        rows.append({
            "analysis_id": a.id, "provider": a.provider, "model": a.model, "mode": a.mode, "is_mock": a.is_mock,
            "status": a.status, "latency_seconds": a.latency_seconds, "attempts": a.attempts,
            "input_tokens": a.usage.input_tokens, "output_tokens": a.usage.output_tokens,
            "thought_tokens": a.usage.thought_tokens, "cost_usd": a.usage.cost_usd,
            "valid_findings": len(a.findings), "rejected_findings": len(a.rejected),
            "user_marked_wrong": sum(1 for f in a.findings if f.user_flag == "wrong"),
            "user_marked_correct": sum(1 for f in a.findings if f.user_flag == "correct"),
            "gt_events": len(gt), "gt_matched": matched_gt,
            "mean_abs_time_error_s": round(sum(errs) / len(errs), 3) if errs else None,
            "findings_without_gt": unmatched if gt else None,
        })
    return {"match_window_seconds": MATCH_WINDOW, "ground_truth": [g.model_dump() for g in gt], "rows": rows,
            "note": "時間誤差＝每個標註事件到最近發現時間範圍的距離（≤5 秒才算對到）；錯誤判斷以使用者在卡片上的標記為準。"}
