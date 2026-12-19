"""The "mod folder" loader (folder:<path>) and its SRML preset for Slime Rancher."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from atlauncher_shared.deploy import LOADER_DEPLOY_MANIFEST
from atlauncher_shared.game_entries import set_game_mod_loader
from atlauncher_shared.launch_prep import game_dir_backup_root, prepare_in_folder_loader, restore_game_dir
from atlauncher_shared.loaders import get_loader, is_known_loader, loader_choices, normalize_loader_id, other_loader_name
from atlauncher_shared.loaders.folder import normalize_target
from atlauncher_shared.service import OnlineModsService

PATCHED_ASSEMBLY = b"MZ Assembly-CSharp ... AssemblyRef SRML ..."


def _slime_rancher_dir(root: Path, srml: str = "patched") -> Path:
    """A Slime Rancher folder: "patched" (SRML installed), "unpatched" (SRML.dll left, game verified), "none"."""
    game = root / "Slime Rancher"
    managed = game / "SlimeRancher_Data" / "Managed"
    managed.mkdir(parents=True)
    (game / "SlimeRancher.exe").write_bytes(b"MZ game")
    (managed / "Assembly-CSharp.dll").write_bytes(PATCHED_ASSEMBLY if srml == "patched" else b"MZ vanilla")
    if srml != "none":
        (managed / "SRML.dll").write_bytes(b"MZ srml")
        (game / "SRML" / "Mods").mkdir(parents=True)
    return game


class _Game:
    def __init__(self, loader: str, sources: list[str]) -> None:
        self.mod_loader = loader
        self.online_sources = sources


class FolderLoaderIdTests(unittest.TestCase):
    def test_folders_inside_the_game_only(self) -> None:
        self.assertEqual(normalize_target("Mods"), "Mods")
        self.assertEqual(normalize_target(" Game\\Content/Paks/~mods/ "), "Game/Content/Paks/~mods")
        self.assertEqual(normalize_target("./Mods/./Sub"), "Mods/Sub")
        for bad in ("", "  ", ".", "/abs", "\\abs", "~/Mods", "../Mods", "Mods/../..", "C:/Mods", "C:", "Mo|ds", "a\x01b"):
            self.assertIsNone(normalize_target(bad), bad)

    def test_ids_keep_the_folders_case(self) -> None:
        self.assertEqual(normalize_loader_id("folder:Mods"), "folder:Mods")
        self.assertEqual(normalize_loader_id("Folder:SRML\\Mods\\"), "folder:SRML/Mods")
        self.assertEqual(normalize_loader_id(" MelonLoader "), "melonloader")
        self.assertEqual(normalize_loader_id("SRML"), "srml")
        for bad in ("folder", "folder:", "folder:../x", "folder:/etc", "nope", ""):
            self.assertEqual(normalize_loader_id(bad), "", bad)
            self.assertFalse(is_known_loader(bad), bad)
        self.assertIs(get_loader("folder:Mods"), get_loader("FOLDER:Mods/"))
        self.assertIsNot(get_loader("folder:Mods"), get_loader("folder:mods"))  # Different folders on Linux
        self.assertEqual(get_loader("folder:../x").id, "bepinex")  # Like any unknown id
        loader = get_loader("folder:Mods")
        self.assertEqual((loader.id, loader.target, loader.deploys_into_game_dir), ("folder:Mods", "Mods", True))

    def test_picker_offers_srml_only_to_its_game_and_the_folder_last(self) -> None:
        ids = [c["id"] for c in loader_choices()]
        self.assertEqual(ids, ["bepinex", "bepinex_il2cpp", "melonloader", "folder"])
        ids = [c["id"] for c in loader_choices("srml", "folder:Mods", "srml")]
        self.assertEqual(ids, ["bepinex", "bepinex_il2cpp", "melonloader", "srml", "folder"])

    def test_mods_for_another_folder_are_named(self) -> None:
        self.assertEqual(other_loader_name("folder:Mods", "folder:Mods"), "")
        self.assertEqual(other_loader_name("folder:Mods", "folder:Other"), "Carpeta de mods (Mods)")
        self.assertEqual(other_loader_name("bepinex", "srml"), "BepInEx")
        self.assertEqual(other_loader_name("srml", "bepinex"), "SRML (Slime Rancher)")

    def test_only_nexus_and_local_files_fill_a_mod_folder(self) -> None:
        service = OnlineModsService(None, None, {"nexus": object()})  # type: ignore[arg-type]
        both = ["thunderstore", "nexus"]
        self.assertEqual(service.available_sources(_Game("folder:Mods", both)), ["nexus"])
        self.assertEqual(service.available_sources(_Game("srml", both)), ["nexus"])
        self.assertEqual(service.available_sources(_Game("bepinex", both)), both)

    def test_saving_the_choice_keeps_the_case_and_refuses_bad_folders(self) -> None:
        from atlauncher_app.models import GameDef

        def G() -> GameDef:
            return GameDef(slug="some-game", name="Some Game", mod_loader="bepinex")

        custom: list[dict] = []
        cleaned: list[bool] = []
        set_game_mod_loader(custom, G(), "folder:Game\\Mods", lambda: cleaned.append(True))
        self.assertEqual(custom[0]["mod_loader"], "folder:Game/Mods")
        self.assertEqual(cleaned, [True])  # The old loader's files leave the game folder first
        for bad in ("folder:../../home", "folder", "nope"):
            with self.assertRaises(ValueError):
                set_game_mod_loader(custom, G(), bad)

    def test_slime_rancher_is_an_srml_game_in_both_apps(self) -> None:
        from atlauncher_app.games_catalog import BUILTIN_GAMES as LINUX
        from windows.atlauncher_win.games_catalog import BUILTIN_GAMES as WINDOWS

        for catalog in (LINUX, WINDOWS):
            sr = next(g for g in catalog if g.slug == "slime-rancher")
            self.assertEqual((sr.steam_appid, sr.mod_loader, sr.nexus_domain), ("433340", "srml", "slimerancher"))
            self.assertIn("SlimeRancher.exe", sr.exe_names)
            self.assertEqual(sr.online_sources, ["nexus"])


class SRMLCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.loader = get_loader("srml")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_installed_srml_is_fine(self) -> None:
        self.assertIsNone(self.loader.check_game_dir(_slime_rancher_dir(self.tmp, "patched"), {}))

    def test_missing_srml_says_how_to_install_it_once(self) -> None:
        msg = self.loader.check_game_dir(_slime_rancher_dir(self.tmp, "none"), {})
        self.assertIn("no está instalado", msg)
        self.assertIn("nexusmods.com/slimerancher/mods/2", msg)
        self.assertIn("una sola vez", msg)

    def test_srml_undone_by_a_game_update_is_told_apart(self) -> None:
        msg = self.loader.check_game_dir(_slime_rancher_dir(self.tmp, "unpatched"), {})
        self.assertIn("ya no lo carga", msg)


class ModFolderDeployTests(unittest.TestCase):
    """Mods go into the game's folder for a modded launch and out again for Vanilla; files the user put there by
    hand stay."""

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
        self.slug = "slime-rancher"
        self.storage.create_profile(self.slug, "Default")
        self.pdir = self.storage.profile_dir(self.slug, "Default")
        self.game_dir = _slime_rancher_dir(self.tmp)
        self.backup_root = game_dir_backup_root(self.storage.data_dir, self.slug)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _dll(self, name: str, mod: str, loader: str = "srml") -> None:
        src = self.tmp / name
        src.write_bytes(f"MZ {mod}".encode())
        self.installer.install_single_file(
            game_slug=self.slug, profile_name="Default", src_file=src, file_name=name, full_name=mod, name=mod,
            author="someone", version="1.0", loader_id=loader, source="local", is_local=True,
        )

    def _deploy(self, loader_id: str = "srml"):
        mods = self.storage.load_installed_mods(self.slug, "Default")
        return prepare_in_folder_loader(
            get_loader(loader_id), self.game_dir, self.pdir, "Default", mods, self.backup_root, is_game_running=lambda d: []
        )

    def _restore(self):
        return restore_game_dir(self.game_dir, self.backup_root, is_game_running=lambda d: [])

    def test_srml_mods_go_in_and_out_and_hand_placed_ones_stay(self) -> None:
        mods_dir = self.game_dir / "SRML" / "Mods"
        (mods_dir / "ByHand.dll").write_bytes(b"MZ the user's own")
        self._dll("MoreSlimes.dll", "Nexus-101")
        self._dll("BetterBuild.dll", "Nexus-202")
        self.assertEqual(
            self.storage.load_installed_mods(self.slug, "Default")[0].installed_files,
            ["gamefiles/SRML/Mods/Nexus-101/MoreSlimes.dll"],
        )

        self.assertIsNone(self._deploy())
        self.assertEqual((mods_dir / "Nexus-101" / "MoreSlimes.dll").read_bytes(), b"MZ Nexus-101")
        self.assertEqual((mods_dir / "Nexus-202" / "BetterBuild.dll").read_bytes(), b"MZ Nexus-202")
        self.assertEqual((mods_dir / "ByHand.dll").read_bytes(), b"MZ the user's own")

        self.installer.set_mod_enabled(self.slug, "Default", "Nexus-202", False)
        self.assertIsNone(self._deploy())  # A disabled mod leaves the game folder
        self.assertFalse((mods_dir / "Nexus-202").exists())
        self.assertTrue((mods_dir / "Nexus-101" / "MoreSlimes.dll").is_file())

        self.assertIsNone(self._restore())
        self.assertEqual(sorted(p.name for p in mods_dir.iterdir()), ["ByHand.dll"])
        self.assertFalse((self.game_dir / LOADER_DEPLOY_MANIFEST).exists())

    def test_a_mod_replacing_a_game_file_gets_the_original_back(self) -> None:
        (self.game_dir / "Mods").mkdir()
        (self.game_dir / "Mods" / "shared.dll").write_bytes(b"MZ original")
        self._dll("shared.dll", "Nexus-7", loader="folder:Mods")
        self.assertIsNone(self._deploy("folder:Mods"))
        self.assertEqual((self.game_dir / "Mods" / "shared.dll").read_bytes(), b"MZ Nexus-7")
        self.assertIsNone(self._restore())
        self.assertEqual((self.game_dir / "Mods" / "shared.dll").read_bytes(), b"MZ original")

    def test_without_srml_nothing_is_copied(self) -> None:
        game = self.tmp / "other"
        game.mkdir()
        self.game_dir = _slime_rancher_dir(game, "none")
        self._dll("MoreSlimes.dll", "Nexus-101")
        self.assertIn("no está instalado", self._deploy())
        self.assertFalse((self.game_dir / "SRML").exists())
        self.assertFalse((self.game_dir / LOADER_DEPLOY_MANIFEST).exists())

    def test_uninstalling_one_mod_keeps_the_other(self) -> None:
        self._dll("a.dll", "A", loader="folder:Mods")
        self._dll("b.dll", "B", loader="folder:Mods")
        self.installer.uninstall_mod(self.slug, "Default", "A")
        left = sorted(p.relative_to(self.pdir).as_posix() for p in (self.pdir / "gamefiles").rglob("*") if p.is_file())
        self.assertEqual(left, ["gamefiles/Mods/b.dll"])


@unittest.skipUnless(os.name == "posix", "runs /bin/true as the Steam client")
class SlimeRancherLaunchTests(unittest.TestCase):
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

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_modded_and_vanilla_launch_on_either_build(self) -> None:
        from atlauncher_app.models import GameDef

        for native in (False, True):
            with self.subTest(native=native):
                root = self.tmp / ("native" if native else "windows")
                root.mkdir()
                game_dir = _slime_rancher_dir(root)
                game = GameDef(slug=f"sr-{native}", name="Slime Rancher", steam_appid="433340", mod_loader="srml")
                game.detected_install_dir = str(game_dir)
                game.is_windows_game = not native
                self.storage.create_profile(game.slug, "Default")
                mod = self.storage.profile_dir(game.slug, "Default") / "gamefiles" / "SRML" / "Mods" / "M" / "m.dll"
                mod.parent.mkdir(parents=True)
                mod.write_bytes(b"MZ mod")

                res = self.launcher.launch(game, "Default", modded=True)
                self.assertTrue(res.ok, res.message)
                res.process.wait(timeout=10)
                self.assertEqual(res.command[:3], ["/bin/true", "-applaunch", "433340"])
                self.assertTrue((game_dir / "SRML" / "Mods" / "M" / "m.dll").is_file())
                self.assertFalse((game_dir / "winhttp.dll").exists())

                res = self.launcher.launch(game, "Default", modded=False)
                self.assertTrue(res.ok, res.message)
                res.process.wait(timeout=10)
                self.assertFalse((game_dir / "SRML" / "Mods" / "M").exists())
                self.assertTrue((game_dir / "SRML" / "Mods").is_dir())  # SRML's own folder stays


class ArchiveMappingTests(unittest.TestCase):
    """Where each file of a mod archive goes inside the game's mod folder."""

    def test_the_ways_mods_are_packed(self) -> None:
        from atlauncher_shared.loaders.folder import path_inside_target

        srml = ("SRML", "Mods")
        cases = {
            ("MyMod.dll",): ("MyMod.dll",),  # Loose files
            ("MyMod", "MyMod.dll"): ("MyMod", "MyMod.dll"),  # The mod's own folder stays
            ("SRML", "Mods", "MyMod.dll"): ("MyMod.dll",),  # Packed from the game folder
            ("Mods", "MyMod.dll"): ("MyMod.dll",),  # Part of the target's path
            ("MyMod-1.2", "SRML", "Mods", "MyMod.dll"): ("MyMod.dll",),  # Inside a wrapper folder
            ("srml", "MODS", "Sub", "A.dll"): ("Sub", "A.dll"),  # Any case; the mod's own names keep theirs
            ("Mods",): ("Mods",),  # A file named like the folder is not an anchor
        }
        for member, expected in cases.items():
            self.assertEqual(path_inside_target(member, srml), expected, member)
        paks = ("Game", "Content", "Paks", "~mods")
        self.assertEqual(path_inside_target(("~mods", "x.pak"), paks), ("x.pak",))
        self.assertEqual(path_inside_target(("Content", "Paks", "~mods", "x.pak"), paks), ("x.pak",))
        self.assertEqual(path_inside_target(("Paks", "x.pak"), paks), ("Paks", "x.pak"))  # Not the folder's end

    def test_archives_through_the_installer(self) -> None:
        import zipfile

        from atlauncher_app.core.installer import ModInstaller
        from atlauncher_app.core.storage import StorageManager
        from atlauncher_app.core.system_detect import detect_system
        from atlauncher_app.core.thunderstore import ThunderstoreClient

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            cfg = tmp / "cfg" / "settings.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text(json.dumps({"data_dir": str(tmp / "data"), "migrated_tuxmodman": True}), encoding="utf-8")
            storage = StorageManager(detect_system(), config_path=cfg)
            storage.ensure_base_dirs()
            installer = ModInstaller(storage, ThunderstoreClient(storage))
            storage.create_profile("g", "Default")

            def files(entries: dict[str, bytes], loader: str, name: str) -> list[str]:
                zpath = tmp / f"{name}.zip"
                with zipfile.ZipFile(zpath, "w") as zf:
                    for member, data in entries.items():
                        zf.writestr(member, data)
                mods = installer._install_zip_into_profile(
                    game_slug="g", profile_name="Default", zip_path=zpath, full_name=name, name=name,
                    author="someone", version="1.0", loader_id=loader, source="nexus",
                )
                return next(m for m in mods if m.full_name == name).installed_files

            # SRML: each mod in its own folder under SRML/Mods; Thunderstore-style metadata and unsafe paths skipped
            self.assertEqual(
                files({"Wrap/SRML/Mods/A.dll": b"a", "manifest.json": b"{}", "Wrap/../../evil.dll": b"x"}, "srml", "Nexus-1"),
                ["gamefiles/SRML/Mods/Nexus-1/A.dll"],
            )
            # A 7 Days to Die style mod keeps its folder, however it was packed
            for name, member in (("M1", "MyMod/ModInfo.xml"), ("M2", "Mods/MyMod/ModInfo.xml"),
                                 ("M3", "MyMod-2.0/Mods/MyMod/ModInfo.xml")):
                self.assertEqual(files({member: b"<xml/>"}, "folder:Mods", name), ["gamefiles/Mods/MyMod/ModInfo.xml"])


if __name__ == "__main__":
    unittest.main()
