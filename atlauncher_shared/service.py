"""Online mods for sources other than Thunderstore: list, detail, install (with dependencies and the
loader runtime) and updates. Shared by both apps' HTTP servers.

The apps pass in their own storage and installer; only these methods are used (both apps have them):
    storage.get_active_profile(slug), storage.profile_dir(slug, profile), storage.load_installed_mods(slug, profile)
    installer._install_zip_into_profile(...), installer.install_single_file(...)
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any, Callable, Optional

from .loaders import get_loader
from .loaders.base import find_unity_windows_exe, pe_architecture
from .models import RemotePackage, RemoteVersion, remote_package_to_api, version_tuple
from .routes import SOURCE_DISPLAY_NAMES
from .nxm import NxmLink
from .sources.base import ModSource, SourceUserError, archive_kind
from .sources.nexus import NexusAuthRequired, package_id as nexus_package_id, unsupported_archive_message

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
        loader_id = get_loader(game.mod_loader).id
        return [
            s
            for s in getattr(game, "online_sources", [])
            if (s == "thunderstore" or s in self.sources) and loader_id in SOURCE_LOADERS.get(s, (loader_id,))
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
                    "description": v.description or pkg.description,
                    "downloads": 0,
                    "date_created": (v.date or "")[:10],
                    "file_size_label": _format_bytes(v.file_size),
                    "dependencies": v.dependencies,
                }
                for v in pkg.versions[:20]
            ],
        }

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
        if kind in ("7z", "rar"):
            raise OnlineSourceError(unsupported_archive_message(f"x.{kind}"))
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
        if kind == "zip" and zipfile.is_zipfile(path):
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
            if not ver.file_name:
                ver.file_name = f"{link.file_id}.zip"
            profile = self.storage.get_active_profile(game.slug)
            done: list[str] = []
            rt = self._runtime_plan(game, profile)
            if rt is not None:
                self._progress(True, f"Instalando {rt[1].name} v{rt[2].version}...")
                self._install_one(game, profile, *rt)
                done.append(rt[1].id)
            file_title = (ver.description or "").split(" — ", 1)[0].strip()
            full_name = pkg.id if is_main else nexus_package_id(link.mod_id, link.file_id)
            name = pkg.name if is_main or not file_title else f"{pkg.name} · {file_title}"
            self._progress(True, f"Descargando {name} v{ver.version} desde Nexus Mods...")
            path = src.download_file(ver.ref, ver.file_name, key=link.key, expires=link.expires)  # type: ignore[attr-defined]
            self._progress(True, f"Instalando {name} v{ver.version}...")
            self._install_path(game, profile, "nexus", pkg, ver, path, full_name=full_name, name=name)
            done.append(full_name)
        finally:
            if manage_progress:
                self._progress(False, "")
        return {"installed": done, "name": name, "version": ver.version}

    def _refresh_nexus_installed(self, game: Any, src: ModSource, key: str, force: bool) -> None:
        """Look for new files of this game's installed Nexus mods (cheap: one call, then only changed mods)."""
        refresh = getattr(src, "refresh_installed", None)
        if refresh is None:
            return
        profile = self.storage.get_active_profile(game.slug)
        ids: list[int] = []
        for m in self.storage.load_installed_mods(game.slug, profile):
            if getattr(m, "effective_source", "") == "nexus":
                parts = m.full_name.split("-")
                if len(parts) == 2 and parts[1].isdigit():  # Main files only; optional files have no "newer"
                    ids.append(int(parts[1]))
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

    def update(self, game: Any, targets: Optional[list[str]] = None) -> int:
        profile = self.storage.get_active_profile(game.slug)
        mods = self.storage.load_installed_mods(game.slug, profile)
        avail = self.available_updates(game, mods)
        wanted = {t.lower() for t in targets} if targets else set(avail)
        count = 0
        for m in mods:
            key = m.full_name.lower()
            if key in avail and key in wanted:
                self.install(game, m.effective_source, m.full_name, avail[key], with_dependencies=True, manage_progress=False)
                count += 1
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
        return 502, {"error": f"No se pudo consultar la fuente de mods: {exc}"}


def prepare_modded_launch(service: OnlineModsService, game: Any) -> Optional[str]:
    """Before a modded launch: install the loader runtime if the profile lacks it. Returns an error or None."""
    try:
        service.ensure_runtime(game)
    except Exception as exc:  # Offline, checksum mismatch...: say so instead of launching half-modded
        name = get_loader(game.mod_loader).runtime_display_name or "el cargador de mods"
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
        return 502, {"error": f"No se pudo instalar {package_id}: {exc}"}
    return 200, {"ok": True, "installed": installed}
