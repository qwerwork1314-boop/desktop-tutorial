@echo off
chcp 65001 >nul
cd /d "%~dp0\.."
if not exist ".venv\Scripts\python.exe" (
  echo 請先執行 scripts\install.ps1
  pause
  exit /b 1
)
start "" /b cmd /c "timeout /t 2 >nul & start http://127.0.0.1:8765"
.venv\Scripts\python.exe -m app
pause
