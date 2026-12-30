"""Generated artwork for games without any: a typographic 2:3 cover, a 1920x620 banner and a square icon.

The cover shows the game's name in large type over a muted geometric pattern, with Runner and Type
badges at the bottom (e.g. "Proton" and "Standalone"). Each game gets its own tint and pattern offset
from a hash of its name, so a library of local games doesn't look like a row of identical cards.
"""

from __future__ import annotations

import base64
import hashlib
import html
import re
from typing import Optional

# Muted tints for the pattern and its glow: they stay quiet next to real cover art
_TINTS = ("#3B4A63", "#4A3F5E", "#3D5A54", "#5E4B3A", "#4F4F5E", "#5A3F48", "#3F5560")

_BASE = "#16191E"
_TEXT = "#F0F2F5"
_MUTED = "#8B93A1"


def _seed(name: str) -> int:
    return int(hashlib.sha1((name or "").encode("utf-8")).hexdigest()[:8], 16)


def initials(name: str) -> str:
    words = [w for w in re.split(r"\s+", (name or "").strip()) if w]
    if len(words) >= 2:
        return (words[0][0] + words[1][0]).upper()
    return (name or "AT")[:2].upper()


def wrap_title(name: str, width: int = 13, max_lines: int = 3) -> list[str]:
    """Splits a name into lines of about `width` characters; the last line ends with … when it doesn't fit."""
    words = [w for w in re.split(r"\s+", (name or "").strip()) if w] or ["Game"]
    lines: list[str] = []
    current = ""
    for word in words:
        while len(word) > width:  # A single long word is cut across lines
            if current:
                lines.append(current)
                current = ""
            lines.append(word[:width])
            word = word[width:]
        candidate = f"{current} {word}".strip()
        if len(candidate) <= width:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = (lines[-1][: width - 1].rstrip() + "…")
    return lines


def _pattern(tint: str, seed: int, pid: str) -> str:
    """A grid of thin diagonal lines and dots; the offset comes from the seed."""
    off = seed % 40
    return f"""<pattern id="{pid}" width="40" height="40" patternUnits="userSpaceOnUse" patternTransform="translate({off} {off // 2}) rotate({(seed % 3) * 15 + 30})">
      <path d="M0 40 L40 0" stroke="{tint}" stroke-width="1" opacity="0.55"/>
      <circle cx="20" cy="20" r="1.6" fill="{tint}" opacity="0.8"/>
    </pattern>"""


def _badge(x: int, y: int, label: str, font: str) -> tuple[str, int]:
    text = html.escape(label)
    width = int(len(label) * 18.5 + 44)
    svg = (
        f'<rect x="{x}" y="{y}" width="{width}" height="56" rx="14" fill="#0F1114" fill-opacity="0.72" '
        f'stroke="#FFFFFF" stroke-opacity="0.12"/>'
        f'<text x="{x + 22}" y="{y + 37}" font-family="{font}" font-size="28" font-weight="500" fill="{_TEXT}">{text}</text>'
    )
    return svg, width


def _icon_image(icon_png: Optional[bytes], x: int, y: int, size: int, icon_px: int, opacity: float = 1.0) -> str:
    """The game's own icon, drawn big: smooth when it's detailed enough, crisp pixels when it's small."""
    if not icon_png:
        return ""
    rendering = "pixelated" if 0 < icon_px < 96 else "auto"
    data = base64.b64encode(icon_png).decode("ascii")
    return (
        f'<image x="{x}" y="{y}" width="{size}" height="{size}" opacity="{opacity}" preserveAspectRatio="xMidYMid meet" '
        f'style="image-rendering:{rendering}" href="data:image/png;base64,{data}"/>'
    )


def placeholder_svg(
    name: str,
    kind: str,
    runner: str = "",
    kind_label: str = "",
    font: str = "Inter, sans-serif",
    icon_png: Optional[bytes] = None,
    icon_px: int = 0,
    tint: Optional[str] = None,
) -> str:
    """SVG artwork for `kind` "cover" (600x900), "hero" (1920x620) or "icon" (128x128).

    `icon_png` (the game's .exe icon, `icon_px` its size) is drawn on the cover and the banner, and `tint` (a color
    taken from that icon) replaces the tint picked from the name."""
    seed = _seed(name)
    tint = tint if tint and re.fullmatch(r"#[0-9A-Fa-f]{6}", tint) else _TINTS[seed % len(_TINTS)]
    font_attr = html.escape(font, quote=True)

    if kind == "icon":
        return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="128" height="128">
  <defs>{_pattern(tint, seed, "ip")}</defs>
  <rect width="128" height="128" rx="24" fill="#252A32"/>
  <rect width="128" height="128" rx="24" fill="url(#ip)" opacity="0.6"/>
  <text x="64" y="80" text-anchor="middle" font-family="{font_attr}" font-size="44" font-weight="700" fill="{_TEXT}">{html.escape(initials(name))}</text>
</svg>"""

    if kind == "hero":
        return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 620" width="1920" height="620">
  <defs>
    {_pattern(tint, seed, "hp")}
    <radialGradient id="hg" cx="78%" cy="35%" r="60%">
      <stop offset="0%" stop-color="{tint}" stop-opacity="0.55"/>
      <stop offset="100%" stop-color="{_BASE}" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect width="1920" height="620" fill="{_BASE}"/>
  <rect width="1920" height="620" fill="url(#hp)"/>
  <rect width="1920" height="620" fill="url(#hg)"/>
  {_icon_image(icon_png, 1340, 110, 400, icon_px, 0.9)}
</svg>"""

    lines = wrap_title(name)
    size = 70 if max(len(line) for line in lines) <= 10 else 60
    line_h = int(size * 1.08)
    top = 740 - (len(lines) - 1) * line_h
    title = "".join(
        f'<text x="48" y="{top + i * line_h}" font-family="{font_attr}" font-size="{size}" font-weight="700" '
        f'letter-spacing="-1" fill="{_TEXT}">{html.escape(line)}</text>'
        for i, line in enumerate(lines)
    )
    badges = ""
    x = 48
    for label in (runner, kind_label):
        if label:
            svg, width = _badge(x, 796, label, font_attr)
            badges += svg
            x += width + 12
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 900" width="600" height="900">
  <defs>
    {_pattern(tint, seed, "cp")}
    <radialGradient id="cg" cx="{'50%' if icon_png else '80%'}" cy="{'32%' if icon_png else '15%'}" r="75%">
      <stop offset="0%" stop-color="{tint}" stop-opacity="0.6"/>
      <stop offset="100%" stop-color="{_BASE}" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="cs" x1="0" y1="0" x2="0" y2="1">
      <stop offset="45%" stop-color="{_BASE}" stop-opacity="0"/>
      <stop offset="100%" stop-color="{_BASE}" stop-opacity="0.9"/>
    </linearGradient>
  </defs>
  <rect width="600" height="900" fill="{_BASE}"/>
  <rect width="600" height="900" fill="url(#cp)"/>
  <rect width="600" height="900" fill="url(#cg)"/>
  <rect width="600" height="900" fill="url(#cs)"/>
  {_icon_image(icon_png, 160, 150, 280, icon_px)}
  {title}
  {badges}
</svg>"""
