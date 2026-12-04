# 最終報告：強化現有代理 + Phase 3（Cluckin' Bell Farm Raid）

## 摘要

* **分支**：`claude/gtao-autonomous-heist-v3-yjhy90`
* **基準 commit**（本輪工作開始前）：`f7aa649`
* **本輪 commit**：`c550244` → `ac620ea` → `6ec24e6` → `cb7cd14` → `2ceed2f` → 文件與基準結果 commit（見第 6 節）
* **一句話**：UI 巨集、駕駛 / 飛行 / 解謎都經過強化並在更多情境下驗證；Phase 3 的完整工作流程
  （接任務 → 5 個前置任務 → 終局 → 結算畫面）已經能在**任務模擬器**上從頭跑到尾，並通過中斷、慢速載入、
  無法辨識畫面、任務失敗、按鍵遺失、人類接手等測試。
* **沒有做到的**：沒有任何一次**真實遊戲內**的突襲。真實截圖重播與實機執行都是**未驗證**，原因與需要的素材見最後一節。

## 1. 感知、OCR 與依畫面反應的操作（commit `c550244`，本輪再強化）

| 要求 | 做法 | 證據 |
|---|---|---|
| 選單列順序、計數器、選取判定、快取失效 | 選單游標用「高亮列 + 列像素二值化」的結構狀態判定，背景動畫不會讓它前進；OCR 快取以二值化像素為鍵 | `tests/test_robust_ui.py` |
| 只有計數器從 10 變 9 的回歸測試 | 兩張畫面只差標題列的 `10/12` → `9/12`：快取以像素為鍵，所以是未命中、重新讀取；用真 Tesseract 讀到 `(9, 12)` 而不是快取裡的 10，切回原畫面又讀到 `(10, 12)` | `test_counter_10_to_9_is_not_served_from_cache`、`test_cache_is_keyed_on_pixels_so_a_counter_change_is_a_miss` |
| 等待「預期的」畫面狀態，而不是任何像素變化 | `MacroContext.press_until`：按下後等預期狀態；逾時先重新檢查畫面，只有畫面**仍是按之前的狀態**才重按；不可重複的按鍵永不重按 | `macros/base.py`、`test_robust_ui.py` |
| 丟幀、慢選單、失焦 | 模擬器可注入輸入延遲、遺失按鍵、動畫背景、擷取凍結；失焦立即暫停並放開所有鍵 | `test_robust_ui.py`、`test_phase3_heist.py` |
| 所有重試有上限；中斷 / 關閉時放開所有按鍵 | 每個 `press_until` 有 `retries`；`Runtime.stop` 先封鎖輸入再取消技能、最後放開；Phase 3 測試在每次中斷後檢查 `released()` | `test_phase3_heist.py` |
| 本輪新增 | 任務畫面的疊加文字 OCR：先找有黑色描邊的亮色字形，**沒有字形就不做 OCR**（不會從雜亂背景亂猜文字）；血條偵測拒絕中性灰色畫面（避免把灰色錯誤畫面當成 HUD） | `test_mission_perception.py`（含真 Tesseract） |

## 2. 駕駛、飛行與解謎（commit `ac620ea`）

* 16 條固定種子的駕駛路線（抓地力上限、彎道牆、髮夾彎、S 彎、逆向與偏離路線起步、跑車、隨機路線）與
  9 組直升機情境（180–800 m、0–4.5 m/s 風、陣風），每個案例都量測成功率、完成時間、碰撞、路線偏離與降落誤差。
* 預設組：`fast` / `balanced`（預設）/ `conservative` / `legacy`（駕駛），`fast` / `balanced` / `conservative`（飛行）。
  取捨見 [BENCHMARKS.md](BENCHMARKS.md) 第 3 節；**第一次實機請用 `conservative`**。
* 指紋解謎模擬器加入輸入延遲與遺失按鍵注入。

## 3. Phase 3：Cluckin' Bell Farm Raid 完整工作流程（commit `6ec24e6`、`cb7cd14`、`2ceed2f`）

### 範圍

依公開攻略（未經實機驗證）的 6 個任務，全部接成一個可執行的流程：

| 順序 | 任務 | 類型 |
|---|---|---|
| 1 | Slush Fund | 前置（由 Vincent 來電開始） |
| 2 | Breaking and Entering | 前置 |
| 3 | Concealed Weapons | 前置 |
| 4 | Hit and Run | 前置 |
| 5 | Disorganized Crime | 前置 |
| 6 | Scene of the Crime | 終局 |

### 每個階段都有可觀察的進入 / 成功條件、逾時與復原

見 [USER_GUIDE.md](USER_GUIDE.md) 第 3 節的表格。按鍵或時間到**永遠不算**任務進度。

### 測試（全部在 SYNTHETIC 任務模擬器 `MissionWorld` 上）

| 要求 | 測試 |
|---|---|
| 至少一條完整成功路徑 | `test_full_heist_end_to_end_success`：6 個任務各啟動 1 次、每個步驟完成 1 次、結算各確認 1 次、收入各記 1 次；`gtao-agent selftest --phase3` |
| 慢速載入 | `test_slow_loading_is_waited_out_without_extra_presses`；超過逾時 → `test_loading_longer_than_timeout_hands_off_then_resumes_without_relaunch` |
| 無法辨識的畫面 | 短暫：`test_transient_unknown_screen_is_waited_out`；持續：`test_persistent_unknown_screen_hands_off_without_pressing_anything` |
| 任務中途中斷 | `test_cancel_midway_then_resume_repeats_nothing`（開車中、步行互動中、按下大廳確認後、結算按下後、戰鬥中 5 個點）；結算畫面按下前取消；E-Stop / 暫停 / 失焦 |
| 接續不重做 | 上述每個中斷測試都檢查：任務只啟動 1 次、每個步驟只完成 1 次、收入只記 1 次；`test_never_relaunches_a_completed_mission`；`test_mission_finished_by_the_human_while_stopped_is_credited_not_repeated` |
| 任務失敗 | 快速重來；連續失敗 → 重來 → 離開並交接；失敗選單始終沒出現 → 不按鍵、交接 |
| 按鍵遺失 | 大廳確認遺失、結算確認遺失（不重複記收入） |
| 交給人類 | 非邀請制戰局拒絕戰鬥（瞄準時間 = 0）、鍵盤後端戰鬥、小遊戲、不認得的目標、找不到任務起點、移動到不了 |
| 串接 | MCP 工具 `run_heist`、資源 `gtao://heist/progress/{heist_id}`、`handle_mission_failure`、CLI `heist --sim` / `selftest --phase3` |
| 真 Tesseract | 每一種任務畫面都用真 Tesseract 在合成畫面上讀過一次 |

### 本輪自我檢查中發現並修正的問題

1. **人類接手後無法接續**（`cb7cd14`）：交接後如果玩家自己把任務打完，舊版 runner 仍以為「任務進行中」，
   會在自由模式等 180 秒後再交接一次。現在交接後會從畫面重新判斷；看到下一個任務的大廳、標題卡或結算畫面時，
   把前面的任務標為 `completed_inferred`，**不**捏造收入。
2. **失敗選單一直沒出現時，只受 `max_iterations` 限制地反覆等待**（`2ceed2f`）：現在 `3 × fail_menu_wait_s` 後交給人類，期間不按任何鍵；
   任何階段中「按鍵始終沒生效」或「擷取停止」這類錯誤，也一律轉成交接（暫停並通知你），而不是直接結束。
3. **暫停時 `handle_mission_failure` 回報錯誤種類**：暫停中應回 `blocked`，已修正並有測試。
4. **灰色錯誤畫面被當成 HUD**、**大字標題 OCR 區域與選單重疊**、**OCR 在雜亂背景上亂讀**：都已修正並有回歸測試。

## 4. 效能基準：前後對照（模擬器）

相同模擬器、相同路線、相同種子、相同故障排程，依序在同一台機器上執行。完整說明見 [BENCHMARKS.md](BENCHMARKS.md)。

| 項目 | 基準 `f7aa649` | 最終 | 樣本數 |
|---|---|---|---|
| Invite-Only 巨集，輸入延遲 | 0/10（當機） | **10/10** | 10 |
| Invite-Only 巨集，按鍵遺失（模擬器 OCR / 真 Tesseract） | 0/10 / 0/3（當機） | **10/10 / 3/3** | 10 / 3 |
| 吃零食巨集，4 種情境 | 各 10/10 | 各 10/10 | 每格 10 |
| 吃零食，按鍵遺失時遊戲秒 | 1.73 s | 2.47 s（較慢：先確認按鍵沒生效才重按） | 10 |
| Invite-Only 乾淨流程牆鐘 中位數（模擬器 OCR / 真 Tesseract） | 405 / 1677 ms | 981 / 2678 ms（較慢：每步多讀一次畫面） | 10 / 3 |
| 駕駛 16 路線（類比）成功 / 碰撞 | 15/16 / 14 | **16/16 / 0** | 16 |
| 駕駛，最大偏離 P95 / 停車距目標 中位數 | 27.86 m / 2.1 m | **11.7 m / 0.35 m** | 16 |
| 駕駛，兩版都成功的 15 條總遊戲秒 | 411.3 s | 423.7 s（慢 3%） | 15 |
| 直升機 9 組（含風）成功 | 5/9 | **9/9** | 9 |
| 直升機降落誤差 中位數 / P95 | 5.66 / 16.47 m | **1.94 / 3.6 m** | 9 |
| 直升機，兩版都成功的 5 組總遊戲秒 | 234.5 s | 248.9 s（慢 6%） | 5 |
| Cayo 指紋 12 種子 | 12/12，2.08 / 2.72 s | 12/12，相同 | 12 |
| HUD 每幀 中位數 / P95 | 4.41 / 6.57 ms | 3.5 / 6.65 ms（視為無差異） | 300 |
| 選單 OCR 冷讀取 中位數 / P95 | 195.7 / 263.7 ms | 161.5 / 268.7 ms（視為無差異） | 18 |
| 選單 OCR 快取命中 中位數 / P95 | 4.11 / 4.54 ms | 4.26 / 4.92 ms | 60 |
| Cluckin' Bell 全流程（乾淨 / 注入故障） | 未實作 | **3/3 / 3/3** | 3 + 3 |

環境：Intel Xeon @ 2.30 GHz（4 核心、只用 CPU）、Linux、Python 3.13.18、OpenCV 5.1.0、Tesseract 5.3.4。

**真實截圖重播：未驗證。實機遊戲：未驗證。** 沒有任何真實畫面或錄影可用，開發環境也無法執行 GTA V。

## 5. 驗證紀錄

在最後一個程式 commit `2ceed2f` 上逐一執行文件中的每個指令（Linux 容器、無 GPU、無遊戲）：

| 指令 | 結果 | 耗時 | 說明 |
|---|---|---|---|
| `gtao-agent selftest` | rc=0 | 12.9 s | |
| `gtao-agent selftest --tesseract` | rc=0 | 17.1 s | 真 Tesseract 5.3.4 |
| `gtao-agent selftest --phase2` | rc=0 | 5.6 s | |
| `gtao-agent selftest --phase3` | rc=0 | 31.7 s | 6 個任務全部通過（模擬器） |
| `gtao-agent heist cluckin_bell --sim` | rc=0 | 27.7 s | 同上，輸出含「不是遊戲內突襲」的 `note` |
| `gtao-agent heist cluckin_bell --sim --limit 1` | rc=0 | 5.5 s | |
| `gtao-agent heist cluckin_bell --sim --keyboard --limit 2` | rc=1（**預期**） | 9.0 s | 第 2 個任務遇到戰鬥，鍵盤後端依設計交給人類 |
| `gtao-agent heist cluckin_bell --sim --limit 1 --db run.sqlite3`（連跑兩次） | rc=0 / rc=0 | 6.2 / 6.4 s | 第二次讀到已完成的進度，從新的一輪開始 |
| `gtao-agent heist cluckin_bell`（沒指定模式） | rc=2（**預期**） | 0.2 s | 要求選 `--sim` 或 `--live` |
| `gtao-agent heist cluckin_bell --live --config config/agent.example.toml` | rc=2（**預期**） | 0.3 s | 範例設定是模擬器擷取，`--live` 拒絕執行 |
| `gtao-agent bench`、`gtao-agent bench --config config/agent.example.toml --frames 50` | rc=0 | 1.4 / 1.2 s | |
| `gtao-agent codex-config`、`gtao-agent goal "..."` | rc=0 | 0.2 s | |
| `gtao-agent calibrate --image ... --out ... --dump-layout ...` | rc=0 | 0.6 s | |
| `gtao-agent mcp --transport stdio`（以 MCP 客戶端連線） | rc=0 | 1.9 s | 列出 10 個工具含 `run_heist`；暫停時 `run_heist` 回 `blocked`；進度資源可讀 |
| `gtao-agent dashboard --locale zh-TW`（Xvfb） | 可啟動 | — | 主環境的 Python 3.13 沒有 `tkinter`，改用 Python 3.12 + `python3-tk` 的虛擬環境啟動成功：繁中介面、約 30 fps、預設暫停 |
| `python benchmarks/compare.py --quick` | rc=0 | 208 s | |
| `python benchmarks/run_suite.py ... --only heist`（`2ceed2f`） | rc=0 | 214 s | 乾淨 3/3（464.4 遊戲秒）、注入故障 3/3（625.9 遊戲秒），與 `cb7cd14` 的結果相同 |
| `ruff check src tests benchmarks`、`ruff format --check ...` | rc=0 | | |
| `mypy`（strict，77 個檔案，含 `benchmarks/`） | rc=0 | | |
| `python -m pytest -q` | rc=0 | 468 s | 356 個測試：355 通過、1 個略過（Tk 測試，主環境無 `tkinter`）；該 Tk 測試在 Python 3.12 + Xvfb 下另外執行並通過 |

## 6. 提交與推送

* 分支 `claude/gtao-autonomous-heist-v3-yjhy90`，推送到 `origin`（`git push -u origin claude/gtao-autonomous-heist-v3-yjhy90`）。
* 最後一個**程式** commit：`2ceed2f`。文件與基準結果（`docs/zh-TW/`、`benchmarks/results/`、README / LIMITATIONS 更新）在其後的一個 commit；
  用 `git log -1 --format=%h -- docs/zh-TW/REPORT.md` 可查到確切 hash。
* 沒有建立 Pull Request。

重新驗證：

```bash
git checkout claude/gtao-autonomous-heist-v3-yjhy90
pip install -e ".[dev]"
python -m pytest -q
ruff check src tests benchmarks && ruff format --check src tests benchmarks && mypy
gtao-agent selftest --phase3
python benchmarks/compare.py --baseline f7aa649
```

## 7. 實機剩餘風險

見 [LIMITATIONS.md](LIMITATIONS.md)「實機風險」。最重要的幾點：

1. 畫面區域、顏色、關鍵字都是猜的；對不上時會交接，不會盲按。
2. 公開攻略提到 Breaking and Entering 與 Disorganized Crime 有駭入步驟，runner 沒有解法，**預期會在這裡交給你**。
3. 目標文字若在實機幾秒後淡出，runner 會在 `transition_timeout_s` 後交接。
4. 戰鬥只有鎖定、沒有掩護；只在手把後端與邀請制戰局下執行。
5. 自動化 GTA Online 可能違反服務條款，帳號風險自負。

## 8. 需要你提供的素材（一次列完）

程式端能離線完成的都已完成。要把「未驗證」往前推，最小需要以下素材。請用**英文介面、1920×1080、全螢幕、不要疊加其他軟體的畫面**：

| # | 請擷取 | 用來驗證 |
|---|---|---|
| 1 | 自由模式步行與開車各 1 張，雷達上有任務標記 | HUD 版面、血條、雷達標記顏色與位置（`HudLayout`、`find_objective_blip`） |
| 2 | Vincent 來電畫面 1 張 | 來電區域與文字讀取 |
| 3 | Slush Fund 任務大廳 1 張（看得到開始任務的選項與選取高亮） | 大廳標題、列文字、選取判定（`launch` 階段） |
| 4 | 任務開場的任務名稱標題卡 1 張 | 大字標題區域與字型能否被 OCR 讀出 |
| 5 | 任務中底部有目標文字的畫面 3–5 張（不同目標） | 目標文字區域與實際寫法（`objective_rules.json`） |
| 6 | MISSION PASSED 大字 1 張 + 有收入金額的結算畫面 1 張 | 通過判定、收入解析 |
| 7 | MISSION FAILED + 失敗選項選單 1 張 | 失敗選單文字與快速重來流程 |
| 8 | 直升機中（看得到高度計）1 張；被警察追（雷達藍點、通緝星）1 張；戰鬥中敵人紅點與準星鎖定 1 張 | 高度計、威脅標記、鎖定判定 |
| 9 | **一段錄影**（30–60 秒）：從大廳按下開始，到出現第一個目標後再 20 秒 | 目標文字是否持續顯示或幾秒後淡出（實機風險第 3 點）、各過場時間 |
| 10 | 在 Windows 上執行 `gtao-agent bench --config agent.toml` 的 JSON 輸出 | 你電腦上的擷取與 OCR 延遲 |

另外請告訴我：遊戲語言、解析度與長寬比、HUD 安全區設定，以及你打算用鍵盤還是虛擬手把。
有了 1–8，我可以把它們做成 `origin: "recorded"` 的重播測試並重新校正版面；有了 9，可以確定 runner 對目標文字的假設是否成立。

## 參考資料

任務名稱、順序與起始方式來自以下公開攻略（未經實機驗證）：

* [GamesRadar：GTA Online Cluckin' Bell Farm Raid](https://www.gamesradar.com/gta-online-cluckin-bell-farm-raid/)
* [GTA BOOM：Cluckin' Bell Farm Raid walkthrough](https://www.gtaboom.com/cluckin-bell-farm-raid-walkthrough-5222)
* [Push Square：How to start the Cluckin' Bell Farm Raid](https://www.pushsquare.com/guides/gta-online-how-to-start-the-cluckin-bell-farm-raid)
* [GTABase：The Cluckin' Bell Farm Raid](https://gtabase.com/gta-online/jobs/contact-missions/the-cluckin-bell-farm-raid)
* [VideoGamer：How to start the Cluckin' Bell Farm Raid](https://www.videogamer.com/guides/gta-online-cluckin-bell-farm-raid-start/)
* [Sportskeeda：Cluckin' Bell Farm Raid heist guide](https://www.sportskeeda.com/gta/gta-online-cluckin-bell-farm-raid-heist-guide)
* [GTA Wiki：Slush Fund](https://gta.fandom.com/wiki/Slush_Fund)
* [GameSpot：How To Beat The Cluckin' Bell Farm Raid](https://www.gamespot.com/gallery/gta-online-how-to-beat-the-cluckin-bell-farm-raid/2900-5146/)
* [GameSpot：How To Play The Cluckin' Bell Raid Solo](https://www.gamespot.com/articles/how-to-play-the-cluckin-bell-raid-solo-in-gta-online/1100-6521722/)
