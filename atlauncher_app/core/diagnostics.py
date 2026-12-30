"""Comprehensive diagnostic engine for AT Launcher games, loaders, Proton prefixes, and logs.

Used both by the AT Launcher MCP server (so an AI assistant can inspect and fix mod issues) and by
the HTTP API (`/api/diagnostics`). All checks are read-only and never modify game or Steam files.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import struct
from pathlib import Path
from typing import Any, Optional

from atlauncher_shared.bepinex_folder import has_own_bepinex
from atlauncher_shared.deploy import LOADER_DEPLOY_MANIFEST
from atlauncher_shared.loaders import get_loader
from atlauncher_shared.loaders.bepinex import il2cpp_runtime, is_il2cpp_preloader
from atlauncher_shared.loaders.folder import ModFolderLoader
from atlauncher_shared.logs import log_candidates
from atlauncher_shared.programs import NotAModError, check_is_mod, is_installer_file

from ..models import GameDef, SystemInfo
from .launcher import (
    DEPLOY_MANIFEST,
    DOORSTOP_SHIM_FILES,
    LEGACY_DEPLOY_MANIFEST,
    GameLauncher,
    detect_doorstop_major_version,
    find_bepinex_preloader,
)
from .native_linux import (
    BEPINEX_IL2CPP_LINUX,
    DOORSTOP_LINUX,
    WRAPPER_NAME,
    last_launch_missed,
    last_script_run,
    launch_option,
    runtime_dir,
    runtime_ready,
    wrapper_path,
)
from .proton_reg import get_dll_override, get_user_reg_path, is_dll_override_native
from .storage import StorageManager
from .system_detect import find_game_executable
from .vdf_parser import read_launch_options

_LOG_ERROR_MARKERS = (
    "[error",
    "[fatal",
    "harmonyexception",
    "could not load",
    "not found at:",
    "failed to load",
    "unhandled exception",
    "typeinitializationexception",
    "missingmethodexception",
    "filenotfoundexception",
)

_LOADER_DIR_ENTRIES = (
    DEPLOY_MANIFEST,
    LEGACY_DEPLOY_MANIFEST,
    LOADER_DEPLOY_MANIFEST,
    "winhttp.dll",
    "version.dll",
    "doorstop_config.ini",
    ".doorstop_version",
    "doorstop_libs",
    "libdoorstop.so",
    "BepInEx",
    "MelonLoader",
    "Mods",
    "Plugins",
    "UserLibs",
    "dobby.dll",
    "dotnet",
)


def inspect_binary_arch(path: Optional[Path]) -> str:
    """Inspect a binary's executable format and CPU architecture (PE64/x64, PE32/x86, ELF64, etc.)."""
    if not path or not path.is_file():
        return "missing"
    try:
        with path.open("rb") as fh:
            data = fh.read(4096)
    except OSError:
        return "unreadable"
    if len(data) >= 0x40 and data[:2] == b"MZ":
        pe_off = struct.unpack_from("<I", data, 0x3C)[0]
        if pe_off + 6 <= len(data) and data[pe_off : pe_off + 4] == b"PE\x00\x00":
            mach = struct.unpack_from("<H", data, pe_off + 4)[0]
            return {0x8664: "PE64/x64", 0x014C: "PE32/x86", 0xAA64: "PE64/ARM64"}.get(mach, f"PE/{hex(mach)}")
        return "MZ/unknown"
    if len(data) >= 5 and data[:4] == b"\x7fELF":
        return "ELF64" if data[4] == 2 else "ELF32"
    if data[:2] == b"#!":
        return "script"
    return "unknown"


def detect_game_engine(game_dir: Optional[Path]) -> str:
    """Best-effort engine detection for a game directory."""
    if not game_dir or not game_dir.is_dir():
        return "unknown"
    if (
        (game_dir / "GameAssembly.dll").is_file()
        or (game_dir / "GameAssembly.so").is_file()
        or any(game_dir.glob("*_Data/il2cpp_data"))
    ):
        return "Unity-IL2CPP"
    if (game_dir / "MonoBleedingEdge").is_dir() or any(game_dir.glob("*_Data/Managed")):
        return "Unity-Mono"
    if (game_dir / "UnityPlayer.dll").is_file() or (game_dir / "UnityPlayer.so").is_file():
        return "Unity"
    if (game_dir / "renpy").is_dir():
        return "RenPy"
    if (game_dir / "data.win").is_file() or (game_dir / "assets" / "game.unx").is_file():
        return "GameMaker"
    if (game_dir / "Engine").is_dir() and any(
        (sub / "Binaries").is_dir() for sub in game_dir.iterdir() if sub.is_dir()
    ):
        return "Unreal"
    if any(game_dir.glob("*.pck")):
        return "Godot"
    return "Other"


def _parse_doorstop_ini(ini_path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "exists": ini_path.is_file(),
        "path": str(ini_path),
        "enabled": None,
        "target_assembly": "",
        "coreclr_path": "",
        "corlib_dir": "",
    }
    if not ini_path.is_file():
        return info
    try:
        lines = ini_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return info
    section = ""
    for raw in lines:
        s = raw.strip()
        if not s or s.startswith(("#", ";")):
            continue
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1].strip().lower()
            continue
        if "=" not in s:
            continue
        k, _, v = s.partition("=")
        key = k.strip().lower()
        val = v.strip()
        if section in ("general", "unitydoorstop"):
            if key == "enabled":
                info["enabled"] = val.lower() == "true"
            elif key in ("target_assembly", "targetassembly"):
                info["target_assembly"] = val
        elif section == "il2cpp":
            if key == "coreclr_path":
                info["coreclr_path"] = val
            elif key == "corlib_dir":
                info["corlib_dir"] = val
    return info


def _wine_or_local_path_exists(raw: str, base_dir: Path) -> Optional[bool]:
    val = (raw or "").strip()
    if not val:
        return None
    if len(val) >= 3 and val[0].upper() == "Z" and val[1] == ":" and val[2] in ("\\", "/"):
        linux_path = Path("/" + val[3:].replace("\\", "/"))
        return linux_path.exists()
    if len(val) >= 2 and val[1] == ":":
        return None  # Another Wine drive letter (C:, S:, ...): cannot verify directly
    rel = val.replace("\\", "/")
    cand = Path(rel) if rel.startswith("/") else (base_dir / rel)
    return cand.exists()


def summarize_loader_log(path: Optional[Path], max_errors: int = 12) -> Optional[dict[str, Any]]:
    """Summarize a BepInEx or MelonLoader log file (loader header, plugin count, and error lines)."""
    if not path or not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        st = path.stat()
    except OSError:
        return None
    lines = text.splitlines()
    errors: list[str] = []
    seen_err: set[str] = set()
    loader_header = ""
    loaded_plugins: list[str] = []
    for line in lines:
        s = line.strip()
        if not s:
            continue
        low = s.lower()
        if not loader_header and ("bepinex " in low or "melonloader v" in low):
            loader_header = s
        if "loading [" in low and "bepinex" in low:
            loaded_plugins.append(s)
        elif "melon assembly loaded:" in low:
            loaded_plugins.append(s)
        if any(m in low for m in _LOG_ERROR_MARKERS):
            # Ignore noisy Unity runtime render/network errors unless they look mod/loader related
            if "[error  : unity log]" in low and "exception" not in low:
                continue
            if s not in seen_err:
                seen_err.add(s)
                errors.append(s)
                if len(errors) >= max_errors:
                    break
    return {
        "path": str(path),
        "size_bytes": st.st_size,
        "mtime": int(st.st_mtime),
        "line_count": len(lines),
        "header": loader_header,
        "loaded_plugins_count": len(loaded_plugins),
        "error_count": len(errors),
        "sample_errors": errors,
    }


def _list_loader_entries(directory: Optional[Path]) -> list[dict[str, Any]]:
    if not directory or not directory.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for name in _LOADER_DIR_ENTRIES:
        p = directory / name
        if not (p.exists() or p.is_symlink()):
            continue
        item: dict[str, Any] = {"name": name}
        if p.is_symlink():
            item["type"] = "symlink"
            try:
                item["target"] = os.readlink(p)
            except OSError:
                item["target"] = ""
        elif p.is_dir():
            item["type"] = "dir"
        else:
            item["type"] = "file"
            if name.lower().endswith(".dll"):
                item["arch"] = inspect_binary_arch(p)
        out.append(item)
    return out


def _read_manifest_list(directory: Path) -> list[str]:
    entries: list[str] = []
    for mp_name in (DEPLOY_MANIFEST, LEGACY_DEPLOY_MANIFEST):
        mp = directory / mp_name
        if not mp.is_file():
            continue
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
            if isinstance(data, list):
                entries.extend(str(x) for x in data)
        except (OSError, json.JSONDecodeError):
            pass
    return sorted(set(entries))


def _check_launch_option_wrapper_commands(launch_opts: list[str]) -> list[str]:
    """Return wrapper commands (e.g. prime-run, gamemoderun) referenced in Steam LaunchOptions that are missing."""
    missing: list[str] = []
    for opt in launch_opts:
        try:
            tokens = shlex.split(opt)
        except ValueError:
            continue
        for tok in tokens:
            if tok == "%command%":
                break
            if "=" in tok and not tok.startswith(("/", ".")):
                continue  # ENV=VALUE prefix
            if tok.startswith("-"):
                continue
            if os.sep in tok:
                if not Path(tok).exists():
                    missing.append(tok)
            elif shutil.which(tok) is None:
                missing.append(tok)
            break
    return missing


def _add_issue(
    issues: list[dict[str, str]],
    severity: str,
    code: str,
    message: str,
    suggested_fix: str = "",
) -> None:
    issues.append(
        {
            "severity": severity,
            "code": code,
            "message": message,
            "suggested_fix": suggested_fix,
        }
    )


def diagnose_game(
    system: SystemInfo,
    storage: StorageManager,
    launcher: GameLauncher,
    game: GameDef,
    profile_name: Optional[str] = None,
) -> dict[str, Any]:
    """Run a comprehensive read-only diagnostic check on a single game."""
    ov = storage.settings.get_game_override(game.slug)
    active_profile = profile_name or storage.get_active_profile(game.slug)
    pdir = storage.profile_dir(game.slug, active_profile)
    mods = storage.load_installed_mods(game.slug, active_profile)
    enabled_mods = [m for m in mods if m.enabled]

    loader_id = getattr(game, "mod_loader", "bepinex") or "bepinex"
    loader = get_loader(loader_id)
    in_folder = bool(loader.deploys_into_game_dir)
    is_mod_folder = isinstance(loader, ModFolderLoader)

    resolved_dir = launcher.resolve_game_dir(game)
    outer_dir = Path(game.detected_install_dir) if (game.detected_install_dir and Path(game.detected_install_dir).is_dir()) else None

    exe_path: Optional[Path] = None
    if ov.exe_path and Path(ov.exe_path).is_file():
        exe_path = Path(ov.exe_path)
    elif resolved_dir:
        exe_path = find_game_executable(resolved_dir, game)
    elif game.exe_path and Path(game.exe_path).is_file():
        exe_path = Path(game.exe_path)

    exe_arch = inspect_binary_arch(exe_path)
    engine = detect_game_engine(resolved_dir)
    nested_exe_dir = bool(outer_dir and resolved_dir and outer_dir.resolve() != resolved_dir.resolve())

    issues: list[dict[str, str]] = []

    if not resolved_dir or not resolved_dir.is_dir():
        _add_issue(
            issues,
            "error",
            "missing_install_dir",
            f"No se encontró la carpeta de instalación de {game.name}.",
            "Configura la carpeta o el ejecutable del juego en Ajustes (o mediante update_game_override).",
        )
    elif not exe_path or not exe_path.is_file():
        _add_issue(
            issues,
            "warning",
            "missing_executable",
            f"No se encontró el ejecutable del juego dentro de {resolved_dir}.",
            "Selecciona el ejecutable manualmente en Ajustes (o update_game_override con exe_path).",
        )

    # Check for stale Doorstop files stranded in outer Steam dir when exe is in a nested subfolder
    outer_stale_files: list[str] = []
    if nested_exe_dir and outer_dir:
        outer_manifest_files = _read_manifest_list(outer_dir)
        present_outer_shims = [
            f for f in DOORSTOP_SHIM_FILES if (outer_dir / f).is_file()
        ]
        outer_stale_files = sorted(set(outer_manifest_files + present_outer_shims))
        if outer_stale_files:
            _add_issue(
                issues,
                "error",
                "stale_parent_doorstop",
                (
                    f"Hay archivos de Doorstop ({', '.join(outer_stale_files)}) en la carpeta padre {outer_dir}, "
                    f"pero el ejecutable real está en la subcarpeta {resolved_dir}."
                ),
                "Ejecuta clean_game_dir o inicia el juego con la versión actualizada de AT Launcher para mover Doorstop junto al ejecutable.",
            )

    # Runtime / preloader status
    preloader = find_bepinex_preloader(pdir) if loader.id.startswith("bepinex") else None
    runtime_entry = preloader if loader.id.startswith("bepinex") else loader.runtime_entry(pdir)
    doorstop_major = detect_doorstop_major_version(pdir) if loader.id.startswith("bepinex") else 0
    runtime_mod = next((m for m in mods if m.is_bepinex_pack), None)
    non_runtime_enabled = [m for m in enabled_mods if not m.is_bepinex_pack]
    has_active_mods = len(enabled_mods) > 0

    own_bepinex = bool(resolved_dir and in_folder and loader.works_with_own_bepinex and has_own_bepinex(resolved_dir))

    if has_active_mods:
        if not is_mod_folder and not runtime_entry:
            _add_issue(
                issues,
                "error",
                "missing_runtime",
                f"Hay {len(non_runtime_enabled)} mods activos pero falta el cargador ({loader.runtime_display_name or loader.display_name}) en el perfil '{active_profile}'.",
                f"Instala {loader.runtime_display_name or game.bepinex_pack_name} en el perfil '{active_profile}'.",
            )
        elif runtime_mod and not runtime_mod.enabled:
            _add_issue(
                issues,
                "error",
                "runtime_disabled",
                f"El cargador '{runtime_mod.full_name}' está desactivado en el perfil '{active_profile}'.",
                f"Activa '{runtime_mod.full_name}' (o usa toggle_mod).",
            )

    # BepInEx Mono vs IL2CPP compatibility check
    if preloader and has_active_mods:
        il2cpp_pre = is_il2cpp_preloader(preloader)
        if il2cpp_pre and il2cpp_runtime(preloader) is None:
            _add_issue(
                issues,
                "error",
                "missing_il2cpp_dotnet",
                f"BepInEx IL2CPP en el perfil '{active_profile}' no tiene su carpeta 'dotnet' (coreclr.dll).",
                "Reinstala BepInExPack_IL2CPP en el perfil.",
            )
        if engine == "Unity-IL2CPP" and not il2cpp_pre:
            _add_issue(
                issues,
                "error",
                "bepinex_unity_backend_mismatch",
                f"{game.name} es Unity IL2CPP, pero el perfil tiene BepInEx para Unity Mono ({preloader.name}).",
                "Instala BepInExPack_IL2CPP (BepInEx 6 IL2CPP) en lugar de BepInEx 5 Mono.",
            )
        elif engine == "Unity-Mono" and il2cpp_pre:
            _add_issue(
                issues,
                "error",
                "bepinex_unity_backend_mismatch",
                f"{game.name} es Unity Mono, pero el perfil tiene BepInEx IL2CPP ({preloader.name}).",
                "Instala BepInExPack 5 (Mono) en lugar de BepInEx IL2CPP.",
            )

    # Non-Unity engine warning when Unity loader has active mods
    if has_active_mods and engine in ("RenPy", "GameMaker", "Unreal", "Godot") and (
        loader.id.startswith("bepinex") or loader.id == "melonloader"
    ):
        _add_issue(
            issues,
            "warning",
            "non_unity_with_unity_loader",
            f"{game.name} usa el motor {engine}, pero el cargador configurado es {loader.display_name} (para Unity).",
            "Cambia el cargador de mods en Ajustes (por ejemplo, a 'Carpeta de mods') si usas mods no-Unity.",
        )

    # Native Linux build compatibility check
    mode = launcher.resolve_launch_mode(game)
    direct = mode == "proton_direct" or game.is_standalone_local or not game.steam_appid
    if has_active_mods and resolved_dir:
        native_problem = launcher._native_build_problem(game, resolved_dir, pdir, loader, direct)
        if native_problem:
            _add_issue(
                issues,
                "error",
                "native_build_incompatibility",
                native_problem,
                "Cambia la versión de compatibilidad en Steam (Proton vs Nativo) o ajusta 'Versión del juego en Linux' en AT Launcher.",
            )

    # In-folder loader game_dir validation (e.g., Hollow Knight version mismatch!)
    if in_folder and resolved_dir and has_active_mods:
        deployed_manifest: dict[str, Any] = {}
        ldm = resolved_dir / LOADER_DEPLOY_MANIFEST
        if ldm.is_file():
            try:
                raw_ldm = json.loads(ldm.read_text(encoding="utf-8"))
                if isinstance(raw_ldm, dict) and isinstance(raw_ldm.get("files"), dict):
                    deployed_manifest = raw_ldm["files"]
            except (OSError, json.JSONDecodeError):
                pass
        loader_err = loader.check_game_dir(resolved_dir, deployed_manifest, pdir)
        if loader_err:
            _add_issue(
                issues,
                "error",
                f"{loader.id}_game_dir_check_failed",
                loader_err,
                "Sigue las indicaciones del cargador (por ejemplo, elegir la versión/beta compatible del juego en Steam).",
            )

    # Steam launch options
    steam_root = system.primary_steam.root_path if system.primary_steam else None
    steam_launch_opts: list[str] = []
    if game.steam_appid and steam_root and not game.is_standalone_local:
        opts = read_launch_options(steam_root, str(game.steam_appid))
        if opts is not None:
            steam_launch_opts = opts
            missing_cmds = _check_launch_option_wrapper_commands(opts)
            if missing_cmds:
                _add_issue(
                    issues,
                    "error",
                    "missing_launch_wrapper_binary",
                    f"Las opciones de lanzamiento de Steam referencian comandos que no existen en el sistema: {', '.join(missing_cmds)}.",
                    "Corrige las Opciones de lanzamiento del juego en Steam o instala el comando faltante.",
                )

    # Native Linux BepInEx Steam hook & runtimes check
    native_setup: Optional[dict[str, Any]] = None
    if not game.is_windows_game and not in_folder and game.steam_appid and not game.is_standalone_local:
        ran_ts, ran_mode = last_script_run(storage.data_dir, str(game.steam_appid))
        missed = last_launch_missed(storage.data_dir, str(game.steam_appid))
        opt_str = launch_option(storage.data_dir)
        script_exists = wrapper_path(storage.data_dir).is_file()
        hook_set = any(WRAPPER_NAME in o for o in steam_launch_opts)
        il2cpp_need = bool(preloader and is_il2cpp_preloader(preloader))
        pin = BEPINEX_IL2CPP_LINUX if il2cpp_need else DOORSTOP_LINUX
        rt_ready = runtime_ready(runtime_dir(storage.data_dir, pin), pin)
        libdobby_ok = (pdir / "BepInEx" / "core" / "libdobby.so").is_file() if il2cpp_need else None
        native_setup = {
            "wrapper_path": str(wrapper_path(storage.data_dir)),
            "wrapper_exists": script_exists,
            "launch_option": opt_str,
            "steam_option_set": hook_set,
            "last_run_ts": ran_ts,
            "last_run_mods": ran_mode == "mods",
            "last_launch_missed": missed,
            "required_runtime": pin.key,
            "runtime_ready": rt_ready,
            "libdobby_present": libdobby_ok,
        }
        if has_active_mods:
            if not hook_set or missed:
                _add_issue(
                    issues,
                    "error",
                    "native_steam_hook_missing",
                    (
                        f"{game.name} usa la versión nativa de Linux y Steam NO tiene configurada la opción de "
                        f"lanzamiento de AT Launcher ({WRAPPER_NAME}), por lo que iniciará sin mods."
                    ),
                    f"En Steam → Propiedades de {game.name} → General → Opciones de lanzamiento, añade: {opt_str}",
                )
            if not rt_ready:
                _add_issue(
                    issues,
                    "info",
                    "native_runtime_not_downloaded",
                    f"El runtime de Linux ({pin.label}) aún no está descargado (se descargará automáticamente al iniciar con mods).",
                    "Inicia el juego con mods desde AT Launcher con conexión a internet (o usa prepare_native_linux_hook con download_runtime=true).",
                )

    # Proton / Wine DLL overrides check
    needed_dlls = list(loader.wine_dll_overrides) if in_folder else ["winhttp"]
    if own_bepinex and "winhttp" not in needed_dlls:
        needed_dlls.append("winhttp")
    cdata = game.detected_compatdata_dir or ""
    reg_path = get_user_reg_path(cdata) if cdata else None
    dll_status: dict[str, dict[str, Any]] = {}
    if game.is_windows_game and cdata:
        for dll in needed_dlls:
            val = get_dll_override(cdata, dll)
            ok = is_dll_override_native(cdata, dll)
            dll_status[dll] = {"value": val, "native_ok": ok}
            if has_active_mods and not ok:
                # Also check if Steam LaunchOptions sets WINEDLLOVERRIDES for this DLL
                in_steam_env = any(f"{dll}=" in o and "WINEDLLOVERRIDES" in o for o in steam_launch_opts)
                if not in_steam_env:
                    if reg_path is None:
                        _add_issue(
                            issues,
                            "warning",
                            "missing_proton_prefix",
                            f"El prefijo de Proton ({cdata}) aún no tiene user.reg (el juego no se ha iniciado todavía con Proton).",
                            "Inicia el juego una vez desde Steam/AT Launcher para crear el prefijo y luego aplica fix_dll_override.",
                        )
                    else:
                        _add_issue(
                            issues,
                            "error",
                            "missing_dll_override",
                            f"Falta el override de Proton/Wine '{dll}=native,builtin' en {reg_path} (valor actual: {val!r}).",
                            f"Ejecuta fix_dll_override para {game.slug} con dll='{dll}'.",
                        )

    # Deployed Doorstop / proxy DLL inspection in resolved_dir
    doorstop_ini = _parse_doorstop_ini(resolved_dir / "doorstop_config.ini") if resolved_dir else {"exists": False}
    if doorstop_ini.get("exists") and resolved_dir:
        doorstop_ini["target_exists"] = _wine_or_local_path_exists(doorstop_ini.get("target_assembly", ""), resolved_dir)
        doorstop_ini["coreclr_exists"] = _wine_or_local_path_exists(doorstop_ini.get("coreclr_path", ""), resolved_dir)
        doorstop_ini["corlib_exists"] = _wine_or_local_path_exists(doorstop_ini.get("corlib_dir", ""), resolved_dir)

    if game.is_windows_game and resolved_dir and has_active_mods:
        # Architecture check on proxy DLL (winhttp.dll / version.dll)
        proxy_candidates = [
            resolved_dir / f"{dll}.dll" for dll in needed_dlls if (resolved_dir / f"{dll}.dll").is_file()
        ]
        # Also check profile proxy DLLs if not yet deployed
        if not proxy_candidates:
            for dll in needed_dlls:
                for cand in (pdir / f"{dll}.dll", pdir / "melonloader" / f"{dll}.dll"):
                    if cand.is_file():
                        proxy_candidates.append(cand)
        for proxy in proxy_candidates:
            p_arch = inspect_binary_arch(proxy)
            if exe_arch in ("PE64/x64", "PE32/x86") and p_arch in ("PE64/x64", "PE32/x86") and p_arch != exe_arch:
                _add_issue(
                    issues,
                    "error",
                    "arch_mismatch",
                    f"Incompatibilidad de arquitectura: {exe_path.name if exe_path else 'el juego'} es {exe_arch}, pero {proxy.name} es {p_arch}.",
                    f"Instala la versión {exe_arch} de {loader.display_name}.",
                )

        if not in_folder and preloader:
            if not (resolved_dir / "winhttp.dll").is_file():
                _add_issue(
                    issues,
                    "warning",
                    "doorstop_not_deployed",
                    f"winhttp.dll no está desplegado en {resolved_dir} (se copiará al iniciar con mods desde AT Launcher).",
                    "Inicia con Mods desde AT Launcher o ejecuta sync_doorstop para desplegarlo ahora.",
                )
            elif doorstop_ini.get("exists"):
                if doorstop_ini.get("enabled") is False:
                    _add_issue(
                        issues,
                        "info",
                        "doorstop_currently_disabled",
                        "doorstop_config.ini está actualmente desactivado (último inicio fue Vanilla; se reactivará al iniciar con Mods).",
                        "Inicia con Mods desde AT Launcher o ejecuta sync_doorstop(modded=True).",
                    )
                elif doorstop_ini.get("target_exists") is False:
                    _add_issue(
                        issues,
                        "error",
                        "doorstop_broken_target",
                        f"doorstop_config.ini apunta a un target_assembly inexistente: {doorstop_ini.get('target_assembly')}",
                        "Ejecuta sync_doorstop para regenerar doorstop_config.ini apuntando al perfil activo.",
                    )
                elif is_il2cpp_preloader(preloader) and doorstop_ini.get("coreclr_exists") is False:
                    _add_issue(
                        issues,
                        "error",
                        "doorstop_broken_il2cpp_runtime",
                        f"doorstop_config.ini apunta a un coreclr_path inexistente: {doorstop_ini.get('coreclr_path')}",
                        "Ejecuta sync_doorstop para actualizar las rutas [Il2Cpp] de doorstop_config.ini.",
                    )

    # Profile mod hygiene checks (programs installed as mods, missing files, empty mods)
    program_mods: list[str] = []
    missing_file_mods: list[str] = []
    empty_mods: list[str] = []
    for mod in enabled_mods:
        if mod.is_bepinex_pack:
            continue
        if not mod.installed_files:
            empty_mods.append(mod.full_name)
            continue
        try:
            check_is_mod(mod.full_name, list(mod.installed_files))
        except NotAModError:
            program_mods.append(mod.full_name)
        else:
            if any(is_installer_file(f) for f in mod.installed_files) and not any(
                f.lower().endswith((".dll", ".dll.old")) for f in mod.installed_files
            ):
                program_mods.append(mod.full_name)
        missing = [rel for rel in mod.installed_files if not (pdir / rel).exists()]
        if missing:
            missing_file_mods.append(f"{mod.full_name} ({len(missing)}/{len(mod.installed_files)} faltantes)")

    if program_mods:
        _add_issue(
            issues,
            "warning",
            "program_in_mods",
            f"Hay paquetes que son programas/instaladores externos en vez de mods: {', '.join(program_mods)}.",
            "Desinstálalos del perfil con uninstall_mod (no los carga el juego).",
        )
    if missing_file_mods:
        _add_issue(
            issues,
            "warning",
            "missing_mod_files",
            f"Algunos mods activos tienen archivos faltantes en el perfil: {', '.join(missing_file_mods)}.",
            "Reinstala esos mods desde AT Launcher.",
        )
    if empty_mods:
        _add_issue(
            issues,
            "info",
            "empty_mod",
            f"Mods activos sin archivos propios (suelen ser paquetes obsoletos o metapaquetes): {', '.join(empty_mods)}.",
            "Puedes dejarlos si son dependencias o desinstalarlos si ya fueron reemplazados.",
        )

    # Log inspection
    process_log = storage.logs_dir / f"proton-{game.slug}.log"
    candidate_logs = log_candidates(loader, "logoutput", pdir, resolved_dir, process_log)
    logs_summary: dict[str, Any] = {}
    seen_log_paths: set[Path] = set()
    for cand in candidate_logs:
        if cand in seen_log_paths:
            continue
        seen_log_paths.add(cand)
        s = summarize_loader_log(cand)
        if s:
            key = "profile_loader_log" if str(cand).startswith(str(pdir)) else "game_loader_log"
            logs_summary[key] = s
    if process_log.is_file():
        try:
            proc_lines = process_log.read_text(encoding="utf-8", errors="replace").splitlines()
            logs_summary["process_log"] = {
                "path": str(process_log),
                "line_count": len(proc_lines),
                "tail": proc_lines[-10:],
            }
        except OSError:
            pass

    # Analyze loader log errors
    primary_log = logs_summary.get("profile_loader_log") or logs_summary.get("game_loader_log")
    if has_active_mods and primary_log and primary_log.get("error_count", 0) > 0:
        sample = primary_log["sample_errors"][0]
        _add_issue(
            issues,
            "warning",
            "loader_log_errors",
            f"El registro del cargador ({Path(primary_log['path']).name}) reporta {primary_log['error_count']} error(es). Ejemplo: {sample}",
            "Usa read_logs para revisar el registro completo e identificar el mod con fallo.",
        )
    if (
        has_active_mods
        and logs_summary.get("profile_loader_log")
        and logs_summary.get("game_loader_log")
        and logs_summary["game_loader_log"].get("error_count", 0) > 0
        and loader.id == "melonloader"
    ):
        _add_issue(
            issues,
            "info",
            "stray_game_dir_loader_log",
            (
                f"Hay un registro de error en {logs_summary['game_loader_log']['path']} (típico cuando se inicia "
                "el juego directamente desde Steam sin el argumento --melonloader.basedir de AT Launcher)."
            ),
            "Inicia siempre con mods desde AT Launcher, o usa 'Iniciar Vanilla' / clean_game_dir antes de abrir desde Steam.",
        )

    # Determine overall status
    severities = {i["severity"] for i in issues}
    if "error" in severities:
        status = "error"
    elif "warning" in severities:
        status = "warning"
    elif not has_active_mods:
        status = "no_mods"
    else:
        status = "ok"

    return {
        "slug": game.slug,
        "name": game.name,
        "steam_appid": game.steam_appid or "",
        "is_installed": bool(game.is_installed),
        "status": status,
        "paths": {
            "detected_install_dir": game.detected_install_dir or "",
            "override_game_dir": ov.game_dir or "",
            "override_exe_path": ov.exe_path or "",
            "resolved_game_dir": str(resolved_dir) if resolved_dir else "",
            "exe_path": str(exe_path) if exe_path else "",
            "exe_arch": exe_arch,
            "nested_exe_dir": nested_exe_dir,
            "profile_dir": str(pdir),
            "compatdata_dir": cdata,
        },
        "platform": {
            "is_windows_game": bool(game.is_windows_game),
            "engine": engine,
            "launch_mode": mode,
            "linux_build": ov.linux_build or "auto",
            "mod_loader": loader.id,
            "mod_loader_label": loader.display_name,
            "own_bepinex_in_game_dir": own_bepinex,
        },
        "profile": {
            "active_profile": active_profile,
            "profiles": storage.list_profiles(game.slug),
            "total_mods": len(mods),
            "enabled_mods": len(enabled_mods),
            "runtime_ready": runtime_entry is not None,
            "preloader_path": str(preloader) if preloader else "",
            "doorstop_major": doorstop_major,
        },
        "steam": {
            "launch_options": steam_launch_opts,
            "native_setup": native_setup,
        },
        "proton": {
            "user_reg_exists": reg_path is not None,
            "user_reg_path": str(reg_path) if reg_path else "",
            "dll_overrides": dll_status,
        },
        "deployed": {
            "game_dir_entries": _list_loader_entries(resolved_dir),
            "outer_dir_stale_files": outer_stale_files,
            "doorstop_ini": doorstop_ini,
        },
        "logs": logs_summary,
        "issues": issues,
    }


def diagnose_all_games(
    system: SystemInfo,
    storage: StorageManager,
    launcher: GameLauncher,
    games: list[GameDef],
    installed_only: bool = True,
) -> dict[str, Any]:
    """Run diagnostics across all (installed) games and return an aggregate summary."""
    target_games = [g for g in games if g.is_installed] if installed_only else list(games)
    reports = [diagnose_game(system, storage, launcher, g) for g in target_games]
    counts = {"total": len(reports), "ok": 0, "warning": 0, "error": 0, "no_mods": 0}
    for r in reports:
        st = r["status"]
        if st in counts:
            counts[st] += 1
    return {
        "summary": counts,
        "games": reports,
    }
