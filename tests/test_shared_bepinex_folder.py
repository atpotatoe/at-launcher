"""The game folder's own BepInEx, and the link to the profile's one that some IL2CPP mods need."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from atlauncher_shared.bepinex_folder import has_own_bepinex, link_profile_folder, unlink_profile_folder
from atlauncher_shared.loaders import get_loader

INI = (
    "[General]\nenabled = true\ntarget_assembly = BepInEx\\core\\BepInEx.Unity.IL2CPP.dll\n\n"
    "[Il2Cpp]\ncoreclr_path = dotnet\\coreclr.dll\ncorlib_dir = dotnet\n"
)
IL2CPP_PACK = {
    "winhttp.dll": b"MZ profile",
    "doorstop_config.ini": INI.encode(),
    ".doorstop_version": b"4.3.0",
    "changelog.txt": b"x",
    "dotnet/coreclr.dll": b"MZ",
    "BepInEx/core/BepInEx.Unity.IL2CPP.dll": b"MZ",
    "BepInEx/core/BepInEx.Core.dll": b"MZ",
}


def _own_bepinex(game_dir: Path) -> None:
    (game_dir / "BepInEx" / "core").mkdir(parents=True)
    (game_dir / "BepInEx" / "core" / "BepInEx.Unity.IL2CPP.dll").write_bytes(b"MZ own")
    (game_dir / "winhttp.dll").write_bytes(b"MZ own")
    (game_dir / "doorstop_config.ini").write_text(INI, encoding="utf-8")


def _enabled(game_dir: Path) -> str:
    text = (game_dir / "doorstop_config.ini").read_text(encoding="utf-8")
    return next(ln.split("=", 1)[1].strip() for ln in text.splitlines() if ln.startswith("enabled"))


class PackDetectionTests(unittest.TestCase):
    def test_every_bepinex_download_is_the_loader_itself(self) -> None:
        for core in ("BepInEx.Preloader.dll", "BepInEx.Unity.Mono.Preloader.dll", "BepInEx.Unity.IL2CPP.dll"):
            loader = get_loader("bepinex_il2cpp")
            names = ["winhttp.dll", "doorstop_config.ini", f"BepInEx/core/{core}"]
            self.assertEqual(loader.detect_runtime_archive("Local-BepInEx", names), (True, ""), core)
            wrapped = ["Wrap/" + n for n in names]
            self.assertEqual(loader.detect_runtime_archive("Local-BepInEx", wrapped), (True, "Wrap/"), core)

    def test_a_plain_mod_is_not(self) -> None:
        for names in (["MyMod.dll"], ["BepInEx/plugins/MyMod.dll"], ["BepInEx/core/BepInEx.Core.dll", "winhttp.dll"]):
            self.assertFalse(get_loader("bepinex_il2cpp").detect_runtime_archive("Local-MyMod", names)[0], names)


class ModelPlacementTests(unittest.TestCase):
    def test_vrm_models_go_where_the_models_loader_reads_them(self) -> None:
        loader = get_loader("bepinex_il2cpp")
        cases = {
            "Girl.vrmmod": "BepInEx/plugins/models/all/Girl.vrmmod",
            "Girl/Girl.VRMMOD": "BepInEx/plugins/models/all/Girl.VRMMOD",
            "BepInEx/plugins/models/player/Girl.vrmmod": "BepInEx/plugins/models/player/Girl.vrmmod",
            "models/Mila/Girl.vrmmod": "BepInEx/plugins/models/mila/Girl.vrmmod",
            "Mod.dll": "BepInEx/plugins/Local-Girl/Mod.dll",
        }
        for member, expected in cases.items():
            self.assertEqual(loader.map_archive_member(member, "Local-Girl", False, "").as_posix(), expected, member)


@unittest.skipIf(sys.platform == "win32", "Windows uses junctions")
class LinkTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.root = tmp / "profiles"
        self.game = tmp / "Game"
        self.game.mkdir()
        self.a, self.b = self.root / "g" / "A", self.root / "g" / "B"
        for p in (self.a, self.b):
            (p / "BepInEx" / "interop").mkdir(parents=True)
            (p / "BepInEx" / "interop" / "x.dll").write_bytes(p.name.encode())

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_follows_the_profile_and_goes_away_without_touching_it(self) -> None:
        self.assertEqual(link_profile_folder(self.game, self.a, self.root), "linked")
        self.assertEqual((self.game / "BepInEx" / "interop" / "x.dll").read_bytes(), b"A")
        self.assertFalse(has_own_bepinex(self.game))
        self.assertEqual(link_profile_folder(self.game, self.b, self.root), "linked")
        self.assertEqual((self.game / "BepInEx" / "interop" / "x.dll").read_bytes(), b"B")
        self.assertTrue(unlink_profile_folder(self.game, self.root))
        self.assertFalse(os.path.lexists(self.game / "BepInEx"))
        self.assertTrue((self.b / "BepInEx" / "interop" / "x.dll").is_file())

    def test_the_users_own_folder_or_link_is_left_alone(self) -> None:
        elsewhere = Path(self._tmp.name) / "elsewhere"
        elsewhere.mkdir()
        (self.game / "BepInEx").symlink_to(elsewhere)
        self.assertEqual(link_profile_folder(self.game, self.a, self.root), "occupied")
        self.assertFalse(unlink_profile_folder(self.game, self.root))
        (self.game / "BepInEx").unlink()
        _own_bepinex(self.game)
        self.assertEqual(link_profile_folder(self.game, self.a, self.root), "occupied")
        self.assertFalse(unlink_profile_folder(self.game, self.root))
        self.assertTrue(has_own_bepinex(self.game))


class LaunchTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            from atlauncher_app.core.installer import ModInstaller
            from atlauncher_app.core.launcher import GameLauncher
            from atlauncher_app.core.storage import StorageManager
            from atlauncher_app.core.system_detect import detect_system
            from atlauncher_app.core.thunderstore import ThunderstoreClient
            from atlauncher_app.models import GameDef
        except ImportError as exc:
            self.skipTest(str(exc))
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        cfg = self.tmp / "cfg" / "settings.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"data_dir": str(self.tmp / "data"), "migrated_tuxmodman": True}), encoding="utf-8")
        self.storage = StorageManager(detect_system(), config_path=cfg)
        self.storage.ensure_base_dirs()
        self.storage.settings.steam_executable = "/bin/true"
        self.launcher = GameLauncher(detect_system(), self.storage)
        self.installer = ModInstaller(self.storage, ThunderstoreClient(self.storage))
        self.game_dir = self.tmp / "MiSide"
        self.game_dir.mkdir()
        self.game = GameDef(slug="miside", name="MiSide", steam_appid="2527500", mod_loader="bepinex_il2cpp")
        self.game.detected_install_dir = str(self.game_dir)
        self.game.is_windows_game = True
        self.prefix = self.tmp / "compat"
        (self.prefix / "pfx").mkdir(parents=True)
        (self.prefix / "pfx" / "user.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")
        self.game.detected_compatdata_dir = str(self.prefix)
        self.storage.create_profile("miside", "Default")
        self.pdir = self.storage.profile_dir("miside", "Default")

    def tearDown(self) -> None:
        if hasattr(self, "_tmp"):
            self._tmp.cleanup()

    def _launch(self, modded: bool):
        res = self.launcher.launch(self.game, "Default", modded=modded)
        self.assertTrue(res.ok, res.message)
        res.process.wait(timeout=10)
        return res

    def _import(self, name: str, entries: dict[str, bytes]):
        path = self.tmp / name
        with zipfile.ZipFile(path, "w") as zf:
            for member, data in entries.items():
                zf.writestr(member, data)
        return self.installer.install_local_mod("miside", "Default", path, loader_id=self.game.mod_loader)[0]

    def test_imported_il2cpp_pack_launches_with_its_folder_reachable_from_the_game(self) -> None:
        pack = self._import("BepInEx-Unity.IL2CPP-win-x64-6.0.0-pre.2.zip", IL2CPP_PACK)
        self.assertTrue(pack.is_bepinex_pack)
        self.assertTrue((self.pdir / "dotnet" / "coreclr.dll").is_file())
        self._import("Girl.zip", {"Girl.vrmmod": b"model"})
        self._launch(modded=True)
        self.assertEqual((self.game_dir / "BepInEx" / "plugins" / "models" / "all" / "Girl.vrmmod").read_bytes(), b"model")
        self._launch(modded=False)
        self.assertFalse(os.path.lexists(self.game_dir / "BepInEx"))
        self.assertTrue((self.pdir / "BepInEx" / "core").is_dir())
        self._launch(modded=True)
        self.assertIn("BepInEx", self.launcher.clean_game_dir(self.game_dir, "miside"))
        self.assertEqual(list(self.game_dir.iterdir()), [])
        self.assertTrue((self.pdir / "BepInEx" / "core" / "BepInEx.Unity.IL2CPP.dll").is_file())

    def test_mod_folder_loader_switches_the_users_own_bepinex_on_and_off(self) -> None:
        _own_bepinex(self.game_dir)
        self.game.mod_loader = "folder:BepInEx/plugins/models/all"
        for modded, expected in ((True, "true"), (False, "false"), (True, "true")):
            self._launch(modded)
            self.assertEqual(_enabled(self.game_dir), expected)
        text = (self.game_dir / "doorstop_config.ini").read_text(encoding="utf-8")
        self.assertIn("target_assembly = BepInEx\\core\\BepInEx.Unity.IL2CPP.dll", text)  # Still its own
        self.assertIn('"winhttp"="native,builtin"', (self.prefix / "pfx" / "user.reg").read_text(encoding="utf-8"))

    def test_other_loaders_keep_a_stray_doorstop_off(self) -> None:
        _own_bepinex(self.game_dir)
        self.assertFalse(get_loader("melonloader").works_with_own_bepinex)

    def test_the_users_own_doorstop_files_come_back(self) -> None:
        _own_bepinex(self.game_dir)
        self._import("BepInEx.zip", IL2CPP_PACK)
        res = self._launch(modded=True)
        self.assertIn("carpeta BepInEx propia", res.message)
        self._launch(modded=True)
        self.assertEqual((self.game_dir / "winhttp.dll").read_bytes(), b"MZ profile")
        self.launcher.clean_game_dir(self.game_dir, "miside")
        self.assertEqual((self.game_dir / "winhttp.dll").read_bytes(), b"MZ own")
        self.assertEqual((self.game_dir / "doorstop_config.ini").read_text(encoding="utf-8"), INI)
        self.assertTrue(has_own_bepinex(self.game_dir))


if __name__ == "__main__":
    unittest.main()
