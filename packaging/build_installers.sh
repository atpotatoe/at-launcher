#!/usr/bin/env bash
# Builds AT Launcher installer packages for Linux (.deb and .tar.gz) and Windows (.zip)
set -euo pipefail

ROOT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(PYTHONPATH="${ROOT_DIR}" python3 -c "from atlauncher_app import __version__; print(__version__)")"
DEB_REV="${DEB_REV:-3}"
DEB_VERSION="${VERSION/-/\~}-${DEB_REV}"
OUT_DIR="${ROOT_DIR}/installers"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "${WORK_DIR}"' EXIT

mkdir -p "${OUT_DIR}"
rm -f "${OUT_DIR}"/*.deb "${OUT_DIR}"/*.tar.gz "${OUT_DIR}"/*.zip "${OUT_DIR}/SHA256SUMS.txt"

chmod +x "${ROOT_DIR}/at-launcher" "${ROOT_DIR}/at-launcher-mcp" "${ROOT_DIR}/install_desktop.sh" "${ROOT_DIR}/install_linux.sh" "${ROOT_DIR}/uninstall_linux.sh"

# ==============================================================================
# 1. Debian / Ubuntu Package (.deb)
# ==============================================================================
echo "[1/3] Building Debian/Ubuntu package: at-launcher_${VERSION}_all.deb..."
DEB_ROOT="${WORK_DIR}/deb/at-launcher_${VERSION}_all"
mkdir -p "${DEB_ROOT}/DEBIAN"
mkdir -p "${DEB_ROOT}/opt/at-launcher"
mkdir -p "${DEB_ROOT}/usr/bin"
mkdir -p "${DEB_ROOT}/usr/share/applications"
mkdir -p "${DEB_ROOT}/usr/share/icons/hicolor/scalable/apps"

cp -a "${ROOT_DIR}/atlauncher_app" "${ROOT_DIR}/atlauncher_shared" "${DEB_ROOT}/opt/at-launcher/"
find "${DEB_ROOT}/opt/at-launcher" -name "__pycache__" -type d -exec rm -rf {} +
mkdir -p "${DEB_ROOT}/opt/at-launcher/assets"
cp -f "${ROOT_DIR}/assets/at_launcher_logo.svg" "${DEB_ROOT}/opt/at-launcher/assets/"
cp -f "${ROOT_DIR}/at-launcher" "${ROOT_DIR}/at-launcher-mcp" "${ROOT_DIR}/requirements.txt" "${ROOT_DIR}/LICENSE" "${ROOT_DIR}/THIRD_PARTY_NOTICES.md" "${DEB_ROOT}/opt/at-launcher/"
chmod 0755 "${DEB_ROOT}/opt/at-launcher/at-launcher" "${DEB_ROOT}/opt/at-launcher/at-launcher-mcp"

ln -sf /opt/at-launcher/at-launcher "${DEB_ROOT}/usr/bin/at-launcher"
ln -sf /opt/at-launcher/at-launcher-mcp "${DEB_ROOT}/usr/bin/at-launcher-mcp"
cp -f "${ROOT_DIR}/assets/at_launcher_logo.svg" "${DEB_ROOT}/usr/share/icons/hicolor/scalable/apps/at-launcher.svg"

cat > "${DEB_ROOT}/usr/share/applications/at-launcher.desktop" <<'EOF'
[Desktop Entry]
Version=1.0
Type=Application
Name=AT Launcher
GenericName=Mod Manager & Game Launcher
Comment=Mod manager (Thunderstore / BepInEx / r2modman) and game launcher for Steam and local executables via Proton
Exec=/usr/bin/at-launcher %u
Icon=at-launcher
Terminal=false
Categories=Game;
Keywords=mods;thunderstore;r2modman;bepinex;proton;steam;launcher;
MimeType=x-scheme-handler/ror2mm;x-scheme-handler/nxm;
StartupNotify=true
StartupWMClass=at-launcher
EOF

INSTALLED_KB="$(du -sk "${DEB_ROOT}/opt" "${DEB_ROOT}/usr" | awk '{s+=$1} END {print s}')"

cat > "${DEB_ROOT}/DEBIAN/control" <<EOF
Package: at-launcher
Version: ${DEB_VERSION}
Section: games
Priority: optional
Architecture: all
Installed-Size: ${INSTALLED_KB}
Depends: python3 (>= 3.10), python3-requests, python3-yaml, python3-gi, gir1.2-gtk-3.0, gir1.2-webkit2-4.1
Recommends: zenity, xdg-utils, python3-py7zr, python3-libarchive-c
Maintainer: AT Launcher Contributors <atpotatoe@users.noreply.github.com>
Homepage: https://github.com/atpotatoe/at-launcher
Description: AT Launcher - Mod Manager & Game Launcher for Linux
 Open-source mod manager compatible with Thunderstore, BepInEx, Doorstop, and
 r2modman (.r2z) profiles on Linux (Native Steam, Snap, Flatpak, and standalone
 local executables via Proton), with automatic 3:4 cover and 16:9 banner art.
EOF

cat > "${DEB_ROOT}/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database -q /usr/share/applications || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
fi
exit 0
EOF
chmod 0755 "${DEB_ROOT}/DEBIAN/postinst"

# The files become root's: one that only its owner could read here (mode 600) would keep the app from starting
chmod -R u=rwX,go=rX "${DEB_ROOT}"
dpkg-deb --root-owner-group --build "${DEB_ROOT}" "${OUT_DIR}/at-launcher_${VERSION}_all.deb" >/dev/null
if dpkg-deb -c "${OUT_DIR}/at-launcher_${VERSION}_all.deb" | awk '$1 !~ /^l/ && $1 !~ /^.......r/ {bad = 1; print "Not readable by users: " $NF} END {exit !bad}'; then
  echo "[ERROR] The .deb has files that users can't read" >&2
  exit 1
fi

# ==============================================================================
# 2. Universal Linux Tarball (.tar.gz)
# ==============================================================================
echo "[2/3] Building universal Linux tarball: ATLauncher-v${VERSION}-Linux.tar.gz..."
LIN_STAGE="${WORK_DIR}/ATLauncher-v${VERSION}-Linux"
mkdir -p "${LIN_STAGE}/assets"
cp -a "${ROOT_DIR}/atlauncher_app" "${ROOT_DIR}/atlauncher_shared" "${LIN_STAGE}/"
cp -f "${ROOT_DIR}/assets/at_launcher_logo.svg" "${LIN_STAGE}/assets/"
find "${LIN_STAGE}" -name "__pycache__" -type d -exec rm -rf {} +
cp -f \
  "${ROOT_DIR}/at-launcher" \
  "${ROOT_DIR}/at-launcher-mcp" \
  "${ROOT_DIR}/install_linux.sh" \
  "${ROOT_DIR}/uninstall_linux.sh" \
  "${ROOT_DIR}/install_desktop.sh" \
  "${ROOT_DIR}/requirements.txt" \
  "${ROOT_DIR}/LICENSE" \
  "${ROOT_DIR}/THIRD_PARTY_NOTICES.md" \
  "${ROOT_DIR}/README.md" \
  "${LIN_STAGE}/"
chmod +x "${LIN_STAGE}/at-launcher" "${LIN_STAGE}/at-launcher-mcp" "${LIN_STAGE}/install_linux.sh" "${LIN_STAGE}/uninstall_linux.sh" "${LIN_STAGE}/install_desktop.sh"

chmod -R u=rwX,go=rX "${LIN_STAGE}"
tar -C "${WORK_DIR}" -czf "${OUT_DIR}/ATLauncher-v${VERSION}-Linux.tar.gz" "ATLauncher-v${VERSION}-Linux"

# ==============================================================================
# 3. Windows 10 / 11 Installer Archive (.zip)
# ==============================================================================
echo "[3/3] Building Windows installer archive: ATLauncher-v${VERSION}-Windows-Installer.zip..."
WIN_STAGE="${WORK_DIR}/ATLauncher-v${VERSION}-Windows"
mkdir -p "${WIN_STAGE}"
cp -a "${ROOT_DIR}/windows/atlauncher_win" "${ROOT_DIR}/atlauncher_shared" "${ROOT_DIR}/windows/assets" "${WIN_STAGE}/"
find "${WIN_STAGE}" -name "__pycache__" -type d -exec rm -rf {} +
cp -f \
  "${ROOT_DIR}/windows/install_windows.bat" \
  "${ROOT_DIR}/windows/uninstall_windows.bat" \
  "${ROOT_DIR}/windows/ATLauncher.bat" \
  "${ROOT_DIR}/windows/ATLauncher-Silent.vbs" \
  "${ROOT_DIR}/windows/build_exe.bat" \
  "${ROOT_DIR}/windows/ATLauncher.spec" \
  "${ROOT_DIR}/windows/ATLauncher.exe.config" \
  "${ROOT_DIR}/windows/ATLauncher-Setup.iss" \
  "${ROOT_DIR}/windows/requirements.txt" \
  "${ROOT_DIR}/windows/run_atlauncher.py" \
  "${ROOT_DIR}/windows/README_WINDOWS.md" \
  "${ROOT_DIR}/LICENSE" \
  "${ROOT_DIR}/THIRD_PARTY_NOTICES.md" \
  "${WIN_STAGE}/"

# Normalize CRLF line endings for Windows scripts (.bat / .vbs / .iss)
python3 - "${WIN_STAGE}" <<'PY'
import sys
from pathlib import Path

stage = Path(sys.argv[1])
for ext in ("*.bat", "*.vbs", "*.iss"):
    for f in stage.glob(ext):
        raw = f.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        f.write_bytes(raw)
PY

python3 - "${WORK_DIR}" "ATLauncher-v${VERSION}-Windows" "${OUT_DIR}/ATLauncher-v${VERSION}-Windows-Installer.zip" <<'PY'
import sys
import zipfile
from pathlib import Path

base = Path(sys.argv[1])
folder = base / sys.argv[2]
out_zip = Path(sys.argv[3])
with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for p in sorted(folder.rglob("*")):
        if p.is_file():
            zf.write(p, arcname=p.relative_to(base).as_posix())
PY

(
  cd "${OUT_DIR}"
  sha256sum *.deb *.tar.gz *.zip > SHA256SUMS.txt
)

echo ""
echo "[SUCCESS] Installer packages generated in ${OUT_DIR}:"
ls -lh "${OUT_DIR}"
