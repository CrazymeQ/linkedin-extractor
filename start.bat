@echo off
cd /d "%~dp0"
where python >nul 2>nul || ( echo Python is not installed. Opening the download page... & start https://www.python.org/downloads/ & echo Tick "Add Python to PATH" during install, then double-click this file again. & pause & exit /b )
if not exist .venv ( echo First-time setup, 1-2 minutes... & python -m venv .venv & .venv\Scripts\pip install -q -r requirements.txt )
.venv\Scripts\python app.py
pause
