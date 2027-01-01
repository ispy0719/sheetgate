@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "data" mkdir "data"
python -m pip install -r requirements.txt >nul 2>&1
if "%PORT%"=="" set PORT=8000
start "" "http://127.0.0.1:%PORT%"
python app.py
pause
