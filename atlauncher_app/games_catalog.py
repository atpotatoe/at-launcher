"""Thunderstore & moddable games catalog + smart slug matching for Steam and local executables."""

from __future__ import annotations

import copy
import re
from typing import Any, Optional

from .models import GameDef


BUILTIN_GAMES: list[GameDef] = [
    GameDef(
        slug="hollow-knight",
        thunderstore_slug="",  # No Thunderstore community (modded via the HK Modding API)
        name="Hollow Knight",
        steam_appid="367520",
        artwork_appid="367520",
        exe_names=["hollow_knight.x86_64", "hollow_knight.exe", "Hollow Knight.exe"],
        steam_folder_name="Hollow Knight",
        mod_loader="hk_api",
        bepinex_pack_name="",
        extra_mod_sources=["hk_modlinks"],  # hk-modding/modlinks, the list Lumafly and Scarab use
        nexus_domain="hollowknight",
        accent_color="#6366f1",
    ),
    GameDef(
        slug="slime-rancher",
        thunderstore_slug="",  # No Thunderstore community; mods come from Nexus Mods or "+ Mod local"
        name="Slime Rancher",
        steam_appid="433340",
        artwork_appid="433340",
        exe_names=["SlimeRancher.x86_64", "SlimeRancher.exe"],
        steam_folder_name="Slime Rancher",
        mod_loader="srml",  # Its mods are SRML mods (SRML/Mods); the user installs SRML once with its installer
        bepinex_pack_name="",
        nexus_domain="slimerancher",
        accent_color="#f9a8d4",
    ),
    GameDef(
        slug="slime-rancher-2",
        thunderstore_slug="",  # No Thunderstore community; mods come from Nexus Mods or "+ Mod local"
        name="Slime Rancher 2",
        steam_appid="1657630",
        artwork_appid="1657630",
        exe_names=["SlimeRancher2.exe"],
        steam_folder_name="Slime Rancher 2",
        mod_loader="melonloader",  # IL2CPP Unity game; its mods are MelonLoader mods
        bepinex_pack_name="",
        nexus_domain="slimerancher2",
        accent_color="#f472b6",
    ),
    GameDef(
        slug="riskofrain2",
        thunderstore_slug="riskofrain2",
        name="Risk of Rain 2",
        steam_appid="632360",
        artwork_appid="632360",
        exe_names=["Risk of Rain 2.exe"],
        steam_folder_name="Risk of Rain 2",
        mod_loader="bepinex",
        bepinex_pack_name="bbepis-BepInExPack",
        accent_color="#38bdf8",
    ),
    GameDef(
        slug="lethal-company",
        thunderstore_slug="lethal-company",
        name="Lethal Company",
        steam_appid="1966720",
        artwork_appid="1966720",
        exe_names=["Lethal Company.exe"],
        steam_folder_name="Lethal Company",
        mod_loader="bepinex",
        bepinex_pack_name="BepInEx-BepInExPack",
        nexus_domain="lethalcompany",
        accent_color="#ea580c",
    ),
    GameDef(
        slug="valheim",
        thunderstore_slug="valheim",
        name="Valheim",
        steam_appid="892970",
        artwork_appid="892970",
        exe_names=["valheim.x86_64", "valheim.exe"],
        steam_folder_name="Valheim",
        mod_loader="bepinex",
        bepinex_pack_name="denikson-BepInExPack_Valheim",
        nexus_domain="valheim",
        accent_color="#0ea5e9",
    ),
    GameDef(
        slug="content-warning",
        thunderstore_slug="content-warning",
        name="Content Warning",
        steam_appid="2881650",
        artwork_appid="2881650",
        exe_names=["Content Warning.exe"],
        steam_folder_name="Content Warning",
        mod_loader="bepinex",
        bepinex_pack_name="BepInEx-BepInExPack",
        accent_color="#eab308",
    ),
    GameDef(
        slug="peak",
        thunderstore_slug="peak",
        name="PEAK",
        steam_appid="3527290",
        artwork_appid="3527290",
        exe_names=["PEAK.exe"],
        steam_folder_name="PEAK",
        mod_loader="bepinex",
        bepinex_pack_name="BepInEx-BepInExPack",
        nexus_domain="peak",
        accent_color="#22c55e",
    ),
    GameDef(
        slug="schedule-i",
        thunderstore_slug="schedule-i",
        name="Schedule I",
        steam_appid="3164500",
        artwork_appid="3164500",
        exe_names=["Schedule I.exe"],
        steam_folder_name="Schedule I",
        mod_loader="melonloader",  # Its mods are MelonLoader mods (Thunderstore and Nexus)
        bepinex_pack_name="",
        nexus_domain="schedule1",
        accent_color="#10b981",
    ),
    GameDef(
        slug="balatro",
        thunderstore_slug="balatro",
        name="Balatro",
        steam_appid="2379780",
        artwork_appid="2379780",
        exe_names=["Balatro.exe"],
        steam_folder_name="Balatro",
        mod_loader="lovely",  # Steamodded and every Balatro mod load through lovely, not BepInEx
        accent_color="#ef4444",
    ),
    GameDef(
        slug="rounds",
        thunderstore_slug="rounds",
        name="ROUNDS",
        steam_appid="1557740",
        artwork_appid="1557740",
        exe_names=["Rounds.exe"],
        steam_folder_name="ROUNDS",
        mod_loader="bepinex",
        bepinex_pack_name="BepInEx-BepInExPack_ROUNDS",
        accent_color="#a855f7",
    ),
    GameDef(
        slug="subnautica",
        thunderstore_slug="subnautica",
        name="Subnautica",
        steam_appid="264710",
        artwork_appid="264710",
        exe_names=["Subnautica.exe"],
        steam_folder_name="Subnautica",
        mod_loader="bepinex",
        bepinex_pack_name="toebeann-BepInExPack_Subnautica",
        accent_color="#06b6d4",
    ),
    GameDef(
        slug="gtfo",
        thunderstore_slug="gtfo",
        name="GTFO",
        steam_appid="493520",
        artwork_appid="493520",
        exe_names=["GTFO.exe"],
        steam_folder_name="GTFO",
        mod_loader="bepinex_il2cpp",
        bepinex_pack_name="BepInEx-BepInExPack_GTFO",
        accent_color="#991b1b",
    ),
    GameDef(
        slug="dysonsphereprogram",
        thunderstore_slug="dyson-sphere-program",
        name="Dyson Sphere Program",
        steam_appid="1366540",
        artwork_appid="1366540",
        exe_names=["DSPGAME.exe"],
        steam_folder_name="Dyson Sphere Program",
        mod_loader="bepinex",
        bepinex_pack_name="xiaoye97-BepInEx",
        accent_color="#f59e0b",
    ),
    GameDef(
        slug="cult-of-the-lamb",
        thunderstore_slug="cult-of-the-lamb",
        name="Cult of the Lamb",
        steam_appid="1313140",
        artwork_appid="1313140",
        exe_names=["Cult Of The Lamb.exe"],
        steam_folder_name="Cult of the Lamb",
        mod_loader="bepinex",
        bepinex_pack_name="BepInEx-BepInExPack_CultOfTheLamb",
        nexus_domain="cultofthelamb",
        accent_color="#e11d48",
    ),
    GameDef(
        slug="webfishing",
        thunderstore_slug="webfishing",
        name="WEBFISHING",
        steam_appid="3146520",
        artwork_appid="3146520",
        exe_names=["webfishing.exe"],
        steam_folder_name="WEBFISHING",
        mod_loader="bepinex",
        bepinex_pack_name="BepInEx-BepInExPack",
        accent_color="#14b8a6",
    ),
    GameDef(
        slug="inscryption",
        thunderstore_slug="inscryption",
        name="Inscryption",
        steam_appid="1092790",
        artwork_appid="1092790",
        exe_names=["Inscryption.x86_64", "Inscryption.exe"],
        steam_folder_name="Inscryption",
        mod_loader="bepinex",
        bepinex_pack_name="BepInEx-BepInExPack_Inscryption",
        accent_color="#84cc16",
    ),
    GameDef(
        slug="muck",
        thunderstore_slug="muck",
        name="Muck",
        steam_appid="1625450",
        artwork_appid="1625450",
        exe_names=["Muck.x86_64", "Muck.exe"],
        steam_folder_name="Muck",
        mod_loader="bepinex",
        bepinex_pack_name="BepInEx-BepInExPack_Muck",
        accent_color="#16a34a",
    ),
    GameDef(
        slug="bonelab",
        thunderstore_slug="bonelab",
        name="BONELAB",
        steam_appid="1592190",
        artwork_appid="1592190",
        exe_names=["BONELAB_Steam_Windows64.exe"],
        steam_folder_name="BONELAB",
        mod_loader="melonloader",  # Its code mods are MelonLoader mods
        bepinex_pack_name="",
        # No Nexus link: most of its Nexus files are SDK content (avatars, maps) and saves, which go in the
        # game's own Mods folder, not MelonLoader's
        accent_color="#f97316",
    ),
    GameDef(
        slug="hollow-knight-silksong",
        thunderstore_slug="hollow-knight-silksong",
        name="Hollow Knight: Silksong",
        steam_appid="1030300",
        artwork_appid="1030300",
        exe_names=["Hollow Knight Silksong.exe", "Silksong.exe", "silksong.x86_64"],
        steam_folder_name="Hollow Knight Silksong",
        mod_loader="bepinex",
        bepinex_pack_name="BepInEx-BepInExPack",
        nexus_domain="hollowknightsilksong",
        accent_color="#ef4444",
    ),
]


# Thunderstore slugs that were wrong in earlier releases -> the correct one ("" = no community).
# Applied to saved custom games so old settings stop pointing at a community that does not exist.
RENAMED_TS_SLUGS: dict[str, str] = {
    "hollow-knight": "",
    "dysonsphereprogram": "dyson-sphere-program",
}


def slugify(value: str) -> str:
    collapsed = re.sub(
        r"\b(?:[A-Za-z]\.){2,}[A-Za-z]?\.?",
        lambda m: m.group(0).replace(".", ""),
        value.strip(),
    )
    clean = re.sub(r"[^a-z0-9]+", "-", collapsed.lower()).strip("-")
    return clean or "custom-game"


def match_builtin_game(
    name: str = "",
    exe_name: str = "",
    appid: str = "",
    ts_slug: str = "",
) -> Optional[GameDef]:
    """Try to match a game title, executable name, Steam AppID, or slug to a known Thunderstore game."""
    norm_name = re.sub(r"[^a-z0-9]+", "", name.lower())
    norm_exe = re.sub(r"[^a-z0-9]+", "", exe_name.lower().removesuffix(".exe").removesuffix(".x86_64"))
    clean_slug = ts_slug.strip().lower()
    clean_appid = appid.strip()

    for g in BUILTIN_GAMES:
        if clean_slug and (g.slug == clean_slug or g.thunderstore_slug == clean_slug):
            return copy.deepcopy(g)
        if clean_appid and g.steam_appid == clean_appid:
            return copy.deepcopy(g)
        g_norm = re.sub(r"[^a-z0-9]+", "", g.name.lower())
        if norm_name and g_norm == norm_name:
            return copy.deepcopy(g)
        if norm_exe and g_norm == norm_exe:
            return copy.deepcopy(g)
        for ex in g.exe_names:
            ex_norm = re.sub(r"[^a-z0-9]+", "", ex.lower().removesuffix(".exe").removesuffix(".x86_64"))
            if norm_exe and ex_norm == norm_exe:
                return copy.deepcopy(g)
    return None


def build_custom_game_def(entry: dict[str, Any]) -> Optional[GameDef]:
    slug = str(entry.get("slug", "")).strip().lower()
    if not slug:
        return None
    is_local = bool(entry.get("is_local_only", False) or entry.get("origin") == "local")
    origin = "local" if is_local else str(entry.get("origin", "steam"))
    ts_slug = str(entry.get("thunderstore_slug", "")).strip().lower()
    if "thunderstore_slug" not in entry and not is_local:
        ts_slug = slug
    ts_slug = RENAMED_TS_SLUGS.get(ts_slug, ts_slug)
    steam_appid = str(entry.get("steam_appid") or "").strip() or None
    artwork_appid = str(entry.get("artwork_appid") or steam_appid or "").strip() or None
    if is_local:
        steam_appid = None

    exe_path = str(entry.get("exe_path") or "").strip()
    exe_names = list(entry.get("exe_names") or [])
    if exe_path:
        from pathlib import Path
        ep_name = Path(exe_path).name
        if ep_name and ep_name not in exe_names:
            exe_names.insert(0, ep_name)

    g = GameDef(
        slug=slug,
        name=str(entry.get("name") or slug),
        thunderstore_slug=ts_slug,
        steam_appid=steam_appid,
        artwork_appid=artwork_appid,
        exe_names=exe_names,
        exe_path=exe_path,
        steam_folder_name=str(entry.get("steam_folder_name") or ""),
        mod_loader=str(entry.get("mod_loader") or "bepinex"),
        bepinex_pack_name=str(entry.get("bepinex_pack_name") or "BepInEx-BepInExPack"),
        accent_color=str(entry.get("accent_color") or "#965fd4"),
        origin=origin,
        is_custom=True,
        is_local_only=is_local,
        runner=str(entry.get("runner") or "auto"),
        custom_cover_path=str(entry.get("custom_cover_path") or ""),
        custom_banner_path=str(entry.get("custom_banner_path") or ""),
        extra_mod_sources=[str(x) for x in (entry.get("extra_mod_sources") or []) if str(x).strip()],
        nexus_domain=str(entry.get("nexus_domain") or "").strip().lower(),
    )
    inst_dir = str(entry.get("install_dir") or "").strip()
    if inst_dir:
        g.detected_install_dir = inst_dir
    return g


def inherit_builtin_modding(cg: GameDef, builtin: GameDef, entry: dict[str, Any]) -> GameDef:
    """A saved entry for a built-in game (e.g. its install folder) keeps the built-in's way of modding.

    Entries saved before a game got its own loader say "bepinex" (the only loader then), so the built-in's
    loader wins unless the user picked one (`mod_loader_custom`).
    """
    saved_loader = str(entry.get("mod_loader") or "bepinex")
    if not entry.get("mod_loader_custom") and saved_loader == "bepinex" and builtin.mod_loader != saved_loader:
        cg.mod_loader = builtin.mod_loader
        if not entry.get("bepinex_pack_name") or not builtin.bepinex_pack_name:
            cg.bepinex_pack_name = builtin.bepinex_pack_name
    if not cg.extra_mod_sources:
        cg.extra_mod_sources = list(builtin.extra_mod_sources)
    if not cg.nexus_domain and not entry.get("nexus_domain_custom"):
        cg.nexus_domain = builtin.nexus_domain
    return cg


def get_catalog_and_custom_games(custom_games_data: list[dict[str, Any]] | None = None) -> list[GameDef]:
    """Merge built-in Thunderstore catalog with user-added custom / local games."""
    custom_list: list[GameDef] = []
    custom_by_slug: dict[str, GameDef] = {}
    entry_by_slug: dict[str, dict[str, Any]] = {}
    for entry in custom_games_data or []:
        if not isinstance(entry, dict):
            continue
        cg = build_custom_game_def(entry)
        if cg:
            custom_list.append(cg)
            custom_by_slug[cg.slug] = cg
            entry_by_slug[cg.slug] = entry

    games: list[GameDef] = []
    for builtin in BUILTIN_GAMES:
        if builtin.slug in custom_by_slug:
            games.append(inherit_builtin_modding(custom_by_slug.pop(builtin.slug), builtin, entry_by_slug[builtin.slug]))
        else:
            games.append(copy.deepcopy(builtin))

    for cg in custom_list:
        if cg.slug in custom_by_slug:
            games.append(cg)

    return games
