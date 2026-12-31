"""Native Linux Desktop Window for AT Launcher powered by Gtk 3.0 + WebKit2 4.1."""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, GLib, Gtk, WebKit2  # noqa: E402

from atlauncher_shared.instance import clear_instance, write_instance

from .server import ASSETS_ROOT, BackendContext, start_api_server  # noqa: E402
from atlauncher_shared.theme import window_background  # noqa: E402


class ATLauncherDesktopWindow(Gtk.Window):
    def __init__(self, url: str, tone: str = "graphite") -> None:
        super().__init__(title="AT Launcher")
        self.set_default_size(1340, 880)
        self.set_size_request(980, 640)
        self.set_position(Gtk.WindowPosition.CENTER)

        settings = Gtk.Settings.get_default()
        if settings:
            settings.set_property("gtk-application-prefer-dark-theme", True)

        logo_path = ASSETS_ROOT / "at_launcher_logo.svg"
        if logo_path.is_file():
            try:
                self.set_icon_from_file(str(logo_path))
            except Exception:
                pass

        # The theme's base color (Settings > Appearance), so the window never flashes another color on startup
        rgba = Gdk.RGBA()
        rgba.red, rgba.green, rgba.blue = window_background(tone)
        rgba.alpha = 1.0

        # The page is served from this computer: WebKit's big memory caches buy nothing here
        try:
            WebKit2.WebContext.get_default().set_cache_model(WebKit2.CacheModel.DOCUMENT_VIEWER)
        except Exception:
            pass

        self.webview = WebKit2.WebView()
        self.webview.set_background_color(rgba)

        wk_settings = self.webview.get_settings()
        wk_settings.set_enable_javascript(True)
        wk_settings.set_enable_smooth_scrolling(True)
        wk_settings.set_enable_write_console_messages_to_stdout(False)
        try:
            wk_settings.set_hardware_acceleration_policy(
                WebKit2.HardwareAccelerationPolicy.ON_DEMAND
            )
        except Exception:
            pass

        self.webview.connect("decide-policy", self._on_decide_policy)
        self.add(self.webview)
        self.webview.load_uri(url)

    def _on_decide_policy(
        self,
        webview: WebKit2.WebView,
        decision: WebKit2.PolicyDecision,
        decision_type: WebKit2.PolicyDecisionType,
    ) -> bool:
        if decision_type == WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION:
            nav_action = decision.get_navigation_action()
            req = nav_action.get_request() if nav_action else None
            uri = req.get_uri() if req else ""
            if uri and uri.startswith(("http://", "https://")):
                subprocess.Popen(["xdg-open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                decision.ignore()
                return True
        return False

    def open_file_dialog_sync(self, payload: dict[str, Any]) -> Optional[str]:
        """Thread-safe native GTK file/folder chooser invoked from HTTP worker threads."""
        done = threading.Event()
        result_holder: list[Optional[str]] = [None]

        def run_on_gtk() -> bool:
            try:
                mode = str(payload.get("mode") or "file")
                title = str(payload.get("title") or "Seleccionar")
                default_name = str(payload.get("default_name") or "")
                filter_spec = str(payload.get("filter") or "")

                if mode == "folder":
                    action = Gtk.FileChooserAction.SELECT_FOLDER
                elif mode == "save":
                    action = Gtk.FileChooserAction.SAVE
                else:
                    action = Gtk.FileChooserAction.OPEN

                dialog = Gtk.FileChooserNative.new(
                    title,
                    self,
                    action,
                    "Seleccionar",
                    "Cancelar",
                )
                if mode == "save":
                    dialog.set_do_overwrite_confirmation(True)
                    if default_name:
                        dialog.set_current_name(default_name)

                if filter_spec and mode != "folder":
                    # e.g. "Ejecutables (*.exe *.x86_64 *.AppImage *.sh)|*.exe *.x86_64 *.AppImage *.sh"
                    parts = filter_spec.split("|", 1)
                    flt = Gtk.FileFilter()
                    flt.set_name(parts[0].strip())
                    patterns = parts[1].split() if len(parts) == 2 else parts[0].split()
                    for pat in patterns:
                        flt.add_pattern(pat.strip())
                    dialog.add_filter(flt)

                    all_flt = Gtk.FileFilter()
                    all_flt.set_name("Todos los archivos")
                    all_flt.add_pattern("*")
                    dialog.add_filter(all_flt)

                resp = dialog.run()
                if resp == Gtk.ResponseType.ACCEPT:
                    result_holder[0] = dialog.get_filename()
                dialog.destroy()
            finally:
                done.set()
            return False

        GLib.idle_add(run_on_gtk)
        done.wait(timeout=180)
        return result_holder[0]


def run_desktop_app(
    initial_game: str = "",
    ror2mm_uri: str = "",
    port: int = 0,
    nxm_uri: str = "",
) -> int:
    window_ref: list[Optional[ATLauncherDesktopWindow]] = [None]

    def picker(payload: dict[str, Any]) -> Optional[str]:
        win = window_ref[0]
        if win is not None:
            return win.open_file_dialog_sync(payload)
        return None

    ctx = BackendContext(dialog_picker=picker)
    if initial_game:
        ctx.storage.settings.last_game = initial_game.strip().lower()
        ctx.storage.save_settings()

    srv, base_url = start_api_server(ctx, host="127.0.0.1", port=port, background=True)
    config_dir = ctx.storage.config_path.parent
    write_instance(config_dir, base_url, ctx.api_token)  # Later nxm:// clicks come here instead of a new window
    if nxm_uri:
        try:
            ctx.nexus.handle_nxm(nxm_uri)
        except Exception:  # noqa: BLE001 - shown in the window as an event
            pass
    target_url = base_url
    params = []
    if initial_game:
        params.append(f"game={quote(initial_game)}")
    if ror2mm_uri:
        params.append(f"ror2mm={quote(ror2mm_uri)}")
    if params:
        target_url = f"{base_url}/?{'&'.join(params)}"

    GLib.set_prgname("at-launcher")
    GLib.set_application_name("AT Launcher")

    win = ATLauncherDesktopWindow(target_url, ctx.storage.settings.theme_tone)
    window_ref[0] = win
    win.connect("destroy", lambda *_: Gtk.main_quit())
    ctx.updater.quit_app = lambda: GLib.idle_add(win.destroy)
    win.show_all()

    try:
        Gtk.main()
    finally:
        clear_instance(config_dir, ctx.api_token)
        srv.shutdown()
        srv.server_close()
    return 0
