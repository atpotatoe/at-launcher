"""Automatic multi-source game cover (3:4), hero banner (16:9), logo, and icon extractor for Windows."""

from __future__ import annotations

import html
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import requests

from ..models import GameDef, GameOverrideSettings, SystemInfo
from .storage import StorageManager

STEAM_CDN_BASES = [
    "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{appid}",
    "https://cdn.akamai.steamstatic.com/steam/apps/{appid}",
]
STEAM_STORE_SEARCH_URL = "https://store.steampowered.com/api/storesearch/"
HEX40_JPG_RE = re.compile(r"^[0-9a-f]{40}\.(?:jpg|jpeg|png)$", re.IGNORECASE)


class ArtworkManager:
    """
    Extracts and caches game artwork for all AT Launcher design slots on Windows:
    - `cover`: 3:4 portrait poster (600x900) for Biblioteca (Cuadrícula)
    - `hero`: 16:9 / 16:7 wide banner for Biblioteca (Detalles)
    - `icon`: 1:1 mini thumbnail for Biblioteca (Detalles) left list (supports extracting embedded .exe icon on Windows!)
    - `logo`: transparent PNG game title logo if available
    """

    def __init__(self, system: SystemInfo, storage: StorageManager) -> None:
        self.system = system
        self.storage = storage
        self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": "ATLauncher-Win/1.0 (Windows NT 10.0; Win64; x64)"}
        )

    def _game_art_dir(self, slug: str) -> Path:
        d = self.storage.artwork_cache_dir / slug
        d.mkdir(parents=True, exist_ok=True)
        return d

    def invalidate_game_artwork(self, slug: str) -> None:
        d = self.storage.artwork_cache_dir / slug
        if d.is_dir():
            shutil.rmtree(d, ignore_errors=True)

    def _find_in_steam_librarycache(self, appid: str, kind: str) -> Optional[Path]:
        if not appid:
            return None

        preferred_names: dict[str, tuple[str, ...]] = {
            "cover": (
                "library_600x900_2x.jpg",
                "library_600x900.jpg",
                "library_capsule_2x.jpg",
                "library_capsule.jpg",
                "portrait.png",
            ),
            "hero": (
                "library_hero.jpg",
                "library_header.jpg",
                "header.jpg",
                "library_hero_blur.jpg",
            ),
            "logo": ("logo.png",),
            "icon": (),
        }

        for inst in self.system.steam_installs:
            cache_dir = Path(inst.root_path) / "appcache" / "librarycache" / str(appid)
            if not cache_dir.is_dir():
                continue

            all_files = [f for f in cache_dir.rglob("*") if f.is_file() and f.stat().st_size > 0]
            by_name: dict[str, Path] = {}
            sha_icons: list[Path] = []
            for f in all_files:
                low = f.name.lower()
                if low not in by_name:
                    by_name[low] = f
                if HEX40_JPG_RE.match(f.name):
                    sha_icons.append(f)

            if kind == "icon":
                if sha_icons:
                    return sha_icons[0]
                for fallback in ("library_capsule.jpg", "library_600x900.jpg", "header.jpg", "library_header.jpg"):
                    if fallback in by_name:
                        return by_name[fallback]
            else:
                for target_name in preferred_names.get(kind, ()):
                    if target_name in by_name:
                        return by_name[target_name]
                if kind == "cover":
                    for fb in ("header.jpg", "library_header.jpg"):
                        if fb in by_name:
                            return by_name[fb]

        return None

    def _find_in_game_folder(self, install_dir: Optional[str], kind: str) -> Optional[Path]:
        if not install_dir:
            return None
        root = Path(install_dir)
        if not root.is_dir():
            return None

        patterns_by_kind = {
            "cover": ("cover", "poster", "capsule", "portrait", "boxart", "folder"),
            "hero": ("banner", "hero", "header", "backdrop", "background"),
            "icon": ("icon", "appicon", "cover", "poster"),
            "logo": ("logo",),
        }
        exts = (".png", ".jpg", ".jpeg", ".webp")
        for stem in patterns_by_kind.get(kind, ()):
            for ext in exts:
                cand = root / f"{stem}{ext}"
                if cand.is_file() and cand.stat().st_size > 0:
                    return cand

        if kind in ("icon", "cover"):
            for up in root.glob("*_Data/Resources/UnityPlayer.png"):
                if up.is_file() and up.stat().st_size > 0:
                    return up

        return None

    def _extract_windows_exe_icon(self, exe_path: Optional[str], dest_png: Path) -> Optional[Path]:
        """On Windows, extract the high-res icon embedded inside a local .exe using System.Drawing.Icon."""
        if sys.platform != "win32" or not exe_path:
            return None
        ep = Path(exe_path)
        if not ep.is_file() or ep.suffix.lower() != ".exe":
            return None
        ps_cmd = (
            "Add-Type -AssemblyName System.Drawing; "
            f"$ico = [System.Drawing.Icon]::ExtractAssociatedIcon('{str(ep).replace(chr(39), chr(39)*2)}'); "
            f"if ($ico) {{ $ico.ToBitmap().Save('{str(dest_png).replace(chr(39), chr(39)*2)}', [System.Drawing.Imaging.ImageFormat]::Png) }}"
        )
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
                capture_output=True,
                timeout=6,
                creationflags=creationflags,
            )
            if dest_png.is_file() and dest_png.stat().st_size > 0:
                return dest_png
        except Exception:
            pass
        return None

    def search_steam_appid_by_title(self, title: str) -> Optional[str]:
        clean = re.sub(r"\s+", " ", title).strip()
        if not clean or len(clean) < 2:
            return None
        try:
            resp = self.session.get(
                STEAM_STORE_SEARCH_URL,
                params={"term": clean, "l": "spanish", "cc": "US"},
                timeout=6,
            )
            resp.raise_for_status()
            items = (resp.json() or {}).get("items") or []
            if not items:
                return None
            norm_q = re.sub(r"[^a-z0-9]+", "", clean.lower())
            for item in items:
                iname = str(item.get("name", ""))
                if re.sub(r"[^a-z0-9]+", "", iname.lower()) == norm_q:
                    return str(item["id"])
            return str(items[0]["id"])
        except Exception:
            return None

    def _download_from_steam_cdn(self, appid: str, kind: str, target_base: Path) -> Optional[Path]:
        if not appid:
            return None
        candidates_by_kind = {
            "cover": ("library_600x900_2x.jpg", "library_600x900.jpg", "library_capsule.jpg", "header.jpg"),
            "hero": ("library_hero.jpg", "header.jpg"),
            "icon": ("capsule_231x87.jpg", "header.jpg"),
            "logo": ("logo.png",),
        }
        for fname in candidates_by_kind.get(kind, ()):
            ext = ".png" if fname.endswith(".png") else ".jpg"
            for base_tpl in STEAM_CDN_BASES:
                url = f"{base_tpl.format(appid=quote(str(appid)))}/{fname}"
                try:
                    resp = self.session.get(url, timeout=8)
                    if resp.status_code == 200 and resp.content and len(resp.content) > 1024:
                        ct = resp.headers.get("Content-Type", "").lower()
                        if "image" not in ct and not resp.content.startswith((b"\xff\xd8", b"\x89PNG")):
                            continue
                        dest = target_base.with_suffix(ext)
                        tmp = dest.with_suffix(ext + ".part")
                        tmp.write_bytes(resp.content)
                        tmp.replace(dest)
                        return dest
                except Exception:
                    continue
        return None

    def resolve_artwork(
        self,
        game: GameDef,
        kind: str = "cover",
        allow_network: bool = True,
    ) -> tuple[bytes, str]:
        is_preview = game.slug.startswith("_preview_")
        ov = (
            GameOverrideSettings()
            if is_preview
            else self.storage.settings.get_game_override(game.slug)
        )

        custom_path_str = ""
        if kind in ("cover", "icon"):
            custom_path_str = ov.custom_cover_path or game.custom_cover_path
        elif kind == "hero":
            custom_path_str = ov.custom_banner_path or game.custom_banner_path or ov.custom_cover_path or game.custom_cover_path

        if custom_path_str:
            cp = Path(custom_path_str).expanduser()
            if cp.is_file() and cp.stat().st_size > 0:
                return cp.read_bytes(), self._guess_mime(cp)

        art_dir = self._game_art_dir(game.slug)
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            cached = art_dir / f"{kind}{ext}"
            if cached.is_file() and cached.stat().st_size > 0:
                return cached.read_bytes(), self._guess_mime(cached)

        appid = game.steam_appid or game.artwork_appid or ov.resolved_artwork_appid

        if appid:
            local_steam_art = self._find_in_steam_librarycache(str(appid), kind)
            if local_steam_art:
                cached = art_dir / f"{kind}{local_steam_art.suffix.lower() or '.jpg'}"
                try:
                    shutil.copy2(local_steam_art, cached)
                except OSError:
                    pass
                return local_steam_art.read_bytes(), self._guess_mime(local_steam_art)

        install_dir = ov.game_dir or game.detected_install_dir
        folder_art = self._find_in_game_folder(install_dir, kind)
        if folder_art:
            return folder_art.read_bytes(), self._guess_mime(folder_art)

        if allow_network:
            if not appid and game.name:
                found_id = self.search_steam_appid_by_title(game.name)
                if found_id:
                    appid = found_id
                    if not is_preview:
                        ov.resolved_artwork_appid = found_id
                        self.storage.save_settings()
                    local_steam_art = self._find_in_steam_librarycache(found_id, kind)
                    if local_steam_art:
                        return local_steam_art.read_bytes(), self._guess_mime(local_steam_art)

            if appid:
                downloaded = self._download_from_steam_cdn(str(appid), kind, art_dir / kind)
                if downloaded and downloaded.is_file():
                    return downloaded.read_bytes(), self._guess_mime(downloaded)

        if kind == "icon":
            exe_icon = self._extract_windows_exe_icon(ov.exe_path or game.exe_path, art_dir / "icon.png")
            if exe_icon:
                return exe_icon.read_bytes(), "image/png"

        if kind == "logo":
            return b"", "image/png"

        svg = self._generate_placeholder_svg(game, kind)
        return svg.encode("utf-8"), "image/svg+xml"

    @staticmethod
    def _guess_mime(path: Path) -> str:
        suf = path.suffix.lower()
        if suf in (".jpg", ".jpeg"):
            return "image/jpeg"
        if suf == ".png":
            return "image/png"
        if suf == ".webp":
            return "image/webp"
        if suf == ".svg":
            return "image/svg+xml"
        return "application/octet-stream"

    @staticmethod
    def _generate_placeholder_svg(game: GameDef, kind: str) -> str:
        title = html.escape(game.name or "Juego")
        words = [w for w in re.split(r"\s+", (game.name or "AT").strip()) if w]
        initials = html.escape(
            ("".join(w[0] for w in words[:2]) if len(words) >= 2 else (game.name[:2] if game.name else "AT")).upper()
        )
        accent = html.escape(game.accent_color or "#6A2FD0")
        badge = "LOCAL • WIN64" if game.origin == "local" else "AT LAUNCHER"

        if kind == "hero":
            return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 560" width="1280" height="560">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#0A0710"/>
      <stop offset="60%" stop-color="#160E24"/>
      <stop offset="100%" stop-color="#221637"/>
    </linearGradient>
    <radialGradient id="glow" cx="82%" cy="30%" r="52%">
      <stop offset="0%" stop-color="{accent}" stop-opacity="0.22"/>
      <stop offset="100%" stop-color="#0A0710" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect width="1280" height="560" fill="url(#bg)"/>
  <rect width="1280" height="560" fill="url(#glow)"/>
  <g stroke="#2C2040" stroke-width="1" opacity="0.55">
    <line x1="0" y1="140" x2="1280" y2="140"/>
    <line x1="0" y1="280" x2="1280" y2="280"/>
    <line x1="0" y1="420" x2="1280" y2="420"/>
    <line x1="320" y1="0" x2="320" y2="560"/>
    <line x1="640" y1="0" x2="640" y2="560"/>
    <line x1="960" y1="0" x2="960" y2="560"/>
  </g>
  <rect x="48" y="48" width="6" height="40" rx="2" fill="{accent}" opacity="0.85"/>
  <text x="1020" y="348" text-anchor="middle" font-family="Space Grotesk, Segoe UI, sans-serif" font-size="184" font-weight="700" fill="#F0F2F7" opacity="0.06">{initials}</text>
</svg>"""

        if kind == "icon":
            return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="128" height="128">
  <rect width="128" height="128" rx="16" fill="#110B1A"/>
  <rect x="3" y="3" width="122" height="122" rx="13" fill="none" stroke="#2C2040" stroke-width="3"/>
  <rect x="14" y="14" width="24" height="4" rx="2" fill="{accent}"/>
  <text x="64" y="80" text-anchor="middle" font-family="Space Grotesk, Segoe UI, sans-serif" font-size="42" font-weight="700" fill="#F0F2F7">{initials}</text>
</svg>"""

        return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 800" width="600" height="800">
  <defs>
    <linearGradient id="pbg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#0A0710"/>
      <stop offset="65%" stop-color="#160E24"/>
      <stop offset="100%" stop-color="#221637"/>
    </linearGradient>
    <radialGradient id="pglow" cx="75%" cy="22%" r="55%">
      <stop offset="0%" stop-color="{accent}" stop-opacity="0.24"/>
      <stop offset="100%" stop-color="#0A0710" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect width="600" height="800" fill="url(#pbg)"/>
  <rect width="600" height="800" fill="url(#pglow)"/>
  <g stroke="#2C2040" stroke-width="1" opacity="0.45">
    <line x1="0" y1="200" x2="600" y2="200"/>
    <line x1="0" y1="400" x2="600" y2="400"/>
    <line x1="0" y1="600" x2="600" y2="600"/>
    <line x1="200" y1="0" x2="200" y2="800"/>
    <line x1="400" y1="0" x2="400" y2="800"/>
  </g>
  <rect x="24" y="24" width="552" height="752" rx="12" fill="none" stroke="#2C2040" stroke-width="2"/>
  <rect x="52" y="56" width="56" height="6" rx="3" fill="{accent}"/>
  <rect x="52" y="236" width="144" height="144" rx="14" fill="#110B1A" stroke="#2C2040" stroke-width="2"/>
  <text x="124" y="328" text-anchor="middle" font-family="Space Grotesk, Segoe UI, sans-serif" font-size="60" font-weight="700" fill="#F0F2F7">{initials}</text>
  <text x="52" y="510" text-anchor="start" font-family="Space Grotesk, Segoe UI, sans-serif" font-size="34" font-weight="700" fill="#F0F2F7">{title[:22]}</text>
  <text x="52" y="552" text-anchor="start" font-family="Space Mono, Consolas, monospace" font-size="17" fill="#A496B8" letter-spacing="2">{badge}</text>
</svg>"""
