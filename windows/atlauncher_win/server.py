"""Local multi-threaded HTTP API & static UI server for AT Launcher (Windows Edition).

Exposes the same REST contract as the Linux edition so the shared AT Launcher dark UI works unchanged.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import __version__
from .core.artwork import ArtworkManager
from .core.config_parser import list_config_files, parse_bepinex_cfg, save_bepinex_cfg_entries
from .core.doorstop_win import install_windows_integration, is_doorstop_deployed
from .core.installer import ModInstaller, parse_ror2mm_uri
from atlauncher_shared.game_entries import set_game_mod_loader, set_game_nexus_domain
from atlauncher_shared.drop_detect import clean_game_name
from atlauncher_shared.drop_files import UploadStore, handle_upload, inspect_dropped, resolve_dropped_file
from atlauncher_shared.sources.base import SourceUserError
from atlauncher_shared.game_import import extract_game, games_dir_for, managed_folder_to_delete
from atlauncher_shared.theme import normalize_accent, normalize_tone, tone_table
from atlauncher_shared.nexus_api import EventLog, NexusController, handle_nexus_get, handle_nexus_post
from atlauncher_shared.nexus_auth import NexusKeyStore
from atlauncher_shared.network import NetworkState, friendly_error, guard_session, is_connection_problem
from atlauncher_shared.loaders import get_loader, loader_choices, loader_for_package, normalize_loader_id, other_loader_name
from atlauncher_shared.loaders.folder import ModFolderLoader
from atlauncher_shared.logs import log_candidates, read_log
from atlauncher_shared.programs import NotAModError
from atlauncher_shared.routes import ONLINE_DETAIL, ONLINE_INSTALL, ONLINE_LIST, describe_sources, thunderstore_route_alias
from atlauncher_shared.service import OnlineModsService, handle_online_get, handle_online_install, prepare_modded_launch
from atlauncher_shared.sources import build_default_sources
from .core.launcher import GameLauncher, configure_bepinex_console, find_bepinex_preloader
from .core.storage import StorageManager
from .core.system_detect import (
    detect_and_hydrate_games,
    detect_system,
    find_game_executable,
    inspect_local_game_target,
)
from .core.thunderstore import ThunderstoreClient
from .games_catalog import BUILTIN_GAMES, get_catalog_and_custom_games, match_builtin_game, slugify
from .models import GameDef


def _resource_root() -> Path:
    """Support both source checkout and PyInstaller one-file/one-dir bundles."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


PROJECT_ROOT = _resource_root()
WEB_ROOT = PROJECT_ROOT / "atlauncher_win" / "web"
ASSETS_ROOT = PROJECT_ROOT / "assets"

MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def _format_bytes(num_bytes: int) -> str:
    if num_bytes <= 0:
        return "—"
    gb = num_bytes / (1024 ** 3)
    if gb >= 1.0:
        return f"{gb:.1f} GB"
    mb = num_bytes / (1024 ** 2)
    if mb >= 1.0:
        return f"{mb:.0f} MB"
    return f"{num_bytes / 1024:.0f} KB"


def _format_playtime(total_minutes: int) -> str:
    if total_minutes <= 0:
        return "0h 00m"
    h, m = divmod(total_minutes, 60)
    return f"{m}m" if h == 0 else f"{h}h {m:02d}m"


def _format_relative_date(ts: int) -> str:
    if ts <= 0:
        return "Sin sesiones"
    dt = datetime.fromtimestamp(ts)
    delta_days = (datetime.now().date() - dt.date()).days
    if delta_days <= 0:
        return "Hoy"
    if delta_days == 1:
        return "Ayer"
    return f"{dt.day} {MONTHS[dt.month - 1]} {dt.year}"


def register_nxm_handler() -> tuple[bool, str]:
    """Make nxm:// links (Nexus "Mod Manager Download") open AT Launcher, for the current user only."""
    if sys.platform != "win32":
        return False, "Solo disponible en Windows."
    if not getattr(sys, "frozen", False):
        return False, "Disponible en la versión instalada de AT Launcher (o marca la opción en el instalador)."
    import winreg

    exe = sys.executable
    base = r"Software\Classes\nxm"
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:Nexus Mods (AT Launcher)")
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base + r"\DefaultIcon") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f'"{exe}",0')
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base + r"\shell\open\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f'"{exe}" "%1"')
    except OSError as exc:
        return False, f"No se pudo registrar nxm:// ({exc.strerror or exc})."
    return True, "Los enlaces nxm:// de Nexus Mods se abrirán con AT Launcher"


def open_in_explorer(target: str, data_dir: Optional[Path] = None) -> bool:
    if target.startswith(("http://", "https://")):
        if sys.platform == "win32":
            os.startfile(target)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    p = Path(target).expanduser()
    if p.is_file() or (not p.exists() and p.suffix):
        p = p.parent
    if data_dir is not None:
        try:
            if data_dir.resolve() in p.resolve().parents or p.resolve() == data_dir.resolve():
                p.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    if not p.is_dir():
        return False
    if sys.platform == "win32":
        os.startfile(str(p))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


def _uses_bepinex(game: GameDef) -> bool:
    return get_loader(game.mod_loader).id.startswith("bepinex")


def _rt_label(loader) -> str:
    return "BepInEx" if loader.id.startswith("bepinex") else (loader.runtime_display_name or loader.display_name)


def _builtin_loader(slug: str) -> str:
    return next((bg.mod_loader for bg in BUILTIN_GAMES if bg.slug == slug), "")


def remap_after_loader_change(ctx, slug: str, loader_id: str) -> dict:
    """Move the game's mods to the layout of its new loader (see GameInstaller.remap_mods_for_loader).

    The loader comes from the request: the game objects still carry the old one until the state is rebuilt."""
    game = ctx.get_game(slug)
    new_id = normalize_loader_id(loader_id)
    if game is None or not new_id or not get_loader(new_id).adopts_other_layouts:
        return {}
    if not any(
        other_loader_name(m.loader, new_id)
        for prof in ctx.storage.list_profiles(slug)
        for m in ctx.storage.load_installed_mods(slug, prof)
    ):
        return {"remapped": [], "remap_left": []}
    ctx.set_progress(True, "Reubicando mods para el nuevo cargador...")
    try:
        moved, left = ctx.installer.remap_mods_for_loader(game, new_id, lambda m: ctx.set_progress(True, m))
    finally:
        ctx.set_progress(False, "")
    return {"remapped": moved, "remap_left": left}


class BackendContext:
    def __init__(
        self,
        dialog_picker: Optional[Callable[[dict[str, Any]], Optional[str]]] = None,
        system_override=None,
        config_path: Optional[Path] = None,
    ) -> None:
        self.lock = threading.RLock()
        self.system = system_override or detect_system()
        self.storage = StorageManager(self.system, config_path=config_path)
        self.artwork = ArtworkManager(self.system, self.storage)
        self.ts_client = ThunderstoreClient(self.storage)
        # Every web request goes through one guard: offline mode, and whether the internet is reachable
        self.network = NetworkState(lambda: self.storage.settings.offline_mode)
        guard_session(self.ts_client.session, self.network)  # Also every online source's session
        guard_session(self.artwork.session, self.network)
        self.installer = ModInstaller(self.storage, self.ts_client)
        self.launcher = GameLauncher(self.system, self.storage)
        self.nexus_keys = NexusKeyStore(self.storage.config_path.parent)
        self.online = OnlineModsService(
            self.storage,
            self.installer,
            build_default_sources(
                self.ts_client.session,
                self.storage.cache_dir,
                self.storage.downloads_cache_dir,
                nexus_keys=self.nexus_keys,
                app_version=__version__,
            ),
            self.set_progress,
            game_dir_fn=lambda g: self.launcher.resolve_game_dir(g),
        )
        self.events = EventLog()
        self.nexus = NexusController(
            self.nexus_keys, self.online.sources["nexus"], self.online, lambda: list(self.games), self.events,  # type: ignore[arg-type]
            entry_fn=lambda slug: next((e for e in self.storage.settings.custom_games if e.get("slug") == slug), {}),
        )
        self.dialog_picker = dialog_picker
        self.api_token = secrets.token_urlsafe(24)

        self._disk_size_cache: dict[str, tuple[float, int]] = {}
        self._art_version: dict[str, int] = {}
        self._progress_lock = threading.Lock()
        # Files dropped on the window and streamed here (POST /api/upload); leftovers from a crash are cleared
        self.uploads = UploadStore(self.storage.cache_dir / "uploads")
        self.uploads.clear()
        self._progress_active = False
        self._progress_text = ""
        self.games: list[GameDef] = []
        self.refresh_games()

        def _warm_communities() -> None:
            if self.ts_client.get_communities_index(allow_network=True):
                self.refresh_games()

        threading.Thread(target=_warm_communities, daemon=True).start()

    # ---- progress ----
    def set_progress(self, active: bool, text: str = "") -> None:
        with self._progress_lock:
            self._progress_active = active
            self._progress_text = text

    def get_progress(self) -> dict[str, Any]:
        with self._progress_lock:
            return {"active": self._progress_active, "message": self._progress_text}

    def bump_art_version(self, slug: str) -> None:
        self._art_version[slug] = int(time.time() * 1000)

    def is_explicitly_unlinked(self, slug: str) -> bool:
        clean = slug.strip().lower()
        return any(
            isinstance(cg, dict) and str(cg.get("slug", "")).lower() == clean and bool(cg.get("thunderstore_unlinked"))
            for cg in self.storage.settings.custom_games
        )

    def auto_resolve_thunderstore_slug(self, game: GameDef, allow_network: bool = True) -> bool:
        if game.has_thunderstore or self.is_explicitly_unlinked(game.slug) or not _uses_bepinex(game):
            return game.has_thunderstore
        comm = self.ts_client.match_community(
            name=game.name,
            slug_hint=game.slug,
            folder_hint=game.steam_folder_name,
            exe_hint=game.exe_path,
            allow_network=allow_network,
        )
        if not comm:
            return False
        resolved = comm["identifier"]
        with self.lock:
            game.thunderstore_slug = resolved
            changed_settings = False
            for cg in self.storage.settings.custom_games:
                if isinstance(cg, dict) and str(cg.get("slug", "")).lower() == game.slug and not cg.get("thunderstore_slug"):
                    cg["thunderstore_slug"] = resolved
                    changed_settings = True
            if changed_settings:
                self.storage.save_settings()
        return True

    # ---- games ----
    def refresh_games(self) -> list[GameDef]:
        with self.lock:
            explicit_unlinked = {
                str(cg.get("slug", "")).lower()
                for cg in self.storage.settings.custom_games
                if isinstance(cg, dict) and bool(cg.get("thunderstore_unlinked"))
            }
            base = get_catalog_and_custom_games(self.storage.settings.custom_games)
            self.games = detect_and_hydrate_games(self.system, base, self.storage.settings.game_overrides)
            for g in self.games:
                # Thunderstore mods need BepInEx: never guess a community for games modded another way
                if not g.thunderstore_slug and g.slug not in explicit_unlinked and _uses_bepinex(g):
                    comm = self.ts_client.match_community(
                        name=g.name,
                        slug_hint=g.slug,
                        folder_hint=g.steam_folder_name,
                        exe_hint=g.exe_path,
                        allow_network=False,
                    )
                    if comm:
                        g.thunderstore_slug = comm["identifier"]
            return self.games

    def get_game(self, slug: str) -> Optional[GameDef]:
        clean = slug.strip().lower()
        return next((g for g in self.games if g.slug == clean), None)

    def get_library_games(self) -> list[GameDef]:
        hidden = set(self.storage.settings.hidden_games)
        added = set(self.storage.settings.added_catalog_slugs)
        return [
            g for g in self.games
            if g.slug not in hidden and (g.is_installed or g.is_custom or g.is_standalone_local or g.slug in added)
        ]

    def _dir_size(self, path_str: Optional[str]) -> tuple[int, str]:
        if not path_str or not Path(path_str).is_dir():
            return 0, "—"
        p = Path(path_str)
        try:
            mtime = p.stat().st_mtime
        except OSError:
            return 0, "—"
        dt = datetime.fromtimestamp(mtime)
        updated = f"{dt.day} {MONTHS[dt.month - 1]} {dt.year}"
        cached = self._disk_size_cache.get(path_str)
        if cached and cached[0] == mtime:
            return cached[1], updated
        total, count = 0, 0
        for root, _, files in os.walk(p):
            for fn in files:
                count += 1
                if count > 25000:
                    break
                try:
                    total += os.path.getsize(os.path.join(root, fn))
                except OSError:
                    pass
            if count > 25000:
                break
        self._disk_size_cache[path_str] = (mtime, total)
        return total, updated

    def serialize_game(self, game: GameDef) -> dict[str, Any]:
        ov = self.storage.settings.get_game_override(game.slug)
        prof = self.storage.get_active_profile(game.slug)
        mods = self.storage.load_installed_mods(game.slug, prof)
        bep = next((m for m in mods if m.is_bepinex_pack), None)
        pdir = self.storage.profile_dir(game.slug, prof)
        loader = get_loader(game.mod_loader)
        mod_folder = loader.target if isinstance(loader, ModFolderLoader) else ""
        # "ready" means BepInEx's preloader for BepInEx, and the loader runtime in the profile for the others
        preloader = find_bepinex_preloader(pdir) if loader.id.startswith("bepinex") else loader.runtime_entry(pdir)
        resolved_dir = self.launcher.resolve_game_dir(game)
        size_dir = ov.game_dir or game.detected_install_dir or (str(resolved_dir) if resolved_dir else None)
        install_dir = str(resolved_dir) if resolved_dir else (ov.game_dir or game.detected_install_dir)
        exe_file = (
            Path(ov.exe_path)
            if (ov.exe_path and Path(ov.exe_path).is_file())
            else (find_game_executable(install_dir, game) if install_dir else (Path(game.exe_path) if game.exe_path else None))
        )
        disk_bytes, updated = self._dir_size(size_dir)
        total_min = game.steam_playtime_minutes + ov.playtime_seconds // 60
        last_ts = max(game.steam_last_played, ov.last_played_ts)
        is_local = game.is_standalone_local

        parts = ["Win64"]
        parts.append("Local" if is_local else (f"Steam #{game.steam_appid}" if game.steam_appid else "Steam"))
        if mods:
            parts.append(f"{len(mods)} mod{'s' if len(mods) != 1 else ''}")

        art_v = self._art_version.get(game.slug, 1)
        doorstop_ok = is_doorstop_deployed(install_dir)
        return {
            "slug": game.slug,
            "name": game.name,
            "thunderstore_slug": game.effective_ts_slug,
            "has_thunderstore": game.has_thunderstore,
            "bepinex_pack_name": game.bepinex_pack_name,
            "steam_appid": game.steam_appid or "",
            "artwork_appid": game.artwork_appid or ov.resolved_artwork_appid or "",
            "steam_id_label": "Local" if is_local else (f"#{game.steam_appid}" if game.steam_appid else "—"),
            "origin": "local" if is_local else "steam",
            "origin_label": "Local (Ejecutable)" if is_local else "Steam",
            "is_local_only": is_local,
            "is_custom": bool(game.is_custom),
            "is_installed": bool(game.is_installed),
            "is_favorite": game.slug in self.storage.settings.favorite_games,
            "is_windows_game": True,
            "runner": "native",
            "proton_name": "",
            "platform_label": "Windows (Directo .exe)" if is_local else "Windows (Steam)",
            "mod_loader": get_loader(game.mod_loader).id,
            "mod_loader_label": get_loader(game.mod_loader).display_name,
            "mod_loader_runtime_label": get_loader(game.mod_loader).runtime_display_name,
            "loader_log_name": get_loader(game.mod_loader).log_name,  # The Logs tab's first source
            "mod_folder": mod_folder,  # folder:<path> and SRML: the game folder the mods are copied into
            "mod_loader_choices": loader_choices(get_loader(game.mod_loader).id, _builtin_loader(game.slug)),
            "online_sources": describe_sources(self.online.available_sources(game)),
            "nexus_domain": game.nexus_domain,
            # Unzipped by AT Launcher from a dropped archive: removing it can delete its folder too
            "managed_install": any(
                c.get("slug") == game.slug and c.get("managed_install") for c in self.storage.settings.custom_games
            ),
            "card_subtitle": " • ".join(parts),
            "install_dir": install_dir or "",
            "exe_path": str(exe_file) if exe_file else (ov.exe_path or game.exe_path or ""),
            "compatdata_dir": "",
            "user_reg_path": "",
            "winhttp_active": doorstop_ok,
            "preloader_ready": preloader is not None,
            "runtime_auto_install": bool(loader.runtime_ref),  # The runtime installs itself on a modded launch
            "preloader_path": str(preloader) if preloader else "",
            "active_profile": prof,
            "profile_dir": str(pdir),
            "profiles": self.storage.list_profiles(game.slug),
            "mods_count": len(mods),
            "active_mods_count": sum(1 for m in mods if m.enabled),
            "ts_mods_count": self.ts_client.get_cached_package_count(game),
            "bepinex_version": loader.display_name if mod_folder else (
                f"{_rt_label(loader)} {bep.version}" if bep else (f"{_rt_label(loader)} listo" if preloader else f"Sin {_rt_label(loader)}")
            ),
            "disk_size_bytes": disk_bytes,
            "disk_size_label": _format_bytes(disk_bytes),
            "updated_label": updated,
            "playtime_minutes": total_min,
            "playtime_label": _format_playtime(total_min),
            "last_played_ts": last_ts,
            "last_played_label": _format_relative_date(last_ts),
            "launch_mode": self.launcher.resolve_launch_mode(game),
            "extra_launch_args": ov.extra_launch_args,
            "auto_fix_winhttp": True,
            "bepinex_console": ov.bepinex_console,
            "custom_cover_path": ov.custom_cover_path or game.custom_cover_path or "",
            "custom_banner_path": ov.custom_banner_path or game.custom_banner_path or "",
            "cover_url": f"/api/artwork/{game.slug}/cover?v={art_v}",
            "hero_url": f"/api/artwork/{game.slug}/hero?v={art_v}",
            "icon_url": f"/api/artwork/{game.slug}/icon?v={art_v}",
            "logo_url": f"/api/artwork/{game.slug}/logo?v={art_v}",
        }

    def serialize_system_state(self) -> dict[str, Any]:
        st = self.system.primary_steam
        steam_label = "Steam" if st else "Sin Steam"
        return {
            "version": __version__,
            "platform": "windows",
            "os_name": self.system.os_name,
            "kernel_arch": f"{self.system.os_build} ({self.system.arch})",
            "desktop_session": f"Windows Desktop • {self.system.arch}",
            "banner_pill": f"{self.system.os_name} • {steam_label}",
            "steam_label": steam_label,
            "steam_detail": "Steam detectado vía Registro de Windows" if st else "No detectado (modo juegos locales activo)",
            "steam_root": st.root_path if st else "",
            "steam_executable": self.storage.settings.steam_executable or (st.executable if st else ""),
            "steam_libraries": st.library_paths if st else [],
            "proton_versions": [],
            "proton_versions_label": "No aplica en Windows (ejecución nativa)",
            "wine_executable": "",
            "data_dir": str(self.storage.data_dir),
            "is_snap_steam": False,
            "r2modman_data_dir": self.system.r2modman_data_dir,
            "mcp": None,  # The MCP server and deep diagnostics are Linux-only for now
        }

    def build_full_state(self) -> dict[str, Any]:
        with self.lock:
            self.refresh_games()
            games = [self.serialize_game(g) for g in self.get_library_games()]
            sel = self.storage.settings.default_game or self.storage.settings.last_game
            if not any(g["slug"] == sel for g in games):
                sel = games[0]["slug"] if games else ""
            return {
                "system": self.serialize_system_state(),
                "nexus": self.nexus.account_state(),
                "network": self.network.to_api(),
                "settings": {
                    "default_launch_mode": self.storage.settings.default_launch_mode,
                    "default_game": self.storage.settings.default_game,
                    "last_game": self.storage.settings.last_game,
                    "selected_game": sel,
                    "library_view_mode": self.storage.settings.library_view_mode,
                    "language": self.storage.settings.language,
                    "auto_fix_winhttp": True,
                    "show_nsfw": self.storage.settings.show_nsfw,
                    "show_deprecated": self.storage.settings.show_deprecated,
                    "offline_mode": self.storage.settings.offline_mode,
                    "theme_accent": normalize_accent(self.storage.settings.theme_accent),
                    "theme_tone": normalize_tone(self.storage.settings.theme_tone),
                    "theme_tones": tone_table(),
                    "games_dir": str(games_dir_for(self.storage.settings.games_dir)),
                    "steam_executable": self.storage.settings.steam_executable
                    or (self.system.primary_steam.executable if self.system.primary_steam else r"C:\Program Files (x86)\Steam\steam.exe"),
                },
                "games": games,
                "catalog": [
                    {
                        "slug": bg.slug,
                        "name": bg.name,
                        "thunderstore_slug": bg.thunderstore_slug,
                        "steam_appid": bg.steam_appid or "",
                        "exe_name": bg.exe_names[0] if bg.exe_names else "",
                        "bepinex_pack_name": bg.bepinex_pack_name,
                    }
                    for bg in BUILTIN_GAMES
                ],
            }

    def pick_native_file(self, payload: dict[str, Any]) -> Optional[str]:
        if self.dialog_picker is not None:
            return self.dialog_picker(payload)
        return tk_file_dialog(payload)


def tk_file_dialog(payload: dict[str, Any]) -> Optional[str]:
    """Fallback native Windows file dialog via tkinter (bundled with python.org installers)."""
    try:
        import tkinter as tk
        from tkinter import filedialog
    except Exception:
        return None
    mode = str(payload.get("mode") or "file")
    title = str(payload.get("title") or "AT Launcher")
    filter_spec = str(payload.get("filter") or "")
    filetypes: list[tuple[str, str]] = []
    if filter_spec and "|" in filter_spec:
        label, pats = filter_spec.split("|", 1)
        filetypes.append((label.strip(), pats.strip()))
    filetypes.append(("Todos los archivos", "*.*"))

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        if mode == "folder":
            res = filedialog.askdirectory(title=title, parent=root)
        elif mode == "save":
            res = filedialog.asksaveasfilename(
                title=title, parent=root, initialfile=str(payload.get("default_name") or ""), filetypes=filetypes
            )
        else:
            res = filedialog.askopenfilename(title=title, parent=root, filetypes=filetypes)
    finally:
        root.destroy()
    return str(Path(res)) if res else None


class ATLauncherRequestHandler(BaseHTTPRequestHandler):
    server_version = f"ATLauncherWin/{__version__}"

    @property
    def ctx(self) -> BackendContext:
        return self.server.ctx  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _json(self, data: Any, status: int = 200) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _bytes(self, raw: bytes, ctype: str, cache: str = "public, max-age=600", extra: Optional[dict[str, str]] = None) -> None:
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", cache)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def _game_or_404(self, slug: str) -> Optional[GameDef]:
        g = self.ctx.get_game(slug)
        if not g:
            self._json({"error": f"Juego no encontrado: {slug}"}, 404)
        return g

    # ------------------------------ GET ------------------------------
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        qs = parse_qs(parsed.query)
        q = lambda k, d="": (qs.get(k) or [d])[0].strip()  # noqa: E731
        path = thunderstore_route_alias(path, q("source"))
        ctx = self.ctx
        try:
            nexus_res = handle_nexus_get(ctx.nexus, path, {k: v[0] for k, v in qs.items()})
            if nexus_res is not None:
                return self._json(nexus_res[1], nexus_res[0])
            if path in ("/", "/index.html"):
                html_txt = (WEB_ROOT / "index.html").read_text(encoding="utf-8")
                token_meta = f'<meta name="at-api-token" content="{ctx.api_token}">\n</head>'
                html_txt = html_txt.replace("</head>", token_meta, 1)
                return self._bytes(html_txt.encode("utf-8"), "text/html; charset=utf-8", "no-store")
            if path == "/app.js":
                return self._bytes((WEB_ROOT / "app.js").read_bytes(), "application/javascript; charset=utf-8", "no-store")
            if path == "/app.css":  # Prebuilt Tailwind stylesheet (packaging/build_css.sh)
                return self._bytes((WEB_ROOT / "app.css").read_bytes(), "text/css; charset=utf-8", "no-store")
            if path == "/i18n.js":
                return self._bytes((WEB_ROOT / "i18n.js").read_bytes(), "application/javascript; charset=utf-8", "no-store")
            if path.startswith("/assets/"):
                target = (ASSETS_ROOT / path[len("/assets/"):]).resolve()
                if ASSETS_ROOT.resolve() in target.parents and target.is_file():
                    return self._bytes(target.read_bytes(), mimetypes.guess_type(str(target))[0] or "application/octet-stream")
                return self._json({"error": "Asset not found"}, 404)

            if path == "/api/state":
                return self._json(ctx.build_full_state())
            if path == "/api/progress":
                return self._json(ctx.get_progress())

            if path.startswith("/api/artwork/"):
                parts = [p for p in path.split("/") if p]
                if len(parts) >= 4:
                    slug, kind = parts[2], parts[3]
                    if kind not in ("cover", "hero", "icon", "logo"):
                        kind = "cover"
                    game = ctx.get_game(slug) or match_builtin_game(ts_slug=slug) or GameDef(slug=slug, name=slug)
                    img, mime = ctx.artwork.resolve_artwork(game, kind)
                    if kind == "logo" and not img:
                        self.send_response(404)
                        self.end_headers()
                        return
                    return self._bytes(img, mime)

            if path == "/api/artwork-preview":
                local_path, appid, title, kind = q("path"), q("appid"), q("title"), q("kind", "cover")
                if local_path:
                    p = Path(local_path).expanduser()
                    allowed_exts = {".png", ".jpg", ".jpeg", ".webp", ".svg", ".ico", ".bmp"}
                    if p.is_file() and p.suffix.lower() in allowed_exts and p.stat().st_size <= 25 * 1024 * 1024:
                        return self._bytes(p.read_bytes(), ctx.artwork._guess_mime(p), "no-store")
                tmp_game = GameDef(slug=f"_preview_{slugify(title or appid or 'game')}", name=title or "Vista previa",
                                   artwork_appid=appid or None, origin="local")
                img, mime = ctx.artwork.resolve_artwork(tmp_game, kind)
                return self._bytes(img, mime, "public, max-age=120")

            if path == "/api/mod-icon":
                res = ctx.ts_client.get_icon_bytes(q("url"))
                if res:
                    return self._bytes(res[0], res[1], "public, max-age=86400")
                self.send_response(404)
                self.end_headers()
                return

            if path == "/api/mods":
                game = self._game_or_404(q("game"))
                if not game:
                    return
                prof = ctx.storage.get_active_profile(game.slug)
                mods = ctx.storage.load_installed_mods(game.slug, prof)
                ctx.online.refresh_nexus_soon(game)  # New Nexus files show up on the next load
                updates: dict[str, str] = {}
                if game.has_thunderstore and ctx.ts_client.get_cached_package_count(game) is not None:
                    try:
                        pkgs = ctx.ts_client.get_packages(game)
                        updates = {k.lower(): v.version_number for k, v in ctx.installer.find_available_updates(mods, pkgs).items()}
                    except Exception:
                        pass
                update_links: dict[str, str] = {}
                try:
                    updates.update(ctx.online.available_updates(game, mods))
                    update_links = ctx.online.update_links(game, mods)
                except Exception:
                    pass
                out = []
                for m in mods:
                    d = m.to_dict()
                    d["latest_version"] = updates.get(m.full_name.lower(), "")
                    d["has_update"] = bool(d["latest_version"])
                    d["update_url"] = update_links.get(m.full_name.lower(), "")
                    d["proxied_icon_url"] = f"/api/mod-icon?url={quote(m.icon_url, safe='')}" if m.icon_url else ""
                    d["other_loader"] = other_loader_name(m.loader, game.mod_loader)  # Installed for another loader
                    # A loader package (lovely, a BepInExPack...) the game doesn't use the way it's installed: "Use as loader"
                    as_loader = loader_for_package(m.full_name, m.is_bepinex_pack)
                    game_loader = get_loader(game.mod_loader).id
                    if as_loader and (as_loader != game_loader or d["other_loader"]):
                        d["as_loader"] = {"id": as_loader, "name": get_loader(as_loader).display_name}
                    # Placed for another loader, and the game's loader can take it over (lovely): "Move"
                    d["can_move"] = bool(d["other_loader"]) and get_loader(game.mod_loader).adopts_other_layouts
                    out.append(d)
                return self._json({
                    "game": game.slug, "profile": prof, "mods": out, "total": len(out),
                    "active": sum(1 for m in mods if m.enabled), "inactive": sum(1 for m in mods if not m.enabled),
                    "updates_count": len(updates),
                })

            if path in (ONLINE_LIST, ONLINE_DETAIL):
                status, payload = handle_online_get(ctx.online, ctx.get_game(q("game")), path, {k: v[0] for k, v in qs.items()})
                return self._json(payload, status)

            if path == "/api/network":
                return self._json(ctx.network.to_api())

            if path == "/api/thunderstore/packages":
                game = self._game_or_404(q("game"))
                if not game:
                    return
                if not game.has_thunderstore:
                    ctx.auto_resolve_thunderstore_slug(game, allow_network=True)
                if not game.has_thunderstore:
                    return self._json({"has_thunderstore": False, "thunderstore_slug": "", "packages": [], "categories": [],
                                       "total": 0, "total_catalog": 0, "page": 1, "total_pages": 1,
                                       # Without internet the community list may be missing: "unknown", not "no"
                                       "offline": not ctx.network.online, "network": ctx.network.to_api()})
                pkgs = ctx.ts_client.get_packages(game, force_refresh=q("refresh") == "1")
                search_q, sort_by, category = q("search").lower(), q("sort", "downloads"), q("category", "all")
                inc_dep, inc_nsfw = q("deprecated") == "1", q("nsfw") == "1"
                page = max(1, int(q("page", "1") or 1))
                per_page = max(10, min(100, int(q("per_page", "25") or 25)))
                prof = ctx.storage.get_active_profile(game.slug)
                installed = {m.full_name.lower(): m for m in ctx.storage.load_installed_mods(game.slug, prof)}
                cats: set[str] = set()
                filtered = []
                for p in pkgs:
                    cats.update(p.categories)
                    if (p.is_deprecated and not inc_dep) or (p.has_nsfw_content and not inc_nsfw):
                        continue
                    if category != "all" and not any(c.lower() == category.lower() for c in p.categories):
                        continue
                    if search_q and search_q not in f"{p.name} {p.owner} {p.description}".lower():
                        continue
                    filtered.append(p)
                if sort_by == "rating":
                    filtered.sort(key=lambda x: (x.is_pinned, x.rating_score, x.total_downloads), reverse=True)
                elif sort_by == "name":
                    filtered.sort(key=lambda x: (not x.is_pinned, x.name.lower()))
                elif sort_by == "updated":
                    filtered.sort(key=lambda x: (x.is_pinned, x.date_updated), reverse=True)
                else:
                    filtered.sort(key=lambda x: (x.is_pinned, x.total_downloads), reverse=True)
                total = len(filtered)
                total_pages = max(1, (total + per_page - 1) // per_page)
                page = min(page, total_pages)
                start = (page - 1) * per_page
                items = []
                for p in filtered[start:start + per_page]:
                    inst = installed.get(p.full_name.lower())
                    items.append({
                        "full_name": p.full_name, "name": p.name, "owner": p.owner, "version": p.latest.version_number,
                        "description": p.description, "downloads": p.total_downloads, "rating": p.rating_score,
                        "date_updated": (p.date_updated or "")[:10], "categories": p.categories, "is_pinned": p.is_pinned,
                        "is_deprecated": p.is_deprecated, "has_nsfw": p.has_nsfw_content, "icon_url": p.icon,
                        "package_url": p.package_url, "dependencies": p.latest.dependencies,
                        "installed": inst is not None, "installed_version": inst.version if inst else "",
                        "has_update": bool(inst and not inst.is_local and p.latest.version_tuple > inst.version_tuple),
                    })
                return self._json({
                    "has_thunderstore": True, "thunderstore_slug": game.effective_ts_slug, "packages": items,
                    "categories": sorted(cats), "total": total, "total_catalog": len(pkgs), "page": page,
                    "per_page": per_page, "start_index": start + 1 if total else 0,
                    "end_index": min(start + per_page, total), "total_pages": total_pages,
                    "saved_at": ctx.ts_client.saved_list_at.get(game.effective_ts_slug),  # Set: a saved copy
                    "network": ctx.network.to_api(),
                })

            if path == "/api/thunderstore/package-detail":
                game = ctx.get_game(q("game"))
                if not game or not game.has_thunderstore:
                    return self._json({"error": "Comunidad no disponible"}, 404)
                fname = q("full_name").lower()
                pkg = next((p for p in ctx.ts_client.get_packages(game) if p.full_name.lower() == fname), None)
                if not pkg:
                    return self._json({"error": "Mod no encontrado"}, 404)
                return self._json({
                    "full_name": pkg.full_name, "name": pkg.name, "owner": pkg.owner, "package_url": pkg.package_url,
                    "donation_link": pkg.donation_link or "", "categories": pkg.categories, "rating": pkg.rating_score,
                    "total_downloads": pkg.total_downloads, "icon_url": pkg.icon,
                    "versions": [{
                        "version_number": v.version_number, "description": v.description, "downloads": v.downloads,
                        "date_created": (v.date_created or "")[:10], "file_size_label": _format_bytes(v.file_size),
                        "dependencies": v.dependencies,
                    } for v in pkg.versions[:20]],
                })

            if path == "/api/thunderstore/communities":
                return self._json({"communities": ctx.ts_client.search_communities(q("q"), limit=25)})

            if path == "/api/configs":
                game = self._game_or_404(q("game"))
                if not game:
                    return
                pdir = ctx.storage.profile_dir(game.slug, ctx.storage.get_active_profile(game.slug))
                cfg_root = pdir / "BepInEx" / "config"
                return self._json({"files": [p.relative_to(cfg_root).as_posix() for p in list_config_files(pdir)],
                                   "config_dir": str(cfg_root)})

            if path == "/api/configs/read":
                game = ctx.get_game(q("game"))
                rel = q("file")
                if not game or not rel:
                    return self._json({"error": "Parámetros inválidos"}, 400)
                cfg_root = (ctx.storage.profile_dir(game.slug, ctx.storage.get_active_profile(game.slug)) / "BepInEx" / "config").resolve()
                target = (cfg_root / rel).resolve()
                if cfg_root not in target.parents or not target.is_file():
                    return self._json({"error": "Archivo de configuración no encontrado"}, 404)
                parsed_cfg = parse_bepinex_cfg(target) if target.suffix.lower() in (".cfg", ".ini") else None
                return self._json({
                    "file": rel, "is_structured": bool(parsed_cfg and parsed_cfg.entries),
                    "sections": parsed_cfg.sections if parsed_cfg else [],
                    "entries": [e.to_dict() for e in parsed_cfg.entries] if parsed_cfg else [],
                    "raw_text": target.read_text(encoding="utf-8", errors="replace"),
                })

            if path == "/api/logs":
                game = self._game_or_404(q("game"))
                if not game:
                    return
                source = q("source", "logoutput")
                pdir = ctx.storage.profile_dir(game.slug, ctx.storage.get_active_profile(game.slug))
                gdir = ctx.launcher.resolve_game_dir(game)
                loader = get_loader(game.mod_loader)
                cands = log_candidates(loader, source, pdir, gdir, ctx.storage.logs_dir / f"process-{game.slug}.log")
                return self._json({"source": source, **read_log(cands, game.name, loader.display_name)})

            if path == "/api/profiles/export-r2z":
                game = self._game_or_404(q("game"))
                if not game:
                    return
                prof = ctx.storage.get_active_profile(game.slug)
                safe_prof = re.sub(r"[^A-Za-z0-9_.-]+", "_", prof)
                return self._bytes(ctx.installer.export_profile_r2z(game.slug, prof), "application/zip", "no-store",
                                   {"Content-Disposition": f'attachment; filename="{game.slug}-{safe_prof}.r2z"'})

            return self._json({"error": f"Ruta no encontrada: {path}"}, 404)
        except Exception as exc:
            if is_connection_problem(exc):  # No internet, or offline mode: one clear message, no URL
                return self._json({"error": friendly_error(exc), "offline": True, "network": ctx.network.to_api()}, 503)
            return self._json({"error": str(exc)}, 500)

    def _is_trusted_local_origin(self) -> bool:
        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            host = (urlparse(origin).hostname or "").lower()
            if host not in ("127.0.0.1", "localhost"):
                return False
        host_hdr = (self.headers.get("Host") or "").split(":", 1)[0].strip().lower()
        if host_hdr and host_hdr not in ("127.0.0.1", "localhost"):
            return False
        sent_token = (self.headers.get("X-AT-Token") or "").strip()
        if not sent_token or not secrets.compare_digest(sent_token, self.ctx.api_token):
            return False
        return True

    # ------------------------------ POST ------------------------------
    def do_POST(self) -> None:
        if not self._is_trusted_local_origin():
            return self._json({"error": "Origen no autorizado"}, 403)
        path = unquote(urlparse(self.path).path)
        ctx = self.ctx
        try:
            if path == "/api/upload":  # The body is the dropped file itself, streamed to disk (never JSON)
                status, payload = handle_upload(self.headers, self.rfile, ctx.uploads)
                return self._json(payload, status)
            body = self._body()
            s = lambda k, d="": str(body.get(k) or d).strip()  # noqa: E731
            path = thunderstore_route_alias(path, s("source"))
            nexus_res = handle_nexus_post(ctx.nexus, path, body)
            if nexus_res is not None:
                return self._json(nexus_res[1], nexus_res[0])
            if path == "/api/nexus/register-nxm":
                ok, msg = register_nxm_handler()
                return self._json({"ok": True, "message": msg} if ok else {"error": msg}, 200 if ok else 400)

            if path == "/api/dialog/pick":
                return self._json({"path": ctx.pick_native_file(body) or ""})

            if path == "/api/open-path":
                if not s("target"):
                    return self._json({"error": "Ruta vacía"}, 400)
                if not open_in_explorer(s("target"), ctx.storage.data_dir):
                    return self._json({"error": "La carpeta no existe"}, 404)
                return self._json({"ok": True})

            if path == "/api/games/inspect-local":
                if not s("path"):
                    return self._json({"error": "Selecciona un .exe o carpeta."}, 400)
                info = inspect_local_game_target(s("path"))
                if not info.get("thunderstore_slug"):
                    comm = ctx.ts_client.match_community(
                        name=info.get("name", ""),
                        exe_hint=info.get("exe_name", ""),
                        allow_network=True,
                    )
                    if comm:
                        info["thunderstore_slug"] = comm["identifier"]
                        if comm.get("name"):
                            info["name"] = comm["name"]
                info.update({"is_windows": True, "runner": "native"})
                return self._json(info)

            if path == "/api/drop/inspect":
                try:
                    info = inspect_dropped(resolve_dropped_file(body, ctx.uploads))
                except SourceUserError as exc:
                    return self._json({"error": str(exc)}, 400)
                return self._json({"ok": True, **info})

            if path == "/api/drop/discard":
                ctx.uploads.discard(s("upload_id"))
                return self._json({"ok": True})

            if path == "/api/games/import-archive":
                try:
                    src = resolve_dropped_file(body, ctx.uploads)
                except SourceUserError as exc:
                    return self._json({"error": str(exc)}, 400)
                name = s("name") or clean_game_name(src.name)
                last_pct = [-1]

                def _unzip_progress(done: int, total: int) -> None:
                    pct = int(done * 100 / total) if total else 0
                    if pct != last_pct[0]:
                        last_pct[0] = pct
                        ctx.set_progress(True, f"Descomprimiendo {name}… {pct}%")

                ctx.set_progress(True, f"Descomprimiendo {name}…")
                try:
                    dest = extract_game(src, games_dir_for(ctx.storage.settings.games_dir), name,
                                        ctx.storage.cache_dir / "archives", _unzip_progress)
                except SourceUserError as exc:
                    return self._json({"error": str(exc)}, 400)
                finally:
                    ctx.set_progress(False, "")
                    ctx.uploads.discard(s("upload_id"))
                exe = find_game_executable(dest)
                with ctx.lock:
                    return self._add_game({
                        "mode": "local", "name": name, "exe_path": str(exe) if exe else str(dest),
                        "install_dir": str(dest), "mod_loader": s("mod_loader"), "managed_install": True,
                    })

            if path == "/api/games/add":
                with ctx.lock:
                    return self._add_game(body)

            if path == "/api/games/update":
                with ctx.lock:
                    slug = s("slug").lower()
                    if not ctx.get_game(slug):
                        return self._json({"error": "Juego no encontrado"}, 404)
                    ov = ctx.storage.settings.get_game_override(slug)
                    if "game_dir" in body:
                        ov.game_dir = s("game_dir")
                    if "exe_path" in body:
                        ov.exe_path = s("exe_path")
                        if ov.exe_path and Path(ov.exe_path).is_file() and not ov.game_dir:
                            ov.game_dir = str(Path(ov.exe_path).parent)
                    if "launch_mode" in body:
                        ov.launch_mode = s("launch_mode")
                    if "extra_launch_args" in body:
                        ov.extra_launch_args = s("extra_launch_args")
                    if "bepinex_console" in body:
                        ov.bepinex_console = bool(body["bepinex_console"])
                        active_prof = ctx.storage.get_active_profile(slug)
                        configure_bepinex_console(
                            ctx.storage.profile_dir(slug, active_prof),
                            enable_console=ov.bepinex_console,
                        )
                    art_changed = False
                    if "custom_cover_path" in body:
                        ov.custom_cover_path = s("custom_cover_path")
                        art_changed = True
                    if "custom_banner_path" in body:
                        ov.custom_banner_path = s("custom_banner_path")
                        art_changed = True
                    if body.get("refresh_artwork"):
                        ov.resolved_artwork_appid = ""
                        art_changed = True
                    if art_changed:
                        ctx.artwork.invalidate_game_artwork(slug)
                        ctx.bump_art_version(slug)
                    ts_changed = "thunderstore_slug" in body
                    found_custom = False
                    for cg in ctx.storage.settings.custom_games:
                        if cg.get("slug") == slug:
                            found_custom = True
                            if s("name"):
                                cg["name"] = s("name")
                            if ts_changed:
                                new_ts = s("thunderstore_slug").lower()
                                cg["thunderstore_slug"] = new_ts
                                cg["thunderstore_unlinked"] = not bool(new_ts)
                            if "game_dir" in body:
                                cg["install_dir"] = ov.game_dir
                            if "exe_path" in body:
                                cg["exe_path"] = ov.exe_path
                            for k in ("custom_cover_path", "custom_banner_path"):
                                if k in body:
                                    cg[k] = getattr(ov, k)
                    if "mod_loader" in body:
                        g = ctx.get_game(slug)
                        gdir = ctx.launcher.resolve_game_dir(g)
                        try:
                            set_game_mod_loader(
                                ctx.storage.settings.custom_games,
                                g,
                                s("mod_loader"),
                                (lambda: ctx.launcher.clean_game_dir(gdir, g.slug)) if gdir else None,
                            )
                        except ValueError as exc:
                            return self._json({"error": str(exc)}, 400)
                        except RuntimeError as exc:  # The game is running: nothing changed
                            return self._json({"error": str(exc)}, 409)
                        if ts_changed and not found_custom:
                            # The entry was just created from the built-in game: apply the new slug to it too
                            new_ts = s("thunderstore_slug").lower()
                            entry = next(c for c in ctx.storage.settings.custom_games if c.get("slug") == slug)
                            entry["thunderstore_slug"] = new_ts
                            entry["thunderstore_unlinked"] = not bool(new_ts)
                        found_custom = True
                    if ts_changed and not found_custom:
                        g = ctx.get_game(slug)
                        if g:
                            new_ts = s("thunderstore_slug").lower()
                            entry = {
                                "slug": g.slug, "name": g.name, "thunderstore_slug": new_ts,
                                "thunderstore_unlinked": not bool(new_ts),
                                "steam_appid": g.steam_appid, "artwork_appid": g.artwork_appid,
                                "exe_names": g.exe_names, "steam_folder_name": g.steam_folder_name,
                                "bepinex_pack_name": g.bepinex_pack_name, "origin": g.origin,
                            }
                            ctx.storage.settings.custom_games.append(entry)
                    if "nexus_domain" in body:
                        try:
                            set_game_nexus_domain(ctx.storage.settings.custom_games, ctx.get_game(slug), s("nexus_domain"))
                        except ValueError as exc:
                            return self._json({"error": str(exc)}, 400)
                    ctx.storage.save_settings()
                    remap = remap_after_loader_change(ctx, slug, str(body["mod_loader"] or "")) if "mod_loader" in body else {}
                    return self._json({"ok": True, **remap, "state": ctx.build_full_state()})

            if path == "/api/games/remove":
                with ctx.lock:
                    slug = s("slug").lower()
                    g = ctx.get_game(slug)
                    entry = next((c for c in ctx.storage.settings.custom_games if c.get("slug") == slug), None)
                    doomed = (
                        managed_folder_to_delete(entry, games_dir_for(ctx.storage.settings.games_dir))
                        if entry and body.get("delete_files") else None
                    )
                    ctx.storage.settings.custom_games = [c for c in ctx.storage.settings.custom_games if c.get("slug") != slug]
                    if slug in ctx.storage.settings.added_catalog_slugs:
                        ctx.storage.settings.added_catalog_slugs.remove(slug)
                    if g and not g.is_custom and slug not in ctx.storage.settings.hidden_games:
                        ctx.storage.settings.hidden_games.append(slug)
                    ctx.storage.save_settings()
                    if doomed:
                        shutil.rmtree(doomed, ignore_errors=True)
                    return self._json({"ok": True, "deleted_files": bool(doomed), "state": ctx.build_full_state()})

            if path == "/api/games/favorite":
                with ctx.lock:
                    slug = s("slug").lower()
                    favs = ctx.storage.settings.favorite_games
                    want = body.get("favorite")
                    if want is None:
                        want = slug not in favs
                    if want and slug not in favs:
                        favs.append(slug)
                    elif not want and slug in favs:
                        favs.remove(slug)
                    ctx.storage.save_settings()
                    return self._json({"ok": True, "favorite": bool(want)})

            if path == "/api/mods/toggle":
                game = self._game_or_404(s("game"))
                if not game:
                    return
                prof = ctx.storage.get_active_profile(game.slug)
                enabled = bool(body.get("enabled", True))
                if body.get("all"):
                    ctx.installer.set_all_mods_enabled(game.slug, prof, enabled)
                else:
                    ctx.installer.set_mod_enabled(game.slug, prof, s("full_name"), enabled)
                return self._json({"ok": True})

            if path == "/api/mods/uninstall":
                game = self._game_or_404(s("game"))
                if not game:
                    return
                ctx.installer.uninstall_mod(game.slug, ctx.storage.get_active_profile(game.slug), s("full_name"))
                return self._json({"ok": True})

            if path == "/api/network/check":  # "Reintentar": try to reach the internet now
                ctx.network.check()
                return self._json({"ok": True, "network": ctx.network.to_api()})

            if path == "/api/mods/install-local":
                game = self._game_or_404(s("game"))
                if not game:
                    return
                prof = ctx.storage.get_active_profile(game.slug)
                if body.get("upload_id") or body.get("path"):  # Dropped on the window
                    try:
                        dropped = resolve_dropped_file(body, ctx.uploads)
                    except SourceUserError as exc:
                        return self._json({"error": str(exc)}, 400)
                    try:
                        installed, _ = ctx.installer.install_local_mod(game.slug, prof, dropped, loader_id=game.mod_loader)
                    finally:
                        ctx.uploads.discard(s("upload_id"))
                elif s("file_base64") and s("file_name"):
                    with tempfile.TemporaryDirectory() as tmpd:
                        tmp_file = Path(tmpd) / Path(s("file_name")).name
                        tmp_file.write_bytes(base64.b64decode(s("file_base64")))
                        installed, _ = ctx.installer.install_local_mod(game.slug, prof, tmp_file, loader_id=game.mod_loader)
                elif s("file_path"):
                    installed, _ = ctx.installer.install_local_mod(game.slug, prof, s("file_path"), loader_id=game.mod_loader)
                else:
                    return self._json({"error": "No se proporcionó ningún archivo .zip, .7z, .rar o .dll."}, 400)
                payload: dict[str, Any] = {"ok": True, "mod": installed.to_dict()}
                try:
                    payload["runtime_installed"] = ctx.online.ensure_runtime(game)
                except Exception as exc:  # Offline: the modded launch tries again
                    payload["runtime_error"] = str(exc)
                return self._json(payload)

            if path == ONLINE_INSTALL:
                status, payload = handle_online_install(ctx.online, ctx.get_game(s("game")), body)
                return self._json(payload, status)

            if path == "/api/thunderstore/install":
                game = ctx.get_game(s("game"))
                if not game or not game.has_thunderstore:
                    return self._json({"error": "Este juego no tiene comunidad Thunderstore vinculada."}, 400)
                prof = ctx.storage.get_active_profile(game.slug)
                ctx.set_progress(True, f"Preparando instalación de {s('full_name')}...")
                try:
                    pkgs = ctx.ts_client.get_packages(game)
                    pkg = next((p for p in pkgs if p.full_name.lower() == s("full_name").lower()), None)
                    if not pkg:
                        return self._json({"error": f"No se encontró {s('full_name')} en Thunderstore."}, 404)
                    ver = next((v for v in pkg.versions if v.version_number == s("version")), pkg.latest)
                    ctx.installer.install_package(game, prof, pkg, pkgs, version=ver,
                                                  progress_cb=lambda m: ctx.set_progress(True, m))
                finally:
                    ctx.set_progress(False)
                return self._json({"ok": True, "installed_version": ver.version_number})

            if path == "/api/mods/update":
                game = ctx.get_game(s("game"))
                if not game or not game.online_sources:
                    return self._json({"error": "Juego sin catálogo de mods online"}, 400)
                prof = ctx.storage.get_active_profile(game.slug)
                targets = {t.lower() for t in (body.get("full_names") or [])}
                count = 0
                report: dict[str, list[str]] = {}
                ctx.set_progress(True, "Buscando actualizaciones...")
                try:
                    count += ctx.online.update(game, sorted(targets) or None, report=report)
                    if not game.has_thunderstore:
                        return self._json({"ok": True, "updated_count": count, **report})
                    pkgs = ctx.ts_client.get_packages(game)
                    avail = ctx.installer.find_available_updates(ctx.storage.load_installed_mods(game.slug, prof), pkgs)
                    by_full = {p.full_name.lower(): p for p in pkgs}
                    items = [(k, v) for k, v in avail.items() if not targets or k.lower() in targets]
                    for i, (fname, ver) in enumerate(items, 1):
                        pkg = by_full.get(fname.lower())
                        if not pkg:
                            continue
                        ctx.set_progress(True, f"[{i}/{len(items)}] Actualizando {pkg.name} → v{ver.version_number}...")
                        try:
                            ctx.installer.install_package(game, prof, pkg, pkgs, version=ver)
                        except NotAModError:  # A program (a mod manager...): the other updates still run
                            report.setdefault("errors", []).append(f"{pkg.name}: es un programa, no un mod")
                            continue
                        count += 1
                finally:
                    ctx.set_progress(False)
                return self._json({"ok": True, "updated_count": count, **report})

            # ---- profiles ----
            if path == "/api/profiles/select":
                slug = s("game").lower()
                if s("profile") in ctx.storage.list_profiles(slug):
                    ctx.storage.settings.get_game_override(slug).active_profile = s("profile")
                    ctx.storage.save_settings()
                return self._json({"ok": True, "state": ctx.build_full_state()})
            if path == "/api/profiles/create":
                if not s("name"):
                    return self._json({"error": "Escribe un nombre para el perfil."}, 400)
                created = ctx.storage.create_profile(s("game").lower(), s("name"))
                ctx.storage.settings.get_game_override(s("game").lower()).active_profile = created
                ctx.storage.save_settings()
                return self._json({"ok": True, "profile": created, "state": ctx.build_full_state()})
            if path == "/api/profiles/rename":
                r = ctx.storage.rename_profile(s("game").lower(), s("old_name"), s("new_name"))
                return self._json({"ok": True, "profile": r, "state": ctx.build_full_state()})
            if path == "/api/profiles/duplicate":
                r = ctx.storage.duplicate_profile(s("game").lower(), s("source_name"), s("new_name", f"{s('source_name')}_copia"))
                return self._json({"ok": True, "profile": r, "state": ctx.build_full_state()})
            if path == "/api/profiles/delete":
                r = ctx.storage.delete_profile(s("game").lower(), s("profile"))
                return self._json({"ok": True, "active_profile": r, "state": ctx.build_full_state()})
            if path == "/api/profiles/export-code":
                slug = s("game").lower()
                code = ctx.ts_client.upload_profile_code(ctx.installer.export_profile_r2z(slug, ctx.storage.get_active_profile(slug)))
                return self._json({"ok": True, "code": code})
            if path == "/api/profiles/save-r2z":
                slug = s("game").lower()
                if not s("file_path"):
                    return self._json({"error": "No se seleccionó ruta de destino"}, 400)
                dp = Path(s("file_path")).expanduser()
                if dp.suffix.lower() != ".r2z":
                    dp = dp.with_suffix(".r2z")
                dp.parent.mkdir(parents=True, exist_ok=True)
                dp.write_bytes(ctx.installer.export_profile_r2z(slug, ctx.storage.get_active_profile(slug)))
                return self._json({"ok": True, "saved_path": str(dp)})
            if path in ("/api/profiles/import-code", "/api/profiles/import-r2z"):
                game = self._game_or_404(s("game"))
                if not game:
                    return
                ctx.set_progress(True, "Importando perfil...")
                try:
                    if path.endswith("import-code"):
                        if not game.has_thunderstore:
                            comm = ctx.ts_client.match_community(
                                name=game.name,
                                slug_hint=game.slug,
                                folder_hint=game.steam_folder_name,
                                exe_hint=game.exe_path,
                                allow_network=True,
                            )
                            if comm:
                                game.thunderstore_slug = comm["identifier"]
                        if not game.has_thunderstore:
                            return self._json({"error": "Este juego requiere comunidad Thunderstore para importar códigos."}, 400)
                        r2z = ctx.ts_client.download_profile_code(s("code"))
                    elif s("file_base64"):
                        r2z = base64.b64decode(s("file_base64"))
                    elif s("file_path") and Path(s("file_path")).is_file():
                        r2z = Path(s("file_path")).read_bytes()
                    else:
                        return self._json({"error": "Archivo .r2z no encontrado"}, 400)
                    pkgs = ctx.ts_client.get_packages(game) if game.has_thunderstore else []
                    prof, count, warnings = ctx.installer.import_profile_r2z(
                        game, r2z, pkgs, progress_cb=lambda m: ctx.set_progress(True, m))
                    ctx.storage.settings.get_game_override(game.slug).active_profile = prof
                    ctx.storage.save_settings()
                finally:
                    ctx.set_progress(False)
                return self._json({"ok": True, "profile": prof, "installed_count": count,
                                   "warnings": warnings, "state": ctx.build_full_state()})

            if path == "/api/configs/save":
                game = ctx.get_game(s("game"))
                rel = s("file")
                if not game or not rel:
                    return self._json({"error": "Parámetros inválidos"}, 400)
                cfg_root = (ctx.storage.profile_dir(game.slug, ctx.storage.get_active_profile(game.slug)) / "BepInEx" / "config").resolve()
                target = (cfg_root / rel).resolve()
                if cfg_root not in target.parents or not target.is_file():
                    return self._json({"error": "Archivo de configuración no encontrado"}, 404)
                if body.get("mode") == "plain" and "raw_text" in body:
                    txt = str(body["raw_text"])
                    tmp = target.with_suffix(target.suffix + ".tmp")
                    tmp.write_text(txt if txt.endswith("\n") else txt + "\n", encoding="utf-8")
                    tmp.replace(target)
                elif isinstance(body.get("entries"), list):
                    save_bepinex_cfg_entries(target, body["entries"])
                if target.name.lower() == "bepinex.cfg":
                    parsed_after = parse_bepinex_cfg(target)
                    console_entry = next(
                        (
                            e
                            for e in parsed_after.entries
                            if e.section.lower() == "logging.console" and e.key.lower() == "enabled"
                        ),
                        None,
                    )
                    if console_entry is not None:
                        ov = ctx.storage.settings.get_game_override(game.slug)
                        ov.bepinex_console = console_entry.value.strip().lower() == "true"
                        ctx.storage.save_settings()
                return self._json({"ok": True})

            # On Windows the "proton fix" endpoint repairs / removes the Doorstop deployment natively.
            if path == "/api/proton/fix":
                game = self._game_or_404(s("game"))
                if not game:
                    return
                gdir = ctx.launcher.resolve_game_dir(game)
                if not gdir:
                    return self._json({"error": "Carpeta del juego no configurada."}, 400)
                prof = ctx.storage.get_active_profile(game.slug)
                if s("action") == "remove":
                    try:
                        removed = ctx.launcher.clean_game_dir(gdir, game.slug)
                    except RuntimeError as exc:
                        return self._json({"error": str(exc)}, 409)
                    msg = f"Doorstop retirado ({len(removed)} archivos)" if removed else "No había Doorstop desplegado"
                else:
                    if not find_bepinex_preloader(ctx.storage.profile_dir(game.slug, prof)):
                        return self._json({"error": "Instala BepInExPack en el perfil antes de reparar Doorstop."}, 400)
                    ctx.launcher.deploy_doorstop(game, prof, gdir, modded=True)
                    msg = "Doorstop (winhttp.dll + doorstop_config.ini) desplegado y apuntando al perfil activo"
                return self._json({"ok": True, "message": msg, "winhttp_active": is_doorstop_deployed(gdir),
                                   "state": ctx.build_full_state()})

            if path == "/api/launch":
                game = self._game_or_404(s("game"))
                if not game:
                    return
                if bool(body.get("modded", True)):
                    # Balatro mods still in the BepInEx layout of older releases move into lovely/Mods first
                    remap_after_loader_change(ctx, game.slug, game.mod_loader)
                    runtime_err = prepare_modded_launch(ctx.online, game)
                    if runtime_err:
                        return self._json({"ok": False, "message": runtime_err, "command": [],
                                           "state": ctx.build_full_state()}, 400)
                res = ctx.launcher.launch(game, ctx.storage.get_active_profile(game.slug), modded=bool(body.get("modded", True)))
                return self._json({"ok": res.ok, "message": res.message, "command": res.command,
                                   "state": ctx.build_full_state()}, 200 if res.ok else 400)

            if path == "/api/settings/update":
                with ctx.lock:
                    st = ctx.storage.settings
                    for key in ("default_launch_mode", "default_game", "last_game", "library_view_mode", "language"):
                        if key in body:
                            setattr(st, key, str(body[key]))
                    for key in ("show_nsfw", "show_deprecated", "offline_mode"):
                        if key in body:
                            setattr(st, key, bool(body[key]))
                    if "steam_executable" in body:
                        st.steam_executable = s("steam_executable")
                    if "theme_accent" in body:
                        st.theme_accent = normalize_accent(body["theme_accent"])
                    if "theme_tone" in body:
                        st.theme_tone = normalize_tone(body["theme_tone"])
                    if "games_dir" in body:
                        st.games_dir = s("games_dir")
                    ctx.storage.save_settings()
                    return self._json({"ok": True, "state": ctx.build_full_state()})

            if path == "/api/maintenance/clean-doorstop":
                game = self._game_or_404(s("game"))
                if not game:
                    return
                gdir = ctx.launcher.resolve_game_dir(game)
                if not gdir:
                    return self._json({"error": "Carpeta del juego no encontrada"}, 400)
                try:
                    removed = ctx.launcher.clean_game_dir(gdir, game.slug)
                except RuntimeError as exc:
                    return self._json({"error": str(exc)}, 409)
                return self._json({"ok": True, "removed": removed, "message":
                                   f"Limpiados {len(removed)} archivos de mods del juego" if removed else "La carpeta ya estaba 100% vanilla"})

            if path == "/api/maintenance/clear-cache":
                freed = ctx.storage.clear_cache(include_artwork=bool(body.get("include_artwork")))
                ctx.ts_client._mem_cache.clear()
                return self._json({"ok": True, "freed_bytes": freed,
                                   "message": f"Caché vaciada ({_format_bytes(freed)} liberados)" if freed else "La caché ya estaba vacía"})

            if path == "/api/desktop-integration":
                ok, msg = install_windows_integration(PROJECT_ROOT, ASSETS_ROOT / "at_launcher.ico")
                return self._json({"ok": ok, "message": msg} if ok else {"error": msg}, 200 if ok else 400)

            if path == "/api/ror2mm":
                parsed_uri = parse_ror2mm_uri(s("uri"))
                if not parsed_uri:
                    return self._json({"error": f"Enlace ror2mm:// inválido: {s('uri')}"}, 400)
                full_name, ver_num, _ = parsed_uri
                game = ctx.get_game(s("game")) if s("game") else ctx.get_game(ctx.storage.settings.last_game)
                if not game or not game.has_thunderstore:
                    return self._json({"error": "Selecciona un juego con Thunderstore primero."}, 400)
                prof = ctx.storage.get_active_profile(game.slug)
                ctx.set_progress(True, f"Instalando {full_name} v{ver_num}...")
                try:
                    pkgs = ctx.ts_client.get_packages(game)
                    pkg = next((p for p in pkgs if p.full_name.lower() == full_name.lower()), None)
                    if not pkg:
                        return self._json({"error": f"El mod {full_name} no pertenece a {game.name}."}, 404)
                    ver = next((v for v in pkg.versions if v.version_number == ver_num), pkg.latest)
                    ctx.installer.install_package(game, prof, pkg, pkgs, version=ver,
                                                  progress_cb=lambda m: ctx.set_progress(True, m))
                finally:
                    ctx.set_progress(False)
                return self._json({"ok": True, "mod": full_name, "version": ver.version_number, "game": game.slug})

            return self._json({"error": f"Ruta POST no encontrada: {path}"}, 404)
        except Exception as exc:
            if is_connection_problem(exc):  # No internet, or offline mode: one clear message, no URL
                return self._json({"error": friendly_error(exc), "offline": True, "network": ctx.network.to_api()}, 503)
            return self._json({"error": str(exc)}, 500)

    def _add_game(self, body: dict[str, Any]) -> None:
        ctx = self.ctx
        s = lambda k, d="": str(body.get(k) or d).strip()  # noqa: E731
        mode = s("mode", "local")
        name, ts_slug = s("name"), s("thunderstore_slug").lower()
        steam_appid = s("steam_appid")
        artwork_appid = s("artwork_appid") or steam_appid
        exe_path, install_dir, cover = s("exe_path"), s("install_dir"), s("custom_cover_path")
        raw_loader = s("mod_loader")  # "" = automatic
        chosen_loader = normalize_loader_id(raw_loader)  # folder:<path> keeps the path's case
        if raw_loader and not chosen_loader:
            return self._json({"error": f"Cargador de mods desconocido o carpeta no válida: {raw_loader}"}, 400)

        if exe_path:
            ep = Path(exe_path).expanduser()
            if not ep.exists():
                return self._json({"error": f"No existe el archivo o ruta: {exe_path}"}, 400)
            if ep.is_dir():
                install_dir = str(ep)
                found = find_game_executable(ep, None)
                exe_path = str(found) if found else ""
            else:
                exe_path = str(ep)
                install_dir = install_dir or str(ep.parent)
        if install_dir and not Path(install_dir).is_dir():
            return self._json({"error": f"La carpeta no existe: {install_dir}"}, 400)

        is_local = mode == "local"
        if is_local and not (install_dir or exe_path):
            return self._json({"error": "Selecciona el .exe o la carpeta del juego local."}, 400)
        if not is_local and not (name or ts_slug):
            return self._json({"error": "Ingresa el nombre o el slug de Thunderstore."}, 400)

        if not name:
            name = Path(exe_path).stem if exe_path else (Path(install_dir).name if install_dir else ts_slug)
        matched = match_builtin_game(name=name, exe_name=Path(exe_path).name if exe_path else "", ts_slug=ts_slug, appid=steam_appid)
        if not ts_slug and matched:
            ts_slug = matched.thunderstore_slug
        if not ts_slug:
            comm = ctx.ts_client.match_community(
                name=name,
                folder_hint=Path(install_dir).name if install_dir else "",
                exe_hint=Path(exe_path).name if exe_path else "",
                allow_network=False,
            )
            if comm:
                ts_slug = comm["identifier"]
        if not artwork_appid and matched and matched.artwork_appid:
            artwork_appid = matched.artwork_appid

        # A built-in match keeps its own slug (its Thunderstore slug can differ, e.g. Dyson Sphere Program)
        if matched and ts_slug == matched.thunderstore_slug:
            base_slug = matched.slug
        else:
            base_slug = ts_slug or slugify(name)
        if is_local:
            taken_by_steam = any(g.slug == base_slug and g.origin == "steam" and g.is_installed for g in ctx.games)
            final_slug = f"{base_slug}-local" if taken_by_steam else base_slug
            for cg in ctx.storage.settings.custom_games:
                if cg.get("slug") == final_slug and cg.get("install_dir") != install_dir:
                    i = 2
                    while any(c.get("slug") == f"{final_slug}-{i}" for c in ctx.storage.settings.custom_games):
                        i += 1
                    final_slug = f"{final_slug}-{i}"
                    break
        else:
            final_slug = base_slug

        if not is_local and matched and any(bg.slug == final_slug for bg in BUILTIN_GAMES) and not install_dir:
            if final_slug not in ctx.storage.settings.added_catalog_slugs:
                ctx.storage.settings.added_catalog_slugs.append(final_slug)
        else:
            entry = {
                "slug": final_slug,
                "name": name,
                "thunderstore_slug": ts_slug,
                "steam_appid": None if is_local else (steam_appid or (matched.steam_appid if matched else None)),
                "artwork_appid": artwork_appid or None,
                "exe_names": [Path(exe_path).name] if exe_path else (matched.exe_names if matched else []),
                "exe_path": exe_path,
                "install_dir": install_dir,
                "bepinex_pack_name": matched.bepinex_pack_name if matched else "BepInEx-BepInExPack",
                "origin": "local" if is_local else "steam",
                "is_custom": True,
                "is_local_only": is_local,
                "custom_cover_path": cover,
            }
            if chosen_loader:
                entry["mod_loader"] = chosen_loader
                entry["mod_loader_custom"] = True
            if body.get("managed_install"):
                entry["managed_install"] = True
            ctx.storage.settings.custom_games = [c for c in ctx.storage.settings.custom_games if c.get("slug") != final_slug] + [entry]

        if final_slug in ctx.storage.settings.hidden_games:
            ctx.storage.settings.hidden_games.remove(final_slug)
        ov = ctx.storage.settings.get_game_override(final_slug)
        if install_dir:
            ov.game_dir = install_dir
        if exe_path:
            ov.exe_path = exe_path
        if cover:
            ov.custom_cover_path = cover
        ctx.storage.create_profile(final_slug, "Default")
        ctx.artwork.invalidate_game_artwork(final_slug)
        ctx.bump_art_version(final_slug)
        ctx.storage.settings.last_game = final_slug
        ctx.storage.save_settings()
        return self._json({"ok": True, "added_slug": final_slug, "state": ctx.build_full_state()})


class ATLauncherHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, host: str, port: int, ctx: BackendContext) -> None:
        self.ctx = ctx
        super().__init__((host, port), ATLauncherRequestHandler)


def start_api_server(ctx: BackendContext, host: str = "127.0.0.1", port: int = 0, background: bool = True):
    srv = ATLauncherHTTPServer(host, port, ctx)
    url = f"http://{host}:{srv.server_address[1]}"
    if background:
        threading.Thread(target=srv.serve_forever, name="atlauncher-http", daemon=True).start()
    return srv, url
