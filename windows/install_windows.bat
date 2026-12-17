@echo off
setlocal
cd /d "%~dp0"
title AT Launcher v0.1.0-alpha Installer for Windows

echo ==========================================================
echo   AT Launcher v0.1.0-alpha - Windows 10/11 Installer
echo ==========================================================

where python >nul 2>nul
if errorlevel 1 (
    where py >nul 2>nul
    if errorlevel 1 (
        echo [NOTE] Python 3.10+ was not found in PATH.
        where winget >nul 2>nul
        if not errorlevel 1 (
            echo Installing Python 3.12 automatically via winget...
            winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
        )
    )
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Creating virtual environment and installing dependencies...
    where python >nul 2>nul
    if not errorlevel 1 (
        python -m venv .venv
    ) else (
        py -3 -m venv .venv
    )
    if errorlevel 1 (
        echo [ERROR] Python 3.10+ not found. Download it from https://www.python.org/downloads/ and check "Add Python to PATH".
        pause
        exit /b 1
    )
    ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)

echo [2/2] Creating Start Menu / Desktop shortcuts and registering ror2mm:// links...
".venv\Scripts\python.exe" -c "from pathlib import Path; from atlauncher_win.core.doorstop_win import install_windows_integration; ok, msg = install_windows_integration(Path('.').resolve(), Path('assets/at_launcher.ico').resolve()); print(msg); raise SystemExit(0 if ok else 1)"
if errorlevel 1 (
    echo [ERROR] Could not complete Windows shortcut integration.
    pause
    exit /b 1
)

echo.
echo [DONE] AT Launcher v0.1.0-alpha is ready in your Start Menu and Desktop!
pause
