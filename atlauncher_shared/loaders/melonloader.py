"""MelonLoader (LavaGang/MelonLoader) for Unity games, Mono and IL2CPP (Slime Rancher 2, ...).

Profile layout, which is also MelonLoader's base directory:
    <profile>/melonloader/version.dll        <- proxy DLL the game loads at startup
    <profile>/melonloader/MelonLoader/...    <- the loader (net6 / net35 / net472 builds)
    <profile>/melonloader/Mods/  Plugins/  UserLibs/  UserData/

Only `version.dll` is copied into the game folder (with a backup, see atlauncher_shared.deploy). The modded
launch passes `--melonloader.basedir=<profile>/melonloader`, so MelonLoader reads mods from the profile and
writes everything it generates (Il2CppAssemblies, logs, mod settings, the .NET runtime it downloads) there
too: the game folder only ever gains one file, and a Vanilla launch takes it out again.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from .base import ModLoader, find_unity_windows_exe, pe_architecture, split_archive_path

ML_PACKAGE_ID = "LavaGang-MelonLoader"
PROFILE_ROOT = "melonloader"
PROXY_DLL = "version.dll"
# MelonLoader's own folders inside its base directory, by lower-case name
ML_DIRS = {"mods": "Mods", "plugins": "Plugins", "userlibs": "UserLibs", "userdata": "UserData", "melonloader": "MelonLoader"}
_DOC_SUFFIXES = (".md", ".txt", ".png", ".jpg", ".jpeg", ".gif", ".url", ".html")
_SKIP_ROOT_FILES = {"manifest.json", "icon.png", "readme.md", "changelog.md", "license", "license.txt", "license.md"}

_ARCH_LABEL = {"x64": "64 bits", "x86": "32 bits", "arm64": "ARM64"}


def _is_runtime_namelist(namelist: list[str]) -> tuple[bool, str]:
    """A MelonLoader release zip (or a repack with one wrapper folder): `version.dll` + `MelonLoader/<net*>/MelonLoader.dll`."""
    norm = [n.replace("\\", "/").lstrip("/") for n in namelist]
    lows = {n.lower() for n in norm}
    for n in norm:
        low = n.lower()
        if not low.endswith("/" + PROXY_DLL) and low != PROXY_DLL:
            continue
        prefix = n[: len(n) - len(PROXY_DLL)]
        if prefix.count("/") > 1:
            continue
        pl = prefix.lower()
        if any(
            m.startswith(pl + "melonloader/") and m.endswith("/melonloader.dll") and m.count("/") == pl.count("/") + 2
            for m in lows
        ):
            return True, prefix
    return False, ""


def _wrapper_prefix(namelist: list[str]) -> str:
    """`MyMod-1.0/` when every file of a mod archive sits in one folder that isn't a MelonLoader folder."""
    files = [n.replace("\\", "/").lstrip("/") for n in namelist if not n.endswith("/")]
    tops = {f.split("/", 1)[0] for f in files if "/" in f}
    if len(tops) != 1 or any("/" not in f for f in files):
        return ""
    top = next(iter(tops))
    return "" if top.lower() in ML_DIRS else top + "/"


class MelonLoaderLoader(ModLoader):
    id = "melonloader"
    display_name = "MelonLoader"
    runtime_display_name = "MelonLoader"
    deploys_into_game_dir = True
    runtime_ref = ("melonloader", ML_PACKAGE_ID)
    wine_dll_overrides = ("version",)
    log_name = "MelonLoader Latest.log"

    @staticmethod
    def base_dir(profile_dir: Path) -> Path:
        return Path(profile_dir) / PROFILE_ROOT

    def log_files(self, profile_dir: Path, game_dir: Optional[Path]) -> list[Path]:
        # MelonLoader logs in its base folder: the profile's, given by --melonloader.basedir. One in the game
        # folder comes from a start without it (MelonLoader then says it can't find its files).
        return [self.base_dir(profile_dir) / "MelonLoader" / "Latest.log"] + (
            [Path(game_dir) / "MelonLoader" / "Latest.log"] if game_dir else []
        )

    def detect_runtime_archive(self, mod_id: str, namelist: list[str]) -> tuple[bool, str]:
        is_rt, prefix = _is_runtime_namelist(namelist)
        if is_rt:
            return True, prefix
        # Not the runtime: the prefix is a wrapper folder to strip from the mod's files
        return False, _wrapper_prefix(namelist)

    def map_archive_member(
        self, rel_posix: str, mod_id: str, is_runtime: bool, runtime_prefix: str
    ) -> Optional[Path]:
        norm = rel_posix.replace("\\", "/").lstrip("/")
        if runtime_prefix:
            if not norm.lower().startswith(runtime_prefix.lower()):
                return None
            norm = norm[len(runtime_prefix):]
        parts = split_archive_path(norm)
        if parts is None:
            return None
        if is_runtime:
            if len(parts) == 1 and parts[0].lower() in _SKIP_ROOT_FILES:
                return None
            return Path(PROFILE_ROOT, *parts)

        top = parts[0].lower()
        if len(parts) > 1 and top in ML_DIRS:
            return Path(PROFILE_ROOT, ML_DIRS[top], *parts[1:])
        if len(parts) == 1:
            low = parts[0].lower()
            if low in _SKIP_ROOT_FILES or low.endswith(_DOC_SUFFIXES):
                return None
            if low == PROXY_DLL:
                return None  # A bundled proxy without MelonLoader/: the profile's runtime provides it
        # Loose files (the mod's .dll and anything next to it) go to Mods/
        return Path(PROFILE_ROOT, "Mods", *parts)

    def map_local_file(self, mod_id: str, file_name: str) -> Optional[Path]:
        return Path(PROFILE_ROOT, "Mods", Path(file_name).name)

    def is_config_path(self, rel_posix: str) -> bool:
        return rel_posix.lower().startswith(f"{PROFILE_ROOT}/userdata/")

    def protected_dirs(self) -> list[Path]:
        root = Path(PROFILE_ROOT)
        return [Path("."), root, root / "MelonLoader", *(root / d for d in ("Mods", "Plugins", "UserLibs", "UserData"))]

    def runtime_entry(self, profile_dir: Path) -> Optional[Path]:
        base = self.base_dir(profile_dir)
        proxy = base / PROXY_DLL
        if not proxy.is_file():
            return None
        if not any((base / "MelonLoader" / net / "MelonLoader.dll").is_file() for net in ("net6", "net35", "net472")):
            return None
        return proxy

    def check_game_dir(
        self, game_dir: Path, deployed: dict[str, dict], profile_dir: Optional[Path] = None
    ) -> Optional[str]:
        exe = find_unity_windows_exe(game_dir)
        if exe is None:
            if any(p.is_dir() for p in Path(game_dir).glob("*_Data")):
                return (
                    "Esta carpeta tiene la versión nativa de Linux del juego. MelonLoader en AT Launcher usa la "
                    "versión de Windows: en Steam, Propiedades → Compatibilidad → fuerza Proton, y deja que "
                    "Steam descargue esa versión."
                )
            return f"No se encontró un juego de Unity para Windows (<Juego>.exe junto a <Juego>_Data) en {game_dir}."
        if profile_dir is not None:
            game_arch = pe_architecture(exe)
            ml_arch = pe_architecture(self.base_dir(profile_dir) / PROXY_DLL)
            if game_arch and ml_arch and game_arch != ml_arch:
                return (
                    f"MelonLoader del perfil es de {_ARCH_LABEL.get(ml_arch, ml_arch)}, pero {exe.name} es de "
                    f"{_ARCH_LABEL.get(game_arch, game_arch)}. Desinstala MelonLoader del perfil y vuelve a "
                    "iniciar con mods para que se instale la versión correcta."
                )
        return None

    def deploy_files(self, profile_dir: Path, game_dir: Path) -> dict[str, Path]:
        return {PROXY_DLL: self.base_dir(profile_dir) / PROXY_DLL}

    def launch_args(self, profile_dir: Path, game_path: Callable[[Path], str]) -> list[str]:
        # One argv element with "=": MelonLoader would otherwise take the next argument as the value
        return [f"--melonloader.basedir={game_path(self.base_dir(profile_dir))}"]

    def stray_files(self) -> list[str]:
        # Written before MelonLoader notices its files are missing (game started without --melonloader.basedir)
        return ["UserData/Loader.cfg", "MelonLoader/Latest.log", "MelonLoader/Logs/*.log"]


def runtime_architecture(profile_dir: Path) -> Optional[str]:
    return pe_architecture(MelonLoaderLoader.base_dir(profile_dir) / PROXY_DLL)


__all__ = ["MelonLoaderLoader", "ML_PACKAGE_ID", "PROFILE_ROOT", "PROXY_DLL", "runtime_architecture"]
