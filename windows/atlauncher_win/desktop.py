"""Native Windows desktop window for AT Launcher (pywebview Edge WebView2 + Chromium --app fallback + Win11 dark titlebar)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import webbrowser
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import quote

from .prereqs import ensure_windows_prerequisites
from atlauncher_shared.instance import clear_instance, write_instance

from .server import ASSETS_ROOT, BackendContext, start_api_server, tk_file_dialog
from atlauncher_shared.theme import window_background_hex

DOTNET_EXE_CONFIG_XML = """<?xml version="1.0" encoding="utf-8"?>
<configuration>
  <runtime>
    <loadFromRemoteSources enabled="true" />
  </runtime>
</configuration>
"""

_UNBLOCK_EXTENSIONS = {".dll", ".pyd", ".exe", ".config", ".json"}


def _unblock_windows_file(path: Path, delete_file_w: Any = None) -> bool:
    """Remove the NTFS `:Zone.Identifier` (Mark of the Web) stream from a single file if present."""
    norm = os.path.normpath(str(path))
    ads_candidates = [f"{norm}:Zone.Identifier"]
    if len(norm) >= 240 and not norm.startswith("\\\\"):
        ads_candidates.append(f"\\\\?\\{norm}:Zone.Identifier")

    removed = False
    for ads in ads_candidates:
        if delete_file_w is not None:
            try:
                if delete_file_w(ads):
                    removed = True
                    break
            except Exception:
                pass
        try:
            os.unlink(ads)
            removed = True
            break
        except OSError:
            continue
    return removed


def prepare_windows_dotnet_runtime(
    extra_roots: Optional[Iterable[Path]] = None,
    *,
    exe_path: Optional[Path] = None,
    is_frozen: Optional[bool] = None,
    platform_name: Optional[str] = None,
) -> dict[str, Any]:
    """
    Prepare a PyInstaller-frozen or downloaded Windows bundle before `pythonnet` / `clr_loader` loads:
    1. Ensures `<Executable>.exe.config` with `<loadFromRemoteSources enabled="true" />` sits next to the host `.exe`
       so .NET Framework 4.x permits loading bundled `Python.Runtime.dll` even from Internet-flagged or remote folders.
    2. Strips NTFS `:Zone.Identifier` (Mark of the Web) streams from bundled `.dll` / `.pyd` / `.exe` files extracted
       by Windows File Explorer from downloaded `.zip` releases (requires no Administrator privileges).
    """
    plat = platform_name if platform_name is not None else sys.platform
    frozen = bool(getattr(sys, "frozen", False)) if is_frozen is None else is_frozen
    host_exe = exe_path if exe_path is not None else Path(sys.executable)

    result: dict[str, Any] = {"config_path": None, "config_ready": False, "unblocked_count": 0}
    if plat != "win32":
        return result

    if frozen and host_exe.suffix.lower() == ".exe":
        cfg_path = Path(f"{host_exe}.config")
        result["config_path"] = str(cfg_path)
        if cfg_path.is_file():
            result["config_ready"] = True
        else:
            try:
                cfg_path.write_text(DOTNET_EXE_CONFIG_XML, encoding="utf-8")
                result["config_ready"] = True
            except OSError:
                result["config_ready"] = False

    roots: list[Path] = []
    if frozen:
        roots.append(host_exe.parent)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass))
    if extra_roots:
        roots.extend(extra_roots)

    delete_file_w = None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = getattr(ctypes, "windll", None)
        if kernel32 is not None:
            fn = kernel32.kernel32.DeleteFileW
            fn.argtypes = [wintypes.LPCWSTR]
            fn.restype = wintypes.BOOL
            delete_file_w = fn
    except Exception:
        delete_file_w = None

    seen_dirs: set[str] = set()
    unblocked = 0
    for root in roots:
        try:
            resolved_root = root.resolve()
        except OSError:
            resolved_root = root
        key = str(resolved_root).lower()
        if key in seen_dirs or not resolved_root.is_dir():
            continue
        seen_dirs.add(key)

        try:
            for dirpath, _dirnames, filenames in os.walk(resolved_root):
                base = Path(dirpath)
                for fname in filenames:
                    ext = os.path.splitext(fname)[1].lower()
                    if ext in _UNBLOCK_EXTENSIONS:
                        if _unblock_windows_file(base / fname, delete_file_w):
                            unblocked += 1
        except OSError:
            continue

    result["unblocked_count"] = unblocked
    return result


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
    """Locate preinstalled Microsoft Edge, Chrome, or Brave on Windows for frameless --app mode."""
    if sys.platform != "win32":
        return None
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    local_app = os.environ.get("LOCALAPPDATA", "")
    rel_paths = (
        ("Microsoft", "Edge", "Application", "msedge.exe"),
        ("Google", "Chrome", "Application", "chrome.exe"),
        ("BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
    )
    candidates: list[Path] = []
    for base in (pf86, pf, local_app):
        if not base:
            continue
        for rel in rel_paths:
            candidates.append(Path(base).joinpath(*rel))
    return next((c for c in candidates if c.is_file()), None)


def _run_browser_app_fallback(url: str) -> None:
    """
    Open AT Launcher in a standalone frameless Chromium `--app` window (or default browser) without
    starting a second `serve_forever()` loop or leaving orphan background processes on close.
    """
    app_browser = _find_edge_or_chrome_app_browser()
    if app_browser:
        local_base = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir())
        profile_dir = local_base / "ATLauncher" / "AppWindowProfile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen(
            [
                str(app_browser),
                f"--app={url}",
                "--window-size=1340,880",
                f"--user-data-dir={profile_dir}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-extensions",
            ]
        )
        proc.wait()
        return

    webbrowser.open(url)
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(  # type: ignore[attr-defined]
                None,
                "AT Launcher is running in your default web browser.\n\n"
                "Click OK when you finish using AT Launcher to shut down the local server cleanly.",
                "AT Launcher — Browser Mode",
                0x40,
            )
            return
        except Exception:
            pass
    threading.Event().wait()


def run_desktop_app(initial_game: str = "", ror2mm_uri: str = "", port: int = 0, nxm_uri: str = "") -> int:
    _set_app_user_model_id()
    prepare_windows_dotnet_runtime()
    ensure_windows_prerequisites(interactive=True)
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
                    "All files (*.*)",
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
    config_dir = ctx.storage.config_path.parent
    write_instance(config_dir, base_url, ctx.api_token)  # Later nxm:// clicks come here instead of a new window
    if nxm_uri:
        try:
            ctx.nexus.handle_nxm(nxm_uri)
        except Exception:  # noqa: BLE001 - shown in the window as an event
            pass
    params = []
    if initial_game:
        params.append(f"game={quote(initial_game)}")
    if ror2mm_uri:
        params.append(f"ror2mm={quote(ror2mm_uri)}")
    url = f"{base_url}/?{'&'.join(params)}" if params else base_url

    try:
        try:
            import webview  # type: ignore[import-not-found]
        except ImportError:
            _run_browser_app_fallback(url)
            return 0

        try:
            window = webview.create_window(
                "AT Launcher",
                url,
                width=1340,
                height=880,
                min_size=(980, 640),
                background_color=window_background_hex(ctx.storage.settings.theme_tone),
                text_select=True,
            )
            window_ref[0] = window
            ctx.updater.quit_app = window.destroy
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
        except Exception:
            window_ref[0] = None
            _run_browser_app_fallback(url)
    except KeyboardInterrupt:
        pass
    finally:
        clear_instance(config_dir, ctx.api_token)
        srv.shutdown()
        srv.server_close()
    return 0
