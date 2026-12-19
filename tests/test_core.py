"""Automated verification suite for AT Launcher backend, artwork extraction, security, and local executable flow."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
import zipfile
from pathlib import Path

import requests

from atlauncher_app import __version__
from atlauncher_app.core.artwork import ArtworkManager
from atlauncher_app.core.proton_reg import ensure_dll_override, is_winhttp_configured
from atlauncher_app.core.storage import StorageManager
from atlauncher_app.core.system_detect import detect_system, inspect_local_game_target
from atlauncher_app.games_catalog import slugify
from atlauncher_app.models import GameDef, SteamInstallation
from atlauncher_app.server import BackendContext, start_api_server


class ATLauncherTests(unittest.TestCase):
    def test_builtin_thunderstore_slugs_and_saved_settings_migration(self) -> None:
        from atlauncher_app.games_catalog import build_custom_game_def, match_builtin_game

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

    def test_system_and_steam_librarycache_artwork_extraction(self) -> None:
        self.assertEqual(slugify("A.B.C.D."), "abcd")
        self.assertEqual(slugify("Lethal Company"), "lethal-company")

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            steam_root = tmp / "steam"
            (steam_root / "steamapps").mkdir(parents=True)

            fake_jpg = b"\xff\xd8\xff\xe0" + (b"\x22" * 1600) + b"\xff\xd9"

            # 1. Flat Steam librarycache layout (classic Linux Steam client)
            flat_cache = steam_root / "appcache" / "librarycache" / "100101"
            flat_cache.mkdir(parents=True)
            (flat_cache / "library_600x900.jpg").write_bytes(fake_jpg)
            (flat_cache / "library_hero.jpg").write_bytes(fake_jpg)
            (flat_cache / "icon.jpg").write_bytes(fake_jpg)

            # 2. SHA-1 hashed subdirectory layout (modern Steam client)
            sha_cache = steam_root / "appcache" / "librarycache" / "100202" / "9f8e7d6c5b4a3210fedcba9876543210abcdef12"
            sha_cache.mkdir(parents=True)
            (sha_cache / "library_capsule.jpg").write_bytes(fake_jpg)
            (sha_cache / "library_hero.jpg").write_bytes(fake_jpg)
            (sha_cache / "55aa66bb77cc88dd99ee00ff1122334455667788.jpg").write_bytes(fake_jpg)

            sys_info = detect_system()
            self.assertTrue(sys_info.os_name)
            mock_steam = SteamInstallation(
                kind="native",
                root_path=str(steam_root),
                executable="",
                library_paths=[str(steam_root)],
            )
            sys_info.steam_installs = [mock_steam]
            sys_info.primary_steam = mock_steam

            cfg_path = tmp / "settings.json"
            storage = StorageManager(sys_info, config_path=cfg_path)
            storage.settings.data_dir = str(tmp / "data")
            storage.ensure_base_dirs()
            art = ArtworkManager(sys_info, storage)

            g_flat = GameDef(slug="sample-flat", name="Sample Flat", steam_appid="100101")
            g_sha = GameDef(slug="sample-sha", name="Sample SHA", steam_appid="100202")

            for g in (g_flat, g_sha):
                for kind in ("cover", "hero", "icon"):
                    raw, mime = art.resolve_artwork(g, kind, allow_network=False)
                    self.assertEqual(mime, "image/jpeg", f"Expected cached JPEG for {g.slug} {kind}")
                    self.assertEqual(raw, fake_jpg)

            # 3. Deterministic offline SVG fallback when no local cache exists (works identically on clean CI VMs)
            g_offline = GameDef(slug="offline-title", name="Offline Title")
            for kind in ("cover", "hero", "icon"):
                raw, mime = art.resolve_artwork(g_offline, kind, allow_network=False)
                self.assertEqual(mime, "image/svg+xml")
                self.assertIn(b"<svg", raw)

    def test_local_executable_inspect_prefix_mods_and_api_security(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            fake_game_dir = tmp / "Lethal.Company.v64-Win64"
            fake_game_dir.mkdir()
            fake_exe = fake_game_dir / "Lethal Company.exe"
            fake_exe.write_bytes(b"MZ\x90\x00" + b"\x00" * 128)
            (fake_game_dir / "steam_appid.txt").write_text("1966720\n", encoding="utf-8")

            inspected = inspect_local_game_target(str(fake_exe))
            self.assertEqual(inspected["name"], "Lethal Company")
            self.assertEqual(inspected["thunderstore_slug"], "lethal-company")
            self.assertEqual(inspected["artwork_appid"], "1966720")
            self.assertTrue(inspected["is_windows"])

            ctx = BackendContext()
            ctx.storage.config_path = tmp / "settings.json"
            ctx.storage.settings.data_dir = str(tmp / "atdata")
            ctx.storage.ensure_base_dirs()

            srv, base_url = start_api_server(ctx, host="127.0.0.1", port=0, background=True)
            try:
                # Extract per-process X-AT-Token injected into index.html
                r_index = requests.get(f"{base_url}/", timeout=5)
                self.assertEqual(r_index.status_code, 200)
                m = re.search(r'<meta\s+name="at-api-token"\s+content="([^"]+)"', r_index.text)
                self.assertIsNotNone(m)
                assert m is not None
                token = m.group(1)
                auth_headers = {"X-AT-Token": token}

                # POST without X-AT-Token must be blocked with 403
                r_no_tok = requests.post(
                    f"{base_url}/api/settings/update",
                    json={"language": "en"},
                    timeout=5,
                )
                self.assertEqual(r_no_tok.status_code, 403)

                # Cross-origin POST must be blocked with 403 even if token is supplied
                r_csrf = requests.post(
                    f"{base_url}/api/settings/update",
                    headers={"Origin": "https://evil.example.com", "X-AT-Token": token},
                    json={"language": "en"},
                    timeout=5,
                )
                self.assertEqual(r_csrf.status_code, 403)

                # 1. Add local executable game via REST API
                r_add = requests.post(
                    f"{base_url}/api/games/add",
                    headers=auth_headers,
                    json={
                        "mode": "local",
                        "name": inspected["name"],
                        "thunderstore_slug": inspected["thunderstore_slug"],
                        "artwork_appid": inspected["artwork_appid"],
                        "exe_path": inspected["exe_path"],
                        "install_dir": inspected["install_dir"],
                        "runner": "proton",
                    },
                    timeout=10,
                )
                self.assertEqual(r_add.status_code, 200, r_add.text)
                slug = r_add.json()["added_slug"]
                self.assertTrue(slug.startswith("lethal-company"))

                game_obj = ctx.get_game(slug)
                self.assertIsNotNone(game_obj)
                assert game_obj is not None
                self.assertTrue(game_obj.is_standalone_local)
                self.assertEqual(game_obj.origin, "local")
                self.assertIsNone(game_obj.steam_appid)
                self.assertEqual(ctx.launcher.resolve_launch_mode(game_obj), "proton_direct")

                # 2. Verify artwork endpoints respond cleanly
                for slot in ("cover", "hero", "icon"):
                    r_art = requests.get(f"{base_url}/api/artwork/{slug}/{slot}", timeout=15)
                    self.assertEqual(r_art.status_code, 200)
                    self.assertGreater(len(r_art.content), 300)

                # 3. Install local BepInExPack + local DLL mod
                bep_zip = tmp / "BepInExPack.zip"
                with zipfile.ZipFile(bep_zip, "w") as zf:
                    zf.writestr(
                        "manifest.json",
                        json.dumps({"name": "BepInExPack", "author": "BepInEx", "version_number": "5.4.2305"}),
                    )
                    zf.writestr("BepInExPack/winhttp.dll", b"FAKE_DOORSTOP_DLL")
                    zf.writestr("BepInExPack/.doorstop_version", "4.0.0\n")
                    zf.writestr("BepInExPack/BepInEx/core/BepInEx.Preloader.dll", b"FAKE_PRELOADER")
                    zf.writestr(
                        "BepInExPack/BepInEx/config/BepInEx.cfg",
                        "## Enable BepInEx\n# Setting type: Boolean\n# Default value: true\n[General]\nEnabled = true\n",
                    )

                r_mod1 = requests.post(
                    f"{base_url}/api/mods/install-local",
                    headers=auth_headers,
                    json={"game": slug, "file_path": str(bep_zip)},
                    timeout=10,
                )
                self.assertEqual(r_mod1.status_code, 200, r_mod1.text)

                dll_file = tmp / "SamplePlugin.dll"
                dll_file.write_bytes(b"FAKE_PLUGIN_DLL")
                r_mod2 = requests.post(
                    f"{base_url}/api/mods/install-local",
                    headers=auth_headers,
                    json={"game": slug, "file_path": str(dll_file)},
                    timeout=10,
                )
                self.assertEqual(r_mod2.status_code, 200, r_mod2.text)

                # 4. Verify Doorstop deployment & isolated Proton user.reg override
                doorstop_ver, preloader = ctx.launcher.deploy_doorstop(
                    game=game_obj,
                    profile_name="Default",
                    game_dir=fake_game_dir,
                    modded=True,
                )
                self.assertEqual(doorstop_ver, 4)
                self.assertIsNotNone(preloader)
                self.assertTrue((fake_game_dir / "winhttp.dll").is_file())
                ini_txt = (fake_game_dir / "doorstop_config.ini").read_text(encoding="utf-8")
                self.assertIn("enabled = true", ini_txt)
                self.assertIn("Z:\\", ini_txt)

                assert game_obj.detected_compatdata_dir is not None
                ensure_dll_override(
                    game_obj.detected_compatdata_dir,
                    "winhttp",
                    "native,builtin",
                    proton_bin=None,
                    auto_init_prefix=True,
                )
                self.assertTrue(is_winhttp_configured(game_obj.detected_compatdata_dir))

                # 5. Verify Config Editor read & structured save
                r_cfgs = requests.get(f"{base_url}/api/configs?game={slug}", timeout=5).json()
                self.assertIn("BepInEx.cfg", r_cfgs["files"])
                r_read = requests.get(f"{base_url}/api/configs/read?game={slug}&file=BepInEx.cfg", timeout=5).json()
                self.assertTrue(r_read["is_structured"])
                line_idx = r_read["entries"][0]["line_index"]
                r_save = requests.post(
                    f"{base_url}/api/configs/save",
                    headers=auth_headers,
                    json={"game": slug, "file": "BepInEx.cfg", "entries": [{"line_index": line_idx, "value": "false"}]},
                    timeout=5,
                )
                self.assertEqual(r_save.status_code, 200)
                r_read2 = requests.get(f"{base_url}/api/configs/read?game={slug}&file=BepInEx.cfg", timeout=5).json()
                self.assertEqual(r_read2["entries"][0]["value"], "false")

                # 6. Clean Doorstop leaves game folder 100% vanilla
                removed = ctx.launcher.clean_game_dir(fake_game_dir)
                self.assertIn("winhttp.dll", removed)
                self.assertFalse((fake_game_dir / "winhttp.dll").exists())

                # 7. Verify artwork preview does NOT leak `_preview_*` keys or non-image file contents
                r_prev = requests.get(f"{base_url}/api/artwork-preview?title=Sample+Title", timeout=5)
                self.assertEqual(r_prev.status_code, 200)
                self.assertFalse(any(k.startswith("_preview_") for k in ctx.storage.settings.game_overrides))

                st_alpha = requests.get(f"{base_url}/api/state", timeout=5).json()
                self.assertEqual(st_alpha["system"]["version"], __version__)
                self.assertEqual(__version__, "0.2.0-beta")
                r_i18n = requests.get(f"{base_url}/i18n.js", timeout=5)
                self.assertEqual(r_i18n.status_code, 200)
                self.assertIn("AT_I18N", r_i18n.text)
                self.assertIn("日本語", r_i18n.text)
                r_css = requests.get(f"{base_url}/app.css", timeout=5)
                self.assertEqual(r_css.status_code, 200)
                self.assertTrue(r_css.headers["Content-Type"].startswith("text/css"))
                self.assertIn(".bg-dark-surface-container-low", r_css.text)
                page = requests.get(f"{base_url}/", timeout=5).text
                self.assertIn('href="/app.css"', page)
                self.assertNotIn("cdn.tailwindcss.com", page)

                secret_txt = tmp / "secret.txt"
                secret_txt.write_text("TOP_SECRET_DATA", encoding="utf-8")
                r_sec = requests.get(
                    f"{base_url}/api/artwork-preview",
                    params={"path": str(secret_txt), "title": "Fallback"},
                    timeout=5,
                )
                self.assertEqual(r_sec.status_code, 200)
                self.assertNotIn(b"TOP_SECRET_DATA", r_sec.content)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_bepinex_console_auto_sanitization_on_install_and_toggle(self) -> None:
        """Verifies automatic BepInEx console window suppression (`Enabled = false`) and `LogLevels = None` repair."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            fake_dir = tmp / "CoopSample"
            fake_dir.mkdir()
            fake_exe = fake_dir / "CoopSample.exe"
            fake_exe.write_bytes(b"MZ" + b"\x00" * 128)

            ctx = BackendContext()
            ctx.storage.config_path = tmp / "settings.json"
            ctx.storage.settings.data_dir = str(tmp / "atdata")
            ctx.storage.ensure_base_dirs()

            srv, base_url = start_api_server(ctx, host="127.0.0.1", port=0, background=True)
            try:
                auth_headers = {"X-AT-Token": ctx.api_token}
                r_add = requests.post(
                    f"{base_url}/api/games/add",
                    headers=auth_headers,
                    json={
                        "mode": "local",
                        "name": "A.C.M.E.",
                        "exe_path": str(fake_exe),
                        "install_dir": str(fake_dir),
                    },
                    timeout=10,
                )
                self.assertEqual(r_add.status_code, 200, r_add.text)
                slug = r_add.json()["added_slug"]
                self.assertEqual(slug, "acme")

                bep_zip = tmp / "BepInEx-BepInExPack-5.4.2305.zip"
                with zipfile.ZipFile(bep_zip, "w") as zf:
                    zf.writestr(
                        "manifest.json",
                        json.dumps({"name": "BepInExPack", "author": "BepInEx", "version_number": "5.4.2305"}),
                    )
                    zf.writestr("BepInExPack/winhttp.dll", b"DOORSTOP_DLL")
                    zf.writestr("BepInExPack/.doorstop_version", "4.0.0\n")
                    zf.writestr("BepInExPack/BepInEx/core/BepInEx.Preloader.dll", b"PRELOADER")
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

                r_inst = requests.post(
                    f"{base_url}/api/mods/install-local",
                    headers=auth_headers,
                    json={"game": slug, "file_path": str(bep_zip)},
                    timeout=10,
                )
                self.assertEqual(r_inst.status_code, 200, r_inst.text)

                cfg_path = ctx.storage.profile_dir(slug, "Default") / "BepInEx" / "config" / "BepInEx.cfg"
                cfg_txt = cfg_path.read_text(encoding="utf-8")
                self.assertIn("Enabled = false", cfg_txt)
                self.assertIn("LogLevels = Fatal, Error, Warning, Message, Info", cfg_txt)
                self.assertNotIn("LogLevels = None", cfg_txt)

                r_upd = requests.post(
                    f"{base_url}/api/games/update",
                    headers=auth_headers,
                    json={"slug": slug, "bepinex_console": True},
                    timeout=5,
                )
                self.assertEqual(r_upd.status_code, 200)
                cfg_txt_on = cfg_path.read_text(encoding="utf-8")
                self.assertIn("Enabled = true", cfg_txt_on)
                self.assertIn("PreventClose = true", cfg_txt_on)
                self.assertIn("LogLevels = Fatal, Error, Warning, Message, Info", cfg_txt_on)
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
