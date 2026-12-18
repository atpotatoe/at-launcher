"""One running AT Launcher at a time for links from the browser.

Each click on a website's "Mod Manager Download" starts the app again with the link. The running app writes
``instance.json`` (its local URL and API token, readable only by the user); a new start reads it, posts the
link to the running app and exits. A file left behind by a crash is detected (the post fails) and removed.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

INSTANCE_FILE = "instance.json"


def instance_path(config_dir: Path) -> Path:
    return Path(config_dir) / INSTANCE_FILE


def write_instance(config_dir: Path, url: str, token: str) -> Path:
    path = instance_path(config_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"url": url, "token": token, "pid": os.getpid()}, f)
    if os.name == "posix":
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return path


def clear_instance(config_dir: Path, token: str) -> None:
    """Remove the file if it is still ours (a newer instance may have replaced it)."""
    path = instance_path(config_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("token") == token:
            path.unlink()
    except (OSError, ValueError):
        pass


def _read(config_dir: Path) -> Optional[dict[str, Any]]:
    try:
        data = json.loads(instance_path(config_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    url = str(data.get("url") or "")
    if not (url.startswith("http://127.0.0.1:") or url.startswith("http://localhost:")) or not data.get("token"):
        return None
    return data


def send_to_running(config_dir: Path, api_path: str, body: dict[str, Any], timeout: float = 4.0) -> bool:
    """POST `body` to the running app's `api_path`. True when it took it; False (and a stale file removed)
    when no app answers, so the caller starts normally."""
    data = _read(config_dir)
    if data is None:
        return False
    req = urllib.request.Request(
        data["url"].rstrip("/") + api_path,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-AT-Token": str(data["token"])},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed local URL
            return 200 <= resp.status < 300
    except urllib.error.HTTPError as exc:
        return exc.code < 500 and exc.code != 403  # It answered (e.g. a bad link): don't open a second window
    except (urllib.error.URLError, OSError, ValueError):
        try:
            instance_path(config_dir).unlink()
        except OSError:
            pass
        return False
