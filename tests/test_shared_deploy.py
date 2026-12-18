"""Tests for the game-folder deployer: originals must always come back byte-for-byte."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from atlauncher_shared.deploy import LOADER_DEPLOY_MANIFEST, DeployError, GameDirDeployer, collect_tree

ORIGINAL_ASM = b"original Assembly-CSharp" * 50
ORIGINAL_README = b"game readme"


class DeployTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.game = tmp / "Game"
        managed = self.game / "Game_Data" / "Managed"
        managed.mkdir(parents=True)
        (managed / "Assembly-CSharp.dll").write_bytes(ORIGINAL_ASM)
        (self.game / "readme.txt").write_bytes(ORIGINAL_README)
        (self.game / ".atlauncher_deployed.json").write_text('["winhttp.dll"]', encoding="utf-8")  # Doorstop's manifest
        self.profile = tmp / "profile"
        (self.profile / "Managed" / "Mods" / "CoolMod").mkdir(parents=True)
        (self.profile / "Managed" / "Assembly-CSharp.dll").write_bytes(b"modding api")
        (self.profile / "Managed" / "MMHOOK_Assembly-CSharp.dll").write_bytes(b"hooks")
        (self.profile / "Managed" / "Mods" / "CoolMod" / "CoolMod.dll").write_bytes(b"cool")
        self.backups = tmp / "backups" / "game"
        self.dep = GameDirDeployer(self.game, self.backups, is_game_running=None)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def files(self) -> dict[str, Path]:
        return collect_tree(self.profile / "Managed", "Game_Data/Managed")

    def asm(self) -> Path:
        return self.game / "Game_Data" / "Managed" / "Assembly-CSharp.dll"

    def assert_pristine(self) -> None:
        self.assertEqual(self.asm().read_bytes(), ORIGINAL_ASM)
        self.assertEqual((self.game / "readme.txt").read_bytes(), ORIGINAL_README)
        self.assertFalse((self.game / "Game_Data" / "Managed" / "Mods").exists())
        self.assertFalse((self.game / "Game_Data" / "Managed" / "MMHOOK_Assembly-CSharp.dll").exists())
        self.assertFalse((self.game / LOADER_DEPLOY_MANIFEST).exists())
        self.assertFalse(self.backups.exists(), "backups are cleaned up after a full restore")
        self.assertEqual((self.game / ".atlauncher_deployed.json").read_text(encoding="utf-8"), '["winhttp.dll"]')

    def test_apply_then_restore_is_byte_identical(self) -> None:
        res = self.dep.apply(self.files(), owner="hk_api")
        self.assertEqual(self.asm().read_bytes(), b"modding api")
        self.assertTrue((self.game / "Game_Data/Managed/Mods/CoolMod/CoolMod.dll").is_file())
        self.assertEqual(res.backed_up, ["Game_Data/Managed/Assembly-CSharp.dll"])
        self.assertTrue(self.dep.is_deployed())

        again = self.dep.apply(self.files(), owner="hk_api")
        self.assertEqual(again.deployed, [], "unchanged files are not rewritten")

        res = self.dep.restore()
        self.assertEqual(res.restored, ["Game_Data/Managed/Assembly-CSharp.dll"])
        self.assert_pristine()
        self.assertEqual(self.dep.restore().removed, [], "restore twice is harmless")

    def test_profile_changes_between_launches(self) -> None:
        self.dep.apply(self.files(), owner="hk_api")
        (self.profile / "Managed" / "Mods" / "CoolMod" / "CoolMod.dll").write_bytes(b"cool v2")
        (self.profile / "Managed" / "Assembly-CSharp.dll").unlink()  # e.g. API removed from the profile
        res = self.dep.apply(self.files(), owner="hk_api")
        self.assertIn("Game_Data/Managed/Assembly-CSharp.dll", res.restored)
        self.assertEqual(self.asm().read_bytes(), ORIGINAL_ASM)
        self.assertEqual((self.game / "Game_Data/Managed/Mods/CoolMod/CoolMod.dll").read_bytes(), b"cool v2")
        self.dep.restore()
        self.assert_pristine()

    def test_game_update_after_deploy_becomes_new_original(self) -> None:
        self.dep.apply(self.files(), owner="hk_api")
        self.asm().write_bytes(b"patched game v2")  # Steam update / verify files overwrote our file
        res = self.dep.apply(self.files(), owner="hk_api")
        self.assertIn("Game_Data/Managed/Assembly-CSharp.dll", res.backed_up)
        self.assertEqual(self.asm().read_bytes(), b"modding api")
        self.dep.restore()
        self.assertEqual(self.asm().read_bytes(), b"patched game v2", "the stale v1 original must not come back")

    def test_game_update_before_restore_is_left_alone(self) -> None:
        self.dep.apply(self.files(), owner="hk_api")
        self.asm().write_bytes(b"patched game v2")
        res = self.dep.restore()
        self.assertEqual(res.kept_game_files, ["Game_Data/Managed/Assembly-CSharp.dll"])
        self.assertEqual(self.asm().read_bytes(), b"patched game v2")
        self.assertFalse((self.game / "Game_Data/Managed/Mods").exists())
        self.assertFalse(self.backups.exists())

    def test_interrupted_deploy_never_loses_the_original(self) -> None:
        calls = {"n": 0}
        real_copy = GameDirDeployer._copy_atomic

        def failing_copy(src: Path, dest: Path) -> None:
            calls["n"] += 1
            if dest.name == "Assembly-CSharp.dll":
                raise DeployError("simulated crash")
            real_copy(src, dest)

        self.dep._copy_atomic = failing_copy  # type: ignore[method-assign]
        with self.assertRaises(DeployError):
            self.dep.apply(self.files(), owner="hk_api")
        self.assertEqual(self.asm().read_bytes(), ORIGINAL_ASM)

        recovered = GameDirDeployer(self.game, self.backups, is_game_running=None)
        recovered.apply(self.files(), owner="hk_api")  # Retrying works
        self.assertEqual(self.asm().read_bytes(), b"modding api")
        recovered.restore()
        self.assert_pristine()

    def test_paths_outside_the_game_and_running_game_are_refused(self) -> None:
        evil = self.profile / "evil.dll"
        evil.write_bytes(b"x")
        for rel in ("../evil.dll", "a/../../evil.dll", "C:/evil.dll", ""):
            with self.assertRaises(DeployError):
                self.dep.apply({rel: evil}, owner="x")
        self.assertFalse((self.game.parent / "evil.dll").exists())

        busy = GameDirDeployer(self.game, self.backups, is_game_running=lambda d: [4242])
        with self.assertRaises(DeployError) as cm:
            busy.apply(self.files(), owner="hk_api")
        self.assertIn("4242", str(cm.exception))
        self.assertEqual(self.asm().read_bytes(), ORIGINAL_ASM)

    def test_manifest_is_valid_json_with_owner(self) -> None:
        self.dep.apply(self.files(), owner="melonloader")
        data = json.loads((self.game / LOADER_DEPLOY_MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(data["owner"], "melonloader")
        self.assertIn("Game_Data/Managed/Mods", data["created_dirs"])
        self.dep.restore()


if __name__ == "__main__":
    unittest.main()
