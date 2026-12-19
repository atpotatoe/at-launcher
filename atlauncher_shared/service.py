"""Online mods for sources other than Thunderstore: list, detail, install (with dependencies and the
loader runtime) and updates. Shared by both apps' HTTP servers.

The apps pass in their own storage and installer; only these methods are used (both apps have them):
    storage.get_active_profile(slug), storage.profile_dir(slug, profile), storage.load_installed_mods(slug, profile)
    installer._install_zip_into_profile(...), installer.install_single_file(...)
"""

from __future__ import annotations

import threading
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional

from .loaders import get_loader
from .loaders.base import find_unity_windows_exe, pe_architecture
from .models import RemotePackage, RemoteVersion, remote_package_to_api, version_tuple
from .routes import SOURCE_DISPLAY_NAMES
from .archives import zip_view
from .network import friendly_error, is_connection_problem
from .nxm import NxmLink
from .programs import NotAModError
from .sources.base import ModSource, SourceUserError, archive_kind
from .sources.nexus import (
    NexusAuthRequired,
    files_page as nexus_files_page,
    is_outdated as nexus_file_outdated,
    package_id as nexus_package_id,
    parse_package_id as nexus_parse_package_id,
    parse_ref as nexus_parse_ref,
    successor_chain as nexus_successor_chain,
)

ProgressFn = Callable[[bool, str], None]


class OnlineSourceError(SourceUserError):
    pass


# Sources whose mods only work with one loader (others work with whatever the game uses)
SOURCE_LOADERS: dict[str, tuple[str, ...]] = {"hk_modlinks": ("hk_api",)}


def _format_bytes(n: int) -> str:
    if n <= 0:
        return "—"
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


class OnlineModsService:
    def __init__(
        self,
        storage: Any,
        installer: Any,
        sources: dict[str, ModSource],
        set_progress: Optional[ProgressFn] = None,
        game_dir_fn: Optional[Callable[[Any], Optional[Path]]] = None,
    ) -> None:
        self.storage = storage
        self.installer = installer
        self.sources = sources
        self._progress = set_progress or (lambda active, msg: None)
        self._game_dir_fn = game_dir_fn  # The app's launcher.resolve_game_dir (folder override, detected install, exe)
        self._bg_lock = threading.Lock()
        self._bg_refreshing: set[str] = set()

    # ---- helpers ----
    def game_arch(self, game: Any) -> str:
        """CPU architecture of the game's Windows executable ("x64" when it can't be read)."""
        gdir = self._game_dir_fn(game) if self._game_dir_fn else None
        exe = find_unity_windows_exe(Path(gdir), list(getattr(game, "exe_names", []) or [])) if gdir else None
        return (pe_architecture(exe) if exe else None) or "x64"

    def game_key(self, game: Any, source_id: str) -> str:
        if source_id == "hk_modlinks":
            return "Windows" if getattr(game, "is_windows_game", True) else "Linux"
        if source_id == "nexus":
            return getattr(game, "nexus_domain", "") or ""
        if source_id == "melonloader":
            return self.game_arch(game)
        return game.slug

    def available_sources(self, game: Any) -> list[str]:
        """The game's online sources this build can actually serve (Thunderstore is handled by the app), minus
        the ones whose files need another loader than the game's (Hollow Knight's list after switching away
        from the Modding API)."""
        loader = get_loader(game.mod_loader)
        return [
            s
            for s in getattr(game, "online_sources", [])
            if (s == "thunderstore" or s in self.sources)
            and loader.id in SOURCE_LOADERS.get(s, (loader.id,))
            and (loader.allowed_sources is None or s in loader.allowed_sources)
        ]

    def get_source(self, game: Any, source_id: str) -> ModSource:
        if source_id not in getattr(game, "online_sources", []):
            raise OnlineSourceError(f"{game.name} no tiene la fuente de mods '{source_id}'.")
        src = self.sources.get(source_id)
        if src is None:
            raise OnlineSourceError(f"La fuente de mods '{source_id}' no está disponible en esta versión.")
        return src

    def _installed_versions(self, game: Any) -> dict[str, str]:
        prof = self.storage.get_active_profile(game.slug)
        return {m.full_name.lower(): m.version for m in self.storage.load_installed_mods(game.slug, prof)}

    # ---- list / detail ----
    def list(
        self,
        game: Any,
        source_id: str,
        search: str = "",
        sort: str = "downloads",
        category: str = "all",
        include_deprecated: bool = False,
        include_nsfw: bool = False,
        page: int = 1,
        per_page: int = 25,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        src = self.get_source(game, source_id)
        key = self.game_key(game, source_id)
        pkgs = src.list_packages(key, force_refresh=force_refresh)
        installed = self._installed_versions(game)
        q = search.strip().lower()
        direct = src.lookup(search, key) if q else None
        if direct is not None:  # A mod id / link typed in the search box (Nexus has no search in its API)
            pkgs = [direct] + [p for p in pkgs if p.id.lower() != direct.id.lower()]
            q = ""
        if source_id == "nexus":
            self._refresh_nexus_installed(game, src, key, force_refresh)

        all_cats: set[str] = set()
        filtered: list[RemotePackage] = []
        for p in pkgs:
            all_cats.update(p.categories)
            if p.is_deprecated and not include_deprecated:
                continue
            if p.has_nsfw and not include_nsfw:
                continue
            if category and category != "all" and not any(c.lower() == category.lower() for c in p.categories):
                continue
            if q and q not in f"{p.name} {p.id} {p.author} {p.description}".lower():
                continue
            filtered.append(p)
        if direct is not None:
            filtered = [p for p in filtered if p.id.lower() == direct.id.lower()]

        if sort == "rating":
            filtered.sort(key=lambda x: (x.is_pinned, x.rating, x.downloads), reverse=True)
        elif sort == "updated":
            filtered.sort(key=lambda x: (x.is_pinned, x.date_updated), reverse=True)
        elif sort == "name" or not any(p.downloads for p in filtered):
            # Lists without download counts (Hollow Knight's) read best alphabetically
            filtered.sort(key=lambda x: (not x.is_pinned, x.name.lower()))
        else:
            filtered.sort(key=lambda x: (x.is_pinned, x.downloads), reverse=True)

        per_page = max(10, min(100, per_page))
        total = len(filtered)
        total_pages = max(1, (total + per_page - 1) // per_page)
        page = min(max(1, page), total_pages)
        start = (page - 1) * per_page
        rows = [remote_package_to_api(p, installed.get(p.id.lower())) for p in filtered[start : start + per_page]]
        if source_id == "nexus":
            self._nexus_row_status(game, rows)
        return {
            **src.list_extras(key),
            "source": source_id,
            "source_name": SOURCE_DISPLAY_NAMES.get(source_id, source_id),
            "has_source": True,
            "packages": rows,
            "categories": sorted(all_cats),
            "total": total,
            "total_catalog": len(pkgs),
            "page": page,
            "per_page": per_page,
            "start_index": start + 1 if total else 0,
            "end_index": min(start + per_page, total),
            "total_pages": total_pages,
        }

    def detail(self, game: Any, source_id: str, package_id: str) -> dict[str, Any]:
        src = self.get_source(game, source_id)
        pkg = src.get_package(package_id, self.game_key(game, source_id))
        if pkg is None:
            raise OnlineSourceError("Mod no encontrado")
        return {
            "source": source_id,
            "full_name": pkg.id,
            "name": pkg.name,
            "owner": pkg.author,
            "package_url": pkg.page_url,
            "donation_link": "",
            "categories": pkg.categories,
            "rating": pkg.rating,
            "total_downloads": pkg.downloads,
            "icon_url": pkg.icon_url,
            "versions": [
                {
                    "version_number": v.version,
                    # What to install for this row: Nexus files by id (a mod's variants often share a version)
                    "install_id": self._version_install_id(source_id, pkg, v),
                    "file_title": (v.description or "").split(" — ", 1)[0].strip() if source_id == "nexus" else "",
                    "description": v.description or pkg.description,
                    "downloads": 0,
                    "date_created": (v.date or "")[:10],
                    "file_size_label": _format_bytes(v.file_size),
                    "dependencies": v.dependencies,
                }
                for v in pkg.versions[:20]
            ],
        }

    @staticmethod
    def _version_install_id(source_id: str, pkg: RemotePackage, v: RemoteVersion) -> str:
        if source_id == "nexus":
            _, mod_id, file_id = nexus_parse_ref(v.ref)
            if mod_id and file_id:
                return nexus_package_id(mod_id, file_id)
        return pkg.id

    # ---- install / update ----
    def _install_one(self, game: Any, profile: str, src: ModSource, pkg: RemotePackage, ver: RemoteVersion) -> None:
        path = src.download(pkg, ver)
        self._install_path(game, profile, src.id, pkg, ver, path)

    def _install_path(
        self,
        game: Any,
        profile: str,
        source_id: str,
        pkg: RemotePackage,
        ver: RemoteVersion,
        path: Path,
        full_name: str = "",
        name: str = "",
    ) -> None:
        kind = archive_kind(path)
        common = dict(
            game_slug=game.slug,
            profile_name=profile,
            full_name=full_name or pkg.id,
            name=name or pkg.name,
            author=pkg.author,
            version=ver.version,
            description=ver.description or pkg.description,
            website_url=pkg.page_url,
            dependencies=list(ver.dependencies),
            loader_id=game.mod_loader,
            source=source_id,
            source_ref=ver.ref,
        )
        if kind in ("7z", "rar"):  # Opened as a temporary .zip, then installed like one
            with zip_view(path, self.storage.cache_dir / "archives") as zpath:
                self.installer._install_zip_into_profile(zip_path=zpath, icon_url=pkg.icon_url, is_local=False, **common)
        elif kind == "zip" and zipfile.is_zipfile(path):
            self.installer._install_zip_into_profile(zip_path=path, icon_url=pkg.icon_url, is_local=False, **common)
        else:
            self.installer.install_single_file(src_file=path, file_name=ver.file_name or Path(path).name, **common)

    def install(
        self,
        game: Any,
        source_id: str,
        package_id: str,
        version: str = "",
        with_dependencies: bool = True,
        manage_progress: bool = True,
    ) -> list[str]:
        """Install a package (and missing dependencies, and the loader runtime if needed). Returns installed ids."""
        src = self.get_source(game, source_id)
        key = self.game_key(game, source_id)
        if source_id == "nexus":
            return self._install_nexus(game, src, key, package_id, version, manage_progress)
        pkg = src.get_package(package_id, key)
        if pkg is None:
            raise OnlineSourceError(f"No se encontró {package_id} en {src.info.display_name}.")
        target_ver = (pkg.find_version(version) if version else None) or pkg.latest
        if target_ver is None:
            raise OnlineSourceError(f"{pkg.name} no tiene archivos para descargar.")

        profile = self.storage.get_active_profile(game.slug)
        installed = self._installed_versions(game)
        plan: list[tuple[ModSource, RemotePackage, RemoteVersion]] = []

        # 1. The loader runtime (e.g. the Modding API) goes first if the profile doesn't have it
        rt = self._runtime_plan(game, profile)
        if rt is not None and rt[1].id.lower() != pkg.id.lower():
            plan.append(rt)

        # 2. Dependencies (missing or older than required), then the package itself
        order = (
            src.resolve_install_order(
                pkg,
                key,
                installed_ids={i for i in installed},
                progress_cb=lambda m: self._progress(True, m),
            )
            if with_dependencies
            else [pkg]
        )
        for p in order:
            ver = target_ver if p.id.lower() == pkg.id.lower() else p.latest
            if ver is None or any(q.id.lower() == p.id.lower() for _, q, _ in plan):
                continue
            plan.append((src, p, ver))

        done: list[str] = []
        try:
            for idx, (s, p, v) in enumerate(plan, start=1):
                self._progress(True, f"[{idx}/{len(plan)}] Instalando {p.name} v{v.version}...")
                self._install_one(game, profile, s, p, v)
                done.append(p.id)
        finally:
            if manage_progress:
                self._progress(False, "")
        return done

    def _runtime_plan(self, game: Any, profile: str) -> Optional[tuple[ModSource, RemotePackage, RemoteVersion]]:
        """(source, package, version) of the loader runtime when the profile lacks it; None when not needed."""
        loader = get_loader(game.mod_loader)
        if not loader.runtime_ref or loader.is_runtime_ready(self.storage.profile_dir(game.slug, profile)):
            return None
        rt_source_id, rt_id = loader.runtime_ref
        rt_src = self.sources.get(rt_source_id)
        rt_pkg = rt_src.get_package(rt_id, self.game_key(game, rt_source_id)) if rt_src else None
        if rt_src is None or rt_pkg is None or rt_pkg.latest is None:
            raise OnlineSourceError(f"No se pudo obtener {loader.runtime_display_name} para {game.name}.")
        return rt_src, rt_pkg, rt_pkg.latest

    def ensure_runtime(self, game: Any, manage_progress: bool = True) -> list[str]:
        """Install the loader runtime (MelonLoader, the Modding API...) into the active profile if it's missing.

        Used before a modded launch and after importing a local mod, where no online install pulls it in.
        Returns the installed ids (empty when nothing was needed); raises on download/install errors.
        """
        profile = self.storage.get_active_profile(game.slug)
        rt = self._runtime_plan(game, profile)
        if rt is None:
            return []
        src, pkg, ver = rt
        try:
            self._progress(True, f"Instalando {pkg.name} v{ver.version}...")
            self._install_one(game, profile, src, pkg, ver)
        finally:
            if manage_progress:
                self._progress(False, "")
        return [pkg.id]

    def install_from_nxm(self, game: Any, link: NxmLink, manage_progress: bool = True) -> dict[str, Any]:
        """Install the file an nxm:// link points at (the website's "Mod Manager Download" button).

        Main files replace the mod's earlier main file; optional files get their own entry. The loader runtime
        goes in first when the profile lacks it. Returns {"installed": [...], "name": ...}.
        """
        src = self.get_source(game, "nexus")
        domain = self.game_key(game, "nexus")
        try:
            self._progress(True, f"Consultando Nexus Mods (mod {link.mod_id})...")
            pkg, ver, is_main = src.file_info(domain, link.mod_id, link.file_id)  # type: ignore[attr-defined]
            profile = self.storage.get_active_profile(game.slug)
            done: list[str] = []
            rt = self._runtime_plan(game, profile)
            if rt is not None:
                self._progress(True, f"Instalando {rt[1].name} v{rt[2].version}...")
                self._install_one(game, profile, *rt)
                done.append(rt[1].id)
            full_name, name = self._install_nexus_file(
                game, profile, src, domain, pkg, ver, is_main, key=link.key, expires=link.expires
            )
            done.append(full_name)
        finally:
            if manage_progress:
                self._progress(False, "")
        return {"installed": done, "name": name, "version": ver.version}

    # ---- Nexus: one entry per installed file ----
    # A mod's first main file is "nexus-<mod>"; other files (optional files, other main variants) are
    # "nexus-<mod>-<file>". A newer file takes over the entry of the file it replaces, so the old one goes.
    def _nexus_entries(self, game: Any, profile: str, mod_id: int = 0) -> list[Any]:
        out = []
        for m in self.storage.load_installed_mods(game.slug, profile):
            if getattr(m, "effective_source", "") != "nexus":
                continue
            try:
                mid, _ = nexus_parse_package_id(m.full_name)
            except SourceUserError:
                continue
            if not mod_id or mid == mod_id:
                out.append(m)
        return out

    @staticmethod
    def _nexus_file_of(m: Any) -> int:
        file_id = nexus_parse_ref(getattr(m, "source_ref", ""))[2]
        if not file_id:
            try:
                file_id = nexus_parse_package_id(m.full_name)[1]
            except SourceUserError:
                file_id = 0
        return file_id

    @staticmethod
    def _is_main_entry(m: Any) -> bool:
        try:
            return nexus_parse_package_id(m.full_name)[1] == 0
        except SourceUserError:
            return False

    def _nexus_entry_for(self, game: Any, profile: str, src: Any, domain: str, mod_id: int, file_id: int, is_main: bool) -> str:
        """Which entry a file goes into: the one it updates, else a new one."""
        entries = self._nexus_entries(game, profile, mod_id)
        record = src.cached_record(domain, mod_id) or {}
        for m in entries:
            if self._nexus_file_of(m) == file_id:
                return m.full_name  # Reinstall
        for m in entries:
            if file_id in nexus_successor_chain(record, self._nexus_file_of(m)):
                return m.full_name  # Nexus lists this file as the update of the installed one
        main_id = nexus_package_id(mod_id)
        for m in entries:
            if is_main and m.full_name.lower() == main_id and nexus_file_outdated(record, self._nexus_file_of(m)):
                return m.full_name  # A new main file for an installed main file that's now an old version
        if is_main and all(m.full_name.lower() != main_id for m in entries):
            return main_id
        return nexus_package_id(mod_id, file_id)  # A variant or an optional file: installed alongside

    def _install_nexus_file(
        self,
        game: Any,
        profile: str,
        src: Any,
        domain: str,
        pkg: RemotePackage,
        ver: RemoteVersion,
        is_main: bool,
        key: str = "",
        expires: int = 0,
        entry: str = "",
    ) -> tuple[str, str]:
        """Download one Nexus file and install it. Returns (entry id, display name)."""
        _, mod_id, file_id = nexus_parse_ref(ver.ref)
        full_name = entry or self._nexus_entry_for(game, profile, src, domain, mod_id, file_id, is_main)
        file_title = (ver.description or "").split(" — ", 1)[0].strip()
        name = pkg.name if full_name.lower() == nexus_package_id(mod_id) or not file_title else f"{pkg.name} · {file_title}"
        self._progress(True, f"Descargando {name} v{ver.version} desde Nexus Mods...")
        path = src.download_file(ver.ref, ver.file_name or f"{file_id}.zip", key=key, expires=expires)
        self._progress(True, f"Instalando {name} v{ver.version}...")
        self._install_path(game, profile, "nexus", pkg, ver, path, full_name=full_name, name=name)
        return full_name, name

    def _install_nexus(
        self, game: Any, src: Any, domain: str, package_id: str, version: str, manage_progress: bool
    ) -> list[str]:
        """Install from the list (Premium: the API gives the download). Installed: update or reinstall its
        files; not installed: the primary main file (or the file of the version picked in the details)."""
        mod_id, file_id = nexus_parse_package_id(package_id)
        pkg = src.get_package(nexus_package_id(mod_id), domain)
        if pkg is None:
            raise OnlineSourceError(f"No se encontró {package_id} en Nexus Mods.")
        if not file_id and version:
            picked = pkg.find_version(version)
            file_id = nexus_parse_ref(picked.ref)[2] if picked else 0
        profile = self.storage.get_active_profile(game.slug)
        jobs: list[tuple[str, int]] = []  # (entry id or "" for a new one, file id)
        entries = self._nexus_entries(game, profile, mod_id)
        if file_id:
            jobs.append(("", file_id))
        elif entries:
            updates = []
            for m in entries:
                upd = src.installed_update(domain, m.source_ref, self._is_main_entry(m))
                if upd:
                    updates.append((m.full_name, nexus_parse_ref(upd[1].ref)[2]))
            jobs = updates or [(m.full_name, self._nexus_file_of(m)) for m in entries if self._nexus_file_of(m)]
        elif pkg.latest is not None:
            jobs.append(("", nexus_parse_ref(pkg.latest.ref)[2]))
        if not jobs:
            raise OnlineSourceError(f"{pkg.name} no tiene archivos para descargar.")
        done: list[str] = []
        try:
            rt = self._runtime_plan(game, profile)
            if rt is not None:
                self._progress(True, f"Instalando {rt[1].name} v{rt[2].version}...")
                self._install_one(game, profile, *rt)
                done.append(rt[1].id)
            for entry, fid in jobs:
                fpkg, ver, is_main = src.file_info(domain, mod_id, fid)
                done.append(self._install_nexus_file(game, profile, src, domain, fpkg, ver, is_main, entry=entry)[0])
        finally:
            if manage_progress:
                self._progress(False, "")
        return done

    def _nexus_updates(self, game: Any, mods: list[Any]) -> dict[str, tuple[RemotePackage, RemoteVersion]]:
        """{entry id lower: (package, version)} for installed Nexus files that have a newer file."""
        src = self.sources.get("nexus")
        domain = self.game_key(game, "nexus")
        out: dict[str, tuple[RemotePackage, RemoteVersion]] = {}
        if src is None or not domain:
            return out
        for m in mods:
            if getattr(m, "effective_source", "") != "nexus":
                continue
            upd = src.installed_update(domain, getattr(m, "source_ref", ""), self._is_main_entry(m))  # type: ignore[attr-defined]
            if upd:
                out[m.full_name.lower()] = upd
        return out

    def _nexus_row_status(self, game: Any, rows: list[dict[str, Any]]) -> None:
        """A Nexus row is installed/updatable if any file of that mod is (its main file or a variant)."""
        profile = self.storage.get_active_profile(game.slug)
        entries = self._nexus_entries(game, profile)
        updates = self._nexus_updates(game, entries)
        by_mod: dict[int, list[Any]] = {}
        for m in entries:
            by_mod.setdefault(nexus_parse_package_id(m.full_name)[0], []).append(m)
        for r in rows:
            try:
                ms = by_mod.get(nexus_parse_package_id(r["full_name"])[0], [])
            except SourceUserError:
                continue
            main = next((m for m in ms if self._is_main_entry(m)), ms[0] if ms else None)
            upd = next((updates[m.full_name.lower()] for m in ms if m.full_name.lower() in updates), None)
            r["installed"] = bool(ms)
            r["installed_version"] = main.version if main else ""
            r["has_update"] = upd is not None
            if upd is not None:
                r["version"] = upd[1].version

    def update_links(self, game: Any, mods: list[Any]) -> dict[str, str]:
        """{entry id lower: page to update from} for updates the app can't download itself (Nexus, free
        accounts: the website's "Mod Manager Download" button sends the file back to the app)."""
        src = self.sources.get("nexus")
        if src is None or src.is_premium():  # type: ignore[attr-defined]
            return {}
        domain = self.game_key(game, "nexus")
        out: dict[str, str] = {}
        for key in self._nexus_updates(game, mods):
            out[key] = nexus_files_page(domain, nexus_parse_package_id(key)[0])
        return out

    def refresh_nexus_soon(self, game: Any) -> Optional[threading.Thread]:
        """Look for new files of the game's installed Nexus mods in the background (at most every 6 hours per
        game; nothing at all without installed Nexus mods), so Installed Mods shows their updates without
        waiting on Nexus. Returns the thread, or None when there's nothing to do or one is already running."""
        src = self.sources.get("nexus")
        domain = self.game_key(game, "nexus")
        if src is None or not domain or "nexus" not in getattr(game, "online_sources", []):
            return None
        with self._bg_lock:
            if game.slug in self._bg_refreshing:
                return None
            self._bg_refreshing.add(game.slug)

        def run() -> None:
            try:
                self._refresh_nexus_installed(game, src, domain, False)
            except Exception:
                pass  # Disk or network trouble: Installed Mods just shows what it knew
            finally:
                with self._bg_lock:
                    self._bg_refreshing.discard(game.slug)

        t = threading.Thread(target=run, daemon=True, name=f"nexus-updates-{game.slug}")
        t.start()
        return t

    def _refresh_nexus_installed(self, game: Any, src: ModSource, key: str, force: bool) -> None:
        """Look for new files of this game's installed Nexus mods (cheap: one call, then only changed mods)."""
        refresh = getattr(src, "refresh_installed", None)
        if refresh is None:
            return
        profile = self.storage.get_active_profile(game.slug)
        ids = sorted({nexus_parse_package_id(m.full_name)[0] for m in self._nexus_entries(game, profile)})
        if ids:
            try:
                refresh(key, ids, force=force)
            except SourceUserError:
                pass  # Offline or rate-limited: the list still shows; updates are checked next time

    def available_updates(self, game: Any, mods: list[Any]) -> dict[str, str]:
        """Newer versions for installed mods from this game's non-Thunderstore sources: {id lower: version}."""
        out: dict[str, str] = {}
        for source_id in getattr(game, "online_sources", []):
            src = self.sources.get(source_id)
            if src is None:
                continue
            mine = [m for m in mods if getattr(m, "effective_source", "") == source_id]
            if not mine:
                continue
            if source_id == "nexus":
                out.update({k: v[1].version for k, v in self._nexus_updates(game, mine).items()})
                continue
            try:
                cached = src.cached_packages(self.game_key(game, source_id))  # Never waits on the network
            except Exception:
                continue
            if not cached:
                continue
            index = {p.id.lower(): p for p in cached}
            for m in mine:
                p = index.get(m.full_name.lower())
                if p and p.latest and p.latest.version_tuple > version_tuple(m.version):
                    out[m.full_name.lower()] = p.latest.version
        return out

    def update(self, game: Any, targets: Optional[list[str]] = None, report: Optional[dict[str, list[str]]] = None) -> int:
        """Update installed mods (all, or `targets`). One failing mod doesn't stop the others: their errors go
        to report["errors"]; Nexus mods a free account must update from the website go to report["via_site"]."""
        report = report if report is not None else {}
        report.setdefault("errors", [])
        report.setdefault("via_site", [])
        nexus = self.sources.get("nexus")
        if nexus is not None and "nexus" in getattr(game, "online_sources", []):
            # Asked for by the user: look at Nexus now (one call, plus two per mod that changed)
            self._refresh_nexus_installed(game, nexus, self.game_key(game, "nexus"), True)
        profile = self.storage.get_active_profile(game.slug)
        mods = self.storage.load_installed_mods(game.slug, profile)
        avail = self.available_updates(game, mods)
        nexus_upd = self._nexus_updates(game, mods)
        wanted = {t.lower() for t in targets} if targets else set(avail)
        count = 0
        for m in mods:
            key = m.full_name.lower()
            if key not in avail or key not in wanted:
                continue
            try:
                if key in nexus_upd:
                    if nexus is None or not nexus.is_premium():  # type: ignore[attr-defined]
                        report["via_site"].append(m.name)
                        continue
                    pkg, ver = nexus_upd[key]
                    fpkg, fver, is_main = nexus.file_info(self.game_key(game, "nexus"), *nexus_parse_ref(ver.ref)[1:])  # type: ignore[attr-defined]
                    self._install_nexus_file(game, profile, nexus, self.game_key(game, "nexus"), fpkg, fver, is_main, entry=m.full_name)
                else:
                    self.install(game, m.effective_source, m.full_name, avail[key], with_dependencies=True, manage_progress=False)
                count += 1
            except SourceUserError as exc:
                report["errors"].append(f"{m.name}: {exc}")
            except NotAModError:  # Its new version is only an installer: the installed one stays
                report["errors"].append(f"{m.name}: es un programa, no un mod")
            except Exception as exc:  # A network or disk problem with one mod: keep updating the rest
                report["errors"].append(f"{m.name}: no se pudo actualizar ({type(exc).__name__})")
        return count


# ---- HTTP glue used by both servers ----

def _flag(params: dict[str, Any], key: str) -> bool:
    return str(params.get(key) or "0").strip() in ("1", "true", "yes")


def _int(params: dict[str, Any], key: str, default: int) -> int:
    try:
        return int(str(params.get(key) or default))
    except ValueError:
        return default


def handle_online_get(service: OnlineModsService, game: Any, path: str, params: dict[str, Any]) -> tuple[int, dict]:
    """GET /api/mods/online and /api/mods/online/detail for non-Thunderstore sources."""
    from .routes import ONLINE_DETAIL

    if game is None:
        return 404, {"error": "Juego no encontrado"}
    source_id = str(params.get("source") or "").strip().lower()
    try:
        if path == ONLINE_DETAIL:
            return 200, service.detail(game, source_id, str(params.get("full_name") or "").strip())
        return 200, service.list(
            game,
            source_id,
            search=str(params.get("search") or ""),
            sort=str(params.get("sort") or "downloads"),
            category=str(params.get("category") or "all"),
            include_deprecated=_flag(params, "deprecated"),
            include_nsfw=_flag(params, "nsfw"),
            page=_int(params, "page", 1),
            per_page=_int(params, "per_page", 25),
            force_refresh=_flag(params, "refresh"),
        )
    except SourceUserError as exc:
        return 400, {"error": str(exc), "needs_account": isinstance(exc, NexusAuthRequired)}
    except Exception as exc:  # Network / parse problems: report, don't crash the server thread
        if is_connection_problem(exc):
            return 503, {"error": friendly_error(exc), "offline": True}
        return 502, {"error": f"No se pudo consultar la fuente de mods: {exc}"}


def prepare_modded_launch(service: OnlineModsService, game: Any) -> Optional[str]:
    """Before a modded launch: install the loader runtime if the profile lacks it. Returns an error or None."""
    try:
        service.ensure_runtime(game)
    except Exception as exc:  # Offline, checksum mismatch...: say so instead of launching half-modded
        name = get_loader(game.mod_loader).runtime_display_name or "el cargador de mods"
        if is_connection_problem(exc) or is_connection_problem(exc.__cause__ or exc.__context__ or exc):
            return (f"{name} no está instalado en este perfil y descargarlo necesita internet. "
                    "Conéctate (o desactiva el modo sin conexión) y vuelve a intentarlo, o usa 'Iniciar Vanilla'.")
        return f"No se pudo instalar {name}: {exc}. Revisa tu conexión o usa 'Iniciar Vanilla'."
    return None


def handle_online_install(service: OnlineModsService, game: Any, body: dict[str, Any]) -> tuple[int, dict]:
    """POST /api/mods/online/install for non-Thunderstore sources."""
    if game is None:
        return 404, {"error": "Juego no encontrado"}
    source_id = str(body.get("source") or "").strip().lower()
    package_id = str(body.get("full_name") or "").strip()
    try:
        installed = service.install(game, source_id, package_id, str(body.get("version") or "").strip())
    except SourceUserError as exc:
        return 400, {"error": str(exc), "needs_account": isinstance(exc, NexusAuthRequired)}
    except Exception as exc:
        if is_connection_problem(exc):
            return 503, {"error": friendly_error(exc), "offline": True}
        return 502, {"error": f"No se pudo instalar {package_id}: {exc}"}
    return 200, {"ok": True, "installed": installed}
