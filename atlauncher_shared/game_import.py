"""Adding a game from a dropped archive: where it goes, how it's unzipped, and when its folder may be deleted.

Games are unzipped into their own folder under the games folder (Settings; `~/Games/AT Launcher` by default):
first into `<name>.part`, renamed when complete, so a failed or interrupted unzip never looks like a game.
"""

from __future__ import annotations

import os
import shutil
import stat
import zipfile
from pathlib import Path
from typing import Callable, Optional

from .archives import MAX_FILES, MAX_TOTAL_BYTES, ArchiveError, zip_view
from .loaders.base import safe_folder_name, split_archive_path

LINUX_EXEC_SUFFIXES = (".x86_64", ".x86", ".sh", ".appimage", ".bin")
_COPY_CHUNK = 1024 * 1024


def default_games_dir() -> Path:
    """`~/Games/AT Launcher` (on Windows `%USERPROFILE%\\Games\\AT Launcher`)."""
    return Path.home() / "Games" / "AT Launcher"


def games_dir_for(setting: str) -> Path:
    """The folder from Settings, or the default when it's empty."""
    text = (setting or "").strip()
    return Path(text).expanduser() if text else default_games_dir()


def unique_folder(root: Path, name: str) -> Path:
    """`root/<name>`, or `root/<name> (2)`, `(3)`… when that folder (or its unfinished `.part`) exists."""
    base = safe_folder_name(name, "Juego")
    candidate = root / base
    n = 2
    while candidate.exists() or candidate.with_name(candidate.name + ".part").exists():
        candidate = root / f"{base} ({n})"
        n += 1
    return candidate


def _wrapper_prefix(names: list[str]) -> str:
    tops = {n.split("/", 1)[0] for n in names}
    if len(tops) == 1 and all("/" in n for n in names):
        return next(iter(tops)) + "/"
    return ""


def _looks_executable(path: Path) -> bool:
    if path.suffix.lower() in LINUX_EXEC_SUFFIXES:
        return True
    try:
        with path.open("rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


def extract_game(
    archive: Path,
    games_root: Path,
    name: str,
    work_dir: Path,
    progress: Optional[Callable[[int, int], None]] = None,
) -> Path:
    """Unzip a .zip/.7z/.rar game into its own new folder under `games_root` and return that folder.

    A single top-level wrapper folder is dropped (`Game v1/Game.exe` becomes `<folder>/Game.exe`). Linux
    binaries get their executable bit back. `progress(done_bytes, total_bytes)` is called while copying."""
    games_root.mkdir(parents=True, exist_ok=True)
    with zip_view(archive, work_dir) as zpath:
        with zipfile.ZipFile(zpath) as zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
            names = [i.filename.replace("\\", "/").lstrip("/") for i in infos]
            if not infos:
                raise ArchiveError(f"{archive.name} está vacío.")
            if len(infos) > MAX_FILES:
                raise ArchiveError(f"{archive.name} tiene demasiados archivos ({len(infos)}).")
            total = sum(i.file_size for i in infos)
            if total > MAX_TOTAL_BYTES:
                raise ArchiveError(f"{archive.name} ocupa demasiado al descomprimirlo.")
            free = shutil.disk_usage(games_root).free
            if total > free:
                gb = lambda b: f"{b / 1024**3:.1f} GB"  # noqa: E731
                raise ArchiveError(f"No hay espacio: el juego ocupa {gb(total)} y quedan {gb(free)} libres.")

            prefix = _wrapper_prefix(names)
            dest = unique_folder(games_root, name)
            part = dest.with_name(dest.name + ".part")
            part.mkdir(parents=True)
            done = 0
            try:
                for info, raw in zip(infos, names):
                    rel = raw[len(prefix):] if prefix and raw.startswith(prefix) else raw
                    parts = split_archive_path(rel)
                    if parts is None:  # `..`, absolute or empty paths are skipped, never written outside
                        continue
                    target = part.joinpath(*parts)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as src, target.open("wb") as out:
                        while True:
                            chunk = src.read(_COPY_CHUNK)
                            if not chunk:
                                break
                            out.write(chunk)
                            done += len(chunk)
                            if progress:
                                progress(done, total)
                    mode = (info.external_attr >> 16) & 0o777
                    if mode & 0o111 or _looks_executable(target):
                        target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                os.replace(part, dest)
            except BaseException:
                shutil.rmtree(part, ignore_errors=True)
                raise
    return dest


def managed_folder_to_delete(entry: dict, games_root: Path) -> Optional[Path]:
    """The folder of a game AT Launcher unzipped itself, when it's safe to delete: inside the games folder,
    never the games folder itself. None for every other game."""
    if not entry.get("managed_install"):
        return None
    raw = str(entry.get("install_dir") or "").strip()
    if not raw:
        return None
    try:
        folder = Path(raw).resolve()
        root = games_root.resolve()
    except OSError:
        return None
    if folder == root or root not in folder.parents or not folder.is_dir():
        return None
    return folder
