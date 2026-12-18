"""Source-neutral data models for online mods (Thunderstore, Hollow Knight ModLinks, Nexus Mods, ...)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


def version_tuple(version: str) -> tuple[int, ...]:
    """Loose numeric version for comparisons: "1.2" -> (1, 2, 0); non-numeric parts count as 0."""
    parts: list[int] = []
    for p in (version or "").strip().lstrip("vV").split("."):
        try:
            parts.append(int(p))
        except ValueError:
            parts.append(0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


@dataclass
class RemoteVersion:
    version: str
    download_url: str
    sha256: str = ""  # Lower-case hex; empty when the source publishes no checksum
    file_name: str = ""
    file_size: int = 0
    description: str = ""
    date: str = ""  # ISO date
    dependencies: list[str] = field(default_factory=list)  # Source-specific ids of other packages
    ref: str = ""  # Source-specific file reference (Nexus: "domain/mod_id/file_id")

    @property
    def version_tuple(self) -> tuple[int, ...]:
        return version_tuple(self.version)


@dataclass
class RemotePackage:
    source: str  # "thunderstore", "hk_modlinks", "nexus", ...
    id: str  # Stable id within the source; also the installed mod's full_name
    name: str
    author: str = ""
    description: str = ""
    versions: list[RemoteVersion] = field(default_factory=list)  # Newest first
    icon_url: str = ""
    page_url: str = ""
    categories: list[str] = field(default_factory=list)
    downloads: int = 0
    rating: int = 0
    date_updated: str = ""
    is_deprecated: bool = False
    has_nsfw: bool = False
    is_pinned: bool = False

    @property
    def latest(self) -> Optional[RemoteVersion]:
        return self.versions[0] if self.versions else None

    def find_version(self, version: str) -> Optional[RemoteVersion]:
        return next((v for v in self.versions if v.version == version), None)


@dataclass(frozen=True)
class SourceInfo:
    id: str
    display_name: str
    requires_account: bool = False


def remote_package_to_api(
    pkg: RemotePackage,
    installed_version: Optional[str] = None,
) -> dict[str, Any]:
    """Serialize a package in the same shape the UI already renders for `/api/thunderstore/packages`."""
    latest = pkg.latest
    latest_ver = latest.version if latest else ""
    has_update = bool(
        installed_version is not None and latest and latest.version_tuple > version_tuple(installed_version)
    )
    return {
        "source": pkg.source,
        "full_name": pkg.id,
        "name": pkg.name,
        "owner": pkg.author,
        "version": latest_ver,
        "description": pkg.description,
        "downloads": pkg.downloads,
        "rating": pkg.rating,
        "date_updated": (pkg.date_updated or "")[:10],
        "categories": list(pkg.categories),
        "is_pinned": pkg.is_pinned,
        "is_deprecated": pkg.is_deprecated,
        "has_nsfw": pkg.has_nsfw,
        "icon_url": pkg.icon_url,
        "package_url": pkg.page_url,
        "dependencies": list(latest.dependencies) if latest else [],
        "installed": installed_version is not None,
        "installed_version": installed_version or "",
        "has_update": has_update,
    }
