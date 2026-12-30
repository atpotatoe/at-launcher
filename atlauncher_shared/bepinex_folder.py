"""The `BepInEx` folder inside the game folder, which AT Launcher's profiles normally do without.

- Link: AT Launcher keeps BepInEx in the profile, but some IL2CPP mods look for `<game>/BepInEx/interop` instead of
  asking BepInEx where it is (Miside Custom Models Loader: without it, its F1 menu never opens). While an IL2CPP
  profile is active, `<game>/BepInEx` is a link to the profile's folder. It must be a link and not a copy: .NET
  refuses to load an assembly twice from two different files, and accepts the same file through two paths.
- Hand-installed BepInEx: with a "mod folder" loader the user's own BepInEx may live in the game folder. AT Launcher
  only switches its Doorstop on for a modded launch and off for a Vanilla one.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

FOLDER_NAME = "BepInEx"


def _is_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(os.path, "isjunction", None)  # Python 3.12+; always False off Windows
    return bool(is_junction and is_junction(path))


def _link_target(path: Path) -> Path:
    target = os.readlink(path)
    if target.startswith("\\\\?\\"):  # How Windows spells a junction's target
        target = target[4:]
    return Path(os.path.normpath(os.path.join(path.parent, target)))


def _is_ours(link: Path, profiles_root: Path) -> bool:
    """A link into AT Launcher's profiles. A link the user made to somewhere else is never touched."""
    if not _is_link(link):
        return False
    try:
        target = _link_target(link)
    except OSError:
        return False
    roots = {os.path.normcase(os.path.abspath(profiles_root)), os.path.normcase(os.path.realpath(profiles_root))}
    return any(os.path.normcase(str(target)).startswith(root + os.sep) for root in roots)


def _make_link(link: Path, target: Path) -> None:
    if sys.platform == "win32":  # Junctions need no administrator rights; symlinks do
        import _winapi

        _winapi.CreateJunction(str(target), str(link))  # type: ignore[attr-defined]
    else:
        link.symlink_to(target, target_is_directory=True)


def unlink_profile_folder(game_dir: Path, profiles_root: Path) -> bool:
    """Remove `<game>/BepInEx` if it is AT Launcher's link. The profile it points to is not touched."""
    link = Path(game_dir) / FOLDER_NAME
    if not _is_ours(link, profiles_root):
        return False
    try:
        if link.is_symlink():
            link.unlink()
        else:
            os.rmdir(link)  # A junction: removes the link only
    except OSError:
        return False
    return True


def link_profile_folder(game_dir: Path, profile_dir: Path, profiles_root: Path) -> str:
    """Point `<game>/BepInEx` at the profile's. Returns "linked", "occupied" (the game folder has a BepInEx of its
    own, which is left alone) or "failed"."""
    link = Path(game_dir) / FOLDER_NAME
    target = Path(os.path.abspath(Path(profile_dir) / FOLDER_NAME))
    if _is_ours(link, profiles_root):
        if os.path.normcase(str(_link_target(link))) == os.path.normcase(str(target)):
            return "linked"
        if not unlink_profile_folder(game_dir, profiles_root):
            return "failed"
    elif _is_link(link) or link.exists():
        return "occupied"
    try:
        _make_link(link, target)
    except OSError:
        return "failed"
    return "linked"


def has_own_bepinex(game_dir: Path) -> bool:
    """The user installed BepInEx in the game folder: its core, and the Doorstop files that load it."""
    gdir = Path(game_dir)
    folder = gdir / FOLDER_NAME
    return (
        not _is_link(folder)
        and (folder / "core").is_dir()
        and (gdir / "winhttp.dll").is_file()
        and (gdir / "doorstop_config.ini").is_file()
    )


def occupied_warning(game_name: str) -> str:
    return (
        f"{game_name} ya tiene una carpeta BepInEx propia dentro del juego, y algunos mods del perfil pueden fallar "
        "al buscarla. Quítala de la carpeta del juego, o usa el cargador 'Carpeta de mods' en Ajustes."
    )
