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


class LovelyDeployTest(unittest.TestCase):
    """The modded launch: winmm.dll goes into the game folder, and Vanilla takes it out again."""

    def test_deploy_and_restore(self) -> None:
        from atlauncher_shared.launch_prep import game_dir_backup_root, prepare_in_folder_loader, restore_game_dir

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            game, profile = base / "Balatro", base / "profile"
            game.mkdir()
            (game / "Balatro.exe").write_bytes(b"MZ")
            (profile / "lovely").mkdir(parents=True)
            (profile / "lovely" / "winmm.dll").write_bytes(b"MZ-lovely")
            backups = game_dir_backup_root(base / "data", "balatro")
            loader = get_loader("lovely")
            err = prepare_in_folder_loader(loader, game, profile, "Default", [], backups, is_game_running=lambda _d: [])
            self.assertIsNone(err)
            self.assertEqual((game / "winmm.dll").read_bytes(), b"MZ-lovely")
            self.assertIsNone(restore_game_dir(game, backups, is_game_running=lambda _d: []))
            self.assertFalse((game / "winmm.dll").exists())
            self.assertEqual(sorted(p.name for p in game.iterdir()), ["Balatro.exe"])

    def test_missing_lovely_says_how_to_get_it(self) -> None:
        from atlauncher_shared.launch_prep import prepare_in_folder_loader

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "g").mkdir()
            err = prepare_in_folder_loader(get_loader("lovely"), base / "g", base / "p", "Default", [], base / "b")
            self.assertIn("Steamodded", err or "")


class RemapTest(unittest.TestCase):
    """Switching loaders moves mods only into lovely; DLL mods of other loaders are never moved."""

    def setUp(self) -> None:
        import json
        import zipfile

        from atlauncher_app.core.installer import ModInstaller
        from atlauncher_app.core.storage import StorageManager
        from atlauncher_app.core.system_detect import detect_system
        from atlauncher_app.core.thunderstore import ThunderstoreClient
        from atlauncher_app.games_catalog import BUILTIN_GAMES

        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        cfg = self.tmp / "cfg" / "settings.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"data_dir": str(self.tmp / "data"), "migrated_tuxmodman": True}), encoding="utf-8")
        self.storage = StorageManager(detect_system(), config_path=cfg)
        self.storage.ensure_base_dirs()
        self.installer = ModInstaller(self.storage, ThunderstoreClient(self.storage))
        self.game = next(g for g in BUILTIN_GAMES if g.slug == "balatro")
        self.storage.create_profile("balatro", "Default")

        def cached_zip(full_name: str, version: str, files: dict[str, bytes]) -> Path:
            z = self.storage.downloads_cache_dir / f"{full_name}-{version}.zip"
            z.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(z, "w") as zf:
                for n, d in files.items():
                    zf.writestr(n, d)
            return z

        # As the user has them: installed from Thunderstore while Balatro was on BepInEx
        for full, ver, files in (
            ("Thunderstore-lovely", "0.10.0", {"winmm.dll": b"MZ", "lovely/config.toml": b"", "manifest.json": b"{}"}),
            ("Steamopollys-Steamodded", "0.9.8", {"lovely.toml": b"", "core/core.lua": b"--", "manifest.json": b"{}"}),
        ):
            self.installer._install_zip_into_profile(
                game_slug="balatro", profile_name="Default", zip_path=cached_zip(full, ver, files), full_name=full,
                name=full.split("-", 1)[1], author=full.split("-", 1)[0], version=ver, loader_id="bepinex",
                source="thunderstore",
            )
        self.installer.set_mod_enabled("balatro", "Default", "Steamopollys-Steamodded", False)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def mods(self) -> dict:
        return {m.full_name: m for m in self.storage.load_installed_mods("balatro", "Default")}

    def test_switching_to_lovely_moves_the_mods(self) -> None:
        moved, left = self.installer.remap_mods_for_loader(self.game, "lovely")
        self.assertEqual(sorted(moved), ["Steamodded", "lovely"])
        self.assertEqual(left, [])
        mods = self.mods()
        self.assertTrue(all(m.loader == "lovely" for m in mods.values()))
        self.assertTrue(mods["Thunderstore-lovely"].is_bepinex_pack)  # Now the profile's runtime
        smods = mods["Steamopollys-Steamodded"]
        self.assertFalse(smods.enabled)  # Kept disabled...
        pdir = self.storage.profile_dir("balatro", "Default")
        self.assertTrue((pdir / "lovely/Mods/Steamopollys-Steamodded/.lovelyignore").is_file())  # ...the lovely way
        self.assertTrue((pdir / "lovely/winmm.dll").is_file())
        self.assertTrue(get_loader("lovely").is_runtime_ready(pdir))
        # Nothing is left to move the second time
        self.assertEqual(self.installer.remap_mods_for_loader(self.game, "lovely"), ([], []))

    def test_dll_loaders_never_move_mods(self) -> None:
        before = {k: (m.loader, list(m.installed_files)) for k, m in self.mods().items()}
        self.assertEqual(self.installer.remap_mods_for_loader(self.game, "melonloader"), ([], []))
        self.assertEqual(self.installer.remap_mods_for_loader(self.game, "bepinex"), ([], []))
        self.assertEqual({k: (m.loader, list(m.installed_files)) for k, m in self.mods().items()}, before)
        self.assertFalse(get_loader("melonloader").adopts_other_layouts)
        self.assertTrue(get_loader("lovely").adopts_other_layouts)
