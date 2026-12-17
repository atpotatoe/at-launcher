@echo off
setlocal
title Uninstall AT Launcher from Windows

echo Removing AT Launcher shortcuts and ror2mm:// protocol handler...
del /f /q "%APPDATA%\Microsoft\Windows\Start Menu\Programs\AT Launcher.lnk" >nul 2>nul
del /f /q "%USERPROFILE%\Desktop\AT Launcher.lnk" >nul 2>nul
reg delete "HKCU\Software\Classes\ror2mm" /f >nul 2>nul

echo [DONE] Shortcuts removed (your mod profiles in %%APPDATA%%\ATLauncher were kept intact).
pause
