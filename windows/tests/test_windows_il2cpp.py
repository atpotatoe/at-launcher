"""Windows app: BepInEx IL2CPP games get the profile's .NET runtime, in the deployed ini and on the command line."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PACK_INI = (
    "[General]\r\nenabled = true\r\ntarget_assembly = BepInEx\\core\\BepInEx.Unity.IL2CPP.dll\r\n\r\n"
    "[Il2Cpp]\r\ncoreclr_path = dotnet\\coreclr.dll\r\ncorlib_dir = dotnet\r\n"
)


class WindowsIl2CppLaunchTests(unittest.TestCase):
    def setUp(self) -> None:
        from atlauncher_win.core.launcher import GameLauncher
        from atlauncher_win.core.storage import StorageManager
        from atlauncher_win.core.system_detect import detect_system
        from atlauncher_win.models import GameDef

        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        sys_info = detect_system(custom_steam_roots=[])
        sys_info.recommended_data_dir = str(tmp / "data")
        self.storage = StorageManager(sys_info, config_path=tmp / "cfg" / "settings.json")
        self.launcher = GameLauncher(sys_info, self.storage)
        self.game = GameDef(slug="papers-please", name="Papers, Please", steam_appid="239030", mod_loader="bepinex_il2cpp")
        self.game_dir = tmp / "PapersPlease"
        self.game_dir.mkdir()
        self.storage.create_profile(self.game.slug, "Default")
        self.pdir = self.storage.profile_dir(self.game.slug, "Default")
        core = self.pdir / "BepInEx" / "core"
        core.mkdir(parents=True)
        self.preloader = core / "BepInEx.Unity.IL2CPP.dll"
        self.preloader.write_bytes(b"MZ")
        (self.pdir / "dotnet").mkdir()
        (self.pdir / "dotnet" / "coreclr.dll").write_bytes(b"MZ")
        (self.pdir / "winhttp.dll").write_bytes(b"MZ")
        (self.pdir / "doorstop_config.ini").write_bytes(PACK_INI.encode())

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_mod_folder_loader_switches_the_users_own_bepinex_on_and_off(self) -> None:
        (self.game_dir / "BepInEx" / "core").mkdir(parents=True)
        (self.game_dir / "winhttp.dll").write_bytes(b"MZ own")
        ini = self.game_dir / "doorstop_config.ini"
        ini.write_bytes(PACK_INI.encode())
        self.game.mod_loader = "folder:BepInEx/plugins"
        self.game.detected_install_dir = str(self.game_dir)
        self.storage.settings.steam_executable = sys.executable  # Stands in for Steam: fails on its arguments
        for modded, expected in ((True, "enabled = true"), (False, "enabled = false"), (True, "enabled = true")):
            res = self.launcher.launch(self.game, "Default", modded=modded)
            self.assertTrue(res.ok, res.message)
            res.process.wait(timeout=10)
            self.assertIn(expected, ini.read_text(encoding="utf-8"))
        self.assertIn("target_assembly = BepInEx\\core", ini.read_text(encoding="utf-8"))

    def test_ini_and_arguments_name_the_profiles_dotnet(self) -> None:
        self.launcher.deploy_doorstop(self.game, "Default", self.game_dir, modded=True)
        ini = (self.game_dir / "doorstop_config.ini").read_text(encoding="utf-8")
        coreclr = str((self.pdir / "dotnet" / "coreclr.dll").resolve())
        corlib = str((self.pdir / "dotnet").resolve())
        self.assertIn(f"coreclr_path = {coreclr}", ini)
        self.assertIn(f"corlib_dir = {corlib}", ini)
        self.assertNotIn("coreclr_path = dotnet", ini)
        self.assertIn(f"target_assembly = {self.preloader.resolve()}", ini)

        args = self.launcher.build_doorstop_cli_args(modded=True, preloader=self.preloader, doorstop_major=4)
        self.assertEqual(args[args.index("--doorstop-clr-runtime-coreclr-path") + 1], coreclr)
        self.assertEqual(args[args.index("--doorstop-clr-corlib-dir") + 1], corlib)
        self.assertEqual(self.launcher.build_doorstop_cli_args(modded=False, preloader=self.preloader, doorstop_major=4),
                         ["--doorstop-enabled", "false"])

    def test_missing_runtime_stops_the_modded_launch(self) -> None:
        (self.pdir / "dotnet" / "coreclr.dll").unlink()
        self.game.detected_install_dir = str(self.game_dir)
        (self.game_dir / "PapersPlease.exe").write_bytes(b"MZ")
        res = self.launcher.launch(self.game, "Default", modded=True)
        self.assertFalse(res.ok)
        self.assertIn("dotnet", res.message)


if __name__ == "__main__":
    unittest.main()
