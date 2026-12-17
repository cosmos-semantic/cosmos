"""The self-check shows a failing check's own output, never only a count (X-018: the evidence shows the failing line). Positive
controls: a failure names the check and shows its last output; a run with no failure shows no evidence; a long output keeps its
end, where the failing line is."""
from __future__ import annotations

import unittest

from tools import cosmos_gate_selfcheck as selfcheck


class FailureEvidenceTests(unittest.TestCase):
    def test_a_failing_check_shows_its_name_and_its_last_output(self):
        text = selfcheck.failure_evidence([{"name": "demo:x", "status": "fail", "tail": "ok\nFAIL: the bound was exceeded"}])
        self.assertIn("demo:x (fail)", text)
        self.assertIn("FAIL: the bound was exceeded", text)

    def test_no_failure_shows_no_evidence(self):
        self.assertEqual(selfcheck.failure_evidence([]), "")

    def test_a_long_output_keeps_its_end(self):
        long = "x" * 5000 + "\nLAST LINE: the failing assertion"
        text = selfcheck.failure_evidence([{"name": "demo:y", "status": "timeout", "tail": long}])
        self.assertIn("LAST LINE: the failing assertion", text)


if __name__ == "__main__":
    unittest.main()
