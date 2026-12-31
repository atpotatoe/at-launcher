"""Tells the user when a new AT Launcher is out on GitHub, and installs it when they ask.

How it installs depends on how this copy got here:
- "deb"    the Debian/Ubuntu package: apt installs the new one (the system asks for the password)
- "tar"    install_linux.sh in the home folder: the new version's own installer runs
- "setup"  the Windows setup wizard: the new one opens, and the app closes to let it work
- "manual" portable or source copies: the notice only links to the download page

Only files attached to this project's releases are used, and only if they match the SHA-256 GitHub gives for them.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

import requests

REPO_URL = "https://github.com/atpotatoe/at-launcher"
LATEST_URL = "https://api.github.com/repos/atpotatoe/at-launcher/releases/latest"  # Never a draft or a pre-release
RELEASES_PAGE = f"{REPO_URL}/releases/latest"
CHECK_EVERY_S = 6 * 3600
RETRY_AFTER_S = 15 * 60

ASSET_NAMES = {
    "deb": "at-launcher_{v}_all.deb",
    "tar": "ATLauncher-v{v}-Linux.tar.gz",
    "setup": "ATLauncher-Setup-v{v}-Windows-x64.exe",
}


class UpdateError(RuntimeError):
    """Shown to the user as is."""


def parse_version(text: str) -> Optional[tuple]:
    """Sortable; "1.0.0-beta" comes before "1.0.0". None: not a version."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?", text.strip())
    return (int(m[1]), int(m[2]), int(m[3]), m[4] is None, m[4] or "") if m else None


def install_kind(app_root: Path) -> str:
    """How this copy was installed. `app_root`: the folder that holds the app's package."""
    if sys.platform == "win32":
        exe = Path(sys.executable)
        return "setup" if getattr(sys, "frozen", False) and (exe.parent / "unins000.exe").is_file() else "manual"
    if app_root == Path("/opt/at-launcher") and Path("/var/lib/dpkg/info/at-launcher.list").is_file():
        return "deb" if shutil.which("pkexec") and shutil.which("apt-get") else "manual"
    if app_root == Path.home() / ".local" / "share" / "ATLauncher-app":
        return "tar"
    return "manual"


class Updater:
    def __init__(
        self,
        session: requests.Session,
        current: str,
        app_root: Path,
        folder: Callable[[], Path],
        set_progress: Callable[[bool, str], None],
        offline: Callable[[], bool] = lambda: False,
        kind: Optional[str] = None,
    ) -> None:
        self.session = session  # Guarded: honours offline mode
        self.current = current
        self.app_root = app_root
        self.kind = kind or install_kind(app_root)
        self.quit_app: Callable[[], None] = lambda: os._exit(0)  # The desktop window replaces it
        self._folder = folder
        self._set_progress = set_progress
        self._offline = offline
        self._check_lock = threading.Lock()
        self._install_lock = threading.Lock()
        self._next_check = 0.0
        self._release: Optional[dict[str, Any]] = None
        self._error = ""
        self._installed = ""  # Version put in place, waiting for a restart

    # ---- Looking for a new version ----

    def status(self, force: bool = False) -> dict[str, Any]:
        if not self._offline():
            with self._check_lock:
                if force or time.time() >= self._next_check:
                    self._check()
        rel = self._release
        return {
            "current": self.current,
            "available": rel is not None,
            "version": rel["version"] if rel else "",
            "page": rel["page"] if rel else RELEASES_PAGE,
            "can_install": bool(rel and rel["asset"]),
            "restart_needed": bool(self._installed),
            "offline": self._offline(),
            "error": self._error,
        }

    def _check(self) -> None:
        try:
            resp = self.session.get(LATEST_URL, headers={"Accept": "application/vnd.github+json"}, timeout=10)
            resp.raise_for_status()
            self._release = self._read_release(resp.json())
            if self._release is None and self._folder().is_dir():
                shutil.rmtree(self._folder(), ignore_errors=True)  # The Windows setup file of an update already done
            self._error = ""
            self._next_check = time.time() + CHECK_EVERY_S
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
            self._error = "No se pudo comprobar si hay actualizaciones."  # A notice already found stays
            self._next_check = time.time() + RETRY_AFTER_S

    def _read_release(self, data: dict[str, Any]) -> Optional[dict[str, Any]]:
        version = str(data["tag_name"]).removeprefix("v")
        new, current = parse_version(version), parse_version(self.current)
        if new is None or current is None or new <= current or data.get("draft") or data.get("prerelease"):
            return None
        asset = None
        if self.kind in ASSET_NAMES:
            wanted = ASSET_NAMES[self.kind].format(v=version)
            asset = next((a for a in data.get("assets") or [] if a.get("name") == wanted), None)
            if asset is None or asset.get("state", "uploaded") != "uploaded":
                return None  # The Windows files are attached some minutes after the release: tell the user then
            digest = re.fullmatch(r"sha256:([0-9a-f]{64})", str(asset.get("digest") or ""))
            url = str(asset.get("browser_download_url") or "")
            # Without a checksum, or from anywhere else, only the link is offered
            asset = (
                {"name": wanted, "url": url, "sha256": digest[1]}
                if digest and url.startswith(f"{REPO_URL}/releases/download/")
                else None
            )
        return {"version": version, "page": f"{REPO_URL}/releases/tag/v{version}", "asset": asset}

    # ---- Installing it ----

    def install(self) -> dict[str, Any]:
        """Download and install the new version. `closing`: the app is about to close by itself."""
        rel = self._release
        if not rel or not rel["asset"]:
            raise UpdateError("No hay ninguna actualización que instalar.")
        if not self._install_lock.acquire(blocking=False):
            raise UpdateError("Ya se está instalando la actualización.")
        try:
            if self._installed != rel["version"]:
                self._set_progress(True, f"Descargando AT Launcher v{rel['version']}...")
                path = self._download(rel["asset"])
                self._set_progress(True, f"Instalando AT Launcher v{rel['version']}...")
                if self.kind == "setup":
                    os.startfile(path)  # type: ignore[attr-defined]  # Windows only
                    self._quit_soon()
                    return {"ok": True, "version": rel["version"], "closing": True}
                try:
                    if self.kind == "deb":
                        self._install_deb(path)
                    else:
                        self._install_tar(path)
                finally:
                    shutil.rmtree(path.parent, ignore_errors=True)
                self._installed = rel["version"]
            return {"ok": True, "version": rel["version"], "closing": False}
        finally:
            self._set_progress(False, "")
            self._install_lock.release()

    def _download(self, asset: dict[str, str]) -> Path:
        folder = self._folder()
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)
        part, target = folder / "update.part", folder / asset["name"]
        digest = hashlib.sha256()
        with self.session.get(asset["url"], stream=True, timeout=60) as resp:
            resp.raise_for_status()
            with part.open("wb") as fh:
                for chunk in resp.iter_content(1 << 16):
                    fh.write(chunk)
                    digest.update(chunk)
        if digest.hexdigest() != asset["sha256"]:
            part.unlink(missing_ok=True)
            raise UpdateError("La descarga llegó dañada, así que no se instaló. Inténtalo de nuevo.")
        part.replace(target)
        return target

    @staticmethod
    def _run(cmd: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def _install_deb(self, path: Path) -> None:
        res = self._run(["pkexec", "apt-get", "install", "-y", str(path.resolve())])
        if res.returncode in (126, 127):  # pkexec: the password window was closed, or not allowed
            raise UpdateError("Actualización cancelada: hace falta la contraseña del sistema.")
        if res.returncode != 0:
            raise UpdateError(f"No se pudo instalar la actualización: {_last_line(res.stdout)}")

    def _install_tar(self, path: Path) -> None:
        out = path.parent / "files"
        with tarfile.open(path, "r:gz") as tar:
            for member in tar.getmembers():  # Checked by hand: tarfile's own filter is missing in some 3.10/3.11 builds
                parts = Path(member.name).parts
                if member.name.startswith("/") or ".." in parts or not (member.isfile() or member.isdir()):
                    raise UpdateError("El archivo de actualización no es válido.")
            tar.extractall(out)
        script = next(out.glob("*/install_linux.sh"), None)
        if script is None:
            raise UpdateError("El archivo de actualización no es válido.")
        res = self._run(["bash", str(script)])
        if res.returncode != 0:
            raise UpdateError(f"No se pudo instalar la actualización: {_last_line(res.stdout)}")

    # ---- Restarting ----

    def restart(self) -> None:
        """Close the app and open the version just installed (Linux; on Windows the setup wizard does it)."""
        if not self._installed:
            raise UpdateError("No hay ninguna actualización que instalar.")
        # Waits for this process to end, so both don't use the same files
        subprocess.Popen(
            ["sh", "-c", 'n=0; while kill -0 "$1" 2>/dev/null && [ $n -lt 100 ]; do sleep 0.1; n=$((n+1)); done; exec "$2"',
             "sh", str(os.getpid()), str(self.app_root / "at-launcher")],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        self._quit_soon()

    def _quit_soon(self) -> None:
        timer = threading.Timer(1.0, lambda: self.quit_app())  # After the answer reaches the window
        timer.daemon = True
        timer.start()


def _last_line(output: str) -> str:
    lines = [ln.strip() for ln in (output or "").splitlines() if ln.strip()]
    return lines[-1][:300] if lines else "error desconocido"
