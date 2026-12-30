"""lovely (ethangreen-dev/lovely-injector), the Lua injector Balatro mods use (Steamodded and everything built on it).

Profile layout:
    <profile>/lovely/winmm.dll                  <- proxy DLL the game loads at startup (older builds: version.dll)
    <profile>/lovely/Mods/<mod>/...             <- lovely's mod folder: one folder per mod
    <profile>/lovely/Mods/lovely/               <- lovely's own config, logs (log/) and patch dumps (dump/)

Only the proxy DLL is copied into the game folder (with a backup, see atlauncher_shared.deploy). The modded launch
passes `--mod-dir <profile>/lovely/Mods`, so lovely and Steamodded (which reads `lovely.mod_dir`) use the profile
instead of %AppData%/Balatro/Mods: each AT Launcher profile has its own mods, and a Vanilla launch takes the DLL out.
Under Proton the DLL needs a native-first override (`winmm=n,b`).

A mod is disabled with a `.lovelyignore` file in its folder, which lovely and Steamodded both skip.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Callable, Optional

from .base import METADATA_FILES, ModLoader, safe_folder_name, split_archive_path

LOVELY_PACKAGE_ID = "Thunderstore-lovely"
PROFILE_ROOT = "lovely"
MODS_DIR = "Mods"
# Current releases hook winmm.dll; before 0.6 it was version.dll (and dwmapi.dll in the very first ones)
PROXY_DLLS = ("winmm.dll", "version.dll")
LEGACY_PROXY_DLLS = ("version.dll", "dwmapi.dll")
IGNORE_FILE = ".lovelyignore"
_SKIP_ROOT_FILES = {m.lower() for m in METADATA_FILES} | {"changelog.md", "license", "license.txt", "license.md"}


def _norm(name: str) -> str:
    return name.replace("\\", "/").lstrip("/")


def runtime_prefix(namelist: list[str]) -> Optional[str]:
    """The folder a lovely release keeps its proxy DLL in ("" for the archive's root, "x/" for one wrapper folder),
    or None when the archive isn't lovely itself."""
    for raw in namelist:
        n = _norm(raw)
        low = n.lower()
        for dll in PROXY_DLLS:
            if low == dll or (low.endswith("/" + dll) and low.count("/") == 1):
                return n[: len(n) - len(dll)]
    return None


def _wrapper_prefix(namelist: list[str]) -> str:
    """`smods-main/` when every file of a mod archive sits in one folder, which is then the mod's folder itself and
    is renamed after the mod. lovely's own folder names (`lovely/`, `assets/`, `Mods/`) are never wrappers."""
    files = [_norm(n) for n in namelist if not n.endswith(("/", "\\"))]
    tops = {f.split("/", 1)[0] for f in files if "/" in f}
    if len(tops) != 1 or any("/" not in f for f in files):
        return ""
    top = next(iter(tops))
    return "" if top.lower() in ("lovely", "assets", "mods", "localization") else top + "/"


def mod_folders(installed_files: list[str]) -> list[str]:
    """The folders right under lovely/Mods that a mod's files live in (profile-relative, posix)."""
    out: list[str] = []
    for rel in installed_files:
        parts = PurePosixPath(rel).parts
        if len(parts) >= 4 and parts[0] == PROFILE_ROOT and parts[1] == MODS_DIR and parts[2].lower() != "lovely":
            folder = "/".join(parts[:3])
            if folder not in out:
                out.append(folder)
    return out


class LovelyLoader(ModLoader):
    id = "lovely"
    display_name = "lovely"
    runtime_display_name = "lovely (Thunderstore-lovely)"
    deploys_into_game_dir = True
    wine_dll_overrides = ("winmm",)  # lovely 0.6+ (every release Thunderstore carries now)
    log_name = "lovely"
    adopts_other_layouts = True  # Balatro mods installed while it (wrongly) used BepInEx are moved into lovely/Mods
    runtime_missing_hint = (
        "Instala Steamodded desde 'Buscar mods online' (lovely llega con él) o arrastra el .zip de lovely a la "
        "ventana, o usa 'Iniciar Vanilla'."
    )
    # Installed as a dependency of Steamodded from Thunderstore, or dropped on the window: no automatic source
    runtime_ref = None

    @staticmethod
    def base_dir(profile_dir: Path) -> Path:
        return Path(profile_dir) / PROFILE_ROOT

    @classmethod
    def mods_dir(cls, profile_dir: Path) -> Path:
        return cls.base_dir(profile_dir) / MODS_DIR

    def log_files(self, profile_dir: Path, game_dir: Optional[Path]) -> list[Path]:
        # lovely writes one log per start (lovely-<date>.log): newest first
        log_dir = self.mods_dir(profile_dir) / "lovely" / "log"
        try:
            logs = sorted(log_dir.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            logs = []
        return logs[:1]

    def detect_runtime_archive(self, mod_id: str, namelist: list[str]) -> tuple[bool, str]:
        prefix = runtime_prefix(namelist)
        if prefix is not None:
            return True, prefix
        return False, _wrapper_prefix(namelist)  # Not the runtime: a wrapper folder to strip from the mod

    def map_archive_member(
        self, rel_posix: str, mod_id: str, is_runtime: bool, runtime_prefix: str
    ) -> Optional[Path]:
        norm = _norm(rel_posix)
        if runtime_prefix:
            if not norm.lower().startswith(runtime_prefix.lower()):
                return None
            norm = norm[len(runtime_prefix):]
        parts = split_archive_path(norm)
        if parts is None:
            return None
        if len(parts) == 1 and parts[0].lower() in _SKIP_ROOT_FILES:
            return None

        if is_runtime:
            if len(parts) == 1 and parts[0].lower() in PROXY_DLLS:
                return Path(PROFILE_ROOT, parts[0].lower())
            if parts[0].lower() == "lovely" and len(parts) > 1:
                return Path(PROFILE_ROOT, MODS_DIR, "lovely", *parts[1:])  # lovely's config.toml
            return None  # Readme, icon...: the runtime needs nothing else

        if len(parts) == 1 and parts[0].lower() in PROXY_DLLS:
            return None  # A bundled proxy: the profile's lovely provides it
        if len(parts) > 2 and parts[0].lower() == "mods":
            # Packed from the game's mod folder (Mods/<mod>/...): keep each mod's own folder
            return Path(PROFILE_ROOT, MODS_DIR, safe_folder_name(parts[1]), *parts[2:])
        return Path(PROFILE_ROOT, MODS_DIR, safe_folder_name(mod_id), *parts)

    def map_local_file(self, mod_id: str, file_name: str) -> Optional[Path]:
        name = Path(file_name).name
        if name.lower() in PROXY_DLLS:
            return Path(PROFILE_ROOT, name.lower())  # A bare winmm.dll is lovely itself
        return Path(PROFILE_ROOT, MODS_DIR, safe_folder_name(mod_id), name) if name not in ("", ".", "..") else None

    def is_config_path(self, rel_posix: str) -> bool:
        # lovely's own config.toml; mods keep their settings in the game's save folder, not next to their files
        return rel_posix.lower().startswith(f"{PROFILE_ROOT}/mods/lovely/")

    def mod_owned_dirs(self, mod_id: str) -> list[Path]:
        return [Path(PROFILE_ROOT, MODS_DIR, safe_folder_name(mod_id))]

    def protected_dirs(self) -> list[Path]:
        root = Path(PROFILE_ROOT)
        return [Path("."), root, root / MODS_DIR, root / MODS_DIR / "lovely"]

    def runtime_entry(self, profile_dir: Path) -> Optional[Path]:
        base = self.base_dir(profile_dir)
        return next((base / d for d in PROXY_DLLS if (base / d).is_file()), None)

    def check_game_dir(
        self, game_dir: Path, deployed: dict[str, dict], profile_dir: Optional[Path] = None
    ) -> Optional[str]:
        game_dir = Path(game_dir)
        if not any(p.suffix.lower() == ".exe" for p in game_dir.iterdir() if p.is_file()):
            return f"No se encontró el .exe del juego en {game_dir}. lovely necesita la versión de Windows del juego."
        ours = self.runtime_entry(profile_dir) if profile_dir is not None else None
        if ours is not None and ours.name != "winmm.dll":
            return (
                f"El lovely de este perfil es una versión antigua ({ours.name}). Actualiza lovely (Thunderstore-lovely) "
                "desde Mods instalados o arrastra un lovely reciente (winmm.dll) y vuelve a iniciar con mods."
            )
        owned = {k.lower() for k in deployed}
        for dll in LEGACY_PROXY_DLLS:
            if dll in owned:
                continue
            if (game_dir / dll).is_file():
                # lovely stops at startup when it finds an older install of itself next to the game
                return (
                    f"Hay un {dll} de una instalación anterior de lovely en {game_dir}. lovely no arranca con él: "
                    f"bórralo (o renómbralo) y vuelve a iniciar con mods."
                )
        return None

    def deploy_files(self, profile_dir: Path, game_dir: Path) -> dict[str, Path]:
        dll = self.runtime_entry(profile_dir)
        return {dll.name: dll} if dll else {}

    def launch_args(self, profile_dir: Path, game_path: Callable[[Path], str]) -> list[str]:
        mods = self.mods_dir(profile_dir)
        mods.mkdir(parents=True, exist_ok=True)
        # Two argv items: lovely reads the value from the next argument
        return ["--mod-dir", game_path(mods)]


def set_mod_ignored(profile_dir: Path, installed_files: list[str], ignored: bool) -> None:
    """Disable (or enable again) a lovely mod: `.lovelyignore` in each of its folders under lovely/Mods."""
    for folder in mod_folders(installed_files):
        marker = Path(profile_dir) / folder / IGNORE_FILE
        try:
            if ignored:
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.touch()
            elif marker.exists():
                marker.unlink()
        except OSError:
            pass


__all__ = ["LovelyLoader", "LOVELY_PACKAGE_ID", "PROFILE_ROOT", "PROXY_DLLS", "mod_folders", "runtime_prefix", "set_mod_ignored"]
