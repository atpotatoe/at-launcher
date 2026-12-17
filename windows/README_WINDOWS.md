# AT Launcher — Windows Edition (`v0.1.0-alpha`)

Native Windows 10 / 11 (64-bit) edition of **AT Launcher**, sharing the same dark cover-art library interface, 6 built-in languages, Thunderstore catalog browser, and `r2modman` (`.r2z`) profile compatibility as the Linux edition.

---

## Features on Windows

1. **Native Desktop Window (`pywebview` / WebView2)**
   - Uses Microsoft Edge WebView2 built into Windows 10 and Windows 11 for a lightweight native desktop window (with automatic default-browser fallback if WebView2 is unavailable).
2. **Automatic Steam Library Detection across Drives (`C:\`, `D:\`, `E:\`...)**
   - Reads `HKCU\Software\Valve\Steam` and `HKLM\Software\WOW6432Node\Valve\Steam` plus `libraryfolders.vdf` and `appmanifest_*.acf` to populate your installed games, playtime, and cached `3:4` covers / `16:9` hero banners automatically.
3. **Standalone & Portable Local Executables (`+ Add game`)**
   - Point AT Launcher to any standalone, DRM-free, or portable `.exe` or game folder. It runs the `.exe` directly without invoking the Steam client while keeping full BepInEx / Doorstop mod support and automatic cover artwork.
4. **1-Click Native Doorstop (`winhttp.dll` + `doorstop_config.ini`)**
   - Deploys Doorstop v3/v4 automatically using native Windows paths (`%APPDATA%\ATLauncher\profiles\<game>\<profile>`) and restores the game folder to 100% vanilla in one click whenever you launch Vanilla or run **Clean folder**.
5. **Windows Integration (No Administrator Rights Required)**
   - Creates Start Menu and Desktop shortcuts (`AT Launcher.lnk`) with `assets/at_launcher.ico` and registers `HKCU\Software\Classes\ror2mm` so **"Install with Mod Manager"** links on `thunderstore.io` open directly in AT Launcher.

---

## Quick Start

### Option A — Standalone Portable `.exe` (No Python Needed)
1. Download `ATLauncher-v0.1.0-alpha-Windows-Portable-x64.zip` from [GitHub Releases](https://github.com/atpotatoe/at-launcher/releases/latest).
2. Extract the folder anywhere and double-click **`ATLauncher.exe`**.

### Option B — Script Installer (From Source or Release `.zip`)
1. Make sure [Python 3.10+](https://www.python.org/downloads/) is installed (`install_windows.bat` can also install Python 3.12 via `winget`).
2. Double-click **`install_windows.bat`**.
3. Launch **AT Launcher** from your Start Menu or Desktop.

---

## Building `ATLauncher.exe` & Inno Setup Installer Locally

1. Run **`build_exe.bat`** inside `windows\` to build `dist\ATLauncher\ATLauncher.exe` with PyInstaller.
2. *(Optional)* Open **`ATLauncher-Setup.iss`** in [Inno Setup 6](https://jrsoftware.org/isinfo.php) and click **Compile** to produce `ATLauncher-Setup-v0.1.0-alpha-Windows-x64.exe`.
