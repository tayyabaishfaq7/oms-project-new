@echo off
title OMS - Organization Management System
cd /d "%~dp0"

if not exist .venv (
    echo [1/3] Virtual environment ban raha hai...
    python -m venv .venv
)
call .venv\Scripts\activate.bat

echo [2/3] Packages install ho rahe hain...
pip install -q -r requirements.txt

echo [3/3] Server start ho raha hai: http://localhost:8000
start "" http://localhost:8000
uvicorn app.main:app --host 127.0.0.1 --port 8000
pause
