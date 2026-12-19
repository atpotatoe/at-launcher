"""Saved game entries (`settings.custom_games`) changes shared by both apps' servers."""

from __future__ import annotations

from typing import Any, Callable, Optional

from .loaders import get_loader, normalize_loader_id


def ensure_custom_entry(custom_games: list[dict[str, Any]], game: Any) -> dict[str, Any]:
    """The saved entry for `game`, created from its current definition (a built-in game has none at first)."""
    for entry in custom_games:
        if isinstance(entry, dict) and entry.get("slug") == game.slug:
            return entry
    entry = {
        "slug": game.slug,
        "name": game.name,
        "thunderstore_slug": game.thunderstore_slug,
        "steam_appid": game.steam_appid,
        "artwork_appid": game.artwork_appid,
        "exe_names": list(game.exe_names),
        "steam_folder_name": game.steam_folder_name,
        "bepinex_pack_name": game.bepinex_pack_name,
        "origin": game.origin,
        "is_custom": bool(game.is_custom),
        "is_local_only": bool(game.is_standalone_local),
    }
    custom_games.append(entry)
    return entry


def set_game_mod_loader(
    custom_games: list[dict[str, Any]],
    game: Any,
    loader_id: str,
    clean_game_folder: Optional[Callable[[], Any]] = None,
) -> None:
    """Switch the game's mod loader (the user's choice wins over the built-in one).

    `clean_game_folder` takes the old loader's files out of the game folder first (Doorstop shims, a deployed
    MelonLoader or Modding API). Raises ValueError for an unknown loader, and lets the RuntimeError of
    `clean_game_folder` through (e.g. the game is running), in which case nothing is saved.
    """
    new_id = normalize_loader_id(loader_id)
    if not new_id:
        raise ValueError(f"Cargador de mods desconocido o carpeta no válida: {loader_id}")
    if new_id != get_loader(game.mod_loader).id and clean_game_folder is not None:
        clean_game_folder()
    entry = ensure_custom_entry(custom_games, game)
    entry["mod_loader"] = new_id
    entry["mod_loader_custom"] = True


def set_game_nexus_domain(custom_games: list[dict[str, Any]], game: Any, domain: str) -> str:
    """Save the game's Nexus Mods domain (the part after nexusmods.com/, e.g. "ultrakill"); a full nexusmods.com
    link is accepted too. Empty unlinks the game, built-in ones included. Raises ValueError for anything else.
    Returns the saved domain."""
    import re

    text = (domain or "").strip()
    m = re.search(r"nexusmods\.com/(?:games/)?([^/?#\s]+)", text, re.IGNORECASE)
    value = (m.group(1) if m else text).strip().lower()
    if value in ("games", "mods", "users"):
        value = ""
    if value and not re.fullmatch(r"[a-z0-9_-]{1,64}", value):
        raise ValueError("Dominio de Nexus Mods no válido (ej.: ultrakill, para nexusmods.com/ultrakill).")
    entry = ensure_custom_entry(custom_games, game)
    entry["nexus_domain"] = value
    entry["nexus_domain_custom"] = True  # Kept even when empty: the built-in domain doesn't come back
    return value
