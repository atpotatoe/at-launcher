@echo off
setlocal
cd /d "%~dp0"
title AT Launcher v0.1.1-alpha - Smart Windows Installer

echo ==============================================================
echo   AT Launcher v0.1.1-alpha - Windows 10/11 Smart Installer
echo ==============================================================
echo.

REM --------------------------------------------------------------
REM 1. Detect & Auto-Install Microsoft Edge WebView2 Runtime
REM --------------------------------------------------------------
echo [1/4] Checking Microsoft Edge WebView2 Runtime...
set "WV2_OK=0"
reg query "HKLM\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" /v pv >nul 2>nul && set "WV2_OK=1"
reg query "HKLM\SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" /v pv >nul 2>nul && set "WV2_OK=1"
reg query "HKCU\SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" /v pv >nul 2>nul && set "WV2_OK=1"

if "%WV2_OK%"=="1" (
    echo       OK - WebView2 Runtime detected.
) else (
    echo       WebView2 Runtime not found. Installing automatically from Microsoft...
    where winget >nul 2>nul
    if not errorlevel 1 (
        winget install -e --id Microsoft.EdgeWebView2Runtime --silent --accept-package-agreements --accept-source-agreements
    ) else (
        powershell -NoProfile -ExecutionPolicy Bypass -Command "$out = Join-Path $env:TEMP 'MicrosoftEdgeWebview2Setup.exe'; Invoke-WebRequest -Uri 'https://go.microsoft.com/fwlink/p/?LinkId=2124703' -OutFile $out -UseBasicParsing; Start-Process -FilePath $out -ArgumentList '/silent','/install' -Wait; Remove-Item $out -Force -ErrorAction SilentlyContinue"
    )
)

REM --------------------------------------------------------------
REM 2. Detect & Auto-Install Visual C++ 2015-2022 x64 Runtime
REM --------------------------------------------------------------
echo [2/4] Checking Microsoft Visual C++ 2015-2022 Runtime (x64)...
if exist "%SystemRoot%\System32\vcruntime140_1.dll" (
    echo       OK - Visual C++ x64 Runtime detected.
) else (
    echo       Visual C++ x64 Runtime not found. Installing via winget if available...
    where winget >nul 2>nul
    if not errorlevel 1 (
        winget install -e --id Microsoft.VCRedist.2015+.x64 --silent --accept-package-agreements --accept-source-agreements
    )
)

REM --------------------------------------------------------------
REM 3. Detect & Auto-Install Python 3.10+ (for source/script mode)
REM --------------------------------------------------------------
echo [3/4] Checking Python 3.10+ runtime...
where python >nul 2>nul
if errorlevel 1 (
    where py >nul 2>nul
    if errorlevel 1 (
        echo       Python 3.10+ not found in PATH.
        where winget >nul 2>nul
        if not errorlevel 1 (
            echo       Installing Python 3.12 automatically via winget...
            winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
            set "PATH=%LOCALAPPDATA%\Programs\Python\Python312;%LOCALAPPDATA%\Programs\Python\Python312\Scripts;%PATH%"
        )
    )
)

if not exist ".venv\Scripts\python.exe" (
    echo       Creating local virtual environment and installing dependencies...
    where python >nul 2>nul
    if not errorlevel 1 (
        python -m venv .venv
    ) else (
        py -3 -m venv .venv
    )
    if errorlevel 1 (
        echo [ERROR] Python 3.10+ could not be initialized. Download it from https://www.python.org/downloads/ and check "Add Python to PATH".
        pause
        exit /b 1
    )
    ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
) else (
    echo       OK - Local virtual environment ready.
)

REM --------------------------------------------------------------
REM 4. Register Start Menu / Desktop Shortcuts & ror2mm:// Links
REM --------------------------------------------------------------
echo [4/4] Registering Start Menu / Desktop shortcuts and ror2mm:// protocol...
".venv\Scripts\python.exe" -c "from pathlib import Path; from atlauncher_win.core.doorstop_win import install_windows_integration; ok, msg = install_windows_integration(Path('.').resolve(), Path('assets/at_launcher.ico').resolve()); print(msg); raise SystemExit(0 if ok else 1)"
if errorlevel 1 (
    echo [ERROR] Could not complete Windows shortcut integration.
    pause
    exit /b 1
)

echo.
echo [DONE] AT Launcher v0.1.1-alpha is installed in your Start Menu and Desktop!
pause
