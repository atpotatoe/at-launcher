"""Hollow Knight community mod list (`hk-modding/modlinks`), the catalog Lumafly and Scarab use.

- ModLinks.xml: one <Manifest> per mod with version, download link + SHA256, dependencies (by mod name),
  tags, authors and repository. A few mods publish one file per OS in a <Links> block.
- ApiLinks.xml: the Modding API itself, one zip per OS.
Both files are cached on disk for 24h and refreshed with ETags; the cache is used when offline.
"""

from __future__ import annotations

import json
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

import requests

from ..loaders.hk_api import HK_API_PACKAGE_ID
from ..models import RemotePackage, RemoteVersion, SourceInfo
from .base import ModSource

MIRRORS = (
    "https://raw.githubusercontent.com/hk-modding/modlinks/main/",
    "https://cdn.jsdelivr.net/gh/hk-modding/modlinks@main/",
)
CACHE_MAX_AGE_S = 24 * 3600
PLATFORMS = ("Windows", "Linux", "Mac")


def _ns(root: ET.Element) -> dict[str, str]:
    return {"m": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {"m": ""}


def _text(el: Optional[ET.Element]) -> str:
    return (el.text or "").strip() if el is not None else ""


def _pick_link(manifest: ET.Element, ns: dict[str, str], platform: str) -> Optional[ET.Element]:
    link = manifest.find("m:Link", ns)
    if link is not None:
        return link
    links = manifest.find("m:Links", ns)
    if links is None:
        return None
    chosen = links.find(f"m:{platform}", ns)  # (Element truthiness means "has children", so compare to None)
    return chosen if chosen is not None else links.find("m:Windows", ns)


def parse_modlinks(xml_bytes: bytes, platform: str = "Windows") -> list[RemotePackage]:
    root = ET.fromstring(xml_bytes)
    ns = _ns(root)
    out: list[RemotePackage] = []
    for m in root.findall("m:Manifest", ns):
        name = _text(m.find("m:Name", ns))
        link = _pick_link(m, ns, platform)
        url = _text(link)
        if not name or not url:
            continue
        version = _text(m.find("m:Version", ns)) or "0.0.0.0"
        deps = [_text(d) for d in m.findall("m:Dependencies/m:Dependency", ns) if _text(d)]
        out.append(
            RemotePackage(
                source="hk_modlinks",
                id=name,
                name=_text(m.find("m:DisplayName", ns)) or name,
                author=", ".join(_text(a) for a in m.findall("m:Authors/m:Author", ns) if _text(a)),
                description=_text(m.find("m:Description", ns)),
                versions=[
                    RemoteVersion(
                        version=version,
                        download_url=url,
                        sha256=(link.get("SHA256") or "").strip().lower() if link is not None else "",
                        file_name=url.split("?", 1)[0].rsplit("/", 1)[-1],
                        dependencies=deps,
                    )
                ],
                page_url=_text(m.find("m:Repository", ns)),
                categories=[_text(t) for t in m.findall("m:Tags/m:Tag", ns) if _text(t)],
            )
        )
    return out


def parse_apilinks(xml_bytes: bytes, platform: str = "Windows") -> Optional[RemotePackage]:
    root = ET.fromstring(xml_bytes)
    ns = _ns(root)
    manifest = root.find("m:Manifest", ns)
    if manifest is None:
        return None
    links = manifest.find("m:Links", ns)
    link = None
    if links is not None:
        link = links.find(f"m:{platform}", ns)
        if link is None:
            link = links.find("m:Windows", ns)
    url = _text(link)
    if not url:
        return None
    return RemotePackage(
        source="hk_modlinks",
        id=HK_API_PACKAGE_ID,
        name="Hollow Knight Modding API",
        author="hk-modding",
        description="Necesaria para todos los mods de Hollow Knight. Se instala sola con el primer mod.",
        versions=[
            RemoteVersion(
                version=_text(manifest.find("m:Version", ns)) or "0",
                download_url=url,
                sha256=(link.get("SHA256") or "").strip().lower() if link is not None else "",
                file_name=url.split("?", 1)[0].rsplit("/", 1)[-1],
            )
        ],
        page_url="https://github.com/hk-modding/api",
        categories=["API"],
        is_pinned=True,
    )


class HKModLinksSource(ModSource):
    """`game_key` is the game build's platform: "Windows" (also under Proton), "Linux" or "Mac"."""

    info = SourceInfo(id="hk_modlinks", display_name="Hollow Knight Mods")

    def __init__(self, session: requests.Session, cache_dir: Path, downloads_dir: Path) -> None:
        super().__init__(session, cache_dir, downloads_dir)
        self._lock = threading.Lock()
        self._parsed: dict[tuple[str, str], tuple[float, object]] = {}

    def _fetch(self, file_name: str, force_refresh: bool) -> bytes:
        cache = self.cache_dir / file_name
        meta_path = self.cache_dir / (file_name + ".meta.json")
        meta: dict = {}
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                meta = {}
        fresh = cache.is_file() and time.time() - float(meta.get("fetched_at", 0)) < CACHE_MAX_AGE_S
        if fresh and not force_refresh:
            return cache.read_bytes()

        last_error: Optional[Exception] = None
        for base in MIRRORS:
            headers = {}
            if cache.is_file() and meta.get("etag") and meta.get("url") == base + file_name:
                headers["If-None-Match"] = meta["etag"]
            try:
                resp = self.session.get(base + file_name, headers=headers, timeout=30)
                if resp.status_code == 304 and cache.is_file():
                    data = cache.read_bytes()
                else:
                    resp.raise_for_status()
                    data = resp.content
                    ET.fromstring(data)  # Never cache a broken download
                    self.cache_dir.mkdir(parents=True, exist_ok=True)
                    tmp = cache.with_name(cache.name + ".tmp")
                    tmp.write_bytes(data)
                    tmp.replace(cache)
                meta = {"fetched_at": time.time(), "etag": resp.headers.get("ETag", meta.get("etag", "")), "url": base + file_name}
                meta_path.write_text(json.dumps(meta), encoding="utf-8")
                return data
            except (requests.RequestException, ET.ParseError, OSError) as exc:
                last_error = exc
                continue
        if cache.is_file():
            return cache.read_bytes()  # Offline: use whatever we had
        raise RuntimeError(f"No se pudo descargar la lista de mods de Hollow Knight: {last_error}")

    def _cached_parse(self, file_name: str, platform: str, force_refresh: bool, parser):
        key = (file_name, platform)
        with self._lock:
            hit = self._parsed.get(key)
            if hit and not force_refresh and time.time() - hit[0] < CACHE_MAX_AGE_S:
                return hit[1]
            value = parser(self._fetch(file_name, force_refresh), platform)
            self._parsed[key] = (time.time(), value)
            return value

    @staticmethod
    def _platform(game_key: str) -> str:
        return game_key if game_key in PLATFORMS else "Windows"

    def has_local_catalog(self, game_key: str = "") -> bool:
        return (self.cache_dir / "ModLinks.xml").is_file()

    def cached_packages(self, game_key: str = "") -> Optional[list[RemotePackage]]:
        platform = self._platform(game_key)
        try:
            with self._lock:
                parsed = {}
                for file_name, parser in (("ModLinks.xml", parse_modlinks), ("ApiLinks.xml", parse_apilinks)):
                    hit = self._parsed.get((file_name, platform))
                    if hit is None:
                        cache = self.cache_dir / file_name
                        if not cache.is_file():
                            return None
                        hit = (0.0, parser(cache.read_bytes(), platform))  # Age 0: still refreshed on next listing
                        self._parsed[(file_name, platform)] = hit
                    parsed[file_name] = hit[1]
        except (OSError, ET.ParseError):
            return None
        api = parsed["ApiLinks.xml"]
        return ([api] if api else []) + list(parsed["ModLinks.xml"])

    def api_package(self, game_key: str = "", force_refresh: bool = False) -> Optional[RemotePackage]:
        return self._cached_parse("ApiLinks.xml", self._platform(game_key), force_refresh, parse_apilinks)

    def list_packages(self, game_key: str = "", force_refresh: bool = False) -> list[RemotePackage]:
        platform = self._platform(game_key)
        mods = self._cached_parse("ModLinks.xml", platform, force_refresh, parse_modlinks)
        api = self.api_package(platform, force_refresh=False)
        return ([api] if api else []) + list(mods)
