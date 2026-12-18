"""Saved game entries (`settings.custom_games`) changes shared by both apps' servers."""

from __future__ import annotations

from typing import Any, Callable, Optional

from .loaders import get_loader, is_known_loader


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
    new_id = (loader_id or "").strip().lower()
    if not is_known_loader(new_id):
        raise ValueError(f"Cargador de mods desconocido: {loader_id}")
    if new_id != get_loader(game.mod_loader).id and clean_game_folder is not None:
        clean_game_folder()
    entry = ensure_custom_entry(custom_games, game)
    entry["mod_loader"] = new_id
    entry["mod_loader_custom"] = True
