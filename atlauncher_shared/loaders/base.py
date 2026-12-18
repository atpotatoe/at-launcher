"""What a mod loader decides: where each file of a mod goes inside a profile, and what counts as its runtime."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

METADATA_FILES = {"manifest.json", "icon.png", "readme.md", "changelog.md", "license", "license.txt"}


def is_safe_relpath(parts: tuple[str, ...]) -> bool:
    """Reject empty, `.`/`..` and drive-qualified (`C:`) components so archives cannot escape the profile."""
    if not parts:
        return False
    for p in parts:
        if p in ("", ".", "..") or ":" in p:
            return False
    return True


def split_archive_path(rel_posix: str) -> Optional[tuple[str, ...]]:
    norm = rel_posix.replace("\\", "/").lstrip("/")
    if not norm or norm.endswith("/"):
        return None
    parts = tuple(p for p in norm.split("/") if p)
    return parts if is_safe_relpath(parts) else None


class ModLoader:
    """Base class. Paths returned are relative to the profile directory."""

    id: str = ""
    display_name: str = ""
    runtime_display_name: str = ""  # Shown in "install X first" hints
    deploys_into_game_dir: bool = False  # True for loaders whose files must be copied into the game folder

    def detect_runtime_archive(self, mod_id: str, namelist: list[str]) -> tuple[bool, str]:
        """Return (is this archive the loader runtime itself, top-level prefix to strip)."""
        return False, ""

    def map_archive_member(
        self, rel_posix: str, mod_id: str, is_runtime: bool, runtime_prefix: str
    ) -> Optional[Path]:
        raise NotImplementedError

    def map_local_file(self, mod_id: str, file_name: str) -> Optional[Path]:
        """Destination for a single loose file (e.g. a `.dll`) imported by the user."""
        raise NotImplementedError

    def is_config_path(self, rel_posix: str) -> bool:
        """Config files are kept when a mod is updated or uninstalled with keep_configs."""
        return False

    def mod_owned_dirs(self, mod_id: str) -> list[Path]:
        """Folders that belong only to this mod and are removed wholesale on uninstall."""
        return []

    def protected_dirs(self) -> list[Path]:
        """Folders that are never removed when pruning empty directories after an uninstall."""
        return [Path(".")]

    def runtime_entry(self, profile_dir: Path) -> Optional[Path]:
        """Path of the file that proves the runtime is installed in the profile, if it is."""
        return None

    def is_runtime_ready(self, profile_dir: Path) -> bool:
        return self.runtime_entry(profile_dir) is not None
