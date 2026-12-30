#!/usr/bin/env bash
# AT Launcher (v0.3.0-beta) — Universal Linux Installer (Ubuntu/Debian, Fedora, Arch, SteamOS)
set -euo pipefail

SRC_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="${HOME}/.local/share/ATLauncher-app"
IN_PLACE=0

for arg in "$@"; do
  case "$arg" in
    --in-place) IN_PLACE=1 ;;
  esac
done

echo "=========================================================="
echo "  AT Launcher v0.3.0-beta — Linux Installer"
echo "=========================================================="

if ! command -v python3 >/dev/null 2>&1; then
  echo "[ERROR] python3 is not installed. Please install Python 3.10+ using your distro package manager."
  exit 1
fi

if ! python3 -c "import gi; gi.require_version('Gtk', '3.0'); gi.require_version('WebKit2', '4.1')" >/dev/null 2>&1; then
  echo "[NOTE] WebKit2GTK 4.1 was not detected for the native GTK window."
  echo "  - Ubuntu/Debian: sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1"
  echo "  - Fedora:        sudo dnf install python3-gobject gtk3 webkit2gtk4.1"
  echo "  - Arch Linux:    sudo pacman -S python-gobject gtk3 webkit2gtk-4.1"
  echo "  (AT Launcher will automatically fall back to 'at-launcher --browser' until installed)."
fi

if [ "${IN_PLACE}" -eq 1 ]; then
  TARGET_DIR="${SRC_DIR}"
else
  TARGET_DIR="${INSTALL_DIR}"
  echo "[1/3] Copying application files to ${TARGET_DIR}..."
  mkdir -p "${TARGET_DIR}"
  rm -rf "${TARGET_DIR}/atlauncher_app" "${TARGET_DIR}/atlauncher_shared" "${TARGET_DIR}/assets"
  cp -a "${SRC_DIR}/atlauncher_app" "${SRC_DIR}/atlauncher_shared" "${TARGET_DIR}/"
  cp -a "${SRC_DIR}/assets" "${TARGET_DIR}/"
  cp -f "${SRC_DIR}/at-launcher" "${SRC_DIR}/install_desktop.sh" "${SRC_DIR}/requirements.txt" "${TARGET_DIR}/"
  chmod +x "${TARGET_DIR}/at-launcher" "${TARGET_DIR}/install_desktop.sh"
  if [ -f "${SRC_DIR}/at-launcher-mcp" ]; then
    cp -f "${SRC_DIR}/at-launcher-mcp" "${TARGET_DIR}/"
    chmod +x "${TARGET_DIR}/at-launcher-mcp"
  fi
fi

echo "[2/3] Checking Python dependencies (requests, PyYAML, py7zr, libarchive-c)..."
if ! python3 -c "import requests, yaml, py7zr, libarchive" >/dev/null 2>&1; then
  echo "      Creating local virtual environment (.venv with access to system GTK packages)..."
  python3 -m venv --system-site-packages "${TARGET_DIR}/.venv"
  "${TARGET_DIR}/.venv/bin/pip" install --upgrade pip >/dev/null
  "${TARGET_DIR}/.venv/bin/pip" install -r "${TARGET_DIR}/requirements.txt"
fi

echo "[3/3] Registering desktop launcher entry and ror2mm:// protocol..."
bash "${TARGET_DIR}/install_desktop.sh"

echo ""
echo "[DONE] AT Launcher v0.3.0-beta installed!"
echo "  • Open it from your application launcher ('AT Launcher') or run: ~/.local/bin/at-launcher"
