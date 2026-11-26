@echo off
rem One-time setup on Windows: creates .env and installs Python and frontend dependencies.
setlocal
cd /d "%~dp0"
where uv >nul 2>nul
if errorlevel 1 (
  echo uv is not installed. Install it first, then run this file again:
  echo   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 ^| iex"
  exit /b 1
)
where npm >nul 2>nul
if errorlevel 1 (
  echo Node.js is not installed. Install Node 20 or newer from https://nodejs.org/ and run this file again.
  exit /b 1
)
uv run --no-project python scripts\dev.py install
if errorlevel 1 exit /b 1
echo.
echo Setup complete. Start the app with start.bat
