#!/usr/bin/env bash
# AT Launcher Linux Uninstaller (keeps your mod profiles and configs intact)
set -euo pipefail

rm -f "${HOME}/.local/bin/at-launcher"
rm -f "${HOME}/.local/bin/at-launcher-mcp"
rm -f "${HOME}/.local/share/applications/at-launcher.desktop"
rm -f "${HOME}/.local/share/icons/hicolor/scalable/apps/at-launcher.svg"
rm -rf "${HOME}/.local/share/ATLauncher-app"

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${HOME}/.local/share/applications" >/dev/null 2>&1 || true
fi

echo "[DONE] AT Launcher removed from your system (your profiles and installed mods were kept intact)."
