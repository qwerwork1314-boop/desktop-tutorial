# VALORANT VOD Coach（無畏契約錄像教練）

Windows 本機工具。分析**你自己**已經錄好的第一視角錄像，指出打得不好的地方、對應的畫面證據，以及下次該怎麼做。
每條建議都附**原片時間**，點一下就跳回原片對應位置。

- 只分析已錄好的影片：不讀遊戲記憶體、不控制遊戲、不做即時提示。
- 本機服務只綁 `127.0.0.1`；金鑰只留在本機後端。
- 預設移除音軌、只送你選的片段，絕不上傳整場；送出前會先列出要送什麼、用哪個模型、估計用量。

## 驗證狀態（請先看）

| 項目 | 狀態 |
|---|---|
| Mock 完整流程：匯入 → 框選 → 本機切片／掃描 → 確認 → 分析 → 點卡片跳播 → 匯出 | ✅ 已驗證（pytest 47 項 + 瀏覽器端到端腳本，Linux 上執行） |
| 原片時間偏移、去音軌、錯誤 JSON、逾時、取消、重試上限、金鑰不外洩、只綁本機 | ✅ 已驗證（自動化測試） |
| Gemini／MiniMax 的**請求格式與回應解析** | ⚠️ 只用「假的 HTTP 回應」測過，格式依 2026-12-04 的官方文件撰寫 |
| Gemini／MiniMax **真實 API 呼叫** | ❌ **尚未驗證**（沒有真實金鑰） |
| 真實 VALORANT 錄像的掃描效果 | ❌ **尚未驗證**（測試用的是合成影片） |
| Windows 上的安裝／啟動腳本 | ❌ **尚未在 Windows 實機跑過**（在 Linux 開發與測試） |

Mock 的所有輸出都標有「【Mock】」，是本機規則產生的示範內容，**不是 AI 判斷**。

## 安裝（Windows）

需要：Windows 10/11、Python 3.12、FFmpeg。

```powershell
# 1) 安裝 Python 3.12 與 FFmpeg（已安裝可略過；裝完請重開 PowerShell）
winget install -e --id Python.Python.3.12
winget install -e --id Gyan.FFmpeg

# 2) 在專案資料夾安裝相依套件（會建立 .venv 並複製 .env.example 成 .env）
cd valorant-vod-coach
powershell -ExecutionPolicy Bypass -File scripts\install.ps1

# 3) 啟動（會自動開瀏覽器到 http://127.0.0.1:8765）
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
#   或雙擊 scripts\start.bat
#   或手動：.venv\Scripts\python.exe -m app
```

手動安裝（不用腳本）：

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
.venv\Scripts\python.exe -m app
```

## 金鑰設定

沒有金鑰也能用 **Mock** 跑完整流程。要用真實模型時，二選一：

**A. `.env`（簡單）**：在 `.env` 填 `GEMINI_API_KEY=`、`MINIMAX_API_KEY=`。`.env` 已列在 `.gitignore`。

**B. Windows 認證管理員（建議）**：

```powershell
.venv\Scripts\python.exe scripts\set_key.py gemini     # 輸入時不顯示
.venv\Scripts\python.exe scripts\set_key.py minimax
.venv\Scripts\python.exe scripts\set_key.py gemini --delete
```

讀取順序：環境變數（含 `.env`）→ 系統憑證庫。前端只會看到「已設定／未設定」，看不到金鑰本身。

- Gemini：Google AI Studio 的 API Key，以 `x-goog-api-key` 標頭送出（不放在網址）。
- MiniMax：平台「API Keys」的 pay-as-you-go 金鑰（或 M Plan 的 Subscription Key），以 `Authorization: Bearer` 送出。

## 使用流程

1. **匯入**：貼本機 MP4 路徑（不複製檔案），或選擇檔案（會複製到 `data/`）。可選填地圖、角色、攻守方、段位。
   短片（≤ 45 秒）可勾選「直接整段分析」，略過框選。
2. **框選回合**：播放到回合開始按 `I`、結束按 `O`，再按「加入片段」。建議 2–4 個回合，單段 ≤ 45 秒、總長 ≤ 120 秒（可在 `.env` 調整）。
3. **本機切片與掃描**（完全不連網）：
   - FFmpeg 精準切片，**移除音軌**，縮到 720p，保留原片時間偏移。
   - 1 fps 低頻掃描，找畫面中央變化／閃光明顯的時段（疑似交火）。
   - 對每個候選時段前 3 秒、後 2 秒以 4 fps 密集取格，並在峰值影格裁出放大的**準星區**與**左上角小地圖**。
4. **分析前確認**：選供應商、模型、模式後按「檢視送出內容」，會列出：
   將送出的每個片段（原片時間、長度、大小、音軌已移除）、模型、分析模式、預估 tokens 與費用（價格未知會明說）、逾時與重試上限。
   按「確認送出並分析」才會送出；片段變動後舊的確認自動失效。分析中可隨時「取消」。
5. **結果**：時間軸紅點＝建議卡；點卡片跳到**原片**對應時間並播放，點證據縮圖跳到該影格的原片時間。
   每張卡分開寫「畫面看到」與「可能原因」，列出「無法判斷」的面向，並可標記「正確／錯誤」。
   最多 3 個優先問題、一個 5–10 分鐘練習與下一場自查標準。**不提供總分**。
6. **匯出**：Markdown 或 JSON（時間都是原片時間，另附片段內相對秒數）。

### 分析模式

| 模式 | 送出內容 | 說明 |
|---|---|---|
| 影片模式 | 每個片段一段去音軌 MP4 | 模型自己取樣影格（Gemini 預設送 2 fps、只取 frames 層；MiniMax `fps=2`） |
| 影格模式 | 帶時間戳的 JPEG（密集影格＋準星／小地圖裁切＋每 3 秒情境影格，上限 48 張） | 每張圖前有「影格 ID｜片段｜相對秒數｜類型」；每條發現**必須**引用實際影格 ID |

本工具**不會自動切換**供應商或模式；模型不支援某模式時會在確認畫面顯示錯誤。

## 教練規則與驗證

模型必須回傳結構化 JSON（Gemini 用官方 `response_format` schema；MiniMax 的 M 系列官方只對 `MiniMax-Text-01` 提供 schema，因此把 schema 放在提示詞、在本機驗證）。後端驗證後才顯示：

- 時間超出片段範圍、片段編號不存在 → 不採用
- 沒有可見證據（`observation` 空白、影格模式沒有可對應的影格）→ 不採用
- 引用不存在或時間差太遠的影格 → 移除該引用並警告
- 與前面重複的發現 → 不採用
- 原因涉及錄像無法確認的事（按鍵、停槍、隊友意圖、敵人位置）卻給「高」信心 → 降為「中」並警告
- 優先問題 > 3 個 → 截斷；沒對應到有效發現 → 略過；沒有優先問題 → 不給練習；練習時間不在 5–10 分鐘 → 調整並警告
- 模型擅自給總分 → 忽略並警告
- JSON 壞掉 → 分析標為失敗，不顯示任何建議

未通過驗證的內容收在「未通過驗證的發現」，不會當成有效建議。

## 比較兩家模型

1. 同一個專案（同一組片段）分別用 Gemini、MiniMax 各跑一次（模式最好相同）。
2. 在「5. 比較模型」用播放器在你認為的關鍵時刻（例如實際交火開始）按「在目前時間加入標註」。
3. 在建議卡上把錯的判斷標為「錯誤」。
4. 按「更新比較表」：每次分析的耗時、嘗試次數、輸入／輸出 tokens、費用、有效／未通過驗證數、被標為錯誤的數量、
   對到的標註數、**平均時間誤差**（標註到最近發現時間範圍的距離，≤ 5 秒才算對到）、沒有對應標註的發現數。

## 官方文件查核紀錄（2026-12-04）

**Gemini**（ai.google.dev 文件，現由 aistudio.google.com/docs 提供）
- 端點 `POST https://generativelanguage.googleapis.com/v1beta/interactions`，標頭 `x-goog-api-key`；本工具另送 `Api-Revision: 2026-05-20`（文件範例所用）與 `store: false`。
- 影片：`{"type":"video","data":<base64>,"mime_type":"video/mp4","processing":{"type":"static","fps":2,"content_layers":["frames"]}}`；內嵌請求總大小須 < 20 MB（更大要用 Files API，本 MVP 未實作）。
- 圖片：`{"type":"image","data":<base64>,"mime_type":"image/jpeg"}`。
- 結構化輸出：`response_format: {"type":"text","mime_type":"application/json","schema":{...}}`。
- 計量：靜態模式每個取樣影格 258 tokens（低解析 66）；圖片每 768×768 分塊 258 tokens。
- 預設模型 `gemini-4-hydrogen`：付費層輸入 US$1.50／輸出 US$7.50 每百萬 tokens（輸出含思考 tokens；有免費層）。

**MiniMax**（platform.minimax.io/docs）
- OpenAI 相容端點 `POST https://api.minimax.io/v1/chat/completions`，`Authorization: Bearer <API key>`。
- 支援圖片＋影片輸入的模型：`MiniMax-M4`、`MiniMax-M3.1-Flash`、`MiniMax-M3`。
- 影片：`{"type":"video_url","video_url":{"url":...,"detail":"default","fps":2}}`，URL 或 base64 單支 ≤ 50 MB，請求 ≤ 128 MB，`fps` 0.2–5。
- M4／M3.1-Flash 一定會思考（`reasoning_effort` low…max），`temperature` 固定。
- 價格：`MiniMax-M3.1-Flash` 輸入 US$0.15／輸出 US$0.60；`MiniMax-M4` US$0.80／US$3.10（每百萬 tokens）。
- **文件未明寫**：影片 base64 的 data URL 寫法、每個影片影格的 token 數。本工具送 `data:video/mp4;base64,...`，
  影片 token 為粗估（確認畫面會標「粗估」）。中國大陸站網址未查核，請自行確認後改 `MINIMAX_BASE_URL`。

模型名稱或價格改了，改 `.env` 的 `GEMINI_MODEL`／`MINIMAX_MODEL` 即可；不在已知清單的模型會顯示「價格未知」。

## 隱私與安全

- 服務只綁 `127.0.0.1`（`VOD_HOST` 設成其他值會拒絕啟動），並拒絕非本機 Host 標頭（防 DNS rebinding）。
- 金鑰不進前端、不進 API 回應、不寫檔；所有日誌與錯誤訊息經過遮蔽（即使上游把金鑰回顯在錯誤裡）。
- 送出前必須確認；只送選定片段；音軌移除；單次長度、大小、重試次數、逾時皆有上限。
- `data/`（切片、影格、分析結果）、`.env`、`.venv/` 都在 `.gitignore`。
- 原始錄像用路徑匯入時不會被複製；API 不回傳完整本機路徑。

## 開發與測試

```bash
.venv/bin/python -m pytest -q                       # Windows: .venv\Scripts\python.exe -m pytest -q
python scripts/make_test_video.py sample.mp4 90     # 產生合成測試影片（20s／47s／70s 有「交火」）
node scripts/e2e_smoke.js sample.mp4 http://127.0.0.1:8765 .   # 瀏覽器端到端（需 Playwright）
```

Mock 情境（確認畫面可選，或 `.env` 的 `MOCK_SCENARIO`）：`normal`、`invalid`（超出範圍／無證據／重複／總分）、`bad_json`、`slow`（測逾時與取消）、`flaky`（第一次 503 後重試成功）、`empty`。

```
app/
  __main__.py      啟動（強制 127.0.0.1）
  main.py          FastAPI 路由
  media.py         FFmpeg 切片、去音軌、低頻掃描、密集取格、準星／小地圖裁切
  analysis.py      分析計畫（送出內容＋用量估算）、確認權杖、執行／取消／逾時／重試
  validate.py      模型輸出驗證
  prompts.py       繁中教練規則與 JSON schema
  providers/       mock.py、gemini.py、minimax.py（各自的請求格式）
  report.py        Markdown／JSON 匯出、模型比較
  secrets_store.py 金鑰讀取（環境變數／系統憑證庫）與遮蔽
static/            前端（原生 JS）
tests/             pytest
scripts/           Windows 安裝／啟動、金鑰設定、測試影片、E2E
```

## 已知限制與下一步

- 掃描是簡單的畫面變化／中央閃光啟發式，沒有針對真實 VALORANT HUD 調校；小地圖裁切假設預設的左上角位置。
- 超過 Gemini 內嵌 20 MB 的片段需改用 Files API（未實作），目前會在確認畫面擋下並建議縮短或改影格模式。
- 尚未做整場自動切回合與多場趨勢（依需求刻意延後）。
