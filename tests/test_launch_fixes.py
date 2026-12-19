"""Modded launches of BepInEx IL2CPP games (the .NET runtime lives in the profile) and of native Linux builds."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from atlauncher_shared.loaders.bepinex import il2cpp_runtime, with_il2cpp_paths

# What BepInExPack_IL2CPP 6.0.788 ships: the runtime paths are relative to the game folder
PACK_INI = """[General]
enabled = true
target_assembly = BepInEx\\core\\BepInEx.Unity.IL2CPP.dll
redirect_output_log = false

[UnityMono]
debug_enabled = false

[Il2Cpp]
# Path to coreclr library
coreclr_path = dotnet\\coreclr.dll
corlib_dir = dotnet
"""


def _il2cpp_profile(pdir: Path, with_runtime: bool = True) -> Path:
    core = pdir / "BepInEx" / "core"
    core.mkdir(parents=True, exist_ok=True)
    preloader = core / "BepInEx.Unity.IL2CPP.dll"
    preloader.write_bytes(b"MZ il2cpp")
    if with_runtime:
        (pdir / "dotnet").mkdir(exist_ok=True)
        (pdir / "dotnet" / "coreclr.dll").write_bytes(b"MZ coreclr")
    (pdir / "winhttp.dll").write_bytes(b"MZ doorstop")
    (pdir / ".doorstop_version").write_text("4.5.0", encoding="utf-8")
    (pdir / "doorstop_config.ini").write_text(PACK_INI, encoding="utf-8")
    return preloader


def _ini_values(text: str, section: str) -> dict[str, str]:
    values: dict[str, str] = {}
    current = ""
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            current = s[1:-1].lower()
        elif current == section.lower() and "=" in s and not s.startswith(("#", ";")):
            k, v = s.split("=", 1)
            values[k.strip()] = v.strip()
    return values


class Il2CppHelperTests(unittest.TestCase):
    def test_runtime_found_next_to_bepinex_only_for_il2cpp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp)
            preloader = _il2cpp_profile(pdir)
            self.assertEqual(il2cpp_runtime(preloader), (pdir / "dotnet" / "coreclr.dll", pdir / "dotnet"))
            (pdir / "dotnet" / "coreclr.dll").unlink()
            self.assertIsNone(il2cpp_runtime(preloader))  # The pack's runtime is missing
            mono = pdir / "BepInEx" / "core" / "BepInEx.Preloader.dll"
            mono.write_bytes(b"MZ")
            self.assertIsNone(il2cpp_runtime(mono))
            self.assertIsNone(il2cpp_runtime(None))

    def test_relative_pack_paths_become_absolute_and_nothing_else_changes(self) -> None:
        out = with_il2cpp_paths(PACK_INI.splitlines(), "Z:\\p\\dotnet\\coreclr.dll", "Z:\\p\\dotnet")
        text = "\n".join(out)
        self.assertEqual(
            _ini_values(text, "Il2Cpp"), {"coreclr_path": "Z:\\p\\dotnet\\coreclr.dll", "corlib_dir": "Z:\\p\\dotnet"}
        )
        self.assertEqual(_ini_values(text, "General"), _ini_values(PACK_INI, "General"))
        self.assertIn("# Path to coreclr library", text)
        self.assertEqual(len(out), len(PACK_INI.splitlines()))

    def test_missing_section_or_keys_are_added(self) -> None:
        text = "\n".join(with_il2cpp_paths(["[General]", "enabled = true"], "/c/coreclr.dll", "/c"))
        self.assertEqual(_ini_values(text, "Il2Cpp"), {"coreclr_path": "/c/coreclr.dll", "corlib_dir": "/c"})
        # The section exists in the middle of the file, with one key: the other goes inside it
        lines = ["[Il2Cpp]", "corlib_dir = dotnet", "", "[UnityMono]", "debug_enabled = false"]
        text = "\n".join(with_il2cpp_paths(lines, "/c/coreclr.dll", "/c"))
        self.assertEqual(_ini_values(text, "Il2Cpp"), {"corlib_dir": "/c", "coreclr_path": "/c/coreclr.dll"})
        self.assertEqual(_ini_values(text, "UnityMono"), {"debug_enabled": "false"})


@unittest.skipUnless(os.name == "posix", "runs /bin/true as the Steam client")
class LinuxLauncherTests(unittest.TestCase):
    def setUp(self) -> None:
        from atlauncher_app.core.launcher import GameLauncher
        from atlauncher_app.core.storage import StorageManager
        from atlauncher_app.core.system_detect import detect_system

        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        cfg = self.tmp / "cfg" / "settings.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"data_dir": str(self.tmp / "data"), "migrated_tuxmodman": True}), encoding="utf-8")
        self.storage = StorageManager(detect_system(), config_path=cfg)
        self.storage.ensure_base_dirs()
        self.storage.settings.steam_executable = "/bin/true"  # Stands in for Steam: ignores its arguments
        self.launcher = GameLauncher(detect_system(), self.storage)
        self.game_dir = self.tmp / "PapersPlease"
        (self.game_dir / "PapersPlease_Data").mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _game(self, windows: bool, loader: str = "bepinex_il2cpp"):
        from atlauncher_app.models import GameDef

        if windows:
            (self.game_dir / "PapersPlease.exe").write_bytes(b"MZ game")
            (self.game_dir / "GameAssembly.dll").write_bytes(b"MZ")
        else:
            (self.game_dir / "PapersPlease").write_bytes(b"\x7fELF game")
            (self.game_dir / "GameAssembly.so").write_bytes(b"\x7fELF")
        game = GameDef(slug="papers-please", name="Papers, Please", steam_appid="239030", mod_loader=loader)
        game.detected_install_dir = str(self.game_dir)
        game.is_windows_game = windows
        self.storage.create_profile(game.slug, "Default")
        return game

    def _pdir(self, game) -> Path:
        return self.storage.profile_dir(game.slug, "Default")

    def test_proton_launch_points_doorstop_at_the_profiles_dotnet(self) -> None:
        from atlauncher_app.core.launcher import linux_to_wine_path

        game = self._game(windows=True)
        pdir = self._pdir(game)
        preloader = _il2cpp_profile(pdir)
        self.launcher.deploy_doorstop(game, "Default", self.game_dir, modded=True)
        ini = (self.game_dir / "doorstop_config.ini").read_text(encoding="utf-8")
        self.assertEqual(
            _ini_values(ini, "Il2Cpp"),
            {
                "coreclr_path": linux_to_wine_path(pdir / "dotnet" / "coreclr.dll"),
                "corlib_dir": linux_to_wine_path(pdir / "dotnet"),
            },
        )
        self.assertTrue(_ini_values(ini, "Il2Cpp")["coreclr_path"].startswith("Z:\\"))
        self.assertEqual(_ini_values(ini, "General")["target_assembly"], linux_to_wine_path(preloader))

        args = self.launcher.build_doorstop_cli_args(modded=True, preloader=preloader, doorstop_major=4, is_windows=True)
        self.assertEqual(args[args.index("--doorstop-clr-corlib-dir") + 1], linux_to_wine_path(pdir / "dotnet"))
        self.assertEqual(
            args[args.index("--doorstop-clr-runtime-coreclr-path") + 1],
            linux_to_wine_path(pdir / "dotnet" / "coreclr.dll"),
        )
        # Mono BepInEx has no .NET runtime to point at
        mono = pdir / "BepInEx" / "core" / "BepInEx.Preloader.dll"
        mono.write_bytes(b"MZ")
        args = self.launcher.build_doorstop_cli_args(modded=True, preloader=mono, doorstop_major=4, is_windows=True)
        self.assertFalse(any(a.startswith("--doorstop-clr") for a in args))

    def test_il2cpp_profile_without_its_runtime_says_so(self) -> None:
        game = self._game(windows=True)
        _il2cpp_profile(self._pdir(game), with_runtime=False)
        res = self.launcher.launch(game, "Default", modded=True)
        self.assertFalse(res.ok)
        self.assertIn("dotnet", res.message)

    def test_native_build_stops_when_the_windows_build_was_chosen(self) -> None:
        game = self._game(windows=False)
        _il2cpp_profile(self._pdir(game))
        self.storage.settings.get_game_override(game.slug).linux_build = "proton"
        # What the old version left in the native game's folder
        (self.game_dir / "winhttp.dll").write_bytes(b"MZ doorstop")
        (self.game_dir / ".atlauncher_deployed.json").write_text(json.dumps(["winhttp.dll"]), encoding="utf-8")

        res = self.launcher.launch(game, "Default", modded=True)
        self.assertFalse(res.ok)
        self.assertIn("versión de Windows", res.message)
        self.assertIn("Proton", res.message)
        self.assertEqual(res.command, [])

        res = self.launcher.launch(game, "Default", modded=False)  # Vanilla still works...
        self.assertTrue(res.ok, res.message)
        res.process.wait(timeout=10)
        self.assertFalse((self.game_dir / "winhttp.dll").exists())  # ...and the Windows DLL is gone
        self.assertEqual(json.loads((self.game_dir / ".atlauncher_deployed.json").read_text(encoding="utf-8")), [])

    def test_native_build_fine_for_loaders_that_work_on_any_build(self) -> None:
        from atlauncher_shared.loaders import get_loader

        game = self._game(windows=False, loader="hk_api")
        pdir = self._pdir(game)
        self.assertIsNone(self.launcher._native_build_problem(game, self.game_dir, pdir, get_loader("hk_api"), False))
        ml = get_loader("melonloader")  # Windows-only proxy DLL
        self.assertIn("MelonLoader", self.launcher._native_build_problem(game, self.game_dir, pdir, ml, False) or "")
        # BepInEx (Mono or IL2CPP) loads the Linux way, directly or through Steam...
        for loader_id in ("bepinex", "bepinex_il2cpp"):
            bep = get_loader(loader_id)
            self.assertIsNone(self.launcher._native_build_problem(game, self.game_dir, pdir, bep, True))
            self.assertIsNone(self.launcher._native_build_problem(game, self.game_dir, pdir, bep, False))
        # ...unless the Windows build was chosen for this game
        self.storage.settings.get_game_override(game.slug).linux_build = "proton"
        self.assertIn("Proton", self.launcher._native_build_problem(game, self.game_dir, pdir, bep, False) or "")

    def test_windows_build_is_unaffected(self) -> None:
        from atlauncher_shared.loaders import get_loader

        game = self._game(windows=True)
        self.assertIsNone(
            self.launcher._native_build_problem(game, self.game_dir, self._pdir(game), get_loader("bepinex"), False)
        )
        # Unless the native build was chosen: Steam has to switch builds first
        self.storage.settings.get_game_override(game.slug).linux_build = "native"
        msg = self.launcher._native_build_problem(game, self.game_dir, self._pdir(game), get_loader("bepinex"), False)
        self.assertIn("Compatibilidad", msg or "")


if __name__ == "__main__":
    unittest.main()
