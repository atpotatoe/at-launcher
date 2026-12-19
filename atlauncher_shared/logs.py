"""The Logs tab's files: the game's mod loader log, BepInEx's preloader log, and AT Launcher's log of the game process."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

MAX_LINES = 800


def log_candidates(
    loader: Any, source: str, profile_dir: Path, game_dir: Optional[Path], process_log: Path
) -> list[Path]:
    """Files the Logs tab may show for `source` ('logoutput': the loader's own log; 'preloader'; 'proton')."""
    if source == "proton":
        return [Path(process_log)]
    if source == "preloader":
        if not str(getattr(loader, "id", "")).startswith("bepinex"):
            return []
        return [Path(profile_dir) / "BepInEx" / "Preloader.log"] + (
            [Path(game_dir) / "BepInEx" / "Preloader.log"] if game_dir else []
        )
    return loader.log_files(profile_dir, game_dir)


def read_log(candidates: list[Path], game_name: str, loader_name: str) -> dict[str, Any]:
    """The newest existing candidate's last lines, or a note on why there is nothing to show."""
    existing = [c for c in candidates if c.is_file()]
    if existing:
        chosen = max(existing, key=lambda c: c.stat().st_mtime)
        try:
            content = "\n".join(chosen.read_text(encoding="utf-8", errors="replace").splitlines()[-MAX_LINES:])
        except OSError as exc:
            content = f"Error leyendo registro: {exc}"
        return {"path": str(chosen), "exists": True, "content": content}
    if candidates:
        return {
            "path": str(candidates[0]),
            "exists": False,
            "content": (
                f"Aún no existe el archivo de registro:\n{candidates[0]}\n\n"
                f"Inicia {game_name} con Mods para que se genere."
            ),
        }
    return {
        "path": "",
        "exists": False,
        "content": f"{loader_name} no tiene este registro. Elige la salida del juego en el menú de registros.",
    }
