"""Valve VDF/ACF text parser + Steam userdata playtime & last-played reader."""

from __future__ import annotations

from pathlib import Path
from typing import Any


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


def read_steam_userdata_stats(steam_root: str | Path) -> dict[str, dict[str, int]]:
    """
    Read Playtime (in minutes) and LastPlayed (unix timestamp) per AppID from Steam userdata/*/config/localconfig.vdf.
    """
    stats: dict[str, dict[str, int]] = {}
    userdata_dir = Path(steam_root) / "userdata"
    if not userdata_dir.is_dir():
        return stats

    for cfg_file in userdata_dir.glob("*/config/localconfig.vdf"):
        data = load_vdf_file(cfg_file)
        # Navigate UserLocalConfigStore -> Software -> Valve -> Steam -> apps
        root = data.get("UserLocalConfigStore") or data.get("userlocalconfigstore") or {}
        if not isinstance(root, dict):
            continue
        sw = root.get("Software") or root.get("software") or {}
        valve = (sw.get("Valve") or sw.get("valve") or {}) if isinstance(sw, dict) else {}
        steam = (valve.get("Steam") or valve.get("steam") or {}) if isinstance(valve, dict) else {}
        apps = (steam.get("apps") or steam.get("Apps") or {}) if isinstance(steam, dict) else {}
        if not isinstance(apps, dict):
            continue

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
