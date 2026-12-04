# VALORANT VOD Coach - start the local server (127.0.0.1 only) and open the browser
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path ".venv\Scripts\python.exe")) { Write-Host "請先執行 scripts\install.ps1" -ForegroundColor Yellow; exit 1 }
$port = 8765
if (Test-Path ".env") {
    $line = Select-String -Path ".env" -Pattern "^\s*VOD_PORT\s*=\s*(\d+)" | Select-Object -First 1
    if ($line) { $port = $line.Matches[0].Groups[1].Value }
}
Start-Job -ScriptBlock { param($p) Start-Sleep 2; Start-Process "http://127.0.0.1:$p" } -ArgumentList $port | Out-Null
& .\.venv\Scripts\python.exe -m app
