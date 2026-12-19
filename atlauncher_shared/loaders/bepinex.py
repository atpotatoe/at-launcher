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


# Folders a BepInEx mod archive has at its top level (inside the profile's BepInEx/ or as BepInEx/ itself)
_BEPINEX_TOP_DIRS = {"bepinex", "plugins", "patchers", "config", "core", "monomod"}
_DOC_SUFFIXES = (".txt", ".md", ".url", ".html", ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp")


def bepinex_wrapper_prefix(namelist: list[str], max_depth: int = 2) -> str:
    """`MyMod-1.2/` (up to two folders deep) when every file of a mod archive sits in folders around a BepInEx
    layout, e.g. `MyMod-1.2/BepInEx/plugins/X.dll`; "" otherwise. Readmes and pictures next to the wrapper don't
    count. An archive with a Thunderstore `manifest.json` at its root is never unwrapped, so Thunderstore packages
    keep r2modman's layout."""
    files = [n.replace("\\", "/").lstrip("/") for n in namelist if n and not n.endswith(("/", "\\"))]
    if any(f.lower() == "manifest.json" for f in files):
        return ""
    files = [f for f in files if "/" in f or not f.lower().endswith(_DOC_SUFFIXES)]
    prefix = ""
    for _ in range(max_depth):
        rest = [f[len(prefix):] for f in files if f.startswith(prefix)]
        if not rest or len(rest) != len(files) or any("/" not in r for r in rest):
            return ""
        tops = {r.split("/", 1)[0] for r in rest}
        if len(tops) != 1:
            return ""
        top = next(iter(tops))
        if top.lower() in _BEPINEX_TOP_DIRS:
            return ""
        prefix += top + "/"
        if any("/" in r[len(top) + 1:] and r[len(top) + 1:].split("/", 1)[0].lower() in _BEPINEX_TOP_DIRS for r in rest):
            return prefix
    return ""


class BepInExLoader(ModLoader):
    deploys_into_game_dir = False  # Doorstop points the game at the profile; only shim files go to the game folder

    def __init__(self, loader_id: str = "bepinex") -> None:
        self.id = loader_id
        self.display_name = "BepInEx IL2CPP" if loader_id == "bepinex_il2cpp" else "BepInEx"
        self.runtime_display_name = "BepInExPack"

    def detect_runtime_archive(self, mod_id: str, namelist: list[str]) -> tuple[bool, str]:
        is_pack, prefix = detect_bepinex_pack(mod_id, namelist)
        if is_pack:
            return True, prefix
        # Not the runtime: the prefix is a wrapper folder to strip (a Nexus "MyMod-1.2/BepInEx/plugins/..." zip)
        return False, bepinex_wrapper_prefix(namelist)

    def map_archive_member(
        self, rel_posix: str, mod_id: str, is_runtime: bool, runtime_prefix: str
    ) -> Optional[Path]:
        if not is_runtime and runtime_prefix:
            norm = rel_posix.replace("\\", "/").lstrip("/")
            if norm.startswith(runtime_prefix):
                rel_posix = norm[len(runtime_prefix):]
            elif norm.lower().endswith(_DOC_SUFFIXES):
                return None  # A readme next to the wrapper folder
        return resolve_bepinex_destination(rel_posix, mod_id, is_runtime, "" if not is_runtime else runtime_prefix)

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
