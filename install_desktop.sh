#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# --nxm: also make AT Launcher the default app for Nexus Mods' nxm:// links ("Mod Manager Download").
# Off by default so it never takes over from another mod manager (Vortex, MO2...) without asking.
SET_NXM_DEFAULT=0
for arg in "$@"; do
  [ "${arg}" = "--nxm" ] && SET_NXM_DEFAULT=1
done
BIN_DIR="${HOME}/.local/bin"
APPS_DIR="${HOME}/.local/share/applications"
ICON_DIR="${HOME}/.local/share/icons/hicolor/scalable/apps"

mkdir -p "${BIN_DIR}" "${APPS_DIR}" "${ICON_DIR}"

chmod +x "${ROOT_DIR}/at-launcher"
ln -sf "${ROOT_DIR}/at-launcher" "${BIN_DIR}/at-launcher"
if [ -f "${ROOT_DIR}/at-launcher-mcp" ]; then
  chmod +x "${ROOT_DIR}/at-launcher-mcp"
  ln -sf "${ROOT_DIR}/at-launcher-mcp" "${BIN_DIR}/at-launcher-mcp"
fi
cp -f "${ROOT_DIR}/assets/at_launcher_logo.svg" "${ICON_DIR}/at-launcher.svg"

cat > "${APPS_DIR}/at-launcher.desktop" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=AT Launcher (Beta)
GenericName=Mod Manager & Game Launcher
Comment=Mod manager (Thunderstore / BepInEx / r2modman) and game launcher for Steam and local executables via Proton
Exec=${ROOT_DIR}/at-launcher %u
Icon=${ICON_DIR}/at-launcher.svg
Terminal=false
Categories=Game;
Keywords=mods;thunderstore;r2modman;bepinex;proton;steam;launcher;
MimeType=x-scheme-handler/ror2mm;x-scheme-handler/nxm;
StartupNotify=true
StartupWMClass=at-launcher
EOF

chmod +x "${APPS_DIR}/at-launcher.desktop"

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${APPS_DIR}" >/dev/null 2>&1 || true
fi
if command -v xdg-mime >/dev/null 2>&1; then
  xdg-mime default at-launcher.desktop x-scheme-handler/ror2mm >/dev/null 2>&1 || true
  if [ "${SET_NXM_DEFAULT}" = "1" ]; then
    xdg-mime default at-launcher.desktop x-scheme-handler/nxm >/dev/null 2>&1 || true
  fi
fi

if [ "${SET_NXM_DEFAULT}" = "1" ]; then
  echo "AT Launcher registered in your applications menu and linked to ror2mm:// and nxm:// URLs."
else
  echo "AT Launcher registered in your applications menu and linked to ror2mm:// URLs."
fi
