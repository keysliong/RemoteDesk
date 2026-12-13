@echo off
setlocal
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Python 3.10+ is required. Install from https://python.org
  pause
  exit /b 1
)
python -m pip install -q -r requirements.txt

where tailscale >nul 2>nul
if errorlevel 1 (
  if not exist "C:\Program Files\Tailscale\tailscale.exe" (
    echo.
    echo Tailscale is not installed.
    echo 1^) Install it:  winget install -e --id Tailscale.Tailscale
    echo 2^) Sign in:        tailscale up
    echo 3^) Run this file again.
    echo.
    pause
    exit /b 1
  )
)

echo Starting RemoteDesk on the Tailscale network...
python run.py --tailscale %*
pause
