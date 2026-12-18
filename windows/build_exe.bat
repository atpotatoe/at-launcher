@echo off
setlocal
cd /d "%~dp0"
title Build ATLauncher.exe (PyInstaller)

if not exist ".venv\Scripts\python.exe" (
    where python >nul 2>nul
    if not errorlevel 1 (
        python -m venv .venv
    ) else (
        py -3 -m venv .venv
    )
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)

echo [AT Launcher] Installing PyInstaller inside .venv...
".venv\Scripts\python.exe" -m pip install pyinstaller

echo [AT Launcher] Building dist\ATLauncher\ATLauncher.exe...
".venv\Scripts\pyinstaller.exe" --noconfirm --clean ATLauncher.spec
if errorlevel 1 (
    echo [ERROR] PyInstaller build failed.
    pause
    exit /b 1
)

copy /y "ATLauncher.exe.config" "dist\ATLauncher\ATLauncher.exe.config" >nul

echo.
echo [SUCCESS] Standalone executable built at: %~dp0dist\ATLauncher\ATLauncher.exe
pause
