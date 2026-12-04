# VALORANT VOD Coach - Windows install
# Usage (PowerShell, in the project folder):  powershell -ExecutionPolicy Bypass -File scripts\install.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

Write-Host "== 檢查 Python 3.12 =="
$py = $null
try { & py -3.12 -V | Out-Null; $py = @("py", "-3.12") } catch {}
if (-not $py) {
    Write-Host "找不到 Python 3.12。請先安裝：winget install -e --id Python.Python.3.12" -ForegroundColor Yellow
    exit 1
}

Write-Host "== 檢查 FFmpeg =="
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue) -or -not (Get-Command ffprobe -ErrorAction SilentlyContinue)) {
    Write-Host "找不到 ffmpeg/ffprobe。請安裝：winget install -e --id Gyan.FFmpeg ，重新開啟 PowerShell 後再執行。" -ForegroundColor Yellow
    Write-Host "（或在 .env 設定 FFMPEG_BIN / FFPROBE_BIN 的完整路徑）"
}

Write-Host "== 建立虛擬環境 .venv =="
if (-not (Test-Path ".venv")) { & $py[0] $py[1] -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt

if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env"; Write-Host "已建立 .env（金鑰欄位是空的，可先用 Mock）" }
Write-Host "安裝完成。啟動：scripts\start.ps1 或雙擊 scripts\start.bat" -ForegroundColor Green
