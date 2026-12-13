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
python run.py %*
pause
