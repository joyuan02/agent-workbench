@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not exist ".venv\Scripts\python.exe" (
  echo Python environment not found. Run: py -3.12 scripts/manage.py setup
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -X utf8 scripts\manage.py start
if errorlevel 1 (
  echo Startup failed. See .runtime\api.log and .runtime\worker.log.
  pause
  exit /b 1
)
start "" "http://127.0.0.1:8000"
