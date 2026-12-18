"""Hollow Knight Modding API (the loader Lumafly and Scarab install).

Profile layout mirrors the game's `hollow_knight_Data/Managed/` folder:
    <profile>/hkapi/Managed/Assembly-CSharp.dll, MMHOOK_*.dll, ...   <- the Modding API
    <profile>/hkapi/Managed/Mods/<Mod Name>/...                      <- one folder per mod
Before a modded launch the whole tree is deployed into `<Game>_Data/Managed/` with backups
(see atlauncher_shared.deploy); a Vanilla launch restores the original game files.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from .base import METADATA_FILES, ModLoader, find_unity_data_dir, safe_folder_name, split_archive_path

HK_API_PACKAGE_ID = "ModdingAPI"
PROFILE_ROOT = "hkapi"


# Version strings ("1.5.12620", "1.5.78.11833") are stored as UTF-16 in Assembly-CSharp.dll
_UTF16_VERSION_RE = re.compile(rb"1\x00\.\x00(?:\d\x00){1,6}(?:\.\x00(?:\d\x00){1,6}){1,2}")


def assembly_game_version(path: Path) -> Optional[str]:
    """Hollow Knight version an Assembly-CSharp.dll belongs to (the game's own, or the one a Modding API
    build targets): the highest version string in it; older ones are save-format constants."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    found = {m.group(0).decode("utf-16-le") for m in _UTF16_VERSION_RE.finditer(data)}
    if not found:
        return None
    return max(found, key=lambda v: tuple(int(x) for x in v.split(".")))


def _same_release(a: str, b: str) -> bool:
    return a.split(".")[:3] == b.split(".")[:3]


def is_modded_assembly(path: Path) -> bool:
    """True if this Assembly-CSharp.dll is the Modding API's patched build (vanilla has no ModHooks type)."""
    try:
        return b"ModHooks" in path.read_bytes()
    except OSError:
        return False


class HKModdingApiLoader(ModLoader):
    id = "hk_api"
    display_name = "Hollow Knight Modding API"
    runtime_display_name = "Modding API"
    deploys_into_game_dir = True
    runtime_ref = ("hk_modlinks", HK_API_PACKAGE_ID)

    @staticmethod
    def _managed() -> Path:
        return Path(PROFILE_ROOT, "Managed")

    def _mod_dir(self, mod_id: str) -> Path:
        return self._managed() / "Mods" / safe_folder_name(mod_id)

    def detect_runtime_archive(self, mod_id: str, namelist: list[str]) -> tuple[bool, str]:
        if mod_id == HK_API_PACKAGE_ID:
            return True, ""
        root_files = {n.replace("\\", "/").lstrip("/").lower() for n in namelist if "/" not in n.strip("/")}
        is_api = "assembly-csharp.dll" in root_files and "mmhook_assembly-csharp.dll" in root_files
        return is_api, ""

    def map_archive_member(
        self, rel_posix: str, mod_id: str, is_runtime: bool, runtime_prefix: str
    ) -> Optional[Path]:
        parts = split_archive_path(rel_posix)
        if parts is None:
            return None
        if len(parts) == 1 and parts[0].lower() in METADATA_FILES:
            return None
        if is_runtime:
            return self._managed().joinpath(*parts)
        return self._mod_dir(mod_id).joinpath(*parts)

    def map_local_file(self, mod_id: str, file_name: str) -> Optional[Path]:
        return self._mod_dir(mod_id) / Path(file_name).name

    def mod_owned_dirs(self, mod_id: str) -> list[Path]:
        return [self._mod_dir(mod_id)]

    def protected_dirs(self) -> list[Path]:
        return [Path("."), Path(PROFILE_ROOT), self._managed(), self._managed() / "Mods"]

    def runtime_entry(self, profile_dir: Path) -> Optional[Path]:
        p = profile_dir / self._managed() / "Assembly-CSharp.dll"
        return p if p.is_file() else None

    def exclusive_dirs(self, game_dir: Path) -> list[str]:
        data_dir = find_unity_data_dir(game_dir)
        return [f"{data_dir.name}/Managed/Mods"] if data_dir else []

    def check_game_dir(
        self, game_dir: Path, deployed: dict[str, dict], profile_dir: Optional[Path] = None
    ) -> Optional[str]:
        data_dir = find_unity_data_dir(game_dir)
        if data_dir is None:
            return f"No se encontró la carpeta *_Data/Managed del juego en {game_dir}."
        asm = data_dir / "Managed" / "Assembly-CSharp.dll"
        rel = f"{data_dir.name}/Managed/Assembly-CSharp.dll"
        if not asm.is_file():
            return None
        from ..deploy import _sha256  # (deploy imports this package)

        entry = deployed.get(rel)
        if entry is not None and entry.get("sha256") == _sha256(asm):
            return None  # Our own deployed copy
        if is_modded_assembly(asm):
            return (
                "Hollow Knight ya tiene la Modding API instalada por otro gestor (Lumafly o Scarab). "
                "Vuelve el juego a Vanilla en ese gestor, o usa 'Verificar integridad de los archivos' en Steam, "
                "y luego inicia con mods desde AT Launcher para que pueda guardar una copia del juego original."
            )
        if profile_dir is not None:
            api_target = assembly_game_version(profile_dir / self._managed() / "Assembly-CSharp.dll")
            game_version = assembly_game_version(asm)
            if api_target and game_version and not _same_release(api_target, game_version):
                return (
                    f"La Modding API del perfil es para Hollow Knight {api_target}, pero tu juego es la versión "
                    f"{game_version}, y con ella el juego se cerraría al iniciar. En Steam: Propiedades → "
                    f"Versiones del juego y betas → elige la versión {api_target}, o espera a que salga una "
                    "Modding API para tu versión. 'Iniciar Vanilla' sigue funcionando."
                )
        return None

    def deploy_files(self, profile_dir: Path, game_dir: Path) -> dict[str, Path]:
        data_dir = find_unity_data_dir(game_dir)
        if data_dir is None:
            raise FileNotFoundError(f"No se encontró la carpeta *_Data/Managed del juego en {game_dir}")
        from ..deploy import collect_tree

        files = collect_tree(profile_dir / self._managed(), f"{data_dir.name}/Managed")
        # Disabled mods are renamed *.dll.old; the API only loads *.dll, but keep the game folder clean.
        return {rel: src for rel, src in files.items() if not rel.lower().endswith(".old")}
