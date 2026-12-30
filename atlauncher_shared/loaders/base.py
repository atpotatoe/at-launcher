"""What a mod loader decides: where each file of a mod goes inside a profile, and what counts as its runtime."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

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
    # The user may keep a BepInEx of their own in the game folder next to this loader's mods
    works_with_own_bepinex: bool = False
    log_name: str = ""  # The loader's own log, as the Logs tab names it ("" when it keeps none AT Launcher knows)
    # Mods placed for another loader are reinstalled for this one when the game switches to it. Only for loaders
    # whose mods are plain files any layout can hold (lovely's Lua); BepInEx and MelonLoader DLLs are built for one
    # loader, so they stay where they are, marked "won't load".
    adopts_other_layouts: bool = False
    runtime_missing_hint: str = ""  # What to do when the runtime is missing, when the generic advice doesn't fit

    def log_files(self, profile_dir: Path, game_dir: Optional[Path]) -> list[Path]:
        """Where the loader writes its log (the Logs tab shows the newest of these that exists)."""
        return []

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

    # Where the runtime itself comes from, as (source id, package id), so it can be installed
    # automatically before the first mod. None = the user installs it (e.g. BepInExPack via Thunderstore).
    runtime_ref: Optional[tuple[str, str]] = None

    # Windows DLLs the loader injects through; under Wine/Proton they need a native-first override.
    wine_dll_overrides: tuple[str, ...] = ()

    # Online sources whose packages fit this loader's layout; None = any source the game has.
    allowed_sources: Optional[tuple[str, ...]] = None

    def exclusive_dirs(self, game_dir: Path) -> list[str]:
        """Game-relative folders that must hold only the profile's files while deployed."""
        return []

    def check_game_dir(
        self, game_dir: Path, deployed: dict[str, dict], profile_dir: Optional[Path] = None
    ) -> Optional[str]:
        """Reason not to deploy into this game folder (another mod manager modified it, the profile's loader
        is for another game version...), or None.

        `deployed` is the deploy manifest's `files` map (game-relative path -> {"sha256": ...}).
        """
        return None

    def deploy_files(self, profile_dir: Path, game_dir: Path) -> dict[str, Path]:
        """Files to copy into the game folder for a modded launch (game-relative path -> profile file).

        Only used when `deploys_into_game_dir` is True.
        """
        return {}

    def launch_args(self, profile_dir: Path, game_path: Callable[[Path], str]) -> list[str]:
        """Extra game arguments for a modded launch, e.g. where the loader should read the profile from.

        `game_path` turns a folder on this machine into the path the game sees (a Z:\\ path under Proton).
        """
        return []

    def stray_files(self) -> list[str]:
        """Game-relative glob patterns of files the loader writes into the game folder when the game is
        started without `launch_args` (from the Steam library while still deployed). Restoring removes them,
        but only inside folders that did not exist before the first deploy."""
        return []


def safe_folder_name(name: str, fallback: str = "mod") -> str:
    """Folder name usable on Windows and Linux (mod names can contain spaces, which is fine)."""
    cleaned = "".join("_" if c in '<>:"/\\|?*' or ord(c) < 32 else c for c in name).strip(" .")
    return cleaned or fallback


def find_unity_data_dir(game_dir: Path) -> Optional[Path]:
    """`<Game>_Data` folder holding `Managed/` (Windows and Linux builds of Unity games)."""
    candidates = sorted(p for p in game_dir.glob("*_Data") if (p / "Managed").is_dir())
    return candidates[0] if candidates else None


_PE_MACHINES = {0x8664: "x64", 0x014C: "x86", 0xAA64: "arm64"}


def pe_architecture(path: Path) -> Optional[str]:
    """CPU architecture of a Windows .exe/.dll from its PE header ("x64", "x86", "arm64"), or None."""
    try:
        with Path(path).open("rb") as f:
            head = f.read(64)
            if len(head) < 64 or head[:2] != b"MZ":
                return None
            f.seek(int.from_bytes(head[60:64], "little"))
            pe = f.read(6)
    except OSError:
        return None
    if len(pe) < 6 or pe[:4] != b"PE\x00\x00":
        return None
    return _PE_MACHINES.get(int.from_bytes(pe[4:6], "little"))


def find_unity_windows_exe(game_dir: Path, preferred_names: Optional[list[str]] = None) -> Optional[Path]:
    """The Windows build's executable: `<Name>.exe` next to its `<Name>_Data` folder (Unity's layout)."""
    if not Path(game_dir).is_dir():
        return None
    for name in preferred_names or []:
        p = Path(game_dir) / name
        if p.suffix.lower() == ".exe" and p.is_file():
            return p
    for data in sorted(Path(game_dir).glob("*_Data")):
        if not data.is_dir():
            continue
        exe = data.with_name(data.name[: -len("_Data")] + ".exe")
        if exe.is_file():
            return exe
    return None
