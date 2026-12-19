"""Valve VDF/ACF text parser + Steam userdata playtime & last-played reader."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional


def _tokenize_vdf(text: str) -> list[str]:
    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch in "{}":
            tokens.append(ch)
            i += 1
            continue
        if ch == '"':
            i += 1
            buf: list[str] = []
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    if nxt == "n":
                        buf.append("\n")
                    elif nxt == "t":
                        buf.append("\t")
                    else:
                        buf.append(nxt)
                    i += 2
                elif c == '"':
                    i += 1
                    break
                else:
                    buf.append(c)
                    i += 1
            tokens.append("".join(buf))
            continue
        start = i
        while i < n and text[i] not in ' \t\r\n{}"':
            i += 1
        tokens.append(text[start:i])
    return tokens


def parse_vdf(text: str) -> dict[str, Any]:
    """Parse Valve KeyValues (VDF/ACF) text into nested Python dicts."""
    tokens = _tokenize_vdf(text)
    pos = 0
    n = len(tokens)

    def parse_block() -> dict[str, Any]:
        nonlocal pos
        obj: dict[str, Any] = {}
        while pos < n:
            tok = tokens[pos]
            if tok == "}":
                pos += 1
                return obj
            key = tok
            pos += 1
            if pos >= n:
                break
            nxt = tokens[pos]
            if nxt == "{":
                pos += 1
                sub = parse_block()
                if key in obj and isinstance(obj[key], dict):
                    obj[key].update(sub)
                else:
                    obj[key] = sub
            elif nxt == "}":
                pos += 1
                return obj
            else:
                obj[key] = nxt
                pos += 1
        return obj

    return parse_block()


def load_vdf_file(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        return {}
    try:
        return parse_vdf(p.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return {}


def _localconfig_apps(data: dict[str, Any]) -> dict[str, Any]:
    """UserLocalConfigStore -> Software -> Valve -> Steam -> apps, from a parsed localconfig.vdf ({} if absent)."""
    node: Any = data
    for names in (("UserLocalConfigStore", "userlocalconfigstore"), ("Software", "software"),
                  ("Valve", "valve"), ("Steam", "steam"), ("apps", "Apps")):
        node = next((node[n] for n in names if isinstance(node, dict) and n in node), {})
    return node if isinstance(node, dict) else {}


_LAUNCH_OPTIONS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def read_launch_options(steam_root: str | Path, appid: str) -> Optional[list[str]]:
    """The game's Steam launch options, from each account's localconfig.vdf (read only, cached by mtime).

    None when Steam has no localconfig.vdf. Steam writes the file mostly when it closes, so a launch option
    the user just set may not be in it yet."""
    files = sorted((Path(steam_root) / "userdata").glob("*/config/localconfig.vdf"))
    if not files:
        return None
    options: list[str] = []
    for cfg_file in files:
        try:
            mtime = cfg_file.stat().st_mtime
        except OSError:
            continue
        key = str(cfg_file)
        cached = _LAUNCH_OPTIONS_CACHE.get(key)
        if cached is None or cached[0] != mtime:
            cached = (mtime, _localconfig_apps(load_vdf_file(cfg_file)))
            _LAUNCH_OPTIONS_CACHE[key] = cached
        info = cached[1].get(str(appid))
        if isinstance(info, dict):
            value = info.get("LaunchOptions") or info.get("launchoptions") or ""
            if isinstance(value, str) and value.strip():
                options.append(value)
    return options


def read_steam_userdata_stats(steam_root: str | Path) -> dict[str, dict[str, int]]:
    """
    Read Playtime (in minutes) and LastPlayed (unix timestamp) per AppID from Steam userdata/*/config/localconfig.vdf.
    """
    stats: dict[str, dict[str, int]] = {}
    userdata_dir = Path(steam_root) / "userdata"
    if not userdata_dir.is_dir():
        return stats

    for cfg_file in userdata_dir.glob("*/config/localconfig.vdf"):
        apps = _localconfig_apps(load_vdf_file(cfg_file))
        for appid, info in apps.items():
            if not isinstance(info, dict):
                continue
            try:
                pt = int(info.get("Playtime") or info.get("playtime") or 0)
            except (ValueError, TypeError):
                pt = 0
            try:
                lp = int(info.get("LastPlayed") or info.get("lastplayed") or 0)
            except (ValueError, TypeError):
                lp = 0
            prev = stats.get(appid, {"playtime_minutes": 0, "last_played": 0})
            stats[appid] = {
                "playtime_minutes": max(prev["playtime_minutes"], pt),
                "last_played": max(prev["last_played"], lp),
            }
    return stats
