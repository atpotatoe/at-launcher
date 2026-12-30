"""r2modman-compatible BepInEx/Thunderstore mod installer, dependency resolver, and .r2z profile importer/exporter."""

from __future__ import annotations

import io
import json
import re
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional

import yaml

from atlauncher_shared.archives import ARCHIVE_SUFFIXES, zip_view
from atlauncher_shared.loaders import get_loader, other_loader_name
from atlauncher_shared.loaders.base import METADATA_FILES, is_safe_relpath  # noqa: F401  (METADATA_FILES re-exported)
from atlauncher_shared.loaders.bepinex import detect_bepinex_pack, resolve_bepinex_destination
from atlauncher_shared.loaders.lovely import set_mod_ignored as set_lovely_mod_ignored
from atlauncher_shared.programs import NotAModError, check_is_mod, is_installer_file

from ..models import GameDef, InstalledMod, PackageVersion, ThunderstorePackage
from .launcher import configure_bepinex_console
from .storage import StorageManager
from .thunderstore import ThunderstoreClient

ROR2MM_URI_RE = re.compile(
    r"^ror2mm://v1/install/thunderstore\.io/([^/]+)/([^/]+)/([^/]+)/?$",
    re.IGNORECASE,
)


def parse_dependency_string(dep: str) -> tuple[str, str]:
    parts = dep.strip().rsplit("-", 1)
    if len(parts) == 2:
        return parts[0], parts[1]
    return dep.strip(), ""


def parse_ror2mm_uri(uri: str) -> Optional[tuple[str, str, str]]:
    m = ROR2MM_URI_RE.match(uri.strip())
    if not m:
        return None
    owner, name, version = m.group(1), m.group(2), m.group(3)
    return f"{owner}-{name}", version, owner


# BepInEx placement rules now live in atlauncher_shared; the old private names stay for callers.
_is_safe_relpath = is_safe_relpath
_detect_bepinex_pack = detect_bepinex_pack
_resolve_extract_destination = resolve_bepinex_destination


class ModInstaller:
    """Installs, updates, enables/disables, uninstalls, and exports/imports mods for a profile."""

    def __init__(self, storage: StorageManager, client: ThunderstoreClient) -> None:
        self.storage = storage
        self.client = client

    def install_package(
        self,
        game: GameDef,
        profile_name: str,
        pkg: ThunderstorePackage,
        packages_index: list[ThunderstorePackage],
        version: Optional[PackageVersion] = None,
        install_dependencies: bool = True,
        exact_dep_versions: bool = False,
        progress_cb: Optional[Callable[[str], None]] = None,
        _visited: Optional[set[str]] = None,
    ) -> list[InstalledMod]:
        visited = _visited if _visited is not None else set()
        if pkg.full_name.lower() in visited:
            return self.storage.load_installed_mods(game.slug, profile_name)
        visited.add(pkg.full_name.lower())

        target_ver = version or pkg.latest
        by_full = {p.full_name.lower(): p for p in packages_index}

        if install_dependencies and target_ver.dependencies:
            current_mods = {
                m.full_name.lower(): m
                for m in self.storage.load_installed_mods(game.slug, profile_name)
            }
            for dep_str in target_ver.dependencies:
                dep_full, dep_ver_str = parse_dependency_string(dep_str)
                dep_key = dep_full.lower()
                if dep_key in visited:
                    continue
                dep_pkg = by_full.get(dep_key)
                if not dep_pkg:
                    if progress_cb:
                        progress_cb(f"Aviso: dependencia no encontrada: {dep_str}")
                    continue

                existing = current_mods.get(dep_key)
                if existing is not None:
                    req_tuple = _ver_tuple(dep_ver_str)
                    if existing.version_tuple >= req_tuple:
                        continue

                chosen_dep_ver: Optional[PackageVersion] = None
                if exact_dep_versions and dep_ver_str:
                    chosen_dep_ver = next(
                        (v for v in dep_pkg.versions if v.version_number == dep_ver_str),
                        None,
                    )
                if chosen_dep_ver is None:
                    chosen_dep_ver = dep_pkg.latest

                try:
                    self.install_package(
                        game=game,
                        profile_name=profile_name,
                        pkg=dep_pkg,
                        packages_index=packages_index,
                        version=chosen_dep_ver,
                        install_dependencies=True,
                        exact_dep_versions=exact_dep_versions,
                        progress_cb=progress_cb,
                        _visited=visited,
                    )
                except NotAModError as exc:  # A program, not a mod: the mod asked for still installs
                    if progress_cb:
                        progress_cb(f"Aviso: {exc}")
                current_mods = {
                    m.full_name.lower(): m
                    for m in self.storage.load_installed_mods(game.slug, profile_name)
                }

        if progress_cb:
            progress_cb(f"Descargando {pkg.name} v{target_ver.version_number}...")
        zip_path = self.client.download_package_zip(target_ver)

        if progress_cb:
            progress_cb(f"Instalando {pkg.name} v{target_ver.version_number}...")

        return self._install_zip_into_profile(
            game_slug=game.slug,
            loader_id=game.mod_loader,
            source="thunderstore",
            profile_name=profile_name,
            zip_path=zip_path,
            full_name=pkg.full_name,
            name=pkg.name,
            author=pkg.owner,
            version=target_ver.version_number,
            description=target_ver.description or pkg.description,
            website_url=target_ver.website_url or pkg.package_url,
            icon_url=target_ver.icon or pkg.icon,
            dependencies=list(target_ver.dependencies),
            is_local=False,
        )

    def _install_zip_into_profile(
        self,
        game_slug: str,
        profile_name: str,
        zip_path: Path,
        full_name: str,
        name: str,
        author: str,
        version: str,
        description: str = "",
        website_url: str = "",
        icon_url: str = "",
        dependencies: Optional[list[str]] = None,
        is_local: bool = False,
        loader_id: str = "bepinex",
        source: str = "",
        source_ref: str = "",
    ) -> list[InstalledMod]:
        loader = get_loader(loader_id)
        with zipfile.ZipFile(zip_path, "r") as zf:
            check_is_mod(name, zf.namelist())  # Before anything changes: a refused update keeps the installed one
        pdir = self.storage.profile_dir(game_slug, profile_name)
        mods = self.storage.load_installed_mods(game_slug, profile_name)

        existing = next((m for m in mods if m.full_name.lower() == full_name.lower()), None)
        was_enabled = True
        if existing:
            was_enabled = existing.enabled
            self._remove_mod_files(pdir, existing, keep_configs=True, others=[m for m in mods if m is not existing])
            mods = [m for m in mods if m.full_name.lower() != full_name.lower()]

        installed_files: list[str] = []
        with zipfile.ZipFile(zip_path, "r") as zf:
            namelist = zf.namelist()
            is_pack, pack_prefix = loader.detect_runtime_archive(full_name, namelist)

            for info in zf.infolist():
                if info.is_dir() or is_installer_file(info.filename):  # No game or loader reads an .msi
                    continue
                dest_rel = loader.map_archive_member(info.filename, full_name, is_pack, pack_prefix)
                if dest_rel is None:
                    continue
                dest_abs = pdir / dest_rel
                pdir_resolved = pdir.resolve()
                if pdir_resolved not in dest_abs.resolve().parents:
                    continue
                dest_abs.parent.mkdir(parents=True, exist_ok=True)

                rel_posix = dest_rel.as_posix()
                is_config_file = loader.is_config_path(rel_posix)
                if existing and is_config_file and dest_abs.exists():
                    installed_files.append(rel_posix)
                    continue

                with zf.open(info, "r") as src, dest_abs.open("wb") as dst:
                    shutil.copyfileobj(src, dst)

                unix_mode = (info.external_attr >> 16) & 0o777
                if unix_mode & 0o111 or dest_abs.suffix == ".sh":
                    try:
                        dest_abs.chmod(dest_abs.stat().st_mode | 0o755)
                    except OSError:
                        pass

                installed_files.append(rel_posix)

        if is_pack and loader.id.startswith("bepinex"):
            ov = self.storage.settings.get_game_override(game_slug)
            configure_bepinex_console(pdir, enable_console=ov.bepinex_console)

        new_mod = InstalledMod(
            full_name=full_name,
            name=name,
            author=author,
            version=version,
            enabled=True,
            description=description,
            website_url=website_url,
            icon_url=icon_url,
            dependencies=list(dependencies or []),
            installed_files=sorted(set(installed_files)),
            is_bepinex_pack=is_pack,
            is_local=is_local,
            installed_at=datetime.now(timezone.utc).isoformat(),
            source=source or ("local" if is_local else "thunderstore"),
            source_ref=source_ref,
            loader=loader.id,
        )
        mods.append(new_mod)
        mods.sort(key=lambda m: (0 if m.is_bepinex_pack else 1, m.full_name.lower()))
        self.storage.save_installed_mods(game_slug, profile_name, mods)

        if not was_enabled:
            mods = self.set_mod_enabled(game_slug, profile_name, full_name, False)
        return mods

    def remap_mods_for_loader(
        self, game: GameDef, loader_id: str, progress_cb: Optional[Callable[[str], None]] = None
    ) -> tuple[list[str], list[str]]:
        """After a game changes loader, reinstall the mods whose files were placed for the old one, so the new loader
        reads them (lovely needs lovely/Mods/<mod>/, BepInEx BepInEx/plugins/...). Every profile of the game.

        Only when the new loader `adopts_other_layouts` (lovely). Thunderstore mods come back from the downloaded zip
        (fetched again when it's no longer cached), keeping their version and enabled state. Returns (names moved,
        names left as they were: local files or errors)."""
        moved: list[str] = []
        left: list[str] = []
        if not get_loader(loader_id).adopts_other_layouts:
            return moved, left  # DLL mods built for another loader can't be moved: they keep their "won't load" mark
        index: Optional[list[ThunderstorePackage]] = None
        for profile in self.storage.list_profiles(game.slug):
            for mod in list(self.storage.load_installed_mods(game.slug, profile)):
                if not other_loader_name(mod.loader, loader_id):
                    continue
                zip_path = self.storage.downloads_cache_dir / f"{mod.full_name}-{mod.version}.zip"
                version = mod.version
                try:
                    if not zip_path.is_file() and mod.effective_source == "thunderstore":
                        if index is None:
                            index = self.client.get_packages(game)
                        pkg = next((p for p in index if p.full_name.lower() == mod.full_name.lower()), None)
                        ver = pkg and next((v for v in pkg.versions if v.version_number == mod.version), pkg.latest)
                        if ver is not None:
                            if progress_cb:
                                progress_cb(f"Descargando {mod.name} v{ver.version_number}...")
                            zip_path = self.client.download_package_zip(ver)
                            version = ver.version_number  # The latest, when that exact version is gone
                    if not zip_path.is_file():
                        left.append(mod.name)
                        continue
                    if progress_cb:
                        progress_cb(f"Reubicando {mod.name} para {get_loader(loader_id).display_name}...")
                    self._install_zip_into_profile(
                        game_slug=game.slug,
                        profile_name=profile,
                        zip_path=zip_path,
                        full_name=mod.full_name,
                        name=mod.name,
                        author=mod.author,
                        version=version,
                        description=mod.description,
                        website_url=mod.website_url,
                        icon_url=mod.icon_url,
                        dependencies=list(mod.dependencies),
                        is_local=mod.is_local,
                        loader_id=loader_id,
                        source=mod.effective_source,
                        source_ref=mod.source_ref,
                    )
                    if mod.name not in moved:
                        moved.append(mod.name)
                except Exception:  # Offline, a broken zip...: the mod stays, marked "for <loader>" in the list
                    left.append(mod.name)
        return moved, [n for n in dict.fromkeys(left) if n not in moved]

    def install_local_mod(
        self, game_slug: str, profile_name: str, file_path: str | Path, loader_id: str = "bepinex"
    ) -> tuple[InstalledMod, list[InstalledMod]]:
        src = Path(file_path)
        if not src.is_file():
            raise FileNotFoundError(f"Archivo no encontrado: {src}")

        suffix = src.suffix.lower()
        if suffix in ARCHIVE_SUFFIXES:
            # .7z and .rar are opened as a temporary .zip (removed afterwards)
            with zip_view(src, self.storage.cache_dir / "archives") as zsrc:
                author = "Local"
                mod_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", src.stem)
                version = "1.0.0"
                description = f"Mod local importado desde {src.name}"
                website_url = ""
                dependencies: list[str] = []

                with zipfile.ZipFile(zsrc, "r") as zf:
                    manifest_entry = next(
                        (n for n in zf.namelist() if n.replace("\\", "/").lower() == "manifest.json"),
                        None,
                    )
                    if manifest_entry:
                        try:
                            mdata = json.loads(
                                zf.read(manifest_entry).decode("utf-8-sig", errors="replace")
                            )
                            if mdata.get("name"):
                                mod_name = str(mdata["name"])
                            if mdata.get("author"):
                                author = str(mdata["author"])
                            if mdata.get("version_number"):
                                version = str(mdata["version_number"])
                            if mdata.get("description"):
                                description = str(mdata["description"])
                            if mdata.get("website_url"):
                                website_url = str(mdata["website_url"])
                            if isinstance(mdata.get("dependencies"), list):
                                dependencies = [str(d) for d in mdata["dependencies"]]
                        except (json.JSONDecodeError, KeyError, ValueError):
                            pass

                full_name = f"{author}-{mod_name}"
                mods = self._install_zip_into_profile(
                    game_slug=game_slug,
                    profile_name=profile_name,
                    zip_path=zsrc,
                    full_name=full_name,
                    name=mod_name,
                    author=author,
                    version=version,
                    description=description,
                    website_url=website_url,
                    dependencies=dependencies,
                    is_local=True,
                    loader_id=loader_id,
                    source="local",
                )
                installed = next(m for m in mods if m.full_name == full_name)
                return installed, mods

        elif suffix == ".dll":
            mod_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", src.stem)
            return self.install_single_file(
                game_slug=game_slug,
                profile_name=profile_name,
                src_file=src,
                file_name=src.name,
                full_name=f"Local-{mod_name}",
                name=mod_name,
                author="Local",
                version="1.0.0",
                description=f"Plugin DLL local ({src.name})",
                loader_id=loader_id,
                source="local",
                is_local=True,
            )
        else:
            raise ValueError("Solo se pueden importar mods en .zip, .7z, .rar o .dll.")

    def install_single_file(
        self,
        game_slug: str,
        profile_name: str,
        src_file: Path,
        file_name: str,
        full_name: str,
        name: str,
        author: str,
        version: str,
        description: str = "",
        website_url: str = "",
        dependencies: Optional[list[str]] = None,
        loader_id: str = "bepinex",
        source: str = "",
        source_ref: str = "",
        is_local: bool = False,
    ) -> tuple[InstalledMod, list[InstalledMod]]:
        """Install a mod that is a single file (e.g. a .dll) where the game's loader expects it."""
        check_is_mod(name, [file_name])
        loader = get_loader(loader_id)
        dest_rel = loader.map_local_file(full_name, file_name)
        if dest_rel is None:
            raise ValueError(f"{loader.display_name} no admite instalar {file_name} directamente.")
        pdir = self.storage.profile_dir(game_slug, profile_name)
        mods = self.storage.load_installed_mods(game_slug, profile_name)
        existing = next((m for m in mods if m.full_name.lower() == full_name.lower()), None)
        was_enabled = existing.enabled if existing else True
        if existing:
            self._remove_mod_files(pdir, existing, keep_configs=True, others=[m for m in mods if m is not existing])
            mods = [m for m in mods if m.full_name.lower() != full_name.lower()]

        dest_abs = pdir / dest_rel
        dest_abs.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dest_abs)

        new_mod = InstalledMod(
            full_name=full_name,
            name=name,
            author=author,
            version=version,
            enabled=True,
            description=description,
            website_url=website_url,
            dependencies=list(dependencies or []),
            installed_files=[dest_rel.as_posix()],
            is_local=is_local,
            installed_at=datetime.now(timezone.utc).isoformat(),
            source=source or ("local" if is_local else ""),
            source_ref=source_ref,
            loader=loader.id,
        )
        mods.append(new_mod)
        mods.sort(key=lambda m: (0 if m.is_bepinex_pack else 1, m.full_name.lower()))
        self.storage.save_installed_mods(game_slug, profile_name, mods)
        if not was_enabled:
            mods = self.set_mod_enabled(game_slug, profile_name, full_name, False)
        return new_mod, mods

    def set_mod_enabled(
        self, game_slug: str, profile_name: str, full_name: str, enabled: bool
    ) -> list[InstalledMod]:
        pdir = self.storage.profile_dir(game_slug, profile_name)
        mods = self.storage.load_installed_mods(game_slug, profile_name)

        for mod in mods:
            if mod.full_name.lower() != full_name.lower():
                continue
            if mod.enabled == enabled:
                return mods

            if not mod.is_bepinex_pack:
                updated_files: list[str] = []
                for rel in mod.installed_files:
                    abs_path = pdir / rel
                    low = rel.lower()
                    if not enabled:
                        if low.endswith(".dll") and abs_path.is_file():
                            old_rel = rel + ".old"
                            abs_path.replace(pdir / old_rel)
                            updated_files.append(old_rel)
                        else:
                            updated_files.append(rel)
                    else:
                        if low.endswith(".dll.old") and abs_path.is_file():
                            active_rel = rel[:-4]
                            abs_path.replace(pdir / active_rel)
                            updated_files.append(active_rel)
                        elif low.endswith(".dll") and not abs_path.exists():
                            old_abs = pdir / (rel + ".old")
                            if old_abs.is_file():
                                old_abs.replace(abs_path)
                            updated_files.append(rel)
                        else:
                            updated_files.append(rel)
                mod.installed_files = updated_files
                # lovely (Balatro) mods are Lua, not DLLs: lovely and Steamodded skip a folder with .lovelyignore
                set_lovely_mod_ignored(pdir, mod.installed_files, ignored=not enabled)

            mod.enabled = enabled
            break

        self.storage.save_installed_mods(game_slug, profile_name, mods)
        return mods

    def set_all_mods_enabled(
        self, game_slug: str, profile_name: str, enabled: bool
    ) -> list[InstalledMod]:
        mods = self.storage.load_installed_mods(game_slug, profile_name)
        for m in list(mods):
            if m.is_bepinex_pack:
                continue
            mods = self.set_mod_enabled(game_slug, profile_name, m.full_name, enabled)
        return mods

    def uninstall_mod(
        self,
        game_slug: str,
        profile_name: str,
        full_name: str,
        keep_configs: bool = True,
    ) -> list[InstalledMod]:
        pdir = self.storage.profile_dir(game_slug, profile_name)
        mods = self.storage.load_installed_mods(game_slug, profile_name)
        target = next((m for m in mods if m.full_name.lower() == full_name.lower()), None)
        if not target:
            return mods

        self._remove_mod_files(pdir, target, keep_configs=keep_configs, others=[m for m in mods if m is not target])
        mods = [m for m in mods if m.full_name.lower() != full_name.lower()]
        self.storage.save_installed_mods(game_slug, profile_name, mods)
        return mods

    def _remove_mod_files(
        self, pdir: Path, mod: InstalledMod, keep_configs: bool = True, others: Iterable[InstalledMod] = ()
    ) -> None:
        loader = get_loader(mod.loader)
        # Files another installed mod also put there stay: a Nexus mod that bundles BepInEx (or the loader
        # uploaded to Nexus) shares BepInEx/core with the profile's BepInExPack
        shared = {rel.lower() for other in others for rel in other.installed_files}
        dirs_to_prune: set[Path] = set()
        for rel in mod.installed_files:
            if keep_configs and loader.is_config_path(rel):
                continue
            if rel.lower() in shared:
                continue
            for candidate in (pdir / rel, pdir / (rel + ".old")):
                if candidate.is_file() or candidate.is_symlink():
                    try:
                        candidate.unlink()
                        dirs_to_prune.add(candidate.parent)
                    except OSError:
                        pass

        if not mod.is_bepinex_pack:
            for owned in loader.mod_owned_dirs(mod.full_name):
                mod_folder = pdir / owned
                if mod_folder.is_dir():
                    shutil.rmtree(mod_folder, ignore_errors=True)

        protected = {(pdir / d).resolve() for d in loader.protected_dirs()}
        for d in sorted(dirs_to_prune, key=lambda p: len(p.parts), reverse=True):
            cur = d
            while cur.is_dir():
                try:
                    if cur.resolve() in protected:
                        break
                    if not any(cur.iterdir()):
                        cur.rmdir()
                        cur = cur.parent
                    else:
                        break
                except OSError:
                    break

    @staticmethod
    def find_available_updates(
        installed_mods: list[InstalledMod], packages: list[ThunderstorePackage]
    ) -> dict[str, PackageVersion]:
        by_full = {p.full_name.lower(): p for p in packages}
        updates: dict[str, PackageVersion] = {}
        for mod in installed_mods:
            if mod.is_local or mod.effective_source != "thunderstore":
                continue
            pkg = by_full.get(mod.full_name.lower())
            if not pkg or not pkg.versions:
                continue
            if pkg.latest.version_tuple > mod.version_tuple:
                updates[mod.full_name] = pkg.latest
        return updates

    def export_profile_r2z(self, game_slug: str, profile_name: str) -> bytes:
        pdir = self.storage.profile_dir(game_slug, profile_name)
        mods = self.storage.load_installed_mods(game_slug, profile_name)

        r2x_mods = []
        for m in mods:
            if m.is_local:
                continue
            vt = m.version_tuple
            r2x_mods.append(
                {
                    "name": m.full_name,
                    "version": {"major": vt[0], "minor": vt[1], "patch": vt[2]},
                    "enabled": bool(m.enabled),
                }
            )

        export_doc = {"profileName": profile_name, "mods": r2x_mods}
        yaml_text = yaml.safe_dump(export_doc, sort_keys=False, allow_unicode=True)

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("export.r2x", yaml_text.encode("utf-8"))
            cfg_dir = pdir / "BepInEx" / "config"
            if cfg_dir.is_dir():
                for cfg_file in cfg_dir.rglob("*"):
                    if cfg_file.is_file():
                        rel = cfg_file.relative_to(cfg_dir).as_posix()
                        zf.write(cfg_file, arcname=f"config/{rel}")

        return buf.getvalue()

    def import_profile_r2z(
        self,
        game: GameDef,
        r2z_bytes: bytes,
        packages_index: list[ThunderstorePackage],
        target_profile_name: Optional[str] = None,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> tuple[str, int, list[str]]:
        warnings: list[str] = []
        with zipfile.ZipFile(io.BytesIO(r2z_bytes), "r") as zf:
            r2x_name = next(
                (n for n in zf.namelist() if n.lower().endswith("export.r2x")), None
            )
            if not r2x_name:
                raise ValueError("El archivo de perfil no contiene 'export.r2x'.")
            r2x_data = yaml.safe_load(zf.read(r2x_name).decode("utf-8", errors="replace")) or {}

            suggested_name = target_profile_name or str(r2x_data.get("profileName") or "Importado")
            # Ensure unique name if already exists
            existing = set(self.storage.list_profiles(game.slug))
            final_name = self.storage.sanitize_profile_name(suggested_name)
            if final_name in existing and not target_profile_name:
                idx = 2
                while f"{final_name}_{idx}" in existing:
                    idx += 1
                final_name = f"{final_name}_{idx}"

            profile_name = self.storage.create_profile(game.slug, final_name)
            pdir = self.storage.profile_dir(game.slug, profile_name)

            by_full = {p.full_name.lower(): p for p in packages_index}
            mod_entries = r2x_data.get("mods") or []
            installed_count = 0

            for idx, entry in enumerate(mod_entries, start=1):
                if not isinstance(entry, dict):
                    continue
                mod_full = str(entry.get("name", "")).strip()
                if not mod_full:
                    continue
                ver_obj = entry.get("version") or {}
                ver_str = ""
                if isinstance(ver_obj, dict):
                    ver_str = (
                        f"{ver_obj.get('major', 0)}."
                        f"{ver_obj.get('minor', 0)}."
                        f"{ver_obj.get('patch', 0)}"
                    )
                enabled = bool(entry.get("enabled", True))

                pkg = by_full.get(mod_full.lower())
                if not pkg:
                    warnings.append(f"Mod no encontrado en Thunderstore: {mod_full}")
                    continue

                chosen_ver = next(
                    (v for v in pkg.versions if v.version_number == ver_str),
                    pkg.latest,
                )
                if progress_cb:
                    progress_cb(
                        f"[{idx}/{len(mod_entries)}] Instalando {pkg.name} v{chosen_ver.version_number}..."
                    )
                try:
                    self.install_package(
                        game=game,
                        profile_name=profile_name,
                        pkg=pkg,
                        packages_index=packages_index,
                        version=chosen_ver,
                        install_dependencies=False,
                        progress_cb=progress_cb,
                    )
                    if not enabled:
                        self.set_mod_enabled(game.slug, profile_name, pkg.full_name, False)
                    installed_count += 1
                except Exception as exc:
                    warnings.append(f"Error al instalar {mod_full}: {exc}")

            cfg_root = pdir / "BepInEx" / "config"
            cfg_root.mkdir(parents=True, exist_ok=True)
            for info in zf.infolist():
                if info.is_dir():
                    continue
                norm = info.filename.replace("\\", "/").lstrip("/")
                if norm.lower().startswith("config/"):
                    sub = norm[len("config/") :]
                    parts = tuple(p for p in sub.split("/") if p)
                    if not _is_safe_relpath(parts):
                        continue
                    dest = cfg_root / Path(*parts)
                    if cfg_root.resolve() not in dest.resolve().parents:
                        continue
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, dest.open("wb") as dst:
                        shutil.copyfileobj(src, dst)

            ov = self.storage.settings.get_game_override(game.slug)
            configure_bepinex_console(pdir, enable_console=ov.bepinex_console)

        return profile_name, installed_count, warnings


def _ver_tuple(ver_str: str) -> tuple[int, ...]:
    parts = []
    for p in ver_str.split("."):
        try:
            parts.append(int(p))
        except ValueError:
            parts.append(0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)
