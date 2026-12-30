"""Dropping files on the window: what a dropped archive is, staged uploads, and unzipping a game."""

from __future__ import annotations

import io
import os
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path

from atlauncher_shared.archives import archive_names
from atlauncher_shared.drop_detect import classify_archive, clean_game_name
from atlauncher_shared.drop_files import DropError, UploadStore, handle_upload, inspect_dropped, resolve_dropped_file
from atlauncher_shared.game_import import extract_game, managed_folder_to_delete, unique_folder


def make_zip(path: Path, files: dict[str, bytes], modes: dict[str, int] | None = None) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            info = zipfile.ZipInfo(name)
            if modes and name in modes:
                info.external_attr = modes[name] << 16
            z.writestr(info, data)
    return path


class ClassifyTest(unittest.TestCase):
    def test_fnf_engine_is_a_game_with_the_mod_folder_loader(self) -> None:
        names = ["Psych/PsychEngine.exe", "Psych/lime.ndll", "Psych/assets/a.png", "Psych/mods/readme.txt"]
        info = classify_archive(names, "PsychEngine-0.7.3-windows.zip")
        self.assertEqual(info.kind, "game")
        self.assertEqual(info.mod_loader, "folder:mods")
        self.assertEqual(info.game_name, "Psych Engine")

    def test_unity_game_from_itch(self) -> None:
        names = ["MyGame/MyGame.exe", "MyGame/MyGame_Data/globalgamemanagers", "MyGame/UnityPlayer.dll"]
        info = classify_archive(names, "my_cool_game-win64.zip")
        self.assertEqual(info.kind, "game")
        self.assertEqual(info.engine, "Unity")

    def test_bepinex_and_melonloader_zips_are_loaders(self) -> None:
        bep = classify_archive(["winhttp.dll", "doorstop_config.ini", "BepInEx/core/BepInEx.dll", "BepInEx/core/BepInEx.Preloader.dll"], "BepInEx_x64.zip")
        self.assertEqual((bep.kind, bep.loader_id), ("loader", "bepinex"))
        mel = classify_archive(["version.dll", "MelonLoader/net6/MelonLoader.dll"], "MelonLoader.x64.zip")
        self.assertEqual((mel.kind, mel.loader_id), ("loader", "melonloader"))

    def test_plain_mod_zips_stay_mods(self) -> None:
        self.assertEqual(classify_archive(["plugins/Cool/Cool.dll", "manifest.json"], "Cool.zip").kind, "mod")
        self.assertEqual(classify_archive(["Mods/Thing.dll"], "Thing.zip").kind, "mod")

    def test_clean_game_name(self) -> None:
        self.assertEqual(clean_game_name("My_Cool_Game-v1.2-win64.zip"), "My Cool Game")
        self.assertEqual(clean_game_name("CelesteClone.rar"), "Celeste Clone")


class UploadTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = UploadStore(Path(self.tmp.name) / "uploads")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_upload_is_streamed_to_disk_and_can_be_discarded(self) -> None:
        data = b"x" * (3 * 1024 * 1024 + 5)
        status, payload = handle_upload(
            {"Content-Length": str(len(data)), "X-AT-File-Name": "Mi%20Mod.zip"}, io.BytesIO(data), self.store
        )
        self.assertEqual(status, 200)
        path = resolve_dropped_file({"upload_id": payload["upload_id"]}, self.store)
        self.assertEqual(path.name, "Mi Mod.zip")
        self.assertEqual(path.read_bytes(), data)
        self.store.discard(payload["upload_id"])
        self.assertFalse(path.exists())
        with self.assertRaises(DropError):
            resolve_dropped_file({"upload_id": payload["upload_id"]}, self.store)

    def test_upload_ids_cannot_reach_other_folders(self) -> None:
        self.assertIsNone(self.store.path("../../etc"))
        self.assertIsNone(self.store.path("not-hex"))

    def test_file_names_cannot_escape_the_upload_folder(self) -> None:
        _, payload = handle_upload({"Content-Length": "2", "X-AT-File-Name": "..%2F..%2Fevil.zip"}, io.BytesIO(b"ok"), self.store)
        path = self.store.path(payload["upload_id"])
        self.assertTrue(path.resolve().is_relative_to((Path(self.tmp.name) / "uploads").resolve()))

    def test_dropped_paths_must_be_absolute_existing_files(self) -> None:
        with self.assertRaises(DropError):
            resolve_dropped_file({"path": "relative/file.zip"}, self.store)
        with self.assertRaises(DropError):
            resolve_dropped_file({"path": str(Path(self.tmp.name) / "missing.zip")}, self.store)
        with self.assertRaises(DropError):
            resolve_dropped_file({}, self.store)

    def test_inspect_reads_only_the_index(self) -> None:
        z = make_zip(Path(self.tmp.name) / "MelonLoader.x64.zip", {"version.dll": b"MZ", "MelonLoader/net6/MelonLoader.dll": b"MZ"})
        self.assertEqual(sorted(archive_names(z)), ["MelonLoader/net6/MelonLoader.dll", "version.dll"])
        info = inspect_dropped(z)
        self.assertEqual((info["kind"], info["loader_id"], info["file_name"]), ("loader", "melonloader", "MelonLoader.x64.zip"))
        self.assertEqual(inspect_dropped(Path(self.tmp.name) / "Thing.dll")["kind"], "mod")
        with self.assertRaises(DropError):
            inspect_dropped(Path(self.tmp.name) / "notes.txt")


class ExtractGameTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.games = self.base / "Games"
        self.work = self.base / "work"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_wrapper_folder_is_dropped_and_progress_reported(self) -> None:
        z = make_zip(self.base / "g.zip", {"Game v1/Game.exe": b"MZ" * 10, "Game v1/data/a.bin": b"1234"})
        seen: list[tuple[int, int]] = []
        dest = extract_game(z, self.games, "Game", self.work, lambda d, t: seen.append((d, t)))
        self.assertEqual(dest, self.games / "Game")
        self.assertTrue((dest / "Game.exe").is_file())
        self.assertTrue((dest / "data" / "a.bin").is_file())
        self.assertEqual(seen[-1], (24, 24))
        self.assertFalse((self.games / "Game.part").exists())

    def test_second_import_gets_its_own_folder(self) -> None:
        z = make_zip(self.base / "g.zip", {"Game.exe": b"MZ"})
        first = extract_game(z, self.games, "Game", self.work)
        second = extract_game(z, self.games, "Game", self.work)
        self.assertNotEqual(first, second)
        self.assertEqual(second.name, "Game (2)")
        self.assertEqual(unique_folder(self.games, "Game").name, "Game (3)")

    def test_unsafe_paths_are_never_written_outside(self) -> None:
        z = make_zip(self.base / "g.zip", {"Game.exe": b"MZ", "../evil.txt": b"no", "/abs.txt": b"no"})
        dest = extract_game(z, self.games, "Game", self.work)
        self.assertFalse((self.games / "evil.txt").exists())
        self.assertFalse((self.base / "evil.txt").exists())
        self.assertTrue((dest / "Game.exe").is_file())

    @unittest.skipIf(os.name == "nt", "exec bits are a Linux thing")
    def test_linux_binaries_get_their_exec_bit_back(self) -> None:
        z = make_zip(
            self.base / "g.zip",
            {"game.x86_64": b"\x7fELF....", "run.sh": b"#!/bin/sh", "readme.txt": b"hi"},
            modes={"run.sh": 0o755},
        )
        dest = extract_game(z, self.games, "Game", self.work)
        self.assertTrue((dest / "game.x86_64").stat().st_mode & stat.S_IXUSR)
        self.assertTrue((dest / "run.sh").stat().st_mode & stat.S_IXUSR)
        self.assertFalse((dest / "readme.txt").stat().st_mode & stat.S_IXUSR)

    def test_only_managed_folders_inside_the_games_folder_are_deleted(self) -> None:
        z = make_zip(self.base / "g.zip", {"Game.exe": b"MZ"})
        dest = extract_game(z, self.games, "Game", self.work)
        self.assertEqual(managed_folder_to_delete({"managed_install": True, "install_dir": str(dest)}, self.games), dest.resolve())
        self.assertIsNone(managed_folder_to_delete({"install_dir": str(dest)}, self.games))
        self.assertIsNone(managed_folder_to_delete({"managed_install": True, "install_dir": str(self.games)}, self.games))
        self.assertIsNone(managed_folder_to_delete({"managed_install": True, "install_dir": str(self.base)}, self.games))
        self.assertIsNone(managed_folder_to_delete({"managed_install": True, "install_dir": str(dest / ".." / "..")}, self.games))


if __name__ == "__main__":
    unittest.main()
