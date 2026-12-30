"""Data models for AT Launcher (supporting Steam, Thunderstore, and Custom / Local games)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from atlauncher_shared.theme import normalize_accent, normalize_tone


@dataclass
class SteamInstallation:
    kind: str  # "snap", "native", "flatpak", "custom"
    root_path: str
    executable: str
    library_paths: list[str] = field(default_factory=list)
    proton_versions: dict[str, str] = field(default_factory=dict)  # display_name -> proton binary path


@dataclass
class SystemInfo:
    os_name: str = "Linux"
    distro_id: str = "linux"
    kernel: str = ""
    arch: str = ""
    desktop_env: str = ""
    session_type: str = ""
    steam_installs: list[SteamInstallation] = field(default_factory=list)
    primary_steam: Optional[SteamInstallation] = None
    recommended_data_dir: str = ""
    is_snap_steam: bool = False
    is_flatpak_steam: bool = False
    wine_executable: Optional[str] = None


@dataclass
class GameDef:
    slug: str  # Unique game identifier (Thunderstore slug when linked, or sanitized id for local games)
    name: str
    thunderstore_slug: str = ""  # Empty if game has no Thunderstore community (local mods / vanilla only)
    steam_appid: Optional[str] = None  # Official Steam AppID (only used to launch via Steam if origin == "steam")
    artwork_appid: Optional[str] = None  # Steam AppID used purely for extracting official 3:4 cover & 16:9 hero art!
    exe_names: list[str] = field(default_factory=list)
    exe_path: str = ""  # Explicit executable path for custom / local games
    steam_folder_name: str = ""
    mod_loader: str = "bepinex"  # "bepinex", "bepinex_il2cpp", "melonloader", "none"
    bepinex_pack_name: str = "BepInEx-BepInExPack"
    package_url: str = ""
    accent_color: str = "#3B82F6"
    origin: str = "steam"  # "steam" or "local" (standalone / DRM-free / custom executable)
    is_custom: bool = False
    is_local_only: bool = False  # True when added as an external / standalone local executable
    runner: str = "auto"  # "auto", "proton", "wine", "native"
    custom_cover_path: str = ""
    custom_banner_path: str = ""
    # Online mod sources besides Thunderstore and Nexus (those two follow thunderstore_slug / nexus_domain),
    # e.g. ["hk_modlinks"] for Hollow Knight's community mod list.
    extra_mod_sources: list[str] = field(default_factory=list)
    nexus_domain: str = ""  # Game domain on nexusmods.com (e.g. "hollowknight"); empty = no Nexus

    # Runtime-detected fields
    detected_install_dir: Optional[str] = None
    detected_compatdata_dir: Optional[str] = None
    detected_steam_kind: Optional[str] = None
    is_windows_game: bool = True
    is_installed: bool = False
    steam_playtime_minutes: int = 0
    steam_last_played: int = 0

    @property
    def is_standalone_local(self) -> bool:
        return bool(self.is_local_only or self.origin == "local")

    @property
    def effective_ts_slug(self) -> str:
        return self.thunderstore_slug.strip()

    @property
    def has_thunderstore(self) -> bool:
        return bool(self.effective_ts_slug)

    @property
    def online_sources(self) -> list[str]:
        """Online mod sources for this game, Thunderstore first and Nexus last."""
        out = [s for s in self.extra_mod_sources if s and s not in ("thunderstore", "nexus")]
        if self.has_thunderstore:
            out.insert(0, "thunderstore")
        if self.nexus_domain.strip():
            out.append("nexus")
        return out

    def api_url(self) -> str:
        if self.package_url:
            return self.package_url
        ts = self.effective_ts_slug or self.slug
        return f"https://thunderstore.io/c/{ts}/api/v1/package/"

    def to_custom_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "name": self.name,
            "thunderstore_slug": self.thunderstore_slug,
            "steam_appid": self.steam_appid,
            "artwork_appid": self.artwork_appid,
            "exe_names": list(self.exe_names),
            "exe_path": self.exe_path,
            "steam_folder_name": self.steam_folder_name,
            "mod_loader": self.mod_loader,
            "bepinex_pack_name": self.bepinex_pack_name,
            "accent_color": self.accent_color,
            "origin": self.origin,
            "is_custom": True,
            "is_local_only": self.is_standalone_local,
            "runner": self.runner,
            "custom_cover_path": self.custom_cover_path,
            "custom_banner_path": self.custom_banner_path,
            "extra_mod_sources": list(self.extra_mod_sources),
            "nexus_domain": self.nexus_domain,
            "install_dir": self.detected_install_dir or "",
        }


@dataclass
class PackageVersion:
    name: str
    full_name: str  # Author-Name-Version
    version_number: str
    description: str
    icon: str
    download_url: str
    downloads: int
    date_created: str
    website_url: str
    is_active: bool
    file_size: int
    dependencies: list[str] = field(default_factory=list)

    @property
    def version_tuple(self) -> tuple[int, ...]:
        parts = []
        for p in self.version_number.split("."):
            try:
                parts.append(int(p))
            except ValueError:
                parts.append(0)
        while len(parts) < 3:
            parts.append(0)
        return tuple(parts)


@dataclass
class ThunderstorePackage:
    name: str
    full_name: str  # Author-Name
    owner: str
    package_url: str
    donation_link: Optional[str]
    date_created: str
    date_updated: str
    uuid4: str
    rating_score: int
    is_pinned: bool
    is_deprecated: bool
    has_nsfw_content: bool
    categories: list[str]
    versions: list[PackageVersion]

    @property
    def latest(self) -> PackageVersion:
        return self.versions[0]

    @property
    def total_downloads(self) -> int:
        return sum(v.downloads for v in self.versions)

    @property
    def description(self) -> str:
        return self.latest.description if self.versions else ""

    @property
    def icon(self) -> str:
        return self.latest.icon if self.versions else ""


@dataclass
class InstalledMod:
    full_name: str  # Author-Name
    name: str
    author: str
    version: str
    enabled: bool = True
    description: str = ""
    website_url: str = ""
    icon_url: str = ""
    dependencies: list[str] = field(default_factory=list)
    installed_files: list[str] = field(default_factory=list)
    is_bepinex_pack: bool = False
    is_local: bool = False
    installed_at: str = ""
    source: str = ""  # "thunderstore", "hk_modlinks", "nexus", "local"; empty in mods.json from older releases
    source_ref: str = ""  # Source-specific reference, e.g. Nexus "domain/mod_id/file_id"
    loader: str = ""  # Loader that placed the files ("bepinex", "hk_api", ...); empty = bepinex

    def to_dict(self) -> dict[str, Any]:
        return {
            "full_name": self.full_name,
            "name": self.name,
            "author": self.author,
            "version": self.version,
            "enabled": self.enabled,
            "description": self.description,
            "website_url": self.website_url,
            "icon_url": self.icon_url,
            "dependencies": list(self.dependencies),
            "installed_files": list(self.installed_files),
            "is_bepinex_pack": self.is_bepinex_pack,
            "is_local": self.is_local,
            "installed_at": self.installed_at,
            "source": self.effective_source,
            "source_ref": self.source_ref,
            "loader": self.loader,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "InstalledMod":
        return cls(
            full_name=data["full_name"],
            name=data.get("name", data["full_name"].split("-", 1)[-1]),
            author=data.get("author", data["full_name"].split("-", 1)[0]),
            version=data.get("version", "0.0.0"),
            enabled=bool(data.get("enabled", True)),
            description=data.get("description", ""),
            website_url=data.get("website_url", ""),
            icon_url=data.get("icon_url", ""),
            dependencies=list(data.get("dependencies", [])),
            installed_files=list(data.get("installed_files", [])),
            is_bepinex_pack=bool(data.get("is_bepinex_pack", False)),
            is_local=bool(data.get("is_local", False)),
            installed_at=data.get("installed_at", ""),
            source=str(data.get("source") or ""),
            source_ref=str(data.get("source_ref") or ""),
            loader=str(data.get("loader") or ""),
        )

    @property
    def effective_source(self) -> str:
        return self.source or ("local" if self.is_local else "thunderstore")

    @property
    def version_tuple(self) -> tuple[int, ...]:
        parts = []
        for p in self.version.split("."):
            try:
                parts.append(int(p))
            except ValueError:
                parts.append(0)
        while len(parts) < 3:
            parts.append(0)
        return tuple(parts)


LINUX_BUILDS = ("", "proton", "native")


@dataclass
class GameOverrideSettings:
    game_dir: str = ""
    exe_path: str = ""
    proton_path: str = ""
    proton_name: str = ""
    launch_mode: str = ""  # "", "steam_hybrid", "steam_cli", "proton_direct"
    extra_launch_args: str = ""
    active_profile: str = "Default"
    auto_fix_winhttp: bool = True
    playtime_seconds: int = 0
    last_played_ts: int = 0
    custom_cover_path: str = ""
    custom_banner_path: str = ""
    resolved_artwork_appid: str = ""
    bepinex_console: bool = False
    linux_build: str = ""  # "" (whichever Steam installed), "proton" (the Windows build), "native"

    def to_dict(self) -> dict[str, Any]:
        return {
            "game_dir": self.game_dir,
            "exe_path": self.exe_path,
            "proton_path": self.proton_path,
            "proton_name": self.proton_name,
            "launch_mode": self.launch_mode,
            "extra_launch_args": self.extra_launch_args,
            "active_profile": self.active_profile,
            "auto_fix_winhttp": self.auto_fix_winhttp,
            "playtime_seconds": self.playtime_seconds,
            "last_played_ts": self.last_played_ts,
            "custom_cover_path": self.custom_cover_path,
            "custom_banner_path": self.custom_banner_path,
            "resolved_artwork_appid": self.resolved_artwork_appid,
            "bepinex_console": self.bepinex_console,
            "linux_build": self.linux_build,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GameOverrideSettings":
        return cls(
            game_dir=data.get("game_dir", ""),
            exe_path=data.get("exe_path", ""),
            proton_path=data.get("proton_path", ""),
            proton_name=data.get("proton_name", ""),
            launch_mode=data.get("launch_mode", ""),
            extra_launch_args=data.get("extra_launch_args", ""),
            active_profile=data.get("active_profile", "Default"),
            auto_fix_winhttp=bool(data.get("auto_fix_winhttp", True)),
            playtime_seconds=int(data.get("playtime_seconds", 0) or 0),
            last_played_ts=int(data.get("last_played_ts", 0) or 0),
            custom_cover_path=data.get("custom_cover_path", ""),
            custom_banner_path=data.get("custom_banner_path", ""),
            resolved_artwork_appid=str(data.get("resolved_artwork_appid", "") or ""),
            bepinex_console=bool(data.get("bepinex_console", False)),
            linux_build=str(data.get("linux_build", "") or "") if data.get("linux_build") in LINUX_BUILDS else "",
        )


@dataclass
class AppSettings:
    data_dir: str = ""
    steam_executable: str = ""
    default_launch_mode: str = "steam_hybrid"  # "steam_hybrid", "steam_cli", "proton_direct"
    default_game: str = ""
    last_game: str = ""
    library_view_mode: str = "grid"  # "grid" or "details"
    language: str = "en"
    favorite_games: list[str] = field(default_factory=list)
    hidden_games: list[str] = field(default_factory=list)
    added_catalog_slugs: list[str] = field(default_factory=list)
    auto_fix_winhttp: bool = True
    show_nsfw: bool = False
    show_deprecated: bool = False
    offline_mode: bool = False  # Never go online (set in Ajustes)
    theme_accent: str = "#3B82F6"  # Settings > Appearance; see atlauncher_shared/theme.py
    theme_tone: str = "graphite"
    games_dir: str = ""  # Where dropped game archives are unzipped; "" = ~/Games/AT Launcher
    cache_ttl_minutes: int = 30
    migrated_tuxmodman: bool = False
    game_overrides: dict[str, GameOverrideSettings] = field(default_factory=dict)
    custom_games: list[dict[str, Any]] = field(default_factory=list)

    def get_game_override(self, slug: str) -> GameOverrideSettings:
        if slug not in self.game_overrides:
            self.game_overrides[slug] = GameOverrideSettings()
        return self.game_overrides[slug]

    def to_dict(self) -> dict[str, Any]:
        return {
            "data_dir": self.data_dir,
            "steam_executable": self.steam_executable,
            "default_launch_mode": self.default_launch_mode,
            "default_game": self.default_game,
            "last_game": self.last_game,
            "library_view_mode": self.library_view_mode,
            "language": self.language,
            "favorite_games": list(self.favorite_games),
            "hidden_games": list(self.hidden_games),
            "added_catalog_slugs": list(self.added_catalog_slugs),
            "auto_fix_winhttp": self.auto_fix_winhttp,
            "show_nsfw": self.show_nsfw,
            "show_deprecated": self.show_deprecated,
            "offline_mode": self.offline_mode,
            "theme_accent": self.theme_accent,
            "theme_tone": self.theme_tone,
            "games_dir": self.games_dir,
            "cache_ttl_minutes": self.cache_ttl_minutes,
            "migrated_tuxmodman": self.migrated_tuxmodman,
            "game_overrides": {
                k: v.to_dict()
                for k, v in self.game_overrides.items()
                if not k.startswith("_preview_")
            },
            "custom_games": list(self.custom_games),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppSettings":
        overrides = {
            k: GameOverrideSettings.from_dict(v)
            for k, v in data.get("game_overrides", {}).items()
            if isinstance(v, dict) and not str(k).startswith("_preview_")
        }
        return cls(
            data_dir=data.get("data_dir", ""),
            steam_executable=data.get("steam_executable", ""),
            default_launch_mode=data.get("default_launch_mode", "steam_hybrid"),
            default_game=data.get("default_game", ""),
            last_game=data.get("last_game", ""),
            library_view_mode=data.get("library_view_mode", "grid"),
            language=data.get("language", "en"),
            favorite_games=list(data.get("favorite_games", [])),
            hidden_games=list(data.get("hidden_games", [])),
            added_catalog_slugs=list(data.get("added_catalog_slugs", [])),
            auto_fix_winhttp=bool(data.get("auto_fix_winhttp", True)),
            show_nsfw=bool(data.get("show_nsfw", False)),
            show_deprecated=bool(data.get("show_deprecated", False)),
            offline_mode=bool(data.get("offline_mode", False)),
            theme_accent=normalize_accent(data.get("theme_accent")),
            theme_tone=normalize_tone(data.get("theme_tone")),
            games_dir=str(data.get("games_dir") or ""),
            cache_ttl_minutes=int(data.get("cache_ttl_minutes", 30)),
            migrated_tuxmodman=bool(data.get("migrated_tuxmodman", False)),
            game_overrides=overrides,
            custom_games=list(data.get("custom_games", [])),
        )
