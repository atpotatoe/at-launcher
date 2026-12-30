"""What a dropped archive is, from its list of files alone: a mod, a mod loader, or a whole game.

- **game**: an executable near the top (not a crash handler or installer) plus an engine's files next to it
  (Unity's `<Name>_Data`, Godot's `.pck`, HaxeFlixel's `lime.ndll`/`manifest/`, Ren'Py, RPG Maker, GameMaker),
  or simply an executable outside any mod folder. Friday Night Funkin' engines are named, and get the
  `folder:mods` loader so mods dropped later go into their `mods/` folder.
- **loader**: a BepInEx pack, a MelonLoader release or the Hollow Knight Modding API, recognized by the same
  checks the loaders use when installing them.
- **mod**: everything else.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath

from .loaders.bepinex import detect_bepinex_pack
from .loaders.lovely import runtime_prefix as lovely_runtime_prefix
from .loaders.melonloader import _is_runtime_namelist as is_melonloader_release

GAME_EXTS = (".exe", ".x86_64", ".x86", ".appimage")
IGNORED_EXE_WORDS = (
    "crashhandler", "crashreport", "unins", "uninstall", "setup", "dxsetup", "vc_redist", "vcredist",
    "dotnet", "directx", "launcherhelper", "melonloader.installer", "notification_helper", "createdump",
)
MOD_FOLDERS = ("bepinex/", "plugins/", "melonloader/", "userlibs/", "usermods/", "mods/")

LOADER_NAMES = {
    "bepinex": "BepInEx",
    "melonloader": "MelonLoader",
    "hk_api": "Hollow Knight Modding API",
    "lovely": "lovely",
}

# (word in the executable's name, engine name); checked in order
FNF_ENGINES = (
    ("psych", "Psych Engine"),
    ("codename", "Codename Engine"),
    ("jsengine", "JS Engine"),
    ("js engine", "JS Engine"),
    ("js-engine", "JS Engine"),
    ("kade", "Kade Engine"),
    ("forever", "Forever Engine"),
    ("funkin", "Friday Night Funkin'"),
)

_NAME_NOISE = re.compile(
    r"(?i)\b(v?\d+(?:[._]\d+)+[a-z]?|win(?:dows)?(?:32|64)?|x64|x86|amd64|linux|mac(?:os)?|osx|build|release|"
    r"pc|portable|itch(?:io)?|final|demo-?build|setup|installer)\b"
)


@dataclass
class DropInfo:
    kind: str  # "mod", "loader" or "game"
    loader_id: str = ""  # for a loader: the loader it installs
    loader_name: str = ""
    engine: str = ""  # for a game: "Unity", "Psych Engine", ...
    game_name: str = ""  # for a game: a clean name from the archive's name
    mod_loader: str = ""  # for a game: the loader to give it ("" = automatic)
    exe: str = ""  # for a game: the executable's path inside the archive

    def to_dict(self) -> dict:
        return asdict(self)


def clean_game_name(file_name: str, fallback: str = "") -> str:
    """`My_Cool-Game-v1.2-win64.zip` -> `My Cool Game`."""
    stem = PurePosixPath(str(file_name or "").replace("\\", "/")).name
    stem = re.sub(r"(?i)\.(zip|7z|rar|exe|x86_64|x86|appimage)$", "", stem)
    text = re.sub(r"[_]+|(?<=\w)-(?=\w)|\s-\s", " ", stem)
    text = _NAME_NOISE.sub(" ", text)
    text = re.sub(r"[\s\-_.()\[\]]+", " ", text).strip()
    if " " not in text:
        text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)  # PsychEngine -> Psych Engine
    if text == text.lower():
        text = " ".join(w[:1].upper() + w[1:] for w in text.split())  # celeste clone -> Celeste Clone
    return text or fallback or "Juego"


def _norm(names: list[str]) -> list[str]:
    out = []
    for n in names:
        p = str(n).replace("\\", "/").lstrip("/")
        if p and not p.endswith("/") and ".." not in p.split("/"):
            out.append(p)
    return out


def _wrapper(files: list[str]) -> str:
    """`Game v1/` when every file sits inside that one folder."""
    tops = {f.split("/", 1)[0] for f in files}
    if len(tops) == 1 and all("/" in f for f in files):
        return next(iter(tops)) + "/"
    return ""


def _is_mod_path(low: str) -> bool:
    return any(low.startswith(m) or f"/{m}" in low for m in MOD_FOLDERS)


def _game_executables(files: list[str]) -> list[str]:
    """Executables at most two folders down, outside mod folders, without helper/installer names."""
    found = []
    for f in files:
        low = f.lower()
        if not low.endswith(GAME_EXTS) or low.count("/") > 2 or _is_mod_path(low):
            continue
        name = low.rsplit("/", 1)[-1]
        if any(w in name for w in IGNORED_EXE_WORDS):
            continue
        found.append(f)
    return found


def _engine(files: list[str], exe: str) -> tuple[str, str]:
    """(engine name, loader to set) for a game archive."""
    lows = [f.lower() for f in files]
    low_set = set(lows)
    exe_low = exe.lower()
    exe_dir = exe_low.rsplit("/", 1)[0] + "/" if "/" in exe_low else ""
    exe_stem = PurePosixPath(exe_low).stem

    def has_dir(name: str) -> bool:
        return any(l.startswith(exe_dir + name + "/") for l in lows)

    haxe = (exe_dir + "lime.ndll") in low_set or (has_dir("manifest") and has_dir("assets"))
    for word, name in FNF_ENGINES:
        if word in exe_stem:
            return name, "folder:mods"
    if haxe:
        return ("Friday Night Funkin' (HaxeFlixel)", "folder:mods") if has_dir("mods") else ("HaxeFlixel", "")
    if has_dir(f"{PurePosixPath(exe_low).stem}_data") or any(l.startswith(exe_dir) and "_data/" in l for l in lows):
        il2cpp = (exe_dir + "gameassembly.dll") in low_set
        return ("Unity (IL2CPP)" if il2cpp else "Unity"), ""
    if any(l.startswith(exe_dir) and l.endswith(".pck") for l in lows):
        return "Godot", ""
    if has_dir("renpy"):
        return "Ren'Py", ""
    if has_dir("www") or (exe_dir + "nw.dll") in low_set or (exe_dir + "package.nw") in low_set:
        return "RPG Maker / NW.js", ""
    if (exe_dir + "data.win") in low_set:
        return "GameMaker", ""
    if exe_stem.endswith(".x86_64") or exe_low.endswith((".x86_64", ".appimage")):
        return "Linux", ""
    return "", ""


def classify_archive(names: list[str], file_name: str) -> DropInfo:
    files = _norm(names)
    if not files:
        return DropInfo(kind="mod")
    stem = PurePosixPath(str(file_name).replace("\\", "/")).stem

    exes = _game_executables(files)
    if exes:
        # The shallowest executable is the game; among equals prefer one named like its Unity data folder
        exes.sort(key=lambda f: (f.count("/"), 0 if any(x.lower().startswith(f.lower()[:-4] + "_data/") for x in files) else 1, f))
        exe = exes[0]
        engine, loader = _engine(files, exe)
        fallback = PurePosixPath(exe).stem
        wrapper = _wrapper(files).rstrip("/")
        name = clean_game_name(file_name, fallback) if stem else clean_game_name(wrapper, fallback)
        return DropInfo(kind="game", engine=engine, game_name=name, mod_loader=loader, exe=exe)

    if detect_bepinex_pack(stem, files)[0]:
        return DropInfo(kind="loader", loader_id="bepinex", loader_name=LOADER_NAMES["bepinex"])
    if is_melonloader_release(files)[0]:
        return DropInfo(kind="loader", loader_id="melonloader", loader_name=LOADER_NAMES["melonloader"])
    if lovely_runtime_prefix(files) is not None:  # After MelonLoader, whose release also has a version.dll
        return DropInfo(kind="loader", loader_id="lovely", loader_name=LOADER_NAMES["lovely"])
    root_files = {f.lower() for f in files if "/" not in f}
    if "assembly-csharp.dll" in root_files and "mmhook_assembly-csharp.dll" in root_files:
        return DropInfo(kind="loader", loader_id="hk_api", loader_name=LOADER_NAMES["hk_api"])
    return DropInfo(kind="mod")
