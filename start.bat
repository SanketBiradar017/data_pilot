@echo off
rem Starts the API (http://127.0.0.1:8000) and the web UI (http://localhost:5173) together. Press Ctrl+C to stop both.
setlocal
cd /d "%~dp0"
where uv >nul 2>nul
if errorlevel 1 (
  echo uv is not installed. Run setup.bat first.
  exit /b 1
)
uv run --no-project python scripts\dev.py dev
