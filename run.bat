@echo off
cd /d "%~dp0"
if not exist .venv (
    python -m venv .venv
)
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt
python -m playwright install chromium 1>nul 2>nul
python monitor.py
pause
