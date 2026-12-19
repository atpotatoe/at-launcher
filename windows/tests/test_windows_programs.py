"""The Windows app also refuses programs as mods (a mod manager's .msi) and leaves installers out of mods."""

from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from atlauncher_shared.programs import NotAModError
from atlauncher_win.core.installer import ModInstaller
from atlauncher_win.core.storage import StorageManager
from atlauncher_win.core.system_detect import detect_system
from atlauncher_win.core.thunderstore import ThunderstoreClient


class WindowsProgramTests(unittest.TestCase):
    def test_installers_are_not_installed_as_mods(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            sys_info = detect_system(custom_steam_roots=[])
            sys_info.recommended_data_dir = str(tmp / "data")
            storage = StorageManager(sys_info, config_path=tmp / "cfg" / "settings.json")
            installer = ModInstaller(storage, ThunderstoreClient(storage))
            storage.create_profile("superhot", "Default")

            def install(name: str, entries: dict[str, bytes]):
                zpath = tmp / f"{name}.zip"
                with zipfile.ZipFile(zpath, "w") as zf:
                    for member, data in entries.items():
                        zf.writestr(member, data)
                return installer._install_zip_into_profile(
                    game_slug="superhot", profile_name="Default", zip_path=zpath, full_name=f"x-{name}",
                    name=name, author="x", version="1.0.0", loader_id="melonloader", source="thunderstore",
                )

            with self.assertRaises(NotAModError):
                install("GaleModManager", {"manifest.json": b"{}", "Gale_1.24.0_x64_en-US.msi": b"msi"})
            mods = install("Mod", {"Mods/Mod.dll": b"dll", "Mods/redist.msi": b"msi"})
            self.assertEqual([m.installed_files for m in mods], [["melonloader/Mods/Mod.dll"]])


if __name__ == "__main__":
    unittest.main()
