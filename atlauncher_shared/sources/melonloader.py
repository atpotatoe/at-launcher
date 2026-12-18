"""MelonLoader itself, as a one-package source: a pinned LavaGang/MelonLoader release with known checksums.

This is the runtime of the `melonloader` loader (its `runtime_ref`). It is installed automatically into a
profile before the first modded launch or the first mod; it is not shown as a browsable mod list. The
release is pinned on purpose (no GitHub API call at runtime): moving to a newer MelonLoader is a code change
that updates `RELEASE` with the new version's file names, sizes and SHA256 digests.
"""

from __future__ import annotations

from typing import Optional

from ..models import RemotePackage, RemoteVersion, SourceInfo
from .base import ModSource

ML_PACKAGE_ID = "LavaGang-MelonLoader"

RELEASE = {
    "version": "0.7.3",
    "date": "2026-05-14",
    "page": "https://github.com/LavaGang/MelonLoader/releases/tag/v0.7.3",
    "assets": {
        # game architecture -> (file name, size, sha256)
        "x64": ("MelonLoader.x64.zip", 20155622, "5b2b2f3d1cd42b59ec886c5bdc2663edae87a0097a4f4a8f58c0965a99dda416"),
        "x86": ("MelonLoader.x86.zip", 19861489, "f389672bc234ed134b878492f057527e7029b9022936bbf99ecd43d0d55f51c3"),
    },
}
DOWNLOAD_BASE = "https://github.com/LavaGang/MelonLoader/releases/download/v{version}/{file}"


class MelonLoaderSource(ModSource):
    info = SourceInfo(id="melonloader", display_name="MelonLoader")

    @staticmethod
    def _arch(game_key: str) -> str:
        return game_key if game_key in RELEASE["assets"] else "x64"

    def package(self, game_key: str = "x64") -> RemotePackage:
        arch = self._arch(game_key)
        file_name, size, sha = RELEASE["assets"][arch]
        ver = RemoteVersion(
            version=RELEASE["version"],
            download_url=DOWNLOAD_BASE.format(version=RELEASE["version"], file=file_name),
            sha256=sha,
            file_name=file_name,
            file_size=size,
            description=f"MelonLoader {RELEASE['version']} ({arch})",
            date=RELEASE["date"],
        )
        return RemotePackage(
            source=self.id,
            id=ML_PACKAGE_ID,
            name="MelonLoader",
            author="LavaGang",
            description="Universal mod loader for Unity games (Mono and IL2CPP).",
            versions=[ver],
            page_url=RELEASE["page"],
            categories=["Loader"],
            is_pinned=True,
        )

    def list_packages(self, game_key: str = "", force_refresh: bool = False) -> list[RemotePackage]:
        return [self.package(game_key)]

    def get_package(self, package_id: str, game_key: str = "") -> Optional[RemotePackage]:
        return self.package(game_key) if package_id.lower() == ML_PACKAGE_ID.lower() else None
