"""Linux system, Steam (Snap / Native / Flatpak), Proton, Wine, and standalone local game detection."""

from __future__ import annotations

import os
import platform
import re
import shutil
from pathlib import Path
from typing import Any, Optional

from ..games_catalog import match_builtin_game, slugify
from ..models import GameDef, SteamInstallation, SystemInfo
from .vdf_parser import load_vdf_file, read_steam_userdata_stats

NON_GAME_APPIDS = {
    "228980",   # Steamworks Common Redistributables
    "1070560",  # Steam Linux Runtime 1.0
    "1391110",  # Steam Linux Runtime 2.0 (soldier)
    "1628350",  # Steam Linux Runtime 3.0 (sniper)
    "4183110",  # Steam Linux Runtime 4.0
    "1493710",  # Proton Experimental
    "2180100",  # Proton Hotfix
    "2348590",  # Proton EasyAntiCheat Runtime
    "1161040",  # Proton BattlEye Runtime
}

NON_GAME_NAME_PREFIXES = (
    "proton ",
    "steam linux runtime",
    "steamworks common",
)

IGNORED_EXE_KEYWORDS = (
    "unitycrashhandler",
    "crashhandler",
    "crashreport",
    "unins000",
    "uninstall",
    "dxsetup",
    "vc_redist",
    "vcredist",
    "dotnetfx",
    "ue4prereq",
    "ueprereq",
    "bepinex",
)


def _read_os_release() -> dict[str, str]:
    info: dict[str, str] = {}
    p = Path("/etc/os-release")
    if not p.is_file():
        return info
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        info[k.strip()] = v.strip().strip('"').strip("'")
    return info


def _parse_steam_libraries(steam_root: Path) -> list[str]:
    libraries: list[str] = []
    seen: set[str] = set()

    def add_lib(candidate: Path) -> None:
        try:
            resolved = str(candidate.resolve())
        except OSError:
            resolved = str(candidate)
        if candidate.is_dir() and resolved not in seen:
            seen.add(resolved)
            libraries.append(str(candidate))

    add_lib(steam_root)
    vdf_path = steam_root / "steamapps" / "libraryfolders.vdf"
    if not vdf_path.is_file():
        vdf_path = steam_root / "config" / "libraryfolders.vdf"
    if vdf_path.is_file():
        data = load_vdf_file(vdf_path)
        root_block = data.get("libraryfolders") or data.get("LibraryFolders") or {}
        if isinstance(root_block, dict):
            for val in root_block.values():
                if isinstance(val, dict) and "path" in val:
                    add_lib(Path(val["path"]))
                elif isinstance(val, str) and val.startswith("/"):
                    add_lib(Path(val))
    return libraries


def _discover_proton_versions(steam_root: Path, library_paths: list[str]) -> dict[str, str]:
    protons: dict[str, str] = {}
    search_dirs: list[Path] = []

    for lib in library_paths:
        search_dirs.append(Path(lib) / "steamapps" / "common")
    search_dirs.append(steam_root / "compatibilitytools.d")
    search_dirs.append(Path.home() / ".steam" / "root" / "compatibilitytools.d")
    search_dirs.append(Path.home() / ".local" / "share" / "Steam" / "compatibilitytools.d")
    search_dirs.append(
        Path.home() / "snap" / "steam" / "common" / ".local" / "share" / "Steam" / "compatibilitytools.d"
    )

    seen_dirs: set[str] = set()
    for base in search_dirs:
        if not base.is_dir():
            continue
        try:
            real_base = str(base.resolve())
        except OSError:
            real_base = str(base)
        if real_base in seen_dirs:
            continue
        seen_dirs.add(real_base)

        try:
            entries = sorted(base.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir():
                continue
            proton_bin = entry / "proton"
            if proton_bin.is_file():
                protons[entry.name] = str(proton_bin)

    return protons


def _detect_steam_installations() -> list[SteamInstallation]:
    home = Path.home()
    candidates = [
        (
            "snap",
            home / "snap" / "steam" / "common" / ".local" / "share" / "Steam",
            "/snap/bin/steam" if Path("/snap/bin/steam").exists() else (shutil.which("steam") or "/snap/bin/steam"),
        ),
        (
            "native",
            home / ".local" / "share" / "Steam",
            shutil.which("steam") or "/usr/bin/steam",
        ),
        (
            "native",
            home / ".steam" / "steam",
            shutil.which("steam") or "/usr/bin/steam",
        ),
        (
            "flatpak",
            home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
            "flatpak run com.valvesoftware.Steam",
        ),
    ]

    installs: list[SteamInstallation] = []
    seen_roots: set[str] = set()

    for kind, root, exe in candidates:
        if not root.is_dir() or not (root / "steamapps").is_dir():
            continue
        try:
            real_root = str(root.resolve())
        except OSError:
            real_root = str(root)
        if real_root in seen_roots:
            continue
        seen_roots.add(real_root)

        if kind == "snap":
            exe_cmd = "/snap/bin/steam" if Path("/snap/bin/steam").exists() else (exe or "steam")
        elif kind == "flatpak":
            exe_cmd = "flatpak run com.valvesoftware.Steam"
        else:
            exe_cmd = exe or shutil.which("steam") or "/usr/bin/steam"

        libs = _parse_steam_libraries(root)
        protons = _discover_proton_versions(root, libs)
        installs.append(
            SteamInstallation(
                kind=kind,
                root_path=str(root),
                executable=exe_cmd,
                library_paths=libs,
                proton_versions=protons,
            )
        )

    return installs


def detect_system() -> SystemInfo:
    """Inspect the running Linux machine and return rich SystemInfo."""
    os_rel = _read_os_release()
    uname = platform.uname()
    steam_installs = _detect_steam_installations()

    primary: Optional[SteamInstallation] = None
    if steam_installs:
        def score_install(inst: SteamInstallation) -> int:
            count = 0
            for lib in inst.library_paths:
                sa = Path(lib) / "steamapps"
                if sa.is_dir():
                    count += len(list(sa.glob("appmanifest_*.acf")))
            return count

        primary = max(steam_installs, key=score_install)

    is_snap = primary is not None and primary.kind == "snap"
    is_flatpak = primary is not None and primary.kind == "flatpak"

    home = Path.home()
    if is_snap:
        recommended_data = str(home / "snap" / "steam" / "common" / "ATLauncher")
    elif is_flatpak:
        recommended_data = str(
            home / ".var" / "app" / "com.valvesoftware.Steam" / "data" / "ATLauncher"
        )
    else:
        xdg_data = os.environ.get("XDG_DATA_HOME") or str(home / ".local" / "share")
        recommended_data = str(Path(xdg_data) / "ATLauncher")

    wine_bin = shutil.which("wine") or shutil.which("wine64")

    return SystemInfo(
        os_name=os_rel.get("PRETTY_NAME") or f"{uname.system} {uname.release}",
        distro_id=os_rel.get("ID", "linux"),
        kernel=f"{uname.system} {uname.release}",
        arch=uname.machine,
        desktop_env=os.environ.get("XDG_CURRENT_DESKTOP", "Linux Desktop"),
        session_type=(os.environ.get("XDG_SESSION_TYPE", "wayland") or "wayland").upper(),
        steam_installs=steam_installs,
        primary_steam=primary,
        recommended_data_dir=recommended_data,
        is_snap_steam=is_snap,
        is_flatpak_steam=is_flatpak,
        wine_executable=wine_bin,
    )


def discover_appid_in_game_folder(folder: Path) -> Optional[str]:
    """Check standard Steamworks `steam_appid.txt` files in a local game directory for artwork metadata lookup."""
    if not folder.is_dir():
        return None
    candidates = [
        folder / "steam_appid.txt",
        folder / "steam_settings" / "steam_appid.txt",
    ]
    for sub in ("Plugins", "x86_64"):
        for p in folder.glob(f"*_Data/{sub}/steam_appid.txt"):
            candidates.append(p)
        for p in folder.glob(f"*_Data/{sub}/steam_settings/steam_appid.txt"):
            candidates.append(p)

    for c in candidates:
        if c.is_file():
            try:
                txt = c.read_text(encoding="utf-8", errors="ignore").strip()
                m = re.search(r"\b(\d{3,10})\b", txt)
                if m and m.group(1) != "480":
                    return m.group(1)
            except OSError:
                pass
    return None


def _is_ignored_exe(path: Path) -> bool:
    low = path.name.lower()
    return any(kw in low for kw in IGNORED_EXE_KEYWORDS)


def find_game_executable(install_dir: str | Path, game: Optional[GameDef] = None) -> Optional[Path]:
    """Find the primary game executable inside install_dir."""
    if game and game.exe_path:
        ep = Path(game.exe_path)
        if ep.is_file():
            return ep

    root = Path(install_dir)
    if not root.is_dir():
        return None

    if game:
        for name in game.exe_names:
            candidate = root / name
            if candidate.is_file():
                return candidate

    # Look for executable matching `<Name>_Data` Unity folder!
    for data_dir in sorted(root.glob("*_Data")):
        if data_dir.is_dir():
            stem = data_dir.name[: -len("_Data")]
            for ext in (".exe", ".x86_64", ""):
                cand = root / f"{stem}{ext}"
                if cand.is_file() and not _is_ignored_exe(cand):
                    return cand

    # Fallback: top-level .exe, .x86_64, .AppImage, .sh
    for pattern in ("*.exe", "*.x86_64", "*.AppImage", "*.sh"):
        candidates = [p for p in sorted(root.glob(pattern)) if p.is_file() and not _is_ignored_exe(p)]
        if candidates:
            # Prefer largest executable (usually the actual game binary vs tiny launcher stubs)
            candidates.sort(key=lambda p: p.stat().st_size, reverse=True)
            return candidates[0]

    # One or two directory levels deep: first match nested `<Name>_Data` Unity builds (e.g. How to Fish/How to Fish/)
    for data_pattern in ("*/*_Data", "*/*/*_Data"):
        for data_dir in sorted(root.glob(data_pattern)):
            if data_dir.is_dir():
                stem = data_dir.name[: -len("_Data")]
                parent = data_dir.parent
                for ext in (".exe", ".x86_64", ""):
                    cand = parent / f"{stem}{ext}"
                    if cand.is_file() and not _is_ignored_exe(cand):
                        return cand

    if game:
        for name in game.exe_names:
            for cand in sorted(root.glob(f"*/{name}")):
                if cand.is_file():
                    return cand

    # Fallback one or two directory levels deep (e.g. Binaries/Win64/*.exe or nested Linux builds)
    sub_exes = [
        p for p in (
            list(root.glob("*/*.exe"))
            + list(root.glob("*/*/*.exe"))
            + list(root.glob("*/*.x86_64"))
        )
        if p.is_file() and not _is_ignored_exe(p)
    ]
    if sub_exes:
        sub_exes.sort(key=lambda p: p.stat().st_size, reverse=True)
        return sub_exes[0]

    # Executable ELF files in root
    for p in sorted(root.iterdir()):
        if p.is_file() and os.access(p, os.X_OK) and not p.suffix and not _is_ignored_exe(p):
            try:
                with p.open("rb") as fh:
                    if fh.read(4) == b"\x7fELF":
                        return p
            except OSError:
                pass

    return None


def check_is_windows_executable(exe_path: Optional[Path], install_dir: Optional[Path], game: GameDef) -> bool:
    if game.runner == "native":
        return False
    if game.runner in ("proton", "wine"):
        return True
    if exe_path and exe_path.is_file():
        low = exe_path.name.lower()
        if low.endswith(".exe"):
            return True
        if low.endswith((".x86_64", ".x86", ".appimage", ".sh")):
            return False
        try:
            with exe_path.open("rb") as fh:
                magic = fh.read(4)
                if magic[:2] == b"MZ":
                    return True
                if magic == b"\x7fELF":
                    return False
        except OSError:
            pass
    if install_dir and install_dir.is_dir():
        for exe in game.exe_names:
            p = install_dir / exe
            if p.is_file():
                return exe.lower().endswith(".exe")
        has_exe = any(not _is_ignored_exe(p) for p in install_dir.glob("*.exe"))
        has_linux = any(install_dir.glob("*.x86_64"))
        if has_linux and not has_exe:
            return False
    return True


def inspect_local_game_target(target_path: str) -> dict[str, Any]:
    """
    Inspect a user-selected executable or folder for a standalone / local game.
    Returns auto-detected metadata for the Add Game modal.
    """
    p = Path(target_path).expanduser()
    if not p.exists():
        raise FileNotFoundError(f"Path does not exist: {target_path}")

    if p.is_file():
        exe_path = p
        install_dir = p.parent
        if install_dir.name.lower() in ("win64", "win32", "binaries") and install_dir.parent.name.lower() == "binaries":
            install_dir = install_dir.parent.parent
    else:
        install_dir = p
        exe_path = find_game_executable(install_dir, None)

    raw_title = install_dir.name
    if exe_path and raw_title.lower() in ("game", "games", "downloads", "desktop", "bin", "win64"):
        raw_title = exe_path.stem

    # Strip common version, platform, and build suffixes from folder names (e.g. "Sample.Game.v1.2.0-Win64")
    clean_title = re.sub(r"[\._]+", " ", raw_title)
    clean_title = re.sub(
        r"\b(v?\d+(?:\.\d+)+|build\s*\d+|gog|itch|drmfree|standalone|portable|win64|win32|linux|x64|x86_64)\b.*$",
        "",
        clean_title,
        flags=re.IGNORECASE,
    ).strip(" -_[]()")
    if not clean_title:
        clean_title = exe_path.stem if exe_path else install_dir.name

    folder_appid = discover_appid_in_game_folder(install_dir)
    matched = match_builtin_game(
        name=clean_title,
        exe_name=exe_path.name if exe_path else "",
        appid=folder_appid or "",
    )

    is_win = True
    if exe_path:
        low = exe_path.name.lower()
        if low.endswith((".x86_64", ".x86", ".appimage", ".sh")):
            is_win = False
        elif not low.endswith(".exe"):
            try:
                with exe_path.open("rb") as fh:
                    if fh.read(4) == b"\x7fELF":
                        is_win = False
            except OSError:
                pass

    # Look for local cover image in game folder
    local_cover = ""
    for pat in ("cover.*", "poster.*", "capsule.*", "folder.*", "icon.*"):
        for img in install_dir.glob(pat):
            if img.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                local_cover = str(img)
                break
        if local_cover:
            break

    return {
        "name": matched.name if matched else clean_title,
        "install_dir": str(install_dir),
        "exe_path": str(exe_path) if exe_path else "",
        "exe_name": exe_path.name if exe_path else "",
        "is_windows": is_win,
        "runner": "proton" if is_win else "native",
        "thunderstore_slug": matched.thunderstore_slug if matched else "",
        "bepinex_pack_name": matched.bepinex_pack_name if matched else "BepInEx-BepInExPack",
        "artwork_appid": (matched.artwork_appid if matched else None) or folder_appid or "",
        "local_cover_path": local_cover,
        "matched_community": matched.name if matched else "",
    }


def detect_and_hydrate_games(
    system: SystemInfo,
    games: list[GameDef],
    overrides_map: dict[str, Any],
    compatdata_root: Path,
) -> list[GameDef]:
    """
    Scan all Steam libraries (including extra installed Steam games not in built-in catalog)
    and hydrate all standalone / local games with their isolated Proton prefixes & paths.
    """
    found_by_appid: dict[str, dict[str, Any]] = {}
    found_by_folder: dict[str, dict[str, Any]] = {}
    userdata_stats: dict[str, dict[str, int]] = {}

    for inst in system.steam_installs:
        inst_stats = read_steam_userdata_stats(inst.root_path)
        for aid, st in inst_stats.items():
            prev = userdata_stats.get(aid, {"playtime_minutes": 0, "last_played": 0})
            userdata_stats[aid] = {
                "playtime_minutes": max(prev["playtime_minutes"], st["playtime_minutes"]),
                "last_played": max(prev["last_played"], st["last_played"]),
            }

        for lib in inst.library_paths:
            steamapps = Path(lib) / "steamapps"
            if not steamapps.is_dir():
                continue
            for manifest in steamapps.glob("appmanifest_*.acf"):
                data = load_vdf_file(manifest)
                state = data.get("AppState") or {}
                if not isinstance(state, dict):
                    continue
                appid = str(state.get("appid", "")).strip()
                installdir_name = str(state.get("installdir", "")).strip()
                gname = str(state.get("name", installdir_name)).strip()
                if not appid or not installdir_name:
                    continue
                if appid in NON_GAME_APPIDS or any(gname.lower().startswith(p) for p in NON_GAME_NAME_PREFIXES):
                    continue
                full_install = steamapps / "common" / installdir_name
                if not full_install.is_dir():
                    continue
                compat_dir = steamapps / "compatdata" / appid
                record = {
                    "appid": appid,
                    "name": gname,
                    "installdir_name": installdir_name,
                    "install_dir": str(full_install),
                    "compatdata_dir": str(compat_dir),
                    "steam_kind": inst.kind,
                    "steam_root": inst.root_path,
                }
                found_by_appid[appid] = record
                found_by_folder[installdir_name.lower()] = record

    matched_steam_appids: set[str] = set()

    for game in games:
        ov = overrides_map.get(game.slug)
        ov_dir = (ov.game_dir if ov else "") or ""
        ov_exe = (ov.exe_path if ov else "") or game.exe_path

        if game.is_standalone_local:
            # Standalone / Local game: use isolated ATLauncher compatdata prefix
            gdir_str = ov_dir or game.detected_install_dir or (str(Path(ov_exe).parent) if ov_exe else "")
            gdir = Path(gdir_str) if gdir_str else None
            exe_p = Path(ov_exe) if ov_exe and Path(ov_exe).is_file() else (find_game_executable(gdir, game) if gdir and gdir.is_dir() else None)
            if exe_p:
                game.exe_path = str(exe_p)
            game.origin = "local"
            game.is_local_only = True
            game.detected_install_dir = str(gdir) if (gdir and gdir.is_dir()) else None
            game.is_installed = bool(game.detected_install_dir or (exe_p and exe_p.is_file()))
            game.detected_steam_kind = "local"
            game.detected_compatdata_dir = str(compatdata_root / game.slug)
            game.is_windows_game = check_is_windows_executable(exe_p, gdir, game)
            if gdir and not game.artwork_appid:
                discovered = discover_appid_in_game_folder(gdir)
                if discovered:
                    game.artwork_appid = discovered
            continue

        # Standard Steam / Catalog game
        rec = None
        if game.steam_appid and game.steam_appid in found_by_appid:
            rec = found_by_appid[game.steam_appid]
        elif game.steam_folder_name and game.steam_folder_name.lower() in found_by_folder:
            rec = found_by_folder[game.steam_folder_name.lower()]

        if rec:
            matched_steam_appids.add(rec["appid"])
            install_path = Path(ov_dir) if (ov_dir and Path(ov_dir).is_dir()) else Path(rec["install_dir"])
            exe_p = find_game_executable(install_path, game)
            game.detected_install_dir = str(install_path)
            game.detected_compatdata_dir = rec["compatdata_dir"]
            game.detected_steam_kind = rec["steam_kind"]
            game.is_installed = True
            game.origin = "steam"
            game.is_windows_game = check_is_windows_executable(exe_p, install_path, game)
            if not game.steam_appid:
                game.steam_appid = rec["appid"]
            if not game.artwork_appid:
                game.artwork_appid = rec["appid"]
            st = userdata_stats.get(rec["appid"])
            if st:
                game.steam_playtime_minutes = st["playtime_minutes"]
                game.steam_last_played = st["last_played"]
        elif ov_dir and Path(ov_dir).is_dir():
            install_path = Path(ov_dir)
            exe_p = find_game_executable(install_path, game)
            game.detected_install_dir = str(install_path)
            game.detected_compatdata_dir = str(compatdata_root / game.slug)
            game.detected_steam_kind = "local"
            game.is_installed = True
            game.is_windows_game = check_is_windows_executable(exe_p, install_path, game)
        else:
            game.detected_install_dir = None
            game.detected_compatdata_dir = None
            game.detected_steam_kind = None
            game.is_installed = False
            if game.steam_appid and game.steam_appid in userdata_stats:
                st = userdata_stats[game.steam_appid]
                game.steam_playtime_minutes = st["playtime_minutes"]
                game.steam_last_played = st["last_played"]

    # Also auto-include any other installed Steam games on the user's PC (e.g. "How to Fish")!
    existing_slugs = {g.slug for g in games}
    for appid, rec in sorted(found_by_appid.items(), key=lambda kv: kv[1]["name"].lower()):
        if appid in matched_steam_appids:
            continue
        base_slug = slugify(rec["name"])
        slug = base_slug if base_slug not in existing_slugs else f"{base_slug}-{appid}"
        existing_slugs.add(slug)
        install_path = Path(rec["install_dir"])
        st = userdata_stats.get(appid, {"playtime_minutes": 0, "last_played": 0})
        extra_game = GameDef(
            slug=slug,
            name=rec["name"],
            thunderstore_slug="",
            steam_appid=appid,
            artwork_appid=appid,
            steam_folder_name=rec["installdir_name"],
            mod_loader="bepinex",
            origin="steam",
            detected_install_dir=rec["install_dir"],
            detected_compatdata_dir=rec["compatdata_dir"],
            detected_steam_kind=rec["steam_kind"],
            is_installed=True,
            steam_playtime_minutes=st["playtime_minutes"],
            steam_last_played=st["last_played"],
        )
        exe_p = find_game_executable(install_path, extra_game)
        extra_game.is_windows_game = check_is_windows_executable(exe_p, install_path, extra_game)
        games.append(extra_game)

    return games
