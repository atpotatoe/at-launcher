"""Model Context Protocol (MCP) stdio server for AT Launcher.

Allows an AI assistant (Antigravity, Claude, Cursor, Codex, etc.) to inspect AT Launcher's state,
diagnose why a game's mods are not loading or crashing, inspect logs/configs, and apply targeted fixes.

Zero external dependencies beyond AT Launcher's own modules; speaks standard MCP JSON-RPC 2.0 over stdio
(supporting both newline-delimited JSON and Content-Length framing).
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path
from typing import Any, BinaryIO, Optional

from atlauncher_shared.loaders import get_loader
from atlauncher_shared.loaders.bepinex import is_il2cpp_preloader
from atlauncher_shared.logs import log_candidates
from atlauncher_shared.programs import NotAModError, check_is_mod

from . import __version__
from .core.config_parser import list_config_files, parse_bepinex_cfg, save_bepinex_cfg_entries
from .core.diagnostics import diagnose_all_games, diagnose_game, inspect_binary_arch
from .core.installer import ModInstaller
from .core.launcher import (
    DEPLOY_MANIFEST,
    LEGACY_DEPLOY_MANIFEST,
    GameLauncher,
    configure_bepinex_console,
    find_bepinex_preloader,
)
from .core.native_linux import (
    BEPINEX_IL2CPP_LINUX,
    DOORSTOP_LINUX,
    ensure_runtime,
    install_libdobby,
    launch_option,
    runtime_dir,
    runtime_ready,
    wrapper_path,
    wrapper_status,
    write_wrapper,
)
from .core.proton_reg import ensure_dll_override, get_dll_override, is_dll_override_native
from .core.storage import StorageManager
from .core.system_detect import detect_and_hydrate_games, detect_system
from .core.thunderstore import ThunderstoreClient
from .games_catalog import get_catalog_and_custom_games
from .models import LINUX_BUILDS, GameDef, SystemInfo

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER_NAME = "atlauncher"

SERVER_INSTRUCTIONS = (
    "AT Launcher MCP server: inspect installed Steam/local games, profiles, mods, BepInEx/MelonLoader/HK API "
    "deployments, Proton/Wine DLL overrides, native Linux Steam hooks, and logs. "
    "Start troubleshooting with diagnose_game or diagnose_all_games, read logs with read_logs, and use "
    "targeted repair tools (fix_dll_override, sync_doorstop, clean_game_dir, toggle_mod, uninstall_mod, "
    "update_game_override, update_config, prepare_native_linux_hook) when fixing problems."
)


class ATLauncherService:
    """Stateless-per-call facade over AT Launcher core modules (reloads settings on every call)."""

    def __init__(
        self,
        config_path: Optional[Path] = None,
        system: Optional[SystemInfo] = None,
    ) -> None:
        self._config_path = Path(config_path) if config_path else None
        self._fixed_system = system
        self.system: SystemInfo
        self.storage: StorageManager
        self.launcher: GameLauncher
        self.games: list[GameDef] = []
        self.refresh()

    def refresh(self) -> None:
        self.system = self._fixed_system if self._fixed_system is not None else detect_system()
        self.storage = StorageManager(self.system, config_path=self._config_path)
        self.launcher = GameLauncher(self.system, self.storage)
        base_games = get_catalog_and_custom_games(self.storage.settings.custom_games)
        self.games = detect_and_hydrate_games(
            self.system,
            base_games,
            self.storage.settings.game_overrides,
            self.storage.compatdata_root,
        )

    def _make_installer(self) -> ModInstaller:
        return ModInstaller(self.storage, ThunderstoreClient(self.storage))

    def resolve_game(self, identifier: str) -> GameDef:
        needle = (identifier or "").strip().lower()
        if not needle:
            raise ValueError("Debes indicar el slug, nombre o AppID de Steam del juego.")
        # Exact slug or Steam AppID first
        for g in self.games:
            if g.slug.lower() == needle or (g.steam_appid and str(g.steam_appid) == needle):
                return g
        # Exact name
        for g in self.games:
            if g.name.lower() == needle:
                return g
        # Partial match (prefer installed games)
        installed_matches = [g for g in self.games if g.is_installed and (needle in g.slug.lower() or needle in g.name.lower())]
        if len(installed_matches) == 1:
            return installed_matches[0]
        all_matches = [g for g in self.games if needle in g.slug.lower() or needle in g.name.lower()]
        if len(all_matches) == 1:
            return all_matches[0]
        if installed_matches:
            names = ", ".join(f"{g.name} ({g.slug})" for g in installed_matches[:6])
            raise ValueError(f"'{identifier}' coincide con varios juegos instalados: {names}. Usa el slug exacto.")
        raise ValueError(f"Juego no encontrado: '{identifier}'. Usa list_games para ver los slugs disponibles.")

    # --- Tool implementations ------------------------------------------------------------------------------

    def get_system_status(self) -> dict[str, Any]:
        self.refresh()
        primary = self.system.primary_steam
        runtimes = {}
        for pin in (DOORSTOP_LINUX, BEPINEX_IL2CPP_LINUX):
            rdir = runtime_dir(self.storage.data_dir, pin)
            runtimes[pin.key] = {
                "label": pin.label,
                "path": str(rdir),
                "ready": runtime_ready(rdir, pin),
            }
        wpath = wrapper_path(self.storage.data_dir)
        installed_count = sum(1 for g in self.games if g.is_installed)
        return {
            "atlauncher_version": __version__,
            "os": self.system.os_name,
            "distro_id": self.system.distro_id,
            "kernel": self.system.kernel,
            "arch": self.system.arch,
            "config_path": str(self.storage.config_path),
            "data_dir": str(self.storage.data_dir),
            "profiles_root": str(self.storage.profiles_root),
            "logs_dir": str(self.storage.logs_dir),
            "default_launch_mode": self.storage.settings.default_launch_mode,
            "auto_fix_winhttp": self.storage.settings.auto_fix_winhttp,
            "offline_mode": self.storage.settings.offline_mode,
            "primary_steam": (
                {
                    "kind": primary.kind,
                    "root_path": primary.root_path,
                    "executable": primary.executable,
                    "library_paths": primary.library_paths,
                    "proton_versions": sorted(primary.proton_versions.keys()),
                }
                if primary
                else None
            ),
            "native_linux_wrapper": {
                "path": str(wpath),
                "exists": wpath.is_file(),
                "launch_option": launch_option(self.storage.data_dir),
            },
            "native_linux_runtimes": runtimes,
            "installed_games_count": installed_count,
            "total_catalog_games": len(self.games),
        }

    def list_games(
        self,
        installed_only: bool = True,
        modded_only: bool = False,
        search: str = "",
    ) -> dict[str, Any]:
        self.refresh()
        q = (search or "").strip().lower()
        items: list[dict[str, Any]] = []
        for g in self.games:
            if installed_only and not g.is_installed:
                continue
            if q and q not in g.name.lower() and q not in g.slug.lower() and q != str(g.steam_appid or ""):
                continue
            active_prof = self.storage.get_active_profile(g.slug)
            mods = self.storage.load_installed_mods(g.slug, active_prof)
            if modded_only and not mods:
                continue
            resolved_dir = self.launcher.resolve_game_dir(g)
            items.append(
                {
                    "slug": g.slug,
                    "name": g.name,
                    "steam_appid": g.steam_appid or "",
                    "is_installed": bool(g.is_installed),
                    "is_windows_game": bool(g.is_windows_game),
                    "mod_loader": getattr(g, "mod_loader", "bepinex") or "bepinex",
                    "active_profile": active_prof,
                    "mods_count": len(mods),
                    "enabled_mods_count": sum(1 for m in mods if m.enabled),
                    "detected_install_dir": g.detected_install_dir or "",
                    "resolved_game_dir": str(resolved_dir) if resolved_dir else "",
                    "nested_exe_dir": bool(
                        g.detected_install_dir
                        and resolved_dir
                        and Path(g.detected_install_dir).is_dir()
                        and Path(g.detected_install_dir).resolve() != resolved_dir.resolve()
                    ),
                }
            )
        items.sort(key=lambda x: (not x["is_installed"], x["name"].lower()))
        return {"count": len(items), "games": items}

    def diagnose_game_tool(self, game: str, profile: Optional[str] = None) -> dict[str, Any]:
        self.refresh()
        g = self.resolve_game(game)
        return diagnose_game(self.system, self.storage, self.launcher, g, profile_name=profile or None)

    def diagnose_all_games_tool(self, installed_only: bool = True) -> dict[str, Any]:
        self.refresh()
        return diagnose_all_games(self.system, self.storage, self.launcher, self.games, installed_only=installed_only)

    def list_mods(self, game: str, profile: Optional[str] = None) -> dict[str, Any]:
        self.refresh()
        g = self.resolve_game(game)
        prof = profile or self.storage.get_active_profile(g.slug)
        pdir = self.storage.profile_dir(g.slug, prof)
        mods = self.storage.load_installed_mods(g.slug, prof)
        out = []
        for m in mods:
            missing = [rel for rel in m.installed_files if not (pdir / rel).exists()]
            is_program = False
            if not m.is_bepinex_pack and m.installed_files:
                try:
                    check_is_mod(m.full_name, list(m.installed_files))
                except NotAModError:
                    is_program = True
            out.append(
                {
                    "full_name": m.full_name,
                    "name": m.name,
                    "author": m.author,
                    "version": m.version,
                    "enabled": m.enabled,
                    "loader": getattr(m, "loader", ""),
                    "source": getattr(m, "source", ""),
                    "is_runtime_pack": m.is_bepinex_pack,
                    "is_program_package": is_program,
                    "files_count": len(m.installed_files),
                    "missing_files_count": len(missing),
                    "missing_files_sample": missing[:5],
                    "dependencies": list(m.dependencies),
                }
            )
        return {
            "game": g.slug,
            "name": g.name,
            "profile": prof,
            "profile_dir": str(pdir),
            "mods": out,
        }

    def read_logs(
        self,
        game: str,
        source: str = "logoutput",
        profile: Optional[str] = None,
        tail_lines: int = 120,
        errors_only: bool = False,
    ) -> dict[str, Any]:
        self.refresh()
        g = self.resolve_game(game)
        prof = profile or self.storage.get_active_profile(g.slug)
        pdir = self.storage.profile_dir(g.slug, prof)
        gdir = self.launcher.resolve_game_dir(g)
        loader = get_loader(getattr(g, "mod_loader", "bepinex") or "bepinex")
        proc_log = self.storage.logs_dir / f"proton-{g.slug}.log"
        tail_n = max(1, min(int(tail_lines or 120), 2000))

        if source == "doorstop_ini":
            ini = (gdir / "doorstop_config.ini") if gdir else None
            if ini and ini.is_file():
                txt = ini.read_text(encoding="utf-8", errors="replace")
                return {"game": g.slug, "source": source, "path": str(ini), "exists": True, "content": txt}
            return {"game": g.slug, "source": source, "path": str(ini or ""), "exists": False, "content": ""}

        cands = log_candidates(loader, source, pdir, gdir, proc_log)
        existing = [c for c in cands if c.is_file()]
        if not existing:
            return {
                "game": g.slug,
                "source": source,
                "exists": False,
                "checked_paths": [str(c) for c in cands],
                "content": "",
            }
        # Prefer profile log if source == "logoutput" and both exist, else newest
        chosen = max(existing, key=lambda c: c.stat().st_mtime)
        lines = chosen.read_text(encoding="utf-8", errors="replace").splitlines()
        if errors_only:
            keys = ("[error", "[fatal", "[warning", "exception", "could not load", "not found", "failed")
            lines = [ln for ln in lines if any(k in ln.lower() for k in keys)]
        return {
            "game": g.slug,
            "source": source,
            "path": str(chosen),
            "all_existing_logs": [str(c) for c in existing],
            "exists": True,
            "total_lines": len(lines),
            "content": "\n".join(lines[-tail_n:]),
        }

    def inspect_game_files(self, game: str, profile: Optional[str] = None) -> dict[str, Any]:
        self.refresh()
        g = self.resolve_game(game)
        prof = profile or self.storage.get_active_profile(g.slug)
        pdir = self.storage.profile_dir(g.slug, prof)
        gdir = self.launcher.resolve_game_dir(g)
        outer = Path(g.detected_install_dir) if (g.detected_install_dir and Path(g.detected_install_dir).is_dir()) else None

        def _snap(d: Optional[Path]) -> list[dict[str, Any]]:
            if not d or not d.is_dir():
                return []
            out = []
            for p in sorted(d.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:80]:
                item: dict[str, Any] = {
                    "name": p.name,
                    "type": "symlink" if p.is_symlink() else ("dir" if p.is_dir() else "file"),
                }
                if p.is_file() and p.suffix.lower() in (".exe", ".dll", ".so", ".x86_64"):
                    item["arch"] = inspect_binary_arch(p)
                if p.is_file():
                    try:
                        item["size"] = p.stat().st_size
                    except OSError:
                        pass
                out.append(item)
            return out

        result: dict[str, Any] = {
            "game": g.slug,
            "resolved_game_dir": str(gdir) if gdir else "",
            "resolved_dir_entries": _snap(gdir),
            "profile_dir": str(pdir),
            "profile_dir_entries": _snap(pdir),
        }
        if outer and gdir and outer.resolve() != gdir.resolve():
            result["outer_install_dir"] = str(outer)
            result["outer_dir_entries"] = _snap(outer)
        return result

    def read_config(
        self,
        game: str,
        file: str = "",
        profile: Optional[str] = None,
    ) -> dict[str, Any]:
        self.refresh()
        g = self.resolve_game(game)
        prof = profile or self.storage.get_active_profile(g.slug)
        pdir = self.storage.profile_dir(g.slug, prof)
        cfg_root = pdir / "BepInEx" / "config"
        files = list_config_files(pdir)
        rels = [p.relative_to(cfg_root).as_posix() for p in files]
        if not file:
            return {"game": g.slug, "profile": prof, "config_root": str(cfg_root), "files": rels}
        target = (cfg_root / file).resolve()
        try:
            target.relative_to(cfg_root.resolve())
        except ValueError as exc:
            raise ValueError("Ruta de configuración fuera de BepInEx/config.") from exc
        if not target.is_file():
            raise ValueError(f"Archivo de configuración no encontrado: {file}. Disponibles: {rels}")
        if target.suffix.lower() == ".cfg":
            parsed = parse_bepinex_cfg(target)
            return {
                "game": g.slug,
                "profile": prof,
                "file": file,
                "path": str(target),
                "is_structured": True,
                "sections": parsed.sections,
                "entries": [e.to_dict() for e in parsed.entries],
            }
        return {
            "game": g.slug,
            "profile": prof,
            "file": file,
            "path": str(target),
            "is_structured": False,
            "content": target.read_text(encoding="utf-8", errors="replace"),
        }

    def update_config(
        self,
        game: str,
        file: str,
        section: str,
        key: str,
        value: str,
        profile: Optional[str] = None,
    ) -> dict[str, Any]:
        self.refresh()
        g = self.resolve_game(game)
        prof = profile or self.storage.get_active_profile(g.slug)
        pdir = self.storage.profile_dir(g.slug, prof)
        cfg_root = pdir / "BepInEx" / "config"
        target = (cfg_root / file).resolve()
        try:
            target.relative_to(cfg_root.resolve())
        except ValueError as exc:
            raise ValueError("Ruta de configuración fuera de BepInEx/config.") from exc
        if not target.is_file():
            raise ValueError(f"Archivo de configuración no encontrado: {file}")
        parsed = parse_bepinex_cfg(target)
        match = next(
            (e for e in parsed.entries if e.section.lower() == section.lower() and e.key.lower() == key.lower()),
            None,
        )
        if not match:
            raise ValueError(f"No se encontró [{section}] {key} en {file}.")
        old_val = match.value
        save_bepinex_cfg_entries(target, [{"line_index": match.line_index, "value": str(value)}])
        return {
            "ok": True,
            "game": g.slug,
            "file": file,
            "section": match.section,
            "key": match.key,
            "old_value": old_val,
            "new_value": str(value),
        }

    def fix_dll_override(
        self,
        game: str,
        dll: Optional[str] = None,
        mode: str = "native,builtin",
    ) -> dict[str, Any]:
        self.refresh()
        g = self.resolve_game(game)
        if not g.is_windows_game:
            return {"ok": False, "message": f"{g.name} es un juego nativo de Linux; no usa overrides DLL de Wine/Proton."}
        if not g.detected_compatdata_dir:
            return {"ok": False, "message": f"No se encontró directorio compatdata para {g.name}."}
        loader = get_loader(getattr(g, "mod_loader", "bepinex") or "bepinex")
        dlls = [dll.strip()] if (dll and dll.strip()) else (list(loader.wine_dll_overrides) if loader.deploys_into_game_dir else ["winhttp"])
        if not dlls:
            dlls = ["winhttp"]
        proton_bin = self.launcher.resolve_proton_path(g)
        steam_root = self.system.primary_steam.root_path if self.system.primary_steam else None
        results = []
        all_ok = True
        for d in dlls:
            changed, msg = ensure_dll_override(
                g.detected_compatdata_dir,
                d,
                mode,
                proton_bin=proton_bin,
                steam_root=steam_root,
                auto_init_prefix=g.is_standalone_local,
            )
            now_ok = is_dll_override_native(g.detected_compatdata_dir, d)
            all_ok = all_ok and now_ok
            results.append(
                {
                    "dll": d,
                    "changed": changed,
                    "value": get_dll_override(g.detected_compatdata_dir, d),
                    "native_ok": now_ok,
                    "message": msg,
                }
            )
        return {"ok": all_ok, "game": g.slug, "compatdata_dir": g.detected_compatdata_dir, "results": results}

    def clean_game_dir(self, game: str, include_outer_dir: bool = True) -> dict[str, Any]:
        self.refresh()
        g = self.resolve_game(game)
        gdir = self.launcher.resolve_game_dir(g)
        if not gdir:
            raise ValueError(f"No se encontró la carpeta de instalación de {g.name}.")
        removed = self.launcher.clean_game_dir(gdir, g.slug)
        removed_outer: list[str] = []
        if include_outer_dir and g.detected_install_dir and Path(g.detected_install_dir).is_dir():
            outer = Path(g.detected_install_dir)
            if outer.resolve() != gdir.resolve() and any(
                (outer / mp).is_file() for mp in (DEPLOY_MANIFEST, LEGACY_DEPLOY_MANIFEST)
            ):
                removed_outer = self.launcher.clean_game_dir(outer)
        return {
            "ok": True,
            "game": g.slug,
            "game_dir": str(gdir),
            "removed": removed,
            "removed_from_outer_dir": removed_outer,
        }

    def sync_doorstop(
        self,
        game: str,
        modded: bool = True,
        profile: Optional[str] = None,
        clean_stale_outer: bool = True,
    ) -> dict[str, Any]:
        self.refresh()
        g = self.resolve_game(game)
        gdir = self.launcher.resolve_game_dir(g)
        if not gdir:
            raise ValueError(f"No se encontró la carpeta de instalación de {g.name}.")
        loader = get_loader(getattr(g, "mod_loader", "bepinex") or "bepinex")
        if loader.deploys_into_game_dir:
            raise ValueError(
                f"{g.name} usa {loader.display_name} (cargador en carpeta del juego), no Doorstop de BepInEx."
            )
        prof = profile or self.storage.get_active_profile(g.slug)
        pdir = self.storage.profile_dir(g.slug, prof)
        preloader = find_bepinex_preloader(pdir)
        if modded and not preloader:
            raise ValueError(f"BepInExPack no está instalado en el perfil '{prof}' de {g.name}.")

        removed_outer: list[str] = []
        if clean_stale_outer and g.detected_install_dir and Path(g.detected_install_dir).is_dir():
            outer = Path(g.detected_install_dir)
            if outer.resolve() != gdir.resolve() and any(
                (outer / mp).is_file() for mp in (DEPLOY_MANIFEST, LEGACY_DEPLOY_MANIFEST)
            ):
                removed_outer = self.launcher.clean_game_dir(outer)

        doorstop_major, preloader_out = self.launcher.deploy_doorstop(
            game=g, profile_name=prof, game_dir=gdir, modded=modded
        )
        return {
            "ok": True,
            "game": g.slug,
            "profile": prof,
            "game_dir": str(gdir),
            "modded": modded,
            "doorstop_major": doorstop_major,
            "preloader": str(preloader_out) if preloader_out else "",
            "removed_from_outer_dir": removed_outer,
        }

    def toggle_mod(
        self,
        game: str,
        full_name: str,
        enabled: bool,
        profile: Optional[str] = None,
    ) -> dict[str, Any]:
        self.refresh()
        g = self.resolve_game(game)
        prof = profile or self.storage.get_active_profile(g.slug)
        mods = self.storage.load_installed_mods(g.slug, prof)
        match = next((m for m in mods if m.full_name.lower() == full_name.strip().lower()), None)
        if not match:
            raise ValueError(f"Mod '{full_name}' no encontrado en el perfil '{prof}' de {g.name}.")
        installer = self._make_installer()
        updated = installer.set_mod_enabled(g.slug, prof, match.full_name, bool(enabled))
        after = next((m for m in updated if m.full_name.lower() == match.full_name.lower()), match)
        return {
            "ok": True,
            "game": g.slug,
            "profile": prof,
            "full_name": after.full_name,
            "enabled": after.enabled,
        }

    def uninstall_mod(
        self,
        game: str,
        full_name: str,
        profile: Optional[str] = None,
        keep_configs: bool = True,
    ) -> dict[str, Any]:
        self.refresh()
        g = self.resolve_game(game)
        prof = profile or self.storage.get_active_profile(g.slug)
        mods = self.storage.load_installed_mods(g.slug, prof)
        match = next((m for m in mods if m.full_name.lower() == full_name.strip().lower()), None)
        if not match:
            raise ValueError(f"Mod '{full_name}' no encontrado en el perfil '{prof}' de {g.name}.")
        installer = self._make_installer()
        remaining = installer.uninstall_mod(g.slug, prof, match.full_name, keep_configs=bool(keep_configs))
        return {
            "ok": True,
            "game": g.slug,
            "profile": prof,
            "uninstalled": match.full_name,
            "remaining_mods_count": len(remaining),
        }

    def update_game_override(
        self,
        game: str,
        game_dir: Optional[str] = None,
        exe_path: Optional[str] = None,
        launch_mode: Optional[str] = None,
        extra_launch_args: Optional[str] = None,
        active_profile: Optional[str] = None,
        auto_fix_winhttp: Optional[bool] = None,
        bepinex_console: Optional[bool] = None,
        linux_build: Optional[str] = None,
    ) -> dict[str, Any]:
        self.refresh()
        g = self.resolve_game(game)
        ov = self.storage.settings.get_game_override(g.slug)
        changed: dict[str, Any] = {}

        if game_dir is not None:
            clean = str(game_dir).strip()
            if clean and not Path(clean).is_dir():
                raise ValueError(f"La carpeta game_dir no existe: {clean}")
            ov.game_dir = clean
            changed["game_dir"] = clean
        if exe_path is not None:
            clean = str(exe_path).strip()
            if clean and not Path(clean).is_file():
                raise ValueError(f"El ejecutable exe_path no existe: {clean}")
            ov.exe_path = clean
            changed["exe_path"] = clean
        if launch_mode is not None:
            clean = str(launch_mode).strip()
            if clean not in ("", "steam_hybrid", "steam_cli", "proton_direct"):
                raise ValueError(f"launch_mode no válido: {clean}")
            ov.launch_mode = clean
            changed["launch_mode"] = clean
        if extra_launch_args is not None:
            ov.extra_launch_args = str(extra_launch_args)
            changed["extra_launch_args"] = ov.extra_launch_args
        if active_profile is not None:
            profiles = self.storage.list_profiles(g.slug)
            if active_profile not in profiles:
                raise ValueError(f"Perfil '{active_profile}' no existe. Perfiles disponibles: {profiles}")
            ov.active_profile = active_profile
            changed["active_profile"] = active_profile
        if auto_fix_winhttp is not None:
            ov.auto_fix_winhttp = bool(auto_fix_winhttp)
            changed["auto_fix_winhttp"] = ov.auto_fix_winhttp
        if bepinex_console is not None:
            ov.bepinex_console = bool(bepinex_console)
            changed["bepinex_console"] = ov.bepinex_console
            pdir = self.storage.profile_dir(g.slug, ov.active_profile or "Default")
            configure_bepinex_console(pdir, enable_console=ov.bepinex_console)
        if linux_build is not None:
            clean = str(linux_build).strip()
            if clean not in LINUX_BUILDS:
                raise ValueError(f"linux_build debe ser uno de {LINUX_BUILDS}, recibido: {clean!r}")
            ov.linux_build = clean
            changed["linux_build"] = clean

        self.storage.save_settings()
        return {"ok": True, "game": g.slug, "updated": changed, "override": ov.to_dict()}

    def prepare_native_linux_hook(
        self,
        game: str,
        download_runtime: bool = False,
    ) -> dict[str, Any]:
        self.refresh()
        g = self.resolve_game(game)
        wpath = write_wrapper(self.storage.data_dir)
        steam_root = self.system.primary_steam.root_path if self.system.primary_steam else None
        status = (
            wrapper_status(self.storage.data_dir, str(g.steam_appid), steam_root)
            if g.steam_appid
            else {"launch_option": launch_option(self.storage.data_dir)}
        )

        runtime_info: Optional[dict[str, Any]] = None
        prof = self.storage.get_active_profile(g.slug)
        pdir = self.storage.profile_dir(g.slug, prof)
        preloader = find_bepinex_preloader(pdir)
        il2cpp = bool(preloader and is_il2cpp_preloader(preloader))
        pin = BEPINEX_IL2CPP_LINUX if il2cpp else DOORSTOP_LINUX
        rdir = runtime_dir(self.storage.data_dir, pin)

        if download_runtime:
            ts = ThunderstoreClient(self.storage)
            rt = ensure_runtime(pin, self.storage.data_dir, ts.session, self.storage.downloads_cache_dir)
            dobby = install_libdobby(rt, pdir) if il2cpp else None
            runtime_info = {
                "runtime": pin.key,
                "ready": True,
                "path": str(rt.root),
                "libdobby_installed": str(dobby) if dobby else "",
            }
        else:
            runtime_info = {
                "runtime": pin.key,
                "ready": runtime_ready(rdir, pin),
                "path": str(rdir),
            }

        return {
            "ok": True,
            "game": g.slug,
            "steam_appid": g.steam_appid or "",
            "wrapper_path": str(wpath),
            "status": status,
            "runtime": runtime_info,
            "instructions": (
                f"En Steam → Propiedades de {g.name} → General → Opciones de lanzamiento, pega:\n"
                f"{launch_option(self.storage.data_dir)}"
            ),
        }


# --- MCP Tool / Resource / Prompt Catalog ------------------------------------------------------------------


TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_system_status",
        "description": "Get AT Launcher version, paths, Steam installations, Proton versions, and native Linux runtime status.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "list_games",
        "description": "List games detected by AT Launcher with their install dir, resolved exe dir, mod loader, and mod counts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "installed_only": {"type": "boolean", "default": True, "description": "Only include installed games."},
                "modded_only": {"type": "boolean", "default": False, "description": "Only include games with mods installed."},
                "search": {"type": "string", "default": "", "description": "Optional substring filter by name, slug, or AppID."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "diagnose_game",
        "description": (
            "Run a deep read-only diagnostic on a specific game: nested exe folders, binary architecture, Unity Mono vs IL2CPP, "
            "mod loader compatibility, Proton user.reg DLL overrides, Steam launch options, native Linux hook, Doorstop config, "
            "profile mod hygiene, and loader logs."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "game": {"type": "string", "description": "Game slug, display name, or Steam AppID (e.g. 'how-to-fish', '4001890')."},
                "profile": {"type": "string", "description": "Optional profile name; defaults to the game's active profile."},
            },
            "required": ["game"],
            "additionalProperties": False,
        },
    },
    {
        "name": "diagnose_all_games",
        "description": "Run full diagnostics across all installed games in AT Launcher and summarize healthy games, warnings, and errors.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "installed_only": {"type": "boolean", "default": True, "description": "Only diagnose installed games."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_mods",
        "description": "List all mods installed in a game's profile, including enabled state, file counts, missing files, and installer/program flags.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "game": {"type": "string", "description": "Game slug, name, or Steam AppID."},
                "profile": {"type": "string", "description": "Optional profile name; defaults to active profile."},
            },
            "required": ["game"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_logs",
        "description": "Read BepInEx LogOutput.log, MelonLoader Latest.log, Preloader.log, AT Launcher proton-<game>.log, or doorstop_config.ini.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "game": {"type": "string", "description": "Game slug, name, or Steam AppID."},
                "source": {
                    "type": "string",
                    "enum": ["logoutput", "preloader", "proton", "doorstop_ini"],
                    "default": "logoutput",
                    "description": "Which log/config source to read.",
                },
                "profile": {"type": "string", "description": "Optional profile name."},
                "tail_lines": {"type": "integer", "default": 120, "description": "Maximum number of trailing lines to return."},
                "errors_only": {"type": "boolean", "default": False, "description": "Return only error/warning/exception lines."},
            },
            "required": ["game"],
            "additionalProperties": False,
        },
    },
    {
        "name": "inspect_game_files",
        "description": "Inspect top-level files and binary architectures inside a game's resolved directory, outer Steam directory (if nested), and active profile.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "game": {"type": "string", "description": "Game slug, name, or Steam AppID."},
                "profile": {"type": "string", "description": "Optional profile name."},
            },
            "required": ["game"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_config",
        "description": "List BepInEx config files for a game profile, or read/parse a specific config file.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "game": {"type": "string", "description": "Game slug, name, or Steam AppID."},
                "file": {"type": "string", "default": "", "description": "Relative path under BepInEx/config (omit to list all files)."},
                "profile": {"type": "string", "description": "Optional profile name."},
            },
            "required": ["game"],
            "additionalProperties": False,
        },
    },
    {
        "name": "update_config",
        "description": "Update a single key in a BepInEx .cfg file for a game profile.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "game": {"type": "string", "description": "Game slug, name, or Steam AppID."},
                "file": {"type": "string", "description": "Relative path under BepInEx/config (e.g. 'BepInEx.cfg')."},
                "section": {"type": "string", "description": "INI section name (e.g. 'Logging.Console')."},
                "key": {"type": "string", "description": "Setting key name (e.g. 'Enabled')."},
                "value": {"type": "string", "description": "New value as string."},
                "profile": {"type": "string", "description": "Optional profile name."},
            },
            "required": ["game", "file", "section", "key", "value"],
            "additionalProperties": False,
        },
    },
    {
        "name": "fix_dll_override",
        "description": "Ensure the required Wine/Proton DLL override (e.g. winhttp=native,builtin or version=native,builtin) is written in the game's compatdata user.reg.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "game": {"type": "string", "description": "Game slug, name, or Steam AppID."},
                "dll": {"type": "string", "description": "Optional DLL name (defaults to the loader's required proxy DLL, e.g. 'winhttp' or 'version')."},
                "mode": {"type": "string", "default": "native,builtin", "description": "Wine override mode (default 'native,builtin')."},
            },
            "required": ["game"],
            "additionalProperties": False,
        },
    },
    {
        "name": "clean_game_dir",
        "description": "Remove AT Launcher-deployed Doorstop/loader files from a game directory (and any stale files from an outer Steam folder) and restore backups.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "game": {"type": "string", "description": "Game slug, name, or Steam AppID."},
                "include_outer_dir": {"type": "boolean", "default": True, "description": "Also clean stale Doorstop files in outer Steam install dir if nested."},
            },
            "required": ["game"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sync_doorstop",
        "description": "Deploy or update BepInEx Doorstop files (winhttp.dll, doorstop_config.ini) into the resolved game executable directory without launching Steam.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "game": {"type": "string", "description": "Game slug, name, or Steam AppID."},
                "modded": {"type": "boolean", "default": True, "description": "True to enable mods, False to switch Doorstop off (Vanilla)."},
                "profile": {"type": "string", "description": "Optional profile name."},
                "clean_stale_outer": {"type": "boolean", "default": True, "description": "Clean stale Doorstop files from outer Steam folder if nested."},
            },
            "required": ["game"],
            "additionalProperties": False,
        },
    },
    {
        "name": "toggle_mod",
        "description": "Enable or disable a specific mod in a game's profile.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "game": {"type": "string", "description": "Game slug, name, or Steam AppID."},
                "full_name": {"type": "string", "description": "Mod full_name as returned by list_mods (e.g. 'Author-ModName')."},
                "enabled": {"type": "boolean", "description": "True to enable, False to disable."},
                "profile": {"type": "string", "description": "Optional profile name."},
            },
            "required": ["game", "full_name", "enabled"],
            "additionalProperties": False,
        },
    },
    {
        "name": "uninstall_mod",
        "description": "Uninstall a mod from a game's profile (useful for removing broken mods or external installer packages).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "game": {"type": "string", "description": "Game slug, name, or Steam AppID."},
                "full_name": {"type": "string", "description": "Mod full_name as returned by list_mods."},
                "profile": {"type": "string", "description": "Optional profile name."},
                "keep_configs": {"type": "boolean", "default": True, "description": "Preserve user config files."},
            },
            "required": ["game", "full_name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "update_game_override",
        "description": "Update AT Launcher per-game overrides (game_dir, exe_path, launch_mode, extra_launch_args, active_profile, auto_fix_winhttp, bepinex_console, linux_build).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "game": {"type": "string", "description": "Game slug, name, or Steam AppID."},
                "game_dir": {"type": "string", "description": "Override game directory (empty string clears override)."},
                "exe_path": {"type": "string", "description": "Override executable path (empty string clears override)."},
                "launch_mode": {"type": "string", "enum": ["", "steam_hybrid", "steam_cli", "proton_direct"]},
                "extra_launch_args": {"type": "string"},
                "active_profile": {"type": "string"},
                "auto_fix_winhttp": {"type": "boolean"},
                "bepinex_console": {"type": "boolean"},
                "linux_build": {"type": "string", "enum": ["", "proton", "native"]},
            },
            "required": ["game"],
            "additionalProperties": False,
        },
    },
    {
        "name": "prepare_native_linux_hook",
        "description": "Write/refresh AT Launcher's native Linux Steam wrapper script (atlauncher-steam.sh), check Steam launch options, and optionally download the pinned Linux runtime.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "game": {"type": "string", "description": "Game slug, name, or Steam AppID."},
                "download_runtime": {"type": "boolean", "default": False, "description": "Download the pinned Linux Doorstop / BepInEx IL2CPP runtime now."},
            },
            "required": ["game"],
            "additionalProperties": False,
        },
    },
]

RESOURCES: list[dict[str, Any]] = [
    {
        "uri": "atlauncher://status",
        "name": "AT Launcher Live Diagnostics",
        "description": "System status and full diagnostic health report for all installed games.",
        "mimeType": "application/json",
    },
    {
        "uri": "atlauncher://settings",
        "name": "AT Launcher Settings",
        "description": "Current AT Launcher settings.json configuration.",
        "mimeType": "application/json",
    },
]

PROMPTS: list[dict[str, Any]] = [
    {
        "name": "troubleshoot_game",
        "description": "Step-by-step workflow to diagnose why mods are not loading or crashing in a specific AT Launcher game.",
        "arguments": [
            {"name": "game", "description": "Game name, slug, or Steam AppID", "required": True},
        ],
    },
    {
        "name": "audit_library",
        "description": "Audit every installed game in AT Launcher and summarize issues and recommended fixes.",
        "arguments": [],
    },
]


class MCPServer:
    """Minimal, spec-compliant MCP JSON-RPC 2.0 server over stdio."""

    def __init__(self, service: ATLauncherService) -> None:
        self.service = service
        self._use_content_length = False

    def handle_request(self, msg: dict[str, Any]) -> Optional[dict[str, Any]]:
        req_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}

        # Notifications have no id and must not receive a response
        if req_id is None:
            return None

        try:
            if method == "initialize":
                req_ver = str(params.get("protocolVersion", ""))
                chosen = req_ver if req_ver in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
                return self._ok(
                    req_id,
                    {
                        "protocolVersion": chosen,
                        "capabilities": {
                            "tools": {"listChanged": False},
                            "resources": {"subscribe": False, "listChanged": False},
                            "prompts": {"listChanged": False},
                        },
                        "serverInfo": {"name": SERVER_NAME, "version": __version__},
                        "instructions": SERVER_INSTRUCTIONS,
                    },
                )
            if method == "ping":
                return self._ok(req_id, {})
            if method == "tools/list":
                return self._ok(req_id, {"tools": TOOLS})
            if method == "tools/call":
                return self._ok(req_id, self._dispatch_tool(str(params.get("name", "")), params.get("arguments") or {}))
            if method == "resources/list":
                return self._ok(req_id, {"resources": RESOURCES})
            if method == "resources/read":
                return self._ok(req_id, self._read_resource(str(params.get("uri", ""))))
            if method == "prompts/list":
                return self._ok(req_id, {"prompts": PROMPTS})
            if method == "prompts/get":
                return self._ok(req_id, self._get_prompt(str(params.get("name", "")), params.get("arguments") or {}))
            return self._err(req_id, -32601, f"Method not found: {method}")
        except Exception as exc:
            return self._err(req_id, -32603, f"Internal error: {exc}")

    def _dispatch_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        handlers = {
            "get_system_status": lambda a: self.service.get_system_status(),
            "list_games": lambda a: self.service.list_games(
                installed_only=bool(a.get("installed_only", True)),
                modded_only=bool(a.get("modded_only", False)),
                search=str(a.get("search", "")),
            ),
            "diagnose_game": lambda a: self.service.diagnose_game_tool(
                game=str(a.get("game", "")),
                profile=a.get("profile"),
            ),
            "diagnose_all_games": lambda a: self.service.diagnose_all_games_tool(
                installed_only=bool(a.get("installed_only", True)),
            ),
            "list_mods": lambda a: self.service.list_mods(
                game=str(a.get("game", "")),
                profile=a.get("profile"),
            ),
            "read_logs": lambda a: self.service.read_logs(
                game=str(a.get("game", "")),
                source=str(a.get("source", "logoutput")),
                profile=a.get("profile"),
                tail_lines=int(a.get("tail_lines", 120)),
                errors_only=bool(a.get("errors_only", False)),
            ),
            "inspect_game_files": lambda a: self.service.inspect_game_files(
                game=str(a.get("game", "")),
                profile=a.get("profile"),
            ),
            "read_config": lambda a: self.service.read_config(
                game=str(a.get("game", "")),
                file=str(a.get("file", "")),
                profile=a.get("profile"),
            ),
            "update_config": lambda a: self.service.update_config(
                game=str(a.get("game", "")),
                file=str(a.get("file", "")),
                section=str(a.get("section", "")),
                key=str(a.get("key", "")),
                value=str(a.get("value", "")),
                profile=a.get("profile"),
            ),
            "fix_dll_override": lambda a: self.service.fix_dll_override(
                game=str(a.get("game", "")),
                dll=a.get("dll"),
                mode=str(a.get("mode", "native,builtin")),
            ),
            "clean_game_dir": lambda a: self.service.clean_game_dir(
                game=str(a.get("game", "")),
                include_outer_dir=bool(a.get("include_outer_dir", True)),
            ),
            "sync_doorstop": lambda a: self.service.sync_doorstop(
                game=str(a.get("game", "")),
                modded=bool(a.get("modded", True)),
                profile=a.get("profile"),
                clean_stale_outer=bool(a.get("clean_stale_outer", True)),
            ),
            "toggle_mod": lambda a: self.service.toggle_mod(
                game=str(a.get("game", "")),
                full_name=str(a.get("full_name", "")),
                enabled=bool(a.get("enabled", True)),
                profile=a.get("profile"),
            ),
            "uninstall_mod": lambda a: self.service.uninstall_mod(
                game=str(a.get("game", "")),
                full_name=str(a.get("full_name", "")),
                profile=a.get("profile"),
                keep_configs=bool(a.get("keep_configs", True)),
            ),
            "update_game_override": lambda a: self.service.update_game_override(
                game=str(a.get("game", "")),
                game_dir=a.get("game_dir"),
                exe_path=a.get("exe_path"),
                launch_mode=a.get("launch_mode"),
                extra_launch_args=a.get("extra_launch_args"),
                active_profile=a.get("active_profile"),
                auto_fix_winhttp=a.get("auto_fix_winhttp"),
                bepinex_console=a.get("bepinex_console"),
                linux_build=a.get("linux_build"),
            ),
            "prepare_native_linux_hook": lambda a: self.service.prepare_native_linux_hook(
                game=str(a.get("game", "")),
                download_runtime=bool(a.get("download_runtime", False)),
            ),
        }
        handler = handlers.get(name)
        if not handler:
            return {
                "isError": True,
                "content": [{"type": "text", "text": f"Unknown tool: {name}"}],
            }
        try:
            payload = handler(args)
            return {
                "isError": False,
                "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
                "structuredContent": payload,
            }
        except Exception as exc:
            return {
                "isError": True,
                "content": [{"type": "text", "text": f"Error in {name}: {exc}"}],
            }

    def _read_resource(self, uri: str) -> dict[str, Any]:
        if uri == "atlauncher://status":
            data = {
                "system": self.service.get_system_status(),
                "diagnostics": self.service.diagnose_all_games_tool(installed_only=True),
            }
            return {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(data, indent=2, ensure_ascii=False),
                    }
                ]
            }
        if uri == "atlauncher://settings":
            self.service.refresh()
            return {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(self.service.storage.settings.to_dict(), indent=2, ensure_ascii=False),
                    }
                ]
            }
        raise ValueError(f"Unknown resource URI: {uri}")

    def _get_prompt(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "troubleshoot_game":
            game = str(args.get("game", "")).strip() or "<game>"
            return {
                "description": f"Troubleshoot mod loading or crashes in {game}",
                "messages": [
                    {
                        "role": "user",
                        "content": {
                            "type": "text",
                            "text": (
                                f"Diagnose why mods are not loading or crashing for '{game}' in AT Launcher:\n"
                                f"1. Call diagnose_game(game='{game}') first.\n"
                                f"2. Call read_logs(game='{game}', source='logoutput', errors_only=true) and check 'proton' logs.\n"
                                "3. Explain every detected root cause clearly and apply safe fixes (fix_dll_override, "
                                "sync_doorstop, clean_game_dir, update_config, toggle_mod) or give exact Steam steps when Steam UI is required."
                            ),
                        },
                    }
                ],
            }
        if name == "audit_library":
            return {
                "description": "Audit all installed games in AT Launcher",
                "messages": [
                    {
                        "role": "user",
                        "content": {
                            "type": "text",
                            "text": (
                                "Call diagnose_all_games(installed_only=true) and summarize the status of every installed game: "
                                "which ones work cleanly, which have warnings, and which have blocking errors with concrete next steps."
                            ),
                        },
                    }
                ],
            }
        raise ValueError(f"Unknown prompt: {name}")

    @staticmethod
    def _ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _err(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    # --- Stdio transport loop ------------------------------------------------------------------------------

    def _read_message(self, stream: BinaryIO) -> Optional[dict[str, Any]]:
        while True:
            line = stream.readline()
            if not line:
                return None
            stripped = line.strip()
            if not stripped:
                continue
            # Support Content-Length framing (LSP-style) as well as standard MCP newline-delimited JSON
            if stripped.lower().startswith(b"content-length:"):
                self._use_content_length = True
                length = int(stripped.split(b":", 1)[1].strip())
                while True:
                    hdr = stream.readline()
                    if not hdr or hdr in (b"\r\n", b"\n"):
                        break
                body = stream.read(length)
                if not body:
                    return None
                return json.loads(body.decode("utf-8"))
            return json.loads(stripped.decode("utf-8"))

    def _write_message(self, stream: BinaryIO, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if self._use_content_length:
            header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
            stream.write(header + raw)
        else:
            stream.write(raw + b"\n")
        stream.flush()

    def run_stdio(self, stdin: Optional[BinaryIO] = None, stdout: Optional[BinaryIO] = None) -> None:
        in_stream = stdin or sys.stdin.buffer
        out_stream = stdout or sys.stdout.buffer
        while True:
            try:
                msg = self._read_message(in_stream)
            except json.JSONDecodeError as exc:
                self._write_message(out_stream, self._err(None, -32700, f"Parse error: {exc}"))
                continue
            except Exception as exc:
                print(f"[atlauncher-mcp] Read error: {exc}", file=sys.stderr, flush=True)
                break
            if msg is None:
                break
            try:
                resp = self.handle_request(msg)
            except Exception:
                traceback.print_exc(file=sys.stderr)
                resp = self._err(msg.get("id"), -32603, "Unexpected server error")
            if resp is not None:
                self._write_message(out_stream, resp)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="AT Launcher MCP Server (stdio JSON-RPC 2.0)")
    parser.add_argument("--config", default="", help="Optional path to settings.json")
    args = parser.parse_args(argv)
    service = ATLauncherService(config_path=Path(args.config) if args.config else None)
    MCPServer(service).run_stdio()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
