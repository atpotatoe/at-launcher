"""Native Windows desktop window for AT Launcher (pywebview Edge WebView2 + Edge --app fallback + Win11 dark titlebar)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import webbrowser
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from .server import ASSETS_ROOT, BackendContext, start_api_server, tk_file_dialog


def _set_app_user_model_id() -> None:
    """Assign explicit AppUserModelID so Windows 10/11 shows AT Launcher's icon on the taskbar."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ATLauncher.ModManager.Win.1")  # type: ignore[attr-defined]
    except Exception:
        pass


def _apply_win11_dark_titlebar() -> None:
    """Enable Windows 10/11 immersive dark titlebar (DWMWA_USE_IMMERSIVE_DARK_MODE = 20) on active process windows."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        dwmapi = ctypes.windll.dwmapi  # type: ignore[attr-defined]
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        pid = os.getpid()

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def enum_cb(hwnd: int, _lparam: int) -> bool:
            win_pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
            if win_pid.value == pid and user32.IsWindowVisible(hwnd):
                val = ctypes.c_int(1)
                for attr in (20, 19):
                    dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
            return True

        user32.EnumWindows(WNDENUMPROC(enum_cb), 0)
    except Exception:
        pass


def _find_edge_or_chrome_app_browser() -> Optional[Path]:
    """Locate preinstalled Microsoft Edge (or Chrome) on Windows for zero-dependency frameless --app mode."""
    if sys.platform != "win32":
        return None
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        Path(pf86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(pf) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(pf) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(pf86) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]
    if local_app:
        candidates.append(Path(local_app) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
        candidates.append(Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe")
    return next((c for c in candidates if c.is_file()), None)


def run_desktop_app(initial_game: str = "", ror2mm_uri: str = "", port: int = 0) -> int:
    _set_app_user_model_id()
    window_ref: list[Any] = [None]
    dialog_lock = threading.Lock()

    def picker(payload: dict[str, Any]) -> Optional[str]:
        win = window_ref[0]
        if win is None:
            return tk_file_dialog(payload)
        try:
            import webview  # type: ignore[import-not-found]

            mode = str(payload.get("mode") or "file")
            filter_spec = str(payload.get("filter") or "")
            file_types: tuple[str, ...] = ()
            if filter_spec and "|" in filter_spec:
                label, pats = filter_spec.split("|", 1)
                file_types = (
                    f"{label.split('(')[0].strip()} ({pats.strip().replace(' ', ';')})",
                    "Todos los archivos (*.*)",
                )
            with dialog_lock:
                if mode == "folder":
                    res = win.create_file_dialog(webview.FOLDER_DIALOG)
                elif mode == "save":
                    res = win.create_file_dialog(
                        webview.SAVE_DIALOG,
                        save_filename=str(payload.get("default_name") or ""),
                        file_types=file_types,
                    )
                else:
                    res = win.create_file_dialog(webview.OPEN_DIALOG, file_types=file_types)
            if not res:
                return None
            return str(res[0] if isinstance(res, (list, tuple)) else res)
        except Exception:
            return tk_file_dialog(payload)

    ctx = BackendContext(dialog_picker=picker)
    if initial_game:
        ctx.storage.settings.last_game = initial_game.strip().lower()
        ctx.storage.save_settings()

    srv, base_url = start_api_server(ctx, port=port)
    params = []
    if initial_game:
        params.append(f"game={quote(initial_game)}")
    if ror2mm_uri:
        params.append(f"ror2mm={quote(ror2mm_uri)}")
    url = f"{base_url}/?{'&'.join(params)}" if params else base_url

    try:
        import webview  # type: ignore[import-not-found]
    except ImportError:
        app_browser = _find_edge_or_chrome_app_browser()
        try:
            if app_browser:
                profile_dir = Path(tempfile.gettempdir()) / "ATLauncherEdgeApp"
                profile_dir.mkdir(parents=True, exist_ok=True)
                proc = subprocess.Popen(
                    [
                        str(app_browser),
                        f"--app={url}",
                        "--window-size=1340,880",
                        f"--user-data-dir={profile_dir}",
                        "--no-first-run",
                        "--disable-extensions",
                    ]
                )
                proc.wait()
            else:
                webbrowser.open(url)
                srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.shutdown()
            srv.server_close()
        return 0

    window = webview.create_window(
        "AT Launcher",
        url,
        width=1340,
        height=880,
        min_size=(980, 640),
        background_color="#131313",
        text_select=True,
    )
    window_ref[0] = window
    window.events.shown += lambda: _apply_win11_dark_titlebar()

    icon_path = ASSETS_ROOT / "at_launcher.ico"
    try:
        webview.start(
            gui="edgechromium" if sys.platform == "win32" else None,
            icon=str(icon_path) if icon_path.is_file() else None,
            private_mode=False,
        )
    except TypeError:
        webview.start()
    finally:
        srv.shutdown()
        srv.server_close()
    return 0
