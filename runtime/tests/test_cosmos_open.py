"""`cosmos open` starts Studio in the background, for the project that asked.

The 1.6.0.dev2 launcher waited for a server that never exits (a 30-second
timeout that killed the Studio it had just started) and ran it from the
installed package directory, so Studio served the package instead of the
World. These tests pin the fixed contract: ready within ten seconds, real
Studio UI over HTTP, state recorded in the project, a live instance reused.
"""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import socket
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from tools import cosmos_proc as subprocess
from tools import cosmos as cosmos_cli
from tools.cosmos import build_parser, cmd_init, cmd_open


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _get(url: str) -> tuple[int, bytes]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=5) as response:
        return response.status, response.read()


STUDIO_CLIENT_HARNESS = r'''
import assert from "node:assert";
import {
  sanitizeReceiptText,
  renderTimeline,
  renderHarnessModelTable,
} from "./studio_under_test.mjs";

const redactions = [
  ["C:/Users/Harvey/private/notes.txt", "[home]"],
  ["/home/harvey/.ssh/id_rsa", "[home]"],
  ["harvey@example.com", "[email]"],
  ["api_key=sk-abcdefghijklmnopqrstuvwxyz", "[redacted-credential]"],
  ["Bearer abc.def.ghi", "[redacted-credential]"],
];
for (const [input, marker] of redactions) {
  const output = sanitizeReceiptText(input);
  assert.ok(output.includes(marker), `${input} -> ${output}`);
  assert.ok(!output.includes("Harvey"), output);
  assert.ok(!output.includes("harvey@example.com"), output);
  assert.ok(!output.includes("sk-abcdefghijklmnopqrstuvwxyz"), output);
}

const timeline = renderTimeline([
  {
    kind: "guard.blocked",
    at: "2026-01-02T00:00:00Z",
    summary: "<script>alert(1)</script>",
    harness: "claude-code",
    model: "claude-3-7-sonnet",
    rules: ["G-01"],
  },
]);
assert.ok(timeline.includes("&lt;script&gt;"), timeline);
assert.ok(!timeline.includes("<script>"), timeline);
assert.ok(timeline.includes("G-01"), timeline);

const table = renderHarnessModelTable([
  {
    harness: "claude-code",
    model: "claude-3-7-sonnet",
    events: 2,
    guard_blocked: 1,
    verifications_passed: 1,
    verifications_failed: 0,
  },
]);
assert.ok(table.includes("claude-code"), table);
assert.ok(table.includes("100"), table);
console.log("ok");
'''

class CosmosOpenTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-open-test-")
        self.root = Path(self._tmp.name).resolve()
        (self.root / "src").mkdir()
        (self.root / "src" / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
        git = subprocess.run(["git", "init", "-q"], cwd=str(self.root), capture_output=True, text=True)
        self.assertEqual(git.returncode, 0, git.stderr)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=str(self.root), check=False)
        subprocess.run(["git", "config", "user.email", "test@example.test"], cwd=str(self.root), check=False)
        subprocess.run(["git", "add", "-A"], cwd=str(self.root), check=False)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(self.root), check=False)
        self.port = _free_port()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cmd_init(self.root), 0)
        self._pid: int | None = None
        self._extra_roots: list[Path] = []

    def _second_repo(self) -> Path:
        tmp = tempfile.TemporaryDirectory(prefix="cosmos-open-test-2-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        (root / "src").mkdir()
        (root / "src" / "app.py").write_text("def run():\n    return 2\n", encoding="utf-8")
        git = subprocess.run(["git", "init", "-q"], cwd=str(root), capture_output=True, text=True)
        self.assertEqual(git.returncode, 0, git.stderr)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=str(root), check=False)
        subprocess.run(["git", "config", "user.email", "test@example.test"], cwd=str(root), check=False)
        subprocess.run(["git", "add", "-A"], cwd=str(root), check=False)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(root), check=False)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cmd_init(root), 0)
        self._extra_roots.append(root)
        return root

    def tearDown(self) -> None:
        pids: list[int] = []
        if self._pid is not None:
            pids.append(self._pid)
        for root in [self.root, *self._extra_roots]:
            record = root / ".cosmos" / "studio.json"
            if record.is_file():
                try:
                    pids.append(int(json.loads(record.read_text(encoding="utf-8"))["pid"]))
                except (OSError, ValueError, KeyError):
                    pass
        for pid in sorted(set(pids)):
            subprocess.kill_tree(pid)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and subprocess.is_alive(pid):
                time.sleep(0.1)
            for proc in list(cosmos_cli._STUDIO_DAEMONS):
                if proc.pid != pid:
                    continue
                try:
                    proc.wait(timeout=10)
                except Exception:
                    pass
                cosmos_cli._STUDIO_DAEMONS.remove(proc)
        self._tmp.cleanup()

    def _open(self) -> tuple[int, float]:
        started = time.monotonic()
        with contextlib.redirect_stdout(io.StringIO()):
            rc = cmd_open(self.root, port=self.port, no_browser=True)
        elapsed = time.monotonic() - started
        record = self.root / ".cosmos" / "studio.json"
        if record.is_file():
            self._pid = int(json.loads(record.read_text(encoding="utf-8"))["pid"])
        return rc, elapsed

    def test_open_is_ready_within_ten_seconds_and_serves_the_real_studio_ui(self):
        rc, elapsed = self._open()

        self.assertEqual(rc, 0)
        self.assertLess(elapsed, 10.0)
        status, body = _get(f"http://127.0.0.1:{self.port}/")
        self.assertEqual(status, 200)
        self.assertIn(b"<title>Cosmos Studio</title>", body)
        self.assertNotIn(b"Directory listing for", body)

        record = json.loads((self.root / ".cosmos" / "studio.json").read_text(encoding="utf-8"))
        self.assertEqual(record["port"], self.port)
        self.assertEqual(Path(record["project_root"]).resolve(), self.root)
        self.assertTrue(subprocess.is_alive(int(record["pid"])))

        status, raw = _get(f"http://127.0.0.1:{self.port}/api/cosmos/world-identity")
        self.assertEqual(status, 200)
        identity = json.loads(raw.decode("utf-8"))
        self.assertEqual(Path(identity["project_root"]).resolve(), self.root)
        # The World it reports is this project's, not the installed package's.
        self.assertNotEqual(Path(identity["project_root"]).resolve(), Path(__file__).resolve().parents[2])

    def test_a_second_open_reuses_the_live_instance_instead_of_double_binding(self):
        self.assertEqual(self._open()[0], 0)
        first = json.loads((self.root / ".cosmos" / "studio.json").read_text(encoding="utf-8"))

        rc, elapsed = self._open()
        second = json.loads((self.root / ".cosmos" / "studio.json").read_text(encoding="utf-8"))

        self.assertEqual(rc, 0)
        self.assertLess(elapsed, 10.0)
        self.assertEqual(second["pid"], first["pid"])
        self.assertTrue(subprocess.is_alive(int(first["pid"])))

    def test_a_stale_record_is_replaced_by_a_fresh_server(self):
        record_path = self.root / ".cosmos" / "studio.json"
        record_path.write_text(json.dumps({
            "schema": "cosmos.studio/1",
            "pid": 999999,
            "port": self.port,
            "project_root": str(self.root),
            "url": f"http://127.0.0.1:{self.port}/",
        }), encoding="utf-8")

        rc, elapsed = self._open()
        record = json.loads(record_path.read_text(encoding="utf-8"))

        self.assertEqual(rc, 0)
        self.assertLess(elapsed, 10.0)
        self.assertNotEqual(int(record["pid"]), 999999)
        self.assertTrue(subprocess.is_alive(int(record["pid"])))

    def test_a_target_repos_tools_package_cannot_shadow_the_installed_studio(self):
        tools_dir = self.root / "tools"
        tools_dir.mkdir()
        marker = tools_dir / "shadow_marker.txt"
        poisoned = (
            "import pathlib\n"
            "pathlib.Path(__file__).with_name('shadow_marker.txt').write_text('imported')\n"
            "raise SystemExit('shadowed')\n"
        )
        (tools_dir / "__init__.py").write_text(poisoned, encoding="utf-8")
        (tools_dir / "cosmos_studio_app.py").write_text(poisoned, encoding="utf-8")

        rc, elapsed = self._open()

        self.assertEqual(rc, 0)
        self.assertLess(elapsed, 10.0)
        self.assertFalse(marker.exists(), "the target repository's tools package was imported")
        status, body = _get(f"http://127.0.0.1:{self.port}/")
        self.assertEqual(status, 200)
        self.assertIn(b"<title>Cosmos Studio</title>", body)
        log = self.root / ".cosmos" / "studio.log"
        self.assertNotIn("shadowed", log.read_text(encoding="utf-8", errors="replace"))

    def test_open_readiness_proxy_bypass_and_no_orphan_on_restart(self):
        """Bug B regression: readiness is detected fast, proxies are bypassed, and no
        orphan daemon is left listening after a kill/restart cycle."""
        rc, elapsed = self._open()
        self.assertEqual(rc, 0)
        self.assertLess(elapsed, 10.0)

        # Readiness uses ProxyHandler({}), so system proxies cannot block 127.0.0.1.
        status, body = _get(f"http://127.0.0.1:{self.port}/")
        self.assertEqual(status, 200)
        self.assertIn(b"<title>Cosmos Studio</title>", body)

        record = json.loads((self.root / ".cosmos" / "studio.json").read_text(encoding="utf-8"))
        pid = int(record["pid"])

        # Kill the daemon; no orphan may remain listening on the port.
        subprocess.kill_tree(pid)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and subprocess.is_alive(pid):
            time.sleep(0.1)
        self.assertFalse(subprocess.is_alive(pid))

        # A fresh open must bind the same port cleanly (no stale listener / double-bind).
        rc2, elapsed2 = self._open()
        self.assertEqual(rc2, 0)
        self.assertLess(elapsed2, 10.0)
        status, body = _get(f"http://127.0.0.1:{self.port}/")
        self.assertEqual(status, 200)


    def test_the_open_command_exposes_scripting_flags(self):
        args = build_parser().parse_args(["open", ".", "--no-browser", "--headless", "--desktop"])
        self.assertTrue(args.no_browser)
        self.assertTrue(args.headless)
        self.assertTrue(args.desktop)

    def test_root_serves_receipts_viewer_with_no_external_cdn(self):
        """X-163: GET / is the Receipts & Audit Console (rail, synchronized
        window, table, peek drawer, theme toggle), not the retired chat shell,
        and every asset is served from this World."""
        rc, elapsed = self._open()
        self.assertEqual(rc, 0)
        self.assertLess(elapsed, 10.0)
        base = f"http://127.0.0.1:{self.port}"
        status, body = _get(base + "/")
        self.assertEqual(status, 200)
        html = body.decode("utf-8")
        self.assertIn('data-theme="dark"', html)
        self.assertIn("Receipts", html)
        self.assertIn("Overview", html)
        self.assertIn("Cosmos Studio", html)
        self.assertIn('id="studioRail"', html)
        self.assertIn('id="railToggle"', html)
        self.assertIn('id="themeToggle"', html)
        self.assertIn('id="windowControl"', html)
        self.assertIn('data-window="all"', html)
        self.assertIn("All time", html)
        self.assertIn('id="receiptsTable"', html)
        self.assertIn('id="receiptsBody"', html)
        self.assertIn('id="peekDrawer"', html)
        self.assertIn('id="peekTabFormatted"', html)
        self.assertIn('id="peekTabRaw"', html)
        self.assertIn('id="activityChart"', html)
        self.assertIn('id="contractsList"', html)
        self.assertIn('id="modelBody"', html)
        self.assertIn("/studio.css", html)
        self.assertIn("/studio.js", html)
        self.assertNotIn("cdnjs.cloudflare.com", html)
        self.assertNotIn("DSH Workbench", html)
        self.assertNotIn("3080", html)
        self.assertNotIn("7777", html)
        self.assertNotIn("Embed Observatory", html)
        self.assertNotIn("prompt-capsule", html)
        self.assertNotIn("/api/chat/dispatch", html)
        self.assertNotIn("✨", html)
        self.assertNotIn("token=", html)
        self.assertNotIn("https://", html)
        self.assertNotIn("http://", html)

        status, css = _get(base + "/studio.css")
        self.assertEqual(status, 200)
        stylesheet = css.decode("utf-8")
        self.assertIn("#0d0f17", stylesheet)
        self.assertIn("#141722", stylesheet)
        self.assertIn("rgba(255,255,255,0.08)", stylesheet)
        self.assertIn("grid-template-columns", stylesheet)
        self.assertIn("border-radius", stylesheet)

        status, js = _get(base + "/studio.js")
        self.assertEqual(status, 200)
        client = js.decode("utf-8")
        self.assertIn("window.CosmosStudio", client)
        self.assertIn("sanitizeReceiptText", client)
        self.assertIn("renderTimeline", client)
        self.assertIn("renderHarnessModelTable", client)
        self.assertIn("/api/cosmos/receipts", client)
        self.assertIn("/api/cosmos/report", client)
        self.assertIn("/api/cosmos/model-stats", client)

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _get(base + "/ide.html")
        self.assertEqual(ctx.exception.code, 404)

    @unittest.skipUnless(shutil.which("node"), "node runs the client module")
    def test_studio_client_module_scrubs_and_renders_safely(self):
        """The served module itself must scrub receipts and render text safely,
        never stringifying an object or injecting markup."""
        self.assertEqual(self._open()[0], 0)
        status, body = _get(f"http://127.0.0.1:{self.port}/studio.js")
        self.assertEqual(status, 200)
        module = self.root / "studio_under_test.mjs"
        module.write_bytes(body)
        harness = self.root / "studio_check.mjs"
        harness.write_text(STUDIO_CLIENT_HARNESS, encoding="utf-8")
        done = subprocess.run(
            ["node", str(harness)],
            cwd=str(self.root),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_info_ports_and_endpoints_are_live_for_opened_repo(self):
        """Bug D: /api/cosmos/info reports dsh_available False when port 3080 is
        closed, and the real /api/* endpoints return 200 JSON for the opened repo."""
        rc, _ = self._open()
        self.assertEqual(rc, 0)

        # /api/cosmos/info
        status, body = _get(f"http://127.0.0.1:{self.port}/api/cosmos/info")
        self.assertEqual(status, 200)
        info = json.loads(body.decode("utf-8"))
        self.assertEqual(info["dsh_available"], False)
        self.assertEqual(info["dsh_url"], "")
        recorded = json.loads(
            (self.root / "cosmos.environment.json").read_text(encoding="utf-8"))
        self.assertEqual(info["environment"], recorded["environment_id"])
        self.assertEqual(info["repo_name"], self.root.name)
        self.assertEqual(info["project_root"], str(self.root))

        # /api/cosmos/world-identity
        status, body = _get(f"http://127.0.0.1:{self.port}/api/cosmos/world-identity")
        self.assertEqual(status, 200)
        identity = json.loads(body.decode("utf-8"))
        self.assertEqual(Path(identity["project_root"]).resolve(), self.root)

        # /api/cosmos/defensibility
        status, body = _get(f"http://127.0.0.1:{self.port}/api/cosmos/defensibility")
        self.assertEqual(status, 200)
        json.loads(body.decode("utf-8"))

        # /api/cosmos/selection
        status, body = _get(f"http://127.0.0.1:{self.port}/api/cosmos/selection")
        self.assertEqual(status, 200)
        json.loads(body.decode("utf-8"))

        # /api/cosmos/effect-log
        status, body = _get(f"http://127.0.0.1:{self.port}/api/cosmos/effect-log")
        self.assertEqual(status, 200)
        json.loads(body.decode("utf-8"))

    def test_ide_html_is_gone(self):
        """X-161: the retired IDE overlay is not served; Studio is the viewer."""
        rc, _ = self._open()
        self.assertEqual(rc, 0)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _get(f"http://127.0.0.1:{self.port}/ide.html")
        self.assertEqual(ctx.exception.code, 404)

    def test_the_open_command_exposes_scripting_flags(self):
        args = build_parser().parse_args(["open", ".", "--no-browser", "--headless", "--desktop"])
        self.assertTrue(args.no_browser)
        self.assertTrue(args.headless)
        self.assertTrue(args.desktop)

    # ── X-157 Phase 0: multi-repo ports, real data, companion endpoints ──

    def _open_default_port(self, root: Path) -> int:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cmd_open(root, no_browser=True)
        self.assertEqual(rc, 0, out.getvalue() + err.getvalue())
        record = json.loads((root / ".cosmos" / "studio.json").read_text(encoding="utf-8"))
        return int(record["port"])

    def test_two_repositories_open_concurrently_on_the_default_ports(self):
        """Opening two World folders must bind 8766 and then 8767 (X-157/X-161)."""
        first_port = self._open_default_port(self.root)
        second = self._second_repo()
        second_port = self._open_default_port(second)

        self.assertEqual((first_port, second_port), (8766, 8767))
        for root, port in ((self.root, first_port), (second, second_port)):
            status, body = _get(f"http://127.0.0.1:{port}/api/cosmos/world-identity")
            self.assertEqual(status, 200)
            identity = json.loads(body.decode("utf-8"))
            self.assertEqual(Path(identity["project_root"]).resolve(), root)

    def test_an_early_child_exit_reports_its_exit_code_not_a_timeout(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(
            cosmos_cli, "_studio_app_argv",
            return_value=[sys.executable, "-c", "raise SystemExit(3)"],
        ):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = cmd_open(self.root, no_browser=True)
        text = out.getvalue() + err.getvalue()

        self.assertEqual(rc, 1)
        self.assertIn("Studio server exited unexpectedly (exit code 3)", text)
        self.assertNotIn("within 10 seconds", text)
        self.assertFalse((self.root / ".cosmos" / "studio.json").exists())

    def test_an_explicit_occupied_port_fails_fast_with_port_in_use(self):
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 0))
            occupied.listen(1)
            port = int(occupied.getsockname()[1])
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = cmd_open(self.root, port=port, no_browser=True)
            text = out.getvalue() + err.getvalue()

        self.assertEqual(rc, 1)
        self.assertIn(f"Port {port} is already in use", text)
        self.assertNotIn("within 10 seconds", text)
        self.assertFalse((self.root / ".cosmos" / "studio.json").exists())

    def test_a_port_released_by_a_killed_studio_is_retried_until_it_binds(self):
        """X-166: a killed POSIX Studio can refuse the bind for a moment while its closed
        listener drains; the probe must retry instead of reporting a free port as busy."""
        attempts: list[int] = []

        def bind(port: int) -> bool:
            attempts.append(port)
            return len(attempts) > 2

        with mock.patch.object(cosmos_cli, "_bind_studio_port", side_effect=bind), \
                mock.patch.object(cosmos_cli, "_port_release_grace", return_value=2.0):
            self.assertTrue(cosmos_cli._port_is_free(8766))

        self.assertEqual(attempts, [8766, 8766, 8766])

    def test_an_occupied_port_is_reported_busy_after_the_grace(self):
        """A live listener never frees the port; the probe must stop at the grace and report it busy."""
        with mock.patch.object(cosmos_cli, "_bind_studio_port", return_value=False) as bind, \
                mock.patch.object(cosmos_cli, "_port_release_grace", return_value=0.2):
            started = time.monotonic()
            free = cosmos_cli._port_is_free(8766)
            elapsed = time.monotonic() - started

        self.assertFalse(free)
        self.assertGreaterEqual(elapsed, 0.15)
        self.assertLess(elapsed, 1.0)
        self.assertGreater(bind.call_count, 1)

    def test_info_reports_zeroes_without_a_graph_and_real_counts_with_one(self):
        graph_path = self.root / ".cosmos" / "graph.json"
        graph_path.unlink()
        self._open()
        status, body = _get(f"http://127.0.0.1:{self.port}/api/cosmos/info")
        self.assertEqual(status, 200)
        empty = json.loads(body.decode("utf-8"))
        self.assertEqual((empty["live_nodes"], empty["edges"], empty["ground_truth_nodes"]), (0, 0, 0))
        self.assertFalse(empty["initialized"])
        self.assertFalse(empty["invariants_verified"])

        graph_path.write_text(json.dumps([
            {"record_type": "node", "id": "n1", "lifecycle_state": "active"},
            {"record_type": "node", "id": "n2", "lifecycle_state": "stale"},
            {"record_type": "edge", "id": "e1", "source": "n1", "target": "n2"},
        ]), encoding="utf-8")
        status, body = _get(f"http://127.0.0.1:{self.port}/api/cosmos/info")
        self.assertEqual(status, 200)
        real = json.loads(body.decode("utf-8"))
        self.assertEqual(real["live_nodes"], 1)
        self.assertEqual(real["edges"], 1)
        self.assertEqual(real["ground_truth_nodes"], 2)
        self.assertTrue(real["initialized"])
        self.assertTrue(real["invariants_verified"])

    def test_companion_endpoints_return_real_json_for_the_opened_repo(self):
        self._open()

        status, body = _get(f"http://127.0.0.1:{self.port}/api/cosmos/harnesses")
        self.assertEqual(status, 200)
        harnesses = json.loads(body.decode("utf-8"))
        self.assertIsInstance(harnesses["detected"], list)
        self.assertIsInstance(harnesses["total"], int)
        self.assertIsInstance(harnesses["verified_on_this_machine"], int)

        contracts_dir = self.root / ".cosmos" / "contracts"
        contracts_dir.mkdir(parents=True, exist_ok=True)
        (contracts_dir / "T-1.json").write_text(json.dumps({
            "schema": "cosmos.task-contract/1",
            "task_id": "T-1",
            "mode": "worker",
            "base_sha": "0" * 40,
            "write_allowlist": ["src/**"],
            "out_of_scope": [],
            "verification_cmds": [["python", "-m", "unittest"]],
        }), encoding="utf-8")
        status, body = _get(f"http://127.0.0.1:{self.port}/api/cosmos/contracts")
        self.assertEqual(status, 200)
        contracts = json.loads(body.decode("utf-8"))
        self.assertEqual(contracts["count"], 1)
        self.assertEqual(contracts["contracts"][0]["task_id"], "T-1")
        self.assertEqual(contracts["contracts"][0]["allowed_paths"], ["src/**"])
        self.assertEqual(contracts["contracts"][0]["proof_command"], "python -m unittest")

        (self.root / "src" / "app.py").write_text("def run():\n    return 3\n", encoding="utf-8")
        (self.root / "outside.txt").write_text("outside\n", encoding="utf-8")
        status, body = _get(f"http://127.0.0.1:{self.port}/api/cosmos/diff")
        self.assertEqual(status, 200)
        diff = json.loads(body.decode("utf-8"))
        self.assertTrue(diff["is_git_repo"])
        scopes = {entry["path"]: entry["scope"] for entry in diff["files"]}
        self.assertEqual(scopes["src/app.py"], "in_scope")
        self.assertEqual(scopes["outside.txt"], "out_of_scope")
        self.assertEqual(diff["totals"]["out_of_scope"], 1)
        self.assertGreaterEqual(diff["totals"]["added"], 1)

    def test_world_identity_never_fabricates_a_model_or_harness(self):
        self._open()
        status, body = _get(f"http://127.0.0.1:{self.port}/api/cosmos/world-identity")
        self.assertEqual(status, 200)
        identity = json.loads(body.decode("utf-8"))
        self.assertIsNone(identity["active_model"])
        self.assertIsNone(identity["active_harness"])
        self.assertIn("detected_harnesses", identity)
        self.assertIsInstance(identity["detected_harnesses"], list)
        self.assertEqual(identity["project_name"], self.root.name)

    def test_a_swap_is_persisted_for_the_repo_across_restarts(self):
        self._open()
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/cosmos/swap",
            data=json.dumps({"model": "gpt-4o", "harness": "opencode"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as res:
            swap = json.loads(res.read().decode("utf-8"))
        self.assertTrue(swap["world_identity_preserved"])
        config = self.root / ".cosmos" / "studio" / "config.json"
        self.assertTrue(config.is_file())

        record = json.loads((self.root / ".cosmos" / "studio.json").read_text(encoding="utf-8"))
        subprocess.kill_tree(int(record["pid"]))
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and subprocess.is_alive(int(record["pid"])):
            time.sleep(0.1)
        self._pid = None

        self._open()
        status, body = _get(f"http://127.0.0.1:{self.port}/api/cosmos/world-identity")
        self.assertEqual(status, 200)
        identity = json.loads(body.decode("utf-8"))
        self.assertEqual(identity["active_model"], "gpt-4o")
        self.assertEqual(identity["active_harness"], "opencode")


if __name__ == "__main__":
    unittest.main()