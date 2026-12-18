"""Root launcher script for AT Launcher on Windows (source & PyInstaller entrypoint)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from atlauncher_win.desktop import prepare_windows_dotnet_runtime  # noqa: E402

prepare_windows_dotnet_runtime()

from atlauncher_win.main import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
