@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found on PATH.
  echo Install Python 3.10 or newer from python.org and select "Add Python to PATH".
  pause
  exit /b 1
)

echo Starting RenovateWise at http://127.0.0.1:8000
echo Your browser will open after the local server starts.
echo Keep this window open while using the planner. Press Ctrl+C to stop it.
python server.py
if errorlevel 1 (
  echo.
  echo RenovateWise stopped because the server could not start. Check the message above.
  pause
)
endlocal
