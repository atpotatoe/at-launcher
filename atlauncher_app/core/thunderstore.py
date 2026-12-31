"""Thunderstore API client with disk caching, icon caching, community search, and r2modman share codes."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Callable, Optional, Union

import requests

from atlauncher_shared.package_store import READ_CHUNK, BadListError, PackageIndex, PackageStore

from .. import __version__
from ..games_catalog import slugify
from ..models import GameDef, PackageVersion, ThunderstorePackage
from .storage import StorageManager

USER_AGENT = f"ATLauncher/{__version__} (Linux; r2modman-compatible)"
LEGACY_PROFILE_CREATE_URL = "https://thunderstore.io/api/experimental/legacyprofile/create/"
LEGACY_PROFILE_GET_URL = "https://thunderstore.io/api/experimental/legacyprofile/get/{code}/"
COMMUNITIES_URL = "https://thunderstore.io/api/experimental/community/"


# Without internet a saved list is shown; its download is tried again at most this often (seconds)
SAVED_LIST_RETRY_S = 60

# A game's mod list: on disk, or a plain list. Look mods up with `find_package()`
Packages = Union[PackageIndex[ThunderstorePackage], list[ThunderstorePackage]]


def _parse_package(raw: dict) -> Optional[ThunderstorePackage]:
    versions_raw = raw.get("versions") or []
    if not versions_raw:
        return None
    versions: list[PackageVersion] = []
    for vr in versions_raw:
        versions.append(
            PackageVersion(
                name=vr.get("name", ""),
                full_name=vr.get("full_name", ""),
                version_number=vr.get("version_number", "0.0.0"),
                description=vr.get("description", ""),
                icon=vr.get("icon", ""),
                download_url=vr.get("download_url", ""),
                downloads=int(vr.get("downloads", 0) or 0),
                date_created=vr.get("date_created", ""),
                website_url=vr.get("website_url", ""),
                is_active=bool(vr.get("is_active", True)),
                file_size=int(vr.get("file_size", 0) or 0),
                dependencies=list(vr.get("dependencies") or []),
            )
        )
    return ThunderstorePackage(
        name=raw.get("name", ""),
        full_name=raw.get("full_name", ""),
        owner=raw.get("owner", ""),
        package_url=raw.get("package_url", ""),
        donation_link=raw.get("donation_link"),
        date_created=raw.get("date_created", ""),
        date_updated=raw.get("date_updated", ""),
        uuid4=raw.get("uuid4", ""),
        rating_score=int(raw.get("rating_score", 0) or 0),
        is_pinned=bool(raw.get("is_pinned", False)),
        is_deprecated=bool(raw.get("is_deprecated", False)),
        has_nsfw_content=bool(raw.get("has_nsfw_content", False)),
        categories=list(raw.get("categories") or []),
        versions=versions,
    )


class ThunderstoreClient:
    """HTTP client for Thunderstore packages, downloads, icons, communities, and profile codes."""

    def __init__(self, storage: StorageManager) -> None:
        self.storage = storage
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})
        self.store: PackageStore[ThunderstorePackage] = PackageStore(lambda: self.storage.packages_cache_dir, _parse_package)
        self._mem_cache: dict[str, PackageIndex[ThunderstorePackage]] = {}  # Lists in use; the mods stay on disk
        # Lists served from the disk copy because the download failed (no internet): when that copy was saved
        self.saved_list_at: dict[str, float] = {}
        self._saved_retry_at: dict[str, float] = {}  # A saved list is kept; the download is tried again after this
        self._communities_cache: Optional[list[dict[str, str]]] = None
        self._communities_lock = threading.Lock()

    def get_cached_package_count(self, game: GameDef) -> Optional[int]:
        ts_slug = game.effective_ts_slug
        if not ts_slug:
            return 0
        index = self._mem_cache.get(ts_slug)
        if index is None:
            index = self.store.open_saved(ts_slug, wait=False)
        return len(index) if index is not None and index.usable else None

    def get_packages(
        self,
        game: GameDef,
        force_refresh: bool = False,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> Packages:
        """The game's mod list. It stays on disk: use `find_package()` or `.page()` to load mods from it."""
        ts_slug = game.effective_ts_slug
        if not ts_slug:
            return []
        if not force_refresh and (index := self._opened(ts_slug)) is not None:
            return index
        before = self._mem_cache.get(ts_slug)
        with self.store.import_lock(ts_slug):
            # Another request may have fetched it while this one waited
            index = self._opened(ts_slug)
            if index is not None and (not force_refresh or index is not before):
                return index
            return self._fetch_packages(game, ts_slug, force_refresh, progress_cb)

    def _opened(self, ts_slug: str) -> Optional[PackageIndex[ThunderstorePackage]]:
        """The list already in use since the app started, unless it's a saved copy whose download is due a new try."""
        index = self._mem_cache.get(ts_slug)
        if index is None or not index.usable:
            return None
        if ts_slug in self.saved_list_at and time.time() >= self._saved_retry_at.get(ts_slug, 0):
            return None
        return index

    def _fetch_packages(
        self, game: GameDef, ts_slug: str, force_refresh: bool, progress_cb: Optional[Callable[[str], None]]
    ) -> PackageIndex[ThunderstorePackage]:
        ttl_sec = max(1, self.storage.settings.cache_ttl_minutes) * 60
        saved_at = self.store.saved_at(ts_slug)
        if not force_refresh and saved_at is not None and time.time() - saved_at < ttl_sec:
            index = self.store.open_saved(ts_slug)
            if index is not None:
                self._mem_cache[ts_slug] = index
                return index

        if progress_cb:
            progress_cb(f"Descargando catálogo de {game.name} desde Thunderstore...")
        try:
            with self.session.get(game.api_url(), timeout=35, stream=True) as resp:
                resp.raise_for_status()
                index = self.store.save(ts_slug, resp.iter_content(READ_CHUNK))
        except (OSError, BadListError, sqlite3.Error):  # requests' errors are OSErrors
            # No internet (or offline mode, a download cut short, a full disk): the saved copy, however old, beats no list at all
            self._saved_retry_at[ts_slug] = time.time() + SAVED_LIST_RETRY_S
            in_use = self._mem_cache.get(ts_slug)
            if ts_slug in self.saved_list_at and in_use is not None and in_use.usable:
                return in_use
            saved = self._read_saved_list(ts_slug)
            if saved is None:
                raise
            self.saved_list_at[ts_slug] = saved.fetched_at
            self._mem_cache[ts_slug] = saved  # Pages and searches use it; "Reintentar" asks for a fresh list
            return saved
        self.saved_list_at.pop(ts_slug, None)
        self._saved_retry_at.pop(ts_slug, None)
        self._mem_cache[ts_slug] = index
        return index

    def _read_saved_list(self, ts_slug: str) -> Optional[PackageIndex[ThunderstorePackage]]:
        return self.store.open_saved(ts_slug)

    def download_package_zip(
        self,
        pkg_version: PackageVersion,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> Path:
        safe_name = pkg_version.full_name.replace("/", "_").replace("\\", "_")
        target = self.storage.downloads_cache_dir / f"{safe_name}.zip"
        if target.is_file() and target.stat().st_size > 0:
            return target

        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".zip.part")
        with self.session.get(pkg_version.download_url, stream=True, timeout=60) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("content-length") or pkg_version.file_size or 0)
            downloaded = 0
            with tmp.open("wb") as fh:
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb:
                        progress_cb(downloaded, total)
        tmp.replace(target)
        return target

    def get_icon_bytes(self, icon_url: str) -> Optional[tuple[bytes, str]]:
        if not icon_url or not icon_url.startswith(("http://", "https://")):
            return None
        digest = hashlib.sha1(icon_url.encode("utf-8")).hexdigest()
        ext = ".png"
        mime = "image/png"
        low = icon_url.lower()
        if ".jpg" in low or ".jpeg" in low:
            ext = ".jpg"
            mime = "image/jpeg"
        elif ".webp" in low:
            ext = ".webp"
            mime = "image/webp"
        target = self.storage.icons_cache_dir / f"{digest}{ext}"
        if target.is_file() and target.stat().st_size > 0:
            return target.read_bytes(), mime
        try:
            resp = self.session.get(icon_url, timeout=10)
            resp.raise_for_status()
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(ext + ".part")
            tmp.write_bytes(resp.content)
            tmp.replace(target)
            return resp.content, mime
        except Exception:
            return None

    def upload_profile_code(self, r2z_bytes: bytes) -> str:
        payload = b"#r2modman\n" + base64.b64encode(r2z_bytes)
        resp = self.session.post(
            LEGACY_PROFILE_CREATE_URL,
            data=payload,
            headers={"Content-Type": "application/octet-stream"},
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        key = data.get("key")
        if not key:
            raise RuntimeError(f"Respuesta inesperada de Thunderstore: {data}")
        return str(key)

    def download_profile_code(self, code: str) -> bytes:
        clean_code = code.strip()
        if not clean_code:
            raise ValueError("El código de perfil está vacío.")
        if not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", clean_code):
            raise ValueError("Formato de código de perfil inválido.")
        url = LEGACY_PROFILE_GET_URL.format(code=clean_code)
        resp = self.session.get(url, timeout=30)
        if resp.status_code == 404:
            raise ValueError(f"No se encontró ningún perfil con el código '{clean_code}'.")
        resp.raise_for_status()
        raw = resp.content
        if raw.startswith(b"#r2modman"):
            _, _, rest = raw.partition(b"\n")
            return base64.b64decode(rest.strip())
        if raw.startswith(b"PK"):
            return raw
        return base64.b64decode(raw.strip())

    def get_communities_index(self, allow_network: bool = True) -> list[dict[str, str]]:
        """Load the full Thunderstore communities directory (cached on disk for 24h)."""
        if self._communities_cache is not None:
            return self._communities_cache

        with self._communities_lock:
            if self._communities_cache is not None:
                return self._communities_cache

            cache_file = self.storage.cache_dir / "communities.json"
            if cache_file.is_file():
                try:
                    age = time.time() - cache_file.stat().st_mtime
                    data = json.loads(cache_file.read_text(encoding="utf-8"))
                    if isinstance(data, list) and data and (age < 86400 or not allow_network):
                        self._communities_cache = data
                        return data
                except Exception:
                    pass

            if not allow_network:
                return self._communities_cache or []

            results: list[dict[str, str]] = []
            url: Optional[str] = COMMUNITIES_URL
            pages = 0
            try:
                while url and pages < 25:
                    resp = self.session.get(url, timeout=8)
                    resp.raise_for_status()
                    data = resp.json()
                    items = data.get("results", []) if isinstance(data, dict) else data
                    for item in items:
                        name = str(item.get("name", "")).strip()
                        ident = str(item.get("identifier", "")).strip().lower()
                        if ident:
                            results.append({"name": name or ident, "identifier": ident})
                    pag = data.get("pagination") if isinstance(data, dict) else None
                    url = pag.get("next_link") if isinstance(pag, dict) else None
                    pages += 1
            except Exception:
                if cache_file.is_file():
                    try:
                        fallback = json.loads(cache_file.read_text(encoding="utf-8"))
                        if isinstance(fallback, list):
                            self._communities_cache = fallback
                            return fallback
                    except Exception:
                        pass
                return []

            if results:
                self._communities_cache = results
                try:
                    cache_file.parent.mkdir(parents=True, exist_ok=True)
                    cache_file.write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
                except OSError:
                    pass
            return results

    def match_community(
        self,
        name: str = "",
        slug_hint: str = "",
        folder_hint: str = "",
        exe_hint: str = "",
        allow_network: bool = False,
    ) -> Optional[dict[str, str]]:
        """Dynamically match any game to its Thunderstore community without hardcoding game titles."""
        candidates: list[str] = []

        def _push(val: str) -> None:
            if not val:
                return
            s = slugify(val)
            if s and s not in candidates:
                candidates.append(s)
            alnum = re.sub(r"[^a-z0-9]+", "", val.lower())
            if alnum and alnum not in candidates:
                candidates.append(alnum)

        for raw in (slug_hint, folder_hint, name, Path(exe_hint).stem if exe_hint else ""):
            if raw and raw.strip():
                _push(raw)
                stripped = re.sub(
                    r"(?:[-_\s]+(?:local|win64|x64|demo|goty|deluxe|edition|\d+))+$",
                    "",
                    raw.strip(),
                    flags=re.IGNORECASE,
                )
                if stripped and stripped != raw:
                    _push(stripped)

        # 1. Check local package cache or existing Thunderstore mods in profile (works 100% offline!)
        for cand in candidates:
            if self.store.has(cand):
                return {"identifier": cand, "name": name or cand}
            prof_mods = self.storage.profiles_root / cand / "Default" / "mods.json"
            if prof_mods.is_file():
                try:
                    raw_mods = json.loads(prof_mods.read_text(encoding="utf-8"))
                    if isinstance(raw_mods, list) and any(
                        isinstance(m, dict) and (not m.get("is_local") or "thunderstore.io" in str(m.get("website_url", "")))
                        for m in raw_mods
                    ):
                        return {"identifier": cand, "name": name or cand}
                except Exception:
                    pass

        # 2. Match against Thunderstore communities directory
        communities = self.get_communities_index(allow_network=allow_network)
        if communities:
            by_ident = {c["identifier"].lower(): c for c in communities}
            by_norm: dict[str, dict[str, str]] = {}
            for c in communities:
                by_norm[slugify(c["name"])] = c
                by_norm[re.sub(r"[^a-z0-9]+", "", c["name"].lower())] = c
                by_norm[re.sub(r"[^a-z0-9]+", "", c["identifier"].lower())] = c

            for cand in candidates:
                if cand in by_ident:
                    return by_ident[cand]
                if cand in by_norm:
                    return by_norm[cand]

        return None

    def search_communities(self, query: str = "", limit: int = 25) -> list[dict]:
        q = query.strip().lower()
        communities = self.get_communities_index(allow_network=True)
        if communities:
            out = [
                c for c in communities
                if not q or q in c["name"].lower() or q in c["identifier"].lower()
            ]
            return out[:limit]
        return []
