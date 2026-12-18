"""Where the user's Nexus Mods API key lives.

The OS keyring is used when the ``keyring`` package is installed and answers in time (on a headless
Linux session it can hang waiting for D-Bus, so every call has a timeout). Otherwise the key goes in
``<config dir>/nexus.json``, readable only by the user (0600). The key is never logged, never put in a
URL and never sent to the web UI; only the account's public details (name, Premium) are.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Callable, Optional

KEYRING_SERVICE = "AT Launcher"
KEYRING_USER = "nexus-api-key"
ACCOUNT_FILE = "nexus.json"

_UNSET = object()


def _call_with_timeout(fn: Callable[[], Any], timeout: float) -> Any:
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - reported to the caller below
            box["error"] = exc

    t = threading.Thread(target=run, name="nexus-keyring", daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise TimeoutError("El llavero del sistema no respondió")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _write_private(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        if os.name == "posix":
            os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


class NexusKeyStore:
    """Stores the API key (keyring or private file) plus the account's public details."""

    def __init__(self, config_dir: Path, keyring_backend: Any = _UNSET, timeout: float = 3.0) -> None:
        self.path = Path(config_dir) / ACCOUNT_FILE
        self.timeout = timeout
        self._lock = threading.RLock()
        self._key_cache: Optional[str] = None
        self._loaded = False
        if keyring_backend is _UNSET:
            try:
                import keyring  # type: ignore[import-not-found]

                keyring_backend = keyring
            except Exception:
                keyring_backend = None
        self._keyring = keyring_backend

    # ---- file helpers ----
    def _read_file(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _keyring_call(self, name: str, *args: Any) -> Any:
        kr = self._keyring
        if kr is None:
            raise RuntimeError("sin llavero")
        try:
            return _call_with_timeout(lambda: getattr(kr, name)(KEYRING_SERVICE, KEYRING_USER, *args), self.timeout)
        except TimeoutError:
            self._keyring = None  # Don't wait on it again in this session
            raise

    @property
    def backend(self) -> str:
        return "keyring" if self._keyring is not None else "file"

    # ---- public API ----
    def get_key(self) -> Optional[str]:
        with self._lock:
            if self._loaded:
                return self._key_cache
            key: Optional[str] = None
            if self._keyring is not None:
                try:
                    key = self._keyring_call("get_password") or None
                except Exception:
                    key = None
            if not key:
                key = str(self._read_file().get("api_key") or "") or None
            self._key_cache, self._loaded = key, True
            return key

    def account(self) -> dict[str, Any]:
        acc = self._read_file().get("account")
        return dict(acc) if isinstance(acc, dict) else {}

    def save(self, api_key: str, account: dict[str, Any]) -> str:
        """Store the key and the account's public details. Returns where the key went ("keyring"/"file")."""
        with self._lock:
            data: dict[str, Any] = {"account": dict(account)}
            stored = "file"
            if self._keyring is not None:
                try:
                    self._keyring_call("set_password", api_key)
                    stored = "keyring"
                except Exception:
                    stored = "file"
            if stored == "file":
                data["api_key"] = api_key
            _write_private(self.path, data)
            self._key_cache, self._loaded = api_key, True
            return stored

    def clear(self) -> None:
        with self._lock:
            if self._keyring is not None:
                try:
                    self._keyring_call("delete_password")
                except Exception:
                    pass
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
            self._key_cache, self._loaded = None, True
