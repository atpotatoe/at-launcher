"""Phase 7: more games, especially Nexus games that aren't on Thunderstore.

7.1 covers the games AT Launcher already knows: the right loader for each, Nexus files laid out like each
loader expects, and Nexus links for built-in and other games.
"""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import Any, Optional
from unittest import mock

from atlauncher_shared.loaders import get_loader, other_loader_name
from atlauncher_shared.nexus_api import EventLog, NexusController
from atlauncher_shared.sources.nexus import NEXUS_API, NexusApiError, NexusAuthRequired, NexusSource, suggest_nexus_game

KEY = "test-key-0123456789"
# A slice of Nexus's /v1/games.json (IGameListEntry), names and mod counts as listed on Nexus
NEXUS_GAMES = [
    {"id": 1, "domain_name": "ultrakill", "name": "ULTRAKILL", "mods": 175, "downloads": 174935},
    {"id": 2, "domain_name": "repo", "name": "R.E.P.O.", "mods": 169, "downloads": 593362},
    {"id": 3, "domain_name": "howtofish", "name": "How to Fish", "mods": 135, "downloads": 244926},
    {"id": 4, "domain_name": "contentwarning", "name": "Content Warning", "mods": 14, "downloads": 31813},
    {"id": 5, "domain_name": "hades", "name": "Hades", "mods": 214, "downloads": 1297478},
    {"id": 6, "domain_name": "hades2", "name": "Hades II", "mods": 107, "downloads": 330437},
    {"id": 7, "domain_name": "balatro", "name": "Balatro", "mods": 839, "downloads": 1264545},
    {"id": 8, "domain_name": "valheim", "name": "Valheim", "mods": 3671, "downloads": 29587127},
    {"id": 9, "domain_name": "emptygame", "name": "Empty Game", "mods": 0, "downloads": 0},
    {"id": 10, "domain_name": "twinone", "name": "Twin", "mods": 3, "downloads": 1},
    {"id": 11, "domain_name": "twintwo", "name": "TWIN", "mods": 4, "downloads": 1},
    {"id": 12, "domain_name": "bonelab", "name": "BONELAB", "mods": 1490, "downloads": 9000000},
]


def _zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _catalogs():
    from atlauncher_app.games_catalog import get_catalog_and_custom_games
    from windows.atlauncher_win.games_catalog import get_catalog_and_custom_games as win_catalog

    return (get_catalog_and_custom_games, win_catalog)


class _ProfileCase(unittest.TestCase):
    """A throwaway Linux-app storage with one profile for `slug`."""

    slug = "schedule-i"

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
        self.storage.create_profile(self.slug, "Default")
        self.pdir = self.storage.profile_dir(self.slug, "Default")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def install_zip(self, full_name: str, entries: dict[str, bytes], loader_id: str):
        """Install an archive the way a Thunderstore or Nexus download is installed."""
        path = self.tmp / "dl" / f"{full_name}.zip"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_zip(entries))
        mods = self.installer._install_zip_into_profile(
            game_slug=self.slug, profile_name="Default", zip_path=path, full_name=full_name, name=full_name,
            author="tester", version="1.0.0", loader_id=loader_id,
        )
        return next(m for m in mods if m.full_name == full_name)


class LoaderFixTests(_ProfileCase):
    def test_schedule_i_and_bonelab_are_melonloader_games_in_both_apps(self) -> None:
        for catalog in _catalogs():
            games = {g.slug: g for g in catalog([])}
            for slug in ("schedule-i", "bonelab"):
                self.assertEqual((games[slug].mod_loader, games[slug].bepinex_pack_name), ("melonloader", ""), slug)
                self.assertTrue(games[slug].has_thunderstore)  # Their Thunderstore mods stay available
            # A game saved before the fix (its folder, say) moves to MelonLoader too...
            saved = catalog([{"slug": "schedule-i", "name": "Schedule I", "mod_loader": "bepinex",
                              "bepinex_pack_name": "BepInEx-BepInExPack"}])
            self.assertEqual({g.slug: g for g in saved}["schedule-i"].mod_loader, "melonloader")
            # ...unless the user picked BepInEx themselves
            picked = catalog([{"slug": "schedule-i", "name": "Schedule I", "mod_loader": "bepinex", "mod_loader_custom": True}])
            self.assertEqual({g.slug: g for g in picked}["schedule-i"].mod_loader, "bepinex")

    def test_thunderstore_melonloader_package_is_installed_as_the_runtime(self) -> None:
        # The layout of Thunderstore's LavaGang-MelonLoader 0.7.3 package, which Schedule I and BONELAB mods depend on
        mod = self.install_zip("LavaGang-MelonLoader", {
            "README.md": b"# MelonLoader",
            "icon.png": b"png",
            "manifest.json": b'{"name": "MelonLoader", "version_number": "0.7.3", "dependencies": []}',
            "version.dll": b"MZ proxy",
            "MelonLoader/net6/MelonLoader.dll": b"net6",
            "MelonLoader/net35/MelonLoader.dll": b"net35",
            "MelonLoader/Dependencies/CompatibilityLayers/Stress_Level_Zero_Il2Cpp.dll": b"layer",
        }, loader_id="melonloader")
        self.assertTrue(mod.is_bepinex_pack)  # Marked as the loader's runtime
        self.assertEqual(mod.installed_files, [
            "melonloader/MelonLoader/Dependencies/CompatibilityLayers/Stress_Level_Zero_Il2Cpp.dll",
            "melonloader/MelonLoader/net35/MelonLoader.dll",
            "melonloader/MelonLoader/net6/MelonLoader.dll",
            "melonloader/version.dll",
        ])
        loader = get_loader("melonloader")
        self.assertTrue(loader.is_runtime_ready(self.pdir))  # So no second copy is fetched from GitHub
        self.assertEqual(loader.runtime_ref[1], mod.full_name)

        # A Thunderstore mod for the game lands where MelonLoader reads it
        tacos = self.install_zip("taco1234-Tacos_Minimap", {
            "manifest.json": b"{}", "icon.png": b"png", "README.md": b"r", "Mods/TacosMinimap.dll": b"dll",
        }, loader_id="melonloader")
        self.assertEqual(tacos.installed_files, ["melonloader/Mods/TacosMinimap.dll"])

    def test_mods_installed_for_another_loader_are_named(self) -> None:
        self.assertEqual(other_loader_name("", "melonloader"), "BepInEx")  # Empty: saved before loaders existed
        self.assertEqual(other_loader_name("bepinex", "melonloader"), "BepInEx")
        self.assertEqual(other_loader_name("melonloader", "bepinex"), "MelonLoader")
        self.assertEqual(other_loader_name("hk_api", "melonloader"), get_loader("hk_api").display_name)
        self.assertEqual(other_loader_name("", "bepinex"), "")
        self.assertEqual(other_loader_name("bepinex", "bepinex_il2cpp"), "")  # Same file layout
        self.assertEqual(other_loader_name("melonloader", "melonloader"), "")


class LoaderSwitchMigrationTests(_ProfileCase):
    """A game launched modded with BepInEx whose built-in loader then becomes MelonLoader (Schedule I, BONELAB)."""

    slug = "schedule-i-test"

    def test_doorstop_leftovers_go_and_vanilla_is_the_original_game(self) -> None:
        import hashlib

        from atlauncher_app.core.launcher import GameLauncher
        from atlauncher_app.core.system_detect import detect_system
        from atlauncher_app.models import GameDef
        from tests.test_shared_melonloader import RELEASES, _make_game_dir

        game_dir = _make_game_dir(self.tmp)
        snapshot = lambda: {  # noqa: E731
            p.relative_to(game_dir).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(game_dir.rglob("*")) if p.is_file()
        }
        original = snapshot()
        self.storage.settings.steam_executable = "/bin/true"  # Stands in for Steam
        game = GameDef(slug=self.slug, name="Schedule I (test)", steam_appid="3164500", mod_loader="bepinex", exe_names=["Slime.exe"])
        game.detected_install_dir = str(game_dir)
        launcher = GameLauncher(detect_system(), self.storage)

        # Before the fix: a modded launch with BepInEx puts Doorstop in the game folder
        pack = self.install_zip("BepInEx-BepInExPack", {
            "BepInExPack/BepInEx/core/BepInEx.Preloader.dll": b"preloader",
            "BepInExPack/winhttp.dll": b"MZ doorstop",
            "BepInExPack/doorstop_config.ini": b"[UnityDoorstop]\nenabled=true\ntargetAssembly=x\n",
        }, loader_id="bepinex")
        self.assertTrue(pack.is_bepinex_pack)
        res = launcher.launch(game, "Default", modded=True)
        self.assertTrue(res.ok, res.message)
        res.process.wait(timeout=10)
        self.assertTrue((game_dir / "winhttp.dll").is_file())

        # After the fix the game uses MelonLoader: its runtime arrives, the old pack is flagged
        game.mod_loader = "melonloader"
        zpath = self.tmp / "ml.zip"
        zpath.write_bytes(RELEASES["x64"])
        self.installer._install_zip_into_profile(
            game_slug=self.slug, profile_name="Default", zip_path=zpath, full_name="LavaGang-MelonLoader", name="MelonLoader",
            author="LavaGang", version="0.7.3", loader_id="melonloader", source="melonloader",
        )
        self.assertEqual(other_loader_name(pack.loader, game.mod_loader), "BepInEx")
        logs: list[str] = []
        res = launcher.launch(game, "Default", modded=True, log_cb=logs.append)
        self.assertTrue(res.ok, res.message)
        res.process.wait(timeout=10)
        self.assertTrue(any("Doorstop (BepInEx) quitados" in line for line in logs), logs)
        for leftover in ("winhttp.dll", "doorstop_config.ini", ".atlauncher_deployed.json"):
            self.assertFalse((game_dir / leftover).exists(), leftover)
        self.assertTrue((game_dir / "version.dll").read_bytes().startswith(b"MZ"))  # MelonLoader's proxy

        # Vanilla: exactly the game as it was before AT Launcher touched it
        res = launcher.launch(game, "Default", modded=False)
        self.assertTrue(res.ok, res.message)
        res.process.wait(timeout=10)
        self.assertEqual(snapshot(), original)


class NexusBepInExLayoutTests(_ProfileCase):
    """Nexus mods for BepInEx games aren't Thunderstore packages: they come as a bare .dll, a game-folder layout,
    or either one inside a wrapper folder named after the mod."""

    slug = "ultrakill"

    def files(self, entries: dict[str, bytes], name: str = "Nexus-123") -> list[str]:
        return self.install_zip(name, entries, loader_id="bepinex").installed_files

    def test_common_nexus_layouts_land_in_the_profile(self) -> None:
        self.assertEqual(self.files({"CoolMod.dll": b"x", "readme.txt": b"r"}, "A"),
                         ["BepInEx/plugins/A/CoolMod.dll", "BepInEx/plugins/A/readme.txt"])
        self.assertEqual(self.files({"BepInEx/plugins/Cool/Cool.dll": b"x", "BepInEx/config/cool.cfg": b"c"}, "B"),
                         ["BepInEx/config/cool.cfg", "BepInEx/plugins/B/Cool/Cool.dll"])
        self.assertEqual(self.files({"plugins/Cool.dll": b"x", "patchers/CoolPatch.dll": b"p"}, "C"),
                         ["BepInEx/patchers/C/CoolPatch.dll", "BepInEx/plugins/C/Cool.dll"])

    def test_wrapper_folders_are_stripped(self) -> None:
        self.assertEqual(self.files({
            "CoolMod-1.2/BepInEx/plugins/Cool.dll": b"x",
            "CoolMod-1.2/BepInEx/config/cool.cfg": b"c",
            "CoolMod-1.2/BepInEx/patchers/CoolPatch.dll": b"p",
            "README.txt": b"next to the wrapper",
        }, "D"), ["BepInEx/config/cool.cfg", "BepInEx/patchers/D/CoolPatch.dll", "BepInEx/plugins/D/Cool.dll"])
        # Two folders deep, the game's own name first
        self.assertEqual(self.files({"ULTRAKILL/CoolMod/BepInEx/plugins/Cool.dll": b"x"}, "E"),
                         ["BepInEx/plugins/E/Cool.dll"])
        # plugins/ and config/ inside a wrapper, with a loose readme in it
        self.assertEqual(self.files({"Cool v2/plugins/Cool.dll": b"x", "Cool v2/config/cool.cfg": b"c", "Cool v2/notes.txt": b"n"}, "F"),
                         ["BepInEx/config/cool.cfg", "BepInEx/plugins/F/Cool.dll", "BepInEx/plugins/F/notes.txt"])

    def test_folders_that_are_not_wrappers_are_kept(self) -> None:
        # A plugin with its own asset folder: BepInEx loads plugins from subfolders, so it stays as it is
        self.assertEqual(self.files({"CoolMod/Cool.dll": b"x", "CoolMod/assets/a.bundle": b"a"}, "G"),
                         ["BepInEx/plugins/G/CoolMod/Cool.dll", "BepInEx/plugins/G/CoolMod/assets/a.bundle"])
        # Two top folders: nothing to strip
        self.assertEqual(self.files({"One/BepInEx/plugins/a.dll": b"a", "Two/BepInEx/plugins/b.dll": b"b"}, "H"),
                         ["BepInEx/plugins/H/One/BepInEx/plugins/a.dll", "BepInEx/plugins/H/Two/BepInEx/plugins/b.dll"])
        # A Thunderstore package keeps r2modman's layout even when its files sit in one folder
        self.assertEqual(self.files({"manifest.json": b"{}", "icon.png": b"i", "Pack/plugins/a.dll": b"a"}, "I"),
                         ["BepInEx/plugins/I/Pack/plugins/a.dll"])

    def test_wrapped_bepinexpack_is_still_the_runtime(self) -> None:
        pack = self.install_zip("Nexus-BepInExPack", {
            "BepInExPack/BepInEx/core/BepInEx.Preloader.dll": b"pre",
            "BepInExPack/winhttp.dll": b"shim",
            "BepInExPack/doorstop_config.ini": b"[General]",
        }, loader_id="bepinex")
        self.assertTrue(pack.is_bepinex_pack)
        self.assertEqual(pack.installed_files, ["BepInEx/core/BepInEx.Preloader.dll", "doorstop_config.ini", "winhttp.dll"])

    def test_unsafe_paths_are_skipped_inside_wrappers(self) -> None:
        self.assertEqual(self.files({"Wrap/BepInEx/plugins/ok.dll": b"ok", "Wrap/../../evil.dll": b"no"}, "J"),
                         ["BepInEx/plugins/J/ok.dll"])


class _Resp:
    def __init__(self, data: Any, status: int = 200) -> None:
        self._data, self.status_code, self.headers = data, status, {}

    def json(self) -> Any:
        return self._data


class _FakeNexusGames:
    """api.nexusmods.com: validating a key and the list of games."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.offline = False

    def get(self, url: str, params: Optional[dict] = None, headers: Optional[dict] = None, **_: Any) -> _Resp:
        import requests

        self.calls.append(url)
        if self.offline:
            raise requests.ConnectionError("offline")
        if (headers or {}).get("apikey") != KEY:
            return _Resp({"message": "Please provide a valid API Key"}, 401)
        path = url[len(NEXUS_API):]
        if path == "/v1/users/validate.json":
            return _Resp({"user_id": 7, "name": "Tester", "is_premium": False, "is_supporter": False, "profile_url": ""})
        if path == "/v1/games.json":
            return _Resp(NEXUS_GAMES)
        return _Resp({"message": "unknown"}, 404)


class _Store:
    def __init__(self, key: Optional[str] = KEY) -> None:
        self.key = key

    def get_key(self) -> Optional[str]:
        return self.key


class _G:
    def __init__(self, slug: str, name: str, ts: bool = True, nexus_domain: str = "", folder: str = "") -> None:
        self.slug, self.name, self.has_thunderstore, self.nexus_domain, self.steam_folder_name = slug, name, ts, nexus_domain, folder


class SharedRuntimeFilesTests(_ProfileCase):
    """Nexus mods that bundle BepInEx, and BepInEx itself uploaded to Nexus, put the same files in the profile
    as its BepInExPack: uninstalling either one must leave what the other still needs."""

    slug = "lethal-company"
    PACK = {
        "BepInExPack/BepInEx/core/BepInEx.Preloader.dll": b"preloader",
        "BepInExPack/BepInEx/core/BepInEx.dll": b"bepinex",
        "BepInExPack/winhttp.dll": b"MZ doorstop",
        "BepInExPack/doorstop_config.ini": b"[UnityDoorstop]\nenabled=true\n",
    }
    BUNDLE = {  # Shaped like a real Lethal Company upload: an installer around a copy of BepInEx plus the mod
        "Install-Patch.ps1": b"script",
        "Patch Files/BepInEx/core/BepInEx.Preloader.dll": b"preloader",
        "Patch Files/BepInEx/core/BepInEx.dll": b"bepinex",
        "Patch Files/winhttp.dll": b"MZ doorstop",
        "Patch Files/BepInEx/plugins/BangYou/BangYou.dll": b"the mod",
    }

    def test_uninstalling_a_mod_that_bundles_bepinex_keeps_the_pack(self) -> None:
        self.install_zip("BepInEx-BepInExPack", self.PACK, loader_id="bepinex")
        bundle = self.install_zip("Nexus-318", self.BUNDLE, loader_id="bepinex")
        self.assertIn("BepInEx/plugins/BangYou/BangYou.dll", bundle.installed_files)
        self.installer.uninstall_mod(self.slug, "Default", "Nexus-318")
        for rel in ("BepInEx/core/BepInEx.Preloader.dll", "BepInEx/core/BepInEx.dll", "winhttp.dll", "doorstop_config.ini"):
            self.assertTrue((self.pdir / rel).is_file(), rel)
        self.assertFalse((self.pdir / "BepInEx/plugins/BangYou/BangYou.dll").exists())
        self.assertTrue(get_loader("bepinex").is_runtime_ready(self.pdir))

    def test_uninstalling_the_pack_keeps_files_the_other_copy_still_lists(self) -> None:
        self.install_zip("BepInEx-BepInExPack", self.PACK, loader_id="bepinex")
        self.install_zip("Nexus-42", self.PACK, loader_id="bepinex")  # BepInEx itself, from Nexus
        self.installer.uninstall_mod(self.slug, "Default", "BepInEx-BepInExPack")
        self.assertTrue((self.pdir / "BepInEx/core/BepInEx.Preloader.dll").is_file())
        self.installer.uninstall_mod(self.slug, "Default", "Nexus-42")  # The last copy: now it goes
        self.assertFalse((self.pdir / "BepInEx/core/BepInEx.Preloader.dll").exists())


class NexusSuggestionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.web = _FakeNexusGames()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def source(self, key: Optional[str] = KEY) -> NexusSource:
        return NexusSource(self.web, self.tmp / "cache", self.tmp / "dl", key_fn=lambda: key)  # type: ignore[arg-type]

    def games(self) -> list[dict[str, Any]]:
        return self.source().games_index()

    def test_titles_match_exactly_ignoring_case_and_punctuation(self) -> None:
        games = self.games()
        self.assertEqual(suggest_nexus_game(games, ["R.E.P.O."])["domain"], "repo")
        self.assertEqual(suggest_nexus_game(games, ["ULTRAKILL"]), {"domain": "ultrakill", "name": "ULTRAKILL", "mods": 175})
        self.assertEqual(suggest_nexus_game(games, ["how to fish"])["domain"], "howtofish")
        self.assertEqual(suggest_nexus_game(games, ["Hades"])["domain"], "hades")  # Never Hades II
        self.assertEqual(suggest_nexus_game(games, ["Hades II"])["domain"], "hades2")
        self.assertEqual(suggest_nexus_game(games, ["Custom Name", "Content Warning"])["domain"], "contentwarning")  # The Steam folder name
        self.assertIsNone(suggest_nexus_game(games, ["Hollow"]))  # No partial matches
        self.assertIsNone(suggest_nexus_game(games, ["Twin"]))  # Two Nexus games: don't guess
        self.assertIsNone(suggest_nexus_game(games, ["Balatro"]))  # Its mods need Steamodded/Lovely
        self.assertIsNone(suggest_nexus_game(games, ["BONELAB"]))  # Mostly SDK content for the game's own folder
        self.assertIsNone(suggest_nexus_game(games, ["Empty Game"]))  # Nothing to install
        self.assertIsNone(suggest_nexus_game(games, ["", "™"]))

    def test_game_list_is_fetched_once_a_week_and_kept_on_disk(self) -> None:
        self.assertEqual(len(self.games()), len(NEXUS_GAMES))
        src = self.source()
        src.games_index()
        self.assertEqual(len(self.web.calls), 1)  # The second source read the disk copy
        # A week later Nexus is asked again; offline, the old copy is still used
        path = self.tmp / "cache" / "_games.json"
        data = json.loads(path.read_text())
        data["fetched_at"] -= 8 * 86400
        path.write_text(json.dumps(data))
        self.web.offline = True
        self.assertEqual(len(self.source().games_index()), len(NEXUS_GAMES))
        self.assertEqual(len(self.web.calls), 2)
        # No copy and no connection: an error, not an empty list that would look like "no match"
        path.unlink()
        with self.assertRaises(NexusApiError):
            self.source().games_index()
        with self.assertRaises(NexusAuthRequired):
            NexusSource(self.web, self.tmp / "other", self.tmp / "dl").games_index()  # type: ignore[arg-type]

    def controller(self, games: list[_G], entries: Optional[dict[str, dict]] = None, key: Optional[str] = KEY) -> NexusController:
        return NexusController(
            _Store(key), self.source(key), None, lambda: games, EventLog(),  # type: ignore[arg-type]
            entry_fn=lambda slug: (entries or {}).get(slug, {}),
        )

    def test_suggested_only_for_unlinked_games_whose_loader_was_chosen(self) -> None:
        games = [
            _G("ultrakill", "ULTRAKILL"),  # Found in the Steam library through its Thunderstore community
            _G("valheim", "Valheim", nexus_domain="valheim"),  # Already linked
            _G("repo", "R.E.P.O."),  # The user said "No vincular"
            _G("how-to-fish", "How to Fish", ts=False),  # Custom game, loader left at the default guess
            _G("hades", "Hades", ts=False),  # Custom game where the user picked a loader
        ]
        entries = {"repo": {"nexus_domain": "", "nexus_domain_custom": True}, "hades": {"mod_loader": "bepinex", "mod_loader_custom": True}}
        ctrl = self.controller(games, entries)
        self.assertEqual(ctrl.suggestion("ultrakill")["domain"], "ultrakill")
        self.assertIsNone(ctrl.suggestion("valheim"))
        self.assertIsNone(ctrl.suggestion("repo"))
        self.assertIsNone(ctrl.suggestion("how-to-fish"))
        self.assertEqual(ctrl.suggestion("hades")["domain"], "hades")
        self.assertIsNone(ctrl.suggestion("not-a-game"))
        # Not connected: nothing is asked
        calls = len(self.web.calls)
        self.assertIsNone(self.controller(games, entries, key=None).suggestion("ultrakill"))
        self.assertEqual(len(self.web.calls), calls)

    def test_nexus_unreachable_means_no_suggestion(self) -> None:
        self.web.offline = True
        self.assertIsNone(self.controller([_G("ultrakill", "ULTRAKILL")]).suggestion("ultrakill"))


class SuggestionRouteTests(unittest.TestCase):
    def test_route_suggests_and_no_vincular_sticks(self) -> None:
        import urllib.error
        import urllib.request

        from atlauncher_app.server import BackendContext, start_api_server

        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "cfg" / "atlauncher" / "settings.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text(json.dumps({"data_dir": str(Path(d) / "data"), "migrated_tuxmodman": True}), encoding="utf-8")
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(Path(d) / "cfg")}), \
                    mock.patch("atlauncher_shared.nexus_auth.NexusKeyStore.__init__.__defaults__", (None, 3.0)):
                ctx = BackendContext()
            ctx.nexus.source.session = _FakeNexusGames()  # type: ignore[assignment]
            srv, url = start_api_server(ctx, port=0)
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

                # Content Warning is built in, with Thunderstore and no Nexus link
                self.assertEqual(call("/api/nexus/suggestion?game=content-warning")[1], {"suggestion": None})  # Not connected
                self.assertEqual(call("/api/nexus/account", {"api_key": KEY})[0], 200)
                sug = call("/api/nexus/suggestion?game=content-warning")[1]["suggestion"]
                self.assertEqual((sug["domain"], sug["mods"]), ("contentwarning", 14))
                self.assertIsNone(call("/api/nexus/suggestion?game=valheim")[1]["suggestion"])  # Linked in the catalog
                self.assertIsNone(call("/api/nexus/suggestion?game=balatro")[1]["suggestion"])
                self.assertIsNone(call("/api/nexus/suggestion?game=bonelab")[1]["suggestion"])  # Not re-offered
                # "No vincular" saves an empty domain, and the suggestion doesn't come back
                self.assertEqual(call("/api/games/update", {"slug": "content-warning", "nexus_domain": ""})[0], 200)
                self.assertIsNone(call("/api/nexus/suggestion?game=content-warning")[1]["suggestion"])
                # Linking it: the game gets Nexus as a source
                self.assertEqual(call("/api/games/update", {"slug": "content-warning", "nexus_domain": "contentwarning"})[0], 200)
                self.assertEqual(ctx.get_game("content-warning").online_sources, ["thunderstore", "nexus"])
            finally:
                srv.shutdown()
                srv.server_close()


class BuiltinNexusDomainTests(unittest.TestCase):
    def test_builtin_games_link_their_nexus_pages_in_both_apps(self) -> None:
        expected = {
            "lethal-company": "lethalcompany", "valheim": "valheim", "peak": "peak", "cult-of-the-lamb": "cultofthelamb",
            "hollow-knight-silksong": "hollowknightsilksong", "schedule-i": "schedule1",
            "hollow-knight": "hollowknight", "slime-rancher": "slimerancher", "slime-rancher-2": "slimerancher2",
        }
        for catalog in _catalogs():
            games = {g.slug: g for g in catalog([])}
            self.assertEqual({s: g.nexus_domain for s, g in games.items() if g.nexus_domain}, expected)
            self.assertEqual(games["valheim"].online_sources, ["thunderstore", "nexus"])
            # Not linked: their Nexus mods need a loader AT Launcher doesn't have (or isn't the game's)
            # BONELAB: its Nexus files are mostly SDK content (avatars, maps) for the game's own Mods folder
            for slug in ("balatro", "subnautica", "webfishing", "bonelab"):
                self.assertEqual(games[slug].nexus_domain, "", slug)


class InstalledModsRouteTests(unittest.TestCase):
    def test_list_flags_mods_installed_for_the_old_loader(self) -> None:
        import urllib.request

        from atlauncher_app.models import InstalledMod
        from atlauncher_app.server import BackendContext, start_api_server

        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "cfg" / "atlauncher" / "settings.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text(json.dumps({"data_dir": str(Path(d) / "data"), "migrated_tuxmodman": True}), encoding="utf-8")
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(Path(d) / "cfg")}):
                ctx = BackendContext()
            ctx.storage.create_profile("schedule-i", "Default")
            ctx.storage.save_installed_mods("schedule-i", "Default", [
                InstalledMod(full_name="Old-BepInExMod", name="Old", author="a", version="1.0", loader=""),
                InstalledMod(full_name="New-MelonMod", name="New", author="a", version="1.0", loader="melonloader"),
            ])
            srv, url = start_api_server(ctx, port=0)
            try:
                req = urllib.request.Request(url + "/api/mods?game=schedule-i", headers={"X-AT-Token": ctx.api_token})
                with urllib.request.urlopen(req, timeout=60) as r:
                    mods = {m["full_name"]: m for m in json.loads(r.read())["mods"]}
            finally:
                srv.shutdown()
                srv.server_close()
        self.assertEqual(mods["Old-BepInExMod"]["other_loader"], "BepInEx")
        self.assertEqual(mods["New-MelonMod"]["other_loader"], "")


if __name__ == "__main__":
    unittest.main()
