"""Offline mode and "no internet": nothing goes out in offline mode, a dropped connection is noticed and
recovered from, saved lists are still shown, and failures say "no internet" instead of a raw error."""
from __future__ import annotations

import io
import json
import os
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional
from unittest import mock

import requests

from atlauncher_shared.network import (
    NO_INTERNET_MESSAGE,
    OFFLINE_MESSAGE,
    NetworkState,
    OfflineError,
    friendly_error,
    guard_session,
    is_connection_problem,
)
from atlauncher_shared.service import handle_online_install, prepare_modded_launch


def _ok_response(request: requests.PreparedRequest) -> requests.Response:
    resp = requests.Response()
    resp.status_code = 200
    resp._content = b"[]"
    resp.raw = io.BytesIO(b"[]")
    resp.url = request.url or ""
    resp.request = request
    return resp


class _Transport:
    """Stands in for the real network under the guard (HTTPAdapter.send): records each request."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.sent: list[str] = []

    def __call__(self, request: requests.PreparedRequest, **_: Any) -> requests.Response:  # Patched in unbound
        self.sent.append(request.url or "")
        if self.fail:
            raise requests.ConnectionError("Failed to establish a new connection")
        return _ok_response(request)


def _guarded(offline: bool) -> tuple[requests.Session, NetworkState, dict]:
    flags = {"offline": offline}
    state = NetworkState(lambda: flags["offline"])
    return guard_session(requests.Session(), state), state, flags


class GuardTests(unittest.TestCase):
    def test_offline_mode_sends_nothing(self) -> None:
        session, state, _ = _guarded(offline=True)
        transport = _Transport()
        with mock.patch("requests.adapters.HTTPAdapter.send", transport):
            with self.assertRaises(OfflineError) as cm:
                session.get("https://thunderstore.io/c/valheim/api/v1/package/?key=secret")
            self.assertNotIn("secret", str(cm.exception))
            self.assertIsInstance(cm.exception, requests.ConnectionError)  # Existing "no connection" code copes
            self.assertFalse(state.check())  # "Reintentar" doesn't go out either
            # This computer's own server is never blocked
            session.get("http://127.0.0.1:8765/api/state")
        self.assertEqual(transport.sent, ["http://127.0.0.1:8765/api/state"])
        self.assertFalse(state.online)
        self.assertEqual(state.to_api()["offline_mode"], True)
        self.assertEqual(friendly_error(cm.exception), OFFLINE_MESSAGE)

    def test_a_dropped_connection_is_noticed_and_a_success_restores_it(self) -> None:
        session, state, _ = _guarded(offline=False)
        self.assertTrue(state.online)  # Nothing tried yet: assume online
        with mock.patch("requests.adapters.HTTPAdapter.send", _Transport(fail=True)):
            with self.assertRaises(requests.ConnectionError) as cm:
                session.get("https://thunderstore.io/api/v1/package/")
        self.assertFalse(state.online)
        self.assertTrue(is_connection_problem(cm.exception))
        self.assertEqual(friendly_error(cm.exception), NO_INTERNET_MESSAGE)
        self.assertIsNotNone(state.to_api()["since"])
        # A local request says nothing about the internet
        with mock.patch("requests.adapters.HTTPAdapter.send", _Transport()):
            session.get("http://localhost:9/x")
            self.assertFalse(state.online)
            session.get("https://thunderstore.io/api/v1/package/")
        self.assertTrue(state.online)

    def test_slow_answers_and_http_errors_are_not_no_internet(self) -> None:
        self.assertFalse(is_connection_problem(requests.ReadTimeout("slow")))
        self.assertFalse(is_connection_problem(requests.HTTPError("500")))
        self.assertTrue(is_connection_problem(requests.ConnectTimeout("no route")))
        self.assertEqual(friendly_error(ValueError("other")), "other")

    def test_check_tries_the_next_address_and_reports(self) -> None:
        state = NetworkState()
        sess = requests.Session()
        transport = _Transport(fail=True)
        with mock.patch("requests.adapters.HTTPAdapter.send", transport):
            self.assertFalse(state.check(sess))
        self.assertEqual(len(transport.sent), 2)  # Both addresses tried
        self.assertFalse(state.online)
        with mock.patch("requests.adapters.HTTPAdapter.send", _Transport()):
            self.assertTrue(state.check(sess))
        self.assertTrue(state.online)

    def test_turning_offline_mode_off_needs_no_restart(self) -> None:
        session, state, flags = _guarded(offline=True)
        with mock.patch("requests.adapters.HTTPAdapter.send", _Transport()):
            with self.assertRaises(OfflineError):
                session.get("https://github.com/")
            flags["offline"] = False
            self.assertEqual(session.get("https://github.com/").status_code, 200)
        self.assertTrue(state.online)


class _FailingService:
    def __init__(self, exc: Exception) -> None:
        self.exc = exc

    def install(self, *_: Any) -> Any:
        raise self.exc

    def ensure_runtime(self, *_: Any) -> Any:
        raise self.exc


class _Game:
    mod_loader = "melonloader"


class MessageTests(unittest.TestCase):
    def test_installs_say_no_internet(self) -> None:
        body = {"source": "hk_modlinks", "full_name": "Mod"}
        status, data = handle_online_install(_FailingService(OfflineError("x")), _Game(), body)  # type: ignore[arg-type]
        self.assertEqual((status, data["error"], data["offline"]), (503, OFFLINE_MESSAGE, True))
        status, data = handle_online_install(  # type: ignore[arg-type]
            _FailingService(requests.ConnectionError("Max retries exceeded with url: https://x/?key=secret")), _Game(), body)
        self.assertEqual((status, data["error"]), (503, NO_INTERNET_MESSAGE))
        self.assertNotIn("secret", json.dumps(data))  # The raw error (with its URL) isn't passed on

    def test_a_modded_launch_without_its_loader_explains(self) -> None:
        msg = prepare_modded_launch(_FailingService(OfflineError("x")), _Game())  # type: ignore[arg-type]
        self.assertIn("MelonLoader", msg or "")
        self.assertIn("internet", msg or "")
        self.assertIn("Iniciar Vanilla", msg or "")

    def test_nexus_in_offline_mode(self) -> None:
        from atlauncher_shared.sources.nexus import NexusApiError, NexusSource

        state = NetworkState(lambda: True)
        transport = _Transport()
        with tempfile.TemporaryDirectory() as d:
            source = NexusSource(guard_session(requests.Session(), state), Path(d) / "cache", Path(d) / "dl",
                                 key_fn=lambda: "test-key-0123")
            with mock.patch("requests.adapters.HTTPAdapter.send", transport), self.assertRaises(NexusApiError) as cm:
                source.validate("test-key-0123")
        self.assertEqual(str(cm.exception), OFFLINE_MESSAGE)
        self.assertEqual(transport.sent, [])


def _package(name: str) -> dict:
    return {"name": name, "full_name": f"Team-{name}", "owner": "Team", "categories": ["Mods"],
            "versions": [{"name": name, "full_name": f"Team-{name}-1.0.0", "version_number": "1.0.0",
                          "download_url": f"https://thunderstore.io/package/download/Team/{name}/1.0.0/"}]}


class ServerTests(unittest.TestCase):
    """The Linux app: settings switch, network state, saved lists and the "no internet" answer."""

    def test_offline_routes(self) -> None:
        from atlauncher_app.server import BackendContext, start_api_server

        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "cfg" / "atlauncher" / "settings.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text(json.dumps({"data_dir": str(Path(d) / "data"), "migrated_tuxmodman": True}), encoding="utf-8")
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(Path(d) / "cfg")}), \
                    mock.patch("atlauncher_shared.nexus_auth.NexusKeyStore.__init__.__defaults__", (None, 3.0)):
                ctx = BackendContext()
            game = ctx.get_game("valheim")
            self.assertTrue(game and game.effective_ts_slug)
            transport = _Transport()  # The internet is up at first
            srv, url = start_api_server(ctx, port=0)
            patcher = mock.patch("requests.adapters.HTTPAdapter.send", transport)
            patcher.start()
            try:
                def call(path: str, body: Optional[dict] = None) -> tuple[int, Any]:
                    req = urllib.request.Request(url + path, data=json.dumps(body).encode() if body is not None else None,
                                                 headers={"Content-Type": "application/json", "X-AT-Token": ctx.api_token})
                    try:
                        with urllib.request.urlopen(req, timeout=60) as r:
                            return r.status, json.loads(r.read())
                    except urllib.error.HTTPError as e:
                        with e:
                            return e.code, json.loads(e.read())

                state = call("/api/state")[1]
                self.assertEqual(state["settings"]["offline_mode"], False)
                self.assertEqual((state["network"]["offline_mode"], state["network"]["online"]), (False, True))

                # Offline mode: saved in settings, and nothing goes out
                code, res = call("/api/settings/update", {"offline_mode": True})
                self.assertEqual(code, 200, res)
                self.assertTrue(res["state"]["settings"]["offline_mode"])
                self.assertTrue(json.loads(cfg.read_text(encoding="utf-8"))["offline_mode"])
                transport.sent.clear()
                self.assertEqual(call("/api/network/check", {})[1]["network"]["online"], False)

                # No saved list: a clear "offline" answer, not a crash or a raw error
                code, res = call("/api/thunderstore/packages?game=valheim")
                self.assertEqual((code, res["offline"], res["error"]), (503, True, OFFLINE_MESSAGE))

                # An old saved list is still shown, with its date
                cache = ctx.storage.packages_cache_dir / f"{game.effective_ts_slug}.json"
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps([_package("Alpha"), _package("Beta")]), encoding="utf-8")
                old = time.time() - 30 * 86400
                os.utime(cache, (old, old))
                code, res = call("/api/thunderstore/packages?game=valheim&refresh=1")
                self.assertEqual(code, 200)
                self.assertEqual([p["name"] for p in res["packages"]], ["Alpha", "Beta"])
                self.assertAlmostEqual(res["saved_at"], old, delta=2)
                self.assertTrue(res["network"]["offline_mode"])
                self.assertEqual(transport.sent, [])  # Offline mode: not one request left the app

                # Offline mode off, internet down: noticed on the first failure, the saved list still shown
                transport.fail = True
                self.assertEqual(call("/api/settings/update", {"offline_mode": False})[0], 200)
                code, res = call("/api/thunderstore/packages?game=valheim&refresh=1")
                self.assertEqual(code, 200)
                self.assertIsNotNone(res["saved_at"])
                self.assertEqual(res["network"], {**res["network"], "offline_mode": False, "online": False})
                self.assertTrue(transport.sent)
                # Pages and searches use the kept list: no new download try (a slow network would stall each one)
                tries = len(transport.sent)
                with mock.patch("atlauncher_app.core.thunderstore.ThunderstoreClient._read_saved_list") as reread:
                    code, res = call("/api/thunderstore/packages?game=valheim&page=1&search=beta")
                    reread.assert_not_called()
                self.assertEqual((code, [p["name"] for p in res["packages"]]), (200, ["Beta"]))
                self.assertIsNotNone(res["saved_at"])
                self.assertEqual(len(transport.sent), tries)
                # A minute later the download is tried again
                ctx.ts_client._saved_retry_at[game.effective_ts_slug] = 0
                call("/api/thunderstore/packages?game=valheim")
                self.assertEqual(len(transport.sent), tries + 1)
                # The internet is back: "Reintentar" sees it, and the list is fresh again
                transport.fail = False
                self.assertTrue(call("/api/network/check", {})[1]["network"]["online"])
            finally:
                patcher.stop()
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
