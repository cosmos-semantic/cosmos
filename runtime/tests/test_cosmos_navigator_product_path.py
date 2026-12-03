"""Product-path smoke test for the World navigator (rule R-0).

2026-09-17 regression: after W1a.03 the navigator (`.cosmos/cosmos-world.ps1 current`, which runs
`python tools/cosmos_developer_world.py <root> current` as a *script*) crashed with
`ModuleNotFoundError: No module named 'tools'`. Unit tests passed because they imported the
module as a package. This test executes the file exactly as the product does: a subprocess,
a different working directory, and no PYTHONPATH.
"""

from __future__ import annotations

import json
import os
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "tools" / "cosmos_developer_world.py"


class NavigatorProductPathTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-navigator-")
        self.project = Path(self._tmp.name) / "sample"
        (self.project / "docs").mkdir(parents=True)
        subprocess.run(["git", "-C", str(self.project), "init", "-q"], check=True)
        (self.project / "README.md").write_text("# Sample\n", encoding="utf-8")
        (self.project / "docs" / "STATUS.md").write_text("# Status\n\n**Next:** Ship the navigator fix.\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.project), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.project), "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "-m", "init"], check=True)
        from tools.cosmos15_operator import bootstrap_developer_project

        bootstrap_developer_project(self.project, name="Sample")

    def tearDown(self):
        self._tmp.cleanup()

    def test_script_invocation_from_foreign_cwd_without_pythonpath(self):
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        completed = subprocess.run(
            [sys.executable, str(SCRIPT), str(self.project), "current"],
            cwd=tempfile.gettempdir(), env=env, capture_output=True, text=True, timeout=300,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["current_task"]["objective"], "Ship the navigator fix.")
        self.assertTrue((self.project / ".cosmos" / "CURRENT.md").is_file())


if __name__ == "__main__":
    unittest.main()
