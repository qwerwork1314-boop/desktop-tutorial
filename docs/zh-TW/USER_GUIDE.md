# 使用指南（Phase 1–3）

本文說明如何安裝、在模擬器上驗證，以及（自負風險）在真實遊戲上執行
**The Cluckin' Bell Farm Raid（Cluckin' Bell 農場突襲）** 工作流程。
指令、路徑、設定鍵與識別字保持英文原樣。

> **先讀這段。** Rockstar 的服務條款禁止自動化 GTA Online 遊戲內容，無論使用何種技術，
> 帳號都可能被封鎖。本專案**不會**嘗試躲避反作弊：沒有 HID「隔離」橋接、沒有隨機時間抖動、
> 沒有防 AFK。開發目標是故事模式與內建模擬器。如果你把它用在 GTA Online，帳號風險由你自行承擔。
>
> 到目前為止，**所有** Phase 3 測試都只在模擬器上跑過。**沒有任何一次真實遊戲內的突襲成功紀錄。**

## 1. 安裝

```bash
pip install -e ".[dev]"            # Python 3.12 以上
pip install -e ".[dev,windows]"    # Windows：DXGI 擷取、SendInput、虛擬手把
```

* 真正的 OCR 需要 Tesseract 執行檔：Linux 用 `apt install tesseract-ocr`，Windows 用 UB-Mannheim 版本。
* 類比駕駛、飛行與**戰鬥**需要虛擬手把：安裝 ViGEmBus 驅動與 `vgamepad`（本專案未在 Windows 上實測，見已知限制）。

## 2. 在模擬器上驗證（不需要遊戲）

```bash
gtao-agent selftest                 # Phase 1：選單巨集（零食、邀請制戰局）
gtao-agent selftest --phase2        # 駕駛 / 直升機 / 指紋解謎模擬器
gtao-agent selftest --phase3        # 完整 Cluckin' Bell 工作流程（6 個任務）在任務模擬器上
gtao-agent heist cluckin_bell --sim                 # 同上，可加選項
gtao-agent heist cluckin_bell --sim --limit 1       # 只跑第一個任務（約 6 秒）
gtao-agent heist cluckin_bell --sim --keyboard      # 鍵盤後端：戰鬥會交給人類（預期行為）
gtao-agent heist cluckin_bell --sim --db run.sqlite3   # 進度寫進檔案；再跑一次會接續
pytest -q                           # 完整離線測試
```

`heist --sim` 會輸出 JSON，其中 `note` 欄位一定寫著這是模擬器結果、**不是**遊戲內的突襲。
`verification` 只有在畫面來源是模擬器時才是 `SYNTHETIC_VERIFIED`。

效能基準（基準版 vs 最終版，相同輸入與種子）：

```bash
python benchmarks/compare.py                  # 約 15 分鐘；輸出 benchmarks/results/summary.md
python benchmarks/compare.py --quick          # 小樣本，只用來確認工具能跑
gtao-agent bench --config agent.toml          # 量測你自己電腦上的擷取與 OCR 延遲
```

## 3. 工作流程怎麼運作

Runner（`src/gtao_agent/missions/runner.py`）是一個**看畫面再決定**的迴圈，不是腳本：

1. 擷取一幀並辨識畫面種類：載入、過場、來電、任務大廳、標題卡、MISSION PASSED、MISSION FAILED、遊戲畫面、無法辨識。
2. 根據畫面**加上**已儲存的進度選出階段（stage），並執行該階段。
3. 在每個無法重複的動作前後，把進度存進 SQLite（`db_path`，鍵為 `heist:cluckin_bell:progress`）。

| 階段 | 進入條件（畫面上看到的） | 成功條件（畫面上看到的） | 逾時 → 復原 |
|---|---|---|---|
| `wait_transition` | 載入 / 過場 / 標題卡 | 換成其他畫面 | `transition_timeout_s` → 交給人類 |
| `await_start` | 自由模式、沒有目標、沒有任務標記 | 出現任務標記、大廳或目標 | `await_start_timeout_s` → 交給人類 |
| `travel_to_start` | 自由模式、雷達上有標記 | 任務大廳出現 | 移動逾時，重試後 → 交給人類 |
| `launch` | 已知任務名稱的大廳 | 畫面離開大廳 | 按鍵重試後 → 交給人類 |
| `objectives` | 遊戲畫面有目標文字 | 目標文字改變 | 每個目標最多 `objective_attempts` 次 → 交給人類 |
| `results` | MISSION PASSED | 結算畫面被關閉 | 按鍵重試後 → 交給人類 |
| `failure` | MISSION FAILED | 選擇的重來 / 離開選項被接受 | 快速重來 ×2 → 重來 ×1 → 離開並交給人類 |
| `unknown` | 無法辨識 | 回到已知畫面 | `unknown_grace_s` → 交給人類（期間不按任何鍵） |

重點：

* **按了鍵或時間到，都不算進度。** 只有畫面出現成功條件，階段才算完成。
* **不會重複做完的事。** 已完成的任務不會再啟動；已離開的大廳不會再按確認；同一個結算畫面的收入只記一次。
* **人類接手後也能接續。** 如果你在交接後自己把任務打完（連結算畫面都按掉），重新執行時 runner 看到下一個任務的大廳，
  會把前一個任務標成 `completed_inferred`（沒看到結算畫面，所以**不**記收入），然後只啟動下一個任務。
* **不認得就交給人類。** 不認得的目標文字、小遊戲（駭入、開鎖等）、鍵盤後端下的戰鬥、非邀請制戰局下的戰鬥，
  都會暫停並交給你，原因寫在 `progress.handoff.reason`。

## 4. 在真實遊戲上執行（未驗證，自負風險）

### 4.1 準備

1. 遊戲設定：英文介面、1920×1080、16:9、雷達朝向「跟隨角色方向」。其他語言或比例需要重新校正。
2. 用自己的截圖校正 HUD 位置：
   ```bash
   gtao-agent calibrate --image my_screenshot.png --out cal.png --dump-layout layout.json
   ```
   打開 `cal.png` 檢查每個框是否對準；不準就編輯 `layout.json`。
3. 建立 `agent.toml`（從 `config/agent.example.toml` 複製）：
   ```toml
   capture = "dxgi"
   actuator = "vgamepad"        # 戰鬥只允許手把後端；win_sendinput 會在戰鬥時交給人類
   ocr = "tesseract"
   layout_path = "layout.json"
   db_path = "gtao_agent.sqlite3"

   [control]
   drive_preset = "conservative"   # 第一次實機請用保守設定
   flight_preset = "conservative"

   [heist]
   handoff_wait_s = 0              # CLI 模式建議 0：交接時停止，你處理完再重新執行
   preflight_invite_only = true    # 先切換到邀請制戰局（戰鬥的前提）
   ```
4. 在遊戲中確認你已經能接到 Vincent 的來電或看到任務起點（依公開攻略，未驗證）。

### 4.2 執行

```bash
gtao-agent heist cluckin_bell --live --config agent.toml --countdown 10
```

* 會先印出服務條款警告，倒數期間請切到遊戲視窗。
* **緊急停止**：`Ctrl+Shift+Backspace`（鎖定，只有人能解除）。
* 遊戲視窗失去焦點、或你自己動了鍵盤滑鼠，都會立刻暫停並放開所有按鍵。
* 結束時輸出 JSON：`outcome`、`detail`、`data.completed`、`data.payouts`、`data.handoff`。

### 4.3 交接（handoff）之後

1. 看 `data.handoff.reason`，例如 `no rule matches this objective`、`no solver for heist hacking minigames: hand off`、`unrecognized screen`。
2. 自己在遊戲中完成那一步（或整個任務）。
3. 用**同一個指令**重新執行；runner 會從 SQLite 讀回進度接續，不會重做已完成的任務。
4. 想從頭開始：加 `--fresh`。

若改用儀表板（`gtao-agent dashboard --mcp`）並讓 Codex 呼叫 `run_heist`，可以把 `handoff_wait_s` 設成大於 0：
交接時 runner 會等你完成後在儀表板按 **Resume**，再繼續。

### 4.4 查看進度

* MCP 資源：`gtao://heist/progress/cluckin_bell`（每個任務的 `status`：`completed`、`completed_inferred`、`current`、`pending`）。
* 直接查 SQLite：
  ```bash
  sqlite3 gtao_agent.sqlite3 "select value from kv where key='heist:cluckin_bell:progress'"
  sqlite3 gtao_agent.sqlite3 "select phase, outcome, payout, failure_signature from attempts order by id"
  ```

## 5. 調整

| 設定鍵 | 預設 | 用途 |
|---|---|---|
| `[heist] unknown_grace_s` | 20 | 無法辨識的畫面持續多久就交給人類 |
| `[heist] transition_timeout_s` | 180 | 載入 / 過場 / 標題卡的上限 |
| `[heist] await_start_timeout_s` | 600 | 等待任務起點出現的上限 |
| `[heist] travel_timeout_s` | 300 | 單次移動到任務起點的上限 |
| `[heist] objective_attempts` | 3 | 同一行目標最多嘗試幾次 |
| `[heist] quick_restarts` / `full_restarts` | 2 / 1 | 任務失敗後的重來次數 |
| `[heist] handoff_wait_s` | 0 | 0 = 交接就停止；> 0 = 等人按 Resume |
| `[heist] preflight_invite_only` | true | 開始前先切到邀請制戰局 |
| `[control] drive_preset` | balanced | `fast` / `balanced` / `conservative` / `legacy` |
| `[control] flight_preset` | balanced | `fast` / `balanced` / `conservative` |

目標文字的對應規則在 `src/gtao_agent/data/objective_rules.json`，任務清單在
`src/gtao_agent/data/heists/cluckin_bell.json`。實機的目標文字與攻略寫法不同時，改這兩個檔案即可，不需要改程式。
