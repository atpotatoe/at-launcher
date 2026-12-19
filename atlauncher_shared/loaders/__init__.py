"""Registry of mod loaders. Unknown ids fall back to BepInEx, which is what every game used before loaders existed."""

from __future__ import annotations

from .base import ModLoader
from .bepinex import BepInExLoader
from .hk_api import HKModdingApiLoader
from .melonloader import MelonLoaderLoader

_LOADERS: dict[str, ModLoader] = {
    "bepinex": BepInExLoader("bepinex"),
    "bepinex_il2cpp": BepInExLoader("bepinex_il2cpp"),
    "hk_api": HKModdingApiLoader(),
    "melonloader": MelonLoaderLoader(),
}

DEFAULT_LOADER_ID = "bepinex"


def register_loader(loader: ModLoader) -> None:
    _LOADERS[loader.id] = loader


def get_loader(loader_id: str | None) -> ModLoader:
    return _LOADERS.get((loader_id or "").strip().lower()) or _LOADERS[DEFAULT_LOADER_ID]


def available_loaders() -> list[ModLoader]:
    return list(_LOADERS.values())


# Loaders that work for any Unity game, offered in the "Mod loader" pickers. Game-specific ones (the Hollow
# Knight Modding API) are only offered to their own game.
GENERAL_LOADER_IDS = ("bepinex", "bepinex_il2cpp", "melonloader")


def loader_choices(*also: str) -> list[dict[str, str]]:
    """[{"id", "name"}] for a loader picker: the general loaders plus the given ids (a game's own loader)."""
    ids = list(GENERAL_LOADER_IDS) + [i for i in also if i and i in _LOADERS and i not in GENERAL_LOADER_IDS]
    return [{"id": i, "name": _LOADERS[i].display_name} for i in ids]


def is_known_loader(loader_id: str) -> bool:
    return (loader_id or "").strip().lower() in _LOADERS


def _file_layout(loader_id: str | None) -> str:
    """Loaders that place a mod's files the same way share a layout (both BepInEx builds do)."""
    lid = get_loader(loader_id).id
    return "bepinex" if lid.startswith("bepinex") else lid


def other_loader_name(mod_loader: str | None, game_loader: str | None) -> str:
    """Name of the loader a mod was installed for, when the game now uses a loader that won't load it (e.g. a
    BepInEx mod after the game moved to MelonLoader); "" when it fits. An empty `mod_loader` means BepInEx."""
    if _file_layout(mod_loader) == _file_layout(game_loader):
        return ""
    return get_loader(mod_loader).display_name


__all__ = [
    "ModLoader",
    "get_loader",
    "register_loader",
    "available_loaders",
    "loader_choices",
    "is_known_loader",
    "other_loader_name",
    "DEFAULT_LOADER_ID",
    "GENERAL_LOADER_IDS",
]
