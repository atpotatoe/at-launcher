"""Source-neutral API routes shared by both apps' HTTP servers.

`/api/mods/online*` is the new contract for every mod source. Thunderstore requests are served by the
existing `/api/thunderstore/*` handlers, so this maps one onto the other.
"""

from __future__ import annotations

ONLINE_LIST = "/api/mods/online"
ONLINE_DETAIL = "/api/mods/online/detail"
ONLINE_INSTALL = "/api/mods/online/install"

_THUNDERSTORE_ALIASES = {
    ONLINE_LIST: "/api/thunderstore/packages",
    ONLINE_DETAIL: "/api/thunderstore/package-detail",
    ONLINE_INSTALL: "/api/thunderstore/install",
}

SOURCE_DISPLAY_NAMES = {
    "thunderstore": "Thunderstore",
    "hk_modlinks": "Hollow Knight Mods",
    "melonloader": "MelonLoader",
    "nexus": "Nexus Mods",
    "local": "Local",
}


def thunderstore_route_alias(path: str, source: str) -> str:
    """Route `/api/mods/online*` to the Thunderstore handlers when the source is Thunderstore (or not given)."""
    if (source or "thunderstore").strip().lower() != "thunderstore":
        return path
    return _THUNDERSTORE_ALIASES.get(path, path)


def describe_sources(source_ids: list[str]) -> list[dict[str, str]]:
    return [{"id": s, "name": SOURCE_DISPLAY_NAMES.get(s, s)} for s in source_ids]
