"""Mod lists on disk: read piece by piece, searched like before, and never lost to a bad download."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Iterator
from unittest import mock

import requests

from atlauncher_app.core.thunderstore import ThunderstoreClient, _parse_package
from atlauncher_shared.package_store import BadListError, PackageStore, find_package, iter_json_array


def _pkg(name: str, *, owner: str = "Team", downloads: int = 0, description: str = "", **extra: Any) -> dict:
    return {
        "name": name, "full_name": f"{owner}-{name}", "owner": owner, "date_updated": "2026-01-01", "categories": ["Mods"],
        "versions": [
            {"name": name, "full_name": f"{owner}-{name}-{v}", "version_number": v, "description": description,
             "downloads": d}
            for v, d in (("2.0.0", downloads), ("1.0.0", 1))
        ],
        **extra,
    }


CATALOG = [
    _pkg("Alpha", downloads=5, description="100% cámara 🎮"),
    _pkg("beta", downloads=50, rating_score=1, categories=["Mods", "Audio"]),
    _pkg("Gamma_x", downloads=5, rating_score=9, date_updated="2026-05-01"),
    _pkg("Old", downloads=900, is_deprecated=True, categories=["Tools"]),
    _pkg("Adult", downloads=800, has_nsfw_content=True),
    _pkg("Pack", downloads=1, is_pinned=True),
    {"name": "NoVersions", "full_name": "Team-NoVersions", "versions": []},
]


def _chunks(data: Any, size: int = 7) -> Iterator[bytes]:
    raw = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode("utf-8")
    return (raw[i:i + size] for i in range(0, len(raw), size))


class ReaderTests(unittest.TestCase):
    def test_any_chunk_size_gives_the_same_items(self) -> None:
        for size in (1, 2, 3, 7, 64, 1 << 20):
            self.assertEqual([i for i, _ in iter_json_array(_chunks(CATALOG, size))], CATALOG)
            self.assertEqual([i for i, _ in iter_json_array(_chunks(b" [ 12 , 345,\n null ] ", size))], [12, 345, None])
            self.assertEqual(list(iter_json_array(_chunks(b"[ ]", size))), [])

    def test_incomplete_or_wrong_data_is_an_error(self) -> None:
        whole = json.dumps(CATALOG).encode()
        for bad in (b"", b"{}", b"<html>", whole[:-1], whole[: len(whole) // 2], b"[1 2]", b"[1,]"):
            with self.subTest(bad[-10:]), self.assertRaises(BadListError):
                list(iter_json_array(_chunks(bad)))


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.store = PackageStore(lambda: self.dir, _parse_package)

    def test_pages(self) -> None:
        index = self.store.save("game", _chunks(CATALOG))

        def names(**kw: Any) -> list[str]:
            return [p.name for p in index.page(**kw).items]

        self.assertEqual(len(index), 6)
        self.assertEqual(index.categories, ["Audio", "Mods", "Tools"])  # Hidden mods' categories too
        self.assertEqual(names(), ["Pack", "beta", "Alpha", "Gamma_x"])  # Pinned first; a tie keeps the list's order
        self.assertEqual(names(sort="name"), ["Pack", "Alpha", "beta", "Gamma_x"])
        self.assertEqual(names(sort="rating"), ["Pack", "Gamma_x", "beta", "Alpha"])
        self.assertEqual(names(sort="updated"), ["Pack", "Gamma_x", "Alpha", "beta"])
        self.assertEqual(names(deprecated=True, nsfw=True)[:3], ["Pack", "Old", "Adult"])
        self.assertEqual(names(category="audio"), ["beta"])
        self.assertEqual(names(search="CÁMARA"), ["Alpha"])
        self.assertEqual(names(search="%"), ["Alpha"])  # Not wildcards
        self.assertEqual(names(search="_"), ["Gamma_x"])
        last = index.page(page=99, per_page=3)
        self.assertEqual((last.page, last.total_pages, last.total, len(last.items)), (2, 2, 4, 1))

    def test_a_mod_comes_back_whole(self) -> None:
        index = self.store.save("game", _chunks(CATALOG))
        self.assertEqual(find_package(index, "team-ALPHA"), _parse_package(CATALOG[0]))
        self.assertIsNone(find_package(index, "Team-Nope"))
        self.assertEqual(find_package([_parse_package(CATALOG[1])], "TEAM-beta").name, "beta")  # A plain list too

    def test_an_empty_list_is_still_a_list(self) -> None:
        self.store.save("game", [b"[]"], fetched_at=123.0)
        self.assertEqual(self.store.saved_at("game"), 123.0)
        self.assertEqual(self.store.open_saved("game").page().total, 0)

    def test_names_that_differ_only_in_case(self) -> None:
        raws = [_pkg("BoomBox", is_deprecated=True), _pkg("Boombox")]
        for packages in (self.store.save("game", _chunks(raws)), [_parse_package(r) for r in raws]):
            for asked, got in (("Team-BoomBox", "BoomBox"), ("Team-Boombox", "Boombox"), ("team-boombox", "Boombox")):
                self.assertEqual(find_package(packages, asked).name, got)

    def test_half_a_surrogate_pair_can_be_saved(self) -> None:
        index = self.store.save("game", [b'[{"name":"A\\ud83d","full_name":"T-A","versions":[{"version_number":"1.0.0"}]}]'])
        self.assertEqual(index.page().total, 1)

    def test_a_cut_download_keeps_the_previous_list(self) -> None:
        self.store.save("game", _chunks(CATALOG))
        with self.assertRaises(BadListError):
            self.store.save("game", _chunks(json.dumps(CATALOG[:2]).encode()[:-5]))
        self.assertEqual(len(self.store.open("game")), 6)
        self.assertEqual([f.name for f in self.dir.iterdir()], ["game.sqlite3"])

    def test_a_damaged_file_counts_as_no_list(self) -> None:
        self.store.path("game").write_bytes(b"not a database" * 100)
        self.assertIsNone(self.store.open("game"))

    def test_an_old_json_list_is_converted_once(self) -> None:
        old = time.time() - 5000
        self.store.json_path("game").write_text(json.dumps(CATALOG), encoding="utf-8")
        os.utime(self.store.json_path("game"), (old, old))
        index = self.store.open_saved("game")
        self.assertEqual(len(index), 6)
        self.assertAlmostEqual(index.fetched_at, old, delta=1)
        self.assertFalse(self.store.json_path("game").exists())

    def test_counting_does_not_wait_for_a_download(self) -> None:
        self.store.json_path("game").write_text("[]", encoding="utf-8")
        busy, done = threading.Event(), threading.Event()

        def download() -> None:
            with self.store.import_lock("game"):
                busy.set()
                done.wait(10)

        t = threading.Thread(target=download)
        t.start()
        try:
            busy.wait(10)
            self.assertIsNone(self.store.open_saved("game", wait=False))
        finally:
            done.set()
            t.join()


class ClientTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        storage = mock.Mock(packages_cache_dir=Path(tmp.name))
        storage.settings.cache_ttl_minutes = 60
        self.client = ThunderstoreClient(storage)
        self.game = mock.Mock(effective_ts_slug="game")
        self.game.name = "Game"
        self.answer: Any = CATALOG
        self.downloads = 0
        self.client.session = mock.Mock()
        self.client.session.get.side_effect = self._get

    def _get(self, *_: Any, **__: Any) -> Any:
        self.downloads += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        resp = mock.MagicMock()
        resp.__enter__.return_value = resp
        resp.iter_content.side_effect = lambda size: _chunks(self.answer)
        return resp

    def test_one_download_per_session_even_when_old(self) -> None:
        self.assertIsNone(self.client.get_cached_package_count(self.game))
        self.client.get_packages(self.game)
        with mock.patch("time.time", return_value=time.time() + 10 * 86400):
            self.assertEqual(len(self.client.get_packages(self.game)), 6)
        self.assertEqual((self.downloads, self.client.get_cached_package_count(self.game)), (1, 6))
        self.client.get_packages(self.game, force_refresh=True)
        self.assertEqual(self.downloads, 2)

    def test_a_cut_or_failed_refresh_shows_the_saved_list(self) -> None:
        self.client.get_packages(self.game)
        for bad in (b'[{"name": "Al', requests.ConnectionError("down")):
            self.answer = bad
            self.assertEqual(len(self.client.get_packages(self.game, force_refresh=True)), 6)
            self.assertIn("game", self.client.saved_list_at)
        self.answer = CATALOG
        self.client.get_packages(self.game, force_refresh=True)
        self.assertNotIn("game", self.client.saved_list_at)

    def test_a_cleared_cache_downloads_again(self) -> None:
        self.client.get_packages(self.game)
        self.client.store.path("game").unlink()
        self.assertIsNone(self.client.get_cached_package_count(self.game))
        self.assertEqual(len(self.client.get_packages(self.game)), 6)
        self.assertEqual(self.downloads, 2)

    def test_two_requests_share_one_download(self) -> None:
        threads = [threading.Thread(target=self.client.get_packages, args=(self.game,)) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(self.downloads, 1)


if __name__ == "__main__":
    unittest.main()
