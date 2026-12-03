"""F-012: statement-based conflict flag, stale / contradiction / duplicate findings, and retraction."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from tools import cosmos_proc as subprocess

from tools import cosmos_memory, cosmos_memory_check


class MemoryMaintenanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-memcheck-")
        self.root = Path(self._tmp.name)
        for args in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"]):
            subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True, timeout=60)
        (self.root / "src" / "auth").mkdir(parents=True)
        (self.root / "src" / "auth" / "session.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "add", "-A"], check=True, capture_output=True, timeout=60)
        subprocess.run(["git", "-C", str(self.root), "commit", "-qm", "init"], check=True, capture_output=True, timeout=60)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_unrelated_decisions_about_the_same_files_are_not_flagged(self) -> None:
        cosmos_memory.remember(self.root, "Session tokens expire after 30 minutes of inactivity.", about=["src/auth"])
        second = cosmos_memory.remember(self.root, "Run the linter before every commit.", about=["src/auth"])
        self.assertEqual(second["status"], "stored")
        self.assertEqual(second["conflicts"], [])  # the old test flagged this: same folder, nothing in common

    def test_decisions_about_the_same_thing_are_flagged_even_for_different_files(self) -> None:
        first = cosmos_memory.remember(self.root, "Session tokens expire after 30 minutes of inactivity.", about=["src/auth"])
        second = cosmos_memory.remember(self.root, "Login sessions use a sliding expiry instead.", about=["src/login"])
        self.assertEqual([c["ref"] for c in second["conflicts"]], [first["ref"]])
        self.assertIn("possible conflict", second["warning"])

    def test_supersedes_clears_the_flag_and_other_kinds_are_not_compared(self) -> None:
        first = cosmos_memory.remember(self.root, "Session tokens expire after 30 minutes of inactivity.")
        replaced = cosmos_memory.remember(self.root, "Session tokens expire after 15 minutes of inactivity.",
                                          supersedes=first["ref"])
        self.assertEqual(replaced["conflicts"], [])
        fact = cosmos_memory.remember(self.root, "Session tokens are stored in Redis.", kind="fact")
        self.assertEqual(fact["conflicts"], [])

    def test_check_finds_stale_contradiction_and_duplicate_and_retract_clears_them(self) -> None:
        gone = cosmos_memory.remember(self.root, "The billing module rounds up.", about=["src/billing"])
        cosmos_memory.remember(self.root, "Session tokens expire after 30 minutes of inactivity.", about=["src/auth"])
        bad = cosmos_memory.remember(self.root, "Login sessions use a sliding expiry instead.", about=["src/auth"])
        report = cosmos_memory_check.check(self.root)
        types = sorted(f["type"] for f in report["findings"])
        self.assertEqual(types, ["contradiction", "stale"])
        self.assertEqual([f for f in report["findings"] if f["type"] == "stale"][0]["refs"], [gone["ref"]])
        text = cosmos_memory_check.render_text(report)
        self.assertIn("to fix:", text)

        before = cosmos_memory.memory_path(self.root).read_bytes()
        cosmos_memory_check.check(self.root)
        self.assertEqual(cosmos_memory.memory_path(self.root).read_bytes(), before)  # check never writes

        self.assertEqual(cosmos_memory.retract(self.root, gone["ref"], reason="billing was removed")["status"], "retracted")
        self.assertEqual(cosmos_memory.retract(self.root, bad["ref"], reason="not the decision")["status"], "retracted")
        self.assertEqual(cosmos_memory_check.check(self.root)["findings"], [])
        states = {i["id"]: i["state"] for i in cosmos_memory.effective(cosmos_memory.load(self.root)[0]).values()}
        self.assertEqual(states[gone["ref"]], "retracted")

    def test_duplicate_in_different_words_is_reported_as_duplicate(self) -> None:
        cosmos_memory.remember(self.root, "Use pytest for the tests.", kind="rule")
        cosmos_memory.remember(self.root, "Tests use pytest.", kind="rule")
        self.assertEqual([f["type"] for f in cosmos_memory_check.check(self.root)["findings"]], ["duplicate"])

    def test_the_m4_demo_conflict_pair_is_still_flagged(self) -> None:
        """scripts/demo/m4_remember.ps1 (e) is a required check: this exact pair must still be flagged."""
        a = cosmos_memory.remember(self.root, "Session tokens expire after 30 minutes of inactivity.", about=["src/auth"])
        b = cosmos_memory.remember(self.root, "Login sessions use a sliding expiry instead.", about=["src/auth/session.py"])
        self.assertEqual([c["statement"] for c in b["conflicts"]], [a["statement"]])


if __name__ == "__main__":
    unittest.main()
