"""Windows runtime prerequisite detection and safe automatic installation (WebView2, VC++ x64, .NET 4.7.2+)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

WEBVIEW2_CLIENT_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WEBVIEW2_BOOTSTRAPPER_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"

_TRUSTED_MICROSOFT_DOMAINS = (
    "microsoft.com",
    ".microsoft.com",
    ".msecnd.net",
    ".visualstudio.com",
    ".windowsupdate.com",
)


def is_trusted_microsoft_download_url(url: str) -> bool:
    """Validate strictly via `urlparse` that a redirect target is an official HTTPS Microsoft host."""
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme.lower() != "https":
        return False
    if parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    for allowed in _TRUSTED_MICROSOFT_DOMAINS:
        if allowed.startswith("."):
            if host.endswith(allowed):
                return True
        elif host == allowed:
            return True
    return False


def _is_spanish_windows_locale() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        lang_id = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())  # type: ignore[attr-defined]
        return (lang_id & 0x3FF) == 0x0A
    except Exception:
        return False


def is_webview2_installed() -> bool:
    """Return True when Microsoft Edge WebView2 Evergreen Runtime is registered on Windows."""
    if sys.platform != "win32":
        return True
    try:
        import winreg
    except ImportError:
        return True

    reg_Key_paths = (
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT_GUID}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT_GUID}"),
        (winreg.HKEY_CURRENT_USER, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT_GUID}"),
    )
    for hive, subkey in reg_Key_paths:
        try:
            with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as key:
                version, _ = winreg.QueryValueEx(key, "pv")
                if version and str(version).strip() not in ("", "0.0.0.0"):
                    return True
        except OSError:
            continue
    return False


def is_dotnet472_installed() -> bool:
    """Return True when .NET Framework 4.7.2 or newer (`Release >= 461808`) is installed."""
    if sys.platform != "win32":
        return True
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full",
            0,
            winreg.KEY_READ,
        ) as key:
            release, _ = winreg.QueryValueEx(key, "Release")
            return int(release) >= 461808
    except Exception:
        return False


def is_vcredist_x64_available() -> bool:
    """Return True when VC++ 2015-2022 x64 runtime is installed system-wide or bundled beside Python."""
    if sys.platform != "win32":
        return True
    sys_root = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "vcruntime140_1.dll"
    if sys_root.is_file():
        return True
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass and (Path(meipass) / "vcruntime140_1.dll").is_file():
        return True
    exe_internal = Path(sys.executable).parent / "_internal" / "vcruntime140_1.dll"
    if exe_internal.is_file():
        return True
    try:
        import winreg

        for subkey in (
            r"SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64",
            r"SOFTWARE\WOW6432Node\Microsoft\VisualStudio\14.0\VC\Runtimes\x64",
        ):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey, 0, winreg.KEY_READ) as key:
                    installed, _ = winreg.QueryValueEx(key, "Installed")
                    if int(installed) == 1:
                        return True
            except OSError:
                continue
    except Exception:
        pass
    return False


def check_windows_prerequisites() -> dict[str, bool]:
    """Inspect all Windows desktop runtime prerequisites needed by AT Launcher."""
    return {
        "webview2": is_webview2_installed(),
        "dotnet472": is_dotnet472_installed(),
        "vcredist_x64": is_vcredist_x64_available(),
    }


def _install_webview2_automatically() -> bool:
    """Install Microsoft Edge WebView2 Evergreen Runtime via winget or Microsoft's signed bootstrapper."""
    winget = shutil.which("winget")
    if winget:
        try:
            proc = subprocess.run(
                [
                    winget,
                    "install",
                    "-e",
                    "--id",
                    "Microsoft.EdgeWebView2Runtime",
                    "--silent",
                    "--accept-package-agreements",
                    "--accept-source-agreements",
                ],
                check=False,
                timeout=180,
            )
            if proc.returncode == 0 and is_webview2_installed():
                return True
        except Exception:
            pass

    with tempfile.TemporaryDirectory(prefix="atlauncher_wv2_") as tmp_dir:
        installer_path = Path(tmp_dir) / "MicrosoftEdgeWebview2Setup.exe"
        req = urllib.request.Request(
            WEBVIEW2_BOOTSTRAPPER_URL,
            headers={"User-Agent": "ATLauncher-Windows-Prerequisite-Installer"},
        )
        with urllib.request.urlopen(req, timeout=45) as resp:
            final_url = resp.geturl()
            if not is_trusted_microsoft_download_url(final_url):
                raise RuntimeError(f"Untrusted redirect host for WebView2 bootstrapper: {final_url}")
            with installer_path.open("wb") as out:
                first_chunk = resp.read(65536)
                if not first_chunk.startswith(b"MZ"):
                    raise RuntimeError("Downloaded WebView2 bootstrapper is not a valid Windows executable.")
                out.write(first_chunk)
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out.write(chunk)

        proc = subprocess.run([str(installer_path), "/silent", "/install"], check=False, timeout=300)
        return proc.returncode == 0 and is_webview2_installed()


def ensure_windows_prerequisites(interactive: bool = True) -> dict[str, Any]:
    """
    Detect missing Windows runtime dependencies at app startup and offer 1-click automatic installation
    before falling back to browser mode if the user declines or is offline.
    """
    status = check_windows_prerequisites()
    if sys.platform != "win32" or status["webview2"]:
        return {**status, "attempted_install": False}

    if not interactive:
        return {**status, "attempted_install": False}

    es = _is_spanish_windows_locale()
    title = (
        "AT Launcher — Componente requerido detectado"
        if es
        else "AT Launcher — Required Component Needed"
    )
    prompt = (
        "AT Launcher detectó que falta Microsoft Edge WebView2 Runtime para abrir la ventana nativa.\n\n"
        "¿Deseas descargarlo e instalarlo automáticamente desde Microsoft ahora?\n"
        "(Si eliges 'No', AT Launcher se abrirá igualmente en modo navegador)."
        if es
        else "AT Launcher detected that Microsoft Edge WebView2 Runtime is missing on this PC.\n\n"
        "Would you like to download and install it automatically from Microsoft now?\n"
        "(Choosing 'No' will still open AT Launcher cleanly in browser mode)."
    )

    try:
        import ctypes

        # MB_YESNO (0x04) | MB_ICONQUESTION (0x20) -> IDYES == 6
        answer = int(ctypes.windll.user32.MessageBoxW(None, prompt, title, 0x04 | 0x20))  # type: ignore[attr-defined]
        if answer != 6:
            return {**status, "attempted_install": False}
    except Exception:
        return {**status, "attempted_install": False}

    try:
        ok = _install_webview2_automatically()
        status["webview2"] = ok
    except Exception:
        status["webview2"] = is_webview2_installed()
    return {**status, "attempted_install": True}
