"""Programs are not mods: a mod manager's .msi or a setup .exe is refused, never copied into a profile."""

from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

from atlauncher_app.core.installer import ModInstaller
from atlauncher_app.core.storage import StorageManager
from atlauncher_app.core.system_detect import detect_system
from atlauncher_app.models import PackageVersion, ThunderstorePackage
from atlauncher_shared.programs import NotAModError, check_is_mod

GALE = {  # What Thunderstore's Kesomannen-GaleModManager package holds
    "manifest.json": b"{}",
    "icon.png": b"png",
    "README.md": b"# Gale",
    "Gale_1.24.0_x64_en-US.msi": b"msi",
}


class CheckIsModTests(unittest.TestCase):
    def test_packages_made_only_of_programs_are_refused(self) -> None:
        for files in (
            list(GALE),
            ["SRML.Installer.exe", "readme.txt"],
            ["Setup/MyTool.exe", "Setup/MyTool.msi", "LICENSE"],
            ["tool.AppImage"],
        ):
            with self.subTest(files=files), self.assertRaises(NotAModError) as caught:
                check_is_mod("Gale", files)
            self.assertIn("no es un mod", str(caught.exception))

    def test_mods_pass(self) -> None:
        for files in (
            ["Mods/SuperAmmo.dll"],
            ["plugins/Mod.dll", "plugins/Helper.exe"],  # A helper program next to the mod is fine
            ["manifest.json", "icon.png", "README.md"],  # Nothing to judge (a modpack): left to the loader
            ["Mods/", "Mods/a.dll"],
            [],
        ):
            with self.subTest(files=files):
                check_is_mod("Mod", files)


class _Client:
    """Stands in for Thunderstore: each version's download is a prepared zip."""

    def __init__(self, zips: dict[str, Path]) -> None:
        self.zips = zips

    def download_package_zip(self, ver: PackageVersion, progress_cb=None) -> Path:
        return self.zips[ver.full_name]


def _pkg(full_name: str, version: str, deps: list[str] | None = None) -> ThunderstorePackage:
    owner, name = full_name.split("-", 1)
    ver = PackageVersion(
        name=name, full_name=f"{full_name}-{version}", version_number=version, description="", icon="",
        download_url="", downloads=0, date_created="", website_url="", is_active=True, file_size=0,
        dependencies=list(deps or []),
    )
    return ThunderstorePackage(
        name=name, full_name=full_name, owner=owner, package_url="", donation_link=None, date_created="",
        date_updated="", uuid4="", rating_score=0, is_pinned=False, is_deprecated=False, has_nsfw_content=False,
        categories=[], versions=[ver],
    )


class InstallerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        cfg = self.tmp / "cfg" / "settings.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"data_dir": str(self.tmp / "data"), "migrated_tuxmodman": True}), encoding="utf-8")
        self.storage = StorageManager(detect_system(), config_path=cfg)
        self.storage.ensure_base_dirs()
        self.zips: dict[str, Path] = {}
        self.installer = ModInstaller(self.storage, _Client(self.zips))
        self.storage.create_profile("superhot", "Default")
        self.pdir = self.storage.profile_dir("superhot", "Default")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _zip(self, name: str, entries: dict[str, bytes]) -> Path:
        path = self.tmp / f"{name}.zip"
        with zipfile.ZipFile(path, "w") as zf:
            for member, data in entries.items():
                zf.writestr(member, data)
        return path

    def _install(self, full_name: str, entries: dict[str, bytes], version: str = "1.0.0"):
        return self.installer._install_zip_into_profile(
            game_slug="superhot", profile_name="Default", zip_path=self._zip(f"{full_name}-{version}", entries),
            full_name=full_name, name=full_name.split("-", 1)[1], author=full_name.split("-", 1)[0],
            version=version, loader_id="melonloader", source="thunderstore",
        )

    def test_an_installer_package_is_refused_and_a_refused_update_keeps_the_mod(self) -> None:
        with self.assertRaises(NotAModError):
            self._install("Kesomannen-GaleModManager", GALE)
        self.assertEqual(self.storage.load_installed_mods("superhot", "Default"), [])
        self.assertEqual(list(self.pdir.rglob("*.msi")), [])

        self._install("Someone-Tool", {"Mods/Tool.dll": b"dll"})
        with self.assertRaises(NotAModError):  # Its next version is only an installer
            self._install("Someone-Tool", {"ToolSetup.exe": b"exe"}, version="2.0.0")
        (mod,) = self.storage.load_installed_mods("superhot", "Default")
        self.assertEqual(mod.version, "1.0.0")
        self.assertTrue((self.pdir / "melonloader" / "Mods" / "Tool.dll").is_file())

    def test_installers_inside_a_mod_are_left_out(self) -> None:
        mods = self._install("Someone-Mod", {"Mods/Mod.dll": b"dll", "Mods/redist.msi": b"msi", "Mods/Helper.exe": b"exe"})
        self.assertEqual(mods[0].installed_files, ["melonloader/Mods/Helper.exe", "melonloader/Mods/Mod.dll"])

    def test_a_single_program_file_is_refused(self) -> None:
        src = self.tmp / "Gale_1.24.0_x64_en-US.msi"
        src.write_bytes(b"msi")
        with self.assertRaises(NotAModError):
            self.installer.install_single_file(
                game_slug="superhot", profile_name="Default", src_file=src, file_name=src.name,
                full_name="Nexus-Gale", name="Gale", author="x", version="1", loader_id="melonloader",
            )
        self.assertEqual(self.storage.load_installed_mods("superhot", "Default"), [])

    def test_a_program_dependency_is_skipped_and_the_mod_still_installs(self) -> None:
        gale = _pkg("Kesomannen-GaleModManager", "1.24.0")
        mod = _pkg("Someone-Mod", "1.0.0", deps=["Kesomannen-GaleModManager-1.24.0"])
        self.zips[gale.latest.full_name] = self._zip("gale", GALE)
        self.zips[mod.latest.full_name] = self._zip("mod", {"Mods/Mod.dll": b"dll"})
        said: list[str] = []
        mods = self.installer.install_package(
            game=SimpleNamespace(slug="superhot", mod_loader="melonloader"), profile_name="Default",
            pkg=mod, packages_index=[gale, mod], progress_cb=said.append,
        )
        self.assertEqual([m.full_name for m in mods], ["Someone-Mod"])
        self.assertTrue(any(m.startswith("Aviso: GaleModManager no es un mod") for m in said), said)


class UpdateAllRouteTests(unittest.TestCase):
    def test_update_all_skips_a_program_and_updates_the_rest(self) -> None:
        import os
        import urllib.error
        import urllib.request
        from unittest import mock

        from atlauncher_app.models import InstalledMod
        from atlauncher_app.server import BackendContext, start_api_server

        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            cfg = tmp / "cfg" / "atlauncher" / "settings.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text(json.dumps({"data_dir": str(tmp / "data"), "migrated_tuxmodman": True}), encoding="utf-8")
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(tmp / "cfg")}), \
                    mock.patch("atlauncher_shared.nexus_auth.NexusKeyStore.__init__.__defaults__", (None, 3.0)):
                ctx = BackendContext()
            slug = "content-warning"  # Built in, with Thunderstore
            prof = ctx.storage.get_active_profile(slug)
            ctx.storage.create_profile(slug, prof)
            ctx.storage.save_installed_mods(slug, prof, [  # Installed before AT Launcher refused programs
                InstalledMod(full_name="Kesomannen-GaleModManager", name="GaleModManager", author="Kesomannen",
                             version="1.0.0", source="thunderstore"),
                InstalledMod(full_name="Someone-Mod", name="Mod", author="Someone", version="1.0.0",
                             source="thunderstore"),
            ])
            gale, mod = _pkg("Kesomannen-GaleModManager", "2.0.0"), _pkg("Someone-Mod", "2.0.0")
            zips: dict[str, Path] = {}
            for pkg, entries in ((gale, GALE), (mod, {"plugins/Mod.dll": b"dll"})):
                zips[pkg.latest.full_name] = tmp / f"{pkg.name}.zip"
                with zipfile.ZipFile(zips[pkg.latest.full_name], "w") as zf:
                    for member, data in entries.items():
                        zf.writestr(member, data)
            ctx.installer.client = _Client(zips)
            ctx.ts_client.get_packages = lambda game, force_refresh=False: [gale, mod]  # type: ignore[method-assign]
            srv, url = start_api_server(ctx, port=0)
            try:
                req = urllib.request.Request(
                    url + "/api/mods/update", data=json.dumps({"game": slug}).encode(),
                    headers={"Content-Type": "application/json", "X-AT-Token": ctx.api_token},
                )
                with urllib.request.urlopen(req, timeout=60) as r:
                    res = json.loads(r.read())
            finally:
                srv.shutdown()
                srv.server_close()
            self.assertEqual(res["updated_count"], 1)
            self.assertEqual(res["errors"], ["GaleModManager: es un programa, no un mod"])
            versions = {m.full_name: m.version for m in ctx.storage.load_installed_mods(slug, prof)}
            self.assertEqual(versions, {"Kesomannen-GaleModManager": "1.0.0", "Someone-Mod": "2.0.0"})


if __name__ == "__main__":
    unittest.main()
