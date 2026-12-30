"""Native Windows game launcher: Doorstop v3/v4 deployment, Steam Hybrid/Direct, and Direct .exe launch for standalone local games."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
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

from ..models import GameDef, SystemInfo
from .storage import StorageManager
from .system_detect import find_game_executable

DEPLOY_MANIFEST = ".atlauncher_deployed.json"
# Added to a Doorstop file the user had in the game folder before AT Launcher put its own there
ORIGINAL_SUFFIX = ".atlauncher-original"
DOORSTOP_SHIM_FILES = [
    "winhttp.dll",
    "version.dll",
    "doorstop_config.ini",
    ".doorstop_version",
]


@dataclass
class LaunchResult:
    ok: bool
    message: str
    command: list[str]
    process: Optional[subprocess.Popen] = None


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
    Sanitize `<profile>\\BepInEx\\config\\BepInEx.cfg`:
    - Hide external console window by default (`enable_console=False`) while keeping `[Logging.Disk]` active.
    - Upgrade `LogLevels = None` to `Fatal, Error, Warning, Message, Info` so the console never appears stalled.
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
        ini_path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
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
    ini_path.write_text("\r\n".join(new_lines) + "\r\n", encoding="utf-8")


class GameLauncher:
    """
    Native Windows Launcher:
    - Official Steam games: Steam Hybrid (winhttp.dll + doorstop_config.ini + steam.exe -applaunch), Steam Direct, or Direct .exe
    - Standalone / Portable / Local .exe games: Direct native .exe execution
    """

    def __init__(self, system: SystemInfo, storage: StorageManager) -> None:
        self.system = system
        self.storage = storage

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

    def resolve_steam_executable(self) -> str:
        custom = self.storage.settings.steam_executable.strip()
        if custom:
            return custom
        if self.system.primary_steam and self.system.primary_steam.executable:
            return self.system.primary_steam.executable
        return r"C:\Program Files (x86)\Steam\steam.exe"

    def resolve_launch_mode(self, game: GameDef) -> str:
        if game.is_standalone_local or not game.steam_appid:
            return "exe_direct"
        override = self.storage.settings.get_game_override(game.slug)
        mode = override.launch_mode or self.storage.settings.default_launch_mode or "steam_hybrid"
        if mode == "proton_direct":
            return "exe_direct"
        return mode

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
        if manifest_path.is_file():
            try:
                deployed.extend(json.loads(manifest_path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                pass

        if modded:
            for fname in DOORSTOP_SHIM_FILES:
                src = pdir / fname
                if src.is_file():
                    dst = game_dir / fname
                    if dst.is_file() and fname not in deployed:  # The user's own: put back by clean_game_dir
                        shutil.copy2(dst, game_dir / (fname + ORIGINAL_SUFFIX))
                    if dst.exists():
                        try:
                            os.chmod(dst, stat.S_IWRITE)
                        except OSError:
                            pass
                    shutil.copy2(src, dst)
                    if fname not in deployed:
                        deployed.append(fname)

        ini_in_game = game_dir / "doorstop_config.ini"
        if modded and preloader:
            # Native Windows path directly to <profile>\BepInEx\core\BepInEx.Preloader.dll!
            native_target = str(preloader.resolve())
            runtime = il2cpp_runtime(preloader)
            update_doorstop_config_ini(
                ini_in_game,
                enabled=True,
                target_assembly_path=native_target,
                doorstop_major=doorstop_major,
                il2cpp_paths=(str(runtime[0].resolve()), str(runtime[1].resolve())) if runtime else None,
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

        if deployed:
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
        manifest_path = gdir / DEPLOY_MANIFEST
        if not manifest_path.is_file():
            return removed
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
                    os.chmod(target, stat.S_IWRITE)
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

    def build_doorstop_cli_args(
        self,
        modded: bool,
        preloader: Optional[Path],
        doorstop_major: int,
    ) -> list[str]:
        if doorstop_major >= 4:
            if modded and preloader:
                args = ["--doorstop-enabled", "true", "--doorstop-target-assembly", str(preloader.resolve())]
                runtime = il2cpp_runtime(preloader)  # BepInEx IL2CPP: where its .NET runtime is (in the profile)
                if runtime:
                    args += [
                        "--doorstop-clr-runtime-coreclr-path",
                        str(runtime[0].resolve()),
                        "--doorstop-clr-corlib-dir",
                        str(runtime[1].resolve()),
                    ]
                return args
            return ["--doorstop-enabled", "false"]
        else:
            if modded and preloader:
                return ["--doorstop-enable", "true", "--doorstop-target", str(preloader.resolve())]
            return ["--doorstop-enable", "false"]

    def _record_launch_start_and_watch(
        self,
        game: GameDef,
        proc: subprocess.Popen,
        game_log_path: Optional[Path] = None,
    ) -> None:
        start_ts = int(time.time())
        ov = self.storage.settings.get_game_override(game.slug)
        ov.last_played_ts = start_ts
        self.storage.settings.last_game = game.slug
        self.storage.save_settings()

        def watcher() -> None:
            try:
                if proc.stdout and game_log_path:
                    game_log_path.parent.mkdir(parents=True, exist_ok=True)
                    with game_log_path.open("a", encoding="utf-8", errors="replace") as lf:
                        lf.write(f"\n=== AT Launcher Windows sesión iniciada ({time.strftime('%Y-%m-%d %H:%M:%S')}) ===\n")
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
                message=f"No se encontró la carpeta de instalación de {game.name}. Configúrala en Ajustes.",
                command=[],
            )

        # Clean stale Doorstop files from an outer Steam folder when the executable lives in a subfolder.
        if game.detected_install_dir and Path(game.detected_install_dir).is_dir():
            outer_dir = Path(game.detected_install_dir)
            try:
                if outer_dir.resolve() != game_dir.resolve() and (outer_dir / DEPLOY_MANIFEST).is_file():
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
        extra_args = shlex.split(override.extra_launch_args, posix=(sys.platform != "win32")) if override.extra_launch_args.strip() else []
        mode = self.resolve_launch_mode(game)

        # Loaders that live in the game folder (HK Modding API, MelonLoader...) are copied in for a modded
        # launch; every other launch puts the original game files back first.
        loader = get_loader(game.mod_loader)
        in_folder = loader.deploys_into_game_dir
        backup_root = game_dir_backup_root(self.storage.data_dir, game.slug)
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
                loader, pdir, links_root_for(self.storage.data_dir), f"{game.slug}-{profile_name}", lambda p: p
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
                    message=f"'{bep_mod.full_name}' está desactivado en '{profile_name}'. Actívalo o usa 'Iniciar Vanilla'.",
                    command=[],
                )
            if configure_bepinex_console(pdir, enable_console=override.bepinex_console):
                state_lbl = "activada" if override.bepinex_console else "ocultada (logs en disco activos)"
                emit(f"[BepInEx] Consola externa {state_lbl} en BepInEx.cfg")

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
        if doorstop_modded and is_il2cpp_preloader(preloader):
            linked = link_profile_folder(game_dir, pdir, self.storage.profiles_root)
            if linked == "occupied":
                launch_note = f" Aviso: {occupied_warning(game.name)}"
                emit(f"[BepInEx]{launch_note}")
            elif linked == "failed":
                emit("[BepInEx] No se pudo enlazar la carpeta BepInEx del perfil en la del juego; algunos mods la buscan ahí")
        else:
            unlink_profile_folder(game_dir, self.storage.profiles_root)
        if not in_folder:
            emit(f"[AT Launcher] Doorstop v{doorstop_major} {'activado' if modded else 'desactivado (Vanilla)'} en {game_dir}")

        if mode == "exe_direct" or game.is_standalone_local or not game.steam_appid:
            return self._launch_exe_direct(
                game=game,
                game_dir=game_dir,
                modded=modded,
                preloader=preloader,
                doorstop_major=doorstop_major,
                extra_args=extra_args,
                emit=emit,
                use_doorstop=not in_folder,
                loader_args=loader_args,
            )

        steam_exe = self.resolve_steam_executable()
        cmd = [steam_exe, "-applaunch", str(game.steam_appid)]
        if mode == "steam_cli" and not in_folder:
            cmd.extend(self.build_doorstop_cli_args(modded=modded, preloader=preloader, doorstop_major=doorstop_major))
        cmd.extend(loader_args)  # Loaders without a config file (MelonLoader) get their profile path here
        cmd.extend(extra_args)

        game_log = self.storage.logs_dir / f"process-{game.slug}.log"
        game_log.parent.mkdir(parents=True, exist_ok=True)
        game_log.write_text(f"[Steam] Ejecutando ({mode}): {' '.join(cmd)}\n", encoding="utf-8")

        popen_kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            popen_kwargs["start_new_session"] = True

        try:
            proc = subprocess.Popen(cmd, **popen_kwargs)
            self._record_launch_start_and_watch(game, proc, None)
            mode_label = "con Mods" if modded else "Vanilla"
            return LaunchResult(
                ok=True,
                message=f"Iniciando {game.name} ({mode_label}) mediante Steam...{launch_note}",
                command=cmd,
                process=proc,
            )
        except OSError as exc:
            return LaunchResult(
                ok=False,
                message=f"Error al ejecutar Steam ({steam_exe}): {exc}",
                command=cmd,
            )

    def _launch_exe_direct(
        self,
        game: GameDef,
        game_dir: Path,
        modded: bool,
        preloader: Optional[Path],
        doorstop_major: int,
        extra_args: list[str],
        emit: Callable[[str], None],
        use_doorstop: bool = True,
        loader_args: Optional[list[str]] = None,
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
                message=f"No se encontró el archivo .exe de {game.name} en {game_dir}. Selecciónalo en Ajustes.",
                command=[],
            )

        env = os.environ.copy()
        appid_hint = game.steam_appid or game.artwork_appid
        if appid_hint:
            env.setdefault("SteamAppId", str(appid_hint))
            env.setdefault("SteamGameId", str(appid_hint))

        doorstop_args = (
            self.build_doorstop_cli_args(modded=modded, preloader=preloader, doorstop_major=doorstop_major)
            if use_doorstop and (modded or preloader)
            else []
        )
        cmd = [str(exe), *doorstop_args, *(loader_args or []), *extra_args]
        emit(f"[Directo Win64] Ejecutando: {' '.join(cmd)}")

        game_log = self.storage.logs_dir / f"process-{game.slug}.log"
        popen_kwargs: dict = {
            "cwd": str(exe.parent if exe.parent.is_dir() else game_dir),
            "env": env,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "text": True,
            "errors": "replace",
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            popen_kwargs["start_new_session"] = True

        try:
            proc = subprocess.Popen(cmd, **popen_kwargs)
            self._record_launch_start_and_watch(game, proc, game_log)
            mode_label = "con Mods" if modded else "Vanilla"
            return LaunchResult(
                ok=True,
                message=f"Iniciando {game.name} ({mode_label}) directamente ({exe.name})...",
                command=cmd,
                process=proc,
            )
        except OSError as exc:
            return LaunchResult(
                ok=False,
                message=f"Error al ejecutar {exe.name}: {exc}",
                command=cmd,
            )
