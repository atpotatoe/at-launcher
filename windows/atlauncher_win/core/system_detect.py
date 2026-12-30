"""Windows 10/11 OS, Registry Steam (HKCU/HKLM), Multi-Drive SteamLibrary, and standalone local .exe detection."""

from __future__ import annotations

import os
import platform
import re
import string
import sys
from pathlib import Path
from typing import Any, Optional

from ..games_catalog import match_builtin_game, slugify
from ..models import GameDef, SteamInstallation, SystemInfo
from .vdf_parser import load_vdf_file, read_steam_userdata_stats

NON_GAME_APPIDS = {
    "228980",   # Steamworks Common Redistributables
    "250820",   # SteamVR
}

NON_GAME_NAME_PREFIXES = (
    "steamworks common",
    "proton ",
    "steam linux runtime",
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
    "ndp4",
)


def _detect_windows_version() -> tuple[str, str]:
    """Accurately distinguish Windows 11 (build >= 22000) vs Windows 10 using Win32 build & Registry."""
    if sys.platform != "win32":
        uname = platform.uname()
        return f"Windows (Simulación en {uname.system})", uname.release

    ver = sys.getwindowsversion()
    build = ver.build
    base_name = "Windows 11" if build >= 22000 else f"Windows {platform.release()}"
    display_ver = ""

    try:
        import winreg  # type: ignore[import-not-found]

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows NT\CurrentVersion",
        ) as key:
            try:
                prod_name, _ = winreg.QueryValueEx(key, "ProductName")
                if isinstance(prod_name, str) and "Pro" in prod_name and "Pro" not in base_name:
                    base_name += " Pro"
                elif isinstance(prod_name, str) and "Home" in prod_name and "Home" not in base_name:
                    base_name += " Home"
            except OSError:
                pass
            try:
                dv, _ = winreg.QueryValueEx(key, "DisplayVersion")
                if isinstance(dv, str):
                    display_ver = dv
            except OSError:
                pass
    except Exception:
        pass

    full_name = f"{base_name} ({display_ver})" if display_ver else base_name
    return full_name, f"Build {build}"


def _parse_steam_libraries(steam_root: Path) -> list[str]:
    libraries: list[str] = []
    seen: set[str] = set()

    def add_lib(candidate: Path) -> None:
        try:
            norm = os.path.normcase(str(candidate.resolve()))
        except OSError:
            norm = os.path.normcase(str(candidate))
        if candidate.is_dir() and norm not in seen:
            seen.add(norm)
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
                elif isinstance(val, str) and (":\\" in val or ":/" in val or val.startswith("/")):
                    add_lib(Path(val))
    return libraries


def _detect_windows_steam_installations() -> list[SteamInstallation]:
    candidates: list[tuple[str, Path, Optional[Path]]] = []

    # 1. Windows Registry (HKCU & HKLM 32/64-bit)
    if sys.platform == "win32":
        try:
            import winreg  # type: ignore[import-not-found]

            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                    sp, _ = winreg.QueryValueEx(k, "SteamPath")
                    se = None
                    try:
                        se_val, _ = winreg.QueryValueEx(k, "SteamExe")
                        se = Path(str(se_val))
                    except OSError:
                        pass
                    if sp:
                        candidates.append(("registry_hkcu", Path(str(sp)), se))
            except OSError:
                pass

            for reg_sub in (r"SOFTWARE\WOW6432Node\Valve\Steam", r"SOFTWARE\Valve\Steam"):
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, reg_sub) as k:
                        ip, _ = winreg.QueryValueEx(k, "InstallPath")
                        if ip:
                            candidates.append(("registry_hklm", Path(str(ip)), None))
                except OSError:
                    pass
        except Exception:
            pass

    # 2. Standard Program Files & Multi-Drive Steam folders (C:\ .. Z:\)
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    candidates.append(("drive_scan", Path(pf86) / "Steam", None))
    candidates.append(("drive_scan", Path(pf) / "Steam", None))

    if sys.platform == "win32":
        for letter in string.ascii_uppercase:
            drive_root = Path(f"{letter}:\\")
            if not drive_root.exists():
                continue
            for folder_name in ("Steam", "Games\\Steam"):
                cand = drive_root / folder_name
                if (cand / "steam.exe").is_file() or (cand / "steamapps").is_dir():
                    candidates.append(("drive_scan", cand, None))

    installs: list[SteamInstallation] = []
    seen_roots: set[str] = set()

    for source, root, exe_hint in candidates:
        if not root.is_dir() or not (root / "steamapps").is_dir():
            continue
        try:
            norm_root = os.path.normcase(str(root.resolve()))
        except OSError:
            norm_root = os.path.normcase(str(root))
        if norm_root in seen_roots:
            continue
        seen_roots.add(norm_root)

        exe_path = root / "steam.exe"
        if exe_hint and exe_hint.is_file():
            exe_path = exe_hint

        libs = _parse_steam_libraries(root)
        installs.append(
            SteamInstallation(
                source=source,
                root_path=str(root),
                executable=str(exe_path),
                library_paths=libs,
            )
        )

    return installs


def detect_system(custom_steam_roots: Optional[list[Path]] = None) -> SystemInfo:
    os_name, os_build = _detect_windows_version()
    arch = platform.machine() or "AMD64"

    if custom_steam_roots is not None:
        steam_installs = [
            SteamInstallation(
                source="custom",
                root_path=str(r),
                executable=str(r / "steam.exe"),
                library_paths=_parse_steam_libraries(r),
            )
            for r in custom_steam_roots
            if r.is_dir()
        ]
    else:
        steam_installs = _detect_windows_steam_installations()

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

    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    recommended_data = str(Path(appdata) / "ATLauncher")
    r2modman_dir = Path(appdata) / "r2modmanPlus-local"

    return SystemInfo(
        os_name=os_name,
        os_build=os_build,
        arch=arch,
        steam_installs=steam_installs,
        primary_steam=primary,
        recommended_data_dir=recommended_data,
        r2modman_data_dir=str(r2modman_dir) if r2modman_dir.is_dir() else "",
    )


def discover_appid_in_game_folder(folder: Path) -> Optional[str]:
    """Read Steam AppID from standard Steamworks `steam_appid.txt` files for artwork metadata lookup."""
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

    # Match `<Game>_Data` Unity folder to `<Game>.exe`
    for data_dir in sorted(root.glob("*_Data")):
        if data_dir.is_dir():
            stem = data_dir.name[: -len("_Data")]
            cand = root / f"{stem}.exe"
            if cand.is_file() and not _is_ignored_exe(cand):
                return cand

    top_exes = [p for p in sorted(root.glob("*.exe")) if p.is_file() and not _is_ignored_exe(p)]
    if top_exes:
        top_exes.sort(key=lambda p: p.stat().st_size, reverse=True)
        return top_exes[0]

    # Nested `<Game>_Data` Unity folder (e.g. How to Fish/How to Fish/How to Fish.exe)
    for data_pattern in ("*/*_Data", "*/*/*_Data"):
        for data_dir in sorted(root.glob(data_pattern)):
            if data_dir.is_dir():
                stem = data_dir.name[: -len("_Data")]
                cand = data_dir.parent / f"{stem}.exe"
                if cand.is_file() and not _is_ignored_exe(cand):
                    return cand

    if game:
        for name in game.exe_names:
            for cand in sorted(root.glob(f"*/{name}")):
                if cand.is_file():
                    return cand

    sub_exes = [
        p for p in list(root.glob("*/*.exe")) + list(root.glob("*/*/*.exe"))
        if p.is_file() and not _is_ignored_exe(p)
    ]
    if sub_exes:
        sub_exes.sort(key=lambda p: p.stat().st_size, reverse=True)
        return sub_exes[0]

    return None


def inspect_local_game_target(target_path: str) -> dict[str, Any]:
    """Inspect a Windows .exe or game folder selected by the user in the Add Game modal."""
    p = Path(target_path).expanduser()
    if not p.exists():
        raise FileNotFoundError(f"La ruta no existe: {target_path}")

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

    clean_title = re.sub(r"[\._]+", " ", raw_title)
    clean_title = re.sub(
        r"\b(v?\d+(?:\.\d+)+|build\s*\d+|gog|itch|drmfree|standalone|portable|win64|win32|x64|x86_64)\b.*$",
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
) -> list[GameDef]:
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
                record = {
                    "appid": appid,
                    "name": gname,
                    "installdir_name": installdir_name,
                    "install_dir": str(full_install),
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
            gdir_str = ov_dir or game.detected_install_dir or (str(Path(ov_exe).parent) if ov_exe else "")
            gdir = Path(gdir_str) if gdir_str else None
            exe_p = Path(ov_exe) if ov_exe and Path(ov_exe).is_file() else (find_game_executable(gdir, game) if gdir and gdir.is_dir() else None)
            if exe_p:
                game.exe_path = str(exe_p)
            game.origin = "local"
            game.is_local_only = True
            game.detected_install_dir = str(gdir) if (gdir and gdir.is_dir()) else None
            game.is_installed = bool(game.detected_install_dir or (exe_p and exe_p.is_file()))
            if gdir and not game.artwork_appid:
                discovered = discover_appid_in_game_folder(gdir)
                if discovered:
                    game.artwork_appid = discovered
            continue

        rec = None
        if game.steam_appid and game.steam_appid in found_by_appid:
            rec = found_by_appid[game.steam_appid]
        elif game.steam_folder_name and game.steam_folder_name.lower() in found_by_folder:
            rec = found_by_folder[game.steam_folder_name.lower()]

        if rec:
            matched_steam_appids.add(rec["appid"])
            install_path = Path(ov_dir) if (ov_dir and Path(ov_dir).is_dir()) else Path(rec["install_dir"])
            game.detected_install_dir = str(install_path)
            game.is_installed = True
            game.origin = "steam"
            if not game.steam_appid:
                game.steam_appid = rec["appid"]
            if not game.artwork_appid:
                game.artwork_appid = rec["appid"]
            st = userdata_stats.get(rec["appid"])
            if st:
                game.steam_playtime_minutes = st["playtime_minutes"]
                game.steam_last_played = st["last_played"]
        elif ov_dir and Path(ov_dir).is_dir():
            game.detected_install_dir = str(Path(ov_dir))
            game.is_installed = True
        else:
            game.detected_install_dir = None
            game.is_installed = False
            if game.steam_appid and game.steam_appid in userdata_stats:
                st = userdata_stats[game.steam_appid]
                game.steam_playtime_minutes = st["playtime_minutes"]
                game.steam_last_played = st["last_played"]

    existing_slugs = {g.slug for g in games}
    for appid, rec in sorted(found_by_appid.items(), key=lambda kv: kv[1]["name"].lower()):
        if appid in matched_steam_appids:
            continue
        base_slug = slugify(rec["name"])
        slug = base_slug if base_slug not in existing_slugs else f"{base_slug}-{appid}"
        existing_slugs.add(slug)
        st = userdata_stats.get(appid, {"playtime_minutes": 0, "last_played": 0})
        games.append(
            GameDef(
                slug=slug,
                name=rec["name"],
                thunderstore_slug="",
                steam_appid=appid,
                artwork_appid=appid,
                steam_folder_name=rec["installdir_name"],
                mod_loader="bepinex",
                origin="steam",
                detected_install_dir=rec["install_dir"],
                is_installed=True,
                steam_playtime_minutes=st["playtime_minutes"],
                steam_last_played=st["last_played"],
            )
        )

    return games
