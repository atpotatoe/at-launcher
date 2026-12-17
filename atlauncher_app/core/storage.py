"""Persistent settings, directory management, TuxModMan profile migration, and profile CRUD."""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import Optional

import yaml

from ..models import AppSettings, InstalledMod, SystemInfo


def get_config_file_path() -> Path:
    xdg_cfg = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(xdg_cfg) / "atlauncher" / "settings.json"


class StorageManager:
    """Manages AT Launcher settings, isolated Proton prefixes, profile folders, mod registries, and caches."""

    def __init__(self, system: SystemInfo, config_path: Optional[Path] = None) -> None:
        self.system = system
        self.config_path = config_path or get_config_file_path()
        self.settings = self._load_settings()
        if not self.settings.data_dir:
            self.settings.data_dir = system.recommended_data_dir
            self.save_settings()
        self.ensure_base_dirs()
        self._maybe_migrate_from_tuxmodman()

    def _load_settings(self) -> AppSettings:
        if self.config_path.is_file():
            try:
                data = json.loads(self.config_path.read_text(encoding="utf-8"))
                return AppSettings.from_dict(data)
            except (OSError, json.JSONDecodeError, ValueError):
                pass
        return AppSettings(
            data_dir=self.system.recommended_data_dir,
        )

    def save_settings(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.config_path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(self.settings.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        tmp.replace(self.config_path)

    @property
    def data_dir(self) -> Path:
        return Path(self.settings.data_dir or self.system.recommended_data_dir)

    @property
    def profiles_root(self) -> Path:
        return self.data_dir / "profiles"

    @property
    def compatdata_root(self) -> Path:
        return self.data_dir / "compatdata"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def packages_cache_dir(self) -> Path:
        return self.cache_dir / "packages"

    @property
    def icons_cache_dir(self) -> Path:
        return self.cache_dir / "icons"

    @property
    def downloads_cache_dir(self) -> Path:
        return self.cache_dir / "downloads"

    @property
    def artwork_cache_dir(self) -> Path:
        return self.cache_dir / "artwork"

    def ensure_base_dirs(self) -> None:
        for d in (
            self.data_dir,
            self.profiles_root,
            self.compatdata_root,
            self.logs_dir,
            self.packages_cache_dir,
            self.icons_cache_dir,
            self.downloads_cache_dir,
            self.artwork_cache_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

    def _maybe_migrate_from_tuxmodman(self) -> None:
        """Non-destructively import existing profiles from TuxModMan on first launch."""
        if self.settings.migrated_tuxmodman:
            return
        home = Path.home()
        candidates = [
            home / "snap" / "steam" / "common" / "TuxModMan" / "profiles",
            home / ".local" / "share" / "TuxModMan" / "profiles",
        ]
        for old_profiles in candidates:
            if not old_profiles.is_dir():
                continue
            for game_dir in old_profiles.iterdir():
                if not game_dir.is_dir():
                    continue
                target_game_dir = self.profiles_root / game_dir.name
                if not target_game_dir.exists():
                    try:
                        shutil.copytree(game_dir, target_game_dir)
                    except OSError:
                        pass
        self.settings.migrated_tuxmodman = True
        self.save_settings()

    # ---- Profile CRUD ----

    @staticmethod
    def sanitize_profile_name(name: str) -> str:
        clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name.strip())
        clean = clean.strip(". ")
        return clean or "Default"

    def game_profiles_dir(self, game_slug: str) -> Path:
        d = self.profiles_root / game_slug
        d.mkdir(parents=True, exist_ok=True)
        return d

    def profile_dir(self, game_slug: str, profile_name: str) -> Path:
        p = self.game_profiles_dir(game_slug) / self.sanitize_profile_name(profile_name)
        p.mkdir(parents=True, exist_ok=True)
        return p

    def list_profiles(self, game_slug: str) -> list[str]:
        base = self.game_profiles_dir(game_slug)
        names = sorted(p.name for p in base.iterdir() if p.is_dir())
        if not names:
            self.create_profile(game_slug, "Default")
            names = ["Default"]
        return names

    def get_active_profile(self, game_slug: str) -> str:
        ov = self.settings.get_game_override(game_slug)
        profiles = self.list_profiles(game_slug)
        if ov.active_profile in profiles:
            return ov.active_profile
        ov.active_profile = profiles[0]
        return ov.active_profile

    def create_profile(self, game_slug: str, profile_name: str) -> str:
        clean = self.sanitize_profile_name(profile_name)
        p = self.game_profiles_dir(game_slug) / clean
        p.mkdir(parents=True, exist_ok=True)
        (p / "BepInEx" / "plugins").mkdir(parents=True, exist_ok=True)
        (p / "BepInEx" / "config").mkdir(parents=True, exist_ok=True)
        (p / "BepInEx" / "patchers").mkdir(parents=True, exist_ok=True)
        if not (p / "mods.json").exists():
            self.save_installed_mods(game_slug, clean, [])
        return clean

    def rename_profile(self, game_slug: str, old_name: str, new_name: str) -> str:
        clean_new = self.sanitize_profile_name(new_name)
        old_dir = self.game_profiles_dir(game_slug) / old_name
        new_dir = self.game_profiles_dir(game_slug) / clean_new
        if not old_dir.is_dir():
            raise FileNotFoundError(f"El perfil '{old_name}' no existe.")
        if new_dir.exists():
            raise FileExistsError(f"Ya existe un perfil llamado '{clean_new}'.")
        old_dir.rename(new_dir)
        override = self.settings.get_game_override(game_slug)
        if override.active_profile == old_name:
            override.active_profile = clean_new
            self.save_settings()
        return clean_new

    def duplicate_profile(self, game_slug: str, source_name: str, new_name: str) -> str:
        clean_new = self.sanitize_profile_name(new_name)
        src_dir = self.game_profiles_dir(game_slug) / source_name
        dst_dir = self.game_profiles_dir(game_slug) / clean_new
        if not src_dir.is_dir():
            raise FileNotFoundError(f"El perfil '{source_name}' no existe.")
        if dst_dir.exists():
            raise FileExistsError(f"Ya existe un perfil llamado '{clean_new}'.")
        shutil.copytree(src_dir, dst_dir)
        return clean_new

    def delete_profile(self, game_slug: str, profile_name: str) -> str:
        profiles = self.list_profiles(game_slug)
        if len(profiles) <= 1:
            raise ValueError("No puedes eliminar el único perfil existente.")
        target = self.game_profiles_dir(game_slug) / profile_name
        if target.is_dir():
            shutil.rmtree(target)
        remaining = self.list_profiles(game_slug)
        new_active = remaining[0]
        override = self.settings.get_game_override(game_slug)
        if override.active_profile == profile_name:
            override.active_profile = new_active
            self.save_settings()
        return new_active

    # ---- Installed Mods Registry ----

    def count_installed_mods_fast(self, game_slug: str, profile_name: Optional[str] = None) -> int:
        prof = profile_name or self.settings.get_game_override(game_slug).active_profile or "Default"
        json_path = self.profiles_root / game_slug / self.sanitize_profile_name(prof) / "mods.json"
        if not json_path.is_file():
            return 0
        try:
            raw = json.loads(json_path.read_text(encoding="utf-8"))
            return len(raw) if isinstance(raw, list) else 0
        except Exception:
            return 0

    def load_installed_mods(self, game_slug: str, profile_name: str) -> list[InstalledMod]:
        pdir = self.profile_dir(game_slug, profile_name)
        json_path = pdir / "mods.json"
        if not json_path.is_file():
            return []
        try:
            raw = json.loads(json_path.read_text(encoding="utf-8"))
            return [InstalledMod.from_dict(item) for item in raw if isinstance(item, dict)]
        except (OSError, json.JSONDecodeError, KeyError, ValueError):
            return []

    def save_installed_mods(
        self, game_slug: str, profile_name: str, mods: list[InstalledMod]
    ) -> None:
        pdir = self.profile_dir(game_slug, profile_name)
        json_path = pdir / "mods.json"
        tmp = json_path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps([m.to_dict() for m in mods], indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        tmp.replace(json_path)

        yml_entries = []
        for m in mods:
            vt = m.version_tuple
            yml_entries.append(
                {
                    "manifestVersion": 1,
                    "name": m.full_name,
                    "authorName": m.author,
                    "websiteUrl": m.website_url,
                    "displayName": m.name,
                    "description": m.description,
                    "gameVersion": "0",
                    "networkMode": "both",
                    "packageType": "other",
                    "installMode": "managed",
                    "installedAtTime": 0,
                    "loaders": [],
                    "dependencies": list(m.dependencies),
                    "incompatibilities": [],
                    "optionalDependencies": [],
                    "versionNumber": {
                        "major": vt[0],
                        "minor": vt[1],
                        "patch": vt[2],
                    },
                    "enabled": m.enabled,
                    "icon": m.icon_url,
                }
            )
        try:
            (pdir / "mods.yml").write_text(
                yaml.safe_dump(yml_entries, sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )
        except OSError:
            pass

    def clear_cache(self, include_artwork: bool = False) -> int:
        dirs = [self.packages_cache_dir, self.icons_cache_dir, self.downloads_cache_dir]
        if include_artwork:
            dirs.append(self.artwork_cache_dir)
        freed = 0
        for d in dirs:
            if d.is_dir():
                for f in d.rglob("*"):
                    if f.is_file():
                        try:
                            freed += f.stat().st_size
                            f.unlink()
                        except OSError:
                            pass
        return freed
