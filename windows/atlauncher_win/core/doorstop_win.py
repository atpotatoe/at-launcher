"""Native Windows Doorstop diagnostic/repair + Windows Start Menu/Desktop .lnk & HKCU ror2mm:// registry integration."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def is_doorstop_deployed(game_dir: str | Path | None) -> bool:
    """Check if Doorstop (winhttp.dll / version.dll + enabled doorstop_config.ini) is active in game_dir."""
    if not game_dir:
        return False
    gdir = Path(game_dir)
    if not gdir.is_dir():
        return False
    has_dll = (gdir / "winhttp.dll").is_file() or (gdir / "version.dll").is_file()
    ini = gdir / "doorstop_config.ini"
    if not has_dll or not ini.is_file():
        return False
    try:
        txt = ini.read_text(encoding="utf-8", errors="ignore").lower()
        return "enabled = true" in txt or "enabled=true" in txt
    except OSError:
        return False


def install_windows_integration(project_root: Path, ico_path: Path) -> tuple[bool, str]:
    """
    Register `ror2mm://` protocol in HKCU\\Software\\Classes\\ror2mm (no Admin needed!)
    and create Start Menu + Desktop `.lnk` shortcuts on Windows.
    """
    if sys.platform != "win32":
        return False, "La integración de Registro y accesos directos .lnk solo se ejecuta dentro de Windows."

    # Determine launch command (frozen ATLauncher.exe vs Python + ATLauncher-Silent.vbs / pythonw.exe)
    if getattr(sys, "frozen", False):
        target_exe = Path(sys.executable).resolve()
        open_cmd = f'"{target_exe}" "%1"'
        shortcut_target = str(target_exe)
        shortcut_args = ""
    else:
        pyw = Path(sys.executable).with_name("pythonw.exe")
        py_bin = pyw if pyw.is_file() else Path(sys.executable)
        main_script = (project_root / "run_atlauncher.py").resolve()
        open_cmd = f'"{py_bin}" "{main_script}" "%1"'
        shortcut_target = str(py_bin)
        shortcut_args = f'"{main_script}"'

    # 1. Register ror2mm:// URI protocol in HKCU\Software\Classes\ror2mm
    try:
        import winreg  # type: ignore[import-not-found]

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\ror2mm") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:AT Launcher Thunderstore Protocol")
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\ror2mm\DefaultIcon") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f'"{ico_path.resolve()}",0')
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\ror2mm\shell\open\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, open_cmd)
    except Exception as exc:
        return False, f"Error registrando protocolo ror2mm:// en Windows: {exc}"

    # 2. Create Start Menu & Desktop .lnk shortcuts via PowerShell WScript.Shell
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    start_menu_lnk = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "AT Launcher.lnk"
    desktop_lnk = Path.home() / "Desktop" / "AT Launcher.lnk"

    def ps_escape(s: str) -> str:
        return s.replace("'", "''")

    ps_lines = ["$ws = New-Object -ComObject WScript.Shell;"]
    for lnk in (start_menu_lnk, desktop_lnk):
        lnk.parent.mkdir(parents=True, exist_ok=True)
        ps_lines.append(f"$s = $ws.CreateShortcut('{ps_escape(str(lnk))}');")
        ps_lines.append(f"$s.TargetPath = '{ps_escape(shortcut_target)}';")
        if shortcut_args:
            ps_lines.append(f"$s.Arguments = '{ps_escape(shortcut_args)}';")
        ps_lines.append(f"$s.WorkingDirectory = '{ps_escape(str(project_root.resolve()))}';")
        if ico_path.is_file():
            ps_lines.append(f"$s.IconLocation = '{ps_escape(str(ico_path.resolve()))},0';")
        ps_lines.append("$s.Description = 'AT Launcher - Gestor de Mods y Launcher para Windows';")
        ps_lines.append("$s.Save();")

    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", " ".join(ps_lines)],
            capture_output=True,
            timeout=15,
            creationflags=creationflags,
        )
    except Exception:
        pass

    return True, "Acceso directo creado en Menú Inicio/Escritorio y enlaces ror2mm:// registrados en Windows"
