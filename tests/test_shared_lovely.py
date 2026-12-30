"""lovely (Balatro): where package files go in the profile, what is deployed into the game, and how the game starts."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from atlauncher_shared.loaders import get_loader, loader_for_package, other_loader_name
from atlauncher_shared.loaders.lovely import LovelyLoader, mod_folders, set_mod_ignored

# Thunderstore-lovely 0.10.0 and Steamopollys-Steamodded 0.9.8, as they are on Thunderstore
LOVELY_ZIP = ["CHANGELOG.md", "icon.png", "lovely/", "lovely/config.toml", "manifest.json", "README.md", "winmm.dll"]
SMODS_ZIP = ["core/core.lua", "core/joker.lua", "loader/loader.lua", "lovely.toml", "icon.png", "manifest.json", "README.md"]


def place(loader: LovelyLoader, mod_id: str, names: list[str]) -> dict[str, str]:
    is_rt, prefix = loader.detect_runtime_archive(mod_id, names)
    out = {}
    for n in names:
        if n.endswith("/"):
            continue
        dest = loader.map_archive_member(n, mod_id, is_rt, prefix)
        if dest is not None:
            out[n] = dest.as_posix()
    return out


class LovelyLayoutTest(unittest.TestCase):
    def setUp(self) -> None:
        self.loader = get_loader("lovely")

    def test_registered_and_balatro_uses_it(self) -> None:
        from atlauncher_app.games_catalog import BUILTIN_GAMES

        self.assertIsInstance(self.loader, LovelyLoader)
        balatro = next(g for g in BUILTIN_GAMES if g.slug == "balatro")
        self.assertEqual(balatro.mod_loader, "lovely")

    def test_lovely_release_is_the_runtime(self) -> None:
        placed = place(self.loader, "Thunderstore-lovely", LOVELY_ZIP)
        self.assertEqual(placed, {"winmm.dll": "lovely/winmm.dll", "lovely/config.toml": "lovely/Mods/lovely/config.toml"})

    def test_mods_get_a_folder_each(self) -> None:
        placed = place(self.loader, "Steamopollys-Steamodded", SMODS_ZIP)
        self.assertEqual(placed["lovely.toml"], "lovely/Mods/Steamopollys-Steamodded/lovely.toml")
        self.assertEqual(placed["core/core.lua"], "lovely/Mods/Steamopollys-Steamodded/core/core.lua")
        self.assertNotIn("manifest.json", placed)

    def test_github_wrapper_folder_is_the_mod_folder(self) -> None:
        names = ["smods-main/lovely.toml", "smods-main/src/core.lua", "smods-main/lovely/loader.toml"]
        placed = place(self.loader, "smods", names)
        self.assertEqual(placed["smods-main/lovely.toml"], "lovely/Mods/smods/lovely.toml")
        self.assertEqual(placed["smods-main/lovely/loader.toml"], "lovely/Mods/smods/lovely/loader.toml")

    def test_mods_folder_packs_keep_each_mod(self) -> None:
        names = ["Mods/Cartomancer/main.lua", "Mods/Talisman/talisman.lua"]
        placed = place(self.loader, "pack", names)
        self.assertEqual(placed["Mods/Cartomancer/main.lua"], "lovely/Mods/Cartomancer/main.lua")
        self.assertEqual(placed["Mods/Talisman/talisman.lua"], "lovely/Mods/Talisman/talisman.lua")

    def test_unsafe_paths_are_skipped(self) -> None:
        self.assertIsNone(self.loader.map_archive_member("../evil.lua", "x", False, ""))

    def test_loader_packages_are_recognised(self) -> None:
        self.assertEqual(loader_for_package("Thunderstore-lovely"), "lovely")
        self.assertEqual(loader_for_package("BepInEx-BepInExPack", True), "bepinex")
        self.assertEqual(loader_for_package("BepInEx-BepInExPack_IL2CPP", True), "bepinex_il2cpp")
        self.assertEqual(loader_for_package("LavaGang-MelonLoader"), "melonloader")
        self.assertEqual(loader_for_package("Steamopollys-Steamodded"), "")
        # Mods placed while Balatro was (wrongly) on BepInEx don't load under lovely
        self.assertEqual(other_loader_name("bepinex", "lovely"), "BepInEx")
        self.assertEqual(other_loader_name("lovely", "lovely"), "")


class LovelyLaunchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.profile = base / "profile"
        self.game = base / "Balatro"
        self.game.mkdir()
        (self.game / "Balatro.exe").write_bytes(b"MZ")
        self.loader = LovelyLoader()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def install_runtime(self) -> None:
        (self.profile / "lovely").mkdir(parents=True)
        (self.profile / "lovely" / "winmm.dll").write_bytes(b"MZ")

    def test_runtime_ready_only_with_the_proxy_dll(self) -> None:
        self.assertFalse(self.loader.is_runtime_ready(self.profile))
        self.install_runtime()
        self.assertTrue(self.loader.is_runtime_ready(self.profile))

    def test_only_the_proxy_goes_into_the_game_and_mods_come_from_the_profile(self) -> None:
        self.install_runtime()
        self.assertEqual(self.loader.deploy_files(self.profile, self.game), {"winmm.dll": self.profile / "lovely" / "winmm.dll"})
        args = self.loader.launch_args(self.profile, lambda p: "Z:" + str(p))
        self.assertEqual(args, ["--mod-dir", "Z:" + str(self.profile / "lovely" / "Mods")])
        self.assertIn("winmm", self.loader.wine_dll_overrides)
        self.assertIsNone(self.loader.check_game_dir(self.game, {}, self.profile))

    def test_old_lovely_dll_in_the_game_folder_is_reported(self) -> None:
        self.install_runtime()
        (self.game / "version.dll").write_bytes(b"MZ")
        reason = self.loader.check_game_dir(self.game, {}, self.profile)
        self.assertIn("version.dll", reason or "")
        # Unless AT Launcher deployed it itself (restoring takes it out)
        self.assertIsNone(self.loader.check_game_dir(self.game, {"version.dll": {}}, self.profile))

    def test_a_pre_winmm_lovely_in_the_profile_asks_for_an_update(self) -> None:
        (self.profile / "lovely").mkdir(parents=True)
        (self.profile / "lovely" / "version.dll").write_bytes(b"MZ")
        self.assertIn("antigua", self.loader.check_game_dir(self.game, {}, self.profile) or "")
        self.assertEqual(self.loader.wine_dll_overrides, ("winmm",))

    def test_disabling_writes_lovelyignore(self) -> None:
        files = ["lovely/Mods/Steamodded/lovely.toml", "lovely/Mods/Steamodded/core/core.lua", "lovely/winmm.dll"]
        self.assertEqual(mod_folders(files), ["lovely/Mods/Steamodded"])
        set_mod_ignored(self.profile, files, ignored=True)
        marker = self.profile / "lovely" / "Mods" / "Steamodded" / ".lovelyignore"
        self.assertTrue(marker.is_file())
        set_mod_ignored(self.profile, files, ignored=False)
        self.assertFalse(marker.exists())

    def test_log_is_the_newest_in_lovelys_folder(self) -> None:
        log_dir = self.profile / "lovely" / "Mods" / "lovely" / "log"
        log_dir.mkdir(parents=True)
        (log_dir / "lovely-2026.01.01.log").write_text("old")
        newest = log_dir / "lovely-2026.02.01.log"
        newest.write_text("new")
        import os

        os.utime(log_dir / "lovely-2026.01.01.log", (1, 1))
        self.assertEqual(self.loader.log_files(self.profile, self.game), [newest])


if __name__ == "__main__":
    unittest.main()
