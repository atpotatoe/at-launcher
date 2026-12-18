"""BepInEx (Mono and IL2CPP): r2modman-compatible layout under `<profile>/BepInEx/`, loaded through Doorstop."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from .base import METADATA_FILES, ModLoader, split_archive_path

BEPINEX_PRELOADER_CANDIDATES = (
    ("BepInEx", "core", "BepInEx.Preloader.dll"),
    ("BepInEx", "core", "BepInEx.Unity.Mono.Preloader.dll"),
    ("BepInEx", "core", "BepInEx.Unity.IL2CPP.dll"),
    ("BepInEx", "core", "BepInEx.Preloader.Core.dll"),
)


def find_bepinex_preloader(profile_dir: Path) -> Optional[Path]:
    for parts in BEPINEX_PRELOADER_CANDIDATES:
        c = profile_dir.joinpath(*parts)
        if c.is_file():
            return c
    return None


def detect_bepinex_pack(full_name: str, namelist: list[str]) -> tuple[bool, str]:
    lower_full = full_name.lower()
    top_dirs: set[str] = set()
    for entry in namelist:
        norm = entry.replace("\\", "/").lstrip("/")
        if "/" in norm:
            top_dirs.add(norm.split("/", 1)[0])

    for td in sorted(top_dirs):
        if td.lower().startswith("bepinexpack"):
            return True, td + "/"

    norm_set = {n.replace("\\", "/").lstrip("/").lower() for n in namelist}
    has_preloader = any(n.endswith("bepinex/core/bepinex.preloader.dll") for n in norm_set)
    has_doorstop = any(
        n.endswith("winhttp.dll") or n.endswith("doorstop_config.ini") or n.endswith("libdoorstop.so")
        for n in norm_set
    )
    if has_preloader and (has_doorstop or "bepinexpack" in lower_full or lower_full.endswith("-bepinex")):
        for td in sorted(top_dirs):
            if any(n.startswith(td.lower() + "/bepinex/core/bepinex.preloader.dll") for n in norm_set):
                return True, td + "/"
        return True, ""

    return False, ""


def resolve_bepinex_destination(
    rel_posix: str,
    full_name: str,
    is_bepinex_pack: bool,
    pack_prefix: str,
) -> Optional[Path]:
    parts = split_archive_path(rel_posix)
    if parts is None:
        return None

    if is_bepinex_pack:
        if pack_prefix:
            prefix_name = pack_prefix.rstrip("/")
            if parts[0] != prefix_name:
                return None
            sub_parts = parts[1:]
            return Path(*sub_parts) if sub_parts else None
        if len(parts) == 1 and parts[0].lower() in METADATA_FILES:
            return None
        return Path(*parts)

    top_low = parts[0].lower()
    if len(parts) == 1 and top_low in METADATA_FILES:
        return None

    if top_low == "bepinex":
        if len(parts) < 2:
            return None
        sub_low = parts[1].lower()
        rest = parts[2:]
        if not rest:
            return Path("BepInEx", *parts[1:])
        if sub_low == "plugins":
            return Path("BepInEx", "plugins", full_name, *rest)
        if sub_low == "patchers":
            return Path("BepInEx", "patchers", full_name, *rest)
        if sub_low == "monomod":
            return Path("BepInEx", "monomod", full_name, *rest)
        if sub_low == "config":
            return Path("BepInEx", "config", *rest)
        if sub_low == "core":
            return Path("BepInEx", "core", *rest)
        return Path("BepInEx", *parts[1:])

    if top_low == "plugins":
        return Path("BepInEx", "plugins", full_name, *parts[1:])
    if top_low == "patchers":
        return Path("BepInEx", "patchers", full_name, *parts[1:])
    if top_low == "monomod":
        return Path("BepInEx", "monomod", full_name, *parts[1:])
    if top_low == "config":
        return Path("BepInEx", "config", *parts[1:])
    if top_low == "core":
        return Path("BepInEx", "core", *parts[1:])

    return Path("BepInEx", "plugins", full_name, *parts)


class BepInExLoader(ModLoader):
    deploys_into_game_dir = False  # Doorstop points the game at the profile; only shim files go to the game folder

    def __init__(self, loader_id: str = "bepinex") -> None:
        self.id = loader_id
        self.display_name = "BepInEx IL2CPP" if loader_id == "bepinex_il2cpp" else "BepInEx"
        self.runtime_display_name = "BepInExPack"

    def detect_runtime_archive(self, mod_id: str, namelist: list[str]) -> tuple[bool, str]:
        return detect_bepinex_pack(mod_id, namelist)

    def map_archive_member(
        self, rel_posix: str, mod_id: str, is_runtime: bool, runtime_prefix: str
    ) -> Optional[Path]:
        return resolve_bepinex_destination(rel_posix, mod_id, is_runtime, runtime_prefix)

    def map_local_file(self, mod_id: str, file_name: str) -> Optional[Path]:
        return Path("BepInEx", "plugins", mod_id, Path(file_name).name)

    def is_config_path(self, rel_posix: str) -> bool:
        return rel_posix.lower().startswith("bepinex/config/")

    def mod_owned_dirs(self, mod_id: str) -> list[Path]:
        return [Path("BepInEx", sub, mod_id) for sub in ("plugins", "patchers", "monomod")]

    def protected_dirs(self) -> list[Path]:
        return [
            Path("."),
            Path("BepInEx"),
            Path("BepInEx", "plugins"),
            Path("BepInEx", "config"),
            Path("BepInEx", "patchers"),
        ]

    def runtime_entry(self, profile_dir: Path) -> Optional[Path]:
        return find_bepinex_preloader(profile_dir)
