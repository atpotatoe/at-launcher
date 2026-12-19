"""Nexus Mods account and nxm:// handling behind both apps' HTTP servers, plus a small event log the UI polls
so installs started from a browser link (possibly in another process) show up in the open window."""

from __future__ import annotations

import itertools
import threading
import time
from typing import Any, Callable, Iterable, Optional

from .nexus_auth import NexusKeyStore
from .nxm import NxmError, find_game_for_domain, parse_nxm
from .sources.base import SourceUserError
from .sources.nexus import API_KEYS_PAGE, NexusApiError, NexusSource, suggest_nexus_game

NEXUS_ACCOUNT = "/api/nexus/account"
NEXUS_LOGOUT = "/api/nexus/logout"
NXM = "/api/nxm"
EVENTS = "/api/events"
NEXUS_SUGGESTION = "/api/nexus/suggestion"


class EventLog:
    """Recent notices for the UI (toasts), numbered so a poller only gets new ones."""

    def __init__(self, keep: int = 50) -> None:
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._events: list[dict[str, Any]] = []
        self._keep = keep

    def push(
        self,
        message: str,
        error: bool = False,
        kind: str = "notice",
        slug: str = "",
        key: str = "",
        params: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """`message` is the Spanish text; `key`/`params` let the UI translate it (key = the Spanish template)."""
        ev = {
            "id": next(self._ids), "kind": kind, "message": message, "error": error, "slug": slug,
            "key": key, "params": dict(params or {}), "time": time.time(),
        }
        with self._lock:
            self._events.append(ev)
            del self._events[: -self._keep]
        return ev

    def since(self, last_id: int) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(e) for e in self._events if e["id"] > last_id]

    @property
    def last_id(self) -> int:
        with self._lock:
            return self._events[-1]["id"] if self._events else 0


class NexusController:
    def __init__(
        self,
        store: NexusKeyStore,
        source: NexusSource,
        online: Any,
        games_fn: Callable[[], Iterable[Any]],
        events: EventLog,
        on_installed: Callable[[Any], None] = lambda game: None,
        entry_fn: Callable[[str], dict[str, Any]] = lambda slug: {},
    ) -> None:
        self.store = store
        self.source = source
        self.online = online
        self.games_fn = games_fn
        self.events = events
        self.on_installed = on_installed
        self.entry_fn = entry_fn  # The game's saved settings entry ({} when it has none)
        self._nxm_lock = threading.Lock()  # One link at a time; clicks queue up

    # ---- account ----
    def account_state(self) -> dict[str, Any]:
        acc = self.store.account()
        connected = bool(self.store.get_key())
        return {
            "connected": connected,
            "name": acc.get("name", "") if connected else "",
            "is_premium": bool(acc.get("is_premium")) if connected else False,
            "is_supporter": bool(acc.get("is_supporter")) if connected else False,
            "storage": self.store.backend,
            "api_keys_url": API_KEYS_PAGE,
            "sso_available": False,  # Needs an application slug from Nexus (app registration)
            **self.source.rate_status(),
        }

    def connect(self, api_key: str) -> dict[str, Any]:
        key = (api_key or "").strip()
        if not key or len(key) > 512 or any(c.isspace() for c in key):
            raise SourceUserError("Pega tu clave de API personal de Nexus Mods (sin espacios).")
        account = self.source.validate(key)  # Raises with a clear message for a wrong key
        self.store.save(key, account)
        return self.account_state()

    def disconnect(self) -> dict[str, Any]:
        self.store.clear()
        return self.account_state()

    # ---- linking games ----
    def suggestion(self, slug: str) -> Optional[dict[str, Any]]:
        """The Nexus game that looks like this one ({"domain", "name", "mods"}), for a game with no Nexus link.

        None when the game is linked, the user unlinked it, the account isn't connected, or the game's loader is
        only AT Launcher's default guess (a custom game with no Thunderstore community and no loader picked:
        its Nexus files might not fit BepInEx)."""
        game = next((g for g in self.games_fn() if g.slug == slug), None)
        if game is None or str(getattr(game, "nexus_domain", "") or "").strip() or not self.store.get_key():
            return None
        entry = self.entry_fn(slug) or {}
        if entry.get("nexus_domain_custom"):
            return None
        if not (getattr(game, "has_thunderstore", False) or entry.get("mod_loader_custom")):
            return None
        try:
            games = self.source.games_index()
        except (NexusApiError, SourceUserError):
            return None
        return suggest_nexus_game(games, [game.name, getattr(game, "steam_folder_name", "") or ""])

    # ---- nxm:// ----
    def handle_nxm(self, uri: str, background: bool = True) -> dict[str, Any]:
        """Check the link now (so the caller gets an error for a bad one) and install it, in a thread by default."""
        try:
            link = parse_nxm(uri)
        except NxmError as exc:
            self.events.push(str(exc), error=True, kind="nxm")
            raise
        game = find_game_for_domain(self.games_fn(), link.domain)
        if game is None:
            msg = (
                f"Ningún juego de tu biblioteca usa \"{link.domain}\" en Nexus Mods. Añade el juego o escribe ese "
                "dominio en Ajustes → Dominio de Nexus Mods."
            )
            self.events.push(msg, error=True, kind="nxm")
            raise NxmError(msg)
        if not self.store.get_key():
            msg = "Conecta tu cuenta de Nexus Mods en Ajustes → Nexus Mods para instalar desde enlaces nxm://."
            self.events.push(msg, error=True, kind="nxm", slug=game.slug)
            raise SourceUserError(msg)

        def run() -> None:
            with self._nxm_lock:
                try:
                    res = self.online.install_from_nxm(game, link)
                    params = {"name": res["name"], "version": res["version"], "game": game.name}
                    self.events.push(
                        "Instalado {name} v{version} en {game}".format(**params), kind="nxm", slug=game.slug,
                        key="Instalado {name} v{version} en {game}", params=params,
                    )
                    self.on_installed(game)
                except SourceUserError as exc:
                    self.events.push(str(exc), error=True, kind="nxm", slug=game.slug)
                except Exception as exc:  # noqa: BLE001 - shown to the user; never includes the link's key
                    self.events.push(f"No se pudo instalar el mod de Nexus: {type(exc).__name__}", error=True, kind="nxm", slug=game.slug)

        params = {"mod": link.mod_id, "game": game.name}
        self.events.push(
            "Descargando el mod {mod} de Nexus Mods para {game}...".format(**params), kind="nxm_start", slug=game.slug,
            key="Descargando el mod {mod} de Nexus Mods para {game}...", params=params,
        )
        if background:
            threading.Thread(target=run, name="nxm-install", daemon=True).start()
        else:
            run()
        return {"ok": True, "game": game.slug, "mod_id": link.mod_id, "file_id": link.file_id}


def handle_nexus_get(ctrl: NexusController, path: str, params: dict[str, Any]) -> Optional[tuple[int, dict]]:
    if path == NEXUS_ACCOUNT:
        return 200, ctrl.account_state()
    if path == EVENTS:
        try:
            since = int(str(params.get("since") or "0"))
        except ValueError:
            since = 0
        return 200, {"events": ctrl.events.since(since), "last_id": ctrl.events.last_id}
    if path == NEXUS_SUGGESTION:
        return 200, {"suggestion": ctrl.suggestion(str(params.get("game") or "").strip())}
    return None


def handle_nexus_post(ctrl: NexusController, path: str, body: dict[str, Any]) -> Optional[tuple[int, dict]]:
    try:
        if path == NEXUS_ACCOUNT:
            return 200, ctrl.connect(str(body.get("api_key") or ""))
        if path == NEXUS_LOGOUT:
            return 200, ctrl.disconnect()
        if path == NXM:
            return 200, ctrl.handle_nxm(str(body.get("uri") or ""))
    except (NxmError, SourceUserError) as exc:
        return 400, {"error": str(exc)}
    return None
