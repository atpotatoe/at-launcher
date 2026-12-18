"""Launch-time work for loaders that live inside the game folder (HK Modding API, MelonLoader, ...).

Both apps' `GameLauncher.launch()` call these before starting the game:
- modded launch with such a loader: `prepare_in_folder_loader(...)` deploys the profile into the game folder;
- any Vanilla launch, and the "clean game folder" action: `restore_game_dir(...)` puts the original game back.
"""

from __future__ import annotations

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
            "Instala cualquier mod desde 'Mods online' (se instala sola) o usa 'Iniciar Vanilla'."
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
        res = deployer.apply(files, owner=loader.id, exclusive_dirs=loader.exclusive_dirs(game_dir))
    except (DeployError, FileNotFoundError, OSError) as exc:
        return f"No se pudieron copiar los mods a la carpeta del juego: {exc}"
    say(
        f"[{loader.display_name}] {len(files)} archivos del perfil '{profile_name}' en la carpeta del juego "
        f"({len(res.deployed)} copiados, {len(res.backed_up)} originales guardados, {len(res.removed)} quitados)"
    )
    if res.stashed:
        say(f"[{loader.display_name}] {len(res.stashed)} archivos de otro gestor de mods apartados hasta la vuelta a Vanilla")
    return None
