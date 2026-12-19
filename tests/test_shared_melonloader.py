"""MelonLoader support: pinned runtime source, mod layout, deploying only version.dll, the base-dir launch
argument, stray-file cleanup, loader switching and Slime Rancher 2 in the catalog.

Everything runs offline against fixtures and fake game folders; no real game, Steam or network is touched.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import Any, Optional
from unittest import mock

import requests

import atlauncher_shared.sources.melonloader as ml_source
from atlauncher_shared.deploy import LOADER_DEPLOY_MANIFEST
from atlauncher_shared.launch_prep import game_dir_backup_root, prepare_in_folder_loader, restore_game_dir, space_free_dir
from atlauncher_shared.loaders import get_loader, loader_choices
from atlauncher_shared.loaders.base import find_unity_windows_exe, pe_architecture
from atlauncher_shared.loaders.melonloader import ML_PACKAGE_ID, runtime_architecture
from atlauncher_shared.service import OnlineModsService, prepare_modded_launch
from atlauncher_shared.sources.melonloader import MelonLoaderSource

X64, X86 = 0x8664, 0x014C


def _pe(machine: int, tag: bytes = b"") -> bytes:
    head = bytearray(64)
    head[:2] = b"MZ"
    head[60:64] = (64).to_bytes(4, "little")
    return bytes(head) + b"PE\x00\x00" + machine.to_bytes(2, "little") + b"\x00" * 18 + tag


def _zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _ml_release(machine: int) -> bytes:
    return _zip({
        "version.dll": _pe(machine, b"melon proxy"),
        "MelonLoader/net6/MelonLoader.dll": b"ml net6",
        "MelonLoader/net35/MelonLoader.dll": b"ml net35",
        "MelonLoader/Documentation/LICENSE.md": b"Apache-2.0",
    })


RELEASES = {"x64": _ml_release(X64), "x86": _ml_release(X86)}


def _fixture_assets() -> dict[str, tuple[str, int, str]]:
    return {
        arch: (f"MelonLoader.{arch}.zip", len(data), hashlib.sha256(data).hexdigest())
        for arch, data in RELEASES.items()
    }


class _Resp:
    def __init__(self, data: bytes, status: int = 200) -> None:
        self.content = data
        self.status_code = status

    def __enter__(self) -> "_Resp":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))

    def iter_content(self, chunk_size: int = 1024):
        for i in range(0, len(self.content), chunk_size):
            yield self.content[i : i + chunk_size]


class _FakeGitHub:
    def __init__(self) -> None:
        self.offline = False
        self.urls: list[str] = []

    def get(self, url: str, **_: Any) -> _Resp:
        self.urls.append(url)
        if self.offline:
            raise requests.ConnectionError("offline")
        for arch, data in RELEASES.items():
            if url == ml_source.DOWNLOAD_BASE.format(version=ml_source.RELEASE["version"], file=f"MelonLoader.{arch}.zip"):
                return _Resp(data)
        return _Resp(b"", 404)


class _MLGame:
    """Minimal game object with what the service and loader use."""

    def __init__(self, slug: str = "sr2-test") -> None:
        self.slug = slug
        self.name = "Slime Rancher 2 (test)"
        self.mod_loader = "melonloader"
        self.is_windows_game = True
        self.online_sources: list[str] = []
        self.exe_names = ["Slime.exe"]
        self.nexus_domain = "slimerancher2"


def _make_game_dir(root: Path, machine: int = X64) -> Path:
    """Windows IL2CPP build: Slime.exe next to Slime_Data, GameAssembly.dll, and a version.dll of the game's own."""
    gdir = root / "Slime Rancher 2"
    (gdir / "Slime_Data" / "il2cpp_data").mkdir(parents=True)
    (gdir / "Slime_Data" / "il2cpp_data" / "global-metadata.dat").write_bytes(b"meta")
    (gdir / "Slime.exe").write_bytes(_pe(machine, b"game"))
    (gdir / "GameAssembly.dll").write_bytes(b"il2cpp code")
    (gdir / "version.dll").write_bytes(b"the game's own version.dll")
    return gdir


class MelonLoaderLayoutTests(unittest.TestCase):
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
        self.web = _FakeGitHub()
        self._assets = mock.patch.dict(ml_source.RELEASE["assets"], _fixture_assets())
        self._assets.start()
        self.game = _MLGame()
        self.game_dir = _make_game_dir(self.tmp)
        self.service = OnlineModsService(
            self.storage,
            self.installer,
            {"melonloader": MelonLoaderSource(self.web, self.tmp / "cache", self.tmp / "dl")},
            game_dir_fn=lambda g: self.game_dir,
        )
        self.storage.create_profile(self.game.slug, "Default")
        self.pdir = self.storage.profile_dir(self.game.slug, "Default")
        self.base = self.pdir / "melonloader"
        self.loader = get_loader("melonloader")
        self.backup_root = game_dir_backup_root(self.storage.data_dir, self.game.slug)

    def tearDown(self) -> None:
        self._assets.stop()
        self._tmp.cleanup()

    def _snapshot(self) -> dict[str, str]:
        return {
            p.relative_to(self.game_dir).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(self.game_dir.rglob("*"))
            if p.is_file()
        }

    def _mods(self):
        return self.storage.load_installed_mods(self.game.slug, "Default")

    def _deploy(self) -> Optional[str]:
        return prepare_in_folder_loader(
            self.loader, self.game_dir, self.pdir, "Default", self._mods(), self.backup_root, is_game_running=lambda d: []
        )

    def _import(self, name: str, data: bytes):
        src = self.tmp / "imports" / name
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(data)
        mod, _ = self.installer.install_local_mod(self.game.slug, "Default", src, loader_id="melonloader")
        return mod

    def test_runtime_installs_once_from_the_pinned_release(self) -> None:
        self.assertFalse(self.loader.is_runtime_ready(self.pdir))
        self.assertEqual(self.service.ensure_runtime(self.game), [ML_PACKAGE_ID])
        self.assertTrue((self.base / "version.dll").is_file())
        self.assertEqual((self.base / "MelonLoader" / "net6" / "MelonLoader.dll").read_bytes(), b"ml net6")
        self.assertTrue((self.base / "MelonLoader" / "Documentation" / "LICENSE.md").is_file())  # Its license stays
        self.assertEqual(runtime_architecture(self.pdir), "x64")
        rt = next(m for m in self._mods() if m.full_name == ML_PACKAGE_ID)
        self.assertTrue(rt.is_bepinex_pack)  # The "runtime" flag
        self.assertEqual((rt.version, rt.loader, rt.effective_source), ("0.7.3", "melonloader", "melonloader"))
        self.assertEqual(self.web.urls, ["https://github.com/LavaGang/MelonLoader/releases/download/v0.7.3/MelonLoader.x64.zip"])

        # Already there: nothing downloaded again
        self.assertEqual(self.service.ensure_runtime(self.game), [])
        self.assertEqual(len(self.web.urls), 1)

    def test_32_bit_game_gets_the_x86_build(self) -> None:
        self.game_dir = _make_game_dir(self.tmp / "x86", machine=X86)
        self.assertEqual(self.service.game_arch(self.game), "x86")
        self.service.ensure_runtime(self.game)
        self.assertEqual(runtime_architecture(self.pdir), "x86")

    def test_tampered_download_is_rejected(self) -> None:
        bad = dict(_fixture_assets())
        bad["x64"] = (bad["x64"][0], bad["x64"][1], "0" * 64)
        with mock.patch.dict(ml_source.RELEASE["assets"], bad):
            err = prepare_modded_launch(self.service, self.game)
        self.assertIn("MelonLoader", err)
        self.assertFalse(self.loader.is_runtime_ready(self.pdir))

    def test_offline_launch_reports_instead_of_starting_half_modded(self) -> None:
        self.web.offline = True
        err = prepare_modded_launch(self.service, self.game)
        self.assertIn("MelonLoader no está instalado en este perfil y descargarlo necesita internet", err)
        self.assertIn("Iniciar Vanilla", err)

    def test_mod_archives_land_in_melonloader_folders(self) -> None:
        self.service.ensure_runtime(self.game)
        loose = self._import("CoolMod.dll", b"cool mod")
        self.assertEqual(loose.installed_files, ["melonloader/Mods/CoolMod.dll"])

        pack = self._import("CoolPack.zip", _zip({
            "CoolPack-1.2/Mods/A.dll": b"a",
            "CoolPack-1.2/UserLibs/Lib.dll": b"lib",
            "CoolPack-1.2/userdata/cool.cfg": b"x=1",
            "CoolPack-1.2/README.md": b"docs",
        }))
        self.assertEqual(
            pack.installed_files,
            ["melonloader/Mods/A.dll", "melonloader/UserData/cool.cfg", "melonloader/UserLibs/Lib.dll"],
        )
        self.assertFalse(pack.is_bepinex_pack)

        flat = self._import("Flat.zip", _zip({"B.dll": b"b", "readme.txt": b"r", "version.dll": b"bundled proxy", "B.json": b"{}"}))
        self.assertEqual(flat.installed_files, ["melonloader/Mods/B.dll", "melonloader/Mods/B.json"])
        self.assertTrue((self.base / "version.dll").read_bytes().startswith(b"MZ"))  # The runtime's proxy was kept

        # Disabled mods are renamed *.dll.old, which MelonLoader does not load
        self.installer.set_mod_enabled(self.game.slug, "Default", pack.full_name, False)
        self.assertTrue((self.base / "Mods" / "A.dll.old").is_file())
        self.assertFalse((self.base / "Mods" / "A.dll").exists())

        self.installer.uninstall_mod(self.game.slug, "Default", flat.full_name)
        self.assertFalse((self.base / "Mods" / "B.dll").exists())
        self.assertTrue((self.base / "Mods" / "CoolMod.dll").is_file())
        self.assertTrue((self.base / "Mods").is_dir())

    def test_repacked_runtime_with_a_wrapper_folder_is_recognised(self) -> None:
        names = ["MelonLoader v0.7.3/version.dll", "MelonLoader v0.7.3/MelonLoader/net6/MelonLoader.dll"]
        self.assertEqual(self.loader.detect_runtime_archive("LavaGang-MelonLoader", names), (True, "MelonLoader v0.7.3/"))
        self.assertEqual(
            self.loader.map_archive_member("MelonLoader v0.7.3/MelonLoader/net6/MelonLoader.dll", "x", True, "MelonLoader v0.7.3/"),
            Path("melonloader/MelonLoader/net6/MelonLoader.dll"),
        )
        # A mod that only has a dll named like the proxy is not the runtime
        self.assertEqual(self.loader.detect_runtime_archive("Some-Mod", ["version.dll", "Mods/X.dll"])[0], False)

    def test_deploy_copies_only_the_proxy_and_vanilla_restores_the_exact_game(self) -> None:
        before = self._snapshot()
        self.assertIn("MelonLoader", self._deploy())  # Runtime missing: nothing touched
        self.assertEqual(self._snapshot(), before)

        self.service.ensure_runtime(self.game)
        self._import("CoolMod.dll", b"cool mod")
        self.assertIsNone(self._deploy())
        after = self._snapshot()
        self.assertEqual(set(after) - set(before), {LOADER_DEPLOY_MANIFEST})  # Only version.dll changed in place
        self.assertEqual((self.game_dir / "version.dll").read_bytes(), (self.base / "version.dll").read_bytes())
        self.assertFalse((self.game_dir / "Mods").exists())  # Mods stay in the profile

        # The game started from the Steam library while deployed: MelonLoader writes its config and logs here
        (self.game_dir / "UserData").mkdir()
        (self.game_dir / "UserData" / "Loader.cfg").write_text("[loader]", encoding="utf-8")
        (self.game_dir / "MelonLoader" / "Logs").mkdir(parents=True)
        (self.game_dir / "MelonLoader" / "Latest.log").write_text("log", encoding="utf-8")
        (self.game_dir / "MelonLoader" / "Logs" / "26-12-18_10-00-00.log").write_text("log", encoding="utf-8")
        self.assertIsNone(self._deploy())  # The next modded launch keeps working

        self.assertIsNone(restore_game_dir(self.game_dir, self.backup_root, is_game_running=lambda d: []))
        self.assertEqual(self._snapshot(), before)
        self.assertFalse((self.game_dir / "UserData").exists())
        self.assertFalse((self.game_dir / "MelonLoader").exists())
        self.assertFalse(self.backup_root.exists())

    def test_folders_the_game_already_had_are_never_cleaned(self) -> None:
        (self.game_dir / "UserData").mkdir()
        (self.game_dir / "UserData" / "save.dat").write_bytes(b"save")
        self.service.ensure_runtime(self.game)
        self.assertIsNone(self._deploy())
        (self.game_dir / "UserData" / "Loader.cfg").write_text("[loader]", encoding="utf-8")
        self.assertIsNone(restore_game_dir(self.game_dir, self.backup_root, is_game_running=lambda d: []))
        self.assertEqual((self.game_dir / "UserData" / "save.dat").read_bytes(), b"save")
        self.assertTrue((self.game_dir / "UserData" / "Loader.cfg").exists())  # Can't tell it apart: left alone

    def test_refuses_native_linux_build_and_wrong_architecture(self) -> None:
        self.service.ensure_runtime(self.game)
        native = self.tmp / "native"
        (native / "Slime_Data").mkdir(parents=True)
        (native / "Slime.x86_64").write_bytes(b"\x7fELF")
        err = prepare_in_folder_loader(self.loader, native, self.pdir, "Default", self._mods(), self.backup_root, is_game_running=lambda d: [])
        self.assertIn("Linux", err)
        self.assertFalse((native / "version.dll").exists())

        (self.game_dir / "Slime.exe").write_bytes(_pe(X86, b"game"))  # The profile has the x64 build
        before = self._snapshot()
        err = self._deploy()
        self.assertIn("32 bits", err)
        self.assertEqual(self._snapshot(), before)

    def test_launch_argument_points_at_the_profile(self) -> None:
        args = self.loader.launch_args(self.pdir, lambda p: f"<{p}>")
        self.assertEqual(args, [f"--melonloader.basedir=<{self.base}>"])
        self.assertEqual(self.loader.deploy_files(self.pdir, self.game_dir), {"version.dll": self.base / "version.dll"})
        self.assertEqual(self.loader.wine_dll_overrides, ("version",))


class SpaceFreePathTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_paths_without_spaces_are_used_as_they_are(self) -> None:
        target = self.tmp / "profiles" / "Default" / "melonloader"
        target.mkdir(parents=True)
        self.assertEqual(space_free_dir(target, self.tmp / "links", "k"), str(target))
        self.assertFalse((self.tmp / "links").exists())

    @unittest.skipUnless(os.name == "posix", "symlinks")
    def test_spaces_get_a_link_that_follows_the_profile(self) -> None:
        target = self.tmp / "profiles" / "My Mods" / "melonloader"
        target.mkdir(parents=True)
        link = space_free_dir(target, self.tmp / "links", "sr2-My Mods")
        self.assertNotIn(" ", link)
        self.assertEqual(Path(link).resolve(), target.resolve())
        self.assertEqual(space_free_dir(target, self.tmp / "links", "sr2-My Mods"), link)  # Reused

        # The profile moved (renamed): the link is repointed
        other = self.tmp / "profiles" / "Other Mods" / "melonloader"
        other.mkdir(parents=True)
        self.assertEqual(Path(space_free_dir(other, self.tmp / "links", "sr2-My Mods")).resolve(), other.resolve())

        # Something that isn't our link sits there: leave it, use the real path
        (self.tmp / "links" / "taken").write_text("x", encoding="utf-8")
        self.assertEqual(space_free_dir(target, self.tmp / "links", "taken"), str(target))


@unittest.skipUnless(os.name == "posix", "runs /bin/true as the Steam client")
class LinuxLauncherMelonLoaderTests(unittest.TestCase):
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
        self.system = detect_system()
        self.storage = StorageManager(self.system, config_path=cfg)
        self.storage.ensure_base_dirs()
        self.storage.settings.steam_executable = "/bin/true"  # Stands in for Steam: ignores its arguments
        self.installer = ModInstaller(self.storage, ThunderstoreClient(self.storage))
        self.game_dir = _make_game_dir(self.tmp)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_steam_launch_gets_the_base_dir_and_vanilla_takes_the_proxy_out(self) -> None:
        from atlauncher_app.core.launcher import GameLauncher
        from atlauncher_app.models import GameDef

        game = GameDef(slug="slime-rancher-2", name="Slime Rancher 2", steam_appid="1657630", mod_loader="melonloader", exe_names=["Slime.exe"])
        game.detected_install_dir = str(self.game_dir)
        profile = "My Mods"  # A space: Steam must still get the path in one argument
        self.storage.create_profile(game.slug, profile)
        zpath = self.tmp / "ml.zip"
        zpath.write_bytes(RELEASES["x64"])
        self.installer._install_zip_into_profile(
            game_slug=game.slug, profile_name=profile, zip_path=zpath, full_name=ML_PACKAGE_ID, name="MelonLoader",
            author="LavaGang", version="0.7.3", loader_id="melonloader", source="melonloader",
        )
        original_proxy = (self.game_dir / "version.dll").read_bytes()

        launcher = GameLauncher(self.system, self.storage)
        logs: list[str] = []
        res = launcher.launch(game, profile, modded=True, log_cb=logs.append)
        self.assertTrue(res.ok, res.message)
        res.process.wait(timeout=10)
        self.assertEqual(res.command[:3], ["/bin/true", "-applaunch", "1657630"])
        basedir_args = [a for a in res.command if a.startswith("--melonloader.basedir=")]
        self.assertEqual(len(basedir_args), 1)
        wine_path = basedir_args[0].split("=", 1)[1]
        self.assertTrue(wine_path.startswith("Z:\\"))
        self.assertNotIn(" ", wine_path)
        unix_path = Path(wine_path[2:].replace("\\", "/"))
        self.assertEqual(unix_path.resolve(), (self.storage.profile_dir(game.slug, profile) / "melonloader").resolve())
        self.assertFalse(any(a.startswith("--doorstop") for a in res.command))
        self.assertEqual((self.game_dir / "version.dll").read_bytes()[:2], b"MZ")

        res = launcher.launch(game, profile, modded=False, log_cb=logs.append)
        self.assertTrue(res.ok, res.message)
        res.process.wait(timeout=10)
        self.assertFalse(any(a.startswith("--melonloader") for a in res.command))
        self.assertEqual((self.game_dir / "version.dll").read_bytes(), original_proxy)
        self.assertFalse((self.game_dir / LOADER_DEPLOY_MANIFEST).exists())

    def test_proton_prefix_loads_the_proxy_native_first(self) -> None:
        from atlauncher_app.core.launcher import GameLauncher
        from atlauncher_app.core.proton_reg import get_dll_override
        from atlauncher_app.models import GameDef

        compat = self.tmp / "compatdata" / "1657630"
        (compat / "pfx").mkdir(parents=True)
        (compat / "pfx" / "user.reg").write_text("WINE REGISTRY Version 2\n\n[Software\\\\Wine\\\\DllOverrides] 1\n", encoding="utf-8")
        game = GameDef(slug="slime-rancher-2", name="Slime Rancher 2", steam_appid="1657630", mod_loader="melonloader", exe_names=["Slime.exe"])
        game.detected_install_dir = str(self.game_dir)
        game.detected_compatdata_dir = str(compat)
        self.storage.create_profile(game.slug, "Default")
        zpath = self.tmp / "ml.zip"
        zpath.write_bytes(RELEASES["x64"])
        self.installer._install_zip_into_profile(
            game_slug=game.slug, profile_name="Default", zip_path=zpath, full_name=ML_PACKAGE_ID, name="MelonLoader",
            author="LavaGang", version="0.7.3", loader_id="melonloader", source="melonloader",
        )
        launcher = GameLauncher(self.system, self.storage)
        res = launcher.launch(game, "Default", modded=True)
        self.assertTrue(res.ok, res.message)
        res.process.wait(timeout=10)
        self.assertEqual(get_dll_override(compat, "version"), "native,builtin")
        self.assertIsNone(get_dll_override(compat, "winhttp"))  # BepInEx's proxy is not needed here
        launcher.launch(game, "Default", modded=False).process.wait(timeout=10)

    def test_direct_wine_launch_sets_the_override_and_base_dir(self) -> None:
        from atlauncher_app.core.launcher import GameLauncher
        from atlauncher_app.models import GameDef

        record = self.tmp / "wine-call.json"
        fake_wine = self.tmp / "fake-wine"
        fake_wine.write_text(
            "#!/usr/bin/env python3\nimport json, os, sys\n"
            f"json.dump({{'args': sys.argv[1:], 'overrides': os.environ.get('WINEDLLOVERRIDES', '')}}, open({str(record)!r}, 'w'))\n",
            encoding="utf-8",
        )
        fake_wine.chmod(0o755)
        self.system.wine_executable = str(fake_wine)
        game = GameDef(slug="sr2-local", name="SR2 local", mod_loader="melonloader", exe_path=str(self.game_dir / "Slime.exe"),
                       origin="local", is_custom=True, is_local_only=True, runner="wine")
        game.detected_install_dir = str(self.game_dir)
        self.storage.create_profile(game.slug, "Default")
        zpath = self.tmp / "ml.zip"
        zpath.write_bytes(RELEASES["x64"])
        self.installer._install_zip_into_profile(
            game_slug=game.slug, profile_name="Default", zip_path=zpath, full_name=ML_PACKAGE_ID, name="MelonLoader",
            author="LavaGang", version="0.7.3", loader_id="melonloader", source="melonloader",
        )
        launcher = GameLauncher(self.system, self.storage)
        res = launcher.launch(game, "Default", modded=True)
        self.assertTrue(res.ok, res.message)
        res.process.wait(timeout=10)
        call = json.loads(record.read_text(encoding="utf-8"))
        self.assertIn("version=n,b", call["overrides"].split(";"))
        self.assertNotIn("winhttp=n,b", call["overrides"])
        self.assertTrue(call["args"][1].startswith("--melonloader.basedir=Z:\\"))
        launcher.launch(game, "Default", modded=False).process.wait(timeout=10)


class CatalogAndLoaderSwitchTests(unittest.TestCase):
    def test_slime_rancher_2_is_a_melonloader_game_in_both_apps(self) -> None:
        from atlauncher_app.games_catalog import get_catalog_and_custom_games
        from windows.atlauncher_win.games_catalog import get_catalog_and_custom_games as win_catalog

        for catalog in (get_catalog_and_custom_games, win_catalog):
            sr2 = {g.slug: g for g in catalog([])}["slime-rancher-2"]
            self.assertEqual((sr2.mod_loader, sr2.steam_appid, sr2.nexus_domain), ("melonloader", "1657630", "slimerancher2"))
            self.assertFalse(sr2.has_thunderstore)
            self.assertEqual(sr2.online_sources, ["nexus"])
        # No Nexus source in this build yet, and MelonLoader's own source is never a browsable list
        service = OnlineModsService(None, None, {"melonloader": object()})  # type: ignore[arg-type]
        self.assertEqual(service.available_sources(sr2), [])

    def test_hollow_knight_list_needs_the_modding_api(self) -> None:
        from atlauncher_app.games_catalog import get_catalog_and_custom_games

        service = OnlineModsService(None, None, {"hk_modlinks": object()})  # type: ignore[arg-type]
        hk = {g.slug: g for g in get_catalog_and_custom_games([])}["hollow-knight"]
        self.assertEqual(service.available_sources(hk), ["hk_modlinks"])
        hk.mod_loader = "melonloader"
        self.assertEqual(service.available_sources(hk), [])

    def test_picking_a_loader_is_saved_as_the_users_choice(self) -> None:
        from atlauncher_app.games_catalog import get_catalog_and_custom_games
        from atlauncher_shared.game_entries import set_game_mod_loader

        custom: list[dict] = []
        ror2 = {g.slug: g for g in get_catalog_and_custom_games(custom)}["riskofrain2"]
        cleaned: list[str] = []
        set_game_mod_loader(custom, ror2, "melonloader", lambda: cleaned.append("clean"))
        self.assertEqual(cleaned, ["clean"])  # The old loader's files leave the game folder first
        self.assertEqual((custom[0]["mod_loader"], custom[0]["mod_loader_custom"]), ("melonloader", True))
        self.assertEqual({g.slug: g for g in get_catalog_and_custom_games(custom)}["riskofrain2"].mod_loader, "melonloader")

        # Back to BepInEx: a choice too, even though it is the built-in loader
        game = {g.slug: g for g in get_catalog_and_custom_games(custom)}["riskofrain2"]
        set_game_mod_loader(custom, game, "bepinex", lambda: None)
        self.assertEqual({g.slug: g for g in get_catalog_and_custom_games(custom)}["riskofrain2"].mod_loader, "bepinex")
        self.assertEqual(len(custom), 1)

        with self.assertRaises(ValueError):
            set_game_mod_loader(custom, game, "not-a-loader")

        def running() -> None:
            raise RuntimeError("El juego parece estar abierto")

        game = {g.slug: g for g in get_catalog_and_custom_games(custom)}["riskofrain2"]
        with self.assertRaises(RuntimeError):
            set_game_mod_loader(custom, game, "melonloader", running)
        self.assertEqual(custom[0]["mod_loader"], "bepinex")  # Nothing saved

    def test_loader_choices_offer_game_specific_loaders_only_to_their_game(self) -> None:
        # "folder" (a mod folder, no loader) is always last
        self.assertEqual([c["id"] for c in loader_choices("bepinex", "")], ["bepinex", "bepinex_il2cpp", "melonloader", "folder"])
        self.assertEqual([c["id"] for c in loader_choices("bepinex", "hk_api")][-2:], ["hk_api", "folder"])


class PeHeaderTests(unittest.TestCase):
    def test_reads_architecture_and_finds_the_unity_exe(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            gdir = _make_game_dir(Path(d))
            self.assertEqual(pe_architecture(gdir / "Slime.exe"), "x64")
            self.assertIsNone(pe_architecture(gdir / "GameAssembly.dll"))  # Not a PE file in this fixture
            self.assertEqual(find_unity_windows_exe(gdir), gdir / "Slime.exe")
            (gdir / "UnityCrashHandler64.exe").write_bytes(_pe(X64))
            self.assertEqual(find_unity_windows_exe(gdir, ["UnityCrashHandler64.exe"]), gdir / "UnityCrashHandler64.exe")


if __name__ == "__main__":
    unittest.main()
