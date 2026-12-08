# Omni：iPhone 17 Pro 真機首測

這份是改進後的原始碼，基於原分支 commit `7fffaa3`，不含已簽名的 IPA。
原先綠燈的 GitHub Actions 版本不包含本次新增功能。

## 先產生新版 IPA

將這份程式碼放進自己的 GitHub 分支（保留隱藏資料夾 `.github`），
開啟 **Actions → iOS CI → Run workflow** 並選取該分支。成功後下載
**Omni-ipa** 並解壓。若有 Mac，也可在當地用 XcodeGen 產生 Xcode 專案並以
**Release** 組態建置。標準版不要求 HomeKit 或受限制的右側按鈕權限。
如果需要原生 HomeKit，使用另打包的 **Omni-HomeKit-ipa** 與支援該權限的簽署設定。

## 不填 API 金鑰，先測硬體入口

1. 以 Sideloadly 對新版標準 `Omni.ipa` 簽名並裝到 iPhone。依 iOS 提示開啟開發者模式、信任開發者。
2. 開啟 Omni，在首頁點「動作按鈕」並試用「預覽 Omni」。看靈動島是否出現 Omni。
3. 到 iOS「設定 → 動作按鈕 → 捷徑」，選「預覽 Omni」。長按 iPhone 左側的動作按鈕再試一次。預覽不錄音、不呼叫模型。
4. 預覽成功後才改選「啟動 Omni」，設定模型和語音權限。右側電源按鈕不受標準版支援。

如果 App 能開，但預覽沒有顯示，先檢查 Omni 的「即時動態」設定，
再用 App 內的預覽和動作按鈕分別驗證。兩項都要在真機確認。

## MiniMax：文字和通用語音

1. 開啟 Omni → 設定 → 模型與供應商 → 新增供應商 → MiniMax。
2. 依 [MiniMax 官方說明](https://platform.minimax.io/docs/guides/quickstart-preparation) 取得適用金鑰，在 Omni 內貼上。金鑰只存在 iPhone 的鑰匙圈，勿貼到聊天、GitHub 或螢幕截圖。
3. 預設填入 `MiniMax-M3.1-Flash`。其他模型可以從選單選取或手動輸入。先用「測試連線」確認金鑰與模型，再儲存。這一步會發出一次短模型請求，可能計入 MiniMax 用量。
4. 在模型分配中將文字及／或語音設為該 MiniMax 設定檔；語音使用「通用」，不是「即時」。MiniMax 負責生成回覆，語音輸入與朗讀沿用 Omni 的系統語音設定。

## 版面回歸測試

- 首頁：「點按開始說話」圓球內的圖示應留在按鈕內，不能蓋住「文字」或「動作按鈕」。
- 靈動島：先執行「預覽 Omni」，再測真實語音。確認切換聆聽、思考和說話時，狀態文字清楚，不被圖示或聲波蓋住；按「停止」應可正常結束。
- 請至少測一次展開和縮小兩種尺寸，以及首選較大的系統文字尺寸。
