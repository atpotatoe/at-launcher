"""Phase 7.2: `.7z` and `.rar` mods, opened as a temporary `.zip` and installed through the zip code."""

from __future__ import annotations

import io
import json
import os
import stat
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest import mock

from atlauncher_shared import archives
from atlauncher_shared.archives import ArchiveError, zip_view


def _has(module: str) -> bool:
    try:
        __import__(module)
        return True
    except (ImportError, OSError):
        return False


HAS_PY7ZR = _has("py7zr")
HAS_LIBARCHIVE = _has("libarchive")


def _7z(entries: dict[str, bytes], password: str = "") -> bytes:
    import py7zr  # type: ignore[import-not-found]

    buf = io.BytesIO()
    with py7zr.SevenZipFile(buf, "w", password=password or None) as z:
        for name, data in entries.items():
            z.writestr(data, name)
    return buf.getvalue()


def _rar_block(head_type: int, flags: int, body: bytes) -> bytes:
    rest = struct.pack("<BHH", head_type, flags, 7 + len(body)) + body
    return struct.pack("<H", zlib.crc32(rest) & 0xFFFF) + rest


def _rar(entries: dict[str, bytes]) -> bytes:
    """A RAR 4 archive with every file stored (no `rar` program is needed to make one)."""
    out = b"Rar!\x1a\x07\x00" + _rar_block(0x73, 0, b"\x00" * 6)
    for name, data in entries.items():
        raw = name.encode("utf-8")
        body = struct.pack("<IIBIIBBHI", len(data), len(data), 3, zlib.crc32(data), 0x5A210000, 29, 0x30, len(raw), 0o100644) + raw
        out += _rar_block(0x74, 0x8000, body) + data
    return out + _rar_block(0x7B, 0x4000, b"")


class _Tmp(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.work = self.tmp / "work"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def names(self, data: bytes, file_name: str) -> list[str]:
        src = self.tmp / file_name
        src.write_bytes(data)
        with zip_view(src, self.work) as zpath:
            with zipfile.ZipFile(zpath) as zf:
                names = sorted(zf.namelist())
        self.assertEqual(list(self.work.iterdir()), [])  # The temporary zip is gone
        return names


class ZipViewTests(_Tmp):
    def test_a_zip_is_used_as_it_is(self) -> None:
        src = self.tmp / "m.zip"
        with zipfile.ZipFile(src, "w") as zf:
            zf.writestr("a.dll", b"MZ")
        with zip_view(src, self.work) as zpath:
            self.assertEqual(zpath, src)

    def test_other_files_are_refused(self) -> None:
        src = self.tmp / "m.zip"
        src.write_bytes(b"not an archive")
        with self.assertRaises(ArchiveError):
            with zip_view(src, self.work):
                pass

    @unittest.skipUnless(HAS_PY7ZR, "py7zr is not installed")
    def test_7z_keeps_its_layout_and_skips_unsafe_paths(self) -> None:
        data = _7z({"Wrap/BepInEx/plugins/Mod.dll": b"MZ", "Wrap/BepInEx/config/mod.cfg": b"x=1", "Wrap/readme.txt": b"hi"})
        self.assertEqual(self.names(data, "m.7z"), ["Wrap/BepInEx/config/mod.cfg", "Wrap/BepInEx/plugins/Mod.dll", "Wrap/readme.txt"])

    @unittest.skipUnless(HAS_PY7ZR, "py7zr is not installed")
    def test_7z_named_zip_is_read_by_its_bytes(self) -> None:
        self.assertEqual(self.names(_7z({"Mods/A.dll": b"MZ"}), "Really7z.zip"), ["Mods/A.dll"])

    @unittest.skipUnless(HAS_PY7ZR, "py7zr is not installed")
    def test_password_protected_7z_says_so(self) -> None:
        src = self.tmp / "locked.7z"
        src.write_bytes(_7z({"A.dll": b"MZ"}, password="secret"))
        with self.assertRaises(ArchiveError) as cm:
            with zip_view(src, self.work):
                pass
        self.assertIn("contraseña", str(cm.exception))

    @unittest.skipUnless(HAS_LIBARCHIVE, "libarchive is not available")
    def test_rar_keeps_its_layout_and_skips_unsafe_paths(self) -> None:
        data = _rar({"Mod/Mods/A.dll": b"MZ", "../evil.dll": b"x", "/etc/evil.dll": b"x", "C:/evil.dll": b"x", "Mod/notes.txt": b"n"})
        # As in a .zip: `..` and drive paths are dropped, a leading "/" only makes the path relative
        self.assertEqual(self.names(data, "m.rar"), ["Mod/Mods/A.dll", "Mod/notes.txt", "etc/evil.dll"])

    @unittest.skipUnless(HAS_LIBARCHIVE, "libarchive is not available")
    def test_too_many_files_are_refused(self) -> None:
        src = self.tmp / "big.rar"
        src.write_bytes(_rar({f"f{i}.dll": b"x" for i in range(5)}))
        with mock.patch.object(archives, "MAX_FILES", 3):
            with self.assertRaises(ArchiveError) as cm:
                with zip_view(src, self.work):
                    pass
        self.assertIn("más de 3 archivos", str(cm.exception))
        self.assertEqual(list(self.work.iterdir()), [])

    def test_without_any_backend_the_message_says_what_to_install(self) -> None:
        for name, data, hint in (("m.7z", b"7z\xbc\xaf\x27\x1c" + b"\x00" * 40, "py7zr"), ("m.rar", _rar({"A.dll": b"MZ"}), ".rar")):
            src = self.tmp / name
            src.write_bytes(data)
            with mock.patch.dict(sys.modules, {"py7zr": None, "libarchive": None}), mock.patch.object(archives.shutil, "which", return_value=None):
                with self.assertRaises(ArchiveError) as cm:
                    with zip_view(src, self.work):
                        pass
            self.assertIn(hint, str(cm.exception))
            self.assertIn("Para abrir", str(cm.exception))

    @unittest.skipIf(sys.platform == "win32", "uses a POSIX shell script as the fake tool")
    def test_command_line_tool_output_is_checked_before_use(self) -> None:
        """No libarchive: a program unpacks the .rar (Windows' tar.exe, bsdtar, unrar...). Links it leaves are skipped."""
        bindir = self.tmp / "bin"
        bindir.mkdir()
        tool = bindir / "unrar"
        tool.write_text(
            "#!/bin/sh\n"
            'for last; do :; done\n'  # The output folder is the last argument
            'mkdir -p "$last/Mod/Mods" && printf MZ > "$last/Mod/Mods/A.dll" && ln -s /etc/passwd "$last/Mod/Mods/link.dll"\n'
        )
        tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
        src = self.tmp / "m.rar"
        src.write_bytes(_rar({"A.dll": b"MZ"}))
        which = lambda name: str(tool) if name == "unrar" else None  # noqa: E731
        with mock.patch.dict(sys.modules, {"libarchive": None}), mock.patch.object(archives.shutil, "which", side_effect=which):
            with zip_view(src, self.work) as zpath:
                with zipfile.ZipFile(zpath) as zf:
                    self.assertEqual(zf.namelist(), ["Mod/Mods/A.dll"])


class LocalImportTests(_Tmp):
    """"+ Mod local" with a .7z or .rar, in the Linux app (the Windows app has its own test)."""

    def setUp(self) -> None:
        super().setUp()
        from atlauncher_app.core.installer import ModInstaller
        from atlauncher_app.core.storage import StorageManager
        from atlauncher_app.core.system_detect import detect_system
        from atlauncher_app.core.thunderstore import ThunderstoreClient

        cfg = self.tmp / "cfg" / "settings.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"data_dir": str(self.tmp / "data"), "migrated_tuxmodman": True}), encoding="utf-8")
        self.storage = StorageManager(detect_system(), config_path=cfg)
        self.storage.ensure_base_dirs()
        self.installer = ModInstaller(self.storage, ThunderstoreClient(self.storage))

    def _import(self, slug: str, name: str, data: bytes, loader: str):
        self.storage.create_profile(slug, "Default")
        src = self.tmp / name
        src.write_bytes(data)
        mod, _ = self.installer.install_local_mod(slug, "Default", src, loader_id=loader)
        return mod, self.storage.profile_dir(slug, "Default")

    @unittest.skipUnless(HAS_PY7ZR, "py7zr is not installed")
    def test_7z_bepinex_mod_with_a_wrapper_folder(self) -> None:
        mod, pdir = self._import("ultrakill", "Cool Mod 1.2.7z", _7z({"CoolMod-1.2/BepInEx/plugins/CoolMod/CoolMod.dll": b"MZ cool"}), "bepinex")
        self.assertEqual(mod.name, "Cool_Mod_1.2")
        self.assertTrue(any(f.endswith("CoolMod.dll") and f.startswith("BepInEx/plugins/") for f in mod.installed_files), mod.installed_files)
        self.assertTrue(all((pdir / f).is_file() for f in mod.installed_files))
        self.assertEqual(list((self.storage.cache_dir / "archives").iterdir()), [])

    @unittest.skipUnless(HAS_LIBARCHIVE, "libarchive is not available")
    def test_rar_melonloader_mod(self) -> None:
        mod, pdir = self._import("schedule-i", "Minimap.rar", _rar({"Mods/Minimap.dll": b"MZ map", "INSTALL.txt": b"copy to Mods"}), "melonloader")
        self.assertIn("melonloader/Mods/Minimap.dll", mod.installed_files)
        self.assertEqual((pdir / "melonloader" / "Mods" / "Minimap.dll").read_bytes(), b"MZ map")

    def test_other_files_are_refused_with_the_supported_list(self) -> None:
        self.storage.create_profile("ultrakill", "Default")
        src = self.tmp / "mod.exe"
        src.write_bytes(b"MZ")
        with self.assertRaises(ValueError) as cm:
            self.installer.install_local_mod("ultrakill", "Default", src, loader_id="bepinex")
        self.assertIn(".7z", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
