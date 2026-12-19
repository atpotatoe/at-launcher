# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification to build standalone ATLauncher.exe for Windows 10/11."""

import shutil
from pathlib import Path
from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH)
# atlauncher_shared sits next to atlauncher_win in the release zip, and at the repo root
# (one level up) in a source checkout.
SHARED_PARENT = ROOT if (ROOT / "atlauncher_shared").is_dir() else ROOT.parent

extra_datas = [
    (str(ROOT / "atlauncher_win" / "web"), "atlauncher_win/web"),
    (str(ROOT / "assets"), "assets"),
    (str(ROOT / "ATLauncher.exe.config"), "."),
]
extra_binaries = []
extra_hiddenimports = [
    "webview",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "clr",
    "pythonnet",
    "clr_loader",
    "yaml",
    "PIL",
    "requests",
    "py7zr",
]
try:
    import sys as _sys
    if str(SHARED_PARENT) not in _sys.path:
        _sys.path.insert(0, str(SHARED_PARENT))
    from PyInstaller.utils.hooks import collect_submodules
    extra_hiddenimports.extend(collect_submodules("atlauncher_shared"))
except Exception:
    extra_hiddenimports.append("atlauncher_shared")

for pkg_name in ("webview", "pythonnet", "clr_loader", "py7zr"):
    try:
        pkg_datas, pkg_bins, pkg_hidden = collect_all(pkg_name)
        extra_datas.extend(pkg_datas)
        extra_binaries.extend(pkg_bins)
        extra_hiddenimports.extend(pkg_hidden)
    except Exception:
        pass

a = Analysis(
    [str(ROOT / "run_atlauncher.py")],
    pathex=[str(ROOT), str(SHARED_PARENT)],
    binaries=extra_binaries,
    datas=extra_datas,
    hiddenimports=list(dict.fromkeys(extra_hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ATLauncher",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ROOT / "assets" / "at_launcher.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ATLauncher",
)

# Ensure ATLauncher.exe.config sits directly next to ATLauncher.exe (not only inside _internal/)
# so .NET Framework 4.x loads bundled Python.Runtime.dll even when extracted with Mark-of-the-Web.
dist_app_dir = Path(globals().get("DISTPATH", ROOT / "dist")) / "ATLauncher"
cfg_src = ROOT / "ATLauncher.exe.config"
if dist_app_dir.is_dir() and cfg_src.is_file():
    shutil.copy2(cfg_src, dist_app_dir / "ATLauncher.exe.config")
