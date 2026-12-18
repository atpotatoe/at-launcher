"""Registry of mod loaders. Unknown ids fall back to BepInEx, which is what every game used before loaders existed."""

from __future__ import annotations

from .base import ModLoader
from .bepinex import BepInExLoader
from .hk_api import HKModdingApiLoader

_LOADERS: dict[str, ModLoader] = {
    "bepinex": BepInExLoader("bepinex"),
    "bepinex_il2cpp": BepInExLoader("bepinex_il2cpp"),
    "hk_api": HKModdingApiLoader(),
}

DEFAULT_LOADER_ID = "bepinex"


def register_loader(loader: ModLoader) -> None:
    _LOADERS[loader.id] = loader


def get_loader(loader_id: str | None) -> ModLoader:
    return _LOADERS.get((loader_id or "").strip().lower()) or _LOADERS[DEFAULT_LOADER_ID]


def available_loaders() -> list[ModLoader]:
    return list(_LOADERS.values())


__all__ = ["ModLoader", "get_loader", "register_loader", "available_loaders", "DEFAULT_LOADER_ID"]
