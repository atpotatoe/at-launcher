"""Mods in native Linux builds: the pinned Linux loader files, Doorstop's environment, and the Steam launch script."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from atlauncher_app.core import native_linux as nl
from atlauncher_shared.network import OfflineError
from atlauncher_shared.sources.base import ChecksumMismatchError


class _Resp:
    def __init__(self, data: bytes) -> None:
        self.data = data

    def __enter__(self) -> "_Resp":
        return self

    def __exit__(self, *exc) -> None:
        return None

    def raise_for_status(self) -> None:
        return None

    def iter_content(self, chunk_size: int = 1):
        for i in range(0, len(self.data), chunk_size):
            yield self.data[i : i + chunk_size]


class FakeSession:
    def __init__(self, data: bytes = b"", error: Exception | None = None) -> None:
        self.data = data
        self.error = error
        self.calls: list[str] = []

    def get(self, url: str, **_kw) -> _Resp:
        self.calls.append(url)
        if self.error:
            raise self.error
        return _Resp(self.data)


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


IL2CPP_FILES = {
    "libdoorstop.so": b"\x7fELF doorstop",
    "dotnet/libcoreclr.so": b"\x7fELF coreclr",
    "dotnet/System.Private.CoreLib.dll": b"MZ corelib",
    "BepInEx/core/libdobby.so": b"\x7fELF dobby",
    "BepInEx/core/BepInEx.Core.dll": b"MZ core",  # Same as the pack's: not taken
    "run_bepinex.sh": b"#!/bin/sh",
    "dotnet/../../escape.so": b"nope",
}


def _pin(data: bytes, base: nl.PinnedRuntime = nl.BEPINEX_IL2CPP_LINUX) -> nl.PinnedRuntime:
    return nl.PinnedRuntime(base.key, base.url, hashlib.sha256(data).hexdigest(), base.members, base.label)


class RuntimeDownloadTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.data_dir = self.tmp / "data"
        self.downloads = self.tmp / "cache" / "downloads"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_pinned_files_are_taken_once_and_nothing_else(self) -> None:
        data = _zip(IL2CPP_FILES)
        pin = _pin(data)
        session = FakeSession(data)
        rt = nl.ensure_runtime(pin, self.data_dir, session, self.downloads)
        self.assertEqual(rt.libdoorstop.read_bytes(), b"\x7fELF doorstop")
        self.assertEqual((rt.dotnet_dir / "libcoreclr.so").read_bytes(), b"\x7fELF coreclr")
        self.assertEqual(rt.libdobby.read_bytes(), b"\x7fELF dobby")
        taken = sorted(p.relative_to(rt.root).as_posix() for p in rt.root.rglob("*") if p.is_file())
        self.assertEqual(
            taken,
            sorted([nl.READY_MARKER, "dotnet/System.Private.CoreLib.dll", "dotnet/libcoreclr.so", "libdobby.so",
                    "libdoorstop.so"]),
        )
        self.assertFalse(any(self.tmp.rglob("escape.so")))
        self.assertFalse(any(self.downloads.glob("*.zip")))  # The archive isn't kept
        nl.ensure_runtime(pin, self.data_dir, session, self.downloads)
        self.assertEqual(len(session.calls), 1)  # Ready: no second download

    def test_wrong_checksum_or_missing_file_leaves_nothing_ready(self) -> None:
        data = _zip(IL2CPP_FILES)
        pin = nl.PinnedRuntime("x", "https://example.invalid/x.zip", "0" * 64, nl.BEPINEX_IL2CPP_LINUX.members, "X")
        with self.assertRaises(ChecksumMismatchError):
            nl.ensure_runtime(pin, self.data_dir, FakeSession(data), self.downloads)
        self.assertFalse(nl.runtime_ready(nl.runtime_dir(self.data_dir, pin), pin))
        no_dotnet = _zip({k: v for k, v in IL2CPP_FILES.items() if not k.startswith("dotnet/")})
        pin = _pin(no_dotnet)
        with self.assertRaises(nl.NativeSetupError) as ctx:
            nl.ensure_runtime(pin, self.data_dir, FakeSession(no_dotnet), self.downloads)
        self.assertIn("dotnet/", str(ctx.exception))
        self.assertFalse(nl.runtime_dir(self.data_dir, pin).exists())

    def test_offline_is_raised_for_the_caller_to_word(self) -> None:
        with self.assertRaises(OfflineError):
            nl.ensure_runtime(nl.DOORSTOP_LINUX, self.data_dir, FakeSession(error=OfflineError()), self.downloads)

    def test_mono_takes_only_doorstop_from_its_release(self) -> None:
        data = _zip({"x64/libdoorstop.so": b"\x7fELF 64", "x86/libdoorstop.so": b"\x7fELF 32", "x64/run.sh": b""})
        rt = nl.ensure_runtime(_pin(data, nl.DOORSTOP_LINUX), self.data_dir, FakeSession(data), self.downloads)
        self.assertEqual(rt.libdoorstop.read_bytes(), b"\x7fELF 64")
        self.assertEqual(sorted(p.name for p in rt.root.iterdir()), sorted([nl.READY_MARKER, "libdoorstop.so"]))

    def test_libdobby_goes_next_to_the_packs_dobby(self) -> None:
        data = _zip(IL2CPP_FILES)
        rt = nl.ensure_runtime(_pin(data), self.data_dir, FakeSession(data), self.downloads)
        profile = self.tmp / "profile"
        self.assertIsNone(nl.install_libdobby(rt, profile))  # No BepInEx in the profile: nothing to do
        (profile / "BepInEx" / "core").mkdir(parents=True)
        dest = nl.install_libdobby(rt, profile)
        self.assertEqual(dest, profile / "BepInEx" / "core" / "libdobby.so")
        self.assertEqual(dest.read_bytes(), b"\x7fELF dobby")


class DoorstopEnvTests(unittest.TestCase):
    def test_preload_by_name_after_nothing_and_before_steams_own(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = nl.NativeRuntime(Path(tmp) / "rt")
            preloader = Path(tmp) / "My Mods" / "BepInEx" / "core" / "BepInEx.Unity.IL2CPP.dll"
            denv = nl.doorstop_env(rt, preloader, il2cpp=True)
            env = denv.apply({"LD_PRELOAD": "/steam/gameoverlayrenderer.so", "LD_LIBRARY_PATH": "/steam/lib"})
            self.assertEqual(env["LD_PRELOAD"], "libdoorstop.so:/steam/gameoverlayrenderer.so")
            root = str(rt.root.resolve())
            self.assertEqual(env["LD_LIBRARY_PATH"], f"{root}:{root}/dotnet:/steam/lib")
            self.assertEqual(env["DOORSTOP_TARGET_ASSEMBLY"], str(preloader.resolve()))  # Spaces are fine here
            self.assertEqual(env["DOORSTOP_CLR_RUNTIME_CORECLR_PATH"], f"{root}/dotnet/libcoreclr.so")
            self.assertEqual(env["DOORSTOP_CLR_CORLIB_DIR"], f"{root}/dotnet")
            mono = nl.doorstop_env(rt, preloader.with_name("BepInEx.Preloader.dll"), il2cpp=False).apply({})
            self.assertEqual(mono["LD_PRELOAD"], "libdoorstop.so")
            self.assertEqual(mono["LD_LIBRARY_PATH"], root)
            self.assertNotIn("DOORSTOP_CLR_CORLIB_DIR", mono)

    def test_unusable_paths_are_refused(self) -> None:
        with self.assertRaises(nl.NativeSetupError):
            nl.doorstop_env(nl.NativeRuntime(Path("/tmp/a:b/rt")), Path("/p/BepInEx.Preloader.dll"), False)
        with self.assertRaises(nl.NativeSetupError):
            nl.wrapper_script(Path('/tmp/say "hi"'))


GAME_SCRIPT = """#!/bin/sh
{
printf 'PRELOAD=%s\\n' "${LD_PRELOAD:-}"
printf 'LIBS=%s\\n' "${LD_LIBRARY_PATH:-}"
printf 'ENABLED=%s\\n' "${DOORSTOP_ENABLED:-}"
printf 'TARGET=%s\\n' "${DOORSTOP_TARGET_ASSEMBLY:-}"
printf 'CORECLR=%s\\n' "${DOORSTOP_CLR_RUNTIME_CORECLR_PATH:-}"
for a in "$@"; do printf 'ARG=%s\\n' "$a"; done
} > "@OUT@/game.env"
"""

REAPER_SCRIPT = """#!/bin/sh
printf '%s\\n' "${LD_PRELOAD:-}" > "@OUT@/reaper.env"
while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do shift; done
shift
exec "$@"
"""


def _executable(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


@unittest.skipUnless(os.name == "posix" and shutil.which("sh"), "POSIX shell script")
class SteamWrapperTests(unittest.TestCase):
    """The script Steam runs as `"<script>" %command%`, driven through a fake Steam chain."""

    shell: tuple[str, ...] = ("sh",)  # Runs the outer pass; the inner one goes by the script's #!/bin/sh
    appid = "239030"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.data_dir = self.tmp / "AT data"  # Spaces in the data folder too
        self.out = self.tmp / "out"
        self.out.mkdir()
        self.game_dir = self.tmp / "common" / "Papers Please"
        self.game_dir.mkdir(parents=True)
        self.game = _executable(self.game_dir / "PapersPlease", GAME_SCRIPT.replace("@OUT@", str(self.out)))
        self.reaper = _executable(self.tmp / "reaper", REAPER_SCRIPT.replace("@OUT@", str(self.out)))
        self.script = nl.write_wrapper(self.data_dir)
        rt = nl.NativeRuntime(self.data_dir / "runtimes" / "rt")
        self.preloader = self.tmp / "profiles" / "My Mods" / "BepInEx" / "core" / "BepInEx.Unity.IL2CPP.dll"
        self.denv = nl.doorstop_env(rt, self.preloader, il2cpp=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, *command: str, cwd: Path | None = None) -> dict[str, list[str]]:
        for f in self.out.iterdir():
            f.unlink()
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LD_PRELOAD": "gameoverlayrenderer.so"}
        proc = subprocess.run(
            [*self.shell, str(self.script), *command],
            cwd=str(cwd or self.game_dir), env=env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        values: dict[str, list[str]] = {}
        for line in (self.out / "game.env").read_text(encoding="utf-8").splitlines():
            k, v = line.split("=", 1)
            values.setdefault(k, []).append(v)
        return values

    def _steam(self, cwd: Path | None = None) -> dict[str, list[str]]:
        return self._run(
            str(self.reaper), "SteamLaunch", f"AppId={self.appid}", "--", str(self.game), "-windowed", "two words",
            cwd=cwd,
        )

    def test_only_the_game_gets_doorstop_and_only_once(self) -> None:
        nl.write_launch_state(self.data_dir, self.appid, self.denv)
        got = self._steam()
        self.assertEqual(got["PRELOAD"], ["libdoorstop.so:gameoverlayrenderer.so"])
        self.assertEqual((self.out / "reaper.env").read_text(encoding="utf-8").strip(), "gameoverlayrenderer.so")
        self.assertEqual(got["ENABLED"], ["1"])
        self.assertEqual(got["TARGET"], [str(self.preloader.resolve())])
        self.assertTrue(got["CORECLR"][0].endswith("/dotnet/libcoreclr.so"))
        self.assertTrue(got["LIBS"][0].startswith(self.denv.library_dirs[0] + ":"))
        self.assertEqual(got["ARG"], ["-windowed", "two words"])
        self.assertIsNone(nl.read_launch_created(self.data_dir, self.appid))  # Used up
        self.assertEqual(nl.last_script_run(self.data_dir, self.appid)[1], "mods")

        got = self._steam()  # Started from Steam again: vanilla
        self.assertEqual(got["PRELOAD"], ["gameoverlayrenderer.so"])
        self.assertEqual(got["ENABLED"], [""])
        self.assertEqual(nl.last_script_run(self.data_dir, self.appid)[1], "vanilla")

    def test_an_old_launch_file_is_dropped(self) -> None:
        nl.write_launch_state(self.data_dir, self.appid, self.denv, now=int(time.time()) - nl.STATE_MAX_AGE - 30)
        got = self._steam()
        self.assertEqual(got["PRELOAD"], ["gameoverlayrenderer.so"])
        self.assertIsNone(nl.read_launch_created(self.data_dir, self.appid))

    def test_other_games_launch_files_are_left_alone(self) -> None:
        nl.write_launch_state(self.data_dir, "620", self.denv)
        got = self._steam()
        self.assertEqual(got["ENABLED"], [""])
        self.assertIsNotNone(nl.read_launch_created(self.data_dir, "620"))

    def test_game_started_without_a_steam_chain(self) -> None:
        nl.write_launch_state(self.data_dir, self.appid, self.denv)
        env_appid = {"SteamAppId": self.appid}  # No AppId= argument: Steam's variable is used
        for f in self.out.iterdir():
            f.unlink()
        proc = subprocess.run(
            [*self.shell, str(self.script), str(self.game)],
            cwd=str(self.game_dir), env={"PATH": os.environ.get("PATH", ""), **env_appid},
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("PRELOAD=libdoorstop.so\n", (self.out / "game.env").read_text(encoding="utf-8"))

    def test_game_not_found_in_the_command_starts_unchanged(self) -> None:
        nl.write_launch_state(self.data_dir, self.appid, self.denv)
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        got = self._steam(cwd=elsewhere)  # Not the game's folder: the game can't be told apart from Steam's helpers
        self.assertEqual(got["PRELOAD"], ["gameoverlayrenderer.so"])
        self.assertEqual((self.out / "reaper.env").read_text(encoding="utf-8").strip(), "gameoverlayrenderer.so")
        self.assertIsNotNone(nl.read_launch_created(self.data_dir, self.appid))  # AT Launcher's check will see it

    def test_a_windows_build_through_proton_is_left_alone(self) -> None:
        # The option stays set when the game is switched to Proton: Steam's command then runs Proton with the .exe
        exe = self.game_dir / "PapersPlease.exe"
        exe.write_bytes(b"MZ")
        proton = _executable(self.tmp / "proton", '#!/bin/sh\nfor a in "$@"; do printf "%s\\n" "$a"; done > "@OUT@/proton.args"\n'
                             .replace("@OUT@", str(self.out)))
        nl.write_launch_state(self.data_dir, self.appid, self.denv)
        proc = subprocess.run(
            [*self.shell, str(self.script), str(self.reaper), "SteamLaunch", f"AppId={self.appid}", "--",
             str(proton), "waitforexitandrun", str(exe)],
            cwd=str(self.game_dir), env={"PATH": os.environ.get("PATH", "")}, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        args = (self.out / "proton.args").read_text(encoding="utf-8").splitlines()
        self.assertEqual(args, ["waitforexitandrun", str(exe)])  # Proton gets its command unchanged
        self.assertIsNotNone(nl.read_launch_created(self.data_dir, self.appid))  # Not used

    def test_launch_check_reports_and_cleans_up_an_unused_file(self) -> None:
        created = nl.write_launch_state(self.data_dir, self.appid, self.denv)
        self.assertFalse(nl.check_launch_state(self.data_dir, self.appid, created))
        self.assertIsNone(nl.read_launch_created(self.data_dir, self.appid))
        self.assertTrue(nl.last_launch_missed(self.data_dir, self.appid))
        created = nl.write_launch_state(self.data_dir, self.appid, self.denv)
        self._steam()
        self.assertTrue(nl.check_launch_state(self.data_dir, self.appid, created))
        self.assertFalse(nl.last_launch_missed(self.data_dir, self.appid))

    def test_script_is_refreshed_and_executable(self) -> None:
        self.script.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        self.script.chmod(0o600)
        path = nl.write_wrapper(self.data_dir)
        self.assertEqual(path.read_text(encoding="utf-8"), nl.wrapper_script(self.data_dir))
        self.assertTrue(os.access(path, os.X_OK))
        self.assertEqual(nl.launch_option(self.data_dir), f'"{path}" %command%')


@unittest.skipUnless(shutil.which("dash"), "dash not installed")
class SteamWrapperDashTests(SteamWrapperTests):
    shell = ("dash",)


@unittest.skipUnless(shutil.which("bash"), "bash not installed")
class SteamWrapperBashPosixTests(SteamWrapperTests):
    shell = ("bash", "--posix")


@unittest.skipUnless(shutil.which("busybox"), "busybox not installed")
class SteamWrapperBusyboxTests(SteamWrapperTests):
    shell = ("busybox", "sh")


def _il2cpp_profile(pdir: Path) -> Path:
    """What BepInExPack_IL2CPP puts in a profile (its Windows Doorstop and .NET runtime)."""
    core = pdir / "BepInEx" / "core"
    core.mkdir(parents=True, exist_ok=True)
    (pdir / "dotnet").mkdir(exist_ok=True)
    (pdir / "dotnet" / "coreclr.dll").write_bytes(b"MZ coreclr")
    (pdir / "winhttp.dll").write_bytes(b"MZ doorstop")
    (pdir / ".doorstop_version").write_text("4.5.0", encoding="utf-8")
    (pdir / "doorstop_config.ini").write_text("[General]\nenabled = true\n", encoding="utf-8")
    preloader = core / "BepInEx.Unity.IL2CPP.dll"
    preloader.write_bytes(b"MZ il2cpp")
    return preloader


ENV_GAME = """#!/bin/sh
env > "@OUT@/game.env"
"""


@unittest.skipUnless(os.name == "posix", "runs /bin/true as the Steam client and a shell script as the game")
class NativeLaunchTests(unittest.TestCase):
    """GameLauncher.launch() on a native Linux build of a BepInEx IL2CPP game (Papers, Please)."""

    def setUp(self) -> None:
        from atlauncher_app.core.launcher import GameLauncher
        from atlauncher_app.core.storage import StorageManager
        from atlauncher_app.core.system_detect import detect_system
        from atlauncher_app.models import GameDef

        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        cfg = self.tmp / "cfg" / "settings.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"data_dir": str(self.tmp / "data"), "migrated_tuxmodman": True}), encoding="utf-8")
        self.storage = StorageManager(detect_system(), config_path=cfg)
        self.storage.ensure_base_dirs()
        self.storage.settings.steam_executable = "/bin/true"
        self.launcher = GameLauncher(detect_system(), self.storage)
        self.out = self.tmp / "out"
        self.out.mkdir()
        self.game_dir = self.tmp / "PapersPlease"
        (self.game_dir / "PapersPlease_Data").mkdir(parents=True)
        self.exe = _executable(self.game_dir / "PapersPlease", ENV_GAME.replace("@OUT@", str(self.out)))
        self.game = GameDef(slug="papers-please", name="Papers, Please", steam_appid="239030",
                            mod_loader="bepinex_il2cpp")
        self.game.detected_install_dir = str(self.game_dir)
        self.game.is_windows_game = False
        self.storage.create_profile(self.game.slug, "Default")
        self.pdir = self.storage.profile_dir(self.game.slug, "Default")
        self.preloader = _il2cpp_profile(self.pdir)
        self.ov = self.storage.settings.get_game_override(self.game.slug)
        self.ov.exe_path = str(self.exe)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _runtime(self) -> nl.NativeRuntime:
        """The be.788 Linux files, as if downloaded earlier."""
        pin = nl.BEPINEX_IL2CPP_LINUX
        root = nl.runtime_dir(self.storage.data_dir, pin)
        (root / "dotnet").mkdir(parents=True)
        (root / "libdoorstop.so").write_bytes(b"\x7fELF doorstop")
        (root / "dotnet" / "libcoreclr.so").write_bytes(b"\x7fELF coreclr")
        (root / "libdobby.so").write_bytes(b"\x7fELF dobby")
        (root / nl.READY_MARKER).write_text(pin.sha256, encoding="utf-8")
        return nl.NativeRuntime(root)

    def _game_env(self) -> dict[str, str]:
        lines = (self.out / "game.env").read_text(encoding="utf-8").splitlines()
        return dict(line.split("=", 1) for line in lines if "=" in line)

    def test_direct_launch_preloads_linux_doorstop_with_the_linux_dotnet(self) -> None:
        rt = self._runtime()
        self.ov.launch_mode = "proton_direct"
        # The profile also has Linux Doorstop files (from a Linux BepInEx zip); an older version deployed one
        (self.pdir / "libdoorstop.so").write_bytes(b"\x7fELF old")
        (self.pdir / "run_bepinex.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        (self.game_dir / "run_bepinex.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        (self.game_dir / ".atlauncher_deployed.json").write_text(json.dumps(["run_bepinex.sh"]), encoding="utf-8")
        (self.game_dir / "libdoorstop.so").write_bytes(b"\x7fELF the user's own")  # Not AT Launcher's: stays
        res = self.launcher.launch(self.game, "Default", modded=True)
        self.assertTrue(res.ok, res.message)
        self.assertEqual(res.command, [str(self.exe)])  # No Windows-style --doorstop arguments
        res.process.wait(timeout=10)
        env = self._game_env()
        self.assertEqual(env["LD_PRELOAD"].split(":")[0], "libdoorstop.so")
        self.assertEqual(env["LD_LIBRARY_PATH"].split(":")[:2], [str(rt.root.resolve()), str(rt.dotnet_dir.resolve())])
        self.assertEqual(env["DOORSTOP_TARGET_ASSEMBLY"], str(self.preloader.resolve()))
        self.assertEqual(env["DOORSTOP_CLR_CORLIB_DIR"], str(rt.dotnet_dir.resolve()))
        self.assertEqual((self.pdir / "BepInEx" / "core" / "libdobby.so").read_bytes(), b"\x7fELF dobby")
        # Nothing went into the game's folder, and AT Launcher's old file is gone
        for name in ("winhttp.dll", "doorstop_config.ini", ".doorstop_version", "run_bepinex.sh"):
            self.assertFalse((self.game_dir / name).exists(), name)
        self.assertEqual((self.game_dir / "libdoorstop.so").read_bytes(), b"\x7fELF the user's own")
        self.assertEqual(json.loads((self.game_dir / ".atlauncher_deployed.json").read_text(encoding="utf-8")), [])

        res = self.launcher.launch(self.game, "Default", modded=False)
        self.assertTrue(res.ok, res.message)
        res.process.wait(timeout=10)
        env = self._game_env()
        self.assertNotIn("libdoorstop.so", env.get("LD_PRELOAD", ""))
        self.assertEqual(env.get("DOORSTOP_ENABLED"), "0")

    def test_steam_launch_leaves_a_launch_file_that_vanilla_removes(self) -> None:
        self._runtime()
        self.ov.launch_mode = "steam_hybrid"
        res = self.launcher.launch(self.game, "Default", modded=True)
        self.assertTrue(res.ok, res.message)
        res.process.wait(timeout=10)
        self.assertEqual(res.command[-2:], ["-applaunch", "239030"])
        data_dir = self.storage.data_dir
        self.assertIsNotNone(nl.read_launch_created(data_dir, "239030"))
        state = (nl.state_dir(data_dir) / "239030.env").read_text(encoding="utf-8")
        self.assertIn(f"DOORSTOP_TARGET_ASSEMBLY={self.preloader.resolve()}", state)
        self.assertTrue(os.access(nl.wrapper_path(data_dir), os.X_OK))
        self.assertIn(nl.launch_option(data_dir), res.message)  # The script never ran yet: say how to set it

        res = self.launcher.launch(self.game, "Default", modded=False)
        self.assertTrue(res.ok, res.message)
        res.process.wait(timeout=10)
        self.assertIsNone(nl.read_launch_created(data_dir, "239030"))

    def test_first_launch_while_offline_says_what_it_needs(self) -> None:
        self.ov.launch_mode = "proton_direct"
        self.launcher.http_session = FakeSession(error=OfflineError())
        res = self.launcher.launch(self.game, "Default", modded=True)
        self.assertFalse(res.ok)
        self.assertIn("una vez", res.message)
        self.assertIn("Modo sin conexión", res.message)
        self.assertEqual(res.command, [])


class LaunchOptionsTests(unittest.TestCase):
    def test_reads_the_games_launch_options_from_every_account(self) -> None:
        from atlauncher_app.core.vdf_parser import read_launch_options

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(read_launch_options(root, "239030"))  # No Steam config at all
            for account, option in (("111", '\\"/d/atlauncher-steam.sh\\" %command%'), ("222", "")):
                cfg = root / "userdata" / account / "config" / "localconfig.vdf"
                cfg.parent.mkdir(parents=True)
                cfg.write_text(
                    '"UserLocalConfigStore"\n{\n "Software"\n {\n  "Valve"\n  {\n   "Steam"\n   {\n    "apps"\n'
                    '    {\n     "239030"\n     {\n      "LaunchOptions"  "' + option + '"\n     }\n    }\n   }\n  }\n }\n}\n',
                    encoding="utf-8",
                )
            self.assertEqual(read_launch_options(root, "239030"), ['"/d/atlauncher-steam.sh" %command%'])
            self.assertEqual(read_launch_options(root, "620"), [])
            status = nl.wrapper_status(root / "data", "239030", str(root))
            self.assertTrue(status["steam_option_set"])
            self.assertEqual(status["last_run_ts"], 0)
            # The option Settings shows already works: the script it points at exists
            self.assertTrue(os.access(nl.wrapper_path(root / "data"), os.X_OK))
            self.assertEqual(status["launch_option"], nl.launch_option(root / "data"))

    def test_the_check_waits_until_the_launch_file_could_no_longer_be_used(self) -> None:
        self.assertGreater(nl.STATE_CHECK_DELAY, nl.STATE_MAX_AGE)


if __name__ == "__main__":
    unittest.main()
