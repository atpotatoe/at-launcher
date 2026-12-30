"""Registry of mod loaders. Unknown ids fall back to BepInEx, which is what every game used before loaders existed.

Besides the fixed ids, `folder:<path>` is a "mod folder" loader for any folder inside the game (`folder:Mods`)."""

from __future__ import annotations

from .base import ModLoader
from .bepinex import BepInExLoader
from .folder import FOLDER_PREFIX, SRML_ID, ModFolderLoader, SRMLLoader, normalize_target
from .hk_api import HK_API_PACKAGE_ID, HKModdingApiLoader
from .lovely import LOVELY_PACKAGE_ID, LovelyLoader
from .melonloader import ML_PACKAGE_ID, MelonLoaderLoader

_LOADERS: dict[str, ModLoader] = {
    "bepinex": BepInExLoader("bepinex"),
    "bepinex_il2cpp": BepInExLoader("bepinex_il2cpp"),
    "hk_api": HKModdingApiLoader(),
    "lovely": LovelyLoader(),  # Balatro
    "melonloader": MelonLoaderLoader(),
    SRML_ID: SRMLLoader(),
}
_FOLDER_LOADERS: dict[str, ModFolderLoader] = {}

DEFAULT_LOADER_ID = "bepinex"


def register_loader(loader: ModLoader) -> None:
    _LOADERS[loader.id] = loader


def normalize_loader_id(loader_id: str | None) -> str:
    """The id as stored: fixed ids in lower case, `folder:<path>` with the path tidied but its case kept (Linux
    folders are case-sensitive). "" when it names no loader."""
    text = (loader_id or "").strip()
    if text[: len(FOLDER_PREFIX)].lower() == FOLDER_PREFIX:
        target = normalize_target(text[len(FOLDER_PREFIX) :])
        return FOLDER_PREFIX + target if target else ""
    low = text.lower()
    return low if low in _LOADERS else ""


def get_loader(loader_id: str | None) -> ModLoader:
    lid = normalize_loader_id(loader_id)
    if lid.startswith(FOLDER_PREFIX):
        loader = _FOLDER_LOADERS.get(lid)
        if loader is None:
            loader = _FOLDER_LOADERS[lid] = ModFolderLoader(lid[len(FOLDER_PREFIX) :])
        return loader
    return _LOADERS.get(lid) or _LOADERS[DEFAULT_LOADER_ID]


def available_loaders() -> list[ModLoader]:
    return list(_LOADERS.values())


# Loaders that work for any Unity game, offered in the "Mod loader" pickers. Game-specific ones (the Hollow
# Knight Modding API, lovely for Balatro) are only offered to their own game.
GENERAL_LOADER_IDS = ("bepinex", "bepinex_il2cpp", "melonloader")

# The pickers' "Mod folder" entry: the folder itself comes from a text field, and the saved id is folder:<path>.
FOLDER_CHOICE_ID = "folder"
FOLDER_CHOICE_NAME = "Carpeta de mods (sin cargador)"


def loader_choices(*also: str) -> list[dict[str, str]]:
    """[{"id", "name"}] for a loader picker: the general loaders, the given ids (a game's own loader), and last
    the "Mod folder" entry."""
    ids = list(GENERAL_LOADER_IDS)
    for i in also:
        if i and i in _LOADERS and i not in ids:
            ids.append(i)
    return [{"id": i, "name": _LOADERS[i].display_name} for i in ids] + [
        {"id": FOLDER_CHOICE_ID, "name": FOLDER_CHOICE_NAME}
    ]


def is_known_loader(loader_id: str) -> bool:
    return bool(normalize_loader_id(loader_id))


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



def loader_for_package(full_name: str, is_runtime: bool = False) -> str:
    """The loader an installed package *is* (lovely, a BepInExPack, MelonLoader, the Modding API), so the mods list can
    offer "Use as loader" on it; "" for ordinary mods."""
    low = (full_name or "").strip().lower()
    name = low.split("-", 1)[-1]
    if low == LOVELY_PACKAGE_ID.lower() or name == "lovely":
        return "lovely"
    if low == ML_PACKAGE_ID.lower():
        return "melonloader"
    if low == HK_API_PACKAGE_ID.lower():
        return "hk_api"
    if name.startswith("bepinexpack") or (is_runtime and "bepinex" in low):
        return "bepinex_il2cpp" if "il2cpp" in name else "bepinex"
    return ""

__all__ = [
    "ModLoader",
    "get_loader",
    "normalize_loader_id",
    "register_loader",
    "available_loaders",
    "loader_choices",
    "is_known_loader",
    "other_loader_name",
    "loader_for_package",
    "DEFAULT_LOADER_ID",
    "GENERAL_LOADER_IDS",
    "FOLDER_CHOICE_ID",
    "FOLDER_PREFIX",
]
