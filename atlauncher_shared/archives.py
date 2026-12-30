"""Open `.7z` and `.rar` mods by turning them into a temporary `.zip`, so every installer keeps using its zip code.

Backends, tried in order:
- `.7z`: py7zr (pure Python, on every platform), then libarchive;
- `.rar`: libarchive (through `libarchive-c`; libarchive is on almost every Linux system), then a command-line
  tool: `bsdtar` (Windows' own `tar.exe` is bsdtar), `unrar`, `unar` or `7z`.

Every member is checked like a zip member is: no `..`, no absolute or drive paths, no links or devices. Archives
that unpack to more than MAX_FILES files or MAX_TOTAL_BYTES bytes are refused.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Callable, Iterator, Optional

from .loaders.base import split_archive_path
from .sources.base import SourceUserError, archive_kind

MAX_FILES = 20_000
MAX_TOTAL_BYTES = 16 * 1024**3
ARCHIVE_SUFFIXES = (".zip", ".7z", ".rar")
_TOOL_TIMEOUT_S = 600


class ArchiveError(SourceUserError):
    """An archive that can't be opened, with a message the user can act on."""


class _NoBackend(Exception):
    """This backend isn't available here (library or program missing): try the next one."""


class _Limits:
    def __init__(self, name: str) -> None:
        self.name = name
        self.files = 0
        self.total = 0

    def add_file(self) -> None:
        self.files += 1
        if self.files > MAX_FILES:
            raise ArchiveError(f"{self.name} tiene más de {MAX_FILES} archivos: AT Launcher no lo abre.")

    def add_bytes(self, n: int) -> None:
        self.total += n
        if self.total > MAX_TOTAL_BYTES:
            raise ArchiveError(f"{self.name} ocupa más de {MAX_TOTAL_BYTES // 1024**3} GB descomprimido: AT Launcher no lo abre.")


def _member_name(raw: str) -> Optional[str]:
    """The safe posix path of an archive member, or None to skip it."""
    parts = split_archive_path(str(raw or ""))
    return "/".join(parts) if parts else None


def _password_message(name: str) -> str:
    return f"{name} está protegido con contraseña. Extráelo tú mismo e importa los archivos con \"+ Mod local\"."


# ---- backends: each writes the archive's files into an open ZipFile ----

def _with_py7zr(src: Path, zout: zipfile.ZipFile, work: Path, limits: _Limits) -> None:
    try:
        import py7zr  # type: ignore[import-not-found]
        from py7zr import exceptions as p7e  # type: ignore[import-not-found]
    except ImportError:
        raise _NoBackend("py7zr") from None
    try:
        with py7zr.SevenZipFile(src, mode="r") as szf:
            if szf.needs_password():
                raise ArchiveError(_password_message(limits.name))
            wanted: list[str] = []
            for info in szf.list():
                if info.is_directory or getattr(info, "is_symlink", False):
                    continue
                if _member_name(info.filename) is None:
                    continue
                limits.add_file()
                limits.add_bytes(int(info.uncompressed or 0))
                wanted.append(info.filename)
            out = work / "x"
            out.mkdir()
            if wanted:
                szf.extract(path=out, targets=wanted)
    except ArchiveError:
        raise
    except p7e.PasswordRequired:
        raise ArchiveError(_password_message(limits.name)) from None
    except p7e.UnsupportedCompressionMethodError:
        raise _NoBackend("py7zr: method") from None  # libarchive or 7-Zip may still read it
    except (p7e.Bad7zFile, p7e.ArchiveError, p7e.CrcError, p7e.DecompressionError,
            EOFError, OSError, ValueError) as exc:
        raise ArchiveError(f"No se pudo abrir {limits.name}: {exc}") from None
    _zip_folder(out, zout, _Limits(limits.name))


def _with_libarchive(src: Path, zout: zipfile.ZipFile, work: Path, limits: _Limits) -> None:
    try:
        import libarchive  # type: ignore[import-not-found]
    except (ImportError, OSError):  # OSError: the package is there but libarchive itself isn't
        raise _NoBackend("libarchive") from None
    try:
        with libarchive.file_reader(str(src)) as archive:
            for entry in archive:
                if entry.isdir or entry.issym or entry.islnk or entry.isdev or entry.isfifo or entry.issock:
                    continue
                name = _member_name(entry.pathname)
                if name is None:
                    continue
                limits.add_file()
                with zout.open(name, "w", force_zip64=True) as dst:
                    for block in entry.get_blocks():
                        limits.add_bytes(len(block))
                        dst.write(block)
    except ArchiveError:
        raise
    except libarchive.ArchiveError as exc:
        text = str(exc)
        if "assphrase" in text or "ncrypt" in text:
            raise ArchiveError(_password_message(limits.name)) from None
        raise ArchiveError(f"No se pudo abrir {limits.name}: {text}") from None


def _cli_tools(kind: str) -> list[tuple[str, Callable[[str, Path, Path], list[str]]]]:
    """(program, argv builder) for programs that can unpack `kind`, in preference order."""
    tools: list[tuple[str, Callable[[str, Path, Path], list[str]]]] = [
        ("bsdtar", lambda exe, a, d: [exe, "-x", "-f", str(a), "-C", str(d)]),
    ]
    if sys.platform == "win32":  # Windows 10+ ships bsdtar as tar.exe; elsewhere `tar` is usually GNU tar
        tools.append(("tar", lambda exe, a, d: [exe, "-x", "-f", str(a), "-C", str(d)]))
    if kind == "rar":
        tools += [
            ("unrar", lambda exe, a, d: [exe, "x", "-p-", "-o+", "-y", "-idq", str(a), str(d) + os.sep]),
            ("unar", lambda exe, a, d: [exe, "-q", "-f", "-D", "-p", "", "-o", str(d), str(a)]),
        ]
    tools += [(name, lambda exe, a, d: [exe, "x", "-y", "-p", f"-o{d}", str(a)]) for name in ("7z", "7zz", "7za")]
    return tools


def _with_cli(src: Path, kind: str, zout: zipfile.ZipFile, work: Path, limits: _Limits) -> None:
    last_error = ""
    for program, argv in _cli_tools(kind):
        exe = shutil.which(program)
        if not exe:
            continue
        out = work / f"x-{program}"
        out.mkdir()
        try:
            res = subprocess.run(
                argv(exe, src.resolve(), out.resolve()), stdin=subprocess.DEVNULL, capture_output=True,
                timeout=_TOOL_TIMEOUT_S,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            last_error = f"{program}: {exc}"
            shutil.rmtree(out, ignore_errors=True)
            continue
        if res.returncode != 0:
            text = (res.stderr or res.stdout or b"").decode("utf-8", "replace").strip()
            if "assword" in text or "ncrypt" in text or "assphrase" in text:
                raise ArchiveError(_password_message(limits.name))
            last_error = f"{program}: {text.splitlines()[-1] if text else res.returncode}"
            shutil.rmtree(out, ignore_errors=True)
            continue
        _zip_folder(out, zout, limits)
        return
    if last_error:
        raise ArchiveError(f"No se pudo abrir {limits.name} ({last_error}).")
    raise _NoBackend("cli")


def _zip_folder(folder: Path, zout: zipfile.ZipFile, limits: _Limits) -> None:
    """Add the regular files under `folder` (never links) to the zip, with safe relative names."""
    root = folder.resolve()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if not (Path(dirpath) / d).is_symlink()]
        for fn in filenames:
            p = Path(dirpath) / fn
            if p.is_symlink() or not p.is_file():
                continue
            try:
                rel = p.resolve().relative_to(root).as_posix()
            except ValueError:
                continue
            name = _member_name(rel)
            if name is None:
                continue
            limits.add_file()
            limits.add_bytes(p.stat().st_size)
            zout.write(p, name)


# ---- public API ----

def missing_backend_message(kind: str) -> str:
    if kind == "7z":
        return "Para abrir archivos .7z, AT Launcher necesita py7zr (pip install py7zr o el paquete python3-py7zr)."
    if sys.platform == "win32":
        return "Para abrir archivos .rar hace falta tar.exe de Windows 10/11, 7-Zip o UnRAR."
    return "Para abrir archivos .rar instala libarchive (python3-libarchive-c), bsdtar, unrar o unar."


@contextlib.contextmanager
def zip_view(path: Path, work_dir: Path) -> Iterator[Path]:
    """Yield a `.zip` with the archive's files: the file itself when it's already a zip, else a temporary one
    (removed on exit) built in a new folder under `work_dir`. Raises ArchiveError when it can't be opened."""
    path = Path(path)
    kind = archive_kind(path)
    if kind == "zip":
        yield path
        return
    if kind not in ("7z", "rar"):
        raise ArchiveError(f"{path.name} no es un .zip, .7z ni .rar.")
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="atl-archive-", dir=work_dir))
    try:
        out = work / "archive.zip"
        backends: list[Callable[[zipfile.ZipFile, _Limits], None]] = []
        if kind == "7z":
            backends.append(lambda z, lim: _with_py7zr(path, z, work, lim))
        backends.append(lambda z, lim: _with_libarchive(path, z, work, lim))
        backends.append(lambda z, lim: _with_cli(path, kind, z, work, lim))
        for backend in backends:
            try:
                with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED, allowZip64=True) as zout:
                    backend(zout, _Limits(path.name))
            except _NoBackend:
                out.unlink(missing_ok=True)
                continue
            break
        else:
            raise ArchiveError(missing_backend_message(kind))
        yield out
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _names_from_cli(path: Path, kind: str) -> Optional[list[str]]:
    """Member names from a command-line tool's listing, or None when no tool is here."""
    listers: list[tuple[str, list[str], Callable[[str], list[str]]]] = [
        ("bsdtar", ["-t", "-f"], lambda out: out.splitlines()),
    ]
    if sys.platform == "win32":
        listers.append(("tar", ["-t", "-f"], lambda out: out.splitlines()))
    if kind == "rar":
        listers.append(("unrar", ["lb", "-p-"], lambda out: out.splitlines()))
    slt = lambda out: [ln[7:] for ln in out.splitlines() if ln.startswith("Path = ")][1:]  # noqa: E731 - first is the archive
    listers += [(name, ["l", "-slt", "-p"], slt) for name in ("7z", "7zz", "7za")]
    for program, args, parse in listers:
        exe = shutil.which(program)
        if not exe:
            continue
        try:
            res = subprocess.run([exe, *args, str(path.resolve())], stdin=subprocess.DEVNULL, capture_output=True,
                                 timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if res.returncode == 0:
            return [n.strip() for n in parse(res.stdout.decode("utf-8", "replace")) if n.strip()]
    return None


def archive_names(path: Path) -> list[str]:
    """The member paths of a .zip, .7z or .rar, read from its index without unpacking anything (folders left out).
    Raises ArchiveError when it can't be read."""
    path = Path(path)
    kind = archive_kind(path)
    if kind == "zip":
        try:
            with zipfile.ZipFile(path) as zf:
                return [i.filename for i in zf.infolist() if not i.is_dir()]
        except (zipfile.BadZipFile, OSError) as exc:
            raise ArchiveError(f"No se pudo abrir {path.name}: {exc}") from None
    if kind not in ("7z", "rar"):
        raise ArchiveError(f"{path.name} no es un .zip, .7z ni .rar.")
    if kind == "7z":
        try:
            import py7zr  # type: ignore[import-not-found]

            with py7zr.SevenZipFile(path, mode="r") as szf:
                return [f.filename for f in szf.list() if not f.is_directory]
        except ImportError:
            pass
        except Exception:  # noqa: BLE001 - try the other readers
            pass
    try:
        import libarchive  # type: ignore[import-not-found]

        with libarchive.file_reader(str(path)) as archive:
            return [e.pathname for e in archive if e.isfile]
    except (ImportError, OSError):
        pass
    except Exception as exc:  # noqa: BLE001 - libarchive.ArchiveError
        if "assphrase" in str(exc) or "ncrypt" in str(exc):
            raise ArchiveError(_password_message(path.name)) from None
    names = _names_from_cli(path, kind)
    if names is None:
        raise ArchiveError(missing_backend_message(kind))
    return [n for n in names if not n.endswith(("/", "\\"))]


def backends_available() -> dict[str, bool]:
    """Which archive types this install can open (for the UI and diagnostics)."""
    def has(mod: str) -> bool:
        try:
            __import__(mod)
            return True
        except (ImportError, OSError):
            return False

    cli_rar = any(shutil.which(p) for p, _ in _cli_tools("rar"))
    cli_7z = any(shutil.which(p) for p, _ in _cli_tools("7z"))
    lib = has("libarchive")
    return {"zip": True, "7z": has("py7zr") or lib or cli_7z, "rar": lib or cli_rar}
