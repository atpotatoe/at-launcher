"""Launcher theme: an accent color and a background tone, chosen in Settings > Appearance.

The page reads the tone table from the state (`tone_table()`), so its colors live only here; the desktop
window uses `window_background()` to paint its first frame in the same tone, before the page loads.
"""

from __future__ import annotations

import re

DEFAULT_ACCENT = "#3B82F6"
DEFAULT_TONE = "graphite"

# Each tone: base, lowest, low (sidebar/panels), container (cards), high (hover), highest, outline, outline-variant
TONES: dict[str, dict[str, str]] = {
    "graphite": {
        "surface": "#0F1114", "surface-lowest": "#0B0D10", "surface-low": "#16191E", "surface-container": "#1E2229",
        "surface-high": "#252A32", "surface-highest": "#2E343E", "outline": "#3A414D", "outline-variant": "#24282E",
    },
    "oled": {
        "surface": "#000000", "surface-lowest": "#000000", "surface-low": "#0A0A0B", "surface-container": "#131315",
        "surface-high": "#1B1B1E", "surface-highest": "#252528", "outline": "#36363B", "outline-variant": "#1C1C1F",
    },
    "slate": {
        "surface": "#0D1424", "surface-lowest": "#09101D", "surface-low": "#131C31", "surface-container": "#1A253E",
        "surface-high": "#222E4A", "surface-highest": "#2B3857", "outline": "#3D4B6B", "outline-variant": "#1F2A42",
    },
    "warm": {
        "surface": "#17110D", "surface-lowest": "#120D0A", "surface-low": "#201813", "surface-container": "#2A1F18",
        "surface-high": "#33271F", "surface-highest": "#3E3027", "outline": "#56463A", "outline-variant": "#2F241C",
    },
}

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def normalize_accent(value: object) -> str:
    """A `#RRGGBB` accent in upper case, or the default blue for anything else."""
    text = str(value or "").strip()
    return text.upper() if _HEX.match(text) else DEFAULT_ACCENT


def normalize_tone(value: object) -> str:
    text = str(value or "").strip().lower()
    return text if text in TONES else DEFAULT_TONE


def hex_to_channels(hex_color: str) -> str:
    """`#3B82F6` -> `59 130 246`, the form the stylesheet's `rgb(var(--at-…) / alpha)` colors expect."""
    h = hex_color.lstrip("#")
    return " ".join(str(int(h[i:i + 2], 16)) for i in (0, 2, 4))


def tone_table() -> dict[str, dict[str, str]]:
    """Every tone as CSS channel values keyed by variable name, e.g. {"graphite": {"--at-surface": "15 17 20", …}}."""
    return {
        name: {f"--at-{key}": hex_to_channels(value) for key, value in colors.items()}
        for name, colors in TONES.items()
    }


def window_background(tone: object) -> tuple[float, float, float]:
    """The tone's base color as 0–1 floats, for the native window's background."""
    h = TONES[normalize_tone(tone)]["surface"].lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def window_background_hex(tone: object) -> str:
    """The tone's base color as `#RRGGBB`, for windows that take a hex string (pywebview)."""
    return TONES[normalize_tone(tone)]["surface"]
