<div align="center">

<img src="assets/github-hero.svg" alt="AT Launcher v0.1.0-alpha" width="100%" />

<br />

What is **AT Launcher**? It's a fast, open-source mod manager and desktop game launcher for **Linux** and **Windows** — built for **Thunderstore**, **BepInEx**, and **r2modman (`.r2z`)** profiles, with automatic cover artwork and zero telemetry.  
Still in alpha, so expect a few rough edges and feel free to report any bugs!

<br />

[![Release](https://img.shields.io/badge/release-v0.1.0--alpha-965fd4?style=flat-square&labelColor=1c1b1b)](https://github.com/atpotatoe/at-launcher/releases/latest)
[![Platform](https://img.shields.io/badge/platform-Linux%20%7C%20Windows%2010%2F11-22c55e?style=flat-square&labelColor=1c1b1b)](#how-to-install)
[![Profiles](https://img.shields.io/badge/profiles-r2modman%20(.r2z)-dbb8ff?style=flat-square&labelColor=1c1b1b)](#some-preview)
[![Languages](https://img.shields.io/badge/languages-EN%20%7C%20ES%20%7C%20PT%20%7C%20FR%20%7C%20DE%20%7C%20JA-38bdf8?style=flat-square&labelColor=1c1b1b)](#highlights)
[![License](https://img.shields.io/badge/license-MIT-adabaa?style=flat-square&labelColor=1c1b1b)](LICENSE)

</div>

---

> [!WARNING]
> **AT Launcher is currently in alpha (`v0.1.0-alpha`).** Core modding, profile sharing, and Proton / Doorstop injection are ready for daily use, and opening an issue when something breaks helps a lot.

> [!TIP]
> Only download AT Launcher from the official [Releases](https://github.com/atpotatoe/at-launcher/releases) page of this repository. Avoid random third-party mirrors, and check `SHA256SUMS.txt` attached to each release if you want to verify file integrity.

---

## How to install

### Method 1 — Prebuilt Release Packages (Recommended)

1. Open the [latest release](https://github.com/atpotatoe/at-launcher/releases/latest) page.
2. Download the installer that matches your operating system:

| Build | Use it when |
| :--- | :--- |
| **`at-launcher_0.1.0-alpha_all.deb`** | You run **Ubuntu, Debian, Linux Mint, Pop!_OS, or Zorin**. Installs native GTK window deps and desktop shortcuts automatically. |
| **`ATLauncher-v0.1.0-alpha-Linux.tar.gz`** | You run **Fedora, Arch, CachyOS, EndeavourOS, openSUSE, or SteamOS**. User-local install (`~/.local`), no root needed. |
| **`ATLauncher-v0.1.0-alpha-Windows-Portable-x64.zip`** | You run **Windows 10 or 11 (64-bit)** and want a standalone `ATLauncher.exe` that runs out of the box without installing Python. |
| **`ATLauncher-v0.1.0-alpha-Windows-Installer.zip`** | You run **Windows 10 or 11** with Python and want lightweight Start Menu / Desktop shortcuts plus `ror2mm://` 1-click browser links. |

3. Run the installer for your platform:
   - **Debian / Ubuntu (`.deb`)**
     ```bash
     sudo apt install ./at-launcher_0.1.0-alpha_all.deb
     ```
   - **Universal Linux (`.tar.gz`)**
     ```bash
     tar -xzf ATLauncher-v0.1.0-alpha-Linux.tar.gz
     cd ATLauncher-v0.1.0-alpha-Linux
     ./install_linux.sh
     ```
   - **Windows 10 / 11 (`.zip`)**
     - *Portable `.exe`*: Extract `ATLauncher-v0.1.0-alpha-Windows-Portable-x64.zip` anywhere and launch `ATLauncher.exe`.
     - *Script installer*: Extract `ATLauncher-v0.1.0-alpha-Windows-Installer.zip` and double-click `install_windows.bat`.
4. Open **AT Launcher**. Your installed Steam library is detected automatically, and you can add any standalone or portable local executable using **+ Add game**.

Updating works the same way: install the new package over the old one and all of your mod profiles, `.cfg` settings, and custom covers stay untouched.

> [!NOTE]
> AT Launcher requires no account and works offline once your mods are installed. On Linux, Native Steam, Snap Steam, and Flatpak Steam libraries are all supported automatically.

---

### Method 2 — Run from Source

- **Linux** (Python 3.10+, GTK3 + WebKit2GTK 4.1 recommended; falls back to `--browser` if WebKitGTK is absent):
  ```bash
  git clone https://github.com/atpotatoe/at-launcher.git
  cd at-launcher
  ./install_linux.sh
  ```

- **Windows 10 / 11** (PowerShell or CMD, Python 3.10+):
  ```powershell
  git clone https://github.com/atpotatoe/at-launcher.git
  cd at-launcher\windows
  .\install_windows.bat
  ```

---

## Some Preview

<div align="center">
  <img src="assets/github-preview.svg" alt="AT Launcher Quick Look" width="100%" />
</div>

### Highlights

- **Gallery-first library (`3:4` covers & `16:9` hero banners)** — Reads artwork directly from your local Steam `librarycache` (including SHA-1 hashed folders), game directories, or custom PNG/JPG/WebP images.
- **Steam + Standalone Local Executables** — Launch installed Steam titles in hybrid mode or add any standalone, DRM-free, or portable `.exe` / Linux binary (`+ Add game`) with its own isolated Proton prefix on Linux or direct Doorstop setup on Windows.
- **Full Thunderstore & local mod workflow** — Browse and install Thunderstore packages with automatic dependency resolution, import local `.zip` or `.dll` mods, and switch between isolated profiles (`Default`, `Co-op`, `Vanilla+`, etc.).
- **100% `r2modman` compatible** — Export and import `.r2z` profile archives and Thunderstore profile codes seamlessly across Linux and Windows.
- **Automatic Proton & BepInEx fixes** — Configures `winhttp=native,builtin` inside `pfx/user.reg` on Linux, keeps external BepInEx console windows suppressed by default to prevent focus loss or black screens on Wayland/Windows, and includes a built-in visual `.cfg` editor and live log viewer.
- **6 languages live in-app** — Switch instantly between **English**, **Español**, **Português**, **Français**, **Deutsch**, and **日本語** from **About → Language** or **Settings**.

---

## Security & Legal Notice

- **Local-only & zero telemetry:** AT Launcher runs strictly on your machine, collects no analytics, and binds its internal UI bridge exclusively to `127.0.0.1` with per-session cryptographic token (`X-AT-Token`) and `Origin`/`Host` verification. See [SECURITY.md](SECURITY.md) for details.
- **Trademarks & content:** AT Launcher is an independent open-source tool licensed under the [MIT License](LICENSE). It is not affiliated with, endorsed by, or sponsored by Valve Corporation, Steam, Thunderstore, or any game publisher. This repository distributes **zero** copyrighted game binaries, commercial assets, or DRM circumvention tools — it only manages user-supplied game installations and community mods.
