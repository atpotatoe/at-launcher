"""AT Launcher — Windows Mod Manager & Game Launcher."""

__version__ = "0.1.2-alpha"


def _ensure_shared_package_importable() -> None:
    """In a source checkout `atlauncher_shared/` lives at the repo root, one level above `windows/`.

    Release builds copy it next to `atlauncher_win/` (zip) or bundle it (PyInstaller), where it is
    already importable; only the source checkout needs the repo root on `sys.path`.
    """
    import importlib.util
    import sys
    from pathlib import Path

    if importlib.util.find_spec("atlauncher_shared") is not None:
        return
    repo_root = Path(__file__).resolve().parents[2]
    if (repo_root / "atlauncher_shared" / "__init__.py").is_file():
        sys.path.append(str(repo_root))


_ensure_shared_package_importable()
