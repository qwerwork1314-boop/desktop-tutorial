# 驗證狀態與已知限制（Phase 1–3）

英文完整版：[../LIMITATIONS.md](../LIMITATIONS.md)。本頁是同樣內容的繁體中文整理。

## 狀態標記

| 標記 | 意思 |
|---|---|
| `SYNTHETIC_VERIFIED` | 在 `gtao_agent.sim` 畫出的合成畫面上，自動化測試通過。證明演算法與串接正確；**不**證明在真實 GTA V 畫面上準確，因為合成 HUD 是依照偵測器讀取的同一套版面畫出來的。 |
| `UNVERIFIED` | 邏輯有測試，但對真實遊戲的假設（選單文字、顏色、位置、時序、只能在 Windows 跑的 API）沒有被檢查過。 |
| `STUB` | 只有介面，回傳 `outcome: "stub"`。 |
| 未驗證 | 本報告中「完全沒有執行」的項目，例如真實截圖重播、實機遊戲。 |

目前**沒有任何元件**達到 `CAPTURE_VERIFIED`：開發過程中沒有任何真實錄製的遊戲畫面可用。

## 三種證據，分開看

| 證據類型 | 狀態 | 說明 |
|---|---|---|
| 模擬器 | 已執行 | 所有測試與效能基準都在這一層。 |
| 真實截圖重播 | **未驗證** | 沒有任何 `origin: "recorded"` 的真實 fixture 組。 |
| 實機遊戲 | **未驗證** | 開發環境是 Linux 容器，無法執行 GTA V，也沒有 DXGI、SendInput 或 ViGEmBus。 |

## Phase 3 元件

| 元件 | 狀態 | 說明 |
|---|---|---|
| 任務畫面辨識（`perception/mission.py`） | 模擬器 SYNTHETIC_VERIFIED / 遊戲 UNVERIFIED | 辨識載入、過場、來電、任務大廳、標題卡、MISSION PASSED / FAILED、遊戲畫面、無法辨識；讀取目標文字、提示文字、大字標題、大廳與失敗選單、結算行與收入。區域、顏色與關鍵字（`ScreenVocabulary`）都是假設。MISSION PASSED 的大字是遊戲的特殊字型，Tesseract 沒有在真實字型上測過；非英文介面需要新的詞彙表。 |
| 疊加文字 OCR（`prepare_overlay_text`） | SYNTHETIC_VERIFIED | 只保留碰到黑色描邊的亮色字形；找不到字形就不做 OCR，所以空白區域讀成 `""`，不會亂猜。未在真實 HDR 畫面與字型上測試。 |
| 雷達威脅標記、準星鎖定、步行雷達比例 | SYNTHETIC_VERIFIED | 假設警察是藍點、敵人是紅點、鎖定時準星變紅、步行時雷達比例固定。真實遊戲的雷達縮放與圖示未驗證。 |
| 任務定義（`data/heists/cluckin_bell.json`） | UNVERIFIED | 6 個任務依序：Slush Fund → Breaking and Entering → Concealed Weapons → Hit and Run → Disorganized Crime → Scene of the Crime，取自公開攻略。各攻略對 Slush Fund 是否算前置任務說法不一。Runner 不寫死任務內容，而是跟著畫面上的目標文字做。 |
| 目標文字規則（`data/objective_rules.json`） | UNVERIFIED | 9 條關鍵字規則，把目標文字對應到動作（移動、上車、互動、甩掉警察、戰鬥、保持移動、等待、小遊戲）。沒有規則對得上的，一律交給人類。真實的目標文字寫法未驗證。 |
| 工作流程 Runner（`missions/runner.py`） | 模擬器 SYNTHETIC_VERIFIED / 遊戲 UNVERIFIED | 每個階段都有可觀察的進入條件、成功條件、逾時與復原。每一步都存進度，所以接續時不會重新啟動已完成的任務，也不會重複按不可重複的鍵。測試涵蓋：完整流程、慢速載入、無法辨識的畫面、五個中斷點取消後接續、E-Stop / 暫停 / 失焦、任務失敗、按鍵遺失、人類接手完成任務。**模擬器通過不等於遊戲內突襲成功。** |
| 步行移動（`controllers/on_foot.py`） | 模擬器 SYNTHETIC_VERIFIED / 遊戲 UNVERIFIED | 朝雷達標記走。不處理障礙物、門、樓梯；走不到就在嘗試上限後交給人類。 |
| 甩掉警察（`controllers/evade.py`） | 模擬器 SYNTHETIC_VERIFIED / 遊戲 UNVERIFIED | 開車遠離藍點直到通緝消失。模擬器的警察只是簡單追逐者，沒有路障與直升機。 |
| 戰鬥（`controllers/combat.py`） | 模擬器 SYNTHETIC_VERIFIED / 遊戲 UNVERIFIED | 只用遊戲內建的鎖定（瞄準 → 鎖定 → 開火），只打 NPC；只在手把後端、且戰局經代理驗證為邀請制時才執行，否則交給人類。沒有掩護、換武器或補血（除了零食策略）。 |
| `handle_mission_failure`（MCP 工具） | SYNTHETIC_VERIFIED / 遊戲 UNVERIFIED | `replan` 只讀畫面不按鍵；`quick_restart`、`abort_to_freemode` 選擇對應選項並確認。暫停時回傳 `blocked`。失敗選單文字是假設。 |
| `run_heist`（MCP 工具、`gtao-agent heist`） | 模擬器 SYNTHETIC_VERIFIED / 遊戲 UNVERIFIED | 只有畫面來自模擬器時 `verification` 才是 `SYNTHETIC_VERIFIED`，否則一律 `UNVERIFIED`。 |
| `navigate_to_objective` 的步行 / 游泳 / `stealth=true` | STUB | MCP 工具仍是 stub。步行移動只存在於 runner 內部；游泳與潛行完全沒有。 |
| `solve_minigame`：casino_fingerprint、keypad、plasma_cutter | STUB | Runner 遇到像小遊戲的目標會交給人類。 |
| `execute_combat_or_stealth`（MCP 工具） | STUB | 只有 `auto_snacks` 參數有作用。戰鬥只存在於 runner 內部，限制如上。 |
| `configure_heist_board` | STUB | 依公開攻略，Cluckin' Bell Farm Raid 是一連串聯絡人任務，沒有搶劫規劃板，Phase 3 不需要。 |
| 手機動作（`call_mechanic`、`claim_mmi`） | STUB | Runner 等聯絡人來電，不主動撥號。 |

Phase 1–2 元件（HUD 偵測、選單巨集、駕駛、直升機、Cayo 指紋）的狀態見英文版表格；它們同樣只在模擬器上驗證過。

## 實機風險（依可能發生的順序）

1. **畫面辨識。** 大字標題、目標文字、結算畫面的位置、顏色與關鍵字都是猜的。對不上時 runner 會看到「無法辨識」，
   在 `unknown_grace_s` 後交給人類，期間**不會盲按**。
2. **目標文字寫法。** 對不上規則的目標會交給人類。第一次實機預期會有好幾次交接，需要依實際文字修改 `data/objective_rules.json`。
3. **目標文字是否一直顯示。** Runner 假設任務中目標文字會持續出現；如果實機的目標文字幾秒後就淡出，
   runner 會把「任務中沒有目標」當成過場等待，`transition_timeout_s` 後交給人類。這一點只能靠實機錄影確認。
4. **任務順序。** 依公開攻略的順序（未驗證）。如果實際順序不同，runner 會在大廳看到「已完成」的任務時交給人類，而不是做錯動作。
5. **駕駛與飛行。** 沒有避車、避障，也沒有降落點安全檢查。失敗會表現為「卡住」或逾時，先重試再交接。
6. **戰鬥。** 只有鎖定，沒有掩護。預期會死亡與任務失敗；runner 快速重來 2 次、重來 1 次，然後離開並交給人類。
7. **輸入。** SendInput 只有鍵盤。類比轉向與戰鬥需要虛擬手把（`vgamepad` / ViGEmBus），本專案沒有在 Windows 上實測過。
8. **帳號風險。** 自動化 GTA Online 可能違反 Rockstar 的服務條款，見 README。

## 刻意不做的事

* 硬體 HID「隔離」橋接、隨機化的人性化或時間抖動：它們唯一的用途是躲避反作弊。
* 防止因 AFK 被踢：看門狗只會警告，不會做其他事。
* 對真人玩家的戰鬥：戰鬥只在邀請制戰局、只對 NPC。
* 偽造小遊戲結果：不認得的小遊戲一律交給人類。

## 待補的缺口

1. 錄製真實畫面（1080p、1440p、21:9）並標註，存成 `origin: "recorded"` 的 fixture 組，重新校正 `HudLayout` 與 `MissionLayout`，把偵測器提升到 `CAPTURE_VERIFIED`。
2. 用 OCR 分類警告與錯誤畫面（Rockstar 服務、交易失敗）。
3. 錄製真實的駕駛、飛行、槍戰與指紋畫面，用來調整控制器參數；目前所有參數都只在模擬器上調過。
4. 收集 6 個任務的真實目標文字，轉成規則與重播測試。
