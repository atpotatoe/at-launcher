"""Tests for nested game executable resolution (Linux & Windows), diagnostics engine, and MCP stdio server."""

from __future__ import annotations

import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from atlauncher_app.core.diagnostics import detect_game_engine, diagnose_all_games, diagnose_game, inspect_binary_arch
from atlauncher_app.core.launcher import DEPLOY_MANIFEST, GameLauncher
from atlauncher_app.core.storage import StorageManager
from atlauncher_app.core.system_detect import detect_system, find_game_executable
from atlauncher_app.mcp_server import ATLauncherService, MCPServer
from atlauncher_app.models import GameDef, InstalledMod, SteamInstallation, SystemInfo


def _make_pe(is_64bit: bool = True) -> bytes:
    """Build a minimal valid PE header so inspect_binary_arch identifies PE64/x64 or PE32/x86."""
    buf = bytearray(256)
    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, 0x80)
    buf[0x80:0x84] = b"PE\x00\x00"
    struct.pack_into("<H", buf, 0x84, 0x8664 if is_64bit else 0x014C)
    return bytes(buf)


def _setup_bepinex_mono_profile(pdir: Path, is_64bit: bool = True) -> None:
    core = pdir / "BepInEx" / "core"
    cfg = pdir / "BepInEx" / "config"
    plugins = pdir / "BepInEx" / "plugins"
    core.mkdir(parents=True, exist_ok=True)
    cfg.mkdir(parents=True, exist_ok=True)
    plugins.mkdir(parents=True, exist_ok=True)
    (core / "BepInEx.Preloader.dll").write_bytes(_make_pe(is_64bit))
    (pdir / "winhttp.dll").write_bytes(_make_pe(is_64bit))
    (pdir / ".doorstop_version").write_text("4.5.0\n", encoding="utf-8")
    (pdir / "doorstop_config.ini").write_text(
        "[General]\nenabled = true\ntarget_assembly = BepInEx\\core\\BepInEx.Preloader.dll\n",
        encoding="utf-8",
    )
    (cfg / "BepInEx.cfg").write_text(
        "[Logging.Console]\n## Enables showing a console.\n# Setting type: Boolean\n# Default value: false\nEnabled = false\n",
        encoding="utf-8",
    )


def _make_steam_fixture(tmp: Path) -> tuple[SystemInfo, Path, Path, Path]:
    """Create a fake Steam install containing a nested-folder Unity game like How to Fish."""
    steam_root = tmp / "steam"
    steamapps = steam_root / "steamapps"
    outer_dir = steamapps / "common" / "How to Fish"
    inner_dir = outer_dir / "How to Fish"
    (inner_dir / "How to Fish_Data" / "Managed").mkdir(parents=True)
    (inner_dir / "MonoBleedingEdge").mkdir(parents=True)
    (inner_dir / "How to Fish.exe").write_bytes(_make_pe(True))
    (inner_dir / "UnityPlayer.dll").write_bytes(_make_pe(True))
    # Even if a bigger unrelated helper .exe exists in the subfolder, *_Data matching must win
    (inner_dir / "BigHelperTool.exe").write_bytes(_make_pe(True) + b"\x00" * 4096)

    acf = steamapps / "appmanifest_4001890.acf"
    acf.write_text(
        '"AppState"\n{\n\t"appid"\t\t"4001890"\n\t"name"\t\t"How to Fish"\n\t"installdir"\t\t"How to Fish"\n}\n',
        encoding="utf-8",
    )
    compat_pfx = steamapps / "compatdata" / "4001890" / "pfx"
    compat_pfx.mkdir(parents=True)
    (compat_pfx / "user.reg").write_text(
        'WINE REGISTRY Version 2\n\n[Software\\\\Wine\\\\DllOverrides] 1700000000\n"vcruntime140"="native,builtin"\n',
        encoding="utf-8",
    )

    mock_steam = SteamInstallation(
        kind="native",
        root_path=str(steam_root),
        executable="/bin/true",
        library_paths=[str(steam_root)],
    )
    sys_info = SystemInfo(
        os_name="Linux Test",
        distro_id="test",
        kernel="6.0-test",
        arch="x86_64",
        steam_installs=[mock_steam],
        primary_steam=mock_steam,
        recommended_data_dir=str(tmp / "data"),
    )
    cfg_path = tmp / "cfg" / "settings.json"
    cfg_path.parent.mkdir(parents=True)
    cfg_path.write_text(
        json.dumps({"data_dir": str(tmp / "data"), "migrated_tuxmodman": True, "steam_executable": "/bin/true"}),
        encoding="utf-8",
    )
    return sys_info, cfg_path, outer_dir, inner_dir


class NestedGameDirTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.sys_info, self.cfg_path, self.outer_dir, self.inner_dir = _make_steam_fixture(self.tmp)
        self.storage = StorageManager(self.sys_info, config_path=self.cfg_path)
        self.storage.ensure_base_dirs()
        self.launcher = GameLauncher(self.sys_info, self.storage)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_find_game_executable_prefers_nested_unity_data_match(self) -> None:
        exe = find_game_executable(self.outer_dir, None)
        self.assertEqual(exe, self.inner_dir / "How to Fish.exe")

    def test_resolve_game_dir_descends_into_nested_exe_folder_and_respects_overrides(self) -> None:
        game = GameDef(slug="how-to-fish", name="How to Fish", steam_appid="4001890")
        game.detected_install_dir = str(self.outer_dir)
        game.is_windows_game = True

        # Default resolution: descends into the nested subfolder where How to Fish.exe lives
        self.assertEqual(self.launcher.resolve_game_dir(game), self.inner_dir)

        # override.exe_path takes precedence over detected_install_dir
        alt_dir = self.tmp / "alt_game"
        alt_dir.mkdir()
        alt_exe = alt_dir / "Custom.exe"
        alt_exe.write_bytes(_make_pe(True))
        ov = self.storage.settings.get_game_override(game.slug)
        ov.exe_path = str(alt_exe)
        self.assertEqual(self.launcher.resolve_game_dir(game), alt_dir)

        # Explicit override.game_dir wins over everything
        ov.game_dir = str(self.outer_dir)
        self.assertEqual(self.launcher.resolve_game_dir(game), self.outer_dir)

    @unittest.skipUnless(os.name == "posix", "uses /bin/true as Steam executable")
    def test_launch_cleans_stale_outer_doorstop_and_deploys_next_to_exe(self) -> None:
        game = GameDef(slug="how-to-fish", name="How to Fish", steam_appid="4001890")
        game.detected_install_dir = str(self.outer_dir)
        game.detected_compatdata_dir = str(self.tmp / "steam" / "steamapps" / "compatdata" / "4001890")
        game.is_windows_game = True
        self.storage.create_profile(game.slug, "Default")
        pdir = self.storage.profile_dir(game.slug, "Default")
        _setup_bepinex_mono_profile(pdir)

        # Simulate stale files left in the outer directory by an older AT Launcher
        (self.outer_dir / "winhttp.dll").write_bytes(_make_pe(True))
        (self.outer_dir / "doorstop_config.ini").write_text("[General]\nenabled = true\n", encoding="utf-8")
        (self.outer_dir / ".doorstop_version").write_text("4.5.0\n", encoding="utf-8")
        (self.outer_dir / DEPLOY_MANIFEST).write_text(
            json.dumps([".doorstop_version", "doorstop_config.ini", "winhttp.dll"]),
            encoding="utf-8",
        )

        logs: list[str] = []
        res = self.launcher.launch(game, "Default", modded=True, log_cb=logs.append)
        self.assertTrue(res.ok, res.message)
        if res.process:
            res.process.wait(timeout=10)

        # Stale outer files are cleaned up
        self.assertFalse((self.outer_dir / "winhttp.dll").exists())
        self.assertFalse((self.outer_dir / "doorstop_config.ini").exists())
        self.assertFalse((self.outer_dir / DEPLOY_MANIFEST).exists())

        # Doorstop is deployed right next to How to Fish.exe!
        self.assertTrue((self.inner_dir / "winhttp.dll").is_file())
        self.assertTrue((self.inner_dir / "doorstop_config.ini").is_file())
        ini_txt = (self.inner_dir / "doorstop_config.ini").read_text(encoding="utf-8")
        self.assertIn("enabled = true", ini_txt)
        self.assertIn("BepInEx.Preloader.dll", ini_txt)

    def test_windows_launcher_also_resolves_nested_exe_dir(self) -> None:
        win_root = Path(__file__).resolve().parents[1] / "windows"
        if str(win_root) not in sys.path:
            sys.path.insert(0, str(win_root))
        from atlauncher_win.core.launcher import GameLauncher as WinGameLauncher
        from atlauncher_win.core.storage import StorageManager as WinStorageManager
        from atlauncher_win.core.system_detect import find_game_executable as win_find_exe
        from atlauncher_win.models import GameDef as WinGameDef, SystemInfo as WinSystemInfo

        self.assertEqual(win_find_exe(self.outer_dir, None), self.inner_dir / "How to Fish.exe")
        win_sys = WinSystemInfo(
            os_name="Windows",
            os_build="11",
            arch="AMD64",
            recommended_data_dir=str(self.tmp / "win_data"),
        )
        win_cfg = self.tmp / "win_cfg" / "settings.json"
        win_cfg.parent.mkdir(parents=True)
        win_cfg.write_text(json.dumps({"data_dir": str(self.tmp / "win_data")}), encoding="utf-8")
        win_storage = WinStorageManager(win_sys, config_path=win_cfg)
        win_launcher = WinGameLauncher(win_sys, win_storage)
        wgame = WinGameDef(slug="how-to-fish", name="How to Fish", steam_appid="4001890")
        wgame.detected_install_dir = str(self.outer_dir)
        self.assertEqual(win_launcher.resolve_game_dir(wgame), self.inner_dir)


class DiagnosticsAndMcpTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.sys_info, self.cfg_path, self.outer_dir, self.inner_dir = _make_steam_fixture(self.tmp)
        self.service = ATLauncherService(config_path=self.cfg_path, system=self.sys_info)
        self.storage = self.service.storage
        self.storage.ensure_base_dirs()

        # Populate profile with BepInEx + 1 real mod + 1 accidental installer package
        pdir = self.storage.profile_dir("how-to-fish", "Default")
        _setup_bepinex_mono_profile(pdir)
        mod_dll = pdir / "BepInEx" / "plugins" / "Author-CoolMod" / "CoolMod.dll"
        mod_dll.parent.mkdir(parents=True, exist_ok=True)
        mod_dll.write_bytes(_make_pe(True))
        msi = pdir / "BepInEx" / "plugins" / "Bad-Installer" / "Setup.msi"
        msi.parent.mkdir(parents=True, exist_ok=True)
        msi.write_bytes(b"FAKE_MSI")
        self.storage.save_installed_mods(
            "how-to-fish",
            "Default",
            [
                InstalledMod(
                    full_name="BepInEx-BepInExPack",
                    name="BepInExPack",
                    author="BepInEx",
                    version="5.4.2305",
                    enabled=True,
                    installed_files=["winhttp.dll", "BepInEx/core/BepInEx.Preloader.dll", "doorstop_config.ini"],
                    is_bepinex_pack=True,
                    loader="bepinex",
                ),
                InstalledMod(
                    full_name="Author-CoolMod",
                    name="CoolMod",
                    author="Author",
                    version="1.0.0",
                    enabled=True,
                    installed_files=["BepInEx/plugins/Author-CoolMod/CoolMod.dll"],
                    loader="bepinex",
                ),
                InstalledMod(
                    full_name="Bad-Installer",
                    name="Installer",
                    author="Bad",
                    version="1.0.0",
                    enabled=True,
                    installed_files=["BepInEx/plugins/Bad-Installer/Setup.msi"],
                    loader="bepinex",
                ),
            ],
        )
        # Put stale Doorstop in outer dir to ensure diagnostics catches it
        (self.outer_dir / "winhttp.dll").write_bytes(_make_pe(True))
        (self.outer_dir / DEPLOY_MANIFEST).write_text(json.dumps(["winhttp.dll"]), encoding="utf-8")
        self.server = MCPServer(self.service)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_diagnostics_catches_stale_parent_missing_override_and_program_mod(self) -> None:
        self.assertEqual(inspect_binary_arch(self.inner_dir / "How to Fish.exe"), "PE64/x64")
        self.assertEqual(detect_game_engine(self.inner_dir), "Unity-Mono")

        report = self.service.diagnose_game_tool("how-to-fish")
        self.assertEqual(report["status"], "error")
        self.assertTrue(report["paths"]["nested_exe_dir"])
        self.assertEqual(report["paths"]["resolved_game_dir"], str(self.inner_dir))
        codes = {i["code"] for i in report["issues"]}
        self.assertIn("stale_parent_doorstop", codes)
        self.assertIn("missing_dll_override", codes)
        self.assertIn("program_in_mods", codes)

        # Now apply fixes via MCP tools and verify diagnostics reaches "ok"!
        fix_reg = self.service.fix_dll_override("how-to-fish")
        self.assertTrue(fix_reg["ok"])
        sync = self.service.sync_doorstop("how-to-fish", modded=True, clean_stale_outer=True)
        self.assertTrue(sync["ok"])
        self.assertIn("winhttp.dll", sync["removed_from_outer_dir"])
        rm = self.service.uninstall_mod("how-to-fish", "Bad-Installer")
        self.assertTrue(rm["ok"])

        after = self.service.diagnose_game_tool("how-to-fish")
        self.assertEqual(after["status"], "ok", after["issues"])
        self.assertEqual(after["issues"], [])

    def test_mcp_config_toggle_and_override_tools(self) -> None:
        # Read & update BepInEx.cfg
        cfg_list = self.service.read_config("4001890")
        self.assertIn("BepInEx.cfg", cfg_list["files"])
        upd = self.service.update_config("4001890", "BepInEx.cfg", "Logging.Console", "Enabled", "true")
        self.assertTrue(upd["ok"])
        self.assertEqual(upd["old_value"], "false")
        self.assertEqual(upd["new_value"], "true")

        # Toggle mod off & back on
        t1 = self.service.toggle_mod("how-to-fish", "Author-CoolMod", False)
        self.assertFalse(t1["enabled"])
        t2 = self.service.toggle_mod("how-to-fish", "Author-CoolMod", True)
        self.assertTrue(t2["enabled"])

        # Update game override
        ov = self.service.update_game_override("how-to-fish", bepinex_console=True, extra_launch_args="-popupwindow")
        self.assertTrue(ov["ok"])
        self.assertTrue(ov["override"]["bepinex_console"])
        self.assertEqual(ov["override"]["extra_launch_args"], "-popupwindow")

    def test_mcp_jsonrpc_protocol_newline_and_content_length_framing(self) -> None:
        # 1. Newline-delimited JSON-RPC (standard MCP stdio)
        requests_in = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "diagnose_all_games", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 4, "method": "resources/list"},
            {"jsonrpc": "2.0", "id": 5, "method": "resources/read", "params": {"uri": "atlauncher://status"}},
            {"jsonrpc": "2.0", "id": 6, "method": "prompts/list"},
            {"jsonrpc": "2.0", "id": 7, "method": "prompts/get", "params": {"name": "troubleshoot_game", "arguments": {"game": "how-to-fish"}}},
            {"jsonrpc": "2.0", "id": 8, "method": "ping"},
        ]
        in_buf = io.BytesIO(("\n".join(json.dumps(r) for r in requests_in) + "\n").encode("utf-8"))
        out_buf = io.BytesIO()
        self.server.run_stdio(in_buf, out_buf)

        responses = [json.loads(line) for line in out_buf.getvalue().decode("utf-8").splitlines() if line.strip()]
        self.assertEqual([r["id"] for r in responses], [1, 2, 3, 4, 5, 6, 7, 8])
        self.assertEqual(responses[0]["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(responses[0]["result"]["serverInfo"]["name"], "atlauncher")
        tool_names = {t["name"] for t in responses[1]["result"]["tools"]}
        self.assertIn("diagnose_game", tool_names)
        self.assertIn("sync_doorstop", tool_names)
        self.assertIn("fix_dll_override", tool_names)
        self.assertFalse(responses[2]["result"]["isError"])
        self.assertEqual(responses[2]["result"]["structuredContent"]["summary"]["total"], 1)
        self.assertEqual(len(responses[4]["result"]["contents"]), 1)
        self.assertEqual(len(responses[6]["result"]["messages"]), 1)

        # 2. Content-Length framed JSON-RPC
        raw_req = json.dumps({"jsonrpc": "2.0", "id": 99, "method": "ping"}).encode("utf-8")
        cl_in = io.BytesIO(f"Content-Length: {len(raw_req)}\r\n\r\n".encode("ascii") + raw_req)
        cl_out = io.BytesIO()
        MCPServer(self.service).run_stdio(cl_in, cl_out)
        out_text = cl_out.getvalue().decode("utf-8")
        self.assertTrue(out_text.startswith("Content-Length:"))
        self.assertIn('"id":99', out_text)


if __name__ == "__main__":
    unittest.main()
