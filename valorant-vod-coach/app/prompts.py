"""Coach prompt (Traditional Chinese) and the JSON schema the model must follow."""
from __future__ import annotations

from .schema import MatchMeta, PreparedSegment

SIDE_ZH = {"attack": "攻擊方", "defense": "防守方", "": "未填"}

OUTPUT_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "segment_index": {"type": "integer", "description": "片段編號（從 0 開始）"},
                    "start_sec": {"type": "number", "description": "相對該片段開頭的秒數"},
                    "end_sec": {"type": "number", "description": "相對該片段開頭的秒數"},
                    "category": {"type": "string", "enum": ["crosshair_timing", "positioning_duel", "utility_team"]},
                    "observation": {"type": "string", "description": "畫面看到什麼：只寫可見事實"},
                    "possible_cause": {"type": "string", "description": "可能原因；無法從錄像確認時寫「無法判斷」"},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    "next_action": {"type": "string", "description": "下次要做的具體動作"},
                    "evidence_frames": {"type": "array", "items": {"type": "string"},
                                        "description": "支持此發現的影格 ID（影格模式必填）"},
                    "cannot_determine": {"type": "array", "items": {"type": "string"},
                                         "description": "無法從畫面判斷的面向，例如按鍵、是否停槍、隊友意圖、敵人位置"},
                },
                "required": ["segment_index", "start_sec", "end_sec", "category", "observation",
                             "possible_cause", "confidence", "next_action", "evidence_frames", "cannot_determine"],
            },
        },
        "priorities": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "finding_indices": {"type": "array", "items": {"type": "integer"},
                                        "description": "對應 findings 陣列索引（從 0 開始）"},
                    "why": {"type": "string"},
                },
                "required": ["title", "finding_indices", "why"],
            },
        },
        "drill": {
            "type": "object",
            "properties": {
                "focus": {"type": "string"},
                "minutes": {"type": "integer"},
                "steps": {"type": "array", "items": {"type": "string"}},
                "self_check": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["focus", "minutes", "steps", "self_check"],
        },
        "notes": {"type": "string"},
    },
    "required": ["findings", "priorities", "notes"],
}

SYSTEM_RULES = """你是《VALORANT（無畏契約）》第一視角錄像教練。只根據提供的畫面內容分析，使用繁體中文。

分類（category）：
- crosshair_timing：準星位置、預瞄高度、開槍時機
- positioning_duel：站位、交火角度、是否多打一、撤退與換位
- utility_team：技能使用、與隊友的配合與補位

規則：
1. 看交火「之前」的決策（站位、預瞄、資訊收集、技能），不要只看擊殺或死亡結果。
2. observation 只寫畫面看得到的事實；possible_cause 才寫推測，兩者分開。
3. 錄像無法確認「按了哪個鍵、是否停槍／急停、隊友意圖、畫面外的敵人位置」，遇到這些一律在 cannot_determine 列出，possible_cause 寫「無法判斷」，不要猜。
4. 每條發現要有片段時間（start_sec/end_sec，相對該片段開頭，單位秒，不能超出片段長度）。影格模式下 evidence_frames 必須填寫實際提供的影格 ID。
5. 沒有證據就不要寫；寧可少列。同一件事不要重複列。
6. priorities 最多 3 個，只挑有證據的；證據不足就少列或給空陣列。finding_indices 指向 findings 的索引。
7. drill：挑最重要的一個問題，給 5–10 分鐘的練習（minutes 為 5 到 10 的整數），steps 為步驟，self_check 為下一場能自己檢查的簡單標準。證據不足時可省略 drill。
8. 不要給任何總分或評級。
9. 只輸出符合 schema 的 JSON，不要加 markdown 或其他文字。"""


def describe_context(meta: MatchMeta, prepared: list[PreparedSegment]) -> str:
    lines = [
        f"地圖：{meta.map or '未填'}；角色：{meta.agent or '未填'}；攻守方：{SIDE_ZH.get(meta.side, '未填')}；段位：{meta.rank or '未填'}",
        "片段（時間為相對片段開頭的秒數；原片時間僅供參考，回答時請用相對秒數）：",
    ]
    for p in prepared:
        s = p.segment
        cands = "、".join(f"{c.peak_original - s.start:.1f}s" for c in p.candidates) or "無"
        lines.append(f"- 片段 {s.index}：長度 {s.duration:.1f} 秒（原片 {s.start:.1f}s–{s.end:.1f}s），"
                     f"本機掃描疑似交火時點（相對秒數）：{cands}")
    return "\n".join(lines)


def build_prompt(meta: MatchMeta, prepared: list[PreparedSegment], mode: str, schema_inline: bool) -> str:
    parts = [SYSTEM_RULES, "", describe_context(meta, prepared), ""]
    if mode == "video":
        parts.append("輸入：每個片段一段已移除音軌的短片，順序與片段編號相同。影片內的時間 00:00 即片段開頭。")
    else:
        parts.append("輸入：帶時間戳的影格。每張影格前有一行文字標示「影格 ID｜片段｜相對秒數｜類型」。"
                     "crosshair 類型是畫面中央放大裁切，minimap 是左上角小地圖放大裁切。"
                     "evidence_frames 只能使用這些 ID。")
    if schema_inline:
        import json
        parts.append("\n輸出 JSON schema：\n" + json.dumps(OUTPUT_SCHEMA, ensure_ascii=False))
    return "\n".join(parts)
