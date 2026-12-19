"""Nexus Mods (public API v1).

Needs the user's own API key (see ``nexus_auth``). Every request carries the ``apikey`` header plus
``Application-Name``/``Application-Version`` and a descriptive User-Agent, as Nexus asks.

- Browsing: v1 has no search, so the list is the game's trending, latest added and latest updated mods,
  plus a direct lookup when the search box holds a mod id or a nexusmods.com link.
- Downloads: Premium accounts get a link straight from the API. Free accounts must click "Mod Manager
  Download" on the website; that opens an ``nxm://`` link whose ``key``/``expires`` unlock one file.
- Updates: one ``updated.json`` call tells which installed mods changed in the last month. A newer file is
  the one Nexus lists as replacing the installed file (``file_updates``); a mod's other main files are
  variants (Lite/Full, x86/x64...), not updates. Without that list, an outdated main file is replaced by the
  mod's only main file, if there is just one.

Secrets (the API key, nxm keys, signed CDN links) never reach logs or error messages: network errors are
reworded instead of passing on the exception text, which would include the request URL.
"""

from __future__ import annotations

import html
import json
import platform
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import requests

from ..models import RemotePackage, RemoteVersion, SourceInfo
from ..nxm import same_domain
from .base import ModSource, SourceUserError, archive_kind, download_verified, safe_file_name

NEXUS_API = "https://api.nexusmods.com"
NEXUS_WEB = "https://www.nexusmods.com"
API_KEYS_PAGE = "https://www.nexusmods.com/settings/api-keys"

LIST_TTL = 15 * 60  # Seconds the trending/latest lists are reused
MOD_TTL = 5 * 60  # Nexus caches mod info for 5 minutes too
UPDATE_CHECK_TTL = 6 * 3600
GAMES_TTL = 7 * 86400  # Nexus's list of games changes slowly
# Nexus games whose mods need a loader AT Launcher doesn't have, so a link is never suggested for them
NO_SUGGESTION_DOMAINS = {
    "balatro": "Steamodded/Lovely",
    "subnautica": "QModManager",
    "subnauticabelowzero": "QModManager",
    "bonelab": "",  # Mostly SDK content (avatars, maps) for the game's own Mods folder
    "site": "",  # "Modding Tools", not a game
}
UNSUPPORTED_ARCHIVES = (".7z", ".rar")
OUTDATED_FILE_CATEGORIES = ("OLD_VERSION", "ARCHIVED", "REMOVED")
# category_id → name, for files that come without category_name (removed files do: category_id 6)
FILE_CATEGORY_IDS = {1: "MAIN", 2: "UPDATE", 3: "OPTIONAL", 4: "OLD_VERSION", 5: "MISCELLANEOUS", 6: "REMOVED", 7: "ARCHIVED"}

_ID_RE = re.compile(r"^nexus-(\d+)(?:-(\d+))?$")
_LOOKUP_RE = re.compile(r"(?:nexusmods\.com/(?:games/)?([^/\s]+)/mods/|^#?)(\d+)(?:[/?#\s]|$)", re.IGNORECASE)
_BBCODE_RE = re.compile(r"\[/?[a-z*]+(?:=[^\]]*)?\]", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")


class NexusApiError(SourceUserError):
    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


class NexusAuthRequired(NexusApiError):
    pass


class NexusPremiumRequired(NexusApiError):
    pass


def package_id(mod_id: int, file_id: int = 0) -> str:
    return f"nexus-{mod_id}-{file_id}" if file_id else f"nexus-{mod_id}"


def parse_package_id(pid: str) -> tuple[int, int]:
    m = _ID_RE.match((pid or "").strip().lower())
    if not m:
        raise NexusApiError(f"'{pid}' no es un mod de Nexus Mods.")
    return int(m.group(1)), int(m.group(2) or 0)


def parse_ref(ref: str) -> tuple[str, int, int]:
    """An installed file's "domain/mod_id/file_id" (``source_ref``); ("", 0, 0) when it isn't one."""
    parts = (ref or "").split("/")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        return "", 0, 0
    return parts[0], int(parts[1]), int(parts[2])


def file_category(f: dict[str, Any]) -> str:
    name = str(f.get("category_name") or "").upper()
    return name or FILE_CATEGORY_IDS.get(_int(f.get("category_id")), "")


def _clean_version(value: Any) -> str:
    """Authors often write "v1.0.1"; the app shows "v" itself."""
    return re.sub(r"^[vV](?=\d)", "", str(value or "").strip())


def _files_by_id(record: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {_int(f.get("file_id")): f for f in record.get("files") or [] if isinstance(f, dict) and _int(f.get("file_id"))}


def successor_chain(record: dict[str, Any], file_id: int) -> list[int]:
    """The files that replaced ``file_id``, oldest first, from Nexus's ``file_updates`` list."""
    nxt: dict[int, tuple[int, int]] = {}
    for u in record.get("file_updates") or []:
        if not isinstance(u, dict):
            continue
        old, new, ts = _int(u.get("old_file_id")), _int(u.get("new_file_id")), _int(u.get("uploaded_timestamp"))
        if old and new and old != new and (old not in nxt or ts > nxt[old][1]):
            nxt[old] = (new, ts)
    chain: list[int] = []
    cur, seen = file_id, {file_id}
    while cur in nxt and nxt[cur][0] not in seen:
        cur = nxt[cur][0]
        seen.add(cur)
        chain.append(cur)
    return chain


def is_outdated(record: dict[str, Any], file_id: int) -> bool:
    """The file was moved to old versions/archived, or is gone from the mod's file list."""
    f = _files_by_id(record).get(file_id)
    return f is None or file_category(f) in OUTDATED_FILE_CATEGORIES


def update_target(record: dict[str, Any], file_id: int, main_entry: bool) -> Optional[dict[str, Any]]:
    """The file that replaces an installed one, or None when it's current (or the successor is unclear).

    ``main_entry``: the installed entry holds the mod's main file (id "nexus-<mod>"); only those fall back to
    the mod's single main file when Nexus doesn't say what replaced them.
    """
    files = _files_by_id(record)
    for fid in reversed(successor_chain(record, file_id)):
        f = files.get(fid)
        if f is not None and file_category(f) not in OUTDATED_FILE_CATEGORIES:
            return f
    if not main_entry or not is_outdated(record, file_id):
        return None
    mains = [f for fid, f in files.items() if fid != file_id and file_category(f) == "MAIN"]
    return mains[0] if len(mains) == 1 else None


def mod_page(domain: str, mod_id: int) -> str:
    return f"{NEXUS_WEB}/{domain}/mods/{mod_id}"


def files_page(domain: str, mod_id: int) -> str:
    return f"{mod_page(domain, mod_id)}?tab=files"


def _iso(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def _plain(text: Any) -> str:
    s = str(text or "")
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.IGNORECASE)
    s = _TAG_RE.sub("", s)
    s = _BBCODE_RE.sub("", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _name_key(name: str) -> str:
    """A game title compared without case, spaces, punctuation or ™: "R.E.P.O." -> "repo"."""
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def suggest_nexus_game(games: list[dict[str, Any]], names: list[str]) -> Optional[dict[str, Any]]:
    """The one Nexus game whose title is exactly one of `names` (ignoring case and punctuation), with mods.

    No partial matches ("Hades" never suggests "Hades II"), and None when two Nexus games match or the match is a
    game AT Launcher can't mod (NO_SUGGESTION_DOMAINS).
    """
    keys = {k for k in (_name_key(n) for n in names) if k}
    hits = {g["domain"]: g for g in games if _name_key(g.get("name", "")) in keys}
    if len(hits) != 1:
        return None
    game = next(iter(hits.values()))
    if game["domain"] in NO_SUGGESTION_DOMAINS or _int(game.get("mods")) <= 0:
        return None
    return dict(game)


def unsupported_archive_message(file_name: str) -> str:
    ext = Path(file_name).suffix.lower() or "?"
    return (
        f"Este archivo de Nexus es {ext} y AT Launcher solo instala .zip por ahora. Descárgalo desde la página del mod, "
        "extráelo e impórtalo con \"Mods Instalados → + Mod local\" (el .dll o un .zip)."
    )


class NexusSource(ModSource):
    info = SourceInfo(id="nexus", display_name="Nexus Mods", requires_account=True)

    def __init__(
        self,
        session: requests.Session,
        cache_dir: Path,
        downloads_dir: Path,
        key_fn: Callable[[], Optional[str]] = lambda: None,
        account_fn: Callable[[], dict[str, Any]] = dict,
        app_version: str = "0",
        app_name: str = "AT Launcher",
    ) -> None:
        super().__init__(session, cache_dir, downloads_dir)
        self.key_fn = key_fn
        self.account_fn = account_fn
        self.app_version = app_version
        self.app_name = app_name
        self._lock = threading.RLock()
        self._mem: dict[str, tuple[float, Any]] = {}
        self.rate: dict[str, str] = {}
        self._blocked_until = 0.0

    # ---- HTTP ----
    def _headers(self, key: str) -> dict[str, str]:
        return {
            "apikey": key,
            "Application-Name": self.app_name,
            "Application-Version": self.app_version,
            "User-Agent": (
                f"ATLauncher/{self.app_version} ({platform.system()} {platform.release()}; {platform.machine()}) "
                f"Python/{sys.version_info.major}.{sys.version_info.minor} requests/{requests.__version__}"
            ),
            "Accept": "application/json",
        }

    def _note_rate(self, headers: Any) -> None:
        for name in ("X-RL-Hourly-Limit", "X-RL-Hourly-Remaining", "X-RL-Hourly-Reset",
                     "X-RL-Daily-Limit", "X-RL-Daily-Remaining", "X-RL-Daily-Reset"):
            val = headers.get(name) if headers else None
            if val is not None:
                self.rate[name] = str(val)

    def rate_status(self) -> dict[str, Any]:
        return {
            "daily_remaining": _int(self.rate.get("X-RL-Daily-Remaining")) if "X-RL-Daily-Remaining" in self.rate else None,
            "hourly_remaining": _int(self.rate.get("X-RL-Hourly-Remaining")) if "X-RL-Hourly-Remaining" in self.rate else None,
        }

    def _check_rate(self) -> None:
        if time.time() < self._blocked_until:
            raise NexusApiError("Se alcanzó el límite de peticiones de Nexus Mods. Vuelve a intentarlo en unos minutos.", 429)
        if self.rate.get("X-RL-Daily-Remaining") == "0" and self.rate.get("X-RL-Hourly-Remaining") == "0":
            reset = self.rate.get("X-RL-Hourly-Reset", "")
            raise NexusApiError(
                f"Se alcanzó el límite de peticiones de Nexus Mods{f' (se renueva: {reset})' if reset else ''}.", 429
            )

    def _request(self, path: str, params: Optional[dict[str, Any]] = None, key: Optional[str] = None) -> Any:
        key = key if key is not None else self.key_fn()
        if not key:
            raise NexusAuthRequired("Conecta tu cuenta de Nexus Mods en Ajustes → Nexus Mods para usar esta fuente.")
        self._check_rate()
        try:
            resp = self.session.get(NEXUS_API + path, params=params, headers=self._headers(key), timeout=30)
        except requests.RequestException:
            # The exception text holds the URL (and a download key, for download links): don't pass it on
            raise NexusApiError("No se pudo conectar con Nexus Mods. Revisa tu conexión.") from None
        self._note_rate(resp.headers)
        status = resp.status_code
        if status == 401:
            raise NexusAuthRequired("Nexus Mods rechazó la clave de API. Vuelve a conectar tu cuenta en Ajustes → Nexus Mods.", 401)
        if status == 403:
            raise NexusPremiumRequired(
                "Nexus Mods solo deja descargar desde la app a cuentas Premium. Abre el mod en Nexus y pulsa "
                "\"Mod Manager Download\": AT Launcher recibirá el enlace y lo instalará.",
                403,
            )
        if status == 404:
            raise NexusApiError("Nexus Mods no encontró ese mod o archivo.", 404)
        if status == 410:
            raise NexusApiError("El enlace de descarga de Nexus caducó. Vuelve a pulsar \"Mod Manager Download\" en la página del mod.", 410)
        if status == 400:
            raise NexusApiError("Nexus Mods no aceptó el enlace de descarga (no corresponde a tu cuenta o a ese archivo).", 400)
        if status == 429:
            self._blocked_until = time.time() + 60
            raise NexusApiError("Se alcanzó el límite de peticiones de Nexus Mods. Vuelve a intentarlo más tarde.", 429)
        if status >= 400:
            raise NexusApiError(f"Nexus Mods respondió con un error ({status}).", status)
        try:
            return resp.json()
        except ValueError:
            raise NexusApiError("Nexus Mods devolvió una respuesta que no se pudo leer.") from None

    # ---- account ----
    def validate(self, api_key: str) -> dict[str, Any]:
        """Check a key and return the account's public details (never the key or the e-mail)."""
        data = self._request("/v1/users/validate.json", key=api_key.strip())
        if not isinstance(data, dict):
            raise NexusApiError("Nexus Mods devolvió una respuesta que no se pudo leer.")
        return {
            "user_id": _int(data.get("user_id")),
            "name": str(data.get("name") or ""),
            "is_premium": bool(data.get("is_premium") or data.get("is_premium?")),
            "is_supporter": bool(data.get("is_supporter") or data.get("is_supporter?")),
            "profile_url": str(data.get("profile_url") or ""),
        }

    def is_premium(self) -> bool:
        return bool((self.account_fn() or {}).get("is_premium"))

    # ---- games ----
    def games_index(self) -> list[dict[str, Any]]:
        """Every game on Nexus Mods as {"domain", "name", "mods"}: one request a week, kept on disk.

        A stale copy is used when Nexus can't be reached; raises when there's no copy at all."""
        path = self.cache_dir / "_games.json"
        with self._lock:
            hit = self._mem.get("games")
            if hit and time.time() - hit[0] < GAMES_TTL:
                return hit[1]
            cached = self._read_json(path)
            if not (isinstance(cached, dict) and time.time() - cached.get("fetched_at", 0) < GAMES_TTL):
                try:
                    data = self._request("/v1/games.json")
                    games = [
                        {"domain": str(g.get("domain_name") or "").lower(), "name": str(g.get("name") or ""), "mods": _int(g.get("mods"))}
                        for g in (data if isinstance(data, list) else [])
                        if isinstance(g, dict) and g.get("domain_name")
                    ]
                    if not games:
                        raise NexusApiError("Nexus Mods devolvió una lista de juegos vacía.")
                    cached = {"fetched_at": time.time(), "games": games}
                    self._write_json(path, cached)
                except NexusApiError:
                    if not isinstance(cached, dict):
                        raise
            games = list(cached.get("games") or [])
            self._mem["games"] = (time.time(), games)
            return games

    # ---- disk cache ----
    def _cache_file(self, domain: str, *parts: str) -> Path:
        return self.cache_dir / safe_file_name(domain.lower(), "game") / Path(*parts)

    def _read_json(self, path: Path) -> Optional[Any]:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _write_json(self, path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(path)

    # ---- packages ----
    def _categories(self, domain: str) -> dict[int, str]:
        path = self._cache_file(domain, "game.json")
        cached = self._read_json(path)
        if not (isinstance(cached, dict) and time.time() - cached.get("fetched_at", 0) < 7 * 86400):
            try:
                info = self._request(f"/v1/games/{domain}.json")
                cached = {"fetched_at": time.time(), "categories": info.get("categories", []) if isinstance(info, dict) else []}
                self._write_json(path, cached)
            except NexusApiError:
                cached = cached if isinstance(cached, dict) else {"categories": []}
        return {
            _int(c.get("category_id")): str(c.get("name") or "")
            for c in (cached.get("categories") or [])
            if isinstance(c, dict)
        }

    def _mod_to_package(self, domain: str, m: dict[str, Any], cats: Optional[dict[int, str]] = None) -> Optional[RemotePackage]:
        mod_id = _int(m.get("mod_id"))
        if not mod_id or m.get("available") is False or str(m.get("status") or "published") != "published":
            return None
        cat = (cats or {}).get(_int(m.get("category_id")), "")
        return RemotePackage(
            source="nexus",
            id=package_id(mod_id),
            name=_plain(m.get("name")) or f"Mod {mod_id}",
            author=_plain(m.get("author") or m.get("uploaded_by")),
            description=_plain(m.get("summary")),
            versions=[RemoteVersion(version=_clean_version(m.get("version")), download_url="")],
            icon_url=str(m.get("picture_url") or ""),
            page_url=mod_page(domain, mod_id),
            categories=[cat] if cat else [],
            downloads=_int(m.get("mod_downloads")),
            rating=_int(m.get("endorsement_count")),
            date_updated=_iso(m.get("updated_timestamp")),
            has_nsfw=bool(m.get("contains_adult_content")),
        )

    def list_packages(self, game_key: str = "", force_refresh: bool = False) -> list[RemotePackage]:
        domain = game_key
        if not domain:
            return []
        path = self._cache_file(domain, "lists.json")
        cached = self._read_json(path)
        fresh = isinstance(cached, dict) and time.time() - cached.get("fetched_at", 0) < LIST_TTL
        if force_refresh or not fresh:
            mods: dict[int, dict[str, Any]] = {}
            for kind in ("trending", "latest_updated", "latest_added"):
                rows = self._request(f"/v1/games/{domain}/mods/{kind}.json")
                for m in rows if isinstance(rows, list) else []:
                    if isinstance(m, dict) and _int(m.get("mod_id")):
                        mods.setdefault(_int(m.get("mod_id")), m)
            cached = {"fetched_at": time.time(), "mods": list(mods.values())}
            self._write_json(path, cached)
        cats = self._categories(domain)
        out = [self._mod_to_package(domain, m, cats) for m in cached.get("mods", [])]
        return [p for p in out if p is not None]

    def has_local_catalog(self, game_key: str = "") -> bool:
        return False

    def cached_packages(self, game_key: str = "") -> Optional[list[RemotePackage]]:
        """Mods whose files were looked up before (installed or viewed), from disk; never touches the network."""
        mods_dir = self._cache_file(game_key, "mods")
        if not game_key or not mods_dir.is_dir():
            return None
        out: list[RemotePackage] = []
        for f in sorted(mods_dir.glob("*.json")):
            data = self._read_json(f)
            if isinstance(data, dict):
                pkg = self._package_from_record(game_key, data)
                if pkg is not None:
                    out.append(pkg)
        return out

    def lookup(self, query: str, game_key: str = "") -> Optional[RemotePackage]:
        """A mod id or nexusmods.com link typed in the search box."""
        m = _LOOKUP_RE.search((query or "").strip())
        if not m or not game_key:
            return None
        if m.group(1) and not same_domain(m.group(1), game_key):
            raise NexusApiError(
                f"Ese enlace es de otro juego en Nexus Mods ({m.group(1)}). Búscalo desde la lista de mods de ese juego."
            )
        return self.get_package(package_id(int(m.group(2))), game_key)

    def _fetch_record(self, domain: str, mod_id: int, force: bool = False) -> dict[str, Any]:
        mem_key = f"{domain.lower()}/{mod_id}"
        with self._lock:
            hit = self._mem.get(mem_key)
            if hit and not force and time.time() - hit[0] < MOD_TTL:
                return hit[1]
        mod = self._request(f"/v1/games/{domain}/mods/{mod_id}.json")
        files = self._request(f"/v1/games/{domain}/mods/{mod_id}/files.json")
        record = {
            "fetched_at": time.time(),
            "mod": mod if isinstance(mod, dict) else {},
            "files": (files or {}).get("files", []) if isinstance(files, dict) else [],
            "file_updates": (files or {}).get("file_updates", []) if isinstance(files, dict) else [],
        }
        self._write_json(self._cache_file(domain, "mods", f"{mod_id}.json"), record)
        with self._lock:
            self._mem[mem_key] = (time.time(), record)
        return record

    @staticmethod
    def _file_version(f: dict[str, Any], mod: dict[str, Any]) -> RemoteVersion:
        size = _int(f.get("size_in_bytes")) or _int(f.get("size_kb")) * 1024 or _int(f.get("size")) * 1024
        name = _plain(f.get("name"))
        desc = _plain(f.get("description"))
        return RemoteVersion(
            version=_clean_version(f.get("version") or f.get("mod_version") or mod.get("version")) or "0",
            download_url="",
            file_name=str(f.get("file_name") or ""),
            file_size=size,
            description=f"{name} — {desc}" if name and desc else (name or desc),
            date=_iso(f.get("uploaded_timestamp")),
        )

    def _package_from_record(self, domain: str, record: dict[str, Any]) -> Optional[RemotePackage]:
        mod = record.get("mod") or {}
        pkg = self._mod_to_package(domain, mod)
        if pkg is None:
            return None
        files = [f for f in record.get("files") or [] if isinstance(f, dict) and _int(f.get("file_id"))]
        main = [f for f in files if file_category(f) == "MAIN"]
        usable = main or [f for f in files if file_category(f) not in OUTDATED_FILE_CATEGORIES]
        usable.sort(key=lambda f: (bool(f.get("is_primary")), _int(f.get("uploaded_timestamp"))), reverse=True)
        versions = []
        for f in usable:
            v = self._file_version(f, mod)
            v.ref = f"{domain}/{pkg.id.split('-')[1]}/{_int(f.get('file_id'))}"
            versions.append(v)
        pkg.versions = versions
        return pkg

    def get_package(self, package_id_: str, game_key: str = "") -> Optional[RemotePackage]:
        mod_id, _ = parse_package_id(package_id_)
        try:
            record = self._fetch_record(game_key, mod_id)
        except NexusApiError as exc:
            if exc.status == 404:
                return None
            raise
        return self._package_from_record(game_key, record)

    def file_info(self, domain: str, mod_id: int, file_id: int) -> tuple[RemotePackage, RemoteVersion, bool]:
        """(package, version, is_main_file) for one file of a mod; used for nxm:// links."""
        record = self._fetch_record(domain, mod_id)
        pkg = self._package_from_record(domain, record)
        f = next((x for x in record.get("files") or [] if _int(x.get("file_id")) == file_id), None)
        if f is None:  # Uploaded in the last few minutes: look again
            record = self._fetch_record(domain, mod_id, force=True)
            pkg = self._package_from_record(domain, record)
            f = next((x for x in record.get("files") or [] if _int(x.get("file_id")) == file_id), None)
        if pkg is None or f is None:
            raise NexusApiError("Nexus Mods no encontró ese archivo del mod (¿lo retiraron?).", 404)
        ver = self._file_version(f, record.get("mod") or {})
        ver.ref = f"{domain}/{mod_id}/{file_id}"
        return pkg, ver, file_category(f) == "MAIN"

    def cached_record(self, game_key: str, mod_id: int) -> Optional[dict[str, Any]]:
        """The mod and its files as last read from Nexus (disk cache); never touches the network."""
        record = self._read_json(self._cache_file(game_key, "mods", f"{mod_id}.json")) if game_key else None
        return record if isinstance(record, dict) else None

    def installed_update(self, game_key: str, ref: str, main_entry: bool) -> Optional[tuple[RemotePackage, RemoteVersion]]:
        """(package, version) of the file that replaces the installed file ``ref``; None when it's current.
        Reads only the disk cache (``refresh_installed`` keeps it fresh)."""
        _, mod_id, file_id = parse_ref(ref)
        record = self.cached_record(game_key, mod_id) if mod_id else None
        if record is None:
            return None
        f = update_target(record, file_id, main_entry)
        pkg = self._package_from_record(game_key, record) if f is not None else None
        if f is None or pkg is None:
            return None
        ver = self._file_version(f, record.get("mod") or {})
        ver.ref = f"{game_key}/{mod_id}/{_int(f.get('file_id'))}"
        return pkg, ver

    # ---- updates ----
    def refresh_installed(self, game_key: str, mod_ids: list[int], force: bool = False) -> int:
        """Re-read the files of installed mods that changed on Nexus (one call for the whole game, plus two per
        changed mod). Returns how many were re-read."""
        if not game_key or not mod_ids:
            return 0
        stamp_path = self._cache_file(game_key, "updates.json")
        stamp = self._read_json(stamp_path)
        last = stamp.get("checked_at", 0) if isinstance(stamp, dict) else 0
        if not force and time.time() - last < UPDATE_CHECK_TTL:
            return 0
        rows = self._request(f"/v1/games/{game_key}/mods/updated.json", params={"period": "1m"})
        changed = {
            _int(r.get("mod_id")): _int(r.get("latest_file_update"))
            for r in (rows if isinstance(rows, list) else [])
            if isinstance(r, dict)
        }
        count = 0
        for mod_id in mod_ids:
            record = self._read_json(self._cache_file(game_key, "mods", f"{mod_id}.json"))
            seen = record.get("fetched_at", 0) if isinstance(record, dict) else 0
            stale_month = time.time() - seen > 25 * 86400  # Older than updated.json's window: just re-read
            if record is None or stale_month or changed.get(mod_id, 0) > seen:
                self._fetch_record(game_key, mod_id, force=True)
                count += 1
        self._write_json(stamp_path, {"checked_at": time.time()})
        return count

    # ---- downloads ----
    def download_file(self, ref: str, file_name: str, key: str = "", expires: int = 0) -> Path:
        domain, mod_id, file_id = ref.split("/")
        if Path(file_name).suffix.lower() in UNSUPPORTED_ARCHIVES:
            raise NexusApiError(unsupported_archive_message(file_name))
        params = {"key": key, "expires": expires} if key else None
        links = self._request(f"/v1/games/{domain}/mods/{mod_id}/files/{file_id}/download_link.json", params=params)
        uri = next((str(x.get("URI") or "") for x in (links if isinstance(links, list) else []) if isinstance(x, dict) and x.get("URI")), "")
        if not uri.startswith("https://"):
            raise NexusApiError("Nexus Mods no devolvió un enlace de descarga.")
        dest = self.downloads_dir / "nexus" / safe_file_name(domain) / mod_id / file_id / safe_file_name(file_name, f"{file_id}.zip")
        try:
            download_verified(self.session, uri, dest, timeout=300)
        except requests.RequestException:
            raise NexusApiError("Falló la descarga desde Nexus Mods. Revisa tu conexión y vuelve a intentarlo.") from None
        kind = archive_kind(dest)
        if kind in ("7z", "rar"):
            raise NexusApiError(unsupported_archive_message(f"x.{kind}"))
        return dest

    def download(self, pkg: RemotePackage, version: RemoteVersion) -> Path:
        if not version.ref:
            raise NexusApiError(f"{pkg.name}: Nexus Mods no indicó qué archivo descargar.")
        return self.download_file(version.ref, version.file_name or f"{pkg.id}.zip")

    def list_extras(self, game_key: str = "") -> dict[str, Any]:
        acc = self.account_fn() or {}
        return {
            "account": {"name": acc.get("name", ""), "is_premium": bool(acc.get("is_premium"))},
            "download_via_site": not acc.get("is_premium"),
            "browse_url": f"{NEXUS_WEB}/{game_key}/mods" if game_key else NEXUS_WEB,
            "lookup_hint": True,
        }
