"""Files dropped on the launcher window: where they come from, before anything installs them.

A drop reaches the server in one of two ways:
- as a path, when the page can see it (WebKitGTK gives `text/uri-list` for files dropped from a file manager):
  nothing is copied;
- as an upload otherwise (WebView2, browsers): the raw bytes are streamed to `POST /api/upload` and written
  to disk in chunks, so a 2 GB game never sits in memory or goes through base64.

Every route that takes a dropped file accepts either `{"path": ...}` or `{"upload_id": ...}`.
"""

from __future__ import annotations

import re
import secrets
import shutil
from pathlib import Path
from typing import BinaryIO, Mapping, Optional
from urllib.parse import unquote

from .sources.base import SourceUserError

MAX_UPLOAD_BYTES = 16 * 1024**3
_CHUNK = 1024 * 1024
_ID = re.compile(r"^[0-9a-f]{32}$")


class DropError(SourceUserError):
    """A dropped file that can't be used, with a message for the user."""


def safe_file_name(raw: str) -> str:
    """The last path part of an uploaded name, without characters that are unsafe in file names."""
    name = unquote(str(raw or "")).replace("\\", "/").rsplit("/", 1)[-1].strip()
    name = re.sub(r'[\x00-\x1f<>:"|?*]', "_", name).strip(" .")
    return name[:180] or "archivo"


class UploadStore:
    """Streamed uploads, each in its own folder under `root` and named by a random id."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def clear(self) -> None:
        """Removes every upload, e.g. leftovers from a previous run."""
        shutil.rmtree(self.root, ignore_errors=True)

    def receive(self, stream: BinaryIO, length: int, file_name: str) -> str:
        if length <= 0:
            raise DropError("El archivo está vacío.")
        if length > MAX_UPLOAD_BYTES:
            raise DropError("El archivo es demasiado grande (máximo 16 GB).")
        upload_id = secrets.token_hex(16)
        folder = self.root / upload_id
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / safe_file_name(file_name)
        remaining = length
        try:
            with target.open("wb") as out:
                while remaining > 0:
                    chunk = stream.read(min(_CHUNK, remaining))
                    if not chunk:
                        raise DropError("La subida se cortó antes de terminar.")
                    out.write(chunk)
                    remaining -= len(chunk)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return upload_id

    def path(self, upload_id: str) -> Optional[Path]:
        if not _ID.match(str(upload_id or "")):
            return None
        folder = self.root / upload_id
        files = [p for p in folder.iterdir() if p.is_file()] if folder.is_dir() else []
        return files[0] if len(files) == 1 else None

    def discard(self, upload_id: str) -> None:
        if _ID.match(str(upload_id or "")):
            shutil.rmtree(self.root / upload_id, ignore_errors=True)


def handle_upload(headers: Mapping[str, str], stream: BinaryIO, store: UploadStore) -> tuple[int, dict]:
    """`POST /api/upload`: the body is the file itself; its name comes in the `X-AT-File-Name` header (URI-encoded)."""
    try:
        length = int(headers.get("Content-Length") or 0)
    except ValueError:
        length = 0
    try:
        upload_id = store.receive(stream, length, headers.get("X-AT-File-Name") or "")
    except DropError as exc:
        return 400, {"error": str(exc)}
    path = store.path(upload_id)
    return 200, {"ok": True, "upload_id": upload_id, "name": path.name if path else ""}


def resolve_dropped_file(body: Mapping[str, object], store: UploadStore) -> Path:
    """The file a request points at: an upload id, or a path dropped from the file manager."""
    upload_id = str(body.get("upload_id") or "").strip()
    if upload_id:
        found = store.path(upload_id)
        if not found:
            raise DropError("La subida ya no existe; vuelve a soltar el archivo.")
        return found
    raw = str(body.get("path") or "").strip()
    if not raw:
        raise DropError("No se recibió ningún archivo.")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise DropError("La ruta del archivo debe ser absoluta.")
    if not path.is_file():
        raise DropError(f"No se encuentra el archivo: {path.name}")
    return path


MOD_FILE_SUFFIXES = (".dll",)
EXECUTABLE_SUFFIXES = (".exe", ".x86_64", ".x86", ".appimage", ".sh")


def inspect_dropped(path: Path) -> dict:
    """What the page should do with a dropped file: `{"kind": "mod" | "loader" | "game" | "executable", ...}`.

    Only the archive's index is read (never its contents), so this is quick even for a big game."""
    from .archives import ARCHIVE_SUFFIXES, archive_kind, archive_names
    from .drop_detect import classify_archive, clean_game_name

    name = path.name
    low = name.lower()
    if low.endswith(MOD_FILE_SUFFIXES):
        return {"kind": "mod", "file_name": name}
    if low.endswith(EXECUTABLE_SUFFIXES):
        return {"kind": "executable", "file_name": name, "game_name": clean_game_name(name)}
    if low.endswith(ARCHIVE_SUFFIXES) or archive_kind(path) in ("zip", "7z", "rar"):
        info = classify_archive(archive_names(path), name).to_dict()
        info["file_name"] = name
        return info
    raise DropError(f"No se puede usar {name}: suelta un .zip, .7z, .rar o .dll para mods, o un juego.")
