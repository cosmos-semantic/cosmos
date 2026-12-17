"""PV-D1: failed-hypothesis memory tests (AC-036 extension 4).

The gate: a cold/replacement actor — with no prior-session memory —
receives the rejected approach, its failure reason, and its evidence
BEFORE work begins. Plus chain integrity, task filtering, read-only
loaders, and honest empty-state briefing.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_effect_log
from tools.cosmos_hypothesis import (
    cold_start_briefing,
    load_rejected_approaches,
    record_rejected_approach,
)


class TestFailedHypothesisMemory(unittest.TestCase):
    def setUp(self) -> None:
        fd, self._log_path = tempfile.mkstemp(
            prefix="hypothesis-fixture-", suffix=".jsonl")
        os.close(fd)
        os.environ["COSMOS_STUDIO_EFFECT_LOG"] = self._log_path
        cosmos_effect_log._EFFECT_LOG_CHAIN_STATE["loaded"] = False

    def tearDown(self) -> None:
        cosmos_effect_log._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
        if os.path.exists(self._log_path):
            os.remove(self._log_path)

    def _record_first_rejection(self) -> dict:
        return record_rejected_approach(
            hypothesis="Use OAuth implicit flow for the CLI",
            failure_reason="Provider does not expose implicit-flow redirect "
                           "URIs for native clients",
            task_ref="cosmos:task:auth",
            actor="harness:claude-code",
            evidence_refs=["test run #238", "official docs §auth-native"],
        )

    def test_cold_actor_receives_rejection_without_session_memory(self) -> None:
        """The I-10 gate: the replacement actor starts from the record."""
        self._record_first_rejection()
        # The recording process dies: chain cache dropped, disk is authority.
        cosmos_effect_log._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        briefing = cold_start_briefing(self._log_path, task_ref="cosmos:task:auth")
        self.assertIn("Rejected approaches on record (1)", briefing)
        self.assertIn("Use OAuth implicit flow for the CLI", briefing)
        self.assertIn("Fails because: Provider does not expose implicit-flow",
                      briefing)
        self.assertIn("Evidence: test run #238; official docs §auth-native",
                      briefing)
        self.assertIn("do not re-run without new evidence", briefing)

    def test_records_are_chained_and_tamper_evident(self) -> None:
        self._record_first_rejection()
        record_rejected_approach(
            hypothesis="Store tokens in localStorage",
            failure_reason="Violates the session security policy (XSS exposure)",
            task_ref="cosmos:task:auth",
        )
        verdict = cosmos_effect_log.verify_effect_log()
        self.assertTrue(verdict["valid"], verdict)
        self.assertEqual(verdict["entries"], 2)
        approaches = load_rejected_approaches(self._log_path)
        self.assertEqual(len(approaches), 2)
        self.assertEqual(approaches[0]["recorded_by"], "harness:claude-code")

    def test_task_filtering_scopes_the_briefing(self) -> None:
        self._record_first_rejection()
        record_rejected_approach(
            hypothesis="Rebuild the graph on every keystroke",
            failure_reason="Writes one node per keystroke; debounce required",
            task_ref="cosmos:task:watcher",
        )
        auth_briefing = cold_start_briefing(self._log_path,
                                            task_ref="cosmos:task:auth")
        self.assertIn("OAuth implicit flow", auth_briefing)
        self.assertNotIn("keystroke", auth_briefing)
        watcher_briefing = cold_start_briefing(self._log_path,
                                               task_ref="cosmos:task:watcher")
        self.assertIn("keystroke", watcher_briefing)
        self.assertNotIn("OAuth", watcher_briefing)

    def test_loaders_are_read_only(self) -> None:
        self._record_first_rejection()
        before = Path(self._log_path).read_bytes()
        cold_start_briefing(self._log_path)
        load_rejected_approaches(self._log_path)
        self.assertEqual(Path(self._log_path).read_bytes(), before)

    def test_explicit_log_path_wins_over_the_environment(self) -> None:
        explicit = Path(self._log_path).with_name("explicit-hypothesis.jsonl")
        record_rejected_approach(
            hypothesis="Keep the ledger in the invoking World",
            failure_reason="The package checkout is not the acting World",
            task_ref="cosmos:task:ledger",
            log_path=explicit,
        )
        self.assertTrue(explicit.is_file())
        self.assertEqual(len(load_rejected_approaches(explicit)), 1)
        self.assertEqual(load_rejected_approaches(self._log_path), [])
        os.remove(explicit)

    def test_empty_scope_yields_honest_briefing(self) -> None:
        briefing = cold_start_briefing(self._log_path)
        self.assertEqual(briefing,
                         "No rejected approaches on record for this scope.")


if __name__ == "__main__":
    unittest.main()
