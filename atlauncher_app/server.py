"""Local multi-threaded HTTP API & static UI server for AT Launcher."""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import __version__
from .core.artwork import ArtworkManager
from .core.config_parser import list_config_files, parse_bepinex_cfg, save_bepinex_cfg_entries
from .core.diagnostics import diagnose_all_games, diagnose_game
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
from .core.native_linux import wrapper_status
from .core.proton_reg import ensure_dll_override, get_user_reg_path, is_dll_override_native, remove_dll_override
from .core.storage import StorageManager
from .core.system_detect import (
    detect_and_hydrate_games,
    detect_system,
    find_game_executable,
    inspect_local_game_target,
)
from .core.thunderstore import ThunderstoreClient
from .games_catalog import BUILTIN_GAMES, get_catalog_and_custom_games, match_builtin_game, slugify
from .models import LINUX_BUILDS, GameDef

APP_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = APP_ROOT.parent
WEB_ROOT = APP_ROOT / "web"
ASSETS_ROOT = PROJECT_ROOT / "assets"


def _format_bytes(num_bytes: int) -> str:
    if num_bytes <= 0:
        return "—"
    gb = num_bytes / (1024 ** 3)
    if gb >= 1.0:
        return f"{gb:.1f} GB"
    mb = num_bytes / (1024 ** 2)
    if mb >= 1.0:
        return f"{mb:.0f} MB"
    kb = num_bytes / 1024
    return f"{kb:.0f} KB"


def _format_playtime(total_minutes: int) -> str:
    if total_minutes <= 0:
        return "0h 00m"
    h = total_minutes // 60
    m = total_minutes % 60
    if h == 0:
        return f"{m}m"
    return f"{h}h {m:02d}m"


def _format_relative_date(ts: int) -> str:
    if ts <= 0:
        return "Sin sesiones"
    now = int(time.time())
    # Note: Steam timestamps may be slightly ahead/behind clock; handle cleanly
    diff = now - ts
    dt = datetime.fromtimestamp(ts)
    today = datetime.now().date()
    d = dt.date()
    delta_days = (today - d).days
    if diff < 3600 and diff >= -3600:
        return "Hoy"
    if delta_days == 0:
        return "Hoy"
    if delta_days == 1:
        return "Ayer"
    months = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
    return f"{dt.day} {months[dt.month - 1]} {dt.year}"


class _NoThunderstore(Exception):
    """Internal: skip the Thunderstore part of an update for games without a community."""


def _uses_bepinex(game: GameDef) -> bool:
    return get_loader(game.mod_loader).id.startswith("bepinex")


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


def _builtin_loader(slug: str) -> str:
    return next((bg.mod_loader for bg in BUILTIN_GAMES if bg.slug == slug), "")


def _proxy_dlls(game: GameDef) -> list[str]:
    """DLLs Proton must load native-first for this game's loader (Doorstop's winhttp, MelonLoader's version)."""
    loader = get_loader(game.mod_loader)
    return list(loader.wine_dll_overrides) if loader.deploys_into_game_dir else ["winhttp"]


class BackendContext:
    """Thread-safe application controller backing all REST API routes."""

    def __init__(self, dialog_picker: Optional[Callable[[dict[str, Any]], Optional[str]]] = None) -> None:
        self.lock = threading.RLock()
        self.system = detect_system()
        self.storage = StorageManager(self.system)
        self.artwork = ArtworkManager(self.system, self.storage)
        self.ts_client = ThunderstoreClient(self.storage)
        # Every web request goes through one guard: offline mode, and whether the internet is reachable
        self.network = NetworkState(lambda: self.storage.settings.offline_mode)
        guard_session(self.ts_client.session, self.network)  # Also every online source's session
        guard_session(self.artwork.session, self.network)
        self.installer = ModInstaller(self.storage, self.ts_client)
        self.launcher = GameLauncher(self.system, self.storage)
        self.launcher.http_session = self.ts_client.session  # Guarded: honours offline mode
        self.launcher.set_progress = lambda active, text="": self.set_progress(active, text)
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

    def set_progress(self, active: bool, text: str = "") -> None:
        with self._progress_lock:
            self._progress_active = active
            self._progress_text = text

    def get_progress(self) -> dict[str, Any]:
        with self._progress_lock:
            return {"active": self._progress_active, "message": self._progress_text}

    def bump_art_version(self, slug: str) -> int:
        v = int(time.time() * 1000)
        self._art_version[slug] = v
        return v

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

    def refresh_games(self) -> list[GameDef]:
        with self.lock:
            explicit_unlinked = {
                str(cg.get("slug", "")).lower()
                for cg in self.storage.settings.custom_games
                if isinstance(cg, dict) and bool(cg.get("thunderstore_unlinked"))
            }
            base_games = get_catalog_and_custom_games(self.storage.settings.custom_games)
            self.games = detect_and_hydrate_games(
                self.system,
                base_games,
                self.storage.settings.game_overrides,
                self.storage.compatdata_root,
            )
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
        for g in self.games:
            if g.slug == clean:
                return g
        return None

    def _compute_dir_size_fast(self, path_str: Optional[str]) -> tuple[int, str]:
        if not path_str:
            return 0, "—"
        p = Path(path_str)
        if not p.is_dir():
            return 0, "—"
        try:
            mtime = p.stat().st_mtime
        except OSError:
            return 0, "—"

        months = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
        dt = datetime.fromtimestamp(mtime)
        updated_str = f"{dt.day} {months[dt.month - 1]} {dt.year}"

        cached = self._disk_size_cache.get(path_str)
        if cached and cached[0] == mtime:
            return cached[1], updated_str

        total = 0
        count = 0
        try:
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
        except OSError:
            pass
        self._disk_size_cache[path_str] = (mtime, total)
        return total, updated_str

    def serialize_game(self, game: GameDef, include_heavy: bool = True) -> dict[str, Any]:
        ov = self.storage.settings.get_game_override(game.slug)
        active_prof = self.storage.get_active_profile(game.slug)
        mods = self.storage.load_installed_mods(game.slug, active_prof)
        total_mods = len(mods)
        active_mods = sum(1 for m in mods if m.enabled)
        bep_mod = next((m for m in mods if m.is_bepinex_pack), None)
        pdir = self.storage.profile_dir(game.slug, active_prof)
        loader = get_loader(game.mod_loader)
        mod_folder = loader.target if isinstance(loader, ModFolderLoader) else ""
        if loader.id.startswith("bepinex"):
            preloader = find_bepinex_preloader(pdir)
            bepinex_ver = f"BepInEx {bep_mod.version}" if bep_mod else ("BepInEx listo" if preloader else "Sin BepInEx")
        elif mod_folder:
            # The profile only holds mods, copied into the game at launch; the game's own loader (SRML) is the user's
            preloader = loader.runtime_entry(pdir)
            bepinex_ver = loader.display_name
        else:
            # Same fields for other loaders: "ready" means the loader runtime is in the profile
            preloader = loader.runtime_entry(pdir)
            rt_label = loader.runtime_display_name or loader.display_name
            bepinex_ver = f"{rt_label} {bep_mod.version}" if bep_mod else (f"{rt_label} listo" if preloader else f"Sin {rt_label}")

        resolved_dir = self.launcher.resolve_game_dir(game)
        size_dir = ov.game_dir or game.detected_install_dir or (str(resolved_dir) if resolved_dir else None)
        install_dir = str(resolved_dir) if resolved_dir else (ov.game_dir or game.detected_install_dir)
        exe_file = (
            Path(ov.exe_path)
            if (ov.exe_path and Path(ov.exe_path).is_file())
            else (find_game_executable(install_dir, game) if install_dir else (Path(game.exe_path) if game.exe_path else None))
        )
        disk_bytes, updated_label = self._compute_dir_size_fast(size_dir) if include_heavy else (0, "—")

        local_minutes = ov.playtime_seconds // 60
        total_playtime_min = game.steam_playtime_minutes + local_minutes
        last_played_ts = max(game.steam_last_played, ov.last_played_ts)

        if game.is_standalone_local:
            origin_label = "Local (Ejecutable)"
            steam_id_label = "Local"
            platform_label = "Linux (Proton • Directo)" if game.is_windows_game else "Linux (Nativo)"
        else:
            sk = game.detected_steam_kind or (self.system.primary_steam.kind if self.system.primary_steam else "steam")
            origin_label = "Steam (Snap)" if sk == "snap" else ("Steam (Flatpak)" if sk == "flatpak" else "Steam")
            steam_id_label = f"#{game.steam_appid}" if game.steam_appid else "—"
            platform_label = "Linux (Proton)" if game.is_windows_game else "Linux (Nativo)"

        proxy_dlls = _proxy_dlls(game)
        winhttp_ok = all(is_dll_override_native(game.detected_compatdata_dir, d) for d in proxy_dlls)
        reg_path = get_user_reg_path(game.detected_compatdata_dir)
        ts_count = self.ts_client.get_cached_package_count(game)
        art_v = self._art_version.get(game.slug, 1)

        # Card subtitle: e.g. "Proton • Steam #100000 • 4 mods" or "Proton • Local • 2 mods"
        parts = ["Proton" if game.is_windows_game else "Nativo"]
        if game.is_standalone_local:
            parts.append("Local")
        elif game.steam_appid:
            parts.append(f"Steam #{game.steam_appid}")
        if total_mods > 0:
            parts.append(f"{total_mods} mod{'s' if total_mods != 1 else ''}")
        card_subtitle = " • ".join(parts)

        return {
            "slug": game.slug,
            "name": game.name,
            "thunderstore_slug": game.effective_ts_slug,
            "has_thunderstore": game.has_thunderstore,
            "bepinex_pack_name": game.bepinex_pack_name,
            "steam_appid": game.steam_appid or "",
            "artwork_appid": game.artwork_appid or ov.resolved_artwork_appid or "",
            "steam_id_label": steam_id_label,
            "origin": "local" if game.is_standalone_local else "steam",
            "origin_label": origin_label,
            "is_local_only": game.is_standalone_local,
            "is_custom": bool(game.is_custom),
            "is_installed": bool(game.is_installed),
            "is_favorite": game.slug in self.storage.settings.favorite_games,
            "is_windows_game": bool(game.is_windows_game),
            "runner": game.runner,
            "proton_name": ov.proton_name or "",
            "platform_label": platform_label,
            "mod_loader": get_loader(game.mod_loader).id,
            "mod_loader_label": get_loader(game.mod_loader).display_name,
            "mod_loader_runtime_label": get_loader(game.mod_loader).runtime_display_name,
            "loader_log_name": get_loader(game.mod_loader).log_name,  # The Logs tab's first source
            "mod_folder": mod_folder,  # folder:<path> and SRML: the game folder the mods are copied into
            "mod_loader_choices": loader_choices(get_loader(game.mod_loader).id, _builtin_loader(game.slug)),
            "online_sources": describe_sources(self.online.available_sources(game)),
            "nexus_domain": game.nexus_domain,
            "card_subtitle": card_subtitle,
            # Unzipped by AT Launcher from a dropped archive: removing it can delete its folder too
            "managed_install": any(
                c.get("slug") == game.slug and c.get("managed_install") for c in self.storage.settings.custom_games
            ),
            "install_dir": install_dir or "",
            "exe_path": str(exe_file) if exe_file else (ov.exe_path or game.exe_path or ""),
            "compatdata_dir": game.detected_compatdata_dir or "",
            "user_reg_path": str(reg_path) if reg_path else (str(Path(game.detected_compatdata_dir) / "pfx" / "user.reg") if game.detected_compatdata_dir else ""),
            "winhttp_active": winhttp_ok,
            "preloader_ready": preloader is not None,
            "runtime_auto_install": bool(loader.runtime_ref),  # The runtime installs itself on a modded launch
            "proxy_dlls": proxy_dlls,
            "preloader_path": str(preloader) if preloader else "",
            "active_profile": active_prof,
            "profile_dir": str(pdir),
            "profiles": self.storage.list_profiles(game.slug),
            "mods_count": total_mods,
            "active_mods_count": active_mods,
            "ts_mods_count": ts_count,
            "bepinex_version": bepinex_ver,
            "disk_size_bytes": disk_bytes,
            "disk_size_label": _format_bytes(disk_bytes),
            "updated_label": updated_label,
            "playtime_minutes": total_playtime_min,
            "playtime_label": _format_playtime(total_playtime_min),
            "last_played_ts": last_played_ts,
            "last_played_label": _format_relative_date(last_played_ts),
            "launch_mode": self.launcher.resolve_launch_mode(game),
            "extra_launch_args": ov.extra_launch_args,
            "auto_fix_winhttp": ov.auto_fix_winhttp,
            "bepinex_console": ov.bepinex_console,
            "linux_build": ov.linux_build,
            "native_setup": self._native_setup(game, loader),
            "custom_cover_path": ov.custom_cover_path or game.custom_cover_path or "",
            "custom_banner_path": ov.custom_banner_path or game.custom_banner_path or "",
            "cover_url": f"/api/artwork/{game.slug}/cover?v={art_v}",
            "hero_url": f"/api/artwork/{game.slug}/hero?v={art_v}",
            "icon_url": f"/api/artwork/{game.slug}/icon?v={art_v}",
            "logo_url": f"/api/artwork/{game.slug}/logo?v={art_v}",
        }

    def _native_setup(self, game: GameDef, loader: Any) -> Optional[dict[str, Any]]:
        """For a Steam game whose native Linux build loads BepInEx: its Steam launch option and whether it works."""
        if game.is_windows_game or game.is_standalone_local or not game.steam_appid or loader.deploys_into_game_dir:
            return None
        if self.storage.settings.get_game_override(game.slug).linux_build == "proton":
            return None
        steam_root = self.system.primary_steam.root_path if self.system.primary_steam else None
        try:
            return wrapper_status(self.storage.data_dir, str(game.steam_appid), steam_root)
        except Exception:  # Unreadable Steam config: Settings just shows less
            return None

    def get_library_games(self) -> list[GameDef]:
        """
        Return games visible in the user's Library:
        - All installed Steam games (detected automatically)
        - All user-added Custom / Local games (`is_custom` / `is_local_only`)
        - Any catalog games explicitly added by the user (`added_catalog_slugs`)
        Excludes games explicitly hidden by the user (`hidden_games`).
        """
        hidden = set(self.storage.settings.hidden_games)
        added = set(self.storage.settings.added_catalog_slugs)
        visible: list[GameDef] = []
        for g in self.games:
            if g.slug in hidden:
                continue
            if g.is_installed or g.is_custom or g.is_standalone_local or g.slug in added:
                visible.append(g)
        return visible

    def serialize_system_state(self) -> dict[str, Any]:
        st = self.system.primary_steam
        steam_label = "Sin Steam"
        if st:
            if st.kind == "snap":
                steam_label = "Steam (Snap)"
            elif st.kind == "flatpak":
                steam_label = "Steam (Flatpak)"
            else:
                steam_label = "Steam (Nativo)"

        protons: list[str] = []
        for inst in self.system.steam_installs:
            for pname in inst.proton_versions.keys():
                if pname not in protons:
                    protons.append(pname)

        import shutil

        local_mcp_bin = Path.home() / ".local" / "bin" / "at-launcher-mcp"
        usr_mcp_bin = Path("/usr/bin/at-launcher-mcp")
        repo_mcp_bin = PROJECT_ROOT / "at-launcher-mcp"
        which_mcp = shutil.which("at-launcher-mcp")
        if local_mcp_bin.is_file() or os.access(local_mcp_bin, os.X_OK):
            mcp_installed = True
            mcp_cmd = str(local_mcp_bin)
        elif which_mcp:
            mcp_installed = True
            mcp_cmd = which_mcp
        elif usr_mcp_bin.is_file() or os.access(usr_mcp_bin, os.X_OK):
            mcp_installed = True
            mcp_cmd = str(usr_mcp_bin)
        else:
            mcp_installed = False
            mcp_cmd = str(repo_mcp_bin if repo_mcp_bin.is_file() else local_mcp_bin)

        banner_pill = f"{self.system.os_name} ({self.system.session_type}) • {steam_label}"
        return {
            "version": __version__,
            "os_name": self.system.os_name,
            "kernel_arch": f"{self.system.kernel} ({self.system.arch})",
            "desktop_session": f"{self.system.desktop_env} • {self.system.session_type}",
            "banner_pill": banner_pill,
            "steam_label": steam_label,
            "steam_detail": (
                "Steam (Snap — confinamiento detectado y soportado automáticamente)"
                if self.system.is_snap_steam
                else (f"{steam_label} detectado" if st else "No detectado (modo juegos locales activo)")
            ),
            "steam_root": st.root_path if st else "",
            "steam_executable": self.storage.settings.steam_executable or (st.executable if st else ""),
            "proton_versions": protons,
            "proton_versions_label": ", ".join(protons) if protons else "No detectado",
            "wine_executable": self.system.wine_executable or "",
            "data_dir": str(self.storage.data_dir),
            "is_snap_steam": self.system.is_snap_steam,
            "mcp": {
                "installed": mcp_installed,
                "command": mcp_cmd,
                "module_command": "python3 -m atlauncher_app.mcp_server",
                "tools_count": 15,
                "antigravity_config_path": str(Path.home() / ".gemini" / "config" / "mcp_config.json"),
            },
        }

    def build_full_state(self) -> dict[str, Any]:
        with self.lock:
            self.refresh_games()
            lib_games = self.get_library_games()
            serialized_games = [self.serialize_game(g) for g in lib_games]

            selected_slug = self.storage.settings.default_game or self.storage.settings.last_game
            if not selected_slug or not any(g["slug"] == selected_slug for g in serialized_games):
                selected_slug = serialized_games[0]["slug"] if serialized_games else ""

            catalog_items = [
                {
                    "slug": bg.slug,
                    "name": bg.name,
                    "thunderstore_slug": bg.thunderstore_slug,
                    "steam_appid": bg.steam_appid or "",
                    "exe_name": bg.exe_names[0] if bg.exe_names else "",
                    "bepinex_pack_name": bg.bepinex_pack_name,
                }
                for bg in BUILTIN_GAMES
            ]

            return {
                "system": self.serialize_system_state(),
                "nexus": self.nexus.account_state(),
                "network": self.network.to_api(),
                "settings": {
                    "default_launch_mode": self.storage.settings.default_launch_mode,
                    "default_game": self.storage.settings.default_game,
                    "last_game": self.storage.settings.last_game,
                    "selected_game": selected_slug,
                    "library_view_mode": self.storage.settings.library_view_mode,
                    "language": self.storage.settings.language,
                    "auto_fix_winhttp": self.storage.settings.auto_fix_winhttp,
                    "show_nsfw": self.storage.settings.show_nsfw,
                    "show_deprecated": self.storage.settings.show_deprecated,
                    "offline_mode": self.storage.settings.offline_mode,
                    "theme_accent": normalize_accent(self.storage.settings.theme_accent),
                    "theme_tone": normalize_tone(self.storage.settings.theme_tone),
                    "theme_tones": tone_table(),
                    "games_dir": str(games_dir_for(self.storage.settings.games_dir)),
                    "steam_executable": self.storage.settings.steam_executable or (
                        self.system.primary_steam.executable if self.system.primary_steam else "/usr/bin/steam"
                    ),
                },
                "games": serialized_games,
                "catalog": catalog_items,
            }

    def pick_native_file(self, payload: dict[str, Any]) -> Optional[str]:
        """Invoke GTK native chooser (if desktop mode) or zenity fallback."""
        if self.dialog_picker is not None:
            return self.dialog_picker(payload)

        mode = str(payload.get("mode") or "file")  # "file", "folder", "save"
        title = str(payload.get("title") or "Seleccionar en AT Launcher")
        default_name = str(payload.get("default_name") or "")
        file_filter = str(payload.get("filter") or "")

        zenity = "/usr/bin/zenity"
        if not Path(zenity).is_file():
            return None
        cmd = [zenity, "--file-selection", f"--title={title}"]
        if mode == "folder":
            cmd.append("--directory")
        elif mode == "save":
            cmd.extend(["--save", "--confirm-overwrite"])
            if default_name:
                cmd.append(f"--filename={default_name}")
        if file_filter:
            cmd.append(f"--file-filter={file_filter}")
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if res.returncode == 0 and res.stdout.strip():
                return res.stdout.strip()
        except Exception:
            pass
        return None


class ATLauncherRequestHandler(BaseHTTPRequestHandler):
    server_version = f"ATLauncher/{__version__}"

    @property
    def ctx(self) -> BackendContext:
        return self.server.ctx  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        # Quiet HTTP logs so console stays clean
        return

    def _send_json(self, data: Any, status: int = 200) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(
        self,
        raw: bytes,
        content_type: str,
        status: int = 200,
        cache_control: str = "public, max-age=3600",
        extra_headers: Optional[dict[str, str]] = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", cache_control)
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    # ---- GET Routes ----

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        qs = parse_qs(parsed.query)
        path = thunderstore_route_alias(path, (qs.get("source") or [""])[0])

        try:
            nexus_res = handle_nexus_get(self.ctx.nexus, path, {k: v[0] for k, v in qs.items()})
            if nexus_res is not None:
                self._send_json(nexus_res[1], nexus_res[0])
                return
            if path in ("/", "/index.html"):
                html_txt = (WEB_ROOT / "index.html").read_text(encoding="utf-8")
                token_meta = f'<meta name="at-api-token" content="{self.ctx.api_token}">\n</head>'
                html_txt = html_txt.replace("</head>", token_meta, 1)
                self._send_bytes(html_txt.encode("utf-8"), "text/html; charset=utf-8", cache_control="no-store")
                return

            if path == "/app.js":
                js_bytes = (WEB_ROOT / "app.js").read_bytes()
                self._send_bytes(js_bytes, "application/javascript; charset=utf-8", cache_control="no-store")
                return

            if path == "/app.css":  # Prebuilt Tailwind stylesheet (packaging/build_css.sh)
                self._send_bytes((WEB_ROOT / "app.css").read_bytes(), "text/css; charset=utf-8", cache_control="no-store")
                return

            if path == "/i18n.js":
                i18n_bytes = (WEB_ROOT / "i18n.js").read_bytes()
                self._send_bytes(i18n_bytes, "application/javascript; charset=utf-8", cache_control="no-store")
                return

            if path.startswith("/assets/"):
                rel = path[len("/assets/") :]
                target = (ASSETS_ROOT / rel).resolve()
                if ASSETS_ROOT.resolve() in target.parents and target.is_file():
                    mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
                    self._send_bytes(target.read_bytes(), mime)
                    return
                self._send_json({"error": "Asset not found"}, 404)
                return

            if path == "/api/state":
                self._send_json(self.ctx.build_full_state())
                return

            if path == "/api/progress":
                self._send_json(self.ctx.get_progress())
                return

            if path.startswith("/api/artwork/"):
                # /api/artwork/<slug>/<kind>
                parts = [p for p in path.split("/") if p]
                if len(parts) >= 4:
                    slug, kind = parts[2], parts[3]
                    if kind not in ("cover", "hero", "icon", "logo"):
                        kind = "cover"
                    game = self.ctx.get_game(slug)
                    if not game:
                        game = match_builtin_game(ts_slug=slug) or GameDef(slug=slug, name=slug)
                    img_bytes, mime = self.ctx.artwork.resolve_artwork(game, kind)
                    if kind == "logo" and not img_bytes:
                        self.send_response(404)
                        self.end_headers()
                        return
                    self._send_bytes(img_bytes, mime, cache_control="public, max-age=600")
                    return

            if path == "/api/artwork-preview":
                # Live cover preview inside Add Game modal!
                local_path = (qs.get("path") or [""])[0].strip()
                appid = (qs.get("appid") or [""])[0].strip()
                title = (qs.get("title") or [""])[0].strip()
                kind = (qs.get("kind") or ["cover"])[0].strip()
                if local_path:
                    p = Path(local_path).expanduser()
                    allowed_exts = {".png", ".jpg", ".jpeg", ".webp", ".svg", ".ico", ".bmp"}
                    if p.is_file() and p.suffix.lower() in allowed_exts and p.stat().st_size <= 25 * 1024 * 1024:
                        self._send_bytes(p.read_bytes(), self.ctx.artwork._guess_mime(p), cache_control="no-store")
                        return
                temp_slug = f"_preview_{slugify(title or appid or 'game')}"
                temp_game = GameDef(
                    slug=temp_slug,
                    name=title or "Vista previa",
                    artwork_appid=appid or None,
                    origin="local",
                )
                img_bytes, mime = self.ctx.artwork.resolve_artwork(temp_game, kind)
                self._send_bytes(img_bytes, mime, cache_control="public, max-age=120")
                return

            if path == "/api/mod-icon":
                url = (qs.get("url") or [""])[0].strip()
                res = self.ctx.ts_client.get_icon_bytes(url)
                if res:
                    self._send_bytes(res[0], res[1], cache_control="public, max-age=86400")
                else:
                    self.send_response(404)
                    self.end_headers()
                return

            if path == "/api/diagnostics":
                slug = (qs.get("game") or [""])[0].strip()
                if slug:
                    game = self.ctx.get_game(slug)
                    if not game:
                        self._send_json({"error": f"Juego no encontrado: {slug}"}, 404)
                        return
                    self._send_json(
                        diagnose_game(self.ctx.system, self.ctx.storage, self.ctx.launcher, game)
                    )
                else:
                    self._send_json(
                        diagnose_all_games(
                            self.ctx.system, self.ctx.storage, self.ctx.launcher, self.ctx.games, installed_only=True
                        )
                    )
                return

            if path == "/api/mods":
                slug = (qs.get("game") or [""])[0].strip()
                game = self.ctx.get_game(slug)
                if not game:
                    self._send_json({"error": f"Juego no encontrado: {slug}"}, 404)
                    return
                prof = self.ctx.storage.get_active_profile(game.slug)
                mods = self.ctx.storage.load_installed_mods(game.slug, prof)
                self.ctx.online.refresh_nexus_soon(game)  # New Nexus files show up on the next load

                updates_map: dict[str, str] = {}
                if game.has_thunderstore and self.ctx.ts_client.get_cached_package_count(game) is not None:
                    try:
                        pkgs = self.ctx.ts_client.get_packages(game, force_refresh=False)
                        raw_upd = self.ctx.installer.find_available_updates(mods, pkgs)
                        updates_map = {k.lower(): v.version_number for k, v in raw_upd.items()}
                    except Exception:
                        pass

                update_links: dict[str, str] = {}
                try:
                    updates_map.update(self.ctx.online.available_updates(game, mods))
                    update_links = self.ctx.online.update_links(game, mods)
                except Exception:
                    pass

                out_mods = []
                for m in mods:
                    d = m.to_dict()
                    new_ver = updates_map.get(m.full_name.lower(), "")
                    d["has_update"] = bool(new_ver)
                    d["latest_version"] = new_ver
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
                    out_mods.append(d)

                self._send_json(
                    {
                        "game": game.slug,
                        "profile": prof,
                        "mods": out_mods,
                        "total": len(out_mods),
                        "active": sum(1 for m in mods if m.enabled),
                        "inactive": sum(1 for m in mods if not m.enabled),
                        "updates_count": len(updates_map),
                    }
                )
                return

            if path in (ONLINE_LIST, ONLINE_DETAIL):
                game = self.ctx.get_game((qs.get("game") or [""])[0].strip())
                status, payload = handle_online_get(self.ctx.online, game, path, {k: v[0] for k, v in qs.items()})
                self._send_json(payload, status)
                return

            if path == "/api/network":
                self._send_json(self.ctx.network.to_api())
                return

            if path == "/api/thunderstore/packages":
                slug = (qs.get("game") or [""])[0].strip()
                game = self.ctx.get_game(slug)
                if not game:
                    self._send_json({"error": "Juego no encontrado"}, 404)
                    return
                if not game.has_thunderstore:
                    self.ctx.auto_resolve_thunderstore_slug(game, allow_network=True)
                if not game.has_thunderstore:
                    self._send_json(
                        {
                            "has_thunderstore": False,
                            # Without internet the community list may be missing: "unknown", not "not on Thunderstore"
                            "offline": not self.ctx.network.online,
                            "network": self.ctx.network.to_api(),
                            "thunderstore_slug": "",
                            "packages": [],
                            "categories": [],
                            "total": 0,
                            "total_catalog": 0,
                            "page": 1,
                            "total_pages": 1,
                        }
                    )
                    return

                force = (qs.get("refresh") or ["0"])[0] == "1"
                search_q = (qs.get("search") or [""])[0].strip().lower()
                sort_by = (qs.get("sort") or ["downloads"])[0].strip()
                category = (qs.get("category") or ["all"])[0].strip()
                inc_dep = (qs.get("deprecated") or ["0"])[0] == "1"
                inc_nsfw = (qs.get("nsfw") or ["0"])[0] == "1"
                page = max(1, int((qs.get("page") or ["1"])[0] or 1))
                per_page = max(10, min(100, int((qs.get("per_page") or ["25"])[0] or 25)))

                pkgs = self.ctx.ts_client.get_packages(game, force_refresh=force)
                prof = self.ctx.storage.get_active_profile(game.slug)
                installed_by_full = {
                    m.full_name.lower(): m
                    for m in self.ctx.storage.load_installed_mods(game.slug, prof)
                }

                all_cats: set[str] = set()
                filtered = []
                for p in pkgs:
                    for c in p.categories:
                        all_cats.add(c)
                    if p.is_deprecated and not inc_dep:
                        continue
                    if p.has_nsfw_content and not inc_nsfw:
                        continue
                    if category and category != "all":
                        if not any(c.lower() == category.lower() for c in p.categories):
                            continue
                    if search_q:
                        hay = f"{p.name} {p.owner} {p.description}".lower()
                        if search_q not in hay:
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
                start_i = (page - 1) * per_page
                page_items = filtered[start_i : start_i + per_page]

                serialized_pkgs = []
                for p in page_items:
                    inst = installed_by_full.get(p.full_name.lower())
                    has_upd = bool(inst and not inst.is_local and p.latest.version_tuple > inst.version_tuple)
                    serialized_pkgs.append(
                        {
                            "full_name": p.full_name,
                            "name": p.name,
                            "owner": p.owner,
                            "version": p.latest.version_number,
                            "description": p.description,
                            "downloads": p.total_downloads,
                            "rating": p.rating_score,
                            "date_updated": (p.date_updated or "")[:10],
                            "categories": p.categories,
                            "is_pinned": p.is_pinned,
                            "is_deprecated": p.is_deprecated,
                            "has_nsfw": p.has_nsfw_content,
                            "icon_url": p.icon,
                            "package_url": p.package_url,
                            "dependencies": p.latest.dependencies,
                            "installed": inst is not None,
                            "installed_version": inst.version if inst else "",
                            "has_update": has_upd,
                        }
                    )

                self._send_json(
                    {
                        "has_thunderstore": True,
                        "thunderstore_slug": game.effective_ts_slug,
                        "packages": serialized_pkgs,
                        "categories": sorted(all_cats),
                        "total": total,
                        "total_catalog": len(pkgs),
                        "page": page,
                        "per_page": per_page,
                        "start_index": (start_i + 1) if total > 0 else 0,
                        "end_index": min(start_i + per_page, total),
                        "total_pages": total_pages,
                        "saved_at": self.ctx.ts_client.saved_list_at.get(game.effective_ts_slug),  # Set: a saved copy
                        "network": self.ctx.network.to_api(),
                    }
                )
                return

            if path == "/api/thunderstore/package-detail":
                slug = (qs.get("game") or [""])[0].strip()
                full_name = (qs.get("full_name") or [""])[0].strip().lower()
                game = self.ctx.get_game(slug)
                if not game or not game.has_thunderstore:
                    self._send_json({"error": "Comunidad no disponible"}, 404)
                    return
                pkgs = self.ctx.ts_client.get_packages(game, force_refresh=False)
                pkg = next((p for p in pkgs if p.full_name.lower() == full_name), None)
                if not pkg:
                    self._send_json({"error": "Mod no encontrado"}, 404)
                    return
                self._send_json(
                    {
                        "full_name": pkg.full_name,
                        "name": pkg.name,
                        "owner": pkg.owner,
                        "package_url": pkg.package_url,
                        "donation_link": pkg.donation_link or "",
                        "categories": pkg.categories,
                        "rating": pkg.rating_score,
                        "total_downloads": pkg.total_downloads,
                        "icon_url": pkg.icon,
                        "versions": [
                            {
                                "version_number": v.version_number,
                                "description": v.description,
                                "downloads": v.downloads,
                                "date_created": (v.date_created or "")[:10],
                                "file_size_label": _format_bytes(v.file_size),
                                "dependencies": v.dependencies,
                            }
                            for v in pkg.versions[:20]
                        ],
                    }
                )
                return

            if path == "/api/thunderstore/communities":
                q = (qs.get("q") or [""])[0].strip()
                results = self.ctx.ts_client.search_communities(q, limit=25)
                self._send_json({"communities": results})
                return

            if path == "/api/configs":
                slug = (qs.get("game") or [""])[0].strip()
                game = self.ctx.get_game(slug)
                if not game:
                    self._send_json({"error": "Juego no encontrado"}, 404)
                    return
                prof = self.ctx.storage.get_active_profile(game.slug)
                pdir = self.ctx.storage.profile_dir(game.slug, prof)
                cfg_root = pdir / "BepInEx" / "config"
                files = [p.relative_to(cfg_root).as_posix() for p in list_config_files(pdir)]
                self._send_json({"files": files, "config_dir": str(cfg_root)})
                return

            if path == "/api/configs/read":
                slug = (qs.get("game") or [""])[0].strip()
                rel = (qs.get("file") or [""])[0].strip()
                game = self.ctx.get_game(slug)
                if not game or not rel:
                    self._send_json({"error": "Parámetros inválidos"}, 400)
                    return
                prof = self.ctx.storage.get_active_profile(game.slug)
                cfg_root = (self.ctx.storage.profile_dir(game.slug, prof) / "BepInEx" / "config").resolve()
                target = (cfg_root / rel).resolve()
                if cfg_root not in target.parents or not target.is_file():
                    self._send_json({"error": "Archivo de configuración no encontrado"}, 404)
                    return
                raw_text = target.read_text(encoding="utf-8", errors="replace")
                is_cfg = target.suffix.lower() in (".cfg", ".ini")
                parsed_cfg = parse_bepinex_cfg(target) if is_cfg else None
                self._send_json(
                    {
                        "file": rel,
                        "is_structured": bool(parsed_cfg and parsed_cfg.entries),
                        "sections": parsed_cfg.sections if parsed_cfg else [],
                        "entries": [e.to_dict() for e in parsed_cfg.entries] if parsed_cfg else [],
                        "raw_text": raw_text,
                    }
                )
                return

            if path == "/api/logs":
                slug = (qs.get("game") or [""])[0].strip()
                source = (qs.get("source") or ["logoutput"])[0].strip()
                game = self.ctx.get_game(slug)
                if not game:
                    self._send_json({"error": "Juego no encontrado"}, 404)
                    return
                prof = self.ctx.storage.get_active_profile(game.slug)
                pdir = self.ctx.storage.profile_dir(game.slug, prof)
                gdir = self.ctx.launcher.resolve_game_dir(game)

                loader = get_loader(game.mod_loader)
                candidates = log_candidates(
                    loader, source, pdir, gdir, self.ctx.storage.logs_dir / f"proton-{game.slug}.log"
                )
                self._send_json({"source": source, **read_log(candidates, game.name, loader.display_name)})
                return

            if path == "/api/profiles/export-r2z":
                slug = (qs.get("game") or [""])[0].strip()
                game = self.ctx.get_game(slug)
                if not game:
                    self._send_json({"error": "Juego no encontrado"}, 404)
                    return
                prof = self.ctx.storage.get_active_profile(game.slug)
                r2z_bytes = self.ctx.installer.export_profile_r2z(game.slug, prof)
                safe_prof = re.sub(r"[^A-Za-z0-9_.-]+", "_", prof)
                fname = f"{game.slug}-{safe_prof}.r2z"
                self._send_bytes(
                    r2z_bytes,
                    "application/zip",
                    cache_control="no-store",
                    extra_headers={"Content-Disposition": f'attachment; filename="{fname}"'},
                )
                return

            self._send_json({"error": f"Ruta no encontrada: {path}"}, 404)
        except Exception as exc:
            if is_connection_problem(exc):  # No internet, or offline mode: one clear message, no URL
                self._send_json({"error": friendly_error(exc), "offline": True, "network": self.ctx.network.to_api()}, 503)
                return
            self._send_json({"error": str(exc)}, 500)

    # ---- POST Routes ----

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

    def do_POST(self) -> None:
        if not self._is_trusted_local_origin():
            self._send_json({"error": "Origen no autorizado"}, 403)
            return
        parsed = urlparse(self.path)
        path = unquote(parsed.path)

        try:
            if path == "/api/upload":  # The body is the dropped file itself, streamed to disk (never JSON)
                status, payload = handle_upload(self.headers, self.rfile, self.ctx.uploads)
                self._send_json(payload, status)
                return
            body = self._read_json_body()
            path = thunderstore_route_alias(path, str(body.get("source") or ""))
            nexus_res = handle_nexus_post(self.ctx.nexus, path, body)
            if nexus_res is not None:
                self._send_json(nexus_res[1], nexus_res[0])
                return
            if path == "/api/nexus/register-nxm":
                script = PROJECT_ROOT / "install_desktop.sh"
                if not script.is_file():
                    self._send_json({"error": "No se encontró install_desktop.sh"}, 404)
                    return
                res = subprocess.run(["bash", str(script), "--nxm"], capture_output=True, text=True, timeout=20)
                if res.returncode != 0:
                    self._send_json({"error": res.stderr.strip() or "No se pudo registrar nxm://"}, 500)
                    return
                self._send_json({"ok": True, "message": "Los enlaces nxm:// de Nexus Mods se abrirán con AT Launcher"})
                return

            if path == "/api/dialog/pick":
                chosen = self.ctx.pick_native_file(body)
                self._send_json({"path": chosen or ""})
                return

            if path == "/api/open-path":
                target = str(body.get("target") or "").strip()
                if not target:
                    self._send_json({"error": "Ruta vacía"}, 400)
                    return
                if target.startswith(("http://", "https://")):
                    subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    self._send_json({"ok": True})
                    return
                p = Path(target).expanduser()
                if p.is_file() or (not p.exists() and p.suffix):
                    p = p.parent
                try:
                    if self.ctx.storage.data_dir.resolve() in p.resolve().parents or p.resolve() == self.ctx.storage.data_dir.resolve():
                        p.mkdir(parents=True, exist_ok=True)
                except OSError:
                    pass
                if not p.is_dir():
                    self._send_json({"error": f"La carpeta no existe: {p}"}, 404)
                    return
                subprocess.Popen(["xdg-open", str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._send_json({"ok": True})
                return

            if path == "/api/games/inspect-local":
                target_path = str(body.get("path") or "").strip()
                if not target_path:
                    self._send_json({"error": "Selecciona un ejecutable o carpeta."}, 400)
                    return
                info = inspect_local_game_target(target_path)
                if not info.get("thunderstore_slug"):
                    comm = self.ctx.ts_client.match_community(
                        name=info.get("name", ""),
                        exe_hint=info.get("exe_name", ""),
                        allow_network=True,
                    )
                    if comm:
                        info["thunderstore_slug"] = comm["identifier"]
                        if comm.get("name"):
                            info["name"] = comm["name"]
                self._send_json(info)
                return

            if path == "/api/drop/inspect":
                try:
                    info = inspect_dropped(resolve_dropped_file(body, self.ctx.uploads))
                except SourceUserError as exc:
                    self._send_json({"error": str(exc)}, 400)
                    return
                self._send_json({"ok": True, **info})
                return

            if path == "/api/drop/discard":
                self.ctx.uploads.discard(str(body.get("upload_id") or ""))
                self._send_json({"ok": True})
                return

            if path == "/api/games/import-archive":
                try:
                    src = resolve_dropped_file(body, self.ctx.uploads)
                except SourceUserError as exc:
                    self._send_json({"error": str(exc)}, 400)
                    return
                name = str(body.get("name") or "").strip() or clean_game_name(src.name)
                last_pct = [-1]

                def _unzip_progress(done: int, total: int) -> None:
                    pct = int(done * 100 / total) if total else 0
                    if pct != last_pct[0]:
                        last_pct[0] = pct
                        self.ctx.set_progress(True, f"Descomprimiendo {name}… {pct}%")

                self.ctx.set_progress(True, f"Descomprimiendo {name}…")
                try:
                    dest = extract_game(
                        src, games_dir_for(self.ctx.storage.settings.games_dir), name,
                        self.ctx.storage.cache_dir / "archives", _unzip_progress,
                    )
                except SourceUserError as exc:
                    self._send_json({"error": str(exc)}, 400)
                    return
                finally:
                    self.ctx.set_progress(False, "")
                    self.ctx.uploads.discard(str(body.get("upload_id") or ""))
                exe = find_game_executable(dest)
                # Continue as the add-game route below, as if the user had picked the unzipped game
                body = {
                    "mode": "local",
                    "name": name,
                    "exe_path": str(exe) if exe else str(dest),
                    "install_dir": str(dest),
                    "mod_loader": str(body.get("mod_loader") or ""),
                    "runner": "auto",
                    "managed_install": True,
                }
                path = "/api/games/add"

            if path == "/api/games/add":
                with self.ctx.lock:
                    mode = str(body.get("mode") or "local").strip()  # "local" or "catalog"
                    name = str(body.get("name") or "").strip()
                    ts_slug = str(body.get("thunderstore_slug") or "").strip().lower()
                    steam_appid = str(body.get("steam_appid") or "").strip()
                    artwork_appid = str(body.get("artwork_appid") or steam_appid or "").strip()
                    exe_path = str(body.get("exe_path") or "").strip()
                    install_dir = str(body.get("install_dir") or "").strip()
                    exe_name = str(body.get("exe_name") or "").strip()
                    runner = str(body.get("runner") or "auto").strip()
                    proton_name = str(body.get("proton_name") or "").strip()
                    custom_cover = str(body.get("custom_cover_path") or "").strip()
                    custom_banner = str(body.get("custom_banner_path") or "").strip()
                    raw_loader = str(body.get("mod_loader") or "").strip()  # "" = automatic
                    chosen_loader = normalize_loader_id(raw_loader)  # folder:<path> keeps the path's case
                    if raw_loader and not chosen_loader:
                        self._send_json({"error": f"Cargador de mods desconocido o carpeta no válida: {raw_loader}"}, 400)
                        return

                    if exe_path:
                        ep = Path(exe_path).expanduser()
                        if not ep.exists():
                            self._send_json({"error": f"No existe el archivo o ruta: {exe_path}"}, 400)
                            return
                        if ep.is_dir():
                            install_dir = str(ep)
                            found_exe = find_game_executable(ep, None)
                            exe_path = str(found_exe) if found_exe else ""
                        else:
                            exe_path = str(ep)
                            if not install_dir:
                                install_dir = str(ep.parent)

                    if install_dir:
                        idir = Path(install_dir).expanduser()
                        if not idir.is_dir():
                            self._send_json({"error": f"La carpeta no existe: {install_dir}"}, 400)
                            return
                        install_dir = str(idir)

                    if mode == "local":
                        if not install_dir and not exe_path:
                            self._send_json(
                                {"error": "Selecciona el ejecutable (.exe / binario) o la carpeta del juego local."},
                                400,
                            )
                            return
                        if not name:
                            name = Path(exe_path).stem if exe_path else Path(install_dir).name

                        matched = match_builtin_game(name=name, exe_name=Path(exe_path).name if exe_path else exe_name, ts_slug=ts_slug)
                        if not ts_slug and matched and body.get("auto_match_ts", True):
                            ts_slug = matched.thunderstore_slug
                        if not ts_slug and body.get("auto_match_ts", True):
                            comm = self.ctx.ts_client.match_community(
                                name=name,
                                exe_hint=Path(exe_path).name if exe_path else exe_name,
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
                        existing_installed_steam = any(
                            g.slug == base_slug and g.origin == "steam" and g.is_installed
                            for g in self.ctx.games
                        )
                        final_slug = f"{base_slug}-local" if existing_installed_steam else base_slug
                        # Avoid clobbering another custom local game with a different path unless intentional
                        for cg in self.ctx.storage.settings.custom_games:
                            if cg.get("slug") == final_slug and cg.get("install_dir") != install_dir:
                                idx = 2
                                while any(c.get("slug") == f"{final_slug}-{idx}" for c in self.ctx.storage.settings.custom_games):
                                    idx += 1
                                final_slug = f"{final_slug}-{idx}"
                                break

                        entry = {
                            "slug": final_slug,
                            "name": name,
                            "thunderstore_slug": ts_slug,
                            "steam_appid": None,
                            "artwork_appid": artwork_appid or None,
                            "exe_names": [Path(exe_path).name] if exe_path else ([exe_name] if exe_name else []),
                            "exe_path": exe_path,
                            "install_dir": install_dir,
                            "bepinex_pack_name": matched.bepinex_pack_name if matched else "BepInEx-BepInExPack",
                            "origin": "local",
                            "is_custom": True,
                            "is_local_only": True,
                            "runner": runner,
                            "custom_cover_path": custom_cover,
                            "custom_banner_path": custom_banner,
                        }
                        if chosen_loader:
                            entry["mod_loader"] = chosen_loader
                            entry["mod_loader_custom"] = True
                        if body.get("managed_install"):
                            entry["managed_install"] = True
                        self.ctx.storage.settings.custom_games = [
                            c for c in self.ctx.storage.settings.custom_games if c.get("slug") != final_slug
                        ] + [entry]
                        if final_slug in self.ctx.storage.settings.hidden_games:
                            self.ctx.storage.settings.hidden_games.remove(final_slug)

                        ov = self.ctx.storage.settings.get_game_override(final_slug)
                        ov.game_dir = install_dir
                        ov.exe_path = exe_path
                        if proton_name:
                            ov.proton_name = proton_name
                        if custom_cover:
                            ov.custom_cover_path = custom_cover
                        if custom_banner:
                            ov.custom_banner_path = custom_banner

                        self.ctx.storage.create_profile(final_slug, "Default")
                        self.ctx.artwork.invalidate_game_artwork(final_slug)
                        self.ctx.bump_art_version(final_slug)
                        self.ctx.storage.settings.last_game = final_slug
                        self.ctx.storage.save_settings()
                        state = self.ctx.build_full_state()
                        self._send_json({"ok": True, "added_slug": final_slug, "state": state})
                        return

                    else:
                        # Add from Thunderstore / Steam catalog
                        if not name and not ts_slug:
                            self._send_json({"error": "Ingresa el nombre o el slug de Thunderstore."}, 400)
                            return
                        matched = match_builtin_game(name=name, ts_slug=ts_slug, appid=steam_appid)
                        # A built-in match keeps its own slug (its Thunderstore slug can differ, e.g. Dyson Sphere Program)
                        if matched and (not ts_slug or ts_slug == matched.thunderstore_slug):
                            final_slug = matched.slug
                        else:
                            final_slug = (ts_slug or slugify(name)).lower()
                        if not name:
                            name = matched.name if matched else final_slug

                        if matched and any(bg.slug == final_slug for bg in BUILTIN_GAMES) and not install_dir:
                            if final_slug not in self.ctx.storage.settings.added_catalog_slugs:
                                self.ctx.storage.settings.added_catalog_slugs.append(final_slug)
                        else:
                            entry = {
                                "slug": final_slug,
                                "name": name,
                                "thunderstore_slug": ts_slug or (matched.thunderstore_slug if matched else final_slug),
                                "steam_appid": steam_appid or (matched.steam_appid if matched else None),
                                "artwork_appid": artwork_appid or steam_appid or (matched.artwork_appid if matched else None),
                                "exe_names": [exe_name] if exe_name else (matched.exe_names if matched else []),
                                "exe_path": exe_path,
                                "install_dir": install_dir,
                                "bepinex_pack_name": matched.bepinex_pack_name if matched else "BepInEx-BepInExPack",
                                "origin": "local" if (install_dir and not steam_appid) else "steam",
                                "is_custom": True,
                                "is_local_only": bool(install_dir and not steam_appid),
                                "runner": runner,
                                "custom_cover_path": custom_cover,
                                "custom_banner_path": custom_banner,
                            }
                            if chosen_loader:
                                entry["mod_loader"] = chosen_loader
                                entry["mod_loader_custom"] = True
                            self.ctx.storage.settings.custom_games = [
                                c for c in self.ctx.storage.settings.custom_games if c.get("slug") != final_slug
                            ] + [entry]

                        if final_slug in self.ctx.storage.settings.hidden_games:
                            self.ctx.storage.settings.hidden_games.remove(final_slug)
                        ov = self.ctx.storage.settings.get_game_override(final_slug)
                        if install_dir:
                            ov.game_dir = install_dir
                        if exe_path:
                            ov.exe_path = exe_path
                        if custom_cover:
                            ov.custom_cover_path = custom_cover
                        if custom_banner:
                            ov.custom_banner_path = custom_banner

                        self.ctx.storage.create_profile(final_slug, "Default")
                        self.ctx.artwork.invalidate_game_artwork(final_slug)
                        self.ctx.bump_art_version(final_slug)
                        self.ctx.storage.settings.last_game = final_slug
                        self.ctx.storage.save_settings()
                        state = self.ctx.build_full_state()
                        self._send_json({"ok": True, "added_slug": final_slug, "state": state})
                        return

            if path == "/api/games/update":
                with self.ctx.lock:
                    slug = str(body.get("slug") or "").strip().lower()
                    game = self.ctx.get_game(slug)
                    if not game:
                        self._send_json({"error": "Juego no encontrado"}, 404)
                        return
                    ov = self.ctx.storage.settings.get_game_override(slug)
                    if "game_dir" in body:
                        ov.game_dir = str(body["game_dir"] or "").strip()
                    if "exe_path" in body:
                        ov.exe_path = str(body["exe_path"] or "").strip()
                        if ov.exe_path and Path(ov.exe_path).is_file() and not ov.game_dir:
                            ov.game_dir = str(Path(ov.exe_path).parent)
                    if "proton_name" in body:
                        ov.proton_name = str(body["proton_name"] or "").strip()
                    if "launch_mode" in body:
                        ov.launch_mode = str(body["launch_mode"] or "").strip()
                    if "linux_build" in body:
                        choice = str(body["linux_build"] or "").strip().lower()
                        if choice not in LINUX_BUILDS:
                            self._send_json({"error": f"Versión de Linux no válida: {choice}"}, 400)
                            return
                        ov.linux_build = choice
                    if "extra_launch_args" in body:
                        ov.extra_launch_args = str(body["extra_launch_args"] or "").strip()
                    if "auto_fix_winhttp" in body:
                        ov.auto_fix_winhttp = bool(body["auto_fix_winhttp"])
                    if "bepinex_console" in body:
                        ov.bepinex_console = bool(body["bepinex_console"])
                        active_prof = self.ctx.storage.get_active_profile(slug)
                        configure_bepinex_console(
                            self.ctx.storage.profile_dir(slug, active_prof),
                            enable_console=ov.bepinex_console,
                        )
                    if "custom_cover_path" in body:
                        ov.custom_cover_path = str(body["custom_cover_path"] or "").strip()
                        self.ctx.artwork.invalidate_game_artwork(slug)
                        self.ctx.bump_art_version(slug)
                    if "custom_banner_path" in body:
                        ov.custom_banner_path = str(body["custom_banner_path"] or "").strip()
                        self.ctx.artwork.invalidate_game_artwork(slug)
                        self.ctx.bump_art_version(slug)
                    if body.get("refresh_artwork"):
                        ov.resolved_artwork_appid = ""
                        self.ctx.artwork.invalidate_game_artwork(slug)
                        self.ctx.bump_art_version(slug)

                    # Also update custom_games entry if this is a custom/local game (or persist linked thunderstore_slug)
                    found_custom = False
                    for cg in self.ctx.storage.settings.custom_games:
                        if cg.get("slug") == slug:
                            found_custom = True
                            if "name" in body and str(body["name"]).strip():
                                cg["name"] = str(body["name"]).strip()
                            if "thunderstore_slug" in body:
                                new_ts = str(body["thunderstore_slug"] or "").strip().lower()
                                cg["thunderstore_slug"] = new_ts
                                cg["thunderstore_unlinked"] = not bool(new_ts)
                            if "runner" in body:
                                cg["runner"] = str(body["runner"] or "auto").strip()
                            if "game_dir" in body:
                                cg["install_dir"] = ov.game_dir
                            if "exe_path" in body:
                                cg["exe_path"] = ov.exe_path
                            if "custom_cover_path" in body:
                                cg["custom_cover_path"] = ov.custom_cover_path
                            if "custom_banner_path" in body:
                                cg["custom_banner_path"] = ov.custom_banner_path

                    if "mod_loader" in body:
                        gdir = self.ctx.launcher.resolve_game_dir(game)
                        try:
                            set_game_mod_loader(
                                self.ctx.storage.settings.custom_games,
                                game,
                                str(body["mod_loader"] or ""),
                                (lambda: self.ctx.launcher.clean_game_dir(gdir, game.slug)) if gdir else None,
                            )
                        except ValueError as exc:
                            self._send_json({"error": str(exc)}, 400)
                            return
                        except RuntimeError as exc:  # The game is running: nothing changed
                            self._send_json({"error": str(exc)}, 409)
                            return
                        if "thunderstore_slug" in body and not found_custom:
                            # The entry was just created from the built-in game: apply the new slug to it too
                            ts_val = str(body["thunderstore_slug"] or "").strip().lower()
                            entry = next(c for c in self.ctx.storage.settings.custom_games if c.get("slug") == slug)
                            entry["thunderstore_slug"] = ts_val
                            entry["thunderstore_unlinked"] = not bool(ts_val)
                        found_custom = True

                    if "thunderstore_slug" in body and not found_custom:
                        ts_val = str(body["thunderstore_slug"] or "").strip().lower()
                        entry = {
                            "slug": game.slug,
                            "name": game.name,
                            "thunderstore_slug": ts_val,
                            "thunderstore_unlinked": not bool(ts_val),
                            "steam_appid": game.steam_appid,
                            "artwork_appid": game.artwork_appid,
                            "exe_names": list(game.exe_names),
                            "steam_folder_name": game.steam_folder_name,
                            "bepinex_pack_name": game.bepinex_pack_name,
                            "origin": game.origin,
                            "is_custom": bool(game.is_custom),
                            "is_local_only": game.is_standalone_local,
                        }
                        self.ctx.storage.settings.custom_games.append(entry)

                    if "nexus_domain" in body:
                        try:
                            set_game_nexus_domain(self.ctx.storage.settings.custom_games, game, str(body["nexus_domain"] or ""))
                        except ValueError as exc:
                            self._send_json({"error": str(exc)}, 400)
                            return

                    self.ctx.storage.save_settings()
                    remap = remap_after_loader_change(self.ctx, slug, str(body["mod_loader"] or "")) if "mod_loader" in body else {}
                    self._send_json({"ok": True, **remap, "state": self.ctx.build_full_state()})
                    return

            if path == "/api/games/remove":
                with self.ctx.lock:
                    slug = str(body.get("slug") or "").strip().lower()
                    entry = next((c for c in self.ctx.storage.settings.custom_games if c.get("slug") == slug), None)
                    doomed = (
                        managed_folder_to_delete(entry, games_dir_for(self.ctx.storage.settings.games_dir))
                        if entry and body.get("delete_files") else None
                    )
                    self.ctx.storage.settings.custom_games = [
                        c for c in self.ctx.storage.settings.custom_games if c.get("slug") != slug
                    ]
                    if slug in self.ctx.storage.settings.added_catalog_slugs:
                        self.ctx.storage.settings.added_catalog_slugs.remove(slug)
                    if slug not in self.ctx.storage.settings.hidden_games:
                        # Only add to hidden_games if it's an auto-detected Steam game the user explicitly hid
                        g = self.ctx.get_game(slug)
                        if g and not g.is_custom:
                            self.ctx.storage.settings.hidden_games.append(slug)
                    self.ctx.storage.save_settings()
                    if doomed:
                        shutil.rmtree(doomed, ignore_errors=True)
                    self._send_json({"ok": True, "deleted_files": bool(doomed), "state": self.ctx.build_full_state()})
                    return

            if path == "/api/games/favorite":
                with self.ctx.lock:
                    slug = str(body.get("slug") or "").strip().lower()
                    favs = self.ctx.storage.settings.favorite_games
                    want = body.get("favorite")
                    if want is None:
                        want = slug not in favs
                    if want and slug not in favs:
                        favs.append(slug)
                    elif not want and slug in favs:
                        favs.remove(slug)
                    self.ctx.storage.save_settings()
                    self._send_json({"ok": True, "favorite": bool(want), "favorite_games": list(favs)})
                    return

            if path == "/api/mods/toggle":
                slug = str(body.get("game") or "").strip().lower()
                game = self.ctx.get_game(slug)
                if not game:
                    self._send_json({"error": "Juego no encontrado"}, 404)
                    return
                prof = self.ctx.storage.get_active_profile(game.slug)
                enabled = bool(body.get("enabled", True))
                if body.get("all"):
                    self.ctx.installer.set_all_mods_enabled(game.slug, prof, enabled)
                else:
                    full_name = str(body.get("full_name") or "").strip()
                    self.ctx.installer.set_mod_enabled(game.slug, prof, full_name, enabled)
                self._send_json({"ok": True})
                return

            if path == "/api/mods/uninstall":
                slug = str(body.get("game") or "").strip().lower()
                full_name = str(body.get("full_name") or "").strip()
                game = self.ctx.get_game(slug)
                if not game:
                    self._send_json({"error": "Juego no encontrado"}, 404)
                    return
                prof = self.ctx.storage.get_active_profile(game.slug)
                self.ctx.installer.uninstall_mod(game.slug, prof, full_name)
                self._send_json({"ok": True})
                return

            if path == "/api/network/check":  # "Reintentar": try to reach the internet now
                self.ctx.network.check()
                self._send_json({"ok": True, "network": self.ctx.network.to_api()})
                return

            if path == "/api/mods/install-local":
                slug = str(body.get("game") or "").strip().lower()
                game = self.ctx.get_game(slug)
                if not game:
                    self._send_json({"error": "Juego no encontrado"}, 404)
                    return
                prof = self.ctx.storage.get_active_profile(game.slug)
                file_path = str(body.get("file_path") or "").strip()
                file_name = str(body.get("file_name") or "").strip()
                file_b64 = str(body.get("file_base64") or "").strip()
                if body.get("upload_id") or body.get("path"):  # Dropped on the window
                    try:
                        file_path = str(resolve_dropped_file(body, self.ctx.uploads))
                    except SourceUserError as exc:
                        self._send_json({"error": str(exc)}, 400)
                        return

                if file_b64 and file_name:
                    suffix = Path(file_name).suffix.lower()
                    with tempfile.TemporaryDirectory() as tmpd:
                        tmp_file = Path(tmpd) / Path(file_name).name
                        tmp_file.write_bytes(base64.b64decode(file_b64))
                        installed, _ = self.ctx.installer.install_local_mod(game.slug, prof, tmp_file, loader_id=game.mod_loader)
                elif file_path:
                    try:
                        installed, _ = self.ctx.installer.install_local_mod(game.slug, prof, file_path, loader_id=game.mod_loader)
                    finally:
                        self.ctx.uploads.discard(str(body.get("upload_id") or ""))
                else:
                    self._send_json({"error": "No se proporcionó ningún archivo .zip, .7z, .rar o .dll."}, 400)
                    return

                payload: dict[str, Any] = {"ok": True, "mod": installed.to_dict()}
                try:
                    payload["runtime_installed"] = self.ctx.online.ensure_runtime(game)
                except Exception as exc:  # Offline: the modded launch tries again
                    payload["runtime_error"] = str(exc)
                self._send_json(payload)
                return

            if path == ONLINE_INSTALL:
                game = self.ctx.get_game(str(body.get("game") or "").strip().lower())
                status, payload = handle_online_install(self.ctx.online, game, body)
                self._send_json(payload, status)
                return

            if path == "/api/thunderstore/install":
                slug = str(body.get("game") or "").strip().lower()
                full_name = str(body.get("full_name") or "").strip()
                ver_num = str(body.get("version") or "").strip()
                game = self.ctx.get_game(slug)
                if not game or not game.has_thunderstore:
                    self._send_json({"error": "Este juego no tiene comunidad Thunderstore vinculada."}, 400)
                    return
                prof = self.ctx.storage.get_active_profile(game.slug)
                self.ctx.set_progress(True, f"Preparando instalación de {full_name}...")
                try:
                    pkgs = self.ctx.ts_client.get_packages(game, force_refresh=False)
                    pkg = next((p for p in pkgs if p.full_name.lower() == full_name.lower()), None)
                    if not pkg:
                        self._send_json({"error": f"No se encontró {full_name} en Thunderstore."}, 404)
                        return
                    chosen_ver = (
                        next((v for v in pkg.versions if v.version_number == ver_num), pkg.latest)
                        if ver_num
                        else pkg.latest
                    )
                    self.ctx.installer.install_package(
                        game=game,
                        profile_name=prof,
                        pkg=pkg,
                        packages_index=pkgs,
                        version=chosen_ver,
                        install_dependencies=True,
                        progress_cb=lambda msg: self.ctx.set_progress(True, msg),
                    )
                finally:
                    self.ctx.set_progress(False, "")
                self._send_json({"ok": True, "installed_version": chosen_ver.version_number})
                return

            if path == "/api/mods/update":
                slug = str(body.get("game") or "").strip().lower()
                targets = body.get("full_names") or []
                game = self.ctx.get_game(slug)
                if not game or not game.online_sources:
                    self._send_json({"error": "Juego sin catálogo de mods online"}, 400)
                    return
                prof = self.ctx.storage.get_active_profile(game.slug)
                self.ctx.set_progress(True, "Buscando actualizaciones...")
                updated_count = 0
                report: dict[str, list[str]] = {}
                try:
                    updated_count += self.ctx.online.update(game, targets or None, report=report)
                    if not game.has_thunderstore:
                        raise _NoThunderstore()
                    pkgs = self.ctx.ts_client.get_packages(game, force_refresh=False)
                    mods = self.ctx.storage.load_installed_mods(game.slug, prof)
                    avail = self.ctx.installer.find_available_updates(mods, pkgs)
                    by_full = {p.full_name.lower(): p for p in pkgs}
                    wanted = (
                        {t.lower() for t in targets}
                        if targets
                        else {k.lower() for k in avail.keys()}
                    )
                    items = [(k, v) for k, v in avail.items() if k.lower() in wanted]
                    for idx, (fname, ver) in enumerate(items, start=1):
                        pkg = by_full.get(fname.lower())
                        if not pkg:
                            continue
                        self.ctx.set_progress(
                            True,
                            f"[{idx}/{len(items)}] Actualizando {pkg.name} → v{ver.version_number}...",
                        )
                        try:
                            self.ctx.installer.install_package(
                                game=game,
                                profile_name=prof,
                                pkg=pkg,
                                packages_index=pkgs,
                                version=ver,
                                install_dependencies=True,
                            )
                        except NotAModError:  # A program (a mod manager...): the other updates still run
                            report.setdefault("errors", []).append(f"{pkg.name}: es un programa, no un mod")
                            continue
                        updated_count += 1
                except _NoThunderstore:
                    pass
                finally:
                    self.ctx.set_progress(False, "")
                self._send_json({"ok": True, "updated_count": updated_count, **report})
                return

            if path == "/api/profiles/select":
                slug = str(body.get("game") or "").strip().lower()
                prof = str(body.get("profile") or "Default").strip()
                ov = self.ctx.storage.settings.get_game_override(slug)
                if prof in self.ctx.storage.list_profiles(slug):
                    ov.active_profile = prof
                    self.ctx.storage.save_settings()
                self._send_json({"ok": True, "state": self.ctx.build_full_state()})
                return

            if path == "/api/profiles/create":
                slug = str(body.get("game") or "").strip().lower()
                name = str(body.get("name") or "").strip()
                if not name:
                    self._send_json({"error": "Escribe un nombre para el perfil."}, 400)
                    return
                created = self.ctx.storage.create_profile(slug, name)
                ov = self.ctx.storage.settings.get_game_override(slug)
                ov.active_profile = created
                self.ctx.storage.save_settings()
                self._send_json({"ok": True, "profile": created, "state": self.ctx.build_full_state()})
                return

            if path == "/api/profiles/rename":
                slug = str(body.get("game") or "").strip().lower()
                old_name = str(body.get("old_name") or "").strip()
                new_name = str(body.get("new_name") or "").strip()
                renamed = self.ctx.storage.rename_profile(slug, old_name, new_name)
                self._send_json({"ok": True, "profile": renamed, "state": self.ctx.build_full_state()})
                return

            if path == "/api/profiles/duplicate":
                slug = str(body.get("game") or "").strip().lower()
                src_name = str(body.get("source_name") or "").strip()
                new_name = str(body.get("new_name") or f"{src_name}_copia").strip()
                created = self.ctx.storage.duplicate_profile(slug, src_name, new_name)
                self._send_json({"ok": True, "profile": created, "state": self.ctx.build_full_state()})
                return

            if path == "/api/profiles/delete":
                slug = str(body.get("game") or "").strip().lower()
                prof = str(body.get("profile") or "").strip()
                active = self.ctx.storage.delete_profile(slug, prof)
                self._send_json({"ok": True, "active_profile": active, "state": self.ctx.build_full_state()})
                return

            if path == "/api/profiles/export-code":
                slug = str(body.get("game") or "").strip().lower()
                prof = self.ctx.storage.get_active_profile(slug)
                r2z = self.ctx.installer.export_profile_r2z(slug, prof)
                code = self.ctx.ts_client.upload_profile_code(r2z)
                self._send_json({"ok": True, "code": code})
                return

            if path == "/api/profiles/save-r2z":
                slug = str(body.get("game") or "").strip().lower()
                dest_path = str(body.get("file_path") or "").strip()
                prof = self.ctx.storage.get_active_profile(slug)
                r2z = self.ctx.installer.export_profile_r2z(slug, prof)
                if dest_path:
                    dp = Path(dest_path).expanduser()
                    if not dp.suffix.lower().endswith(".r2z"):
                        dp = dp.with_suffix(".r2z")
                    dp.parent.mkdir(parents=True, exist_ok=True)
                    dp.write_bytes(r2z)
                    self._send_json({"ok": True, "saved_path": str(dp)})
                    return
                self._send_json({"error": "No se seleccionó ruta de destino"}, 400)
                return

            if path == "/api/profiles/import-code":
                slug = str(body.get("game") or "").strip().lower()
                code = str(body.get("code") or "").strip()
                game = self.ctx.get_game(slug)
                if not game or not game.has_thunderstore:
                    self._send_json({"error": "Este juego requiere una comunidad Thunderstore para importar códigos."}, 400)
                    return
                self.ctx.set_progress(True, f"Descargando perfil {code}...")
                try:
                    r2z_bytes = self.ctx.ts_client.download_profile_code(code)
                    pkgs = self.ctx.ts_client.get_packages(game, force_refresh=False)
                    created_prof, count, warnings = self.ctx.installer.import_profile_r2z(
                        game=game,
                        r2z_bytes=r2z_bytes,
                        packages_index=pkgs,
                        progress_cb=lambda m: self.ctx.set_progress(True, m),
                    )
                    self.ctx.storage.settings.get_game_override(slug).active_profile = created_prof
                    self.ctx.storage.save_settings()
                finally:
                    self.ctx.set_progress(False, "")
                self._send_json(
                    {
                        "ok": True,
                        "profile": created_prof,
                        "installed_count": count,
                        "warnings": warnings,
                        "state": self.ctx.build_full_state(),
                    }
                )
                return

            if path == "/api/profiles/import-r2z":
                slug = str(body.get("game") or "").strip().lower()
                file_path = str(body.get("file_path") or "").strip()
                file_b64 = str(body.get("file_base64") or "").strip()
                game = self.ctx.get_game(slug)
                if not game:
                    self._send_json({"error": "Juego no encontrado"}, 404)
                    return
                if file_b64:
                    r2z_bytes = base64.b64decode(file_b64)
                elif file_path and Path(file_path).is_file():
                    r2z_bytes = Path(file_path).read_bytes()
                else:
                    self._send_json({"error": "Archivo .r2z no encontrado"}, 400)
                    return

                self.ctx.set_progress(True, "Importando archivo .r2z...")
                try:
                    pkgs = self.ctx.ts_client.get_packages(game, force_refresh=False) if game.has_thunderstore else []
                    created_prof, count, warnings = self.ctx.installer.import_profile_r2z(
                        game=game,
                        r2z_bytes=r2z_bytes,
                        packages_index=pkgs,
                        progress_cb=lambda m: self.ctx.set_progress(True, m),
                    )
                    self.ctx.storage.settings.get_game_override(slug).active_profile = created_prof
                    self.ctx.storage.save_settings()
                finally:
                    self.ctx.set_progress(False, "")
                self._send_json(
                    {
                        "ok": True,
                        "profile": created_prof,
                        "installed_count": count,
                        "warnings": warnings,
                        "state": self.ctx.build_full_state(),
                    }
                )
                return

            if path == "/api/configs/save":
                slug = str(body.get("game") or "").strip().lower()
                rel = str(body.get("file") or "").strip()
                game = self.ctx.get_game(slug)
                if not game or not rel:
                    self._send_json({"error": "Parámetros inválidos"}, 400)
                    return
                prof = self.ctx.storage.get_active_profile(game.slug)
                cfg_root = (self.ctx.storage.profile_dir(game.slug, prof) / "BepInEx" / "config").resolve()
                target = (cfg_root / rel).resolve()
                if cfg_root not in target.parents or not target.is_file():
                    self._send_json({"error": "Archivo de configuración no encontrado"}, 404)
                    return

                if "raw_text" in body and body.get("mode") == "plain":
                    txt = str(body["raw_text"])
                    if not txt.endswith("\n"):
                        txt += "\n"
                    tmp = target.with_suffix(target.suffix + ".tmp")
                    tmp.write_text(txt, encoding="utf-8")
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
                        ov = self.ctx.storage.settings.get_game_override(game.slug)
                        ov.bepinex_console = console_entry.value.strip().lower() == "true"
                        self.ctx.storage.save_settings()
                self._send_json({"ok": True})
                return

            if path == "/api/proton/fix":
                slug = str(body.get("game") or "").strip().lower()
                action = str(body.get("action") or "apply").strip()
                game = self.ctx.get_game(slug)
                if not game or not game.detected_compatdata_dir:
                    self._send_json({"error": "Este juego no utiliza un prefijo Proton."}, 400)
                    return
                dlls = _proxy_dlls(game)
                changed, msgs = False, []
                if action == "remove":
                    for dll in dlls:
                        ch, m = remove_dll_override(game.detected_compatdata_dir, dll)
                        changed, msgs = changed or ch, msgs + [m]
                else:
                    proton_bin = self.ctx.launcher.resolve_proton_path(game)
                    steam_root = self.ctx.system.primary_steam.root_path if self.ctx.system.primary_steam else None
                    self.ctx.set_progress(True, f"Configurando prefijo Proton y {', '.join(dlls)}=native,builtin...")
                    try:
                        for dll in dlls:
                            ch, m = ensure_dll_override(
                                game.detected_compatdata_dir,
                                dll,
                                "native,builtin",
                                proton_bin=proton_bin,
                                steam_root=steam_root,
                                auto_init_prefix=True,
                            )
                            changed, msgs = changed or ch, msgs + [m]
                    finally:
                        self.ctx.set_progress(False, "")
                msg = " ".join(msgs) or "Este cargador de mods no necesita DLL overrides."
                self._send_json(
                    {
                        "ok": True,
                        "changed": changed,
                        "message": msg,
                        "winhttp_active": all(is_dll_override_native(game.detected_compatdata_dir, d) for d in dlls),
                        "state": self.ctx.build_full_state(),
                    }
                )
                return

            if path == "/api/launch":
                slug = str(body.get("game") or "").strip().lower()
                modded = bool(body.get("modded", True))
                game = self.ctx.get_game(slug)
                if not game:
                    self._send_json({"error": "Juego no encontrado"}, 404)
                    return
                prof = self.ctx.storage.get_active_profile(game.slug)
                if modded:
                    # Balatro mods still in the BepInEx layout of older releases move into lovely/Mods first
                    remap_after_loader_change(self.ctx, game.slug, game.mod_loader)
                    runtime_err = prepare_modded_launch(self.ctx.online, game)
                    if runtime_err:
                        self._send_json({"ok": False, "message": runtime_err, "command": [], "state": self.ctx.build_full_state()}, 400)
                        return
                res = self.ctx.launcher.launch(game=game, profile_name=prof, modded=modded)
                status = 200 if res.ok else 400
                self._send_json(
                    {
                        "ok": res.ok,
                        "message": res.message,
                        "command": res.command,
                        "state": self.ctx.build_full_state(),
                    },
                    status=status,
                )
                return

            if path == "/api/settings/update":
                with self.ctx.lock:
                    s = self.ctx.storage.settings
                    if "default_launch_mode" in body:
                        s.default_launch_mode = str(body["default_launch_mode"])
                    if "default_game" in body:
                        s.default_game = str(body["default_game"])
                    if "last_game" in body:
                        s.last_game = str(body["last_game"])
                    if "library_view_mode" in body:
                        s.library_view_mode = str(body["library_view_mode"])
                    if "language" in body:
                        s.language = str(body["language"])
                    if "auto_fix_winhttp" in body:
                        s.auto_fix_winhttp = bool(body["auto_fix_winhttp"])
                    if "show_nsfw" in body:
                        s.show_nsfw = bool(body["show_nsfw"])
                    if "show_deprecated" in body:
                        s.show_deprecated = bool(body["show_deprecated"])
                    if "offline_mode" in body:
                        s.offline_mode = bool(body["offline_mode"])
                    if "steam_executable" in body:
                        s.steam_executable = str(body["steam_executable"]).strip()
                    if "theme_accent" in body:
                        s.theme_accent = normalize_accent(body["theme_accent"])
                    if "theme_tone" in body:
                        s.theme_tone = normalize_tone(body["theme_tone"])
                    if "games_dir" in body:
                        s.games_dir = str(body["games_dir"] or "").strip()
                    self.ctx.storage.save_settings()
                    self._send_json({"ok": True, "state": self.ctx.build_full_state()})
                    return

            if path == "/api/maintenance/clean-doorstop":
                slug = str(body.get("game") or "").strip().lower()
                game = self.ctx.get_game(slug)
                if not game:
                    self._send_json({"error": "Juego no encontrado"}, 404)
                    return
                gdir = self.ctx.launcher.resolve_game_dir(game)
                if not gdir:
                    self._send_json({"error": "Carpeta del juego no encontrada"}, 400)
                    return
                try:
                    removed = self.ctx.launcher.clean_game_dir(gdir, game.slug)
                except RuntimeError as exc:
                    self._send_json({"error": str(exc)}, 409)
                    return
                msg = (
                    f"Limpiados {len(removed)} archivos de mods del juego ({', '.join(removed[:12])}{'…' if len(removed) > 12 else ''})"
                    if removed
                    else "La carpeta del juego ya estaba 100% limpia (Vanilla)"
                )
                self._send_json({"ok": True, "removed": removed, "message": msg})
                return

            if path == "/api/maintenance/clear-cache":
                freed = self.ctx.storage.clear_cache(include_artwork=bool(body.get("include_artwork", False)))
                self.ctx.ts_client._mem_cache.clear()
                self._send_json(
                    {
                        "ok": True,
                        "freed_bytes": freed,
                        "message": f"Caché vaciada ({_format_bytes(freed)} liberados)" if freed > 0 else "La caché ya estaba vacía",
                    }
                )
                return

            if path == "/api/desktop-integration":
                script = PROJECT_ROOT / "install_desktop.sh"
                if not script.is_file():
                    self._send_json({"error": "No se encontró install_desktop.sh"}, 404)
                    return
                res = subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=20)
                if res.returncode != 0:
                    self._send_json({"error": res.stderr.strip() or "Error al instalar integración"}, 500)
                    return
                self._send_json({"ok": True, "message": "Integración con Ubuntu y enlaces ror2mm:// instalada"})
                return

            if path == "/api/ror2mm":
                uri = str(body.get("uri") or "").strip()
                slug = str(body.get("game") or "").strip().lower()
                parsed_uri = parse_ror2mm_uri(uri)
                if not parsed_uri:
                    self._send_json({"error": f"Enlace ror2mm:// inválido: {uri}"}, 400)
                    return
                full_name, ver_num, _ = parsed_uri
                game = self.ctx.get_game(slug) if slug else (
                    self.ctx.get_game(self.ctx.storage.settings.last_game) or (self.ctx.get_library_games()[0] if self.ctx.get_library_games() else None)
                )
                if not game or not game.has_thunderstore:
                    self._send_json({"error": "Selecciona un juego con Thunderstore primero."}, 400)
                    return
                prof = self.ctx.storage.get_active_profile(game.slug)
                self.ctx.set_progress(True, f"Instalando {full_name} v{ver_num} desde ror2mm://...")
                try:
                    pkgs = self.ctx.ts_client.get_packages(game, force_refresh=False)
                    pkg = next((p for p in pkgs if p.full_name.lower() == full_name.lower()), None)
                    if not pkg:
                        self._send_json({"error": f"El mod {full_name} no pertenece a {game.name}."}, 404)
                        return
                    chosen_ver = next((v for v in pkg.versions if v.version_number == ver_num), pkg.latest)
                    self.ctx.installer.install_package(
                        game=game,
                        profile_name=prof,
                        pkg=pkg,
                        packages_index=pkgs,
                        version=chosen_ver,
                        install_dependencies=True,
                        progress_cb=lambda m: self.ctx.set_progress(True, m),
                    )
                finally:
                    self.ctx.set_progress(False, "")
                self._send_json({"ok": True, "mod": full_name, "version": chosen_ver.version_number, "game": game.slug})
                return

            self._send_json({"error": f"Ruta POST no encontrada: {path}"}, 404)
        except Exception as exc:
            if is_connection_problem(exc):  # No internet, or offline mode: one clear message, no URL
                self._send_json({"error": friendly_error(exc), "offline": True, "network": self.ctx.network.to_api()}, 503)
                return
            self._send_json({"error": str(exc)}, int(HTTPStatus.INTERNAL_SERVER_ERROR))


class ATLauncherHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, host: str, port: int, ctx: BackendContext) -> None:
        self.ctx = ctx
        super().__init__((host, port), ATLauncherRequestHandler)


def start_api_server(
    ctx: BackendContext,
    host: str = "127.0.0.1",
    port: int = 0,
    background: bool = True,
) -> tuple[ATLauncherHTTPServer, str]:
    srv = ATLauncherHTTPServer(host, port, ctx)
    actual_port = srv.server_address[1]
    url = f"http://{host}:{actual_port}"
    if background:
        t = threading.Thread(target=srv.serve_forever, name="atlauncher-http", daemon=True)
        t.start()
    return srv, url
