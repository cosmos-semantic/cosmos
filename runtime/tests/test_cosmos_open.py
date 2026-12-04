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


if __name__ == "__main__":
    unittest.main()
