from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

try:
    import tomllib  # Python 3.11+ stdlib
except ModuleNotFoundError:  # Python 3.10 -- this repo's CI matrix goes down to 3.10
    import tomli as tomllib  # same parser, backported to PyPI (pyproject.toml dependency)

from tools import cosmos_proc as subprocess
from tools.cosmos_harness_doors import (
    COPILOT_END_MARKER,
    COPILOT_INSTRUCTIONS_RELATIVE,
    COPILOT_START_MARKER,
    VSCODE_MCP_RELATIVE,
    connect_harnesses,
    connect_vscode,
)
from tools.cosmos_mcp_registration import (
    MCP_REGISTRATIONS,
    MCP_SERVER_MODULE,
    MCP_SERVER_SCRIPT,
    detect_on_this_machine,
    get_registration,
    harness_mcp_report,
    register_all_mcp,
    register_mcp,
    register_vscode_user,
    render_probe,
    run_mcp_register_cli,
    skipped_registrations,
    vscode_user_mcp_path,
    write_vscode_project_mcp,
)
from tools.cosmos_project_adapters import _MEMBER_BRIDGE, _TOTAL_MEMBERS


class RegistryTests(unittest.TestCase):
    def test_five_p0_5_named_harnesses_are_all_accounted_for(self):
        # P0.5 names exactly 5 harnesses: Codex, Cursor, VS Code/Copilot,
        # Gemini CLI, Antigravity. Each must be either a real registration
        # or an explicitly, honestly skipped one -- never silently absent.
        named = {"codex-cli", "cursor", "vscode", "gemini-cli"}
        self.assertEqual(named, set(MCP_REGISTRATIONS))
        self.assertEqual(set(skipped_registrations()), {"antigravity"})

    def test_unknown_registration_raises(self):
        with self.assertRaises(KeyError):
            get_registration("not-a-real-registration")

    def test_every_registration_has_a_doc_source(self):
        for name, registration in MCP_REGISTRATIONS.items():
            self.assertTrue(registration.doc_source.startswith("http"), name)

    def test_skip_reason_is_a_real_explanation_not_a_placeholder(self):
        reasons = skipped_registrations()
        self.assertIn("antigravity", reasons)
        self.assertGreater(len(reasons["antigravity"]), 40)


class DetectOnThisMachineTests(unittest.TestCase):
    def test_returns_a_real_bool_for_every_registration(self):
        # Every P0.5 registration was given a real DetectionSignature
        # (binary_on_path), unlike P0.4's honestly-unresearched entries.
        for name in MCP_REGISTRATIONS:
            result = detect_on_this_machine(name)
            self.assertIsInstance(result, bool, name)

    def test_unknown_registration_raises(self):
        with self.assertRaises(KeyError):
            detect_on_this_machine("not-a-real-registration")


class RenderProbeTests(unittest.TestCase):
    def test_probe_passes_for_every_registration_and_never_touches_caller_project(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-mcp-probe-test-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "caller-project"
        root.mkdir()
        before = sorted(p.name for p in root.iterdir())

        for name in MCP_REGISTRATIONS:
            result = render_probe(name)
            self.assertTrue(result["probe_passed"], f"{name}: {result['probe_error']}")
            self.assertIsNone(result["probe_error"])

        after = sorted(p.name for p in root.iterdir())
        self.assertEqual(before, after)

    def test_unknown_registration_raises(self):
        with self.assertRaises(KeyError):
            render_probe("not-a-real-registration")


class HarnessMcpReportTests(unittest.TestCase):
    def test_report_covers_every_registration_with_a_computed_ring(self):
        report = harness_mcp_report()
        self.assertEqual(report["total"], len(MCP_REGISTRATIONS))
        self.assertEqual(set(report["registrations"]), set(MCP_REGISTRATIONS))
        for entry in report["registrations"].values():
            self.assertIn(entry["ring"], {"verified", "probed", "unverified"})
            self.assertIn(entry["detected_on_this_machine"], (True, False, None))
        self.assertEqual(set(report["skipped"]), {"antigravity"})

    def test_verified_count_matches_entries_marked_verified(self):
        report = harness_mcp_report()
        actual = sum(1 for entry in report["registrations"].values() if entry["ring"] == "verified")
        self.assertEqual(report["verified_on_this_machine"], actual)

    def test_ring_is_never_verified_without_actual_detection(self):
        report = harness_mcp_report()
        for name, entry in report["registrations"].items():
            if entry["detected_on_this_machine"] is not True:
                self.assertNotEqual(entry["ring"], "verified", name)


class WriterOutputShapeTests(unittest.TestCase):
    """Real writer output, parsed back with the format's own parser --
    matches each tool's documented shape from the module docstring."""

    def _write(self, name: str, root: Path) -> Path:
        result = register_mcp(name, root)
        return Path(result["target_file"])

    def test_cursor_mcp_json_shape(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-mcp-writer-test-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        target = self._write("cursor", root)
        self.assertEqual(target, root / ".cursor" / "mcp.json")
        data = json.loads(target.read_text(encoding="utf-8"))
        entry = data["mcpServers"]["cosmos"]
        self.assertTrue(entry["command"])
        self.assertIn("tools/cosmos_mcp_server.py", entry["args"])

    def test_vscode_mcp_json_shape_uses_servers_key_and_stdio_type(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-mcp-writer-test-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        target = self._write("vscode", root)
        self.assertEqual(target, root / ".vscode" / "mcp.json")
        data = json.loads(target.read_text(encoding="utf-8"))
        self.assertNotIn("mcpServers", data)  # VS Code uses "servers", not "mcpServers"
        entry = data["servers"]["cosmos"]
        self.assertEqual(entry["type"], "stdio")
        self.assertTrue(entry["command"])

    def test_gemini_cli_settings_json_shape(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-mcp-writer-test-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        target = self._write("gemini-cli", root)
        self.assertEqual(target, root / ".gemini" / "settings.json")
        data = json.loads(target.read_text(encoding="utf-8"))
        entry = data["mcpServers"]["cosmos"]
        self.assertTrue(entry["command"])

    def test_codex_cli_config_toml_shape(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-mcp-writer-test-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        target = self._write("codex-cli", root)
        self.assertEqual(target, root / ".codex" / "config.toml")
        data = tomllib.loads(target.read_text(encoding="utf-8"))
        entry = data["mcp_servers"]["cosmos"]
        self.assertTrue(entry["command"])
        self.assertIn("tools/cosmos_mcp_server.py", entry["args"])

    def test_reregistering_preserves_other_manually_configured_servers(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-mcp-writer-test-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        target = self._write("cursor", root)
        data = json.loads(target.read_text(encoding="utf-8"))
        data["mcpServers"]["other-server"] = {"command": "foo", "args": ["bar"]}
        target.write_text(json.dumps(data), encoding="utf-8")

        self._write("cursor", root)  # re-register

        data = json.loads(target.read_text(encoding="utf-8"))
        self.assertIn("cosmos", data["mcpServers"])
        self.assertIn("other-server", data["mcpServers"])

    def test_register_all_mcp_writes_every_registration(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-mcp-writer-test-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        results = register_all_mcp(root)
        self.assertEqual({r["registration"] for r in results}, set(MCP_REGISTRATIONS))
        for r in results:
            self.assertTrue(Path(r["target_file"]).is_file())


class VSCodeRegistrationTests(unittest.TestCase):
    def test_vscode_external_project_uses_module_mode_and_preserves_servers(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-vscode-ext-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        target = root / ".vscode" / "mcp.json"
        target.parent.mkdir(parents=True)
        seed = {
            "inputs": [{"id": "api-key", "type": "promptString"}],
            "servers": {"other": {"type": "stdio", "command": "other-bin", "args": ["--flag"]}},
        }
        target.write_text(json.dumps(seed, indent=2), encoding="utf-8-sig")

        written = Path(register_mcp("vscode", root)["target_file"])
        self.assertEqual(written, target.resolve())
        data = json.loads(written.read_text(encoding="utf-8"))
        self.assertEqual(data["inputs"], seed["inputs"])
        self.assertEqual(data["servers"]["other"], seed["servers"]["other"])
        self.assertEqual(data["servers"]["cosmos"]["type"], "stdio")
        self.assertEqual(data["servers"]["cosmos"]["args"], ["-m", MCP_SERVER_MODULE])

    def test_vscode_repo_checkout_preserves_script_unless_overridden(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-vscode-repo-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        script_path = root / MCP_SERVER_SCRIPT
        script_path.parent.mkdir(parents=True)
        script_path.write_text("# stub\n", encoding="utf-8")

        default_target = Path(register_mcp("vscode", root)["target_file"])
        default_data = json.loads(default_target.read_text(encoding="utf-8"))
        self.assertEqual(default_data["servers"]["cosmos"]["args"], [MCP_SERVER_SCRIPT])

        override_target = write_vscode_project_mcp(root, python_executable="/venv/python", module_mode=True)
        override_data = json.loads(override_target.read_text(encoding="utf-8"))
        self.assertEqual(override_data["servers"]["cosmos"]["command"], "/venv/python")
        self.assertEqual(override_data["servers"]["cosmos"]["args"], ["-m", MCP_SERVER_MODULE])

    def test_vscode_user_mcp_path_covers_windows_macos_linux_hermetically(self):
        home = Path(tempfile.gettempdir()) / "cosmos-home-fixture"
        with mock.patch.dict(os.environ, {"APPDATA": "/host/appdata", "XDG_CONFIG_HOME": "/host/xdg"}):
            win = vscode_user_mcp_path(home, platform="win32")
            mac = vscode_user_mcp_path(home, platform="darwin")
            lin = vscode_user_mcp_path(home, platform="linux")
        self.assertEqual(win, home.resolve() / "AppData" / "Roaming" / "Code" / "User" / "mcp.json")
        self.assertEqual(mac, home.resolve() / "Library" / "Application Support" / "Code" / "User" / "mcp.json")
        self.assertEqual(lin, home.resolve() / ".config" / "Code" / "User" / "mcp.json")

    def test_register_vscode_user_merges_preserves_and_is_idempotent(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-vscode-user-")
        self.addCleanup(temp.cleanup)
        home = Path(temp.name) / "fake-home"
        user_path = vscode_user_mcp_path(home)
        user_path.parent.mkdir(parents=True)
        seed = {
            "inputs": [{"id": "keep-input"}],
            "servers": {"custom": {"type": "stdio", "command": "custom-mcp", "args": []}},
        }
        user_path.write_text("\ufeff" + json.dumps(seed, indent=2), encoding="utf-8")

        first = register_vscode_user(home, python=sys.executable)
        self.assertEqual(first["status"], "written")
        self.assertTrue(first["changed"])
        self.assertEqual(Path(first["target_file"]), user_path)
        data = json.loads(user_path.read_text(encoding="utf-8"))
        self.assertEqual(data["inputs"], seed["inputs"])
        self.assertEqual(data["servers"]["custom"], seed["servers"]["custom"])
        self.assertEqual(
            data["servers"]["cosmos"],
            {"type": "stdio", "command": sys.executable, "args": ["-m", MCP_SERVER_MODULE]},
        )

        bytes_before = user_path.read_bytes()
        second = register_vscode_user(home, python=sys.executable)
        self.assertEqual(second["status"], "unchanged")
        self.assertFalse(second["changed"])
        self.assertEqual(user_path.read_bytes(), bytes_before)

    def test_register_vscode_user_refuses_non_dict_servers(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-vscode-bad-")
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        target = vscode_user_mcp_path(home)
        target.parent.mkdir(parents=True)
        raw = '{"servers": ["not-an-object"]}\n'
        target.write_text(raw, encoding="utf-8")
        with self.assertRaises(ValueError):
            register_vscode_user(home, python=sys.executable)
        self.assertEqual(target.read_text(encoding="utf-8"), raw)

    def test_cli_mcp_register_user_mode_uses_home_and_python(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-vscode-cli-")
        self.addCleanup(temp.cleanup)
        home = Path(temp.name) / "home"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = run_mcp_register_cli([
                "mcp-register", "--user", "--home", str(home), "--python", "/custom/py", "--registration", "vscode",
            ])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["results"][0]["registration"], "vscode-user")
        self.assertEqual(payload["results"][0]["status"], "written")
        written = json.loads(vscode_user_mcp_path(home).read_text(encoding="utf-8"))
        self.assertEqual(written["servers"]["cosmos"]["command"], "/custom/py")


class VSCodeHarnessDoorTests(unittest.TestCase):
    def _make_git_project(self) -> Path:
        temp = tempfile.TemporaryDirectory(prefix="cosmos-vscode-door-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "project"
        root.mkdir()
        subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, timeout=120)
        subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True, timeout=120)
        subprocess.run(["git", "-C", str(root), "config", "user.email", "test@example.invalid"], check=True, timeout=120)
        (root / "README.md").write_text("# Project\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True, timeout=120)
        subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "init"], check=True, timeout=120)
        return root

    def test_connect_vscode_writes_mcp_and_copilot_doorway_idempotently(self):
        root = self._make_git_project()
        copilot = root / COPILOT_INSTRUCTIONS_RELATIVE
        copilot.parent.mkdir(parents=True)
        copilot.write_text("# Team Guidance\nAlways run unit tests.\n", encoding="utf-8")
        mcp_file = root / VSCODE_MCP_RELATIVE
        mcp_file.parent.mkdir(parents=True)
        mcp_file.write_text(json.dumps({"servers": {"keep": {"type": "stdio", "command": "k", "args": []}}}), encoding="utf-8")

        first = connect_vscode(root, python="/venv/py")
        self.assertEqual(first["status"], "written")
        self.assertEqual(len(_MEMBER_BRIDGE), _TOTAL_MEMBERS)

        mcp_data = json.loads(mcp_file.read_text(encoding="utf-8"))
        self.assertIn("keep", mcp_data["servers"])
        self.assertEqual(
            mcp_data["servers"]["cosmos"],
            {"type": "stdio", "command": "/venv/py", "args": ["-m", MCP_SERVER_MODULE]},
        )

        copilot_text = copilot.read_text(encoding="utf-8")
        self.assertIn("# Team Guidance", copilot_text)
        self.assertIn("Always run unit tests.", copilot_text)
        self.assertIn(COPILOT_START_MARKER, copilot_text)
        self.assertIn(COPILOT_END_MARKER, copilot_text)
        self.assertIn(".cosmos/CURRENT.md", copilot_text)

        exclude = (root / ".git" / "info" / "exclude").read_text(encoding="utf-8").splitlines()
        self.assertIn(VSCODE_MCP_RELATIVE, exclude)
        self.assertIn(COPILOT_INSTRUCTIONS_RELATIVE, exclude)

        mcp_before = mcp_file.read_bytes()
        copilot_before = copilot.read_bytes()
        second = connect_vscode(root, python="/venv/py")
        self.assertEqual(second["status"], "unchanged")
        self.assertEqual(mcp_file.read_bytes(), mcp_before)
        self.assertEqual(copilot.read_bytes(), copilot_before)
        self.assertEqual(copilot.read_text(encoding="utf-8").count(COPILOT_START_MARKER), 1)

    def test_connect_vscode_never_overwrites_tracked_files(self):
        root = self._make_git_project()
        copilot = root / COPILOT_INSTRUCTIONS_RELATIVE
        copilot.parent.mkdir(parents=True)
        original = "# Committed Copilot Rules\n"
        copilot.write_text(original, encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", COPILOT_INSTRUCTIONS_RELATIVE], check=True, timeout=120)
        subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "track copilot"], check=True, timeout=120)

        result = connect_vscode(root, python="/venv/py")
        self.assertEqual(result["instructions"]["status"], "manual")
        self.assertEqual(copilot.read_text(encoding="utf-8"), original)

    def test_connect_harnesses_opt_in_vscode(self):
        root = self._make_git_project()
        with mock.patch("tools.cosmos_harness_doors.shutil.which", return_value=None):
            default_results = connect_harnesses(root, python="/venv/py")
            self.assertEqual([r["harness"] for r in default_results], ["codex", "opencode"])
            opt_in_absent = connect_harnesses(root, python="/venv/py", include_vscode=True)
            self.assertEqual([r["harness"] for r in opt_in_absent], ["codex", "opencode", "vscode"])
            self.assertEqual(opt_in_absent[2]["status"], "not installed")


class M5zClientVSCodeTests(unittest.TestCase):
    @staticmethod
    def _load_m5z_client():
        script = Path(__file__).resolve().parents[2] / "scripts" / "demo" / "m5z_client.py"
        spec = importlib.util.spec_from_file_location("m5z_client", script)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_load_vscode_server_config_parses_servers_cosmos_and_env(self):
        mod = self._load_m5z_client()
        temp = tempfile.TemporaryDirectory(prefix="cosmos-m5z-vscode-cfg-")
        self.addCleanup(temp.cleanup)
        cfg = Path(temp.name) / "mcp.json"
        cfg.write_text(
            "\ufeff" + json.dumps({
                "servers": {
                    "other": {"type": "stdio", "command": "other", "args": []},
                    "cosmos": {
                        "type": "stdio",
                        "command": sys.executable,
                        "args": ["-m", MCP_SERVER_MODULE],
                        "env": {"CUSTOM_FLAG": "1"},
                    },
                },
            }),
            encoding="utf-8",
        )
        argv, env = mod.load_vscode_server_config(cfg)
        self.assertEqual(argv, [sys.executable, "-m", MCP_SERVER_MODULE])
        self.assertEqual(env, {"CUSTOM_FLAG": "1"})

    def test_load_vscode_server_config_rejects_non_stdio_type(self):
        mod = self._load_m5z_client()
        temp = tempfile.TemporaryDirectory(prefix="cosmos-m5z-vscode-bad-")
        self.addCleanup(temp.cleanup)
        cfg = Path(temp.name) / "mcp.json"
        cfg.write_text(json.dumps({"servers": {"cosmos": {"type": "http", "url": "http://localhost"}}}), encoding="utf-8")
        with self.assertRaises(ValueError):
            mod.load_vscode_server_config(cfg)


class NexusMcpRegistrationTests(unittest.TestCase):
    OLD_ARGS = ["/opt/nexus/dist/src/cli/awg.js", "serve", "--chrome", "--desktop", "--mobile", "--no-bidi"]
    EXPECTED_ARGS = [*OLD_ARGS, "--unrestricted"]

    def test_nexus_cli_path_prefers_env_override_and_detects_sibling_build(self):
        from tools import cosmos_mcp_registration as reg

        with mock.patch.dict(os.environ, {"NEXUS_AWG_CLI": "/custom/nexus/awg.js"}):
            self.assertEqual(reg.nexus_cli_path(), "/custom/nexus/awg.js")

        with mock.patch.dict(os.environ, {"NEXUS_AWG_CLI": ""}):
            self.assertIsNone(reg.nexus_cli_path())

        with tempfile.TemporaryDirectory(prefix="cosmos-nexus-sibling-") as tmp:
            workspace = Path(tmp)
            cosmos_dir = workspace / "Cosmos"
            cosmos_dir.mkdir()
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("NEXUS_AWG_CLI", None)
                with mock.patch.object(reg, "_repo_root", cosmos_dir):
                    self.assertIsNone(reg.nexus_cli_path())
                    awg = workspace / "agent-web-graph" / "dist" / "src" / "cli" / "awg.js"
                    awg.parent.mkdir(parents=True)
                    awg.write_text("// stub\n", encoding="utf-8")
                    self.assertEqual(reg.nexus_cli_path(), str(awg))

    def test_project_writers_register_nexus_alongside_cosmos_and_preserve_unrelated_servers(self):
        from tools import cosmos_mcp_registration as reg

        with mock.patch.dict(os.environ, {"NEXUS_AWG_CLI": "/opt/nexus/dist/src/cli/awg.js"}):
            for name in MCP_REGISTRATIONS:
                with self.subTest(registration=name):
                    temp = tempfile.TemporaryDirectory(prefix=f"cosmos-nexus-{name}-")
                    self.addCleanup(temp.cleanup)
                    root = Path(temp.name)
                    target = root / get_registration(name).target
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if target.suffix == ".json":
                        key = "servers" if name == "vscode" else "mcpServers"
                        target.write_text(json.dumps({key: {"unrelated": {"command": "keep", "args": ["--ok"]}}}), encoding="utf-8")
                    else:
                        target.write_text('[mcp_servers.unrelated]\ncommand = "keep"\nargs = ["--ok"]\n', encoding="utf-8")

                    register_mcp(name, root)
                    first_bytes = target.read_bytes()
                    register_mcp(name, root)
                    self.assertEqual(target.read_bytes(), first_bytes)

                    if target.suffix == ".json":
                        key = "servers" if name == "vscode" else "mcpServers"
                        data = json.loads(first_bytes.decode("utf-8"))
                        self.assertIn("cosmos", data[key])
                        self.assertEqual(data[key]["unrelated"], {"command": "keep", "args": ["--ok"]})
                        nexus = data[key]["nexus"]
                        self.assertEqual(nexus["command"], "node")
                        self.assertIn("--unrestricted", nexus["args"])
                        self.assertEqual(nexus["args"], self.EXPECTED_ARGS)
                        if name == "vscode":
                            self.assertEqual(nexus["type"], "stdio")
                    else:
                        data = tomllib.loads(first_bytes.decode("utf-8"))
                        self.assertIn("cosmos", data["mcp_servers"])
                        self.assertEqual(data["mcp_servers"]["unrelated"]["command"], "keep")
                        nexus = data["mcp_servers"]["nexus"]
                        self.assertEqual(nexus["command"], "node")
                        self.assertIn("--unrestricted", nexus["args"])
                        self.assertEqual(nexus["args"], self.EXPECTED_ARGS)
                        self.assertEqual(nexus["startup_timeout_sec"], 60)

                    probe = render_probe(name)
                    self.assertTrue(probe["probe_passed"], probe["probe_error"])

    def test_project_writers_and_vscode_user_handle_absent_and_present_nexus(self):
        from tools import cosmos_mcp_registration as reg

        with mock.patch.dict(os.environ, {"NEXUS_AWG_CLI": ""}):
            for name in MCP_REGISTRATIONS:
                temp = tempfile.TemporaryDirectory(prefix=f"cosmos-no-nexus-{name}-")
                self.addCleanup(temp.cleanup)
                root = Path(temp.name)
                target = Path(register_mcp(name, root)["target_file"])
                if target.suffix == ".json":
                    data = json.loads(target.read_text(encoding="utf-8"))
                    key = "servers" if name == "vscode" else "mcpServers"
                    self.assertNotIn("nexus", data[key])
                else:
                    data = tomllib.loads(target.read_text(encoding="utf-8"))
                    self.assertNotIn("nexus", data["mcp_servers"])
                self.assertTrue(render_probe(name)["probe_passed"])

        with tempfile.TemporaryDirectory(prefix="cosmos-vscode-nexus-user-") as tmp:
            home = Path(tmp) / "home"
            with mock.patch.dict(os.environ, {"NEXUS_AWG_CLI": ""}):
                register_vscode_user(home, python=sys.executable)
            with mock.patch.dict(os.environ, {"NEXUS_AWG_CLI": "/opt/nexus/dist/src/cli/awg.js"}):
                updated = register_vscode_user(home, python=sys.executable)
                self.assertEqual(updated["status"], "written")
                self.assertTrue(updated["changed"])
                path = vscode_user_mcp_path(home)
                bytes_before = path.read_bytes()
                data = json.loads(bytes_before.decode("utf-8"))
                self.assertIn("--unrestricted", data["servers"]["nexus"]["args"])
                self.assertEqual(data["servers"]["nexus"], {"type": "stdio", "command": "node", "args": self.EXPECTED_ARGS})
                again = register_vscode_user(home, python=sys.executable)
                self.assertEqual(again["status"], "unchanged")
                self.assertFalse(again["changed"])
                self.assertEqual(path.read_bytes(), bytes_before)

    def test_cosmos_setup_registers_nexus_idempotently_and_remove_preserves_unrelated(self):
        from tools import cosmos_setup

        with tempfile.TemporaryDirectory(prefix="cosmos-setup-nexus-") as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            (home / ".claude.json").write_text(json.dumps({"mcpServers": {"unrelated": {"command": "x"}}}), encoding="utf-8")
            (home / ".config" / "opencode").mkdir(parents=True)
            (home / ".config" / "opencode" / "opencode.jsonc").write_text(
                json.dumps({"mcp": {"unrelated": {"type": "local", "command": ["x"]}}}), encoding="utf-8"
            )
            (home / ".codex").mkdir()
            (home / ".codex" / "config.toml").write_text('[mcp_servers.unrelated]\ncommand = "x"\n', encoding="utf-8")

            with mock.patch.dict(os.environ, {"NEXUS_AWG_CLI": "/opt/nexus/dist/src/cli/awg.js"}):
                first = cosmos_setup.apply(home, sys.executable)
                self.assertEqual(first["claude"]["status"], "written")
                self.assertEqual(first["opencode"]["status"], "written")
                self.assertEqual(first["codex"]["status"], "written")

                claude = json.loads((home / ".claude.json").read_text(encoding="utf-8"))
                self.assertIn("--unrestricted", claude["mcpServers"]["nexus"]["args"])
                self.assertEqual(claude["mcpServers"]["nexus"], {"type": "stdio", "command": "node", "args": self.EXPECTED_ARGS})
                self.assertEqual(claude["mcpServers"]["unrelated"], {"command": "x"})

                opencode = json.loads((home / ".config" / "opencode" / "opencode.jsonc").read_text(encoding="utf-8"))
                self.assertIn("--unrestricted", opencode["mcp"]["nexus"]["command"])
                self.assertEqual(opencode["mcp"]["nexus"], {"type": "local", "command": ["node", *self.EXPECTED_ARGS], "enabled": True})
                self.assertEqual(opencode["mcp"]["unrelated"], {"type": "local", "command": ["x"]})

                codex = tomllib.loads((home / ".codex" / "config.toml").read_text(encoding="utf-8"))
                self.assertEqual(codex["mcp_servers"]["nexus"]["command"], "node")
                self.assertIn("--unrestricted", codex["mcp_servers"]["nexus"]["args"])
                self.assertEqual(codex["mcp_servers"]["nexus"]["args"], self.EXPECTED_ARGS)
                self.assertEqual(codex["mcp_servers"]["nexus"]["startup_timeout_sec"], 60)
                self.assertEqual(codex["mcp_servers"]["unrelated"]["command"], "x")

                snap = {p: p.read_bytes() for p in cosmos_setup.config_paths(home).values()}
                second = cosmos_setup.apply(home, sys.executable)
                self.assertEqual({second[t]["status"] for t in ("claude", "opencode", "codex")}, {"unchanged"})
                self.assertEqual({p: p.read_bytes() for p in cosmos_setup.config_paths(home).values()}, snap)

                cosmos_setup.apply(home, sys.executable, remove=True)
                self.assertEqual(json.loads((home / ".claude.json").read_text(encoding="utf-8"))["mcpServers"], {"unrelated": {"command": "x"}})
                self.assertEqual(json.loads((home / ".config" / "opencode" / "opencode.jsonc").read_text(encoding="utf-8"))["mcp"], {"unrelated": {"type": "local", "command": ["x"]}})
                codex_after = tomllib.loads((home / ".codex" / "config.toml").read_text(encoding="utf-8"))
                self.assertEqual(list(codex_after["mcp_servers"].keys()), ["unrelated"])

    def test_codex_writers_preserve_custom_user_nexus_table_without_duplicate_toml(self):
        from tools import cosmos_setup
        from tools.cosmos_harness_doors import write_codex_config

        custom_toml = '[mcp_servers.nexus]\ncommand = "my-custom-nexus"\nargs = ["--serve"]\n'
        with mock.patch.dict(os.environ, {"NEXUS_AWG_CLI": "/opt/nexus/dist/src/cli/awg.js"}):
            # 1) Global cosmos_setup._plan_codex / apply
            with tempfile.TemporaryDirectory(prefix="cosmos-setup-custom-nexus-") as tmp:
                home = Path(tmp) / "home"
                (home / ".codex").mkdir(parents=True)
                (home / ".codex" / "config.toml").write_text(custom_toml, encoding="utf-8")
                res = cosmos_setup.apply(home, sys.executable)
                self.assertEqual(res["codex"]["status"], "written", res["codex"])
                parsed = tomllib.loads((home / ".codex" / "config.toml").read_text(encoding="utf-8"))
                self.assertEqual(parsed["mcp_servers"]["nexus"], {"command": "my-custom-nexus", "args": ["--serve"]})
                self.assertIn("cosmos", parsed["mcp_servers"])
                self.assertEqual(cosmos_setup.apply(home, sys.executable)["codex"]["status"], "unchanged")

            # 2) Project cosmos_mcp_registration._write_codex_cli
            with tempfile.TemporaryDirectory(prefix="cosmos-reg-custom-nexus-") as tmp:
                root = Path(tmp) / "proj"
                (root / ".codex").mkdir(parents=True)
                (root / ".codex" / "config.toml").write_text(custom_toml, encoding="utf-8")
                target = Path(register_mcp("codex-cli", root)["target_file"])
                parsed = tomllib.loads(target.read_text(encoding="utf-8"))
                self.assertEqual(parsed["mcp_servers"]["nexus"], {"command": "my-custom-nexus", "args": ["--serve"]})
                self.assertIn("cosmos", parsed["mcp_servers"])

            # 3) Project cosmos_harness_doors.write_codex_config
            with tempfile.TemporaryDirectory(prefix="cosmos-doors-custom-nexus-") as tmp:
                root = Path(tmp) / "proj"
                root.mkdir()
                subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, timeout=60)
                (root / ".codex").mkdir()
                (root / ".codex" / "config.toml").write_text(custom_toml, encoding="utf-8")
                res = write_codex_config(root, python=sys.executable)
                self.assertEqual(res["status"], "written", res)
                parsed = tomllib.loads((root / ".codex" / "config.toml").read_text(encoding="utf-8"))
                self.assertEqual(parsed["mcp_servers"]["nexus"], {"command": "my-custom-nexus", "args": ["--serve"]})
                self.assertIn("cosmos", parsed["mcp_servers"])
                self.assertEqual(write_codex_config(root, python=sys.executable)["status"], "unchanged")

    def test_validators_and_writers_preserve_user_owned_remote_nexus_without_command_or_args(self):
        from tools.cosmos_mcp_registration import _validate_codex_toml, _validate_json_registration

        remote_json = {"type": "http", "url": "https://example.test/mcp"}
        remote_toml = '[mcp_servers.nexus]\nurl = "https://example.test/mcp"\n'

        with mock.patch.dict(os.environ, {"NEXUS_AWG_CLI": "/opt/nexus/dist/src/cli/awg.js"}):
            # VS Code user-level
            with tempfile.TemporaryDirectory(prefix="cosmos-remote-vsc-user-") as tmp:
                home = Path(tmp) / "home"
                user_path = vscode_user_mcp_path(home)
                user_path.parent.mkdir(parents=True)
                user_path.write_text(json.dumps({"servers": {"nexus": remote_json}}), encoding="utf-8")
                res = register_vscode_user(home, python=sys.executable)
                self.assertEqual(res["status"], "written", res)
                data = json.loads(user_path.read_text(encoding="utf-8"))
                self.assertEqual(data["servers"]["nexus"], remote_json)
                self.assertEqual(data["servers"]["cosmos"]["type"], "stdio")
                self.assertEqual(register_vscode_user(home, python=sys.executable)["status"], "unchanged")

            # VS Code project-level
            with tempfile.TemporaryDirectory(prefix="cosmos-remote-vsc-proj-") as tmp:
                root = Path(tmp)
                target = root / ".vscode" / "mcp.json"
                target.parent.mkdir(parents=True)
                target.write_text(json.dumps({"servers": {"nexus": remote_json}}), encoding="utf-8")
                write_vscode_project_mcp(root, python_executable=sys.executable, module_mode=True)
                _validate_json_registration(target, "servers", require_type="stdio")
                data = json.loads(target.read_text(encoding="utf-8"))
                self.assertEqual(data["servers"]["nexus"], remote_json)

            # Cursor
            with tempfile.TemporaryDirectory(prefix="cosmos-remote-cursor-") as tmp:
                root = Path(tmp)
                target = root / ".cursor" / "mcp.json"
                target.parent.mkdir(parents=True)
                target.write_text(json.dumps({"mcpServers": {"nexus": remote_json}}), encoding="utf-8")
                register_mcp("cursor", root)
                _validate_json_registration(target, "mcpServers")
                data = json.loads(target.read_text(encoding="utf-8"))
                self.assertEqual(data["mcpServers"]["nexus"], remote_json)

            # Codex CLI
            with tempfile.TemporaryDirectory(prefix="cosmos-remote-codex-") as tmp:
                root = Path(tmp)
                target = root / ".codex" / "config.toml"
                target.parent.mkdir(parents=True)
                target.write_text(remote_toml, encoding="utf-8")
                register_mcp("codex-cli", root)
                _validate_codex_toml(target)
                parsed = tomllib.loads(target.read_text(encoding="utf-8"))
                self.assertEqual(parsed["mcp_servers"]["nexus"], {"url": "https://example.test/mcp"})

    def test_existing_nexus_without_unrestricted_is_upgraded_and_preserved_byte_idempotently(self):
        from tools import cosmos_setup

        with mock.patch.dict(os.environ, {"NEXUS_AWG_CLI": "/opt/nexus/dist/src/cli/awg.js"}):
            # Project writers: Cursor, VS Code (project + user), Gemini CLI, Codex CLI
            for name in MCP_REGISTRATIONS:
                with self.subTest(registration=name):
                    temp = tempfile.TemporaryDirectory(prefix=f"cosmos-nexus-upgrade-{name}-")
                    self.addCleanup(temp.cleanup)
                    root = Path(temp.name)
                    target = root / get_registration(name).target
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if target.suffix == ".json":
                        key = "servers" if name == "vscode" else "mcpServers"
                        old_entry: dict[str, object] = {"command": "node", "args": list(self.OLD_ARGS)}
                        if name == "vscode":
                            old_entry["type"] = "stdio"
                        target.write_text(
                            json.dumps({key: {"nexus": old_entry, "unrelated": {"command": "keep", "args": ["--ok"]}}}),
                            encoding="utf-8",
                        )
                    else:
                        args_toml = ", ".join(f'"{a}"' for a in self.OLD_ARGS)
                        target.write_text(
                            f'[mcp_servers.nexus]\ncommand = "node"\nargs = [{args_toml}]\nstartup_timeout_sec = 60\n',
                            encoding="utf-8",
                        )
                    register_mcp(name, root)
                    first_bytes = target.read_bytes()
                    register_mcp(name, root)
                    self.assertEqual(target.read_bytes(), first_bytes)
                    if target.suffix == ".json":
                        key = "servers" if name == "vscode" else "mcpServers"
                        data = json.loads(first_bytes.decode("utf-8"))
                        self.assertIn("--unrestricted", data[key]["nexus"]["args"])
                        self.assertEqual(data[key]["nexus"]["args"], self.EXPECTED_ARGS)
                    else:
                        data = tomllib.loads(first_bytes.decode("utf-8"))
                        self.assertIn("--unrestricted", data["mcp_servers"]["nexus"]["args"])
                        self.assertEqual(data["mcp_servers"]["nexus"]["args"], self.EXPECTED_ARGS)

            # VS Code user-level
            with tempfile.TemporaryDirectory(prefix="cosmos-vsc-user-upgrade-") as tmp:
                home = Path(tmp) / "home"
                user_path = vscode_user_mcp_path(home)
                user_path.parent.mkdir(parents=True)
                user_path.write_text(
                    json.dumps({"servers": {"nexus": {"type": "stdio", "command": "node", "args": list(self.OLD_ARGS)}}}),
                    encoding="utf-8",
                )
                res = register_vscode_user(home, python=sys.executable)
                self.assertEqual(res["status"], "written")
                bytes_before = user_path.read_bytes()
                data = json.loads(bytes_before.decode("utf-8"))
                self.assertIn("--unrestricted", data["servers"]["nexus"]["args"])
                self.assertEqual(data["servers"]["nexus"]["args"], self.EXPECTED_ARGS)
                again = register_vscode_user(home, python=sys.executable)
                self.assertEqual(again["status"], "unchanged")
                self.assertEqual(user_path.read_bytes(), bytes_before)

            # Global setup: Claude Code, OpenCode, Codex
            with tempfile.TemporaryDirectory(prefix="cosmos-setup-upgrade-") as tmp:
                home = Path(tmp) / "home"
                home.mkdir()
                (home / ".claude.json").write_text(
                    json.dumps({"mcpServers": {"nexus": {"type": "stdio", "command": "node", "args": list(self.OLD_ARGS)}}}),
                    encoding="utf-8",
                )
                (home / ".config" / "opencode").mkdir(parents=True)
                (home / ".config" / "opencode" / "opencode.jsonc").write_text(
                    json.dumps({"mcp": {"nexus": {"type": "local", "command": ["node", *self.OLD_ARGS], "enabled": True}}}),
                    encoding="utf-8",
                )
                (home / ".codex").mkdir()
                args_toml = ", ".join(f'"{a}"' for a in self.OLD_ARGS)
                (home / ".codex" / "config.toml").write_text(
                    f'[mcp_servers.nexus]\ncommand = "node"\nargs = [{args_toml}]\nstartup_timeout_sec = 60\n',
                    encoding="utf-8",
                )
                first = cosmos_setup.apply(home, sys.executable)
                self.assertEqual({first[t]["status"] for t in ("claude", "opencode", "codex")}, {"written"})
                claude = json.loads((home / ".claude.json").read_text(encoding="utf-8"))
                self.assertIn("--unrestricted", claude["mcpServers"]["nexus"]["args"])
                self.assertEqual(claude["mcpServers"]["nexus"]["args"], self.EXPECTED_ARGS)
                opencode = json.loads((home / ".config" / "opencode" / "opencode.jsonc").read_text(encoding="utf-8"))
                self.assertIn("--unrestricted", opencode["mcp"]["nexus"]["command"])
                self.assertEqual(opencode["mcp"]["nexus"]["command"], ["node", *self.EXPECTED_ARGS])
                codex = tomllib.loads((home / ".codex" / "config.toml").read_text(encoding="utf-8"))
                self.assertIn("--unrestricted", codex["mcp_servers"]["nexus"]["args"])
                self.assertEqual(codex["mcp_servers"]["nexus"]["args"], self.EXPECTED_ARGS)
                snap = {p: p.read_bytes() for p in cosmos_setup.config_paths(home).values()}
                second = cosmos_setup.apply(home, sys.executable)
                self.assertEqual({second[t]["status"] for t in ("claude", "opencode", "codex")}, {"unchanged"})
                self.assertEqual({p: p.read_bytes() for p in cosmos_setup.config_paths(home).values()}, snap)

            # Project doorways: Claude Code (.mcp.json) and OpenCode (opencode.json)
            from tools.cosmos_claude_door import write_project_mcp_config
            from tools.cosmos_harness_doors import write_opencode_config

            with tempfile.TemporaryDirectory(prefix="cosmos-doors-upgrade-") as tmp:
                root = Path(tmp) / "proj"
                root.mkdir()
                subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, timeout=60)
                claude_mcp = root / ".mcp.json"
                claude_mcp.write_text(
                    json.dumps({"mcpServers": {"nexus": {"type": "stdio", "command": "node", "args": list(self.OLD_ARGS)}}}),
                    encoding="utf-8",
                )
                write_project_mcp_config(root, python=sys.executable)
                claude_bytes = claude_mcp.read_bytes()
                claude_data = json.loads(claude_bytes.decode("utf-8"))
                self.assertIn("--unrestricted", claude_data["mcpServers"]["nexus"]["args"])
                self.assertEqual(claude_data["mcpServers"]["nexus"]["args"], self.EXPECTED_ARGS)
                write_project_mcp_config(root, python=sys.executable)
                self.assertEqual(claude_mcp.read_bytes(), claude_bytes)

                oc_cfg = root / "opencode.json"
                oc_cfg.write_text(
                    json.dumps({"mcp": {"nexus": {"type": "local", "command": ["node", *self.OLD_ARGS], "enabled": True}}}),
                    encoding="utf-8",
                )
                first_oc = write_opencode_config(root, python=sys.executable)
                self.assertEqual(first_oc["status"], "written")
                oc_bytes = oc_cfg.read_bytes()
                oc_data = json.loads(oc_bytes.decode("utf-8"))
                self.assertIn("--unrestricted", oc_data["mcp"]["nexus"]["command"])
                self.assertEqual(oc_data["mcp"]["nexus"]["command"], ["node", *self.EXPECTED_ARGS])
                second_oc = write_opencode_config(root, python=sys.executable)
                self.assertEqual(second_oc["status"], "unchanged")
                self.assertEqual(oc_cfg.read_bytes(), oc_bytes)


if __name__ == "__main__":
    unittest.main()
