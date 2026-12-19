"""The Logs tab shows the game's own mod loader log: BepInEx's LogOutput.log, MelonLoader's Latest.log..."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

from atlauncher_shared.loaders import get_loader
from atlauncher_shared.logs import MAX_LINES, log_candidates, read_log


class LogFilesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.pdir = self.tmp / "profiles" / "superhot" / "MELON"
        self.gdir = self.tmp / "common" / "SUPERHOT"
        self.process_log = self.tmp / "logs" / "proton-superhot.log"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, path: Path, text: str, age: float = 0) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        t = time.time() - age
        os.utime(path, (t, t))
        return path

    def test_each_loader_names_its_own_log(self) -> None:
        ml = get_loader("melonloader")
        self.assertEqual(ml.log_name, "MelonLoader Latest.log")
        self.assertEqual(
            log_candidates(ml, "logoutput", self.pdir, self.gdir, self.process_log),
            [self.pdir / "melonloader" / "MelonLoader" / "Latest.log", self.gdir / "MelonLoader" / "Latest.log"],
        )
        self.assertEqual(log_candidates(ml, "preloader", self.pdir, self.gdir, self.process_log), [])
        for loader_id in ("bepinex", "bepinex_il2cpp"):
            bep = get_loader(loader_id)
            self.assertEqual(bep.log_name, "BepInEx LogOutput.log")
            self.assertEqual(
                log_candidates(bep, "logoutput", self.pdir, None, self.process_log),
                [self.pdir / "BepInEx" / "LogOutput.log"],
            )
            self.assertEqual(
                log_candidates(bep, "preloader", self.pdir, self.gdir, self.process_log)[0],
                self.pdir / "BepInEx" / "Preloader.log",
            )
        self.assertEqual(log_candidates(ml, "proton", self.pdir, self.gdir, self.process_log), [self.process_log])

    def test_the_newest_log_is_shown_and_only_its_end(self) -> None:
        ml = get_loader("melonloader")
        old = self._write(self.gdir / "MelonLoader" / "Latest.log", "started without its base folder", age=600)
        new = self._write(
            self.pdir / "melonloader" / "MelonLoader" / "Latest.log",
            "\n".join(f"line {i}" for i in range(MAX_LINES + 50)),
        )
        got = read_log(log_candidates(ml, "logoutput", self.pdir, self.gdir, self.process_log), "SUPERHOT", "MelonLoader")
        self.assertEqual(got["path"], str(new))
        self.assertTrue(got["exists"])
        self.assertEqual(got["content"].splitlines()[0], "line 50")
        self.assertEqual(len(got["content"].splitlines()), MAX_LINES)
        later = time.time() + 60  # The game was started again without AT Launcher: that log is the newest now
        os.utime(old, (later, later))
        got = read_log(log_candidates(ml, "logoutput", self.pdir, self.gdir, self.process_log), "SUPERHOT", "MelonLoader")
        self.assertEqual(got["path"], str(old))

    def test_missing_logs_say_why(self) -> None:
        got = read_log(
            log_candidates(get_loader("melonloader"), "logoutput", self.pdir, self.gdir, self.process_log),
            "SUPERHOT", "MelonLoader",
        )
        self.assertFalse(got["exists"])
        self.assertIn("Latest.log", got["path"])
        self.assertIn("SUPERHOT", got["content"])
        folder = get_loader("folder:Mods")  # Copies files; keeps no log of its own
        got = read_log(log_candidates(folder, "logoutput", self.pdir, self.gdir, self.process_log), "X", folder.display_name)
        self.assertEqual(got["path"], "")
        self.assertIn(folder.display_name, got["content"])


if __name__ == "__main__":
    unittest.main()
