"""Run the benchmark suite on a baseline commit and on the current tree, then compare.

Usage::

    python benchmarks/compare.py                       # baseline f7aa649 vs the working tree
    python benchmarks/compare.py --baseline <commit> --quick
    python benchmarks/compare.py --skip-run            # only re-render the summary

Both runs use the *current* simulator package (``src/gtao_agent/sim``), the same seeds,
routes, menus and fault schedules, so the only difference is the agent code.  The two
runs execute one after the other on the same machine.  Output:

* ``benchmarks/results/baseline.json`` and ``final.json``: raw results;
* ``benchmarks/results/summary.md``: before/after tables (Traditional Chinese).

Every number is from SYNTHETIC simulators.  None of it is a measurement of the real game.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tarfile
import tempfile
from io import BytesIO
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
NA = "—"


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def extract_src(commit: str, dest: Path) -> Path:
    data = subprocess.run(
        ["git", "archive", "--format=tar", commit, "src"], cwd=ROOT, check=True, capture_output=True
    ).stdout
    with tarfile.open(fileobj=BytesIO(data)) as tf:
        tf.extractall(dest, filter="data")
    return dest / "src"


def run_suite(agent_src: Path, label: str, commit: str, out: Path, quick: bool) -> None:
    cmd = [
        sys.executable,
        str(HERE / "run_suite.py"),
        "--agent-src",
        str(agent_src),
        "--sim-src",
        str(ROOT / "src" / "gtao_agent" / "sim"),
        "--label",
        label,
        "--commit",
        commit,
        "--out",
        str(out),
    ]
    if quick:
        cmd.append("--quick")
    subprocess.run(cmd, cwd=ROOT, check=True)


# -- rendering -----------------------------------------------------------------------------
def _s(d: dict[str, Any] | None, key: str = "median", unit: str = "") -> str:
    if not d or not d.get("n"):
        return NA
    return f"{d[key]}{unit}"


def _mp(d: dict[str, Any] | None, unit: str = "") -> str:
    """'median / P95' cell."""
    if not d or not d.get("n"):
        return NA
    return f"{d['median']} / {d['p95']}{unit}"


def _get(r: dict[str, Any], *path: str) -> Any:
    cur: Any = r
    for p in path:
        if not isinstance(cur, dict) or p not in cur:
            return None
        cur = cur[p]
    return cur


def render(base: dict[str, Any], final: dict[str, Any]) -> str:
    b, f = base["results"], final["results"]
    env = final["environment"]
    lines: list[str] = []
    w = lines.append
    w("# 效能基準：基準版 vs 最終版（模擬器）")
    w("")
    w("> 以下數字**全部來自模擬器（SYNTHETIC）**：模擬畫面、模擬物理、模擬選單。")
    w("> 不代表真實遊戲中的速度或成功率。真實截圖重播與實機數據：**未驗證**（見文末）。")
    w("")
    w("## 測試條件")
    w("")
    w("| 項目 | 值 |")
    w("|---|---|")
    w(f"| 基準版 commit | `{base['commit']}` |")
    w(f"| 最終版 commit | `{final['commit']}` |")
    w("| 模擬器 | 兩邊都使用最終版的 `src/gtao_agent/sim`（相同路線、種子、選單、故障排程） |")
    w(f"| CPU | {env.get('cpu')}（{env.get('cpu_count')} 核心，僅用 CPU） |")
    w(f"| 作業系統 | {env.get('platform')} |")
    w(f"| Python / NumPy / OpenCV | {env.get('python')} / {env.get('numpy')} / {env.get('opencv')} |")
    w(f"| Tesseract | {env.get('tesseract') or '未安裝'} |")
    w(f"| 樣本模式 | {'快速（小樣本）' if final.get('quick') else '完整'} |")
    w("")
    w("「遊戲秒」是模擬器的虛擬時間（`FakeClock`），與機器速度無關；「牆鐘 ms」是這台機器上的實際耗時。")
    w("中位數 / P95 以最近秩（nearest-rank）計算。")
    w("")

    # HUD + OCR
    w("## 1. 感知與 OCR")
    w("")
    w("| 指標 | 基準版 | 最終版 |")
    w("|---|---|---|")
    w(
        f"| HUD 每幀分析（ms，中位數 / P95） | {_mp(_get(b, 'hud', 'analyze_ms'))} | {_mp(_get(f, 'hud', 'analyze_ms'))} |"
    )
    w(f"| 　樣本數 | {_s(_get(b, 'hud', 'analyze_ms'), 'n')} | {_s(_get(f, 'hud', 'analyze_ms'), 'n')} |")
    w(
        f"| 血量讀值絕對誤差（中位數 / P95） | {_mp(_get(b, 'hud', 'health_abs_err'))} | "
        f"{_mp(_get(f, 'hud', 'health_abs_err'))} |"
    )
    w(
        f"| 通緝星數完全正確 | {_get(b, 'hud', 'wanted_exact') or NA} | {_get(f, 'hud', 'wanted_exact') or NA} |"
    )
    for key, label in (
        ("cold_read_ms", "選單 OCR **冷讀取**（新快取，ms）"),
        ("cached_read_ms", "選單 OCR **快取命中**（ms）"),
    ):
        w(f"| {label}（中位數 / P95） | {_mp(_get(b, 'menu_ocr', key))} | {_mp(_get(f, 'menu_ocr', key))} |")
        w(f"| 　樣本數 | {_s(_get(b, 'menu_ocr', key), 'n')} | {_s(_get(f, 'menu_ocr', key), 'n')} |")
    w(
        f"| 選單列文字完全正確（Tesseract） | {_get(b, 'menu_ocr', 'rows_exact') or NA} | {_get(f, 'menu_ocr', 'rows_exact') or NA} |"
    )
    w(
        f"| 選取列判定正確 | {_get(b, 'menu_ocr', 'selection_exact') or NA} | "
        f"{_get(f, 'menu_ocr', 'selection_exact') or NA} |"
    )
    w("")

    # macros
    for sect, title in (
        ("macros_oracle", "2. 選單巨集（模擬器 OCR 神諭）"),
        ("macros_tesseract", "3. 選單巨集（真 Tesseract）"),
    ):
        bs, fs = b.get(sect) or {}, f.get(sect) or {}
        w(f"## {title}")
        w("")
        if "skipped" in fs:
            w(f"未執行：{fs['skipped']}")
            w("")
            continue
        w(
            "「驗證正確」= 巨集回報成功**且**模擬器的最終狀態正確（零食恰好少 1 個 / 已切到邀請制戰局 / 回到自由模式）。"
        )
        w("")
        w(
            "| 巨集 / 情境 | 驗證正確 基準 → 最終 | 遊戲秒 中位數/P95 基準 | 最終 | 牆鐘 ms 中位數/P95 基準 | 最終 | 基準版失敗原因 |"
        )
        w("|---|---|---|---|---|---|---|")
        for key in fs:
            bv, fv = bs.get(key) or {}, fs.get(key) or {}
            fails = "; ".join(bv.get("failures") or []) or NA
            w(
                f"| `{key}` | {bv.get('verified_correct', NA)} → {fv.get('verified_correct', NA)} | "
                f"{_mp(bv.get('game_s'))} | {_mp(fv.get('game_s'))} | {_mp(bv.get('wall_ms'))} | {_mp(fv.get('wall_ms'))} | {fails} |"
            )
        w("")

    # controllers
    def ctrl_table(sect: str, title: str, extra: list[tuple[str, str]]) -> None:
        bs, fs = b.get(sect) or {}, f.get(sect) or {}
        w(f"## {title}")
        w("")
        head = "| 設定 | 版本 | 成功 | 遊戲秒（成功者）中位數/P95 | 牆鐘 ms 中位數/P95 |"
        sep = "|---|---|---|---|---|"
        for _, lab in extra:
            head += f" {lab} |"
            sep += "---|"
        w(head + " 失敗案例 |")
        w(sep + "---|")
        for key in fs:
            for ver, d in (("基準", bs.get(key)), ("最終", fs.get(key))):
                if not d or "skipped" in d:
                    w(
                        f"| `{key}` | {ver} | {(d or {}).get('skipped', '此版本無此設定')} |"
                        + " |" * (3 + len(extra))
                    )
                    continue
                cells = [
                    d["success"],
                    _mp(d.get("game_s_successful")),
                    _mp(d.get("wall_ms")),
                ]
                for k, _ in extra:
                    cells.append(str(d.get(k)) if k.endswith("_total") else _mp(d.get(k)))
                fails = ", ".join(d.get("failed_cases") or []) or NA
                w(f"| `{key}` | {ver} | " + " | ".join(cells) + f" | {fails} |")
        w("")

    ctrl_table(
        "drive",
        "4. 駕駛（16 條固定種子路線）",
        [
            ("collisions_total", "碰撞總數"),
            ("max_dev_m", "最大偏離路線 m 中位數/P95"),
            ("final_dist_m", "停車距目標 m 中位數/P95"),
        ],
    )
    ctrl_table(
        "heli",
        "5. 直升機（9 組距離 / 風況）",
        [("landing_error_m", "降落誤差 m 中位數/P95"), ("max_alt_m", "最高高度 m 中位數/P95")],
    )
    w("## 6. Cayo 指紋解謎（12 個種子，含模糊與位移）")
    w("")
    w(
        "| 版本 | 成功 | 遊戲秒 中位數/P95 | 牆鐘 ms 中位數/P95 | 按鍵數 中位數/P95 | 錯誤送出 中位數/P95 | 失敗案例 |"
    )
    w("|---|---|---|---|---|---|---|")
    for ver, d in (("基準", b.get("fingerprint")), ("最終", f.get("fingerprint"))):
        if not d or "success" not in d:
            w(f"| {ver} | {NA} | {NA} | {NA} | {NA} | {NA} | {NA} |")
            continue
        w(
            f"| {ver} | {d['success']} | {_mp(d.get('game_s_all'))} | {_mp(d.get('wall_ms'))} | "
            f"{_mp(d.get('presses'))} | {_mp(d.get('failed_submits'))} | {', '.join(d.get('failed_cases') or []) or NA} |"
        )
    w("")

    # heist
    w("## 7. Cluckin' Bell Farm Raid 全流程（任務模擬器）")
    w("")
    bh, fh = b.get("heist") or {}, f.get("heist") or {}
    w(f"基準版：{bh.get('skipped', '有結果')}（Phase 3 尚未實作）。")
    w("")
    if "skipped" in fh:
        w(f"最終版未執行：{fh['skipped']}")
    else:
        w("「驗證正確」= 回報成功，且 6 個任務各**恰好**啟動 1 次、結算畫面各**恰好**確認 1 次。")
        w("")
        w("| 情境 | 驗證正確 | 遊戲秒 中位數/P95 | 牆鐘秒 中位數/P95 | 失敗 |")
        w("|---|---|---|---|---|")
        for key, d in fh.items():
            w(
                f"| `{key}` | {d['verified_correct']} | {_mp(d.get('game_s'))} | {_mp(d.get('wall_s'))} | "
                f"{'; '.join(d.get('failures') or []) or NA} |"
            )
        w("")
        w("`faults` 情境在同一次執行中注入：兩個任務載入很慢（60 s / 90 s）、任務中途 5 s 無法辨識的畫面、")
        w("大廳與結算畫面各丟失一次確認鍵、以及一次強制任務失敗（觸發快速重來）。")
    w("")
    w("## 未驗證項目")
    w("")
    w("| 類別 | 狀態 | 缺少的證據 |")
    w("|---|---|---|")
    w("| 模擬器 | 已執行（本頁） | — |")
    w(
        '| 真實截圖重播 | **未驗證** | 沒有任何真實 GTA V 截圖（`origin: "recorded"` 的 fixture 組）可供重播。 |'
    )
    w("| 實機遊戲 | **未驗證** | 這個環境無法執行 GTA V，也沒有 Windows、DXGI 擷取或虛擬手把驅動。 |")
    w("")
    w(f"各區段牆鐘時間（秒）：基準版 {base.get('section_wall_s')}；最終版 {final.get('section_wall_s')}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--baseline", default="f7aa649", help="baseline commit (default: f7aa649)")
    ap.add_argument("--out", type=Path, default=HERE / "results")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--skip-run", action="store_true", help="re-render summary.md from existing JSON")
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    bjson, fjson = a.out / "baseline.json", a.out / "final.json"
    if not a.skip_run:
        base_commit = git("rev-parse", "--short", a.baseline)
        head = git("rev-parse", "--short", "HEAD")
        dirty = bool(git("status", "--porcelain", "--", "src"))
        final_label = f"{head}+working-tree" if dirty else head
        with tempfile.TemporaryDirectory(prefix="gtao-bench-") as tmp:
            base_src = extract_src(base_commit, Path(tmp))
            run_suite(base_src, "baseline", base_commit, bjson, a.quick)
        run_suite(ROOT / "src", "final", final_label, fjson, a.quick)
    summary = render(json.loads(bjson.read_text()), json.loads(fjson.read_text()))
    (a.out / "summary.md").write_text(summary)
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
