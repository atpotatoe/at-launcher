"""Base class and download helper shared by every online mod source."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Callable, Optional

import requests

from ..models import RemotePackage, RemoteVersion, SourceInfo

ProgressCb = Callable[[str], None]

_UNSAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._+-]+")


class SourceUserError(RuntimeError):
    """A problem the user can act on (missing account, unsupported file...); shown as is, not as a crash."""


class ChecksumMismatchError(RuntimeError):
    pass


_MAGIC = (
    (b"PK\x03\x04", "zip"),
    (b"PK\x05\x06", "zip"),  # Empty zip
    (b"7z\xbc\xaf\x27\x1c", "7z"),
    (b"Rar!\x1a\x07", "rar"),
)


def archive_kind(path: Path) -> str:
    """'zip', '7z', 'rar' or 'other', from the file's first bytes (never from its name)."""
    try:
        with Path(path).open("rb") as f:
            head = f.read(8)
    except OSError:
        return "other"
    return next((kind for magic, kind in _MAGIC if head.startswith(magic)), "other")


def safe_file_name(name: str, fallback: str = "download.bin") -> str:
    clean = _UNSAFE_NAME_RE.sub("_", Path(name).name).strip("._")
    return clean or fallback


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download_verified(
    session: requests.Session,
    url: str,
    dest: Path,
    sha256: str = "",
    timeout: float = 120.0,
    headers: Optional[dict[str, str]] = None,
) -> Path:
    """Download `url` to `dest` atomically; reuse an existing file whose checksum already matches.

    Raises ChecksumMismatchError when the published SHA256 does not match the downloaded bytes.
    """
    expected = sha256.strip().lower()
    if dest.is_file() and expected and sha256_of(dest) == expected:
        return dest

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + f".part{os.getpid()}")
    h = hashlib.sha256()
    try:
        with session.get(url, stream=True, timeout=timeout, headers=headers) as resp:
            resp.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in resp.iter_content(chunk_size=256 * 1024):
                    if chunk:
                        f.write(chunk)
                        h.update(chunk)
        if expected and h.hexdigest() != expected:
            raise ChecksumMismatchError(
                f"El archivo descargado no coincide con su SHA256 publicado ({dest.name})."
            )
        tmp.replace(dest)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return dest


class ModSource:
    """An online catalog of mods for a game.

    Subclasses fetch and cache their catalog, and download package files into `downloads_dir`.
    `game_key` is whatever identifies the game inside the source (Thunderstore community slug,
    Nexus domain, ...); sources that serve a single game ignore it.
    """

    info: SourceInfo = SourceInfo(id="", display_name="")

    def __init__(self, session: requests.Session, cache_dir: Path, downloads_dir: Path) -> None:
        self.session = session
        self.cache_dir = cache_dir
        self.downloads_dir = downloads_dir

    @property
    def id(self) -> str:
        return self.info.id

    def list_packages(self, game_key: str = "", force_refresh: bool = False) -> list[RemotePackage]:
        raise NotImplementedError

    def has_local_catalog(self, game_key: str = "") -> bool:
        """True when listing packages needs no network round trip."""
        return True

    def cached_packages(self, game_key: str = "") -> Optional[list[RemotePackage]]:
        """The catalog as last downloaded, without touching the network (None if never downloaded)."""
        return self.list_packages(game_key) if self.has_local_catalog(game_key) else None

    def get_package(self, package_id: str, game_key: str = "") -> Optional[RemotePackage]:
        low = package_id.lower()
        return next((p for p in self.list_packages(game_key) if p.id.lower() == low), None)

    def lookup(self, query: str, game_key: str = "") -> Optional[RemotePackage]:
        """A package the search text names directly (an id or a link), for sources without full search."""
        return None

    def list_extras(self, game_key: str = "") -> dict:
        """Extra fields for the list response (account state, links...)."""
        return {}

    def download(self, pkg: RemotePackage, version: RemoteVersion) -> Path:
        file_name = safe_file_name(
            version.file_name or Path(version.download_url.split("?", 1)[0]).name,
            fallback=f"{pkg.id}-{version.version}.zip",
        )
        dest = self.downloads_dir / self.id / safe_file_name(pkg.id) / safe_file_name(version.version, fallback="0") / file_name
        return download_verified(self.session, version.download_url, dest, sha256=version.sha256)

    def resolve_install_order(
        self,
        pkg: RemotePackage,
        game_key: str = "",
        installed_ids: Optional[set[str]] = None,
        progress_cb: Optional[ProgressCb] = None,
    ) -> list[RemotePackage]:
        """Return dependencies first, then `pkg`; skip ones already installed. Dependencies are package ids."""
        index = {p.id.lower(): p for p in self.list_packages(game_key)}
        done = {i.lower() for i in (installed_ids or set())}
        order: list[RemotePackage] = []
        visiting: set[str] = set()

        def visit(p: RemotePackage) -> None:
            key = p.id.lower()
            if key in visiting or any(o.id.lower() == key for o in order):
                return
            visiting.add(key)
            latest = p.latest
            for dep in (latest.dependencies if latest else []):
                dep_key = dep.lower()
                if dep_key in done:
                    continue
                dep_pkg = index.get(dep_key)
                if dep_pkg is None:
                    if progress_cb:
                        progress_cb(f"Aviso: dependencia no encontrada: {dep}")
                    continue
                visit(dep_pkg)
            order.append(p)

        visit(pkg)
        return order
