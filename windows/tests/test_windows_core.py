"""Automated verification suite for AT Launcher — Windows Edition."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import requests

from atlauncher_win import __version__
from atlauncher_win.core.doorstop_win import is_doorstop_deployed
from atlauncher_win.core.system_detect import detect_system, inspect_local_game_target
from atlauncher_win.desktop import prepare_windows_dotnet_runtime
from atlauncher_win.games_catalog import slugify
from atlauncher_win.prereqs import check_windows_prerequisites, is_trusted_microsoft_download_url
from atlauncher_win.server import BackendContext, start_api_server


class ATLauncherWindowsTests(unittest.TestCase):
    def test_shared_package_importable_from_windows_app(self) -> None:
        import atlauncher_win  # noqa: F401  (puts the repo root on sys.path in a source checkout)
        import atlauncher_shared

        self.assertGreaterEqual(atlauncher_shared.SHARED_API_VERSION, 1)

    def test_builtin_thunderstore_slugs_and_saved_settings_migration(self) -> None:
        from atlauncher_win.games_catalog import build_custom_game_def, match_builtin_game

        # Hollow Knight has no Thunderstore community; Dyson Sphere Program's community is dyson-sphere-program
        hk = match_builtin_game(name="Hollow Knight")
        assert hk is not None
        self.assertEqual(hk.slug, "hollow-knight")
        self.assertFalse(hk.has_thunderstore)
        dsp = match_builtin_game(ts_slug="dyson-sphere-program")
        assert dsp is not None
        self.assertEqual(dsp.slug, "dysonsphereprogram")  # internal id kept so existing profiles still work
        self.assertIn("/c/dyson-sphere-program/", dsp.api_url())
        self.assertEqual(match_builtin_game(ts_slug="dysonsphereprogram").slug, "dysonsphereprogram")

        # Settings saved by earlier releases are corrected on load
        old_hk = build_custom_game_def({"slug": "hollow-knight", "name": "HK", "thunderstore_slug": "hollow-knight"})
        old_hk_no_key = build_custom_game_def({"slug": "hollow-knight", "name": "HK"})
        old_dsp = build_custom_game_def({"slug": "dysonsphereprogram", "name": "DSP"})
        self.assertEqual(old_hk.thunderstore_slug, "")
        self.assertEqual(old_hk_no_key.thunderstore_slug, "")
        self.assertEqual(old_dsp.thunderstore_slug, "dyson-sphere-program")
        self.assertEqual(build_custom_game_def({"slug": "ultrakill", "name": "U"}).thunderstore_slug, "ultrakill")

    def test_windows_steam_library_detection_artwork_security_and_local_exe_flow(self) -> None:
        self.assertEqual(slugify("A.B.C.D."), "abcd")

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)

            # 1. Simulate a Windows Steam installation + libraryfolders.vdf with escaped backslashes
            steam_root = tmp / "Program Files (x86)" / "Steam"
            steamapps = steam_root / "steamapps"
            (steamapps / "common" / "Valheim").mkdir(parents=True)
            (steamapps / "common" / "Valheim" / "valheim.exe").write_bytes(b"MZ" + b"\x00" * 128)
            (steam_root / "steam.exe").write_bytes(b"MZ" + b"\x00" * 64)

            escaped_root = str(steam_root).replace("\\", "\\\\")
            (steamapps / "libraryfolders.vdf").write_text(
                f'"libraryfolders"\n{{\n  "0"\n  {{\n    "path"\t\t"{escaped_root}"\n  }}\n}}\n',
                encoding="utf-8",
            )
            (steamapps / "appmanifest_892970.acf").write_text(
                '"AppState"\n{\n  "appid"\t\t"892970"\n  "name"\t\t"Valheim"\n  "installdir"\t\t"Valheim"\n}\n',
                encoding="utf-8",
            )

            # Simulate Steam librarycache with SHA-1 hashed subfolder (modern Windows Steam client format)
            sha_dir = steam_root / "appcache" / "librarycache" / "892970" / "1eebc7e077ee345f126df35cd99c124273c4e4e3"
            sha_dir.mkdir(parents=True)
            fake_jpg = b"\xff\xd8\xff\xe0" + (b"\x11" * 2048) + b"\xff\xd9"
            (sha_dir / "library_capsule.jpg").write_bytes(fake_jpg)
            (sha_dir / "library_hero.jpg").write_bytes(fake_jpg)

            # Simulate Steam userdata playtime
            ud_cfg = steam_root / "userdata" / "123456" / "config"
            ud_cfg.mkdir(parents=True)
            (ud_cfg / "localconfig.vdf").write_text(
                '"UserLocalConfigStore"\n{\n  "Software"\n  {\n    "Valve"\n    {\n      "Steam"\n      {\n        "apps"\n        {\n          "892970"\n          {\n            "Playtime"\t\t"600"\n            "LastPlayed"\t\t"1797300000"\n          }\n        }\n      }\n    }\n  }\n}\n',
                encoding="utf-8",
            )

            sys_info = detect_system(custom_steam_roots=[steam_root])
            sys_info.recommended_data_dir = str(tmp / "AppData" / "Roaming" / "ATLauncher")

            ctx = BackendContext(
                system_override=sys_info,
                config_path=tmp / "AppData" / "Roaming" / "ATLauncher" / "settings.json",
            )

            srv, base_url = start_api_server(ctx, port=0, background=True)
            try:
                r_html = requests.get(f"{base_url}/", timeout=5)
                self.assertEqual(r_html.status_code, 200)
                self.assertIn("AT Launcher — Windows", r_html.text)
                self.assertIn("Sistema / Doorstop", r_html.text)

                m = re.search(r'<meta\s+name="at-api-token"\s+content="([^"]+)"', r_html.text)
                self.assertIsNotNone(m)
                assert m is not None
                token = m.group(1)
                auth_headers = {"X-AT-Token": token}

                st = requests.get(f"{base_url}/api/state", timeout=5).json()
                self.assertEqual(st["system"]["platform"], "windows")
                self.assertEqual(st["system"]["version"], __version__)
                self.assertEqual(__version__, "1.0.0")

                r_i18n = requests.get(f"{base_url}/i18n.js", timeout=5)
                self.assertEqual(r_i18n.status_code, 200)
                self.assertIn("AT_I18N", r_i18n.text)
                r_css = requests.get(f"{base_url}/app.css", timeout=5)
                self.assertEqual(r_css.status_code, 200)
                self.assertTrue(r_css.headers["Content-Type"].startswith("text/css"))
                self.assertIn(".bg-dark-surface-container-low", r_css.text)
                page = requests.get(f"{base_url}/", timeout=5).text
                self.assertIn('href="/app.css"', page)
                self.assertNotIn("cdn.tailwindcss.com", page)

                # Missing X-AT-Token and cross-origin POSTs must both return 403
                self.assertEqual(
                    requests.post(f"{base_url}/api/settings/update", json={"language": "en"}, timeout=5).status_code,
                    403,
                )
                r_csrf = requests.post(
                    f"{base_url}/api/settings/update",
                    headers={"Origin": "https://evil.example.com", "X-AT-Token": token},
                    json={"language": "en"},
                    timeout=5,
                )
                self.assertEqual(r_csrf.status_code, 403)

                val_entry = next((g for g in st["games"] if g["slug"] == "valheim"), None)
                self.assertIsNotNone(val_entry)
                assert val_entry is not None
                self.assertEqual(val_entry["playtime_label"], "10h 00m")

                # Verify cover & hero banner extracted from SHA-1 hashed Windows librarycache
                r_cov = requests.get(f"{base_url}/api/artwork/valheim/cover", timeout=5)
                self.assertEqual(r_cov.status_code, 200)
                self.assertEqual(r_cov.content, fake_jpg)
                r_hero = requests.get(f"{base_url}/api/artwork/valheim/hero", timeout=5)
                self.assertEqual(r_hero.status_code, 200)
                self.assertEqual(r_hero.content, fake_jpg)

                # 2. Simulate adding a standalone local Windows .exe game ("Lethal.Company.v64-Win64")
                local_dir = tmp / "Games" / "Lethal.Company.v64-Win64"
                local_dir.mkdir(parents=True)
                local_exe = local_dir / "Lethal Company.exe"
                local_exe.write_bytes(b"MZ" + b"\x00" * 256)
                (local_dir / "steam_appid.txt").write_text("1966720\n", encoding="utf-8")
                (local_dir / "cover.jpg").write_bytes(fake_jpg)

                insp = inspect_local_game_target(str(local_exe))
                self.assertEqual(insp["name"], "Lethal Company")
                self.assertEqual(insp["thunderstore_slug"], "lethal-company")
                self.assertEqual(insp["artwork_appid"], "1966720")
                self.assertEqual(insp["local_cover_path"], str(local_dir / "cover.jpg"))

                r_add = requests.post(
                    f"{base_url}/api/games/add",
                    headers=auth_headers,
                    json={
                        "mode": "local",
                        "name": insp["name"],
                        "thunderstore_slug": insp["thunderstore_slug"],
                        "artwork_appid": insp["artwork_appid"],
                        "exe_path": insp["exe_path"],
                        "install_dir": insp["install_dir"],
                        "custom_cover_path": insp["local_cover_path"],
                    },
                    timeout=10,
                )
                self.assertEqual(r_add.status_code, 200, r_add.text)
                slug = r_add.json()["added_slug"]
                game_obj = ctx.get_game(slug)
                assert game_obj is not None
                self.assertTrue(game_obj.is_standalone_local)
                self.assertIsNone(game_obj.steam_appid)
                self.assertEqual(ctx.launcher.resolve_launch_mode(game_obj), "exe_direct")

                # 3. Install BepInExPack and test 1-Click native Windows Doorstop deployment
                bep_zip = tmp / "BepInExPack.zip"
                with zipfile.ZipFile(bep_zip, "w") as zf:
                    zf.writestr(
                        "manifest.json",
                        json.dumps({"name": "BepInExPack", "author": "BepInEx", "version_number": "5.4.2305"}),
                    )
                    zf.writestr("BepInExPack/winhttp.dll", b"WINHTTP_SHIM")
                    zf.writestr("BepInExPack/.doorstop_version", "4.0.0\r\n")
                    zf.writestr("BepInExPack/BepInEx/core/BepInEx.Preloader.dll", b"PRELOADER_DLL")
                    zf.writestr(
                        "BepInExPack/BepInEx/config/BepInEx.cfg",
                        (
                            "[Logging.Console]\r\n"
                            "Enabled = true\r\n"
                            "PreventClose = false\r\n"
                            "LogLevels = None\r\n"
                            "\r\n"
                            "[Logging.Disk]\r\n"
                            "Enabled = true\r\n"
                            "LogLevels = All\r\n"
                        ),
                    )

                self.assertEqual(
                    requests.post(
                        f"{base_url}/api/mods/install-local",
                        headers=auth_headers,
                        json={"game": slug, "file_path": str(bep_zip)},
                        timeout=5,
                    ).status_code,
                    200,
                )

                r_fix = requests.post(
                    f"{base_url}/api/proton/fix",
                    headers=auth_headers,
                    json={"game": slug, "action": "apply"},
                    timeout=5,
                )
                self.assertEqual(r_fix.status_code, 200, r_fix.text)
                self.assertTrue(is_doorstop_deployed(local_dir))

                ini_content = (local_dir / "doorstop_config.ini").read_text(encoding="utf-8")
                self.assertIn("enabled = true", ini_content)
                self.assertNotIn("Z:\\", ini_content)
                self.assertIn("BepInEx.Preloader.dll", ini_content)

                # Verify BepInEx.cfg console auto-sanitization & toggle on Windows
                cfg_path = ctx.storage.profile_dir(slug, "Default") / "BepInEx" / "config" / "BepInEx.cfg"
                cfg_txt = cfg_path.read_text(encoding="utf-8")
                self.assertIn("Enabled = false", cfg_txt)
                self.assertIn("LogLevels = Fatal, Error, Warning, Message, Info", cfg_txt)
                self.assertNotIn("LogLevels = None", cfg_txt)

                r_toggle = requests.post(
                    f"{base_url}/api/games/update",
                    headers=auth_headers,
                    json={"slug": slug, "bepinex_console": True},
                    timeout=5,
                )
                self.assertEqual(r_toggle.status_code, 200)
                cfg_txt_on = cfg_path.read_text(encoding="utf-8")
                self.assertIn("Enabled = true", cfg_txt_on)
                self.assertIn("PreventClose = true", cfg_txt_on)

                r_prev = requests.get(f"{base_url}/api/artwork-preview?title=Sample+Title", timeout=5)
                self.assertEqual(r_prev.status_code, 200)
                self.assertFalse(any(k.startswith("_preview_") for k in ctx.storage.settings.game_overrides))

                # Test 1-Click Doorstop removal leaves local folder 100% vanilla
                r_unfix = requests.post(
                    f"{base_url}/api/proton/fix",
                    headers=auth_headers,
                    json={"game": slug, "action": "remove"},
                    timeout=5,
                )
                self.assertEqual(r_unfix.status_code, 200)
                self.assertFalse(is_doorstop_deployed(local_dir))
                self.assertFalse((local_dir / "winhttp.dll").exists())
            finally:
                srv.shutdown()
                srv.server_close()

    def test_hollow_knight_modding_api_install_deploy_and_restore(self) -> None:
        """Windows app: HK uses the Modding API loader; installs, deploys into the game folder and restores."""
        import os
        import stat
        import sys

        from atlauncher_shared.models import RemotePackage, RemoteVersion
        from atlauncher_shared.service import OnlineModsService
        from atlauncher_shared.sources.base import ModSource
        from atlauncher_win.core.installer import ModInstaller
        from atlauncher_win.core.launcher import GameLauncher
        from atlauncher_win.core.storage import StorageManager
        from atlauncher_win.core.thunderstore import ThunderstoreClient
        from atlauncher_win.games_catalog import get_catalog_and_custom_games
        from atlauncher_win.models import GameDef

        games = {g.slug: g for g in get_catalog_and_custom_games([{"slug": "hollow-knight", "name": "Hollow Knight", "mod_loader": "bepinex"}])}
        self.assertEqual(games["hollow-knight"].mod_loader, "hk_api")
        self.assertEqual(games["hollow-knight"].online_sources, ["hk_modlinks", "nexus"])

        def _zip(path: Path, entries: dict) -> None:
            with zipfile.ZipFile(path, "w") as zf:
                for n, d in entries.items():
                    zf.writestr(n, d)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            files = tmp / "files"
            files.mkdir()
            _zip(files / "api.zip", {"Assembly-CSharp.dll": b"ModHooks build", "MMHOOK_Assembly-CSharp.dll": b"hook"})
            _zip(files / "Satchel.zip", {"Satchel.dll": b"satchel"})
            (files / "Tiny.dll").write_bytes(b"tiny")

            class LocalFiles(ModSource):
                pkgs = [
                    RemotePackage(source="hk_modlinks", id="ModdingAPI", name="API", versions=[RemoteVersion("77", "x", file_name="api.zip")]),
                    RemotePackage(source="hk_modlinks", id="Satchel", name="Satchel", versions=[RemoteVersion("1.0", "x", file_name="Satchel.zip")]),
                    RemotePackage(source="hk_modlinks", id="Tiny", name="Tiny", versions=[RemoteVersion("1.0", "x", file_name="Tiny.dll", dependencies=["Satchel"])]),
                ]

                def list_packages(self, game_key="", force_refresh=False):
                    return self.pkgs

                def download(self, pkg, version):
                    return files / version.file_name

            sys_info = detect_system(custom_steam_roots=[])
            sys_info.recommended_data_dir = str(tmp / "data")
            storage = StorageManager(sys_info, config_path=tmp / "cfg" / "settings.json")
            installer = ModInstaller(storage, ThunderstoreClient(storage))
            service = OnlineModsService(storage, installer, {"hk_modlinks": LocalFiles(None, tmp, tmp)})  # type: ignore[arg-type]

            game_dir = tmp / "Hollow Knight"
            managed = game_dir / "hollow_knight_Data" / "Managed"
            managed.mkdir(parents=True)
            (managed / "Assembly-CSharp.dll").write_bytes(b"vanilla")
            exe = game_dir / "hollow_knight.exe"
            exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
            game = GameDef(slug="hk-win", name="HK", mod_loader="hk_api", extra_mod_sources=["hk_modlinks"],
                           exe_path=str(exe), origin="local", is_custom=True, is_local_only=True)
            game.detected_install_dir = str(game_dir)
            storage.create_profile(game.slug, "Default")

            self.assertEqual(service.install(game, "hk_modlinks", "Tiny"), ["ModdingAPI", "Satchel", "Tiny"])
            pdir = storage.profile_dir(game.slug, "Default")
            self.assertEqual((pdir / "hkapi" / "Managed" / "Mods" / "Tiny" / "Tiny.dll").read_bytes(), b"tiny")

            # install_single_file directly (also used for local .dll imports)
            installer.install_single_file(game.slug, "Default", files / "Tiny.dll", "Tiny.dll", "Other", "Other", "me", "2.0", loader_id="hk_api")
            self.assertTrue((pdir / "hkapi" / "Managed" / "Mods" / "Other" / "Tiny.dll").is_file())

            if os.name != "posix" or sys.platform == "darwin":
                return  # The fake game below is a shell script
            launcher = GameLauncher(sys_info, storage)
            res = launcher.launch(game, "Default", modded=True)
            self.assertTrue(res.ok, res.message)
            res.process.wait(timeout=10)
            self.assertEqual((managed / "Assembly-CSharp.dll").read_bytes(), b"ModHooks build")
            self.assertTrue((managed / "Mods" / "Satchel" / "Satchel.dll").is_file())
            self.assertFalse((game_dir / "winhttp.dll").exists())
            res = launcher.launch(game, "Default", modded=False)
            self.assertTrue(res.ok, res.message)
            res.process.wait(timeout=10)
            self.assertEqual((managed / "Assembly-CSharp.dll").read_bytes(), b"vanilla")
            self.assertFalse((managed / "Mods").exists())

    def test_melonloader_direct_launch_passes_the_profile_as_base_dir(self) -> None:
        """Windows app: MelonLoader games get only version.dll in the game folder plus --melonloader.basedir."""
        import os
        import stat
        import sys

        from atlauncher_win.core.installer import ModInstaller
        from atlauncher_win.core.launcher import GameLauncher
        from atlauncher_win.core.storage import StorageManager
        from atlauncher_win.core.thunderstore import ThunderstoreClient
        from atlauncher_win.models import GameDef

        if os.name != "posix" or sys.platform == "darwin":
            self.skipTest("the fake game is a shell script")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            ml_zip = tmp / "ml.zip"
            with zipfile.ZipFile(ml_zip, "w") as zf:
                zf.writestr("version.dll", b"MZ melon proxy")
                zf.writestr("MelonLoader/net6/MelonLoader.dll", b"ml")
            sys_info = detect_system(custom_steam_roots=[])
            sys_info.recommended_data_dir = str(tmp / "data")
            storage = StorageManager(sys_info, config_path=tmp / "cfg" / "settings.json")
            installer = ModInstaller(storage, ThunderstoreClient(storage))

            game_dir = tmp / "Slime"
            (game_dir / "Slime_Data").mkdir(parents=True)
            exe = game_dir / "Slime.exe"
            exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
            game = GameDef(slug="sr2-win", name="SR2", mod_loader="melonloader", exe_path=str(exe),
                           origin="local", is_custom=True, is_local_only=True)
            game.detected_install_dir = str(game_dir)
            storage.create_profile(game.slug, "Default")
            installer._install_zip_into_profile(game_slug=game.slug, profile_name="Default", zip_path=ml_zip,
                                                full_name="LavaGang-MelonLoader", name="MelonLoader", author="LavaGang",
                                                version="0.7.3", loader_id="melonloader", source="melonloader")
            base = storage.profile_dir(game.slug, "Default") / "melonloader"

            launcher = GameLauncher(sys_info, storage)
            res = launcher.launch(game, "Default", modded=True)
            self.assertTrue(res.ok, res.message)
            res.process.wait(timeout=10)
            self.assertEqual(res.command, [str(exe), f"--melonloader.basedir={base.absolute()}"])
            self.assertEqual((game_dir / "version.dll").read_bytes(), b"MZ melon proxy")
            self.assertFalse((game_dir / "MelonLoader").exists())

            res = launcher.launch(game, "Default", modded=False)
            self.assertTrue(res.ok, res.message)
            res.process.wait(timeout=10)
            self.assertEqual(res.command, [str(exe)])
            self.assertFalse((game_dir / "version.dll").exists())

    def test_unlinking_nexus_from_a_builtin_game_sticks(self) -> None:
        from atlauncher_shared.game_entries import set_game_nexus_domain
        from atlauncher_win.games_catalog import get_catalog_and_custom_games

        def sr2(entries):
            return next(g for g in get_catalog_and_custom_games(entries) if g.slug == "slime-rancher-2")

        entries: list = []
        self.assertEqual(sr2(entries).nexus_domain, "slimerancher2")  # The catalog's own domain
        set_game_nexus_domain(entries, sr2(entries), "https://www.nexusmods.com/games/slimerancher2")
        self.assertEqual(sr2(entries).nexus_domain, "slimerancher2")
        set_game_nexus_domain(entries, sr2(entries), "")
        self.assertEqual(sr2(entries).nexus_domain, "")
        # Entries saved before the setting existed still get the catalog's domain
        self.assertEqual(sr2([{"slug": "slime-rancher-2", "name": "Slime Rancher 2"}]).nexus_domain, "slimerancher2")

    def test_loader_flags_and_nexus_suggestion_routes(self) -> None:
        """Phase 7.1 on the Windows server: mods installed for a game's old loader are flagged, and a game with
        no Nexus link gets the Nexus game with its exact title."""
        from typing import Any, Optional
        from unittest import mock

        from atlauncher_shared.sources.nexus import NEXUS_API
        from atlauncher_win.models import InstalledMod

        key = "win-test-key-0123"

        class Resp:
            def __init__(self, data: Any, status: int = 200) -> None:
                self._d, self.status_code, self.headers = data, status, {}

            def json(self) -> Any:
                return self._d

        class FakeNexus:
            def get(self, url: str, params: Optional[dict] = None, headers: Optional[dict] = None, **_: Any) -> Resp:
                if (headers or {}).get("apikey") != key:
                    return Resp({"message": "bad key"}, 401)
                path = url[len(NEXUS_API):]
                if path == "/v1/users/validate.json":
                    return Resp({"user_id": 1, "name": "Tester", "is_premium": False, "is_supporter": False})
                if path == "/v1/games.json":
                    return Resp([{"domain_name": "contentwarning", "name": "Content Warning", "mods": 14}])
                return Resp({"message": "unknown"}, 404)

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            sys_info = detect_system(custom_steam_roots=[tmp / "no-steam"])
            sys_info.recommended_data_dir = str(tmp / "data")
            with mock.patch("atlauncher_shared.nexus_auth.NexusKeyStore.__init__.__defaults__", (None, 3.0)):
                ctx = BackendContext(system_override=sys_info, config_path=tmp / "cfg" / "settings.json")
            ctx.nexus.source.session = FakeNexus()  # type: ignore[assignment]
            self.assertEqual(next(g for g in ctx.games if g.slug == "schedule-i").mod_loader, "melonloader")
            ctx.storage.create_profile("schedule-i", "Default")
            ctx.storage.save_installed_mods("schedule-i", "Default", [
                InstalledMod(full_name="Old-BepInExMod", name="Old", author="a", version="1.0", loader=""),
                InstalledMod(full_name="New-MelonMod", name="New", author="a", version="1.0", loader="melonloader"),
            ])
            srv, base_url = start_api_server(ctx, port=0, background=True)
            try:
                token = re.search(r'<meta\s+name="at-api-token"\s+content="([^"]+)"', requests.get(f"{base_url}/", timeout=5).text)
                assert token is not None
                headers = {"X-AT-Token": token.group(1)}
                mods = requests.get(f"{base_url}/api/mods?game=schedule-i", headers=headers, timeout=30).json()["mods"]
                self.assertEqual({m["full_name"]: m["other_loader"] for m in mods}, {"Old-BepInExMod": "BepInEx", "New-MelonMod": ""})

                def suggestion() -> Any:
                    return requests.get(f"{base_url}/api/nexus/suggestion?game=content-warning", headers=headers, timeout=30).json()["suggestion"]

                self.assertIsNone(suggestion())  # Not connected yet
                r = requests.post(f"{base_url}/api/nexus/account", headers=headers, json={"api_key": key}, timeout=30)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(suggestion(), {"domain": "contentwarning", "name": "Content Warning", "mods": 14})
                r = requests.post(f"{base_url}/api/games/update", headers=headers, json={"slug": "content-warning", "nexus_domain": ""}, timeout=30)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertIsNone(suggestion())  # "No vincular" sticks
            finally:
                srv.shutdown()
                srv.server_close()

    def test_offline_mode_routes_and_saved_list(self) -> None:
        """Offline mode on the Windows server: saved in settings, reported in the state, an "offline" answer when
        there's no saved list, and an old saved list shown with its date."""
        import os
        import time

        from atlauncher_shared.network import OFFLINE_MESSAGE

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            sys_info = detect_system(custom_steam_roots=[tmp / "no-steam"])
            sys_info.recommended_data_dir = str(tmp / "data")
            ctx = BackendContext(system_override=sys_info, config_path=tmp / "cfg" / "settings.json")
            srv, base_url = start_api_server(ctx, port=0, background=True)
            try:
                token = re.search(r'<meta\s+name="at-api-token"\s+content="([^"]+)"', requests.get(f"{base_url}/", timeout=5).text)
                assert token is not None
                headers = {"X-AT-Token": token.group(1)}
                r = requests.post(f"{base_url}/api/settings/update", headers=headers, json={"offline_mode": True}, timeout=30)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertTrue(r.json()["state"]["settings"]["offline_mode"])
                self.assertTrue(r.json()["state"]["network"]["offline_mode"])
                self.assertTrue(json.loads((tmp / "cfg" / "settings.json").read_text(encoding="utf-8"))["offline_mode"])
                r = requests.post(f"{base_url}/api/network/check", headers=headers, json={}, timeout=30)
                self.assertFalse(r.json()["network"]["online"])

                # Updates: not looked for in offline mode, and there's nothing to install
                r = requests.get(f"{base_url}/api/update?force=1", headers=headers, timeout=30)
                self.assertEqual((r.status_code, r.json()["available"], r.json()["offline"]), (200, False, True))
                r = requests.post(f"{base_url}/api/update/install", headers=headers, json={}, timeout=30)
                self.assertEqual((r.status_code, r.json()["error"]), (500, "No hay ninguna actualización que instalar."))

                r = requests.get(f"{base_url}/api/thunderstore/packages?game=valheim", headers=headers, timeout=30)
                self.assertEqual((r.status_code, r.json()["offline"], r.json()["error"]), (503, True, OFFLINE_MESSAGE))

                cache = ctx.storage.packages_cache_dir / "valheim.json"
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps([{"name": "Alpha", "full_name": "Team-Alpha", "owner": "Team", "versions": [
                    {"name": "Alpha", "full_name": "Team-Alpha-1.0.0", "version_number": "1.0.0"}]}]), encoding="utf-8")
                old = time.time() - 30 * 86400
                os.utime(cache, (old, old))
                r = requests.get(f"{base_url}/api/thunderstore/packages?game=valheim&refresh=1", headers=headers, timeout=30)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual([p["name"] for p in r.json()["packages"]], ["Alpha"])
                self.assertAlmostEqual(r.json()["saved_at"], old, delta=2)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_uninstalling_a_mod_that_bundles_bepinex_keeps_the_pack(self) -> None:
        from atlauncher_win.core.installer import ModInstaller
        from atlauncher_win.core.storage import StorageManager
        from atlauncher_win.core.thunderstore import ThunderstoreClient

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            sys_info = detect_system(custom_steam_roots=[])
            sys_info.recommended_data_dir = str(tmp / "data")
            storage = StorageManager(sys_info, config_path=tmp / "cfg" / "settings.json")
            installer = ModInstaller(storage, ThunderstoreClient(storage))
            storage.create_profile("lethal-company", "Default")
            pdir = storage.profile_dir("lethal-company", "Default")

            def install(name: str, entries: dict) -> None:
                path = tmp / f"{name}.zip"
                with zipfile.ZipFile(path, "w") as zf:
                    for n, d in entries.items():
                        zf.writestr(n, d)
                installer._install_zip_into_profile(
                    game_slug="lethal-company", profile_name="Default", zip_path=path, full_name=name, name=name,
                    author="tester", version="1.0.0", loader_id="bepinex",
                )

            install("BepInEx-BepInExPack", {"BepInExPack/BepInEx/core/BepInEx.Preloader.dll": b"p", "BepInExPack/winhttp.dll": b"MZ"})
            install("Nexus-318", {"Patch Files/BepInEx/core/BepInEx.Preloader.dll": b"p", "Patch Files/winhttp.dll": b"MZ",
                                  "Patch Files/BepInEx/plugins/BangYou/BangYou.dll": b"mod"})
            installer.uninstall_mod("lethal-company", "Default", "Nexus-318")
            self.assertTrue((pdir / "BepInEx" / "core" / "BepInEx.Preloader.dll").is_file())
            self.assertTrue((pdir / "winhttp.dll").is_file())
            self.assertFalse((pdir / "BepInEx" / "plugins" / "BangYou" / "BangYou.dll").exists())

    def test_local_7z_mod_imports_like_a_zip(self) -> None:
        try:
            import py7zr  # type: ignore[import-not-found]
        except ImportError:
            self.skipTest("py7zr is not installed")
        from atlauncher_win.core.installer import ModInstaller
        from atlauncher_win.core.storage import StorageManager
        from atlauncher_win.core.thunderstore import ThunderstoreClient

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            sys_info = detect_system(custom_steam_roots=[])
            sys_info.recommended_data_dir = str(tmp / "data")
            storage = StorageManager(sys_info, config_path=tmp / "cfg" / "settings.json")
            installer = ModInstaller(storage, ThunderstoreClient(storage))
            storage.create_profile("ultrakill", "Default")
            src = tmp / "Cool Mod.7z"
            with py7zr.SevenZipFile(src, "w") as z:
                z.writestr(b"MZ cool", "CoolMod-1.0/BepInEx/plugins/CoolMod.dll")
            mod, _ = installer.install_local_mod("ultrakill", "Default", src, loader_id="bepinex")
            pdir = storage.profile_dir("ultrakill", "Default")
            dll = [f for f in mod.installed_files if f.endswith("CoolMod.dll")]
            self.assertEqual(len(dll), 1, mod.installed_files)
            self.assertTrue(dll[0].startswith("BepInEx/plugins/"))
            self.assertEqual((pdir / dll[0]).read_bytes(), b"MZ cool")
            self.assertEqual(list((storage.cache_dir / "archives").iterdir()), [])

    def test_portable_pyinstaller_pythonnet_dotnet_config_and_spec(self) -> None:
        """Regression test for Windows Portable PyInstaller `Python.Runtime.Loader.Initialize` startup."""
        win_root = Path(__file__).resolve().parent.parent
        cfg_file = win_root / "ATLauncher.exe.config"
        self.assertTrue(cfg_file.is_file(), "ATLauncher.exe.config must exist in windows/")

        xml_root = ET.fromstring(cfg_file.read_text(encoding="utf-8"))
        load_remote = xml_root.find("./runtime/loadFromRemoteSources")
        self.assertIsNotNone(load_remote)
        assert load_remote is not None
        self.assertEqual(load_remote.attrib.get("enabled"), "true")

        spec_text = (win_root / "ATLauncher.spec").read_text(encoding="utf-8")
        self.assertNotIn("upx=True", spec_text)
        self.assertIn("upx=False", spec_text)
        self.assertIn("ATLauncher.exe.config", spec_text)
        for pkg in ("webview", "pythonnet", "clr_loader"):
            self.assertIn(f'"{pkg}"', spec_text)

        # Simulate a frozen portable folder where the user extracted or renamed ATLauncher.exe
        with tempfile.TemporaryDirectory() as tmpdir:
            bundle_dir = Path(tmpdir) / "ATLauncher"
            runtime_dir = bundle_dir / "_internal" / "pythonnet" / "runtime"
            runtime_dir.mkdir(parents=True)
            fake_exe = bundle_dir / "ATLauncher.exe"
            fake_exe.write_bytes(b"MZ" + b"\x00" * 64)
            (runtime_dir / "Python.Runtime.dll").write_bytes(b"MZ" + b"\x00" * 64)

            prep = prepare_windows_dotnet_runtime(
                extra_roots=[bundle_dir],
                exe_path=fake_exe,
                is_frozen=True,
                platform_name="win32",
            )
            self.assertTrue(prep["config_ready"])
            gen_cfg = Path(f"{fake_exe}.config")
            self.assertTrue(gen_cfg.is_file())
            self.assertIn('loadFromRemoteSources enabled="true"', gen_cfg.read_text(encoding="utf-8"))

        # Verify prerequisite URL security & Inno Setup 6 auto-dependency installer script
        self.assertTrue(is_trusted_microsoft_download_url("https://go.microsoft.com/fwlink/p/?LinkId=2124703"))
        self.assertTrue(is_trusted_microsoft_download_url("https://msedge.sf.dl.delivery.mp.microsoft.com/filestreamingservice/files/abc/MicrosoftEdgeWebview2Setup.exe"))
        self.assertFalse(is_trusted_microsoft_download_url("http://go.microsoft.com/fwlink/p/?LinkId=2124703"))
        self.assertFalse(is_trusted_microsoft_download_url("https://evil.example.com@microsoft.com/payload.exe"))
        self.assertFalse(is_trusted_microsoft_download_url("https://evil-microsoft.com/payload.exe"))

        prereq_state = check_windows_prerequisites()
        self.assertIn("webview2", prereq_state)
        self.assertIn("dotnet472", prereq_state)
        self.assertIn("vcredist_x64", prereq_state)

        iss_text = (win_root / "ATLauncher-Setup.iss").read_text(encoding="utf-8")
        for expected in ("CreateDownloadPage", "IsWebView2Installed", "IsVCRedistX64Installed", "IsDotNet472OrNewerInstalled", "ATLauncher.exe.config"):
            self.assertIn(expected, iss_text)

    def test_fresh_install_auto_discovers_thunderstore_mods_on_game_select(self) -> None:
        """Regression test: selecting a Steam or local game with empty thunderstore_slug auto-discovers its Thunderstore mods."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            steam_root = tmp / "Steam"
            steamapps = steam_root / "steamapps"
            (steamapps / "common" / "SampleCoop").mkdir(parents=True)
            (steamapps / "common" / "SampleCoop" / "SampleCoop.exe").write_bytes(b"MZ" + b"\x00" * 64)
            (steam_root / "steam.exe").write_bytes(b"MZ" + b"\x00" * 64)
            escaped_root = str(steam_root).replace("\\", "\\\\")
            (steamapps / "libraryfolders.vdf").write_text(
                f'"libraryfolders"\n{{\n  "0"\n  {{\n    "path"\t\t"{escaped_root}"\n  }}\n}}\n',
                encoding="utf-8",
            )
            # Game NOT in BUILTIN_GAMES so initial refresh_games() without communities.json leaves thunderstore_slug=""
            (steamapps / "appmanifest_999111.acf").write_text(
                '"AppState"\n{\n  "appid"\t\t"999111"\n  "name"\t\t"S.A.M.P.L.E."\n  "installdir"\t\t"SampleCoop"\n}\n',
                encoding="utf-8",
            )

            sys_info = detect_system(custom_steam_roots=[steam_root])
            sys_info.recommended_data_dir = str(tmp / "AppData" / "ATLauncher")
            ctx = BackendContext(
                system_override=sys_info,
                config_path=tmp / "AppData" / "ATLauncher" / "settings.json",
            )

            # Force unlinked initial state (simulating race before communities.json finished downloading)
            steam_game = ctx.get_game("sample")
            self.assertIsNotNone(steam_game)
            assert steam_game is not None
            steam_game.thunderstore_slug = ""

            # Seed mock Thunderstore communities & packages cache after initial refresh_games()
            ctx.ts_client._communities_cache = [{"name": "S.A.M.P.L.E.", "identifier": "sample"}]
            mock_pkg = [
                {
                    "name": "BepInExPack",
                    "full_name": "BepInEx-BepInExPack",
                    "owner": "BepInEx",
                    "package_url": "https://thunderstore.io/c/sample/p/BepInEx/BepInExPack/",
                    "date_created": "2026-01-01T00:00:00Z",
                    "date_updated": "2026-06-01T00:00:00Z",
                    "uuid4": "1111-2222",
                    "rating_score": 42,
                    "is_pinned": True,
                    "is_deprecated": False,
                    "has_nsfw_content": False,
                    "categories": ["Modpacks"],
                    "versions": [
                        {
                            "name": "BepInExPack",
                            "full_name": "BepInEx-BepInExPack-5.4.2305",
                            "version_number": "5.4.2305",
                            "description": "Core mod loader",
                            "icon": "",
                            "download_url": "https://thunderstore.io/package/download/BepInEx/BepInExPack/5.4.2305/",
                            "downloads": 5000,
                            "date_created": "2026-06-01T00:00:00Z",
                            "website_url": "",
                            "is_active": True,
                            "file_size": 1024,
                            "dependencies": [],
                        }
                    ],
                }
            ]
            ctx.storage.packages_cache_dir.mkdir(parents=True, exist_ok=True)
            (ctx.storage.packages_cache_dir / "sample.json").write_text(json.dumps(mock_pkg), encoding="utf-8")

            srv, base_url = start_api_server(ctx, port=0, background=True)
            try:
                # 1. Selecting the Steam game queries /api/thunderstore/packages -> must auto-link & return packages!
                r_ts = requests.get(f"{base_url}/api/thunderstore/packages?game=sample", timeout=5).json()
                self.assertTrue(r_ts["has_thunderstore"])
                self.assertEqual(r_ts["thunderstore_slug"], "sample")
                self.assertEqual(r_ts["total_catalog"], 1)
                self.assertEqual(r_ts["packages"][0]["full_name"], "BepInEx-BepInExPack")

                # 2. Local custom game added previously with empty thunderstore_slug must ALSO auto-link (not blocked by explicit_unlinked)
                local_dir = tmp / "LocalSample"
                local_dir.mkdir()
                local_exe = local_dir / "Sample.exe"
                local_exe.write_bytes(b"MZ" + b"\x00" * 64)
                ctx.storage.settings.custom_games.append(
                    {
                        "slug": "sample-local",
                        "name": "S.A.M.P.L.E.",
                        "thunderstore_slug": "",
                        "exe_path": str(local_exe),
                        "install_dir": str(local_dir),
                        "origin": "local",
                        "is_custom": True,
                        "is_local_only": True,
                    }
                )
                ctx.refresh_games()
                r_local_ts = requests.get(f"{base_url}/api/thunderstore/packages?game=sample-local", timeout=5).json()
                self.assertTrue(r_local_ts["has_thunderstore"])
                self.assertEqual(r_local_ts["thunderstore_slug"], "sample")
                self.assertEqual(r_local_ts["total_catalog"], 1)
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
