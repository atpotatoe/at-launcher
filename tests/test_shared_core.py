"""Tests for atlauncher_shared: models, download helper, dependency order, loaders and route aliases."""

from __future__ import annotations

import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import Any

from atlauncher_shared.loaders import get_loader
from atlauncher_shared.loaders.bepinex import resolve_bepinex_destination
from atlauncher_shared.models import RemotePackage, RemoteVersion, remote_package_to_api, version_tuple
from atlauncher_shared.routes import describe_sources, thunderstore_route_alias
from atlauncher_shared.sources.base import ChecksumMismatchError, ModSource, download_verified


class _FakeResponse:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def raise_for_status(self) -> None:
        return None

    def iter_content(self, chunk_size: int = 1024):
        for i in range(0, len(self._data), chunk_size):
            yield self._data[i : i + chunk_size]


class _FakeSession:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.calls = 0

    def get(self, url: str, **_: Any) -> _FakeResponse:
        self.calls += 1
        return _FakeResponse(self.payload)


class _ListSource(ModSource):
    def __init__(self, packages: list[RemotePackage]) -> None:
        self._packages = packages

    def list_packages(self, game_key: str = "", force_refresh: bool = False) -> list[RemotePackage]:
        return self._packages


def _pkg(pid: str, deps: list[str] | None = None, version: str = "1.0.0") -> RemotePackage:
    return RemotePackage(
        source="test",
        id=pid,
        name=pid,
        versions=[RemoteVersion(version=version, download_url=f"https://example.invalid/{pid}.zip", dependencies=deps or [])],
    )


class SharedModelTests(unittest.TestCase):
    def test_version_tuple_is_loose(self) -> None:
        self.assertEqual(version_tuple("1.2"), (1, 2, 0))
        self.assertEqual(version_tuple("v1.5.78.11833"), (1, 5, 78, 11833))
        self.assertEqual(version_tuple("beta"), (0, 0, 0))
        self.assertGreater(version_tuple("1.10.0"), version_tuple("1.9.9"))

    def test_api_shape_matches_thunderstore_list_and_flags_updates(self) -> None:
        row = remote_package_to_api(_pkg("Satchel", version="0.8.12.0"), installed_version="0.8.0.0")
        expected_keys = {
            "full_name", "name", "owner", "version", "description", "downloads", "rating", "date_updated",
            "categories", "is_pinned", "is_deprecated", "has_nsfw", "icon_url", "package_url", "dependencies",
            "installed", "installed_version", "has_update", "source",
        }
        self.assertEqual(set(row), expected_keys)
        self.assertTrue(row["installed"] and row["has_update"])
        self.assertFalse(remote_package_to_api(_pkg("X"))["installed"])

    def test_install_order_puts_dependencies_first_and_skips_installed(self) -> None:
        src = _ListSource([
            _pkg("App", ["LibA", "LibB"]),
            _pkg("LibA", ["Core"]),
            _pkg("LibB", ["Core", "Missing"]),
            _pkg("Core"),
        ])
        warnings: list[str] = []
        order = [p.id for p in src.resolve_install_order(src.get_package("App"), progress_cb=warnings.append)]
        self.assertEqual(order, ["Core", "LibA", "LibB", "App"])
        self.assertTrue(any("Missing" in w for w in warnings))
        order2 = [p.id for p in src.resolve_install_order(src.get_package("app"), installed_ids={"core", "LibA"})]
        self.assertEqual(order2, ["LibB", "App"])

    def test_download_verified_checks_sha256_and_reuses_cache(self) -> None:
        payload = b"mod bytes" * 1000
        good = hashlib.sha256(payload).hexdigest()
        with tempfile.TemporaryDirectory() as tmpdir:
            dest = Path(tmpdir) / "a" / "mod.zip"
            sess = _FakeSession(payload)
            self.assertEqual(download_verified(sess, "https://x.invalid/m.zip", dest, sha256=good).read_bytes(), payload)
            download_verified(sess, "https://x.invalid/m.zip", dest, sha256=good.upper())
            self.assertEqual(sess.calls, 1, "a matching cached file must not be downloaded again")

            bad_dest = Path(tmpdir) / "b" / "mod.zip"
            with self.assertRaises(ChecksumMismatchError):
                download_verified(_FakeSession(payload), "https://x.invalid/m.zip", bad_dest, sha256="0" * 64)
            self.assertFalse(bad_dest.exists())
            self.assertEqual(list(bad_dest.parent.iterdir()), [], "no partial file may be left behind")


class SharedLoaderAndRouteTests(unittest.TestCase):
    def test_registry_falls_back_to_bepinex(self) -> None:
        self.assertEqual(get_loader("").id, "bepinex")
        self.assertEqual(get_loader("unknown").id, "bepinex")
        self.assertEqual(get_loader("bepinex_il2cpp").display_name, "BepInEx IL2CPP")

    def test_bepinex_layout_is_r2modman_compatible(self) -> None:
        loader = get_loader("bepinex")
        m = lambda p, pack=False, prefix="": resolve_bepinex_destination(p, "Auth-Mod", pack, prefix)  # noqa: E731
        self.assertEqual(m("Mod.dll"), Path("BepInEx/plugins/Auth-Mod/Mod.dll"))
        self.assertEqual(m("plugins/X/Mod.dll"), Path("BepInEx/plugins/Auth-Mod/X/Mod.dll"))
        self.assertEqual(m("BepInEx/config/c.cfg"), Path("BepInEx/config/c.cfg"))
        self.assertIsNone(m("manifest.json"))
        self.assertIsNone(m("../evil.dll"))
        self.assertIsNone(m("C:/win/evil.dll"))
        self.assertEqual(m("BepInExPack/winhttp.dll", True, "BepInExPack/"), Path("winhttp.dll"))
        self.assertIsNone(m("Other/winhttp.dll", True, "BepInExPack/"))
        self.assertEqual(loader.map_local_file("Local-X", "X.dll"), Path("BepInEx/plugins/Local-X/X.dll"))
        self.assertTrue(loader.is_config_path("BepInEx/config/a.cfg"))
        self.assertFalse(loader.is_config_path("BepInEx/plugins/a.cfg"))

    def test_online_routes_alias_thunderstore_only(self) -> None:
        self.assertEqual(thunderstore_route_alias("/api/mods/online", ""), "/api/thunderstore/packages")
        self.assertEqual(thunderstore_route_alias("/api/mods/online/install", "thunderstore"), "/api/thunderstore/install")
        self.assertEqual(thunderstore_route_alias("/api/mods/online", "hk_modlinks"), "/api/mods/online")
        self.assertEqual(thunderstore_route_alias("/api/state", ""), "/api/state")
        self.assertEqual(describe_sources(["thunderstore", "nexus"])[1], {"id": "nexus", "name": "Nexus Mods"})


class AppInstallerIntegrationTests(unittest.TestCase):
    """The Linux app's installer must place files exactly as before and record source/loader."""

    def _make_storage(self, tmp: Path):
        from atlauncher_app.core.storage import StorageManager
        from atlauncher_app.core.system_detect import detect_system

        cfg = tmp / "cfg" / "settings.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"data_dir": str(tmp / "data"), "migrated_tuxmodman": True}), encoding="utf-8")
        storage = StorageManager(detect_system(), config_path=cfg)
        storage.ensure_base_dirs()
        return storage

    def test_zip_install_uninstall_and_old_mods_json(self) -> None:
        from atlauncher_app.core.installer import ModInstaller
        from atlauncher_app.core.thunderstore import ThunderstoreClient

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            storage = self._make_storage(tmp)
            installer = ModInstaller(storage, ThunderstoreClient(storage))
            storage.create_profile("game", "Default")

            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("manifest.json", json.dumps({"name": "Cool", "author": "Auth", "version_number": "1.2.3"}))
                zf.writestr("plugins/Cool.dll", b"dll")
                zf.writestr("config/cool.cfg", b"cfg")
            zpath = tmp / "Cool.zip"
            zpath.write_bytes(buf.getvalue())

            mod, mods = installer.install_local_mod("game", "Default", zpath)
            pdir = storage.profile_dir("game", "Default")
            self.assertTrue((pdir / "BepInEx/plugins/Auth-Cool/Cool.dll").is_file())
            self.assertTrue((pdir / "BepInEx/config/cool.cfg").is_file())
            self.assertEqual((mod.effective_source, mod.loader, mod.version), ("local", "bepinex", "1.2.3"))

            dll = tmp / "Single.dll"
            dll.write_bytes(b"x")
            dmod, _ = installer.install_local_mod("game", "Default", dll)
            self.assertTrue((pdir / "BepInEx/plugins/Local-Single/Single.dll").is_file())
            self.assertEqual(dmod.loader, "bepinex")

            installer.set_mod_enabled("game", "Default", "Auth-Cool", False)
            self.assertTrue((pdir / "BepInEx/plugins/Auth-Cool/Cool.dll.old").is_file())
            installer.uninstall_mod("game", "Default", "Auth-Cool", keep_configs=True)
            self.assertFalse((pdir / "BepInEx/plugins/Auth-Cool").exists())
            self.assertTrue((pdir / "BepInEx/config/cool.cfg").is_file(), "configs are kept on uninstall")
            self.assertTrue((pdir / "BepInEx/plugins").is_dir(), "protected folders are never pruned")

            # mods.json written by v0.1.2 (no source/loader keys) still loads, and Thunderstore
            # update checks ignore mods from other sources
            (pdir / "mods.json").write_text(json.dumps([
                {"full_name": "Old-Mod", "version": "1.0.0", "installed_files": []},
                {"full_name": "Satchel", "version": "0.1.0", "source": "hk_modlinks", "loader": "hk_api"},
            ]), encoding="utf-8")
            loaded = storage.load_installed_mods("game", "Default")
            self.assertEqual([m.effective_source for m in loaded], ["thunderstore", "hk_modlinks"])
            self.assertEqual(ModInstaller.find_available_updates(loaded, []), {})


if __name__ == "__main__":
    unittest.main()
