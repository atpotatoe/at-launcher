# AT Launcher — Windows Edition (`v0.1.2-alpha`)

Native Windows 10 / 11 (64-bit) edition of **AT Launcher**, sharing the same dark cover-art library interface, 6 built-in languages, Thunderstore catalog browser, and `r2modman` (`.r2z`) profile compatibility as the Linux edition.

---

## Features on Windows

1. **Standard Windows Setup Wizard (`ATLauncher-Setup-v0.1.2-alpha-Windows-x64.exe`)**
   - Built with Inno Setup 6 + PyInstaller (Python 3.12 embedded).
   - **Automatic Prerequisite Detection & Installation:** During installation (and on app startup), automatically checks for **Microsoft Edge WebView2 Evergreen Runtime**, **Visual C++ 2015–2022 x64 Runtime**, and **.NET Framework 4.7.2+**, downloading and installing any missing official Microsoft runtime automatically.
   - Supports per-user installation (no Administrator password required) or system-wide installation, registers in **Windows Settings → Installed Apps** with a clean 1-click Uninstaller, creates Start Menu / Desktop shortcuts, and registers `ror2mm://`.
2. **Native Desktop Window (`pywebview` / WebView2)**
   - Uses Microsoft Edge WebView2 for a lightweight native desktop window with Windows 11 dark titlebar integration (plus automatic frameless Edge/Chrome `--app` fallback if WebView2 or `.NET` is unavailable).
   - Ships with `ATLauncher.exe.config` (`loadFromRemoteSources`) and automatic NTFS `Zone.Identifier` unblocking so portable `.zip` downloads work out of the box.
3. **Automatic Steam Library Detection across Drives (`C:\`, `D:\`, `E:\`...)**
   - Reads `HKCU\Software\Valve\Steam` and `HKLM\Software\WOW6432Node\Valve\Steam` plus `libraryfolders.vdf` and `appmanifest_*.acf` to populate your installed games, playtime, and cached `3:4` covers / `16:9` hero banners automatically.
4. **Standalone & Portable Local Executables (`+ Add game`)**
   - Point AT Launcher to any standalone, DRM-free, or portable `.exe` or game folder. It runs the `.exe` directly without invoking the Steam client while keeping full BepInEx / Doorstop mod support and automatic cover artwork.
5. **1-Click Native Doorstop (`winhttp.dll` + `doorstop_config.ini`)**
   - Deploys Doorstop v3/v4 automatically using native Windows paths (`%APPDATA%\ATLauncher\profiles\<game>\<profile>`) and restores the game folder to 100% vanilla in one click whenever you launch Vanilla or run **Clean folder**.

---

## Quick Start

### Option A — Windows Setup Wizard `.exe` (Recommended)
1. Download **`ATLauncher-Setup-v0.1.2-alpha-Windows-x64.exe`** from [GitHub Releases](https://github.com/atpotatoe/at-launcher/releases/latest).
2. Double-click the `.exe` and follow the wizard. Any missing runtime (such as WebView2) is detected and installed automatically.

### Option B — Standalone Portable `.zip` (No Installation Needed)
1. Download **`ATLauncher-v0.1.2-alpha-Windows-Portable-x64.zip`** from [GitHub Releases](https://github.com/atpotatoe/at-launcher/releases/latest).
2. Extract the folder anywhere and double-click **`ATLauncher.exe`**.

### Option C — Smart Source Script Installer (`install_windows.bat`)
1. Double-click **`install_windows.bat`** inside `windows\`. It automatically checks and installs WebView2, VC++ x64, and Python 3.12 (via `winget` / official Microsoft bootstrapper), sets up `.venv`, and creates your Start Menu and Desktop shortcuts.

---

## Building `ATLauncher.exe` & `ATLauncher-Setup.exe` Locally

1. Run **`build_exe.bat`** inside `windows\` to build `dist\ATLauncher\ATLauncher.exe` (alongside `ATLauncher.exe.config`) with PyInstaller.
2. Open **`ATLauncher-Setup.iss`** in [Inno Setup 6](https://jrsoftware.org/isinfo.php) (or run `ISCC.exe ATLauncher-Setup.iss`) to compile `..\installers\ATLauncher-Setup-v0.1.2-alpha-Windows-x64.exe`.
