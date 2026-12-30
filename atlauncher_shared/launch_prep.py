"""Launch-time work for loaders that live inside the game folder (HK Modding API, MelonLoader, ...).

Both apps' `GameLauncher.launch()` call these before starting the game:
- modded launch with such a loader: `prepare_in_folder_loader(...)` deploys the profile into the game folder;
- any Vanilla launch, and the "clean game folder" action: `restore_game_dir(...)` puts the original game back.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable, Optional

from .deploy import DeployError, GameDirDeployer, find_processes_using_dir
from .loaders.base import ModLoader

Emit = Callable[[str], None]


def game_dir_backup_root(data_dir: Path, game_slug: str) -> Path:
    return Path(data_dir) / "backups" / game_slug


def _runtime_mod(loader: ModLoader, mods: list[Any]) -> Optional[Any]:
    if not loader.runtime_ref:
        return None
    rt_id = loader.runtime_ref[1].lower()
    return next((m for m in mods if m.full_name.lower() == rt_id), None)


def restore_game_dir(
    game_dir: Path,
    backup_root: Path,
    emit: Optional[Emit] = None,
    is_game_running=find_processes_using_dir,
    changed: Optional[list[str]] = None,
) -> Optional[str]:
    """Undo any loader deploy in `game_dir`. Returns an error message, or None when the folder is clean.

    Paths removed or put back are appended to `changed` when given.
    """
    deployer = GameDirDeployer(game_dir, backup_root, is_game_running=is_game_running)
    if not deployer.manifest_path.is_file():
        return None
    try:
        res = deployer.restore()
    except (DeployError, OSError) as exc:
        return f"No se pudo restaurar la carpeta del juego: {exc}"
    if changed is not None:
        changed.extend(sorted(set(res.removed) | set(res.restored)))
    if emit and (res.removed or res.restored):
        emit(f"[AT Launcher] Juego original restaurado: {len(res.removed)} archivos de mods quitados, {len(res.restored)} originales repuestos")
    if emit and res.kept_game_files:
        emit(f"[AT Launcher] {len(res.kept_game_files)} archivos actualizados por el juego se dejaron como están")
    return None


def prepare_in_folder_loader(
    loader: ModLoader,
    game_dir: Path,
    profile_dir: Path,
    profile_name: str,
    mods: list[Any],
    backup_root: Path,
    emit: Optional[Emit] = None,
    is_game_running=find_processes_using_dir,
) -> Optional[str]:
    """Deploy the profile's loader files for a modded launch. Returns an error message, or None on success."""
    say = emit or (lambda _m: None)
    if not loader.is_runtime_ready(profile_dir):
        return (
            f"{loader.runtime_display_name} no está instalada en el perfil '{profile_name}'. "
            + (loader.runtime_missing_hint or "Instala cualquier mod desde 'Mods online' (se instala sola) o usa 'Iniciar Vanilla'.")
        )
    rt = _runtime_mod(loader, mods)
    if rt is not None and not rt.enabled:
        return f"'{rt.name}' está desactivada en el perfil '{profile_name}'. Actívala o usa 'Iniciar Vanilla'."

    deployer = GameDirDeployer(game_dir, backup_root, is_game_running=is_game_running)
    try:
        reason = loader.check_game_dir(game_dir, deployer.load_manifest()["files"], profile_dir)
        if reason:
            return reason
        files = loader.deploy_files(profile_dir, game_dir)
        res = deployer.apply(
            files,
            owner=loader.id,
            exclusive_dirs=loader.exclusive_dirs(game_dir),
            stray_files=loader.stray_files(),
        )
    except (DeployError, FileNotFoundError, OSError) as exc:
        return f"No se pudieron copiar los mods a la carpeta del juego: {exc}"
    say(
        f"[{loader.display_name}] {len(files)} archivos del perfil '{profile_name}' en la carpeta del juego "
        f"({len(res.deployed)} copiados, {len(res.backed_up)} originales guardados, {len(res.removed)} quitados)"
    )
    if res.stashed:
        say(f"[{loader.display_name}] {len(res.stashed)} archivos de otro gestor de mods apartados hasta la vuelta a Vanilla")
    return None


def _windows_short_path(path: Path) -> Optional[str]:
    """8.3 form of an existing Windows path (no spaces), when the volume keeps short names."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, len(buf))  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return None
    return buf.value if 0 < n < len(buf) else None


def space_free_dir(target: Path, links_root: Path, name: str) -> str:
    """A path to the folder `target` with no spaces, for launch arguments: Steam's `-applaunch` may split an
    argument on spaces, and loaders then silently ignore the path. Profile names can contain spaces.

    Returns `target` itself when it has none; on Windows its 8.3 short path; elsewhere a symlink named
    `name` under `links_root` (Wine and Proton follow it). Falls back to `target` when neither works.
    """
    target = Path(target).absolute()
    if " " not in str(target):
        return str(target)
    short = _windows_short_path(target)
    if short and " " not in short:
        return short
    links_root = Path(links_root).absolute()
    if sys.platform == "win32" or " " in str(links_root):
        return str(target)
    link = links_root / (re.sub(r"[^A-Za-z0-9._-]+", "_", name) or "profile")
    try:
        links_root.mkdir(parents=True, exist_ok=True)
        if link.is_symlink():
            if os.readlink(link) == str(target):
                return str(link)
            link.unlink()
        elif link.exists():
            return str(target)  # Not ours: don't touch it
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        return str(target)
    return str(link)


def loader_launch_args(
    loader: ModLoader,
    profile_dir: Path,
    links_root: Path,
    link_key: str,
    to_game_path: Callable[[str], str],
) -> list[str]:
    """Arguments the loader needs on a modded launch, with every folder given as a space-free path.

    `to_game_path` maps a path on this machine to what the game sees (a Z:\\ path under Proton); it must not
    resolve symlinks, or the space-free link is lost.
    """

    def game_path(folder: Path) -> str:
        digest = hashlib.sha1(str(Path(folder).absolute()).encode("utf-8")).hexdigest()[:8]
        return to_game_path(space_free_dir(folder, links_root, f"{link_key}-{Path(folder).name}-{digest}"))

    return loader.launch_args(profile_dir, game_path)


def links_root_for(data_dir: Path) -> Path:
    return Path(data_dir) / "links"
