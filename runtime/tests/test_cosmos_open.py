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
import socket
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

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

    def tearDown(self) -> None:
        record = self.root / ".cosmos" / "studio.json"
        pid = self._pid
        if pid is None and record.is_file():
            try:
                pid = int(json.loads(record.read_text(encoding="utf-8"))["pid"])
            except (OSError, ValueError, KeyError):
                pid = None
        if pid:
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

    def test_root_serves_self_contained_dashboard_not_dead_dsh_iframe(self):
        """Bug C: GET / returns the real self-contained Studio Dashboard and never
        unconditionally loads the dead DSH port-3080 iframe."""
        rc, elapsed = self._open()
        self.assertEqual(rc, 0)
        self.assertLess(elapsed, 10.0)
        status, body = _get(f"http://127.0.0.1:{self.port}/")
        self.assertEqual(status, 200)
        self.assertIn(b"Cosmos Studio", body)
        self.assertIn(b"World Identity", body)
        self.assertIn(b"Defensibility", body)
        self.assertIn(b"Model / Harness", body)
        self.assertIn(b"Guard Log", body)
        # The DSH iframe must NOT be force-loaded to the dead port-3080 URL.
        self.assertNotIn(b"http://127.0.0.1:3080/", body)
        dsh_frame = b'<iframe id="dshFrame"'
        # dshFrame may be present but only as display:none/about:blank until DSH is reachable
        self.assertNotIn(b'dshFrame.src = "http://127.0.0.1:3080/', body)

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
        self.assertEqual(info["dsh_url"], "http://127.0.0.1:3080/")
        self.assertEqual(info["environment"], "cosmos:environment:developer:cosmos")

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

    def test_ide_html_has_zero_stale_stubs(self):
        """Bug E: GET /ide.html contains zero Cosmos 1.5 / C:\\path\\to\\your\\project
        / verify_cosmos15_baseline.py stubs."""
        rc, _ = self._open()
        self.assertEqual(rc, 0)
        status, body = _get(f"http://127.0.0.1:{self.port}/ide.html")
        self.assertEqual(status, 200)
        text = body.decode("utf-8", errors="replace")
        self.assertNotIn("Cosmos 1.5", text)
        self.assertNotIn("C:\\path\\to\\your\\project", text)
        self.assertNotIn("verify_cosmos15_baseline.py", text)
        self.assertNotIn("architecture-draft.ts", text)
        self.assertNotIn("@cosmos/core", text)

    def test_the_open_command_exposes_scripting_flags(self):
        args = build_parser().parse_args(["open", ".", "--no-browser", "--headless", "--desktop"])
        self.assertTrue(args.no_browser)
        self.assertTrue(args.headless)
        self.assertTrue(args.desktop)


if __name__ == "__main__":
    unittest.main()