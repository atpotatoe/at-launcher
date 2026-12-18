"""nxm:// links from the Nexus Mods website ("Mod manager download").

A file link looks like ``nxm://<game>/mods/<mod_id>/files/<file_id>?key=...&expires=...&user_id=...``.
The ``key``/``expires`` pair lets non-Premium accounts download that one file through the API; both are
secrets for a short time, so they are kept out of ``repr()`` and never logged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional
from urllib.parse import parse_qs, urlsplit

_FILE_PATH_RE = re.compile(r"^/mods/(\d+)/files/(\d+)/?$", re.IGNORECASE)
_COLLECTION_PATH_RE = re.compile(r"^/collections/", re.IGNORECASE)
_DOMAIN_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class NxmError(ValueError):
    pass


@dataclass(frozen=True)
class NxmLink:
    domain: str  # The game's id in the link, as written (case kept)
    mod_id: int
    file_id: int
    key: str = field(default="", repr=False)
    expires: int = field(default=0, repr=False)
    user_id: int = 0

    @property
    def has_download_key(self) -> bool:
        return bool(self.key and self.expires)


def _one(query: dict[str, list[str]], name: str) -> str:
    vals = query.get(name) or [""]
    return vals[0].strip()


def _int_param(query: dict[str, list[str]], name: str) -> int:
    raw = _one(query, name)
    if not raw:
        return 0
    if not raw.isdigit():
        raise NxmError(f"El enlace nxm:// tiene un valor no válido en '{name}'.")
    return int(raw)


def parse_nxm(uri: str) -> NxmLink:
    """Parse a Nexus "Mod manager download" link. Raises NxmError with a message for the user."""
    text = (uri or "").strip()
    if not text.lower().startswith("nxm://"):
        raise NxmError("No es un enlace nxm:// de Nexus Mods.")
    parts = urlsplit(text)
    domain = parts.netloc
    if domain.lower() in ("oauth", "premium"):
        raise NxmError("Este enlace de Nexus Mods es de inicio de sesión o membresía, no de un mod.")
    if not _DOMAIN_RE.match(domain or ""):
        raise NxmError("El enlace nxm:// no indica un juego válido.")
    if _COLLECTION_PATH_RE.match(parts.path or ""):
        raise NxmError("Las colecciones de Nexus Mods aún no son compatibles; instala sus mods uno por uno.")
    m = _FILE_PATH_RE.match(parts.path or "")
    if not m:
        raise NxmError("El enlace nxm:// no apunta a un archivo de mod (…/mods/<id>/files/<id>).")
    # A literal "+" stays "+" (parse_qs would make it a space): the key goes back to Nexus exactly as it came
    query = parse_qs(parts.query.replace("+", "%2B"), keep_blank_values=True)
    key = _one(query, "key")
    if key and (len(key) > 512 or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in key)):
        raise NxmError("El enlace nxm:// tiene una clave de descarga no válida.")
    return NxmLink(
        domain=domain,
        mod_id=int(m.group(1)),
        file_id=int(m.group(2)),
        key=key,
        expires=_int_param(query, "expires"),
        user_id=_int_param(query, "user_id"),
    )


def _norm_domain(domain: str) -> str:
    return re.sub(r"[^a-z0-9]", "", domain.lower())


def same_domain(a: str, b: str) -> bool:
    """Two Nexus game ids name the same game (links may differ in case and punctuation: SkyrimSE...)."""
    na, nb = _norm_domain(a or ""), _norm_domain(b or "")
    return bool(na) and na == nb


def find_game_for_domain(games: Iterable[Any], domain: str) -> Optional[Any]:
    """The library game whose Nexus domain matches the link's game id (case and punctuation ignored)."""
    for g in games:
        if same_domain(getattr(g, "nexus_domain", "") or "", domain):
            return g
    return None
