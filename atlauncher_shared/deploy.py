"""Copy a profile's loader files into a game folder for one launch, backing up every original they replace.

Loaders such as the Hollow Knight Modding API, MelonLoader and SRML only work from inside the game folder,
while AT Launcher keeps mods per profile. Before each modded launch the launcher calls `apply()` with the
profile's files; for a Vanilla launch (or when cleaning up) it calls `restore()`.

State lives in `<game_dir>/.atlauncher_loader_deploy.json`, separate from the Doorstop manifest
(`.atlauncher_deployed.json`), which is a plain list that `deploy_doorstop()` rewrites on every launch.

Safety rules:
- Never write outside `game_dir`.
- Back up an original file before overwriting it; restore it byte-for-byte later.
- If the game replaced one of our files since the last deploy (Steam update, "verify files"),
  treat the new file as the original: back it up again instead of restoring a stale copy.
- Record each change in the manifest before touching the game folder, so an interrupted run never
  loses an original.
- "Exclusive" folders (e.g. Hollow Knight's `Managed/Mods`) hold only the profile's files while deployed:
  anything else found there (mods left by another manager) is moved into the backup folder and put back
  by `restore()`.
- "Stray" files are what a loader writes into the game folder when the game is started outside AT Launcher
  while deployed (MelonLoader's `UserData/Loader.cfg` and logs). `restore()` removes them, only inside
  folders that did not exist before the first deploy, and only files matching the loader's patterns.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .loaders.base import is_safe_relpath

LOADER_DEPLOY_MANIFEST = ".atlauncher_loader_deploy.json"
MANIFEST_VERSION = 1


class DeployError(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _move_file(src: Path, dest: Path) -> None:
    """Move `src` onto `dest` (replacing it), also across filesystems: backups and game libraries are often
    on different drives. The copy is verified before the source is deleted; `dest` is replaced atomically."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(src, dest)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    tmp = dest.with_name(dest.name + ".atl-tmp")
    shutil.copy2(src, tmp, follow_symlinks=False)
    if not tmp.is_symlink() and _sha256(tmp) != _sha256(src):
        tmp.unlink()
        raise DeployError(f"La copia de {src.name} no coincide con el original; no se movió.")
    os.replace(tmp, dest)
    src.unlink()


def _norm_rel(rel: str) -> str:
    parts = tuple(p for p in rel.replace("\\", "/").split("/") if p)
    if not is_safe_relpath(parts):
        raise DeployError(f"Ruta no permitida dentro de la carpeta del juego: {rel!r}")
    return "/".join(parts)


def collect_tree(src_dir: Path, dest_prefix: str = "") -> dict[str, Path]:
    """Map every file under `src_dir` to `<dest_prefix>/<relative path>` for `apply()`."""
    out: dict[str, Path] = {}
    if not src_dir.is_dir():
        return out
    prefix = dest_prefix.strip("/")
    for p in sorted(src_dir.rglob("*")):
        if p.is_file():
            rel = p.relative_to(src_dir).as_posix()
            out[f"{prefix}/{rel}" if prefix else rel] = p
    return out


def find_processes_using_dir(game_dir: Path) -> list[int]:
    """Best-effort: PIDs whose executable or command line points into `game_dir` (Linux /proc only)."""
    if not sys.platform.startswith("linux"):
        return []
    try:
        root = str(game_dir.resolve())
    except OSError:
        return []
    wine_root = "Z:" + root.replace("/", "\\")
    # Proton maps each Steam library to its own drive letter (e.g. S:\\steamapps\\common\\<Game>)
    marker = "/steamapps/common/"
    steam_tail = (":\\" + root[root.lower().index(marker) + 1 :].replace("/", "\\")).lower() if marker in root.lower() else ""
    hits: list[int] = []
    me = os.getpid()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == me:
            continue
        try:
            exe = os.readlink(entry / "exe")
        except OSError:
            exe = ""
        try:
            cmd = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            cmd = ""
        low_cmd = cmd.lower()
        if (
            exe.startswith(root + "/")
            or (root + "/") in cmd
            or wine_root.lower() + "\\" in low_cmd
            or (steam_tail and steam_tail + "\\" in low_cmd)
        ):
            hits.append(int(entry.name))
    return hits


@dataclass
class DeployResult:
    deployed: list[str] = field(default_factory=list)  # Files written into the game folder
    backed_up: list[str] = field(default_factory=list)  # Originals saved before being replaced
    removed: list[str] = field(default_factory=list)  # Files of ours removed (no longer in the profile, or restore)
    restored: list[str] = field(default_factory=list)  # Originals put back
    kept_game_files: list[str] = field(default_factory=list)  # Files the game replaced since our deploy; left alone
    stashed: list[str] = field(default_factory=list)  # Foreign files moved out of exclusive folders


class GameDirDeployer:
    def __init__(
        self,
        game_dir: Path,
        backup_root: Path,
        is_game_running: Optional[Callable[[Path], list[int]]] = find_processes_using_dir,
    ) -> None:
        self.game_dir = Path(game_dir)
        self.backup_root = Path(backup_root)
        self.manifest_path = self.game_dir / LOADER_DEPLOY_MANIFEST
        self._is_game_running = is_game_running

    # ---- manifest ----
    def load_manifest(self) -> dict:
        if self.manifest_path.is_file():
            try:
                data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("files"), dict):
                    data.setdefault("created_dirs", [])
                    data.setdefault("stashed", {})
                    data.setdefault("strays", {"patterns": [], "dirs": []})
                    return data
            except (OSError, json.JSONDecodeError):
                pass
        return {
            "version": MANIFEST_VERSION,
            "owner": "",
            "files": {},
            "created_dirs": [],
            "stashed": {},
            "strays": {"patterns": [], "dirs": []},
        }

    def _save_manifest(self, data: dict) -> None:
        if not data["files"] and not data.get("created_dirs") and not data.get("stashed"):
            try:
                self.manifest_path.unlink()
            except FileNotFoundError:
                pass
            return
        tmp = self.manifest_path.with_name(self.manifest_path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.manifest_path)

    def is_deployed(self) -> bool:
        return bool(self.load_manifest()["files"])

    # ---- helpers ----
    def _target(self, rel: str) -> Path:
        target = self.game_dir.joinpath(*rel.split("/"))
        root = self.game_dir.resolve()
        if root not in target.resolve().parents:
            raise DeployError(f"Ruta fuera de la carpeta del juego: {rel!r}")
        return target

    def _backup_path(self, rel: str) -> Path:
        return self.backup_root.joinpath(*rel.split("/"))

    def _stash_path(self, rel: str) -> Path:
        return self.backup_root.joinpath("_stashed", *rel.split("/"))

    def _stash_foreign(self, exclusive_dirs: list[str], wanted: dict[str, Path], data: dict, result: DeployResult) -> None:
        """Move files we don't own out of the exclusive folders (recorded first, then moved)."""
        for rel_dir in exclusive_dirs:
            d = self._target(rel_dir + "/x").parent
            if not d.is_dir():
                continue
            for f in sorted(x for x in d.rglob("*") if x.is_file() or x.is_symlink()):
                rel = f.relative_to(self.game_dir).as_posix()
                if rel in wanted or rel in data["files"] or rel in data["stashed"]:
                    continue
                data["stashed"][rel] = {"sha256": _sha256(f) if f.is_file() else ""}
                self._save_manifest(data)
                _move_file(f, self._stash_path(rel))
                result.stashed.append(rel)

    def _unstash_all(self, data: dict, result: DeployResult) -> None:
        for rel in list(data.get("stashed", {})):
            src = self._stash_path(rel)
            target = self._target(rel)
            if src.exists() or src.is_symlink():
                if target.exists():
                    result.kept_game_files.append(rel)  # Something new took its place; the old file stays in the backup folder
                else:
                    _move_file(src, target)
                    result.restored.append(rel)
            del data["stashed"][rel]
            self._save_manifest(data)

    def _check_not_running(self) -> None:
        if self._is_game_running is None:
            return
        pids = self._is_game_running(self.game_dir)
        if pids:
            raise DeployError(
                "El juego parece estar abierto (PID " + ", ".join(map(str, pids[:5])) + "). Ciérralo e inténtalo de nuevo."
            )

    @staticmethod
    def _copy_atomic(src: Path, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".atl-tmp")
        shutil.copy2(src, tmp)
        try:
            os.replace(tmp, dest)
        except PermissionError as exc:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise DeployError(f"No se pudo reemplazar {dest.name}: ¿el juego está abierto? ({exc})") from exc

    def _ensure_parent_dirs(self, rel: str, data: dict) -> None:
        cur = self.game_dir
        for part in rel.split("/")[:-1]:
            cur = cur / part
            if not cur.exists():
                cur.mkdir()
                rel_dir = cur.relative_to(self.game_dir).as_posix()
                if rel_dir not in data["created_dirs"]:
                    data["created_dirs"].append(rel_dir)

    def _undeploy_one(self, rel: str, entry: dict, data: dict, result: DeployResult) -> None:
        """Remove our file at `rel` and put the original back, unless the game replaced our file meanwhile."""
        target = self._target(rel)
        backup = self._backup_path(rel) if entry.get("backup") else None
        current = _sha256(target) if target.is_file() else None

        if current is not None and current != entry.get("sha256"):
            # Not our file any more (game update / verify, or an interrupted deploy): leave it in place.
            result.kept_game_files.append(rel)
        elif backup is not None and backup.is_file():
            _move_file(backup, target)  # Replaces our file (if still there) with the original
            if current is not None:
                result.removed.append(rel)
            result.restored.append(rel)
        elif current is not None:
            target.unlink()
            result.removed.append(rel)
        if backup is not None and backup.exists():
            backup.unlink()
        del data["files"][rel]
        self._save_manifest(data)

    def _prune_created_dirs(self, data: dict) -> None:
        for rel_dir in sorted(data.get("created_dirs", []), key=lambda d: d.count("/"), reverse=True):
            d = self.game_dir.joinpath(*rel_dir.split("/"))
            try:
                if d.is_dir() and not any(d.iterdir()):
                    d.rmdir()
            except OSError:
                continue
            if not d.exists():
                data["created_dirs"].remove(rel_dir)

    def _record_strays(self, patterns: list[str], data: dict) -> None:
        """On a fresh deploy, note which of the patterns' top folders are absent (so anything there later is ours)."""
        clean = [_norm_rel(p) for p in patterns]
        if data["files"] or data["strays"].get("patterns"):
            if clean and not data["strays"].get("patterns"):
                data["strays"] = {"patterns": clean, "dirs": []}  # Deployed before strays were tracked: remove nothing
            return
        tops = sorted({p.split("/", 1)[0] for p in clean if "/" in p})
        data["strays"] = {"patterns": clean, "dirs": [t for t in tops if not (self.game_dir / t).exists()]}

    def _remove_strays(self, data: dict, result: DeployResult) -> None:
        strays = data.get("strays") or {}
        dirs = set(strays.get("dirs") or [])
        for pattern in strays.get("patterns") or []:
            top = pattern.split("/", 1)[0]
            if top not in dirs:
                continue
            for f in sorted(self.game_dir.glob(pattern)):
                rel = f.relative_to(self.game_dir).as_posix()
                if f.is_file() and not f.is_symlink() and rel.split("/", 1)[0] == top:
                    f.unlink()
                    result.removed.append(rel)
        for top in sorted(dirs):
            d = self.game_dir / top
            if not d.is_dir() or d.is_symlink():
                continue
            for sub in sorted((p for p in d.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
                try:
                    sub.rmdir()
                except OSError:
                    pass
            try:
                d.rmdir()
            except OSError:
                pass  # Something else lives there now: leave it
        data["strays"] = {"patterns": [], "dirs": []}

    def _prune_backup_root(self) -> None:
        if not self.backup_root.is_dir():
            return
        for d in sorted((p for p in self.backup_root.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
            try:
                d.rmdir()
            except OSError:
                pass
        try:
            self.backup_root.rmdir()
        except OSError:
            pass

    # ---- public API ----
    def apply(
        self,
        files: dict[str, Path],
        owner: str,
        exclusive_dirs: Optional[list[str]] = None,
        stray_files: Optional[list[str]] = None,
    ) -> DeployResult:
        """Make the game folder contain exactly `files` (rel path -> source file) on top of the original game.

        Folders in `exclusive_dirs` (game-relative) end up holding only files from `files`. `stray_files` are
        glob patterns of files the loader may write into the game folder by itself (see the module docstring).
        """
        if not self.game_dir.is_dir():
            raise DeployError(f"La carpeta del juego no existe: {self.game_dir}")
        self._check_not_running()
        wanted = {_norm_rel(rel): Path(src) for rel, src in files.items()}
        for rel, src in wanted.items():
            if not src.is_file():
                raise DeployError(f"Falta el archivo del perfil: {src}")

        data = self.load_manifest()
        result = DeployResult()
        self._record_strays(stray_files or [], data)

        # 1. Files we deployed before that the profile no longer has
        for rel in [r for r in data["files"] if r not in wanted]:
            self._undeploy_one(rel, data["files"][rel], data, result)

        data["owner"] = owner
        data["version"] = MANIFEST_VERSION
        self._stash_foreign([_norm_rel(d) for d in (exclusive_dirs or [])], wanted, data, result)

        # 2. Deploy / refresh each wanted file
        for rel, src in sorted(wanted.items()):
            target = self._target(rel)
            new_sha = _sha256(src)
            entry = data["files"].get(rel)
            current = _sha256(target) if target.is_file() else None

            if entry is not None and current is not None and current not in (entry.get("sha256"), new_sha):
                # The game replaced our file since the last deploy: that file is the new original.
                entry = None
                old_backup = self._backup_path(rel)
                if old_backup.exists():
                    old_backup.unlink()

            if entry is None:
                backup_rel = None
                original_sha = None
                if current is not None:
                    backup = self._backup_path(rel)
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, backup)
                    if _sha256(backup) != current:
                        raise DeployError(f"La copia de seguridad de {rel} no coincide con el original.")
                    backup_rel = rel
                    original_sha = current
                    result.backed_up.append(rel)
                entry = {"backup": backup_rel, "original_sha256": original_sha}
                data["files"][rel] = entry

            entry["sha256"] = new_sha
            self._ensure_parent_dirs(rel, data)
            self._save_manifest(data)  # Record before writing so an interrupted run can still restore
            if current != new_sha:
                self._copy_atomic(src, target)
                result.deployed.append(rel)

        # Folders we created that step 1 emptied (a mod's folder after it was disabled or uninstalled)
        self._prune_created_dirs(data)
        self._save_manifest(data)
        return result

    def restore(self) -> DeployResult:
        """Undo every deploy: remove our files, put originals back, delete folders we created."""
        data = self.load_manifest()
        result = DeployResult()
        if not data["files"] and not data.get("created_dirs") and not data.get("stashed"):
            return result
        if not self.game_dir.is_dir():
            return result
        self._check_not_running()
        for rel in list(data["files"]):
            self._undeploy_one(rel, data["files"][rel], data, result)
        self._remove_strays(data, result)
        self._unstash_all(data, result)
        self._prune_created_dirs(data)
        self._save_manifest(data)
        self._prune_backup_root()
        return result
