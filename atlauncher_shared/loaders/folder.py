"""Mods copied into a folder of the game, for games whose own loader the user installs once (SRML for Slime
Rancher), or that read mods straight from a folder (`Mods/`, Unreal's `~mods/`...).

Profile layout mirrors the game folder:
    <profile>/gamefiles/<target>/...                    e.g. gamefiles/Mods/MyMod/ModInfo.xml
    <profile>/gamefiles/SRML/Mods/<Mod Name>/...        SRML: one folder per mod (it scans Mods/ recursively)
Before a modded launch the profile's target folder is copied into the game (atlauncher_shared.deploy, which backs
up any original it replaces); a Vanilla launch takes the copies out again. Files the user put into the game's
folder by hand are left where they are.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

from .base import METADATA_FILES, ModLoader, find_unity_data_dir, safe_folder_name, split_archive_path

PROFILE_ROOT = "gamefiles"
FOLDER_PREFIX = "folder:"
SRML_ID = "srml"
SRML_DOWNLOAD_PAGES = ("nexusmods.com/slimerancher/mods/2", "github.com/SlimeRancherModding/SRML/releases")

_BAD_NAME_CHARS = set('<>:"|?*')


def normalize_target(path: str) -> Optional[str]:
    """Folder inside the game as `a/b` (backslashes allowed), or None when it isn't one: empty, absolute, with
    `..`, a drive (`C:`) or characters Windows can't use in a name. Case is kept: Linux folders are case-sensitive."""
    raw = (path or "").strip()
    if not raw or raw.startswith(("/", "\\", "~")):
        return None
    parts = [p.strip() for p in raw.replace("\\", "/").split("/")]
    parts = [p for p in parts if p not in ("", ".")]
    if not parts or any(p == ".." or any(c in _BAD_NAME_CHARS or ord(c) < 32 for c in p) for p in parts):
        return None
    return "/".join(parts)


def path_inside_target(parts: tuple[str, ...], target_parts: tuple[str, ...]) -> Optional[tuple[str, ...]]:
    """Where an archive member goes inside the target folder, as path parts; None to skip the member.

    `parts` is the member's path in the archive, already safe (no `..`, no drive); `target_parts` is the game's
    mod folder, e.g. ("SRML", "Mods"). Mods are packed in different ways, for example with target SRML/Mods:
        MyMod.dll                      -> loose files, meant for the target folder itself
        MyMod/MyMod.dll                -> the mod's own folder (7 Days to Die and others need it kept)
        SRML/Mods/MyMod.dll            -> packed from the game folder: the target is already in the path
        Mods/MyMod.dll                 -> part of the target's path
        MyMod-1.2/SRML/Mods/MyMod.dll  -> the same, inside a wrapper folder
    Folder names are compared without case (Windows modders pack "mods/" for a "Mods" folder).
    """
    lower = [p.lower() for p in parts]
    target = [p.lower() for p in target_parts]
    # The longest end of the target's path first (SRML/Mods, then Mods), at its shallowest place in the member:
    # archives packed from the game folder have it near the top, and a deeper "Mods" may be the mod's own folder.
    for k in range(len(target), 0, -1):
        for i in range(len(lower) - k):  # At least one part must follow the anchor
            if lower[i : i + k] == target[-k:]:
                return parts[i + k :]
    return parts  # No anchor: loose files, or the mod's own folder, which the game may need


class ModFolderLoader(ModLoader):
    """`folder:<path>`: the profile's mods are copied into `<path>` inside the game folder for a modded launch."""

    deploys_into_game_dir = True
    works_with_own_bepinex = True
    # Thunderstore packages are laid out for BepInEx (BepInEx/plugins/...); Nexus mods and local files are not.
    allowed_sources: Optional[tuple[str, ...]] = ("nexus",)

    def __init__(
        self, target: str, loader_id: str = "", display_name: str = "", per_mod_folder: bool = False
    ) -> None:
        norm = normalize_target(target)
        if norm is None:
            raise ValueError(f"Carpeta de mods no válida: {target!r}")
        self.target = norm
        self.target_parts = tuple(norm.split("/"))
        self.id = loader_id or FOLDER_PREFIX + norm
        self.display_name = display_name or f"Carpeta de mods ({norm})"
        self.runtime_display_name = ""
        self.per_mod_folder = per_mod_folder

    def _target_dir(self) -> Path:
        return Path(PROFILE_ROOT, *self.target_parts)

    def _mod_dir(self, mod_id: str) -> Path:
        return self._target_dir() / safe_folder_name(mod_id) if self.per_mod_folder else self._target_dir()

    def map_archive_member(
        self, rel_posix: str, mod_id: str, is_runtime: bool, runtime_prefix: str
    ) -> Optional[Path]:
        parts = split_archive_path(rel_posix)
        if parts is None or (len(parts) == 1 and parts[0].lower() in METADATA_FILES):
            return None
        inside = path_inside_target(parts, self.target_parts)
        if not inside or any(p in ("", ".", "..") or ":" in p for p in inside):
            return None
        return self._mod_dir(mod_id).joinpath(*inside)

    def map_local_file(self, mod_id: str, file_name: str) -> Optional[Path]:
        name = Path(file_name).name
        return self._mod_dir(mod_id) / name if name not in ("", ".", "..") else None

    def mod_owned_dirs(self, mod_id: str) -> list[Path]:
        return [self._mod_dir(mod_id)] if self.per_mod_folder else []

    def protected_dirs(self) -> list[Path]:
        dirs = [Path("."), Path(PROFILE_ROOT)]
        for i in range(1, len(self.target_parts) + 1):
            dirs.append(Path(PROFILE_ROOT, *self.target_parts[:i]))
        return dirs

    def runtime_entry(self, profile_dir: Path) -> Optional[Path]:
        d = profile_dir / self._target_dir()
        return d if d.is_dir() else None

    def is_runtime_ready(self, profile_dir: Path) -> bool:
        return True  # Nothing to install into the profile: the game's own loader, if any, is the user's

    def deploy_files(self, profile_dir: Path, game_dir: Path) -> dict[str, Path]:
        from ..deploy import collect_tree  # (deploy imports this package)

        files = collect_tree(profile_dir / self._target_dir(), self.target)
        # Disabled mods are renamed *.old; keep them out of the game folder.
        return {rel: src for rel, src in files.items() if not rel.lower().endswith(".old")}


def _file_mentions(path: Path, needle: bytes) -> bool:
    try:
        return needle in path.read_bytes()
    except OSError:
        return False


class SRMLLoader(ModFolderLoader):
    """Slime Rancher Mod Loader. Its installer patches the game once: it copies SRML.dll next to the game's
    Assembly-CSharp.dll and patches that to load it. SRML then loads every mod under `SRML/Mods`, subfolders
    included."""

    def __init__(self) -> None:
        super().__init__("SRML/Mods", loader_id=SRML_ID, display_name="SRML (Slime Rancher)", per_mod_folder=True)
        self.runtime_display_name = "SRML"

    def check_game_dir(
        self, game_dir: Path, deployed: dict[str, dict], profile_dir: Optional[Path] = None
    ) -> Optional[str]:
        data_dir = find_unity_data_dir(game_dir)
        managed = data_dir / "Managed" if data_dir else None
        has_srml = bool(managed and (managed / "SRML.dll").is_file())
        if has_srml and _file_mentions(managed / "Assembly-CSharp.dll", b"SRML"):
            return None
        install = (
            "SRML se instala una sola vez con su propio instalador: descárgalo de "
            f"{SRML_DOWNLOAD_PAGES[0]} (o {SRML_DOWNLOAD_PAGES[1]}), ábrelo y elige la carpeta del juego. "
            "Después, inicia con mods desde AT Launcher. 'Iniciar Vanilla' sigue funcionando."
        )
        if sys.platform.startswith("linux"):  # The installer is a Windows program
            install = install.replace(", ábrelo y", ", ábrelo con Wine o Proton (en Linux no se abre con doble clic) y")
        if has_srml:
            return (
                "SRML está en la carpeta del juego, pero el juego ya no lo carga (una actualización o 'Verificar "
                f"integridad' de Steam lo quitó). {install}"
            )
        return f"SRML no está instalado en Slime Rancher. {install}"
