"""Programs are not mods. A package made only of programs (a mod manager's .msi, a loader's setup .exe) is
refused, and operating-system installers inside a mod are left out: no game or mod loader reads them."""

from __future__ import annotations

from pathlib import PurePosixPath

from .loaders.base import METADATA_FILES

# Operating-system install packages
INSTALLER_SUFFIXES = frozenset(
    {".msi", ".msix", ".msixbundle", ".appx", ".appxbundle", ".dmg", ".deb", ".rpm", ".appimage"}
)
# A mod may carry a helper .exe next to its files; one made only of programs is something to run, not a mod
PROGRAM_SUFFIXES = INSTALLER_SUFFIXES | {".exe"}
# A package's extras, besides METADATA_FILES: they say nothing about what the package is
_EXTRA_SUFFIXES = frozenset({".md", ".txt", ".pdf", ".html", ".url", ".png", ".jpg", ".jpeg", ".gif", ".webp"})


class NotAModError(ValueError):
    """The download is a program to run, not a mod to install."""


def _path(name: str) -> PurePosixPath:
    return PurePosixPath(name.replace("\\", "/"))


def is_installer_file(name: str) -> bool:
    return _path(name).suffix.lower() in INSTALLER_SUFFIXES


def check_is_mod(mod_name: str, file_names: list[str]) -> None:
    """Raise NotAModError when every file that matters in the package is a program."""
    payload = [
        p for p in (_path(n) for n in file_names if n and not n.endswith(("/", "\\")))
        if p.name.lower() not in METADATA_FILES and p.suffix.lower() not in _EXTRA_SUFFIXES
    ]
    if not payload or any(p.suffix.lower() not in PROGRAM_SUFFIXES for p in payload):
        return
    programs = sorted({p.name for p in payload})
    shown = ", ".join(programs[:3]) + ("…" if len(programs) > 3 else "")
    raise NotAModError(
        f"{mod_name} no es un mod: es un programa para instalar ({shown}). AT Launcher no lo copia al perfil "
        "porque el juego no lo usaría. Si lo necesitas, descárgalo de su página y ejecútalo tú."
    )
