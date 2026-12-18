"""Online mod sources. Thunderstore stays in each app (its client predates this package)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import requests

from .base import ModSource
from .hk_modlinks import HKModLinksSource
from .melonloader import MelonLoaderSource
from .nexus import NexusSource


def build_default_sources(
    session: requests.Session,
    cache_root: Path,
    downloads_root: Path,
    nexus_keys: Optional[Any] = None,
    app_version: str = "0",
) -> dict[str, ModSource]:
    """Every non-Thunderstore source, keyed by source id. Nexus needs the key store (``NexusKeyStore``)."""
    sources: dict[str, ModSource] = {
        "hk_modlinks": HKModLinksSource(session, cache_root / "hk_modlinks", downloads_root),
        "melonloader": MelonLoaderSource(session, cache_root / "melonloader", downloads_root),
    }
    if nexus_keys is not None:
        sources["nexus"] = NexusSource(
            session,
            cache_root / "nexus",
            downloads_root,
            key_fn=nexus_keys.get_key,
            account_fn=nexus_keys.account,
            app_version=app_version,
        )
    return sources
