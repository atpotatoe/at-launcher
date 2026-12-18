"""Guards that every build of both apps ships the shared `atlauncher_shared` package."""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class SharedPackagingTests(unittest.TestCase):
    def test_shared_package_imports_without_app_modules(self) -> None:
        import atlauncher_shared

        self.assertGreaterEqual(atlauncher_shared.SHARED_API_VERSION, 1)
        for py in (ROOT / "atlauncher_shared").rglob("*.py"):
            text = py.read_text(encoding="utf-8")
            self.assertNotIn("atlauncher_app", text.replace("`atlauncher_app`", ""), f"{py} must not import the Linux app")
            self.assertNotIn("atlauncher_win", text.replace("`atlauncher_win`", ""), f"{py} must not import the Windows app")

    def test_every_build_path_includes_shared_package(self) -> None:
        build = (ROOT / "packaging" / "build_installers.sh").read_text(encoding="utf-8")
        # .deb, .tar.gz and Windows zip staging each copy the shared package
        self.assertEqual(build.count('"${ROOT_DIR}/atlauncher_shared"'), 3)
        self.assertIn('"${SRC_DIR}/atlauncher_shared"', (ROOT / "install_linux.sh").read_text(encoding="utf-8"))
        spec = (ROOT / "windows" / "ATLauncher.spec").read_text(encoding="utf-8")
        self.assertIn('collect_submodules("atlauncher_shared")', spec)
        self.assertIn("str(SHARED_PARENT)", spec)


if __name__ == "__main__":
    unittest.main()
