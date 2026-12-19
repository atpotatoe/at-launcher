"""Mods for native Linux builds of Unity games, loaded the way BepInEx's own Linux release does it.

Thunderstore's BepInEx packs are made for Windows. Their plugins and configs work in a native Linux build too;
what differs is how BepInEx gets into the game. On Linux, Doorstop is a library (libdoorstop.so) preloaded with
LD_PRELOAD and set up with DOORSTOP_* variables (what BepInEx's run_bepinex.sh does), and BepInEx IL2CPP also
needs the Linux build of its .NET runtime. AT Launcher downloads those files once from their official releases,
pinned by SHA256, into <data>/runtimes/. The only file it adds to a profile is libdobby.so, which BepInEx IL2CPP
loads from its core folder, next to the pack's dobby.dll.

When Steam starts the game, the variables reach it through a small script the user sets once as the game's
Steam launch option ("<script>" %command%). Right before a modded launch, AT Launcher leaves a launch file for
the game; the script uses it once, within STATE_MAX_AGE seconds. Started from Steam alone, the game runs as
always, without mods.
"""

from __future__ import annotations

import os
import shutil
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from atlauncher_shared.loaders.base import is_safe_relpath
from atlauncher_shared.sources.base import download_verified

from .vdf_parser import read_launch_options

LIBDOORSTOP = "libdoorstop.so"
READY_MARKER = ".atlauncher_ready"
WRAPPER_NAME = "atlauncher-steam.sh"
STATE_DIR_NAME = "steam-launch"
STATE_MAX_AGE = 120  # Seconds a launch file stays usable: Steam may first sync saves or update the game
STATE_CHECK_DELAY = STATE_MAX_AGE + 15.0  # When AT Launcher checks the script used it: after its window closes


@dataclass(frozen=True)
class PinnedRuntime:
    """An official Linux loader archive, pinned by SHA256, and the files AT Launcher takes from it."""

    key: str  # Its folder under <data>/runtimes/
    url: str
    sha256: str
    members: tuple[tuple[str, str], ...]  # (file, or folder ending in '/', in the archive; where it goes)
    label: str = ""


# Doorstop 4.5.0, the version Thunderstore's BepInEx 5 packs ship (enough for Mono games; 32 KB)
DOORSTOP_LINUX = PinnedRuntime(
    key="doorstop-4.5.0-linux-x64",
    url="https://github.com/NeighTools/UnityDoorstop/releases/download/v4.5.0/doorstop_linux_release_4.5.0.zip",
    sha256="732dd123f0b7e1165329633b9b998fa91c14046dd37af6f63a318937ebad47d4",
    members=(("x64/libdoorstop.so", LIBDOORSTOP),),
    label="Doorstop 4.5.0 (Linux)",
)

# BepInEx 6.0.0-be.788 for Linux, the build BepInExPack_IL2CPP 6.0.788 is made from: its Doorstop, its .NET
# runtime and libdobby.so (33 MB). Its other core files are the same as the pack's.
BEPINEX_IL2CPP_LINUX = PinnedRuntime(
    key="bepinex-il2cpp-6.0.0-be.788-linux-x64",
    url=(
        "https://builds.bepinex.dev/projects/bepinex_be/788/"
        "BepInEx-Unity.IL2CPP-linux-x64-6.0.0-be.788%2B5b766a3.zip"
    ),
    sha256="b9428e9f4b03f863114fe049ea8f578a45cd92ac68358136cd35b3fd6b3650c2",
    members=(
        (LIBDOORSTOP, LIBDOORSTOP),
        ("dotnet/", "dotnet/"),
        ("BepInEx/core/libdobby.so", "libdobby.so"),
    ),
    label="BepInEx IL2CPP be.788 (Linux)",
)


class NativeSetupError(RuntimeError):
    """A problem preparing the Linux loader files, worded for the user."""


@dataclass(frozen=True)
class NativeRuntime:
    root: Path

    @property
    def libdoorstop(self) -> Path:
        return self.root / LIBDOORSTOP

    @property
    def dotnet_dir(self) -> Path:
        return self.root / "dotnet"

    @property
    def libdobby(self) -> Path:
        return self.root / "libdobby.so"


def runtime_dir(data_dir: Path, pin: PinnedRuntime) -> Path:
    return Path(data_dir) / "runtimes" / pin.key


def runtime_ready(root: Path, pin: PinnedRuntime) -> bool:
    try:
        return (root / READY_MARKER).read_text(encoding="utf-8").strip() == pin.sha256
    except OSError:
        return False


def _member_target(name: str, pin: PinnedRuntime) -> Optional[str]:
    for src, dst in pin.members:
        if src.endswith("/"):
            if name.startswith(src) and len(name) > len(src):
                return dst + name[len(src) :]
        elif name == src:
            return dst
    return None


def extract_runtime(archive: Path, pin: PinnedRuntime, root: Path) -> None:
    """Take the pinned files out of `archive` into `root`, replacing what was there, all or nothing."""
    root.parent.mkdir(parents=True, exist_ok=True)
    tmp = root.with_name(f".{root.name}.tmp{os.getpid()}")
    shutil.rmtree(tmp, ignore_errors=True)
    found = {src: False for src, _ in pin.members}
    try:
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                name = info.filename.replace("\\", "/")
                if info.is_dir():
                    continue
                rel = _member_target(name, pin)
                if rel is None or not is_safe_relpath(tuple(rel.split("/"))):
                    continue
                dest = tmp.joinpath(*rel.split("/"))
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src_f, dest.open("wb") as out:
                    shutil.copyfileobj(src_f, out, 1024 * 1024)
                for src, _ in pin.members:
                    if name == src or (src.endswith("/") and name.startswith(src)):
                        found[src] = True
        missing = [src for src, ok in found.items() if not ok]
        if missing:
            raise NativeSetupError(f"{pin.label or pin.key}: el archivo descargado no trae {', '.join(missing)}.")
        (tmp / READY_MARKER).write_text(pin.sha256 + "\n", encoding="utf-8")
        if root.exists():
            shutil.rmtree(root)
        tmp.rename(root)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def ensure_runtime(
    pin: PinnedRuntime,
    data_dir: Path,
    session: Any,
    downloads_dir: Path,
    emit: Callable[[str], None] = lambda _m: None,
) -> NativeRuntime:
    """The Linux loader files of `pin`, downloaded and unpacked the first time they're needed."""
    root = runtime_dir(data_dir, pin)
    if runtime_ready(root, pin):
        return NativeRuntime(root)
    if session is None:
        raise NativeSetupError(f"No se pudo descargar {pin.label or pin.key}: no hay conexión configurada.")
    archive = Path(downloads_dir) / f"{pin.key}.zip"
    emit(f"[Linux] Descargando {pin.label or pin.key} (una sola vez)...")
    download_verified(session, pin.url, archive, pin.sha256, timeout=300.0)
    try:
        extract_runtime(archive, pin, root)
    finally:
        try:
            archive.unlink()
        except OSError:
            pass
    emit(f"[Linux] {pin.label or pin.key} listo en {root}")
    return NativeRuntime(root)


def install_libdobby(runtime: NativeRuntime, profile_dir: Path) -> Optional[Path]:
    """Put libdobby.so in the profile's BepInEx/core, where BepInEx IL2CPP looks for it on Linux."""
    src = runtime.libdobby
    dest = Path(profile_dir) / "BepInEx" / "core" / "libdobby.so"
    if not src.is_file() or not dest.parent.is_dir():
        return None
    try:
        if dest.is_file() and dest.stat().st_size == src.stat().st_size and dest.read_bytes() == src.read_bytes():
            return dest
    except OSError:
        pass
    shutil.copy2(src, dest)
    return dest


@dataclass(frozen=True)
class DoorstopEnv:
    """What Doorstop needs in a native Linux game's environment."""

    values: Mapping[str, str]  # DOORSTOP_* variables
    library_dirs: tuple[str, ...]  # Put first on LD_LIBRARY_PATH
    preload: str = LIBDOORSTOP  # Put first on LD_PRELOAD, by name: LD_PRELOAD splits on spaces, so never a path

    def apply(self, env: Mapping[str, str]) -> dict[str, str]:
        out = dict(env)
        out.update(self.values)
        prev_dirs = env.get("LD_LIBRARY_PATH", "")
        out["LD_LIBRARY_PATH"] = ":".join([*self.library_dirs, *([prev_dirs] if prev_dirs else [])])
        prev = env.get("LD_PRELOAD", "").strip()
        out["LD_PRELOAD"] = f"{self.preload}:{prev}" if prev else self.preload
        return out


def doorstop_env(runtime: NativeRuntime, preloader: Path, il2cpp: bool) -> DoorstopEnv:
    target = str(Path(preloader).resolve())
    values = {"DOORSTOP_ENABLED": "1", "DOORSTOP_TARGET_ASSEMBLY": target}
    dirs = [str(runtime.root.resolve())]
    if il2cpp:
        dotnet = runtime.dotnet_dir.resolve()
        values["DOORSTOP_CLR_RUNTIME_CORECLR_PATH"] = str(dotnet / "libcoreclr.so")
        values["DOORSTOP_CLR_CORLIB_DIR"] = str(dotnet)
        dirs.append(str(dotnet))
    if any(":" in d for d in dirs):
        raise NativeSetupError(
            "La carpeta de datos de AT Launcher tiene ':' en su ruta, y Linux no puede cargar librerías desde ahí. "
            "Elige otra carpeta de datos en Ajustes."
        )
    if any("\n" in v or "\r" in v for v in values.values()):
        raise NativeSetupError("La ruta del perfil tiene un salto de línea; cambia el nombre del perfil.")
    return DoorstopEnv(values, tuple(dirs))


# --- The Steam launch script -------------------------------------------------------------------------------


def wrapper_path(data_dir: Path) -> Path:
    return Path(data_dir) / WRAPPER_NAME


def state_dir(data_dir: Path) -> Path:
    return Path(data_dir) / STATE_DIR_NAME


def launch_option(data_dir: Path) -> str:
    """What the user puts in the game's Steam launch options."""
    return f'"{wrapper_path(data_dir)}" %command%'


def _sh_quote(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


WRAPPER_TEMPLATE = r"""#!/bin/sh
# AT Launcher: loads BepInEx into native Linux games that Steam starts.
#
# Set it once in Steam (game > Properties > General > Launch options):
#   "@SELF@" %command%
#
# The game gets its mods only when AT Launcher has just started it: AT Launcher leaves a launch file in
# @STATE_DIR@ that this script uses once, within @MAX_AGE@ seconds. Started from Steam alone, the
# game runs as always. AT Launcher rewrites this file; changes to it are lost.

self=@SELF_Q@
state_dir=@STATE_Q@
marker=--atlauncher-game

if [ "$#" -eq 0 ]; then
    echo "AT Launcher: put this in the game's Steam launch options: \"$self\" %command%" >&2
    exit 64
fi

if [ "$1" = "$marker" ] && [ "$#" -ge 3 ]; then
    appid=$2
    shift 2
else
    appid=${SteamAppId:-}
    for arg in "$@"; do
        case $arg in
            AppId=*) appid=${arg#AppId=} ;;
        esac
    done
    # Steam's %command% starts its helpers first (reaper, its launch wrapper, the Steam Linux Runtime) and
    # then the game, from the game's folder. Run this script again right before the game, so the library
    # is loaded into the game alone, inside the runtime's container.
    game_dir=${PWD%/}
    before=0
    if [ -n "$game_dir" ]; then
        for arg in "$@"; do
            case $arg in
                "$game_dir"/*) break ;;
            esac
            before=$((before + 1))
        done
    fi
    if [ "$before" -ge "$#" ]; then
        echo "AT Launcher: the game was not found in Steam's command; it starts without mods." >&2
        exec "$@"
    fi
    # $arg is the game. A Windows build (run through Proton) loads its mods the Windows way: leave it alone.
    case $arg in
        *.[eE][xX][eE] | *.[bB][aA][tT] | *.[mM][sS][iI]) exec "$@" ;;
    esac
    if [ "$before" -gt 0 ]; then
        i=0
        total=$#
        while [ "$i" -lt "$total" ]; do
            if [ "$i" -eq "$before" ]; then
                set -- "$@" "$self" "$marker" "$appid"
            fi
            set -- "$@" "$1"
            shift
            i=$((i + 1))
        done
        exec "$@"
    fi
fi

case $appid in
    '' | *[!0-9]*) exec "$@" ;;
esac
now=$(date +%s 2>/dev/null)
case $now in
    '' | *[!0-9]*) now=0 ;;
esac
printf '%s vanilla\n' "$now" >"$state_dir/$appid.ran" 2>/dev/null
state=$state_dir/$appid.env
if [ -f "$state" ]; then
    created='' lib_path='' preload='' enabled='' target='' coreclr='' corlib=''
    while IFS= read -r line || [ -n "$line" ]; do
        value=${line#*=}
        case $line in
            AT_CREATED=*) created=$value ;;
            AT_LIBRARY_PATH=*) lib_path=$value ;;
            AT_PRELOAD=*) preload=$value ;;
            DOORSTOP_ENABLED=*) enabled=$value ;;
            DOORSTOP_TARGET_ASSEMBLY=*) target=$value ;;
            DOORSTOP_CLR_RUNTIME_CORECLR_PATH=*) coreclr=$value ;;
            DOORSTOP_CLR_CORLIB_DIR=*) corlib=$value ;;
        esac
    done <"$state"
    rm -f "$state"
    case $created in
        '' | *[!0-9]*) created=0 ;;
    esac
    case $preload in
        '' | *[!A-Za-z0-9._-]*) preload='' ;;
    esac
    age=$((now - created))
    if [ "$created" -gt 0 ] && [ "$age" -ge 0 ] && [ "$age" -le @MAX_AGE@ ] && [ -n "$preload" ] && [ -n "$target" ]; then
        export DOORSTOP_ENABLED="${enabled:-1}" DOORSTOP_TARGET_ASSEMBLY="$target"
        if [ -n "$coreclr" ]; then export DOORSTOP_CLR_RUNTIME_CORECLR_PATH="$coreclr"; fi
        if [ -n "$corlib" ]; then export DOORSTOP_CLR_CORLIB_DIR="$corlib"; fi
        LD_LIBRARY_PATH=$lib_path${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
        LD_PRELOAD=$preload${LD_PRELOAD:+:$LD_PRELOAD}
        export LD_LIBRARY_PATH LD_PRELOAD
        printf '%s mods\n' "$now" >"$state_dir/$appid.ran" 2>/dev/null
    fi
fi
exec "$@"
"""


def wrapper_script(data_dir: Path) -> str:
    self_path = str(wrapper_path(data_dir))
    states = str(state_dir(data_dir))
    for value in (self_path, states):
        if any(c in value for c in '"\n\r'):
            raise NativeSetupError(
                "La ruta de la carpeta de datos de AT Launcher tiene comillas o saltos de línea, y Steam no puede "
                "usarla en una opción de lanzamiento. Elige otra carpeta de datos en Ajustes."
            )
    return (
        WRAPPER_TEMPLATE.replace("@SELF_Q@", _sh_quote(self_path))
        .replace("@STATE_Q@", _sh_quote(states))
        .replace("@SELF@", self_path)
        .replace("@STATE_DIR@", states)
        .replace("@MAX_AGE@", str(STATE_MAX_AGE))
    )


def write_wrapper(data_dir: Path) -> Path:
    """Write (or refresh) the Steam launch script; returns its path."""
    path = wrapper_path(data_dir)
    text = wrapper_script(data_dir)
    state_dir(data_dir).mkdir(parents=True, exist_ok=True)
    try:
        current = path.read_text(encoding="utf-8")
    except OSError:
        current = None
    if current != text:
        tmp = path.with_name(path.name + f".tmp{os.getpid()}")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    mode = path.stat().st_mode
    if mode & 0o755 != 0o755:
        path.chmod(mode | 0o755)
    return path


def _state_file(data_dir: Path, appid: str) -> Path:
    if not str(appid).isdigit():
        raise NativeSetupError(f"AppID de Steam no válido: {appid!r}")
    return state_dir(data_dir) / f"{appid}.env"


def write_launch_state(data_dir: Path, appid: str, denv: DoorstopEnv, now: Optional[int] = None) -> int:
    """Leave the launch file the script uses on the game's next start. Returns its timestamp."""
    created = int(time.time()) if now is None else int(now)
    lines = [
        f"AT_CREATED={created}",
        f"AT_LIBRARY_PATH={':'.join(denv.library_dirs)}",
        f"AT_PRELOAD={denv.preload}",
        *(f"{k}={v}" for k, v in denv.values.items()),
    ]
    path = _state_file(data_dir, appid)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(path)
    return created


def read_launch_created(data_dir: Path, appid: str) -> Optional[int]:
    """The timestamp of the game's waiting launch file, or None when there is none."""
    try:
        for line in _state_file(data_dir, appid).read_text(encoding="utf-8").splitlines():
            if line.startswith("AT_CREATED="):
                return int(line.split("=", 1)[1].strip() or 0)
    except (OSError, ValueError, NativeSetupError):
        return None
    return 0


def clear_launch_state(data_dir: Path, appid: str) -> None:
    try:
        _state_file(data_dir, appid).unlink()
    except (OSError, NativeSetupError):
        pass


def _missed_file(data_dir: Path, appid: str) -> Path:
    return state_dir(data_dir) / f"{appid}.missed"


def check_launch_state(data_dir: Path, appid: str, created: int) -> bool:
    """After a modded Steam launch: True if the script used the launch file. If it's still there, the game
    started without the script (or hasn't started): remove it, so a later start from Steam stays vanilla."""
    missed = _missed_file(data_dir, appid)
    if read_launch_created(data_dir, appid) == created:
        clear_launch_state(data_dir, appid)
        try:
            missed.parent.mkdir(parents=True, exist_ok=True)
            missed.write_text(f"{created}\n", encoding="utf-8")
        except OSError:
            pass
        return False
    try:
        missed.unlink()
    except OSError:
        pass
    return True


def watch_launch_state(
    data_dir: Path,
    appid: str,
    created: int,
    on_missed: Callable[[], None],
    delay: float = STATE_CHECK_DELAY,
) -> threading.Timer:
    def run() -> None:
        if not check_launch_state(data_dir, appid, created):
            on_missed()

    timer = threading.Timer(delay, run)
    timer.daemon = True
    timer.start()
    return timer


def last_script_run(data_dir: Path, appid: str) -> tuple[int, str]:
    """When the Steam launch script last started this game, and whether with mods ('mods' or 'vanilla')."""
    try:
        parts = (state_dir(data_dir) / f"{appid}.ran").read_text(encoding="utf-8").split()
        return int(parts[0]), (parts[1] if len(parts) > 1 else "")
    except (OSError, ValueError, IndexError):
        return 0, ""


def last_launch_missed(data_dir: Path, appid: str) -> bool:
    """True when the last modded Steam launch didn't go through the script."""
    return _missed_file(data_dir, appid).is_file()


def wrapper_status(data_dir: Path, appid: str, steam_root: Optional[str]) -> dict[str, Any]:
    """What Settings shows about the game's Steam launch option. Writes the script first: a launch option that
    points at a missing file stops the game from starting at all, even without mods."""
    write_wrapper(data_dir)
    ran_ts, ran_mode = last_script_run(data_dir, appid)
    options = read_launch_options(steam_root, appid) if steam_root else None
    return {
        "launch_option": launch_option(data_dir),
        "last_run_ts": ran_ts,
        "last_run_mods": ran_mode == "mods",
        "last_launch_missed": last_launch_missed(data_dir, appid),
        # Steam saves its launch options to disk mostly when it closes, so this can lag behind
        "steam_option_set": None if options is None else any(WRAPPER_NAME in o for o in options),
    }
