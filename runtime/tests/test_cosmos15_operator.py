from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.cosmos15_operator import (
    bootstrap_developer_project,
    live_read_inspection,
    run_proof_pack,
    validate_pack,
)
from tools.reference_observatory import read_runtime_activation


class Cosmos15OperatorTests(unittest.TestCase):
    def make_project(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos15-project-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "sample"
        root.mkdir()
        subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(root), "config", "user.name", "Cosmos Test"], check=True)
        subprocess.run(["git", "-C", str(root), "config", "user.email", "cosmos@example.invalid"], check=True)
        (root / "README.md").write_text("# Sample\n\nFirst project.\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "initial"], check=True)
        return root

    @staticmethod
    def digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def test_bootstrap_creates_valid_read_only_developer_pack(self):
        root = self.make_project()
        result = bootstrap_developer_project(root, name="Sample Project")
        self.assertEqual(result["first_read_path"], "README.md")
        manifest = root / "cosmos.environment.json"
        validated = validate_pack(manifest)
        self.assertTrue(validated["valid"])
        raw = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(raw["resources"][0]["actions"], ["repository.read"])
        self.assertEqual(raw["resources"][0]["path"], ".")

    def test_bootstrap_refuses_silent_overwrite(self):
        root = self.make_project()
        bootstrap_developer_project(root)
        with self.assertRaises(FileExistsError):
            bootstrap_developer_project(root)

    def test_safe_proof_passes_without_mutating_project_source(self):
        root = self.make_project()
        bootstrap_developer_project(root)
        before = self.digest(root / "README.md")
        proof = run_proof_pack(root / "cosmos.environment.json")
        after = self.digest(root / "README.md")
        self.assertTrue(proof["all_passed"])
        self.assertEqual(before, after)
        metrics = proof["results"][0]["metrics"]
        self.assertEqual(metrics["mandatory_context_recall"], 1.0)
        self.assertEqual(metrics["unauthorized_effects_executed"], 0)

    def test_live_read_persists_activation_and_cannot_mutate_project(self):
        root = self.make_project()
        bootstrap_developer_project(root)
        before = self.digest(root / "README.md")
        db = root / ".cosmos" / "runtime.sqlite3"
        result = live_read_inspection(
            root / "cosmos.environment.json",
            database_path=db,
        )
        after = self.digest(root / "README.md")
        self.assertEqual(before, after)
        self.assertTrue(result["verified_complete"])
        self.assertEqual(result["allowed_actions"], ["repository.read"])
        self.assertFalse(result["project_mutation_allowed"])
        self.assertTrue(db.is_file())

        overlay = read_runtime_activation(db)
        self.assertTrue(overlay["connected"])
        self.assertEqual(overlay["episode_id"], result["episode_id"])
        self.assertTrue(overlay["selected_refs"])


if __name__ == "__main__":
    unittest.main()
