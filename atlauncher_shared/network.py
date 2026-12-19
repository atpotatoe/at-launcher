"""Whether AT Launcher may go online, and whether it can.

Every web session the app uses gets a `GuardAdapter`:
- with offline mode on (a setting), it refuses each request at once with `OfflineError`, a `ConnectionError`, so
  the code that already copes with a dropped connection (saved lists, "no se pudo conectar" messages) handles it;
- otherwise it notes whether requests reach the internet: a connection failure makes the app "sin conexión"
  until a request succeeds again or `NetworkState.check()` gets through.

Requests to this computer (127.0.0.1, localhost) are never blocked or counted.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter

CHECK_URLS = ("https://thunderstore.io/api/v1/package/?limit=1", "https://github.com/")
CHECK_TIMEOUT_S = 4
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}

OFFLINE_MESSAGE = "Modo sin conexión activado: AT Launcher no se conecta a internet. Desactívalo en Ajustes para descargar mods."
NO_INTERNET_MESSAGE = "Sin conexión a internet. Puedes jugar y gestionar tus mods instalados; para descargar mods hace falta conexión."


class OfflineError(requests.ConnectionError):
    """Offline mode is on: this request was not sent."""

    def __init__(self, url: str = "") -> None:
        super().__init__(OFFLINE_MESSAGE)
        self.url = url


def is_local_url(url: str) -> bool:
    try:
        return (urlsplit(url).hostname or "").lower() in _LOCAL_HOSTS
    except ValueError:
        return False


def is_connection_problem(exc: BaseException) -> bool:
    """True for "couldn't reach the server" (no internet, DNS, proxy, offline mode), not for slow or HTTP errors."""
    return isinstance(exc, requests.ConnectionError) and not isinstance(exc, requests.ReadTimeout)


def friendly_error(exc: BaseException) -> str:
    """The message to show for a failed download or lookup."""
    if isinstance(exc, OfflineError):
        return OFFLINE_MESSAGE
    if is_connection_problem(exc):
        return NO_INTERNET_MESSAGE
    return str(exc)


class NetworkState:
    def __init__(self, offline_mode_fn: Callable[[], bool] = lambda: False) -> None:
        self._offline_mode_fn = offline_mode_fn
        self._lock = threading.Lock()
        self._reachable: Optional[bool] = None  # None: nothing tried yet
        self._changed_at = 0.0

    @property
    def offline_mode(self) -> bool:
        try:
            return bool(self._offline_mode_fn())
        except Exception:  # noqa: BLE001 - settings being rewritten: assume online
            return False

    @property
    def online(self) -> bool:
        """False when offline mode is on or the last web request couldn't connect."""
        return not self.offline_mode and self._reachable is not False

    def note(self, reachable: bool) -> None:
        with self._lock:
            if self._reachable != reachable:
                self._reachable = reachable
                self._changed_at = time.time()

    def check(self, session: Optional[requests.Session] = None) -> bool:
        """Try to reach the internet now (for "Reintentar"). Never sends anything in offline mode."""
        if self.offline_mode:
            return False
        sess = session or requests.Session()
        for url in CHECK_URLS:
            try:
                resp = sess.get(url, timeout=CHECK_TIMEOUT_S, stream=True)
                resp.close()
                self.note(True)
                return True
            except requests.RequestException:
                continue
        self.note(False)
        return False

    def to_api(self) -> dict[str, Any]:
        return {"offline_mode": self.offline_mode, "online": self.online, "since": self._changed_at or None}


class GuardAdapter(HTTPAdapter):
    def __init__(self, state: NetworkState, **kwargs: Any) -> None:
        self.state = state
        super().__init__(**kwargs)

    def send(self, request: requests.PreparedRequest, **kwargs: Any) -> requests.Response:  # type: ignore[override]
        local = is_local_url(request.url or "")
        if not local and self.state.offline_mode:
            # Only the host: a URL can carry a key (Nexus download links)
            raise OfflineError(f"Modo sin conexión: no se contacta {urlsplit(request.url or '').hostname or ''}")
        try:
            resp = super().send(request, **kwargs)
        except requests.RequestException as exc:
            if not local and is_connection_problem(exc):
                self.state.note(False)
            raise
        if not local:
            self.state.note(True)
        return resp


def guard_session(session: requests.Session, state: NetworkState) -> requests.Session:
    """Route every request of `session` through the guard (keeps the session's other settings)."""
    adapter = GuardAdapter(state)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session
