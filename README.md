<div align="center">

<img src="assets/github-hero.svg" alt="AT Launcher v0.3.0-beta" width="100%" />

<br />

What is **AT Launcher**? It's a fast, open-source mod manager and desktop game launcher for **Linux** and **Windows** — built for **Thunderstore**, **Nexus Mods**, **BepInEx**, **MelonLoader**, and **r2modman (`.r2z`)** profiles, with automatic cover artwork and zero telemetry.  
Now in beta, so expect a few rough edges and feel free to report any bugs!

<br />

[![Release](https://img.shields.io/badge/release-v0.3.0--beta-965fd4?style=flat-square&labelColor=1c1b1b)](https://github.com/atpotatoe/at-launcher/releases/latest)
[![Platform](https://img.shields.io/badge/platform-Linux%20%7C%20Windows%2010%2F11-22c55e?style=flat-square&labelColor=1c1b1b)](#how-to-install)
[![Profiles](https://img.shields.io/badge/profiles-r2modman%20(.r2z)-dbb8ff?style=flat-square&labelColor=1c1b1b)](#some-preview)
[![Languages](https://img.shields.io/badge/languages-EN%20%7C%20ES%20%7C%20PT%20%7C%20FR%20%7C%20DE%20%7C%20JA-38bdf8?style=flat-square&labelColor=1c1b1b)](#highlights)
[![License](https://img.shields.io/badge/license-MIT-adabaa?style=flat-square&labelColor=1c1b1b)](LICENSE)

</div>

---

> [!WARNING]
> **AT Launcher is currently in beta (`v0.3.0-beta`).** Core modding, profile sharing, Nexus Mods, and Proton / Doorstop injection are ready for daily use, and opening an issue when something breaks helps a lot.

---

## How to install

### Method 1 — Prebuilt Release Installers (Recommended)

1. Open the [latest release](https://github.com/atpotatoe/at-launcher/releases/latest) page.
2. Download the installer that matches your operating system:

| Build | Use it when |
| :--- | :--- |
| **`ATLauncher-Setup-v0.3.0-beta-Windows-x64.exe`** | **Windows 10 / 11 (Recommended).** Standard Windows Setup Wizard: checks and auto-installs missing Microsoft runtimes (WebView2, VC++ x64, .NET 4.8), creates Start Menu/Desktop shortcuts, registers `ror2mm://`, and adds a clean Windows Uninstaller. |
| **`ATLauncher-v0.3.0-beta-Windows-Portable-x64.zip`** | **Windows 10 / 11 Portable.** Extract anywhere and run `ATLauncher.exe` with no installation or Python required. |
| **`at-launcher_0.3.0-beta_all.deb`** | **Ubuntu, Debian, Linux Mint, Pop!_OS, or Zorin.** Installs native GTK window dependencies and desktop shortcuts automatically. |
| **`ATLauncher-v0.3.0-beta-Linux.tar.gz`** | **Fedora, Arch, CachyOS, EndeavourOS, openSUSE, or SteamOS.** User-local install (`~/.local`), no root needed. |

3. Run the installer for your platform:
   - **Windows 10 / 11 Setup Wizard (`.exe`)**
     - Double-click **`ATLauncher-Setup-v0.3.0-beta-Windows-x64.exe`** and follow the setup wizard (no Administrator password required for per-user install).
   - **Debian / Ubuntu (`.deb`)**
     ```bash
     sudo apt install ./at-launcher_0.3.0-beta_all.deb
     ```
   - **Universal Linux (`.tar.gz`)**
     ```bash
     tar -xzf ATLauncher-v0.3.0-beta-Linux.tar.gz
     cd ATLauncher-v0.3.0-beta-Linux
     ./install_linux.sh
     ```
4. Open **AT Launcher**. Your installed Steam library is detected automatically, and you can add any standalone or portable local executable using **+ Add game**.

Updating works the same way: run the new installer over the old one and all of your mod profiles, `.cfg` settings, and custom covers stay untouched.

> [!NOTE]
> AT Launcher requires no account and works without internet once your mods are installed. Turn on **Offline mode** in Settings to keep it from going online at all. On Linux, Native Steam, Snap Steam, and Flatpak Steam libraries are all supported automatically.

---

### Method 2 — Run from Source

- **Linux** (Python 3.10+, GTK3 + WebKit2GTK 4.1 recommended; falls back to `--browser` if WebKitGTK is absent):
  ```bash
  git clone https://github.com/atpotatoe/at-launcher.git
  cd at-launcher
  ./install_linux.sh
  ```

- **Windows 10 / 11** (PowerShell or CMD — `install_windows.bat` auto-detects and installs WebView2, VC++ x64, and Python 3.12 via `winget` if missing):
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
- **Full Thunderstore & local mod workflow** — Browse and install Thunderstore packages with automatic dependency resolution, import local `.zip`, `.7z`, `.rar` or `.dll` mods, and switch between isolated profiles (`Default`, `Co-op`, `Vanilla+`, etc.).
- **More than Thunderstore** — Connect your own Nexus Mods account (personal API key) to browse, install and update Nexus mods, or send them from Nexus with **Mod Manager Download**. Hollow Knight's community mod list and MelonLoader games such as Schedule I are built in, and AT Launcher suggests the Nexus Mods page for games you own.
- **Pick each game's loader, and native Linux builds** — Choose BepInEx, MelonLoader, Slime Rancher's SRML or a plain **mod folder** per game. On Linux, mod the game's native build (BepInEx through Doorstop's Linux library) or force the Windows build through Proton.
- **Offline mode** — Without internet you can still play, switch profiles and manage installed mods; saved mod lists stay browsable, and a **Retry** button brings everything back once you're online.
- **100% `r2modman` compatible** — Export and import `.r2z` profile archives and Thunderstore profile codes seamlessly across Linux and Windows.
- **Automatic Proton & BepInEx fixes** — Configures `winhttp=native,builtin` inside `pfx/user.reg` on Linux, keeps external BepInEx console windows suppressed by default to prevent focus loss or black screens on Wayland/Windows, and includes a built-in visual `.cfg` editor and a live log viewer for BepInEx and MelonLoader.
- **6 languages live in-app** — Switch instantly between **English**, **Español**, **Português**, **Français**, **Deutsch**, and **日本語** from **About → Language** or **Settings**.

- **Built-in AI Troubleshooting (MCP Server)** — Includes a zero-dependency stdio MCP server (`at-launcher-mcp` / `python3 -m atlauncher_app.mcp_server`) so AI assistants (Antigravity, Claude, Cursor, etc.) can diagnose games, read BepInEx/MelonLoader/Proton logs, check nested folders and DLL overrides, and fix mod setups directly.

---

## AI Assistant Integration (MCP Server)

AT Launcher ships with a local **Model Context Protocol (MCP)** stdio server so an AI can diagnose mod loading issues across all your games and apply targeted fixes (`diagnose_all_games`, `diagnose_game`, `read_logs`, `inspect_game_files`, `fix_dll_override`, `sync_doorstop`, `clean_game_dir`, `toggle_mod`, `uninstall_mod`, `read_config`, `update_config`, `update_game_override`, `prepare_native_linux_hook`).

Add it to your MCP client config (for example `~/.gemini/config/mcp_config.json`):

```json
{
  "mcpServers": {
    "atlauncher": {
      "command": "~/.local/bin/at-launcher-mcp",
      "args": []
    }
  }
}
```

Or invoke directly from the repository: `python3 -m atlauncher_app.mcp_server`.

---

## Security & Legal Notice

- **Local-only & zero telemetry:** AT Launcher runs on your machine, collects no analytics, and binds its internal UI bridge exclusively to `127.0.0.1` with per-session cryptographic token (`X-AT-Token`) and `Origin`/`Host` verification. It only contacts the services you use (Thunderstore, Nexus Mods, GitHub for mod loaders, Steam for cover art); the interface also loads its fonts from Google Fonts. **Offline mode** stops the app's own requests. See [SECURITY.md](SECURITY.md) for details.
- **Nexus Mods:** you connect with your own personal API key, which stays on your computer and is sent only to Nexus Mods. AT Launcher is not yet a registered Nexus Mods application; downloads for non-Premium accounts go through the **Mod Manager Download** button on the Nexus website.
- **Trademarks & content:** AT Launcher is an independent open-source tool licensed under the [MIT License](LICENSE); third-party components are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). It is not affiliated with, endorsed by, or sponsored by Valve Corporation, Steam, Thunderstore, Nexus Mods, the BepInEx or MelonLoader projects, or any game developer or publisher. It is also unrelated to the Minecraft launcher named ATLauncher. This repository distributes **zero** copyrighted game binaries, commercial assets, or DRM circumvention tools — it only manages user-supplied game installations and community mods.
