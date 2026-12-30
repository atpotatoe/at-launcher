"""Game launcher: Doorstop v3/v4 deployment, Steam Hybrid/CLI, and Direct Proton/Wine/Native launch for standalone local games."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from atlauncher_shared.bepinex_folder import (
    has_own_bepinex,
    link_profile_folder,
    occupied_warning,
    unlink_profile_folder,
)
from atlauncher_shared.launch_prep import (
    game_dir_backup_root,
    links_root_for,
    loader_launch_args,
    prepare_in_folder_loader,
    restore_game_dir,
)
from atlauncher_shared.loaders import get_loader
from atlauncher_shared.loaders.bepinex import il2cpp_runtime, is_il2cpp_preloader, with_il2cpp_paths
from atlauncher_shared.network import friendly_error, is_connection_problem
from atlauncher_shared.sources.base import ChecksumMismatchError

from ..models import GameDef, SystemInfo
from .native_linux import (
    BEPINEX_IL2CPP_LINUX,
    DOORSTOP_LINUX,
    DoorstopEnv,
    NativeSetupError,
    clear_launch_state,
    doorstop_env,
    ensure_runtime,
    install_libdobby,
    last_launch_missed,
    last_script_run,
    launch_option,
    watch_launch_state,
    write_launch_state,
    write_wrapper,
)
from .proton_reg import ensure_dll_override
from .storage import StorageManager
from .system_detect import find_game_executable

DEPLOY_MANIFEST = ".atlauncher_deployed.json"
LEGACY_DEPLOY_MANIFEST = ".tuxmodman_deployed.json"
# Added to a Doorstop file the user had in the game folder before AT Launcher put its own there
ORIGINAL_SUFFIX = ".atlauncher-original"
DOORSTOP_SHIM_FILES = [
    "winhttp.dll",
    "version.dll",
    "doorstop_config.ini",
    ".doorstop_version",
    "libdoorstop.so",
    "run_bepinex.sh",
]


@dataclass
class LaunchResult:
    ok: bool
    message: str
    command: list[str]
    process: Optional[subprocess.Popen] = None


def linux_to_wine_path(path: str | Path) -> str:
    resolved = str(Path(path).resolve())
    return "Z:" + resolved.replace("/", "\\")


def linux_to_wine_path_keep_links(path: str | Path) -> str:
    """Like linux_to_wine_path, but symlinks are kept (space-free links made for launch arguments)."""
    return "Z:" + str(Path(path).absolute()).replace("/", "\\")


def detect_doorstop_major_version(profile_dir: Path) -> int:
    ver_file = profile_dir / ".doorstop_version"
    if ver_file.is_file():
        txt = ver_file.read_text(encoding="utf-8", errors="replace").strip()
        if txt:
            try:
                return int(txt.split(".", 1)[0])
            except ValueError:
                pass
    cfg = profile_dir / "doorstop_config.ini"
    if cfg.is_file():
        content = cfg.read_text(encoding="utf-8", errors="replace")
        if "[General]" in content and "target_assembly" in content:
            return 4
        if "[UnityDoorstop]" in content or "targetAssembly" in content:
            return 3
    return 4


def find_bepinex_preloader(profile_dir: Path) -> Optional[Path]:
    candidates = [
        profile_dir / "BepInEx" / "core" / "BepInEx.Preloader.dll",
        profile_dir / "BepInEx" / "core" / "BepInEx.Unity.Mono.Preloader.dll",
        profile_dir / "BepInEx" / "core" / "BepInEx.Unity.IL2CPP.dll",
        profile_dir / "BepInEx" / "core" / "BepInEx.Preloader.Core.dll",
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def configure_bepinex_console(profile_dir: Path, enable_console: bool = False) -> bool:
    """
    Sanitize `<profile>/BepInEx/config/BepInEx.cfg` so Wine/Proton does not spawn an external
    `conhost.exe` window unless explicitly requested, and repair BepInEx packs that ship
    `LogLevels = None` under `[Logging.Console]` (which otherwise make the console appear stalled).
    """
    cfg_dir = profile_dir / "BepInEx" / "config"
    cfg_path = cfg_dir / "BepInEx.cfg"
    if not cfg_path.is_file() and cfg_dir.is_dir():
        for cand in cfg_dir.iterdir():
            if cand.is_file() and cand.name.lower() == "bepinex.cfg":
                cfg_path = cand
                break
    if not cfg_path.is_file():
        return False

    raw = cfg_path.read_text(encoding="utf-8", errors="replace")
    eol = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.splitlines()

    section = ""
    changed = False
    new_lines: list[str] = []
    want_console = "true" if enable_console else "false"
    default_levels = "Fatal, Error, Warning, Message, Info"

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1].strip().lower()
            new_lines.append(line)
            continue

        if not stripped or stripped.startswith(("#", ";")) or "=" not in stripped:
            new_lines.append(line)
            continue

        key_raw, _, val_raw = line.partition("=")
        key = key_raw.strip()
        key_low = key.lower()
        val = val_raw.strip()

        if section == "logging.console":
            if key_low == "enabled" and val.lower() != want_console:
                new_lines.append(f"{key} = {want_console}")
                changed = True
                continue
            if key_low == "loglevels" and val.lower() in ("none", ""):
                new_lines.append(f"{key} = {default_levels}")
                changed = True
                continue
            if enable_console and key_low == "preventclose" and val.lower() != "true":
                new_lines.append(f"{key} = true")
                changed = True
                continue
        elif section == "logging.disk":
            if not enable_console and key_low == "enabled" and val.lower() != "true":
                new_lines.append(f"{key} = true")
                changed = True
                continue
            if key_low == "loglevels" and val.lower() in ("none", ""):
                new_lines.append(f"{key} = {default_levels}")
                changed = True
                continue

        new_lines.append(line)

    if changed:
        tmp = cfg_path.with_suffix(cfg_path.suffix + ".tmp")
        tmp.write_text(eol.join(new_lines) + eol, encoding="utf-8")
        tmp.replace(cfg_path)
    return changed


def update_doorstop_config_ini(
    ini_path: Path,
    enabled: bool,
    target_assembly_path: str,
    doorstop_major: int = 4,
    il2cpp_paths: Optional[tuple[str, str]] = None,
) -> None:
    """Enable or disable Doorstop in `ini_path` and point it at `target_assembly_path`. `il2cpp_paths`
    (coreclr library, corlib folder) is the .NET runtime BepInEx IL2CPP needs, written into `[Il2Cpp]`."""
    en_val = "true" if enabled else "false"
    if ini_path.is_file():
        lines = ini_path.read_text(encoding="utf-8", errors="replace").splitlines()
    else:
        if doorstop_major >= 4:
            lines = [
                "[General]",
                f"enabled = {en_val}",
                f"target_assembly = {target_assembly_path}",
                "redirect_output_log = false",
                "",
            ]
        else:
            lines = [
                "[UnityDoorstop]",
                f"enabled={en_val}",
                f"targetAssembly={target_assembly_path}",
                "redirectOutputLog=false",
                "",
            ]
        if il2cpp_paths and doorstop_major >= 4:
            lines = with_il2cpp_paths(lines, *il2cpp_paths)
        ini_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return

    new_lines: list[str] = []
    seen_enabled = False
    seen_target = False
    in_main_section = False
    target_key = "target_assembly" if doorstop_major >= 4 else "targetAssembly"
    main_section = "[general]" if doorstop_major >= 4 else "[unitydoorstop]"

    for line in lines:
        stripped = line.strip()
        low = stripped.lower()
        if stripped.startswith("[") and stripped.endswith("]"):
            if in_main_section:
                if not seen_enabled:
                    new_lines.append(f"enabled = {en_val}")
                    seen_enabled = True
                if not seen_target and target_assembly_path:
                    new_lines.append(f"{target_key} = {target_assembly_path}")
                    seen_target = True
            in_main_section = low == main_section
            new_lines.append(line)
            continue

        if in_main_section and not stripped.startswith(("#", ";")) and "=" in stripped:
            k = stripped.split("=", 1)[0].strip().lower()
            if k == "enabled":
                new_lines.append(f"enabled = {en_val}")
                seen_enabled = True
                continue
            if k in ("target_assembly", "targetassembly"):
                if target_assembly_path:
                    new_lines.append(f"{target_key} = {target_assembly_path}")
                else:
                    new_lines.append(line)
                seen_target = True
                continue
        new_lines.append(line)

    if not seen_enabled or (target_assembly_path and not seen_target):
        if not in_main_section:
            new_lines.append("")
            new_lines.append("[General]" if doorstop_major >= 4 else "[UnityDoorstop]")
        if not seen_enabled:
            new_lines.append(f"enabled = {en_val}")
        if target_assembly_path and not seen_target:
            new_lines.append(f"{target_key} = {target_assembly_path}")

    if il2cpp_paths and doorstop_major >= 4:
        new_lines = with_il2cpp_paths(new_lines, *il2cpp_paths)
    ini_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


class GameLauncher:
    """
    Deploys Doorstop shims and launches games Modded or Vanilla:
    - Official Steam games: Steam Hybrid (recommended), Steam Direct CLI, or Direct Proton
    - Standalone / Local games: Direct Proton (isolated compatdata prefix), Wine, or Native Linux
    """

    def __init__(self, system: SystemInfo, storage: StorageManager) -> None:
        self.system = system
        self.storage = storage
        # Set by the server: the (offline-aware) session that downloads the Linux loader files, and its
        # progress bar
        self.http_session = None
        self.set_progress: Callable[..., None] = lambda active, text="": None

    def resolve_game_dir(self, game: GameDef) -> Optional[Path]:
        override = self.storage.settings.get_game_override(game.slug)
        if override.game_dir and Path(override.game_dir).is_dir():
            return Path(override.game_dir)
        if override.exe_path and Path(override.exe_path).is_file():
            return Path(override.exe_path).parent
        if game.detected_install_dir and Path(game.detected_install_dir).is_dir():
            root = Path(game.detected_install_dir)
            exe = find_game_executable(root, game)
            if exe and exe.is_file() and exe.parent != root:
                try:
                    exe.resolve().relative_to(root.resolve())
                    return exe.parent
                except ValueError:
                    pass
            return root
        if game.exe_path and Path(game.exe_path).is_file():
            return Path(game.exe_path).parent
        return None

    def resolve_steam_command(self) -> list[str]:
        custom = self.storage.settings.steam_executable.strip()
        if custom:
            return shlex.split(custom)
        if self.system.primary_steam and self.system.primary_steam.executable:
            return shlex.split(self.system.primary_steam.executable)
        found = shutil.which("steam")
        return [found] if found else ["/usr/bin/steam"]

    def resolve_launch_mode(self, game: GameDef) -> str:
        # Standalone / local games always launch directly via Proton, Wine, or native binary
        if game.is_standalone_local or not game.steam_appid:
            return "proton_direct"
        override = self.storage.settings.get_game_override(game.slug)
        return override.launch_mode or self.storage.settings.default_launch_mode or "steam_hybrid"

    def resolve_proton_path(self, game: GameDef) -> Optional[Path]:
        override = self.storage.settings.get_game_override(game.slug)
        if override.proton_path and Path(override.proton_path).is_file():
            return Path(override.proton_path)
        for inst in ([self.system.primary_steam] if self.system.primary_steam else []) + self.system.steam_installs:
            if not inst or not inst.proton_versions:
                continue
            protons = inst.proton_versions
            if override.proton_name and override.proton_name in protons:
                return Path(protons[override.proton_name])
            if "Proton - Experimental" in protons:
                return Path(protons["Proton - Experimental"])
            for name, p in sorted(protons.items(), reverse=True):
                if "ge-proton" in name.lower():
                    return Path(p)
            first = sorted(protons.items(), reverse=True)[0][1]
            return Path(first)
        return None

    def deploy_doorstop(
        self,
        game: GameDef,
        profile_name: str,
        game_dir: Path,
        modded: bool,
        own_bepinex_on: bool = False,
    ) -> tuple[int, Optional[Path]]:
        """Point the game folder's Doorstop at the profile (modded), or switch it off.

        `own_bepinex_on` leaves on the Doorstop of a BepInEx the user installed in the game folder themselves."""
        pdir = self.storage.profile_dir(game.slug, profile_name)
        doorstop_major = detect_doorstop_major_version(game_dir if own_bepinex_on else pdir)
        preloader = find_bepinex_preloader(pdir)

        manifest_path = game_dir / DEPLOY_MANIFEST
        deployed: list[str] = []
        for mp in (manifest_path, game_dir / LEGACY_DEPLOY_MANIFEST):
            if mp.is_file():
                try:
                    deployed.extend(json.loads(mp.read_text(encoding="utf-8")))
                except (OSError, json.JSONDecodeError):
                    pass

        if not game.is_windows_game:
            # A native Linux build gets Doorstop through its environment, from AT Launcher's own Linux files
            # (native_linux.py): nothing goes in its folder. Remove what AT Launcher put there before (only files
            # its manifest lists), and leave everything else, the user's own Doorstop included.
            for fname in [f for f in deployed if f in DOORSTOP_SHIM_FILES or f == "doorstop_libs"]:
                target = game_dir / fname
                try:
                    if target.is_dir() and not target.is_symlink():
                        shutil.rmtree(target)
                    else:
                        target.unlink(missing_ok=True)
                except OSError:
                    continue
                deployed = [f for f in deployed if f != fname]
            if manifest_path.is_file():
                try:
                    manifest_path.write_text(json.dumps(sorted(set(deployed)), indent=2), encoding="utf-8")
                except OSError:
                    pass
            return doorstop_major, preloader

        if modded:
            for fname in DOORSTOP_SHIM_FILES:
                src = pdir / fname
                if src.is_file():
                    if (game_dir / fname).is_file() and fname not in deployed:  # The user's own: put back later
                        shutil.copy2(game_dir / fname, game_dir / (fname + ORIGINAL_SUFFIX))
                    shutil.copy2(src, game_dir / fname)
                    if fname not in deployed:
                        deployed.append(fname)
            src_libs = pdir / "doorstop_libs"
            if src_libs.is_dir():
                dst_libs = game_dir / "doorstop_libs"
                if dst_libs.exists():
                    shutil.rmtree(dst_libs)
                shutil.copytree(src_libs, dst_libs)
                if "doorstop_libs" not in deployed:
                    deployed.append("doorstop_libs")

        ini_in_game = game_dir / "doorstop_config.ini"
        if modded and preloader:
            to_game_path = linux_to_wine_path if game.is_windows_game else (lambda p: str(Path(p).resolve()))
            runtime = il2cpp_runtime(preloader)
            update_doorstop_config_ini(
                ini_in_game,
                enabled=True,
                target_assembly_path=to_game_path(preloader),
                doorstop_major=doorstop_major,
                il2cpp_paths=(to_game_path(runtime[0]), to_game_path(runtime[1])) if runtime else None,
            )
            if "doorstop_config.ini" not in deployed:
                deployed.append("doorstop_config.ini")
        elif ini_in_game.is_file():
            update_doorstop_config_ini(
                ini_in_game,
                enabled=own_bepinex_on,
                target_assembly_path="",
                doorstop_major=doorstop_major,
            )

        if deployed or manifest_path.is_file():
            try:
                manifest_path.write_text(
                    json.dumps(sorted(set(deployed)), indent=2), encoding="utf-8"
                )
            except OSError:
                pass

        return doorstop_major, preloader

    @staticmethod
    def _put_back_original(target: Path) -> None:
        original = target.with_name(target.name + ORIGINAL_SUFFIX)
        if original.is_file() and not target.exists():
            try:
                original.replace(target)
            except OSError:
                pass

    def clean_game_dir(self, game_dir: str | Path, game_slug: str = "") -> list[str]:
        """Remove Doorstop files and, given the game's slug, undo any in-folder loader deploy."""
        gdir = Path(game_dir)
        removed: list[str] = []
        if unlink_profile_folder(gdir, self.storage.profiles_root):
            removed.append("BepInEx")
        if game_slug:
            err = restore_game_dir(gdir, game_dir_backup_root(self.storage.data_dir, game_slug), changed=removed)
            if err:
                raise RuntimeError(err)
        for mp_name in (DEPLOY_MANIFEST, LEGACY_DEPLOY_MANIFEST):
            manifest_path = gdir / mp_name
            if not manifest_path.is_file():
                continue
            try:
                tracked = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                tracked = []
            for rel in tracked:
                target = gdir / rel
                if target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
                    removed.append(rel)
                elif target.is_file() or target.is_symlink():
                    try:
                        target.unlink()
                        removed.append(rel)
                    except OSError:
                        pass
                self._put_back_original(target)
            try:
                manifest_path.unlink()
            except OSError:
                pass
        return sorted(set(removed))

    def _native_build_problem(
        self, game: GameDef, game_dir: Path, profile_dir: Path, loader, direct: bool
    ) -> Optional[str]:
        """Why a modded launch can't load the game's loader into the build that's installed, or None.

        Follows the game's "Versión del juego en Linux" setting: whichever build Steam installed (default), the
        Windows build through Proton, or the native Linux build. BepInEx loads into a native build the Linux
        way (see native_linux.py). MelonLoader is a Windows proxy DLL that a native build never loads, so the
        game would start without mods and without a word."""
        choice = self.storage.settings.get_game_override(game.slug).linux_build
        steam_game = bool(game.steam_appid) and not game.is_standalone_local
        if game.is_windows_game:
            if choice == "native" and steam_game:
                return (
                    f"Elegiste la versión de Linux de {game.name}, pero Steam tiene instalada la de Windows. En Steam: "
                    "Propiedades del juego → Compatibilidad → desmarca 'Forzar el uso de una herramienta de "
                    "compatibilidad de Steam Play' para que descargue la versión de Linux (si el juego la tiene), o "
                    "elige 'Automática' en Ajustes → Versión del juego en Linux."
                )
            return None
        if loader.deploys_into_game_dir and not loader.wine_dll_overrides:
            return None  # Hollow Knight Modding API, mod folders: work with any build
        if not loader.deploys_into_game_dir and choice != "proton":
            return None  # BepInEx: loaded the Linux way
        mods_name = loader.display_name if loader.deploys_into_game_dir else "BepInEx"
        if steam_game:
            how = (
                "Para usarlos, en Steam: Propiedades del juego → Compatibilidad → marca 'Forzar el uso de una "
                "herramienta de compatibilidad de Steam Play' y elige Proton. Steam descargará la versión de Windows "
                "y AT Launcher la usará."
            )
        else:
            how = "Para usarlos, elige el .exe de Windows del juego en Ajustes (se ejecutará con Proton)."
        if choice == "proton":
            return (
                f"Elegiste la versión de Windows de {game.name}, pero Steam tiene instalada la de Linux. {how} "
                "'Iniciar Vanilla' sigue funcionando."
            )
        return (
            f"{game.name} está instalado en su versión de Linux, y sus mods ({mods_name}) son para la versión de "
            f"Windows: se iniciaría sin mods. {how} 'Iniciar Vanilla' sigue funcionando."
        )

    def _prepare_native_doorstop(
        self, game: GameDef, profile_dir: Path, preloader: Path, emit: Callable[[str], None]
    ) -> tuple[Optional[DoorstopEnv], Optional[str]]:
        """The Linux Doorstop setup for a native build: downloads its files the first time. (env, error)"""
        il2cpp = is_il2cpp_preloader(preloader)
        pin = BEPINEX_IL2CPP_LINUX if il2cpp else DOORSTOP_LINUX
        self.set_progress(True, f"Preparando {pin.label} ...")
        try:
            runtime = ensure_runtime(
                pin, self.storage.data_dir, self.http_session, self.storage.downloads_cache_dir, emit
            )
            if il2cpp:
                install_libdobby(runtime, profile_dir)
            return doorstop_env(runtime, preloader, il2cpp), None
        except NativeSetupError as exc:
            return None, str(exc)
        except ChecksumMismatchError as exc:
            return None, f"{exc} No se usó. Vuelve a intentarlo más tarde o usa 'Iniciar Vanilla'."
        except Exception as exc:  # Offline, no internet, HTTP errors
            if is_connection_problem(exc) or is_connection_problem(exc.__cause__ or exc.__context__ or exc):
                return None, (
                    f"Para cargar mods en la versión de Linux de {game.name}, AT Launcher descarga una vez "
                    f"{pin.label}. {friendly_error(exc)} 'Iniciar Vanilla' sigue funcionando."
                )
            return None, f"No se pudo descargar {pin.label}: {exc}. 'Iniciar Vanilla' sigue funcionando."
        finally:
            self.set_progress(False, "")

    def _leave_steam_launch_file(
        self, game: GameDef, native_env: DoorstopEnv, emit: Callable[[str], None]
    ) -> Optional[str]:
        """Before Steam starts a native build: refresh the launch script and leave the game's launch file. A
        minute later, check the script used it; if not, remove it and say why in the game's log."""
        appid = str(game.steam_appid)
        data_dir = self.storage.data_dir
        try:
            write_wrapper(data_dir)
            created = write_launch_state(data_dir, appid, native_env)
        except (OSError, NativeSetupError) as exc:
            return f"No se pudo preparar el inicio con mods de {game.name}: {exc}"
        option = launch_option(data_dir)
        emit(f"[Linux] Mods cargados por la opción de lanzamiento de Steam: {option}")
        log_path = self.storage.logs_dir / f"proton-{game.slug}.log"

        def on_missed() -> None:
            try:
                with log_path.open("a", encoding="utf-8") as f:
                    f.write(
                        f"[Linux] {game.name} no pasó por el script de AT Launcher, así que se inició sin mods. "
                        f"Añade en Steam (Propiedades del juego → General → Opciones de lanzamiento): {option}\n"
                    )
            except OSError:
                pass

        watch_launch_state(data_dir, appid, created, on_missed)
        return None

    def build_doorstop_cli_args(
        self,
        modded: bool,
        preloader: Optional[Path],
        doorstop_major: int,
        is_windows: bool,
    ) -> list[str]:
        if doorstop_major >= 4:
            if modded and preloader:
                to_game_path = linux_to_wine_path if is_windows else (lambda p: str(Path(p).resolve()))
                args = ["--doorstop-enabled", "true", "--doorstop-target-assembly", to_game_path(preloader)]
                runtime = il2cpp_runtime(preloader)  # BepInEx IL2CPP: where its .NET runtime is (in the profile)
                if runtime:
                    args += [
                        "--doorstop-clr-runtime-coreclr-path",
                        to_game_path(runtime[0]),
                        "--doorstop-clr-corlib-dir",
                        to_game_path(runtime[1]),
                    ]
                return args
            return ["--doorstop-enabled", "false"]
        else:
            if modded and preloader:
                target = linux_to_wine_path(preloader) if is_windows else str(preloader.resolve())
                return ["--doorstop-enable", "true", "--doorstop-target", target]
            return ["--doorstop-enable", "false"]

    def _record_launch_start_and_watch(
        self,
        game: GameDef,
        proc: subprocess.Popen,
        proton_log_path: Optional[Path] = None,
    ) -> None:
        start_ts = int(time.time())
        ov = self.storage.settings.get_game_override(game.slug)
        ov.last_played_ts = start_ts
        self.storage.settings.last_game = game.slug
        self.storage.save_settings()

        def watcher() -> None:
            try:
                if proc.stdout and proton_log_path:
                    proton_log_path.parent.mkdir(parents=True, exist_ok=True)
                    with proton_log_path.open("a", encoding="utf-8", errors="replace") as lf:
                        lf.write(f"\n=== AT Launcher sesión iniciada ({time.strftime('%Y-%m-%d %H:%M:%S')}) ===\n")
                        for line in proc.stdout:
                            lf.write(line)
                            lf.flush()
                proc.wait()
            except Exception:
                pass
            finally:
                elapsed = max(0, int(time.time()) - start_ts)
                if elapsed >= 3:
                    ov2 = self.storage.settings.get_game_override(game.slug)
                    ov2.playtime_seconds += elapsed
                    ov2.last_played_ts = int(time.time())
                    self.storage.save_settings()

        threading.Thread(target=watcher, daemon=True).start()

    def launch(
        self,
        game: GameDef,
        profile_name: str,
        modded: bool = True,
        log_cb: Optional[Callable[[str], None]] = None,
    ) -> LaunchResult:
        def emit(msg: str) -> None:
            if log_cb:
                log_cb(msg)

        game_dir = self.resolve_game_dir(game)
        if not game_dir:
            return LaunchResult(
                ok=False,
                message=(
                    f"No se encontró la carpeta de instalación de {game.name}. "
                    "Configura su carpeta o ejecutable en Ajustes."
                ),
                command=[],
            )

        # If the game's executable lives in a subfolder (e.g. How to Fish/How to Fish/), clean up any stale
        # Doorstop files deployed into the outer Steam install dir by an older AT Launcher version.
        if game.detected_install_dir and Path(game.detected_install_dir).is_dir():
            outer_dir = Path(game.detected_install_dir)
            try:
                if outer_dir.resolve() != game_dir.resolve() and any(
                    (outer_dir / mp).is_file() for mp in (DEPLOY_MANIFEST, LEGACY_DEPLOY_MANIFEST)
                ):
                    stale_outer = self.clean_game_dir(outer_dir)
                    if stale_outer:
                        emit(
                            f"[AT Launcher] Limpiados {len(stale_outer)} archivos de Doorstop de la carpeta padre "
                            f"{outer_dir} (ejecutable en {game_dir})"
                        )
            except OSError:
                pass

        pdir = self.storage.profile_dir(game.slug, profile_name)
        override = self.storage.settings.get_game_override(game.slug)
        extra_args = shlex.split(override.extra_launch_args) if override.extra_launch_args.strip() else []
        mode = self.resolve_launch_mode(game)

        # Loaders that live in the game folder (HK Modding API, MelonLoader...) are copied in for a modded
        # launch; every other launch puts the original game files back first.
        loader = get_loader(game.mod_loader)
        in_folder = loader.deploys_into_game_dir
        backup_root = game_dir_backup_root(self.storage.data_dir, game.slug)
        if modded:
            direct = mode == "proton_direct" or game.is_standalone_local or not game.steam_appid
            native_err = self._native_build_problem(game, game_dir, pdir, loader, direct)
            if native_err:
                return LaunchResult(ok=False, message=native_err, command=[])
        if in_folder:
            # Doorstop files from when this game used BepInEx (its built-in loader changed, as Schedule I's did):
            # take them out, as switching the loader by hand does. Only files AT Launcher put there are touched.
            stale = self.clean_game_dir(game_dir)
            if stale:
                emit(f"[AT Launcher] {len(stale)} archivos de Doorstop (BepInEx) quitados de la carpeta del juego")
        if in_folder and modded:
            prep_err = prepare_in_folder_loader(
                loader,
                game_dir,
                pdir,
                profile_name,
                self.storage.load_installed_mods(game.slug, profile_name),
                backup_root,
                emit,
            )
        else:
            prep_err = restore_game_dir(game_dir, backup_root, emit)
        if prep_err:
            return LaunchResult(ok=False, message=prep_err, command=[])
        doorstop_modded = modded and not in_folder
        loader_args: list[str] = []
        if in_folder and modded:
            loader_args = loader_launch_args(
                loader,
                pdir,
                links_root_for(self.storage.data_dir),
                f"{game.slug}-{profile_name}",
                linux_to_wine_path_keep_links if game.is_windows_game else (lambda p: p),
            )
            for arg in loader_args:
                emit(f"[{loader.display_name}] Argumento de inicio: {arg}")

        preloader = find_bepinex_preloader(pdir)
        if doorstop_modded:
            if not preloader:
                hint = (
                    f"Instala '{game.bepinex_pack_name}' desde Thunderstore o importa BepInExPack (.zip) en Mod local."
                    if game.has_thunderstore
                    else "Importa BepInExPack (.zip) con el botón '+ Mod local' o usa 'Iniciar Vanilla'."
                )
                return LaunchResult(
                    ok=False,
                    message=f"BepInExPack no está instalado en el perfil '{profile_name}'. {hint}",
                    command=[],
                )
            if is_il2cpp_preloader(preloader) and il2cpp_runtime(preloader) is None:
                return LaunchResult(
                    ok=False,
                    message=(
                        f"Al BepInEx IL2CPP del perfil '{profile_name}' le falta su carpeta 'dotnet' (el entorno .NET "
                        "con el que carga los mods). Reinstala BepInExPack_IL2CPP o usa 'Iniciar Vanilla'."
                    ),
                    command=[],
                )
            mods = self.storage.load_installed_mods(game.slug, profile_name)
            bep_mod = next((m for m in mods if m.is_bepinex_pack), None)
            if bep_mod and not bep_mod.enabled:
                return LaunchResult(
                    ok=False,
                    message=(
                        f"'{bep_mod.full_name}' está desactivado en el perfil '{profile_name}'. "
                        "Actívalo o usa 'Iniciar Vanilla'."
                    ),
                    command=[],
                )
            if configure_bepinex_console(pdir, enable_console=override.bepinex_console):
                state_lbl = "activada" if override.bepinex_console else "ocultada (logs en disco activos)"
                emit(f"[BepInEx] Consola externa {state_lbl} en BepInEx.cfg")

        # A native Linux build gets BepInEx the Linux way: Doorstop's Linux library, preloaded
        native_env: Optional[DoorstopEnv] = None
        if doorstop_modded and preloader and not game.is_windows_game:
            native_env, native_err = self._prepare_native_doorstop(game, pdir, preloader, emit)
            if native_err:
                return LaunchResult(ok=False, message=native_err, command=[])
        if native_env is None and game.steam_appid:
            clear_launch_state(self.storage.data_dir, str(game.steam_appid))  # A start from Steam stays vanilla

        own_bepinex = in_folder and loader.works_with_own_bepinex and has_own_bepinex(game_dir)
        doorstop_major, preloader = self.deploy_doorstop(
            game=game,
            profile_name=profile_name,
            game_dir=game_dir,
            modded=doorstop_modded,
            own_bepinex_on=own_bepinex and modded,
        )
        if own_bepinex:
            emit(f"[BepInEx] BepInEx de la carpeta del juego {'activado' if modded else 'desactivado (Vanilla)'}")
        launch_note = ""
        if doorstop_modded and is_il2cpp_preloader(preloader) and game.is_windows_game:
            linked = link_profile_folder(game_dir, pdir, self.storage.profiles_root)
            if linked == "occupied":
                launch_note = f" Aviso: {occupied_warning(game.name)}"
                emit(f"[BepInEx]{launch_note}")
            elif linked == "failed":
                emit("[BepInEx] No se pudo enlazar la carpeta BepInEx del perfil en la del juego; algunos mods la buscan ahí")
        else:
            unlink_profile_folder(game_dir, self.storage.profiles_root)
        if not in_folder:
            emit(
                f"[AT Launcher] Doorstop v{doorstop_major} {'activado' if modded else 'desactivado (Vanilla)'} en {game_dir}"
            )
        dll_overrides = list(loader.wine_dll_overrides) if in_folder else ["winhttp"]
        if own_bepinex and "winhttp" not in dll_overrides:
            dll_overrides.append("winhttp")

        proton_bin = self.resolve_proton_path(game)
        steam_root = self.system.primary_steam.root_path if self.system.primary_steam else None

        if modded and game.is_windows_game and game.detected_compatdata_dir:
            if self.storage.settings.auto_fix_winhttp and override.auto_fix_winhttp:
                for dll in dll_overrides:
                    _, reg_msg = ensure_dll_override(
                        game.detected_compatdata_dir,
                        dll,
                        "native,builtin",
                        proton_bin=proton_bin,
                        steam_root=steam_root,
                        auto_init_prefix=game.is_standalone_local,
                    )
                    emit(f"[Proton] {reg_msg}")

        if mode == "proton_direct" or game.is_standalone_local or not game.steam_appid:
            return self._launch_direct(
                game=game,
                game_dir=game_dir,
                profile_dir=pdir,
                modded=modded,
                preloader=preloader,
                doorstop_major=doorstop_major,
                extra_args=extra_args,
                emit=emit,
                use_doorstop=not in_folder,
                dll_overrides=dll_overrides,
                loader_args=loader_args,
                native_env=native_env,
            )

        native_hint = ""
        if native_env is not None:
            native_err = self._leave_steam_launch_file(game, native_env, emit)
            if native_err:
                return LaunchResult(ok=False, message=native_err, command=[])
            appid = str(game.steam_appid)
            ran_ts, _mode = last_script_run(self.storage.data_dir, appid)
            if not ran_ts or last_launch_missed(self.storage.data_dir, appid):
                native_hint = (
                    " Si el juego inicia sin mods, añade una vez en Steam (Propiedades del juego → General → "
                    f"Opciones de lanzamiento): {launch_option(self.storage.data_dir)}"
                )

        steam_cmd = self.resolve_steam_command()
        cmd = [*steam_cmd, "-applaunch", str(game.steam_appid)]
        if mode == "steam_cli" and not in_folder and game.is_windows_game:
            cmd.extend(
                self.build_doorstop_cli_args(
                    modded=modded,
                    preloader=preloader,
                    doorstop_major=doorstop_major,
                    is_windows=game.is_windows_game,
                )
            )
        cmd.extend(loader_args)  # Loaders without a config file (MelonLoader) get their profile path here
        cmd.extend(extra_args)

        proton_log = self.storage.logs_dir / f"proton-{game.slug}.log"
        proton_log.parent.mkdir(parents=True, exist_ok=True)
        proton_log.write_text(
            f"[Steam] Ejecutando ({mode}): {' '.join(shlex.quote(c) for c in cmd)}\n",
            encoding="utf-8",
        )

        emit(f"[Steam] Ejecutando: {' '.join(shlex.quote(c) for c in cmd)}")
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self._record_launch_start_and_watch(game, proc, None)
            mode_label = "con Mods" if modded else "Vanilla"
            return LaunchResult(
                ok=True,
                message=f"Iniciando {game.name} ({mode_label}) mediante Steam...{native_hint}{launch_note}",
                command=cmd,
                process=proc,
            )
        except OSError as exc:
            return LaunchResult(
                ok=False,
                message=f"Error al ejecutar Steam ({steam_cmd[0]}): {exc}",
                command=cmd,
            )

    def _launch_direct(
        self,
        game: GameDef,
        game_dir: Path,
        profile_dir: Path,
        modded: bool,
        preloader: Optional[Path],
        doorstop_major: int,
        extra_args: list[str],
        emit: Callable[[str], None],
        use_doorstop: bool = True,
        dll_overrides: Optional[list[str]] = None,
        loader_args: Optional[list[str]] = None,
        native_env: Optional[DoorstopEnv] = None,
    ) -> LaunchResult:
        override = self.storage.settings.get_game_override(game.slug)
        exe: Optional[Path] = None
        if override.exe_path and Path(override.exe_path).is_file():
            exe = Path(override.exe_path)
        elif game.exe_path and Path(game.exe_path).is_file():
            exe = Path(game.exe_path)
        else:
            exe = find_game_executable(game_dir, game)

        if not exe:
            return LaunchResult(
                ok=False,
                message=f"No se encontró el ejecutable de {game.name} en {game_dir}. Selecciónalo en Ajustes.",
                command=[],
            )

        env = os.environ.copy()
        appid_hint = game.steam_appid or game.artwork_appid
        if appid_hint:
            env.setdefault("SteamAppId", str(appid_hint))
            env.setdefault("SteamGameId", str(appid_hint))

        doorstop_args = (
            self.build_doorstop_cli_args(
                modded=modded,
                preloader=preloader,
                doorstop_major=doorstop_major,
                is_windows=game.is_windows_game,
            )
            if use_doorstop and (modded or preloader) and game.is_windows_game
            else []
        )
        dll_overrides = ["winhttp"] if dll_overrides is None else dll_overrides
        doorstop_args = [*doorstop_args, *(loader_args or [])]

        runner_label = "Nativo Linux"
        if game.is_windows_game:
            use_wine_only = game.runner == "wine" and self.system.wine_executable
            proton_bin = None if use_wine_only else self.resolve_proton_path(game)

            compat = Path(game.detected_compatdata_dir or (self.storage.compatdata_root / game.slug))
            compat.mkdir(parents=True, exist_ok=True)

            if modded and dll_overrides:
                prev = env.get("WINEDLLOVERRIDES", "")
                ours = ";".join(f"{d}=n,b" for d in dll_overrides)
                env["WINEDLLOVERRIDES"] = f"{ours};{prev}" if prev else ours

            if proton_bin and proton_bin.is_file():
                runner_label = proton_bin.parent.name
                if self.system.primary_steam:
                    env["STEAM_COMPAT_CLIENT_INSTALL_PATH"] = self.system.primary_steam.root_path
                env["STEAM_COMPAT_DATA_PATH"] = str(compat)
                mounts = [
                    str(game_dir.resolve()),
                    str(profile_dir.resolve()),
                    str(self.storage.data_dir.resolve()),
                    str(compat.resolve()),
                ]
                if self.system.primary_steam:
                    mounts.append(str(Path(self.system.primary_steam.root_path).resolve()))
                env["STEAM_COMPAT_MOUNTS"] = ":".join(dict.fromkeys(mounts))
                cmd = [str(proton_bin), "run", str(exe), *doorstop_args, *extra_args]
            elif self.system.wine_executable:
                runner_label = "Wine"
                env["WINEPREFIX"] = str(compat / "pfx")
                (compat / "pfx").mkdir(parents=True, exist_ok=True)
                cmd = [self.system.wine_executable, str(exe), *doorstop_args, *extra_args]
            else:
                return LaunchResult(
                    ok=False,
                    message=(
                        "No se encontró Proton ni Wine instalado para ejecutar este juego .exe. "
                        "Instala Proton en Steam o Wine en tu sistema."
                    ),
                    command=[],
                )
        else:
            if not os.access(exe, os.X_OK):
                try:
                    exe.chmod(exe.stat().st_mode | 0o755)
                except OSError:
                    pass
            if modded and native_env is not None:
                env = native_env.apply(env)
                emit(f"[Linux] Doorstop: LD_PRELOAD={env['LD_PRELOAD']}")
            elif use_doorstop or preloader:
                env["DOORSTOP_ENABLE"] = "FALSE"
                env["DOORSTOP_ENABLED"] = "0"
            cmd = [str(exe), *doorstop_args, *extra_args]

        proton_log = self.storage.logs_dir / f"proton-{game.slug}.log"
        emit(f"[{runner_label}] Ejecutando: {' '.join(shlex.quote(c) for c in cmd)}")
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(exe.parent if exe.parent.is_dir() else game_dir),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                start_new_session=True,
            )
            self._record_launch_start_and_watch(game, proc, proton_log)
            mode_label = "con Mods" if modded else "Vanilla"
            return LaunchResult(
                ok=True,
                message=f"Iniciando {game.name} ({mode_label}) directamente con {runner_label}...",
                command=cmd,
                process=proc,
            )
        except OSError as exc:
            return LaunchResult(
                ok=False,
                message=f"Error al ejecutar {exe.name}: {exc}",
                command=cmd,
            )
