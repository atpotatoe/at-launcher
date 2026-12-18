"""Hollow Knight support: ModLinks source, Modding API loader, install, deploy into the game folder, restore.

Everything runs offline against fixtures and fake game folders; no real game or network is touched.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import Any, Optional

import requests

from atlauncher_shared.deploy import LOADER_DEPLOY_MANIFEST
from atlauncher_shared.launch_prep import game_dir_backup_root, prepare_in_folder_loader, restore_game_dir
from atlauncher_shared.loaders import get_loader
from atlauncher_shared.service import OnlineModsService, OnlineSourceError
from atlauncher_shared.sources.hk_modlinks import HKModLinksSource, parse_apilinks, parse_modlinks

NS = "https://github.com/HollowKnight-Modding/HollowKnight.ModLinks/HollowKnight.ModManager"
BASE = "https://raw.githubusercontent.com/hk-modding/modlinks/main/"
FILES = "https://files.example.invalid/"

VANILLA_ASM = b"vanilla Assembly-CSharp " * 50
API_ASM = b"patched Assembly-CSharp with Modding.ModHooks " * 50


def _zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _sha(data: bytes, upper: bool = False) -> str:
    h = hashlib.sha256(data).hexdigest()
    return h.upper() if upper else h


BLOBS: dict[str, bytes] = {
    "api-win.zip": _zip({"Assembly-CSharp.dll": API_ASM, "MMHOOK_Assembly-CSharp.dll": b"mmhook-win", "README.md": b"readme"}),
    "api-lin.zip": _zip({"Assembly-CSharp.dll": API_ASM, "MMHOOK_Assembly-CSharp.dll": b"mmhook-lin", "README.md": b"readme"}),
    "Satchel.zip": _zip({"Satchel.dll": b"satchel v1", "Satchel.pdb": b"pdb"}),
    "CustomKnight.zip": _zip({"CustomKnight.dll": b"custom knight"}),
    "PaleCourt-Win.zip": _zip({"PaleCourt.dll": b"pc-win"}),
    "PaleCourt-Lin.zip": _zip({"PaleCourt.dll": b"pc-lin"}),
    "core.GMIC.dll": b"single dll mod",
}


def _modlinks_xml() -> bytes:
    def link(name: str, upper: bool = False) -> str:
        return f'<Link SHA256="{_sha(BLOBS[name], upper)}"><![CDATA[{FILES}{name}]]></Link>'

    return f"""<?xml version="1.0"?>
<ModLinks xmlns="{NS}">
  <Manifest><Name>Satchel</Name><Description>Library</Description><Version>0.9.4.0</Version>
    {link("Satchel.zip", upper=True)}<Dependencies/><Tags><Tag>Library</Tag></Tags><Authors><Author>Dandy</Author></Authors>
    <Repository><![CDATA[https://github.com/PrashantMohta/Satchel]]></Repository></Manifest>
  <Manifest><Name>Custom Knight</Name><Description>Skins</Description><Version>3.5.0.0</Version>
    {link("CustomKnight.zip")}<Dependencies><Dependency>Satchel</Dependency></Dependencies></Manifest>
  <Manifest><Name>Pale Court</Name><Description>Bosses</Description><Version>1.1.1.7</Version>
    <Links>
      <Linux SHA256="{_sha(BLOBS["PaleCourt-Lin.zip"])}"><![CDATA[{FILES}PaleCourt-Lin.zip]]></Linux>
      <Mac SHA256="00"><![CDATA[{FILES}PaleCourt-Mac.zip]]></Mac>
      <Windows SHA256="{_sha(BLOBS["PaleCourt-Win.zip"])}"><![CDATA[{FILES}PaleCourt-Win.zip]]></Windows>
    </Links><Dependencies/></Manifest>
  <Manifest><Name>core.GMIC</Name><DisplayName>core.G'MIC</DisplayName><Description>Filters</Description>
    <Version>0.1.0</Version>{link("core.GMIC.dll")}<Dependencies/></Manifest>
</ModLinks>""".encode()


def _apilinks_xml() -> bytes:
    return f"""<?xml version="1.0"?>
<ApiLinks xmlns="{NS}"><Manifest><Version>77</Version><Files><File>Assembly-CSharp.dll</File></Files>
  <Links>
    <Linux SHA256="{_sha(BLOBS["api-lin.zip"], upper=True)}"><![CDATA[{FILES}api-lin.zip]]></Linux>
    <Mac SHA256="00"><![CDATA[{FILES}api-mac.zip]]></Mac>
    <Windows SHA256="{_sha(BLOBS["api-win.zip"])}"><![CDATA[{FILES}api-win.zip]]></Windows>
  </Links></Manifest></ApiLinks>""".encode()


class _Resp:
    def __init__(self, data: bytes, status: int = 200, etag: str = "") -> None:
        self.content = data
        self.status_code = status
        self.headers = {"ETag": etag} if etag else {}

    def __enter__(self) -> "_Resp":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))

    def iter_content(self, chunk_size: int = 1024):
        for i in range(0, len(self.content), chunk_size):
            yield self.content[i : i + chunk_size]


class _FakeWeb:
    """Serves ModLinks/ApiLinks (with ETags) and mod files; can be switched offline."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.offline = False
        self.modlinks = _modlinks_xml()

    def get(self, url: str, headers: Optional[dict] = None, **_: Any) -> _Resp:
        self.calls.append((url, dict(headers or {})))
        if self.offline:
            raise requests.ConnectionError("offline")
        if url.startswith(BASE):
            data = self.modlinks if url.endswith("ModLinks.xml") else _apilinks_xml()
            etag = '"' + _sha(data)[:16] + '"'
            if (headers or {}).get("If-None-Match") == etag:
                return _Resp(b"", 304, etag)
            return _Resp(data, 200, etag)
        if url.startswith(FILES) and url[len(FILES):] in BLOBS:
            return _Resp(BLOBS[url[len(FILES):]])
        return _Resp(b"", 404)

    def catalog_calls(self) -> int:
        return sum(1 for u, _ in self.calls if u.startswith(BASE))


class ModLinksParsingTests(unittest.TestCase):
    def test_parses_mods_per_platform_and_api(self) -> None:
        win = {p.id: p for p in parse_modlinks(_modlinks_xml(), "Windows")}
        lin = {p.id: p for p in parse_modlinks(_modlinks_xml(), "Linux")}
        self.assertEqual(set(win), {"Satchel", "Custom Knight", "Pale Court", "core.GMIC"})
        self.assertEqual(win["Pale Court"].latest.file_name, "PaleCourt-Win.zip")
        self.assertEqual(lin["Pale Court"].latest.file_name, "PaleCourt-Lin.zip")
        self.assertEqual(win["Custom Knight"].latest.dependencies, ["Satchel"])
        self.assertEqual(win["Satchel"].latest.sha256, _sha(BLOBS["Satchel.zip"]))  # Upper-case in XML, normalised
        self.assertEqual(win["Satchel"].categories, ["Library"])
        self.assertEqual(win["Satchel"].author, "Dandy")
        self.assertEqual(win["core.GMIC"].name, "core.G'MIC")
        self.assertEqual(win["core.GMIC"].latest.file_name, "core.GMIC.dll")

        api_win = parse_apilinks(_apilinks_xml(), "Windows")
        api_lin = parse_apilinks(_apilinks_xml(), "Linux")
        self.assertEqual((api_win.id, api_win.latest.version), ("ModdingAPI", "77"))
        self.assertEqual(api_win.latest.file_name, "api-win.zip")
        self.assertEqual(api_lin.latest.file_name, "api-lin.zip")
        self.assertTrue(api_win.is_pinned)

    def test_source_caches_uses_etags_and_works_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            web = _FakeWeb()
            src = HKModLinksSource(web, tmp / "cache", tmp / "dl")
            ids = [p.id for p in src.list_packages("Windows")]
            self.assertEqual(ids[0], "ModdingAPI")  # The API is listed first
            self.assertEqual(web.catalog_calls(), 2)
            src.list_packages("Windows")
            HKModLinksSource(web, tmp / "cache", tmp / "dl").list_packages("Windows")  # Fresh disk cache
            self.assertEqual(web.catalog_calls(), 2)

            src.list_packages("Windows", force_refresh=True)  # Revalidates with ETags -> 304
            revalidations = [h for u, h in web.calls[2:] if u.startswith(BASE)]
            self.assertTrue(revalidations and all("If-None-Match" in h for h in revalidations))

            web.offline = True
            again = HKModLinksSource(web, tmp / "cache", tmp / "dl").list_packages("Windows", force_refresh=True)
            self.assertEqual(len(again), 5)

            # Update badges read the cached catalog without any network call, however old it is
            calls = len(web.calls)
            stale = HKModLinksSource(web, tmp / "cache", tmp / "dl")
            self.assertEqual(len(stale.cached_packages("Linux")), 5)
            self.assertEqual(len(web.calls), calls)
            self.assertIsNone(HKModLinksSource(web, tmp / "nothing", tmp / "dl").cached_packages("Windows"))

            web2 = _FakeWeb()
            web2.offline = True
            with self.assertRaises(RuntimeError):
                HKModLinksSource(web2, tmp / "empty", tmp / "dl").list_packages("Windows")

    def test_broken_catalog_is_never_cached(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            web = _FakeWeb()
            web.modlinks = b"<not xml"
            with self.assertRaises(RuntimeError):
                HKModLinksSource(web, tmp / "cache", tmp / "dl").list_packages("Windows")
            self.assertFalse((tmp / "cache" / "ModLinks.xml").exists())


class _HKGame:
    """Minimal game object with the attributes the service and loader use."""

    def __init__(self, slug: str = "hk-test", is_windows_game: bool = True) -> None:
        self.slug = slug
        self.name = "Hollow Knight (test)"
        self.mod_loader = "hk_api"
        self.is_windows_game = is_windows_game
        self.online_sources = ["hk_modlinks", "nexus"]
        self.nexus_domain = "hollowknight"


class HKInstallAndDeployTests(unittest.TestCase):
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
        self.web = _FakeWeb()
        self.source = HKModLinksSource(self.web, self.tmp / "cache", self.tmp / "dl")
        self.progress: list[tuple[bool, str]] = []
        self.service = OnlineModsService(
            self.storage, self.installer, {"hk_modlinks": self.source}, lambda a, m: self.progress.append((a, m))
        )
        self.game = _HKGame()
        self.storage.create_profile(self.game.slug, "Default")
        self.pdir = self.storage.profile_dir(self.game.slug, "Default")

        # Fake Windows build of the game, plus a mod left behind by another manager
        self.game_dir = self.tmp / "Hollow Knight"
        managed = self.game_dir / "hollow_knight_Data" / "Managed"
        managed.mkdir(parents=True)
        (managed / "Assembly-CSharp.dll").write_bytes(VANILLA_ASM)
        (managed / "UnityEngine.dll").write_bytes(b"unity")
        (managed / "Mods" / "Foreign").mkdir(parents=True)
        (managed / "Mods" / "Foreign" / "Foreign.dll").write_bytes(b"from lumafly")
        (self.game_dir / "hollow_knight.exe").write_bytes(b"MZ")
        self.backup_root = game_dir_backup_root(self.storage.data_dir, self.game.slug)
        self.loader = get_loader("hk_api")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _snapshot(self) -> dict[str, str]:
        return {
            p.relative_to(self.game_dir).as_posix(): _sha(p.read_bytes())
            for p in sorted(self.game_dir.rglob("*"))
            if p.is_file()
        }

    def _mods(self):
        return self.storage.load_installed_mods(self.game.slug, "Default")

    def _deploy(self) -> Optional[str]:
        return prepare_in_folder_loader(
            self.loader, self.game_dir, self.pdir, "Default", self._mods(), self.backup_root, is_game_running=lambda d: []
        )

    def test_install_puts_api_first_then_dependencies(self) -> None:
        installed = self.service.install(self.game, "hk_modlinks", "custom knight")
        self.assertEqual(installed, ["ModdingAPI", "Satchel", "Custom Knight"])
        managed = self.pdir / "hkapi" / "Managed"
        self.assertEqual((managed / "Assembly-CSharp.dll").read_bytes(), API_ASM)
        self.assertEqual((managed / "MMHOOK_Assembly-CSharp.dll").read_bytes(), b"mmhook-win")  # Windows build -> Windows API
        self.assertFalse((managed / "README.md").exists())
        self.assertTrue((managed / "Mods" / "Satchel" / "Satchel.dll").is_file())
        self.assertTrue((managed / "Mods" / "Custom Knight" / "CustomKnight.dll").is_file())
        by_id = {m.full_name: m for m in self._mods()}
        self.assertEqual({m.effective_source for m in by_id.values()}, {"hk_modlinks"})
        self.assertEqual({m.loader for m in by_id.values()}, {"hk_api"})
        self.assertEqual(by_id["Custom Knight"].dependencies, ["Satchel"])
        self.assertEqual(self.progress[-1], (False, ""))

        # Second install: nothing re-downloaded for dependencies that are already there
        self.assertEqual(self.service.install(self.game, "hk_modlinks", "Pale Court"), ["Pale Court"])
        self.assertTrue((managed / "Mods" / "Pale Court" / "PaleCourt.dll").is_file())

        # A mod that is a bare .dll lands in its own folder
        self.service.install(self.game, "hk_modlinks", "core.GMIC")
        self.assertEqual((managed / "Mods" / "core.GMIC" / "core.GMIC.dll").read_bytes(), b"single dll mod")

        listing = self.service.list(self.game, "hk_modlinks", search="skins")  # Matches descriptions too
        self.assertEqual([p["full_name"] for p in listing["packages"]], ["Custom Knight"])
        self.assertTrue(listing["packages"][0]["installed"])
        with self.assertRaises(OnlineSourceError):
            self.service.list(self.game, "thunderstore-typo")

    def test_linux_build_gets_linux_api(self) -> None:
        game = _HKGame(slug="hk-linux", is_windows_game=False)
        self.storage.create_profile(game.slug, "Default")
        self.service.install(game, "hk_modlinks", "Satchel")
        managed = self.storage.profile_dir(game.slug, "Default") / "hkapi" / "Managed"
        self.assertEqual((managed / "MMHOOK_Assembly-CSharp.dll").read_bytes(), b"mmhook-lin")

    def test_updates_are_found_and_applied(self) -> None:
        self.service.install(self.game, "hk_modlinks", "Satchel")
        mods = self._mods()
        for m in mods:
            if m.full_name == "Satchel":
                m.version = "0.1.0.0"
        self.storage.save_installed_mods(self.game.slug, "Default", mods)
        self.assertEqual(self.service.available_updates(self.game, self._mods()), {"satchel": "0.9.4.0"})
        self.assertEqual(self.service.update(self.game), 1)
        self.assertEqual(self.service.available_updates(self.game, self._mods()), {})

    def test_deploy_profile_then_vanilla_restores_the_exact_game(self) -> None:
        before = self._snapshot()
        self.service.install(self.game, "hk_modlinks", "Custom Knight")

        self.assertIsNone(self._deploy())
        managed = self.game_dir / "hollow_knight_Data" / "Managed"
        self.assertEqual((managed / "Assembly-CSharp.dll").read_bytes(), API_ASM)
        self.assertTrue((managed / "Mods" / "Custom Knight" / "CustomKnight.dll").is_file())
        self.assertFalse((managed / "Mods" / "Foreign" / "Foreign.dll").exists())  # Other manager's mod set aside
        self.assertEqual((managed / "UnityEngine.dll").read_bytes(), b"unity")

        # Disabling a mod removes it from the game folder on the next launch
        self.installer.set_mod_enabled(self.game.slug, "Default", "Custom Knight", False)
        self.assertIsNone(self._deploy())
        self.assertFalse(any((managed / "Mods" / "Custom Knight").glob("*.dll*")))
        self.assertTrue((managed / "Mods" / "Satchel" / "Satchel.dll").is_file())

        # Vanilla: byte-identical game folder, backups cleaned up
        self.assertIsNone(restore_game_dir(self.game_dir, self.backup_root, is_game_running=lambda d: []))
        self.assertEqual(self._snapshot(), before)
        self.assertFalse((self.game_dir / LOADER_DEPLOY_MANIFEST).exists())
        self.assertFalse(self.backup_root.exists())

    def test_refuses_modded_game_folder_and_missing_or_disabled_api(self) -> None:
        err = self._deploy()
        self.assertIn("Modding API", err)  # Nothing installed in the profile yet

        self.service.install(self.game, "hk_modlinks", "Satchel")
        self.installer.set_mod_enabled(self.game.slug, "Default", "ModdingAPI", False)
        self.assertIn("desactivada", self._deploy())
        self.installer.set_mod_enabled(self.game.slug, "Default", "ModdingAPI", True)

        # The game folder was modded by another manager: never back that up as the "original"
        managed = self.game_dir / "hollow_knight_Data" / "Managed"
        (managed / "Assembly-CSharp.dll").write_bytes(b"other manager's ModHooks build")
        err = self._deploy()
        self.assertIn("Lumafly", err)
        self.assertFalse((self.game_dir / LOADER_DEPLOY_MANIFEST).exists())

        # Our own deployed copy is fine on the next launch
        (managed / "Assembly-CSharp.dll").write_bytes(VANILLA_ASM)
        self.assertIsNone(self._deploy())
        self.assertIsNone(self._deploy())

    def test_refuses_api_built_for_another_game_version(self) -> None:
        self.service.install(self.game, "hk_modlinks", "Satchel")
        managed = self.game_dir / "hollow_knight_Data" / "Managed"
        api_asm = self.pdir / "hkapi" / "Managed" / "Assembly-CSharp.dll"
        # Like the .NET user-string heap: a length byte, the UTF-16 text, a terminal byte
        utf16 = lambda v: bytes([len(v) * 2 + 1]) + v.encode("utf-16-le") + b"\x00"  # noqa: E731
        api_asm.write_bytes(API_ASM + utf16("1.4.0.0") + utf16("1.5.78.11833"))

        # Current Steam build (Unity 6): the v77 API would crash it, so nothing is deployed
        (managed / "Assembly-CSharp.dll").write_bytes(VANILLA_ASM + utf16("1.3.0.2") + utf16("1.5.12566") + utf16("1.5.12620"))
        before = self._snapshot()
        err = self._deploy()
        self.assertIn("1.5.78.11833", err)
        self.assertIn("1.5.12620", err)
        self.assertEqual(self._snapshot(), before)
        self.assertFalse((self.game_dir / LOADER_DEPLOY_MANIFEST).exists())

        # The 1.5.78 branch matches
        (managed / "Assembly-CSharp.dll").write_bytes(VANILLA_ASM + utf16("1.5.78.11833"))
        self.assertIsNone(self._deploy())

    def test_restore_works_when_backups_are_on_another_drive(self) -> None:
        import errno
        from unittest import mock

        import atlauncher_shared.deploy as deploy_mod

        real_replace = os.replace
        game_root = str(self.game_dir)

        def cross_device_replace(src, dst):
            # Same-folder replaces work; moving between the backup folder and the game folder does not
            if (str(src).startswith(game_root)) != (str(dst).startswith(game_root)):
                raise OSError(errno.EXDEV, "Invalid cross-device link")
            return real_replace(src, dst)

        before = self._snapshot()
        self.service.install(self.game, "hk_modlinks", "Custom Knight")
        with mock.patch.object(deploy_mod.os, "replace", side_effect=cross_device_replace):
            self.assertIsNone(self._deploy())
            self.assertFalse((self.game_dir / "hollow_knight_Data" / "Managed" / "Mods" / "Foreign" / "Foreign.dll").exists())
            self.assertIsNone(restore_game_dir(self.game_dir, self.backup_root, is_game_running=lambda d: []))
        self.assertEqual(self._snapshot(), before)
        self.assertFalse(self.backup_root.exists())

    @unittest.skipUnless(os.name == "posix", "launches a shell script")
    def test_linux_launcher_deploys_for_modded_and_restores_for_vanilla(self) -> None:
        from atlauncher_app.core.launcher import GameLauncher
        from atlauncher_app.core.system_detect import detect_system
        from atlauncher_app.models import GameDef

        # Native Linux build with a harmless "game" that exits immediately
        game_dir = self.tmp / "HK native"
        managed = game_dir / "hollow_knight_Data" / "Managed"
        managed.mkdir(parents=True)
        (managed / "Assembly-CSharp.dll").write_bytes(VANILLA_ASM)
        exe = game_dir / "hollow_knight.x86_64"
        exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
        game = GameDef(
            slug="hk-native",
            name="HK native test",
            mod_loader="hk_api",
            extra_mod_sources=["hk_modlinks"],
            exe_path=str(exe),
            origin="local",
            is_custom=True,
            is_local_only=True,
            runner="native",
        )
        game.detected_install_dir = str(game_dir)
        game.is_windows_game = False
        self.storage.create_profile(game.slug, "Default")
        self.service.install(game, "hk_modlinks", "Satchel")

        launcher = GameLauncher(detect_system(), self.storage)
        logs: list[str] = []
        res = launcher.launch(game, "Default", modded=True, log_cb=logs.append)
        self.assertTrue(res.ok, res.message)
        res.process.wait(timeout=10)
        self.assertEqual(res.command, [str(exe)])  # No Doorstop arguments for an in-folder loader
        self.assertEqual((managed / "Assembly-CSharp.dll").read_bytes(), API_ASM)
        self.assertTrue((managed / "Mods" / "Satchel" / "Satchel.dll").is_file())
        self.assertFalse((game_dir / "doorstop_config.ini").exists())

        res = launcher.launch(game, "Default", modded=False, log_cb=logs.append)
        self.assertTrue(res.ok, res.message)
        res.process.wait(timeout=10)
        self.assertEqual((managed / "Assembly-CSharp.dll").read_bytes(), VANILLA_ASM)
        self.assertFalse((managed / "Mods").exists())

        # The maintenance "clean" action undoes a deploy too
        launcher.launch(game, "Default", modded=True).process.wait(timeout=10)
        removed = launcher.clean_game_dir(game_dir, game.slug)
        self.assertIn("hollow_knight_Data/Managed/Assembly-CSharp.dll", removed)
        self.assertEqual((managed / "Assembly-CSharp.dll").read_bytes(), VANILLA_ASM)


class HKCatalogTests(unittest.TestCase):
    def test_builtin_and_saved_entries_use_the_modding_api(self) -> None:
        from atlauncher_app.games_catalog import get_catalog_and_custom_games

        games = {g.slug: g for g in get_catalog_and_custom_games([])}
        hk = games["hollow-knight"]
        self.assertEqual((hk.mod_loader, hk.online_sources, hk.nexus_domain), ("hk_api", ["hk_modlinks", "nexus"], "hollowknight"))
        self.assertEqual(games["riskofrain2"].online_sources, ["thunderstore"])

        # Saved before Hollow Knight had its own loader: the built-in way of modding wins
        old = {"slug": "hollow-knight", "name": "Hollow Knight", "mod_loader": "bepinex", "install_dir": "/x"}
        hk_saved = {g.slug: g for g in get_catalog_and_custom_games([old])}["hollow-knight"]
        self.assertEqual((hk_saved.mod_loader, hk_saved.extra_mod_sources), ("hk_api", ["hk_modlinks"]))
        picked = dict(old, mod_loader_custom=True)
        self.assertEqual({g.slug: g for g in get_catalog_and_custom_games([picked])}["hollow-knight"].mod_loader, "bepinex")
        # Any loader other than the old default is the user's choice and survives
        il2cpp = dict(old, mod_loader="bepinex_il2cpp")
        self.assertEqual({g.slug: g for g in get_catalog_and_custom_games([il2cpp])}["hollow-knight"].mod_loader, "bepinex_il2cpp")
        ror2 = {"slug": "riskofrain2", "name": "Risk of Rain 2", "mod_loader": "bepinex_il2cpp"}
        self.assertEqual({g.slug: g for g in get_catalog_and_custom_games([ror2])}["riskofrain2"].mod_loader, "bepinex_il2cpp")

    def test_available_sources_hide_unbuilt_ones(self) -> None:
        service = OnlineModsService(None, None, {"hk_modlinks": object()})  # type: ignore[arg-type]
        self.assertEqual(service.available_sources(_HKGame()), ["hk_modlinks"])


if __name__ == "__main__":
    unittest.main()
