"""The new-version notice: which releases count, and that only verified files from this project get installed."""
from __future__ import annotations

import hashlib
import io
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from typing import Any, Optional
from unittest import mock

import requests

from atlauncher_shared.updater import ASSET_NAMES, REPO_URL, UpdateError, Updater, parse_version

ROOT = Path(__file__).resolve().parent.parent


def _tar(files: dict[str, bytes], link: str = "") -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        if link:
            info = tarfile.TarInfo(link)
            info.type, info.linkname = tarfile.SYMTYPE, "/etc"
            tar.addfile(info)
    return buf.getvalue()


class _Session:
    """GitHub: the latest release, and the files attached to it."""

    def __init__(self, version: str, kind: str, data: bytes = b"file", **changes: Any) -> None:
        name = ASSET_NAMES[kind].format(v=version)
        self.data = data
        self.calls: list[str] = []
        self.fail: Optional[Exception] = None
        asset = {"name": name, "state": "uploaded", "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
                 "browser_download_url": f"{REPO_URL}/releases/download/v{version}/{name}"}
        asset.update(changes.pop("asset", {}))
        self.release = {"tag_name": f"v{version}", "draft": False, "prerelease": False, "assets": [asset], **changes}

    def get(self, url: str, **_: Any) -> Any:
        self.calls.append(url)
        if self.fail:
            raise self.fail
        resp = mock.MagicMock()
        resp.__enter__.return_value = resp
        resp.json.return_value = self.release
        resp.iter_content.side_effect = lambda size: iter([self.data])
        return resp


class UpdaterTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def _updater(self, session: _Session, kind: str = "tar", current: str = "1.0.0", offline: bool = False) -> Updater:
        return Updater(session, current, self.dir / "app", lambda: self.dir / "updates",  # type: ignore[arg-type]
                       lambda *_: None, offline=lambda: offline, kind=kind)

    def test_version_order(self) -> None:
        order = ["0.3.0-beta", "0.3.0", "1.0.0-beta", "1.0.0", "1.0.1", "1.2.0", "1.10.0", "v2.0.0"]
        self.assertEqual(sorted(reversed(order), key=parse_version), order)
        for bad in ("", "latest", "1.0", "1.0.0/../x"):
            self.assertIsNone(parse_version(bad))

    def test_only_a_newer_full_release_counts(self) -> None:
        for version, changes, expected in (("1.0.1", {}, True), ("1.0.0", {}, False), ("0.9.0", {}, False),
                                           ("1.1.0-beta", {"prerelease": True}, False), ("1.1.0", {"draft": True}, False)):
            with self.subTest(version):
                st = self._updater(_Session(version, "tar", **changes)).status()
                self.assertEqual((st["available"], st["can_install"]), (expected, expected))

    def test_waits_for_the_file_of_this_system(self) -> None:
        session = _Session("1.0.1", "deb")  # The Windows files aren't attached yet
        self.assertFalse(self._updater(session, "setup").status()["available"])
        st = self._updater(session, "manual").status()  # Portable or source: only the link
        self.assertEqual((st["available"], st["can_install"], st["page"]),
                         (True, False, f"{REPO_URL}/releases/tag/v1.0.1"))

    def test_a_file_without_checksum_or_from_elsewhere_is_not_installed(self) -> None:
        for asset in ({"digest": None}, {"browser_download_url": "https://example.com/x.tar.gz"},
                      {"browser_download_url": f"{REPO_URL}.evil/releases/download/x"}):
            upd = self._updater(_Session("1.0.1", "tar", asset=asset))
            self.assertEqual((upd.status()["available"], upd.status()["can_install"]), (True, False))
            with self.assertRaises(UpdateError):
                upd.install()

    def test_checks_rarely_and_never_offline(self) -> None:
        session = _Session("1.0.1", "tar")
        self.assertFalse(self._updater(session, offline=True).status(force=True)["available"])
        self.assertEqual(session.calls, [])
        upd = self._updater(session)
        upd.status()
        upd.status()
        self.assertEqual(len(session.calls), 1)
        session.fail = requests.ConnectionError("down")
        st = upd.status(force=True)
        self.assertTrue(st["available"] and st["error"])  # A notice already found stays

    def test_a_damaged_download_is_not_opened(self) -> None:
        session = _Session("1.0.1", "tar", _tar({"A/install_linux.sh": b"touch ran"}))
        upd = self._updater(session)
        upd.status()
        session.data += b"x"
        with mock.patch.object(Updater, "_run") as run, self.assertRaises(UpdateError):
            upd.install()
        run.assert_not_called()

    @unittest.skipIf(sys.platform == "win32", "Linux installs")
    def test_tar_runs_the_new_installer(self) -> None:
        script = f"echo ok > '{self.dir}/ran'\n".encode()
        upd = self._updater(_Session("1.0.1", "tar", _tar({"ATLauncher-v1.0.1-Linux/install_linux.sh": script})))
        with self.assertRaises(UpdateError):
            upd.restart()  # Nothing installed yet
        upd.status()
        self.assertEqual(upd.install(), {"ok": True, "version": "1.0.1", "closing": False})
        self.assertTrue((self.dir / "ran").is_file())
        self.assertTrue(upd.status()["restart_needed"])
        self.assertFalse((self.dir / "updates").exists())

    def test_unsafe_archives_are_refused(self) -> None:
        for data in (_tar({"../evil": b"x"}), _tar({"/evil": b"x"}), _tar({"A/x": b"x"}, link="A/etc"), _tar({"A/x": b"x"})):
            upd = self._updater(_Session("1.0.1", "tar", data))
            upd.status()
            with mock.patch.object(Updater, "_run") as run, self.assertRaises(UpdateError):
                upd.install()
            run.assert_not_called()
        self.assertFalse((self.dir / "evil").exists())

    def test_deb_asks_the_system(self) -> None:
        upd = self._updater(_Session("1.0.1", "deb"), "deb")
        upd.status()
        for code, message in ((126, "cancelada"), (100, "E: broken")):
            with mock.patch.object(Updater, "_run", return_value=subprocess.CompletedProcess([], code, "...\nE: broken\n")):
                with self.assertRaisesRegex(UpdateError, message):
                    upd.install()
        with mock.patch.object(Updater, "_run", return_value=subprocess.CompletedProcess([], 0, "")) as run:
            upd.install()
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[:4], ["pkexec", "apt-get", "install", "-y"])
        self.assertEqual(Path(cmd[4]).name, "at-launcher_1.0.1_all.deb")

    def test_windows_opens_the_setup_and_closes(self) -> None:
        upd = self._updater(_Session("1.0.1", "setup", b"MZ"), "setup")
        upd.status()
        with mock.patch("os.startfile", create=True) as start, mock.patch.object(upd, "_quit_soon") as quit_soon:
            self.assertTrue(upd.install()["closing"])
        self.assertEqual(Path(start.call_args[0][0]).read_bytes(), b"MZ")
        quit_soon.assert_called_once()


class VersionTests(unittest.TestCase):
    def test_every_file_has_the_same_version(self) -> None:
        from atlauncher_app import __version__

        for name, pattern in (
            ("windows/atlauncher_win/__init__.py", r'__version__ = "([^"]+)"'),
            ("windows/ATLauncher-Setup.iss", r'#define MyAppVersion "([^"]+)"'),
            ("install_linux.sh", r"AT Launcher v(\S+) — Linux Installer"),
            ("windows/install_windows.bat", r"title AT Launcher v(\S+) - "),
            ("atlauncher_app/web/index.html", r'id="rail-version-label"[^>]*>v([^<]+)<'),
            ("windows/atlauncher_win/web/index.html", r'id="rail-version-label"[^>]*>v([^<]+)<'),
            ("README.md", r"ATLauncher-Setup-v(.+?)-Windows-x64\.exe"),
        ):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertEqual(set(re.findall(pattern, text)), {__version__}, name)


if __name__ == "__main__":
    unittest.main()
