"""Nexus Mods: nxm:// links, the API key store, the v1 API client, installs from nxm links and from the list,
updates, the single-instance handoff and the HTTP routes.

Everything runs against a fake Nexus API and fake CDN: no network, no real API key, no real keyring.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from unittest import mock

import requests

import atlauncher_shared.sources.melonloader as ml_source
from atlauncher_shared.instance import instance_path, send_to_running, write_instance
from atlauncher_shared.nexus_api import EventLog, NexusController
from atlauncher_shared.nexus_auth import NexusKeyStore
from atlauncher_shared.nxm import NxmError, find_game_for_domain, parse_nxm
from atlauncher_shared.service import OnlineModsService, OnlineSourceError, handle_online_get, handle_online_install
from atlauncher_shared.sources.base import SourceUserError, archive_kind
from atlauncher_shared.sources.melonloader import MelonLoaderSource
from atlauncher_shared.sources.nexus import (
    NEXUS_API,
    NexusApiError,
    NexusAuthRequired,
    NexusPremiumRequired,
    NexusSource,
    update_target,
)

GOOD_KEY = "good-key-0123456789"
NXM_KEY = "nxmKey_abc123"
NXM_EXPIRES = "1999999999"
CDN = "https://cdn.example.invalid/"
DOMAIN = "slimerancher2"


def _zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _7z(entries: dict[str, bytes]) -> Optional[bytes]:
    try:
        import py7zr  # type: ignore[import-not-found]
    except ImportError:
        return None
    buf = io.BytesIO()
    with py7zr.SevenZipFile(buf, "w") as z:
        for name, data in entries.items():
            z.writestr(data, name)
    return buf.getvalue()


ML_ZIP = _zip({"version.dll": b"MZ proxy", "MelonLoader/net6/MelonLoader.dll": b"ml"})
ML_ASSETS = {"x64": ("MelonLoader.x64.zip", len(ML_ZIP), hashlib.sha256(ML_ZIP).hexdigest())}

BLOBS = {
    "1001": _zip({"Mods/CoolFast.dll": b"cool fast 1.2", "README.txt": b"docs"}),
    "1002": _zip({"ExtraColors.dll": b"colors"}),
    "1004": _zip({"Mods/CoolFast.dll": b"cool fast 1.3"}),
    "1005": _zip({"Mods/CoolFastLite.dll": b"cool fast lite"}),
    "1006": _zip({"Mods/CoolFast.dll": b"cool fast 1.4"}),
    "5001": _zip({"Mods/Glow.dll": b"glow 1"}),
    "5002": _zip({"Mods/Glow.dll": b"glow 2"}),
    "1003": _7z({"CoolFast-1.2/Mods/CoolFast.dll": b"cool fast 7z"}),
    "1008": b"7z\xbc\xaf\x27\x1c" + b"\x00" * 40,  # A broken .7z
    "2001": b"7z\xbc\xaf\x27\x1c" + b"\x00" * 40,  # Named .zip on Nexus, really a (broken) 7z
    "3001": _zip({"plugins/Speed.dll": b"speed"}),
}

NOW = int(time.time())


def _mod(mod_id: int, name: str, **extra: Any) -> dict[str, Any]:
    base = {
        "mod_id": mod_id, "name": name, "summary": "", "version": "1.0", "author": "Ana", "uploaded_by": "ana",
        "picture_url": f"https://staticdelivery.example.invalid/{mod_id}.png", "mod_downloads": 10,
        "endorsement_count": 1, "updated_timestamp": NOW - 86400, "contains_adult_content": False,
        "status": "published", "available": True, "category_id": 3, "domain_name": DOMAIN,
    }
    base.update(extra)
    return base


_FILE_CATEGORY_IDS = {"MAIN": 1, "UPDATE": 2, "OPTIONAL": 3, "OLD_VERSION": 4, "MISCELLANEOUS": 5, "ARCHIVED": 7}


def _file(file_id: int, name: str, version: str, category: str, file_name: str, primary: bool = False, ts: int = 0) -> dict:
    """One row of files.json, shaped like IFileInfo in Nexus's own client (node-nexus-api, src/types.ts)."""
    return {
        "file_id": file_id, "category_id": _FILE_CATEGORY_IDS.get(category, 5), "category_name": category,
        "name": name, "description": f"{name} file", "version": version, "mod_version": version,
        "size": 1, "size_kb": 1, "file_name": file_name, "is_primary": primary,
        "uploaded_timestamp": ts or NOW - 86400, "uploaded_time": "", "changelog_html": "",
        "content_preview_link": "", "external_virus_scan_url": "",
    }


def _replaced(old: int, new: int, ts: int = 0) -> dict:
    """One row of files.json's file_updates (IFileUpdate): Nexus's record that `new` replaces `old`."""
    return {"old_file_id": old, "new_file_id": new, "old_file_name": "", "new_file_name": "",
            "uploaded_timestamp": ts or NOW, "uploaded_time": ""}


class _Resp:
    def __init__(self, data: Any, status: int = 200, headers: Optional[dict] = None) -> None:
        self.content = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.status_code = status
        self.headers = headers or {}

    def __enter__(self) -> "_Resp":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def json(self) -> Any:
        return json.loads(self.content)

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} for url")

    def iter_content(self, chunk_size: int = 1024):
        for i in range(0, len(self.content), chunk_size):
            yield self.content[i : i + chunk_size]


class _FakeNexus:
    """The parts of api.nexusmods.com v1 the app uses, a CDN, and MelonLoader's GitHub release."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.premium = False
        self.offline = False
        self.daily_remaining = 19999
        self.hourly_remaining = 499
        self.mods = {
            101: _mod(101, "Cool &amp; Fast", summary="Makes slimes <b>fast</b>.<br />[b]Really[/b]", version="1.2.0"),
            102: _mod(102, "Packed Seven"),
            103: _mod(103, "Hidden", status="hidden"),
            104: _mod(104, "Spicy", contains_adult_content=True),
        }
        self.files = {
            101: [
                _file(1001, "Cool Fast", "1.2.0", "MAIN", "CoolFast-101-1-2-0.zip", primary=True),
                _file(1000, "Cool Fast", "1.1.0", "OLD_VERSION", "CoolFast-101-1-1-0.zip"),
                _file(1002, "Extra Colors", "1.0", "OPTIONAL", "ExtraColors-101-1-0.zip"),
                _file(1003, "Cool Fast (7z)", "1.2.0", "MISCELLANEOUS", "CoolFast.7z"),
            ],
            102: [_file(2001, "Packed", "1.0", "MAIN", "Packed-102.zip", primary=True)],
            104: [],
        }
        self.file_updates: dict[int, list[dict[str, Any]]] = {}
        self.updated: list[dict[str, Any]] = []

    def _rate_headers(self) -> dict[str, str]:
        return {"X-RL-Daily-Remaining": str(self.daily_remaining), "X-RL-Hourly-Remaining": str(self.hourly_remaining),
                "X-RL-Hourly-Reset": "2026-12-18T13:00:00+00:00"}

    def get(self, url: str, params: Optional[dict] = None, headers: Optional[dict] = None, **_: Any) -> _Resp:
        headers = dict(headers or {})
        self.calls.append({"url": url, "params": dict(params or {}), "headers": headers})
        if self.offline:
            raise requests.ConnectionError(f"Max retries exceeded with url: {url}?{params}")
        if url.startswith(CDN):
            return _Resp(BLOBS[url[len(CDN):].split("?")[0]])
        if url.startswith("https://github.com/LavaGang/"):
            return _Resp(ML_ZIP)
        if not url.startswith(NEXUS_API):
            return _Resp(b"", 404)
        if headers.get("apikey") != GOOD_KEY:
            return _Resp({"message": "Please provide a valid API Key"}, 401)
        path = url[len(NEXUS_API):]
        rh = self._rate_headers()
        if path == "/v1/users/validate.json":
            return _Resp({"user_id": 7, "key": GOOD_KEY, "name": "Tester", "email": "t@example.invalid",
                          "is_premium?": self.premium, "is_premium": self.premium, "is_supporter": False,
                          "profile_url": "https://example.invalid/u/7"}, headers=rh)
        if path == f"/v1/games/{DOMAIN}.json":
            return _Resp({"categories": [{"category_id": 3, "name": "Gameplay"}]}, headers=rh)
        for kind in ("trending", "latest_updated", "latest_added"):
            if path == f"/v1/games/{DOMAIN}/mods/{kind}.json":
                return _Resp([self.mods[101], self.mods[103], self.mods[104]] if kind == "trending" else [self.mods[101]], headers=rh)
        if path == f"/v1/games/{DOMAIN}/mods/updated.json":
            return _Resp(self.updated, headers=rh)
        parts = path.strip("/").split("/")
        if len(parts) >= 5 and parts[:3] == ["v1", "games", DOMAIN] and parts[3] == "mods":
            mod_id = int(parts[4].split(".")[0])
            if mod_id not in self.mods:
                return _Resp({"message": "No Mod Found"}, 404)
            if len(parts) == 5:
                return _Resp(self.mods[mod_id], headers=rh)
            if parts[5:] == ["files.json"]:
                return _Resp({"files": self.files.get(mod_id, []), "file_updates": self.file_updates.get(mod_id, [])}, headers=rh)
            if len(parts) == 8 and parts[5] == "files" and parts[7] == "download_link.json":
                file_id = parts[6]
                p = params or {}
                if p.get("key"):
                    if str(p.get("expires")) == "1":
                        return _Resp({"message": "expired"}, 410)
                    if p.get("key") != NXM_KEY or str(p.get("expires")) != NXM_EXPIRES:
                        return _Resp({"message": "bad key"}, 400)
                elif not self.premium:
                    return _Resp({"message": "premium only"}, 403)
                return _Resp([{"name": "Nexus CDN", "short_name": "Nexus CDN", "URI": f"{CDN}{file_id}?md5=SECRETCDN&expires=9"}], headers=rh)
        return _Resp({"message": "unknown"}, 404)

    def api_calls(self) -> list[dict[str, Any]]:
        return [c for c in self.calls if c["url"].startswith(NEXUS_API)]


class _Game:
    def __init__(self, slug: str = "sr2", mod_loader: str = "melonloader", nexus_domain: str = DOMAIN) -> None:
        self.slug = slug
        self.name = "Slime Rancher 2 (test)"
        self.mod_loader = mod_loader
        self.nexus_domain = nexus_domain
        self.online_sources = ["nexus"]
        self.is_windows_game = True
        self.exe_names: list[str] = []


def _nxm(mod_id: int, file_id: int, key: str = NXM_KEY, expires: str = NXM_EXPIRES, domain: str = "SlimeRancher2") -> str:
    return f"nxm://{domain}/mods/{mod_id}/files/{file_id}?key={key}&expires={expires}&user_id=7"


class NxmLinkTests(unittest.TestCase):
    def test_parses_file_links_and_keeps_the_key_out_of_repr(self) -> None:
        link = parse_nxm(_nxm(101, 1001))
        self.assertEqual((link.domain, link.mod_id, link.file_id, link.user_id), ("SlimeRancher2", 101, 1001, 7))
        self.assertEqual((link.key, link.expires), (NXM_KEY, int(NXM_EXPIRES)))
        self.assertNotIn(NXM_KEY, repr(link))
        self.assertFalse(parse_nxm("nxm://skyrim/mods/1/files/2").has_download_key)  # Premium accounts get no key

    def test_rejects_other_links_with_a_clear_message(self) -> None:
        cases = {
            "nxm://skyrimspecialedition/collections/abcdef/revisions/3": "colecciones",
            "nxm://premium": "membresía",
            "nxm://oauth/callback?code=1&state=2": "inicio de sesión",
            "nxm://skyrim/mods/12": "archivo de mod",
            "nxm://skyrim/mods/x/files/2": "archivo de mod",
            "nxm://skyrim/mods/1/files/2?expires=soon&key=a": "expires",
            "nxm://bad domain/mods/1/files/2": "juego válido",
            "https://www.nexusmods.com/skyrim/mods/1": "No es un enlace nxm",
            "nxm://skyrim/mods/1/files/2?key=a%09b&expires=1": "clave",  # Control character
            "nxm://skyrim/mods/1/files/2?key=a%20b&expires=1": "clave",
            f"nxm://skyrim/mods/1/files/2?key={'k' * 513}&expires=1": "clave",
        }
        for uri, words in cases.items():
            with self.subTest(uri=uri), self.assertRaises(NxmError) as cm:
                parse_nxm(uri)
            self.assertIn(words, str(cm.exception))

    def test_the_download_key_goes_back_exactly_as_it_came(self) -> None:
        # Nexus's key format isn't documented: anything printable passes, and "+" isn't turned into a space
        self.assertEqual(parse_nxm("nxm://skyrim/mods/1/files/2?key=Ab+c/d=_-.~&expires=5").key, "Ab+c/d=_-.~")
        self.assertEqual(parse_nxm("nxm://skyrim/mods/1/files/2?key=a%2Bb&expires=5").key, "a+b")

    def test_link_domain_matches_the_game_ignoring_case(self) -> None:
        games = [_Game("hk", nexus_domain="hollowknight"), _Game("sr2"), _Game("none", nexus_domain="")]
        self.assertEqual(find_game_for_domain(games, "SlimeRancher2").slug, "sr2")
        self.assertEqual(find_game_for_domain(games, "HollowKnight").slug, "hk")
        self.assertIsNone(find_game_for_domain(games, "skyrim"))
        self.assertIsNone(find_game_for_domain(games, ""))


class KeyStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_file_backend_is_private_and_survives_a_restart(self) -> None:
        store = NexusKeyStore(self.dir, keyring_backend=None)
        self.assertIsNone(store.get_key())
        self.assertEqual(store.save(GOOD_KEY, {"name": "Tester", "is_premium": False}), "file")
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(store.path.stat().st_mode), 0o600)
        again = NexusKeyStore(self.dir, keyring_backend=None)
        self.assertEqual(again.get_key(), GOOD_KEY)
        self.assertEqual(again.account(), {"name": "Tester", "is_premium": False})
        again.clear()
        self.assertFalse(store.path.exists())
        self.assertIsNone(NexusKeyStore(self.dir, keyring_backend=None).get_key())

    def test_keyring_keeps_the_key_out_of_the_file(self) -> None:
        vault: dict[tuple[str, str], str] = {}

        class FakeKeyring:
            def get_password(self, service, user):
                return vault.get((service, user))

            def set_password(self, service, user, value):
                vault[(service, user)] = value

            def delete_password(self, service, user):
                vault.pop((service, user), None)

        store = NexusKeyStore(self.dir, keyring_backend=FakeKeyring())
        self.assertEqual(store.save(GOOD_KEY, {"name": "Tester"}), "keyring")
        self.assertNotIn(GOOD_KEY, store.path.read_text(encoding="utf-8"))
        self.assertEqual(NexusKeyStore(self.dir, keyring_backend=FakeKeyring()).get_key(), GOOD_KEY)
        store.clear()
        self.assertEqual(vault, {})

    def test_a_keyring_that_hangs_falls_back_to_the_file(self) -> None:
        class HangingKeyring:
            def get_password(self, *a):
                time.sleep(2)

            set_password = delete_password = get_password

        store = NexusKeyStore(self.dir, keyring_backend=HangingKeyring(), timeout=0.1)
        started = time.time()
        self.assertEqual(store.save(GOOD_KEY, {}), "file")
        self.assertLess(time.time() - started, 1.5)
        self.assertEqual(store.backend, "file")
        self.assertEqual(NexusKeyStore(self.dir, keyring_backend=None).get_key(), GOOD_KEY)


class NexusClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.web = _FakeNexus()
        self.key: Optional[str] = GOOD_KEY
        self.src = NexusSource(self.web, self.tmp / "cache", self.tmp / "dl", key_fn=lambda: self.key, app_version="9.9")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_validate_returns_only_public_account_details(self) -> None:
        acc = self.src.validate(GOOD_KEY)
        self.assertEqual(acc["name"], "Tester")
        self.assertFalse(acc["is_premium"])
        self.assertNotIn(GOOD_KEY, json.dumps(acc))
        self.assertNotIn("email", acc)
        with self.assertRaises(NexusAuthRequired):
            self.src.validate("wrong")

    def test_every_call_identifies_the_app_and_keeps_the_key_in_a_header(self) -> None:
        pkgs = self.src.list_packages(DOMAIN)
        self.assertEqual([p.id for p in pkgs], ["nexus-101", "nexus-104"])  # Hidden mod dropped, duplicates merged
        cool = pkgs[0]
        self.assertEqual(cool.name, "Cool & Fast")
        self.assertEqual(cool.description, "Makes slimes fast. Really")
        self.assertEqual(cool.categories, ["Gameplay"])
        self.assertEqual(cool.page_url, "https://www.nexusmods.com/slimerancher2/mods/101")
        self.assertTrue(pkgs[1].has_nsfw)
        for call in self.web.api_calls():
            h = call["headers"]
            self.assertEqual(h["apikey"], GOOD_KEY)
            self.assertEqual((h["Application-Name"], h["Application-Version"]), ("AT Launcher", "9.9"))
            self.assertTrue(h["User-Agent"].startswith("ATLauncher/9.9 ("))
            self.assertNotIn(GOOD_KEY, call["url"] + json.dumps(call["params"]))
        # Cached for a while: no new calls
        n = len(self.web.calls)
        self.src.list_packages(DOMAIN)
        self.assertEqual(len(self.web.calls), n)

    def test_files_become_versions_primary_first_without_old_versions(self) -> None:
        pkg = self.src.get_package("nexus-101", DOMAIN)
        self.assertEqual([v.ref for v in pkg.versions], ["slimerancher2/101/1001"])  # Only MAIN files are versions
        self.assertEqual(pkg.latest.file_name, "CoolFast-101-1-2-0.zip")
        self.assertEqual(self.src.lookup("https://www.nexusmods.com/slimerancher2/mods/101?tab=files", DOMAIN).id, "nexus-101")
        self.assertEqual(self.src.lookup("101", DOMAIN).id, "nexus-101")
        self.assertEqual(self.src.lookup("https://www.nexusmods.com/SlimeRancher2/mods/101", DOMAIN).id, "nexus-101")
        with self.assertRaises(NexusApiError) as cm:  # Another game's link: not this game's mod 101
            self.src.lookup("https://www.nexusmods.com/hollowknight/mods/101", DOMAIN)
        self.assertIn("otro juego", str(cm.exception))
        self.assertIsNone(self.src.lookup("fast slimes", DOMAIN))
        self.assertIsNone(self.src.get_package("nexus-999", DOMAIN))
        self.assertEqual([p.id for p in self.src.cached_packages(DOMAIN)], ["nexus-101"])  # From disk, offline

    def test_a_v_in_front_of_the_version_is_dropped(self) -> None:
        self.web.mods[102]["version"] = "v2.0"
        self.web.files[102][0]["version"] = "V2.0.1"
        pkg = self.src.get_package("nexus-102", DOMAIN)
        self.assertEqual(pkg.latest.version, "2.0.1")
        self.assertEqual(self.src.lookup("102", DOMAIN).latest.version, "2.0.1")

    def test_errors_are_clear_and_never_carry_urls_or_keys(self) -> None:
        self.key = None
        with self.assertRaises(NexusAuthRequired):
            self.src.list_packages(DOMAIN)
        self.key = GOOD_KEY
        self.web.offline = True
        with self.assertRaises(NexusApiError) as cm:
            self.src.download_file("slimerancher2/101/1001", "x.zip", key=NXM_KEY, expires=int(NXM_EXPIRES))
        self.assertNotIn(NXM_KEY, str(cm.exception))
        self.assertNotIn("http", str(cm.exception))
        self.web.offline = False
        with self.assertRaises(NexusPremiumRequired) as cm:
            self.src.download_file("slimerancher2/101/1001", "x.zip")
        self.assertIn("Mod Manager Download", str(cm.exception))
        with self.assertRaises(NexusApiError) as cm:
            self.src.download_file("slimerancher2/101/1001", "x.zip", key=NXM_KEY, expires=1)
        self.assertIn("caducó", str(cm.exception))

    def test_stops_before_the_rate_limit_instead_of_hammering(self) -> None:
        self.web.daily_remaining = 0
        self.web.hourly_remaining = 0
        self.src.validate(GOOD_KEY)  # This answer says nothing is left
        n = len(self.web.calls)
        with self.assertRaises(NexusApiError) as cm:
            self.src.get_package("nexus-102", DOMAIN)
        self.assertIn("límite", str(cm.exception))
        self.assertEqual(len(self.web.calls), n)
        self.assertEqual(self.src.rate_status(), {"daily_remaining": 0, "hourly_remaining": 0})

    def test_what_counts_as_a_newer_file(self) -> None:
        files = [_file(1, "A", "1.0", "OLD_VERSION", "a1.zip"), _file(2, "A", "1.1", "OLD_VERSION", "a2.zip"),
                 _file(3, "A", "1.2", "MAIN", "a3.zip"), _file(9, "Lite", "1.2", "MAIN", "lite.zip")]
        rec = {"files": files, "file_updates": [_replaced(1, 2), _replaced(2, 3)]}
        self.assertEqual(update_target(rec, 1, main_entry=False)["file_id"], 3)  # Follows the chain to the end
        self.assertIsNone(update_target(rec, 3, main_entry=True))  # Current
        self.assertIsNone(update_target(rec, 9, main_entry=True))  # Another main file is a variant, not an update
        # Removed files come with category_id 6 and no category_name (seen on the live API)
        removed = dict(_file(4, "A", "1.1b", "MAIN", "a4.zip"), category_name=None, category_id=6)
        self.assertEqual(update_target({"files": files[:3] + [removed], "file_updates": []}, 4, main_entry=True)["file_id"], 3)
        rec_loop = {"files": files, "file_updates": [_replaced(1, 2), _replaced(2, 1)]}
        self.assertIsNone(update_target(rec_loop, 1, main_entry=False))  # A loop in Nexus's list ends safely
        # No chain: an outdated main entry takes the single main file; never with two to choose from
        no_chain = {"files": files[:3], "file_updates": []}
        self.assertEqual(update_target(no_chain, 2, main_entry=True)["file_id"], 3)
        self.assertIsNone(update_target(no_chain, 2, main_entry=False))  # An optional file is never guessed
        self.assertIsNone(update_target({"files": files, "file_updates": []}, 2, main_entry=True))

    def test_archive_kind_reads_bytes_not_names(self) -> None:
        for name, data, kind in (("a.zip", BLOBS["1001"], "zip"), ("b.zip", BLOBS["2001"], "7z"),
                                 ("c.dll", b"MZ", "other"), ("d.rar", b"Rar!\x1a\x07\x01\x00", "rar")):
            (self.tmp / name).write_bytes(data)
            self.assertEqual(archive_kind(self.tmp / name), kind, name)


class NexusInstallTests(unittest.TestCase):
    def setUp(self) -> None:
        from atlauncher_app.core.installer import ModInstaller
        from atlauncher_app.core.storage import StorageManager
        from atlauncher_app.core.system_detect import detect_system
        from atlauncher_app.core.thunderstore import ThunderstoreClient

        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        cfg = self.tmp / "cfg" / "settings.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"data_dir": str(self.tmp / "data"), "migrated_tuxmodman": True}), encoding="utf-8")
        self.storage = StorageManager(detect_system(), config_path=cfg)
        self.storage.ensure_base_dirs()
        self.installer = ModInstaller(self.storage, ThunderstoreClient(self.storage))
        self._assets = mock.patch.dict(ml_source.RELEASE["assets"], ML_ASSETS)
        self._assets.start()
        self.web = _FakeNexus()
        self.store = NexusKeyStore(self.tmp / "cfg", keyring_backend=None)
        self.store.save(GOOD_KEY, {"name": "Tester", "is_premium": False})
        self.nexus = NexusSource(self.web, self.tmp / "cache" / "nexus", self.tmp / "dl",
                                 key_fn=self.store.get_key, account_fn=self.store.account, app_version="9.9")
        self.service = OnlineModsService(
            self.storage, self.installer,
            {"melonloader": MelonLoaderSource(self.web, self.tmp / "cache" / "ml", self.tmp / "dl"), "nexus": self.nexus},
        )
        self.game = _Game()
        self.storage.create_profile(self.game.slug, "Default")
        self.pdir = self.storage.profile_dir(self.game.slug, "Default")
        self.events = EventLog()
        self.ctrl = NexusController(self.store, self.nexus, self.service, lambda: [self.game], self.events)

    def tearDown(self) -> None:
        self._assets.stop()
        self._tmp.cleanup()

    def _mods(self) -> dict[str, Any]:
        return {m.full_name: m for m in self.storage.load_installed_mods(self.game.slug, "Default")}

    def test_free_account_installs_from_the_website_link(self) -> None:
        res = self.service.install_from_nxm(self.game, parse_nxm(_nxm(101, 1001)))
        self.assertEqual(res["installed"], ["LavaGang-MelonLoader", "nexus-101"])  # Runtime first
        mod = self._mods()["nexus-101"]
        self.assertEqual((mod.name, mod.version, mod.effective_source, mod.source_ref),
                         ("Cool & Fast", "1.2.0", "nexus", "slimerancher2/101/1001"))
        self.assertEqual(mod.installed_files, ["melonloader/Mods/CoolFast.dll"])
        self.assertEqual((self.pdir / "melonloader" / "Mods" / "CoolFast.dll").read_bytes(), b"cool fast 1.2")
        dl = [c for c in self.web.calls if c["url"].endswith("download_link.json")][0]
        self.assertEqual(dl["params"], {"key": NXM_KEY, "expires": int(NXM_EXPIRES)})

        # An optional file is its own entry and doesn't replace the main file
        self.service.install_from_nxm(self.game, parse_nxm(_nxm(101, 1002)))
        mods = self._mods()
        self.assertEqual(mods["nexus-101-1002"].name, "Cool & Fast · Extra Colors")
        self.assertTrue((self.pdir / "melonloader" / "Mods" / "ExtraColors.dll").is_file())
        self.assertIn("nexus-101", mods)

    @unittest.skipIf(BLOBS["1003"] is None, "py7zr is not installed")
    def test_7z_files_install_and_broken_archives_are_refused(self) -> None:
        self.service.install_from_nxm(self.game, parse_nxm(_nxm(101, 1003)))
        self.assertEqual((self.pdir / "melonloader" / "Mods" / "CoolFast.dll").read_bytes(), b"cool fast 7z")
        work = self.service.storage.cache_dir / "archives"
        self.assertEqual(list(work.glob("*")) if work.exists() else [], [])  # The temporary .zip is gone
        with self.assertRaises(SourceUserError) as cm:
            self.service.install_from_nxm(self.game, parse_nxm(_nxm(102, 2001)))  # Named .zip, really a broken 7z
        self.assertIn("No se pudo abrir", str(cm.exception))
        self.assertNotIn("nexus-102", self._mods())

    def test_premium_installs_from_the_list_and_free_gets_sent_to_the_website(self) -> None:
        status, payload = handle_online_install(self.service, self.game, {"source": "nexus", "full_name": "nexus-101"})
        self.assertEqual(status, 400)
        self.assertIn("Mod Manager Download", payload["error"])
        listing = self.service.list(self.game, "nexus")
        self.assertTrue(listing["download_via_site"])
        self.assertEqual(listing["browse_url"], "https://www.nexusmods.com/slimerancher2/mods")

        self.assertIn("LavaGang-MelonLoader", self._mods())  # The runtime went in before the refused download

        self._premium(True)
        self.assertEqual(self.service.install(self.game, "nexus", "nexus-101"), ["nexus-101"])
        self.assertFalse(self.service.list(self.game, "nexus")["download_via_site"])
        dl = [c for c in self.web.calls if c["url"].endswith("download_link.json")][-1]
        self.assertEqual(dl["params"], {})

    def test_search_box_takes_a_mod_link(self) -> None:
        res = self.service.list(self.game, "nexus", search="https://www.nexusmods.com/slimerancher2/mods/102")
        self.assertEqual([p["full_name"] for p in res["packages"]], ["nexus-102"])
        status, res = handle_online_get(self.service, self.game, "/api/mods/online",
                                        {"source": "nexus", "search": "https://www.nexusmods.com/hollowknight/mods/102"})
        self.assertEqual(status, 400)
        self.assertIn("otro juego", res["error"])

    def _premium(self, on: bool) -> None:
        self.web.premium = on
        self.store.save(GOOD_KEY, {"name": "Tester", "is_premium": on})

    def _nexus_changed(self, *mod_ids: int) -> dict[str, Any]:
        """Nexus reports new files for these mods; the list (with refresh) re-reads them. Returns the list."""
        self.web.updated = [{"mod_id": m, "latest_file_update": int(time.time()) + 60, "latest_mod_activity": NOW} for m in mod_ids]
        status, res = handle_online_get(self.service, self.game, "/api/mods/online", {"source": "nexus", "refresh": "1"})
        self.assertEqual(status, 200, res)
        return res

    def _updates(self) -> dict[str, str]:
        return self.service.available_updates(self.game, list(self._mods().values()))

    def test_newer_files_are_the_ones_nexus_says_replace_the_installed_file(self) -> None:
        self.service.install_from_nxm(self.game, parse_nxm(_nxm(101, 1001)))
        self.assertEqual(self._updates(), {})
        # A second main file (say a Lite build) is a variant, not an update
        self.web.files[101][0]["is_primary"] = False
        self.web.files[101].insert(0, _file(1004, "Cool Fast", "1.3.0", "MAIN", "CoolFast-1-3-0.zip", primary=True, ts=NOW))
        row = next(r for r in self._nexus_changed(101)["packages"] if r["full_name"] == "nexus-101")
        self.assertEqual((row["installed"], row["has_update"]), (True, False))
        self.assertEqual(self._updates(), {})
        # Nexus lists 1004 as the update of 1001: now it is one
        self.web.file_updates[101] = [_replaced(1001, 1004)]
        row = next(r for r in self._nexus_changed(101)["packages"] if r["full_name"] == "nexus-101")
        self.assertEqual((row["has_update"], row["version"]), (True, "1.3.0"))
        self.assertEqual(self._updates(), {"nexus-101": "1.3.0"})
        # Free account: the update comes from the website ("Mod Manager Download"), not the API
        mods = list(self._mods().values())
        self.assertEqual(self.service.update_links(self.game, mods),
                         {"nexus-101": "https://www.nexusmods.com/slimerancher2/mods/101?tab=files"})
        report: dict[str, list[str]] = {}
        self.assertEqual(self.service.update(self.game, report=report), 0)
        self.assertEqual(report, {"errors": [], "via_site": ["Cool & Fast"]})
        # Premium: the app downloads it and the entry keeps its id
        self._premium(True)
        self.assertEqual(self.service.update_links(self.game, mods), {})
        self.assertEqual(self.service.update(self.game), 1)
        mod = self._mods()["nexus-101"]
        self.assertEqual((mod.version, mod.source_ref), ("1.3.0", "slimerancher2/101/1004"))
        self.assertEqual((self.pdir / "melonloader" / "Mods" / "CoolFast.dll").read_bytes(), b"cool fast 1.3")
        self.assertEqual(self._updates(), {})

    def test_another_main_file_from_the_website_installs_alongside(self) -> None:
        self.web.files[101].append(_file(1005, "Cool Fast Lite", "1.2.0", "MAIN", "CoolFastLite.zip"))
        self.service.install_from_nxm(self.game, parse_nxm(_nxm(101, 1001)))
        res = self.service.install_from_nxm(self.game, parse_nxm(_nxm(101, 1005)))
        self.assertEqual(res["installed"], ["nexus-101-1005"])
        mods = self._mods()
        self.assertEqual(mods["nexus-101"].source_ref, "slimerancher2/101/1001")  # Not uninstalled
        self.assertEqual(mods["nexus-101-1005"].name, "Cool & Fast · Cool Fast Lite")
        self.assertTrue((self.pdir / "melonloader" / "Mods" / "CoolFast.dll").is_file())
        self.assertTrue((self.pdir / "melonloader" / "Mods" / "CoolFastLite.dll").is_file())
        # The same file again reinstalls its entry; nothing new appears
        self.assertEqual(self.service.install_from_nxm(self.game, parse_nxm(_nxm(101, 1005)))["installed"], ["nexus-101-1005"])
        self.assertEqual(sorted(m for m in self._mods() if m.startswith("nexus")), ["nexus-101", "nexus-101-1005"])

    def test_a_new_main_file_replaces_an_outdated_one_without_nexus_saying_so(self) -> None:
        self.service.install_from_nxm(self.game, parse_nxm(_nxm(101, 1001)))
        # The author moves 1.2.0 to old versions and uploads 1.4.0, without marking it as its update
        self.web.files[101][0].update(category_name="OLD_VERSION", is_primary=False)
        self.web.files[101].insert(0, _file(1006, "Cool Fast", "1.4.0", "MAIN", "CoolFast-1-4-0.zip", primary=True, ts=NOW))
        self._nexus_changed(101)
        self.assertEqual(self._updates(), {"nexus-101": "1.4.0"})
        # The website link for 1.4.0 replaces the old main file instead of adding a second copy
        self.assertEqual(self.service.install_from_nxm(self.game, parse_nxm(_nxm(101, 1006)))["installed"], ["nexus-101"])
        self.assertEqual(self._mods()["nexus-101"].source_ref, "slimerancher2/101/1006")
        self.assertEqual((self.pdir / "melonloader" / "Mods" / "CoolFast.dll").read_bytes(), b"cool fast 1.4")

    def test_one_failing_update_does_not_stop_the_others(self) -> None:
        self.web.mods[105] = _mod(105, "Glow")
        self.web.files[105] = [_file(5001, "Glow", "1.0", "MAIN", "Glow-1.zip", primary=True)]
        self.service.install_from_nxm(self.game, parse_nxm(_nxm(101, 1001)))
        self.service.install_from_nxm(self.game, parse_nxm(_nxm(105, 5001)))
        # 101's update is a broken .7z; 105's is fine
        self.web.files[101].append(_file(1008, "Cool Fast", "1.2.0", "MISCELLANEOUS", "CoolFast-broken.7z"))
        self.web.file_updates[101] = [_replaced(1001, 1008)]
        self.web.files[105].insert(0, _file(5002, "Glow", "2.0", "MAIN", "Glow-2.zip", primary=True, ts=NOW))
        self.web.files[105][1].update(category_name="OLD_VERSION", is_primary=False)
        self._nexus_changed(101, 105)
        self.assertEqual(self._updates(), {"nexus-101": "1.2.0", "nexus-105": "2.0"})
        self._premium(True)
        report: dict[str, list[str]] = {}
        self.assertEqual(self.service.update(self.game, report=report), 1)
        self.assertEqual(self._mods()["nexus-105"].version, "2.0")
        self.assertEqual(len(report["errors"]), 1)
        self.assertIn("Cool & Fast", report["errors"][0])
        self.assertIn(".7z", report["errors"][0])

    def test_updates_are_found_without_opening_the_nexus_list(self) -> None:
        self.service.install_from_nxm(self.game, parse_nxm(_nxm(101, 1001)))
        self.web.file_updates[101] = [_replaced(1001, 1004)]
        self.web.files[101].insert(0, _file(1004, "Cool Fast", "1.3.0", "MAIN", "CoolFast-1-3-0.zip", ts=NOW))
        self.web.updated = [{"mod_id": 101, "latest_file_update": int(time.time()) + 60, "latest_mod_activity": NOW}]
        # Installed Mods starts a background check (the page doesn't wait); its next load shows the update
        self.assertEqual(self._updates(), {})
        t = self.service.refresh_nexus_soon(self.game)
        self.assertIsNotNone(t)
        t.join(10)
        self.assertEqual(self._updates(), {"nexus-101": "1.3.0"})
        self.assertIsNone(self.service.refresh_nexus_soon(_Game("other", nexus_domain="")))  # No Nexus: nothing runs
        # "Update all" looks at Nexus itself first
        self.web.file_updates[101].append(_replaced(1004, 1006))
        self.web.files[101].insert(0, _file(1006, "Cool Fast", "1.4.0", "MAIN", "CoolFast-1-4-0.zip", ts=NOW + 1))
        self.web.updated[0]["latest_file_update"] = int(time.time()) + 120
        self._premium(True)
        self.assertEqual(self.service.update(self.game), 1)
        self.assertEqual(self._mods()["nexus-101"].source_ref, "slimerancher2/101/1006")

    def test_details_pick_a_variant_by_file_not_by_version(self) -> None:
        self.web.files[101].append(_file(1005, "Cool Fast Lite", "1.2.0", "MAIN", "CoolFastLite.zip"))  # Same version
        rows = self.service.detail(self.game, "nexus", "nexus-101")["versions"]
        self.assertEqual([(r["install_id"], r["file_title"]) for r in rows],
                         [("nexus-101-1001", "Cool Fast"), ("nexus-101-1005", "Cool Fast Lite")])
        self._premium(True)
        self.assertEqual(self.service.install(self.game, "nexus", "nexus-101-1005"), ["LavaGang-MelonLoader", "nexus-101"])
        self.assertEqual(self._mods()["nexus-101"].source_ref, "slimerancher2/101/1005")  # The Lite file, as picked

    def test_premium_update_button_in_the_list_updates_the_installed_entry(self) -> None:
        self._premium(True)
        self.assertEqual(self.service.install(self.game, "nexus", "nexus-101"), ["LavaGang-MelonLoader", "nexus-101"])
        self.web.file_updates[101] = [_replaced(1001, 1004)]
        self.web.files[101].insert(0, _file(1004, "Cool Fast", "1.3.0", "MAIN", "CoolFast-1-3-0.zip", ts=NOW))
        self._nexus_changed(101)
        self.assertEqual(self.service.install(self.game, "nexus", "nexus-101"), ["nexus-101"])
        self.assertEqual(self._mods()["nexus-101"].source_ref, "slimerancher2/101/1004")
        self.assertEqual(sorted(m for m in self._mods() if m.startswith("nexus")), ["nexus-101"])

    def test_bepinex_game_gets_the_mod_in_its_plugins_folder(self) -> None:
        game = _Game("bep", mod_loader="bepinex")
        self.storage.create_profile(game.slug, "Default")
        self.web.mods[301] = _mod(301, "Speed")
        self.web.files[301] = [_file(3001, "Speed", "2.0", "MAIN", "Speed.zip", primary=True)]
        self.service.install_from_nxm(game, parse_nxm(_nxm(301, 3001)))
        mods = {m.full_name: m for m in self.storage.load_installed_mods("bep", "Default")}
        self.assertEqual(mods["nexus-301"].installed_files, ["BepInEx/plugins/nexus-301/Speed.dll"])

    def test_controller_connects_and_reports_links_as_events(self) -> None:
        self.store.clear()
        with self.assertRaises(SourceUserError):
            self.ctrl.connect("has spaces")
        with self.assertRaises(NexusAuthRequired):
            self.ctrl.connect("wrong-key")
        state = self.ctrl.connect(GOOD_KEY)
        self.assertEqual((state["connected"], state["name"], state["storage"], state["sso_available"]), (True, "Tester", "file", False))
        self.assertNotIn(GOOD_KEY, json.dumps(state))

        with self.assertRaises(NxmError):
            self.ctrl.handle_nxm(_nxm(101, 1001, domain="skyrim"))
        self.assertIn("skyrim", self.events.since(0)[-1]["message"])
        res = self.ctrl.handle_nxm(_nxm(101, 1001), background=False)
        self.assertEqual(res["game"], "sr2")
        last = self.events.since(0)[-1]
        self.assertFalse(last["error"])
        self.assertIn("Cool & Fast", last["message"])
        self.assertNotIn(NXM_KEY, json.dumps(self.events.since(0)))

        self.ctrl.handle_nxm(_nxm(101, 1001, expires="1"), background=False)  # Expired link: reported, no crash
        self.assertTrue(self.events.since(0)[-1]["error"])
        self.ctrl.disconnect()
        with self.assertRaises(SourceUserError):
            self.ctrl.handle_nxm(_nxm(101, 1001))


class SingleInstanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_link_goes_to_the_running_app_and_stale_files_are_cleared(self) -> None:
        got: list[tuple[str, dict]] = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                if self.headers.get("X-AT-Token") != "tok":
                    self.send_response(403)
                    self.end_headers()
                    return
                got.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            path = write_instance(self.dir, f"http://127.0.0.1:{srv.server_address[1]}", "tok")
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertTrue(send_to_running(self.dir, "/api/nxm", {"uri": "nxm://x/mods/1/files/2"}))
            self.assertEqual(got, [("/api/nxm", {"uri": "nxm://x/mods/1/files/2"})])
        finally:
            srv.shutdown()
            srv.server_close()
        # The app crashed and left its file: start normally and drop the file
        self.assertFalse(send_to_running(self.dir, "/api/nxm", {"uri": "nxm://x/mods/1/files/2"}, timeout=1))
        self.assertFalse(instance_path(self.dir).exists())
        self.assertFalse(send_to_running(self.dir, "/api/nxm", {}))  # No file at all
        # Never posts anywhere but this computer
        instance_path(self.dir).write_text(json.dumps({"url": "http://example.invalid:80", "token": "t"}), encoding="utf-8")
        self.assertFalse(send_to_running(self.dir, "/api/nxm", {}))


class ServerRouteTests(unittest.TestCase):
    """The Linux server's Nexus routes: the key never comes back to the page."""

    def test_account_routes_and_events(self) -> None:
        import urllib.request

        from atlauncher_app.server import BackendContext, start_api_server

        with tempfile.TemporaryDirectory() as d:
            env = {"XDG_CONFIG_HOME": str(Path(d) / "cfg")}
            cfg = Path(d) / "cfg" / "atlauncher" / "settings.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text(json.dumps({"data_dir": str(Path(d) / "data"), "migrated_tuxmodman": True}), encoding="utf-8")
            with mock.patch.dict(os.environ, env), mock.patch("atlauncher_shared.nexus_auth.NexusKeyStore.__init__.__defaults__", (None, 3.0)):
                ctx = BackendContext()
            ctx.nexus.source.session = _FakeNexus()  # type: ignore[assignment]
            srv, url = start_api_server(ctx, port=0)
            try:
                def call(path: str, body: Optional[dict] = None) -> tuple[int, Any]:
                    req = urllib.request.Request(url + path, data=json.dumps(body).encode() if body is not None else None,
                                                 headers={"Content-Type": "application/json", "X-AT-Token": ctx.api_token})
                    try:
                        with urllib.request.urlopen(req, timeout=90) as r:
                            return r.status, json.loads(r.read())
                    except urllib.error.HTTPError as e:
                        with e:
                            return e.code, json.loads(e.read())

                self.assertEqual(call("/api/nexus/account")[1]["connected"], False)
                status, acc = call("/api/nexus/account", {"api_key": GOOD_KEY})
                self.assertEqual((status, acc["connected"], acc["name"]), (200, True, "Tester"))
                for path in ("/api/nexus/account", "/api/state"):
                    self.assertNotIn(GOOD_KEY, json.dumps(call(path)[1]), path)
                self.assertTrue((Path(d) / "cfg" / "atlauncher" / "nexus.json").is_file())
                status, err = call("/api/nxm", {"uri": "nxm://skyrimspecialedition/collections/abc/revisions/1"})
                self.assertEqual(status, 400)
                self.assertIn("colecciones", err["error"])
                events = call("/api/events?since=0")[1]["events"]
                self.assertTrue(events[-1]["error"])
                self.assertEqual(call("/api/nexus/logout", {})[1]["connected"], False)
                # Updating a game's Nexus domain
                def saved() -> dict[str, Any]:
                    return next(e for e in ctx.storage.settings.custom_games if e.get("slug") == "slime-rancher-2")

                status, res = call("/api/games/update", {"slug": "slime-rancher-2", "nexus_domain": "https://www.nexusmods.com/games/slimerancher2/mods"})
                self.assertEqual(status, 200, res)
                self.assertEqual(saved()["nexus_domain"], "slimerancher2")
                self.assertEqual(call("/api/games/update", {"slug": "slime-rancher-2", "nexus_domain": "not a domain!"})[0], 400)
                # Unlinking a built-in game sticks: the catalog's own domain doesn't come back
                self.assertEqual(call("/api/games/update", {"slug": "slime-rancher-2", "nexus_domain": ""})[0], 200)
                self.assertEqual((saved()["nexus_domain"], saved()["nexus_domain_custom"]), ("", True))
                self.assertEqual(ctx.get_game("slime-rancher-2").nexus_domain, "")
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
