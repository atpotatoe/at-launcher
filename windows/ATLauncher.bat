@echo off
setlocal
cd /d "%~dp0"
title AT Launcher

where python >nul 2>nul
if errorlevel 1 (
    where py >nul 2>nul
    if errorlevel 1 (
        echo [ERROR] Python 3.10+ is not installed or not in your PATH.
        echo Download it from https://www.python.org/downloads/ and check "Add Python to PATH".
        pause
        exit /b 1
    )
    set "PY_CMD=py -3"
) else (
    set "PY_CMD=python"
)

if not exist ".venv\Scripts\python.exe" (
    echo [AT Launcher] Creating local virtual environment for first launch...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv virtual environment.
        pause
        exit /b 1
    )
    echo [AT Launcher] Installing Windows dependencies...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)

if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "%~dp0run_atlauncher.py" %*
) else (
    ".venv\Scripts\python.exe" "%~dp0run_atlauncher.py" %*
)
