"""T2.2: Studio broker integration tests (owner executive decision).

The Studio's material effects cross the authorization boundary with:
  - content-digest binding: the exact execution content is hashed at claim
    time and verified against the approval (changed content denied);
  - durable claim/idempotency: the claim is recorded in the hash-chained
    effect log BEFORE execution (restart cannot re-execute);
  - restart recovery: effects left in 'running' after a process restart
    are marked 'unknown_outcome' — never silently re-executed.
"""

from __future__ import annotations

import os
import tempfile
import unittest

from tools import cosmos_studio_app


class TestStudioBrokerIntegration(unittest.TestCase):
    def setUp(self) -> None:
        fd, self._log_path = tempfile.mkstemp(
            prefix="broker-integration-", suffix=".jsonl")
        os.close(fd)
        os.environ["COSMOS_STUDIO_EFFECT_LOG"] = self._log_path
        cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        # Isolation (LC1.24, DEC-2026-0927-01): _APPROVAL_QUEUE is
        # process-global, and the check runner partitions at *test-method*
        # granularity (sha256(test_id) mod N) across shard processes — so a
        # claim test (leaves execution_status "running") can share a shard
        # process with test_restart_recovery_marks_interrupted_effects while
        # the recovery tests that would clean those entries land in a
        # DIFFERENT shard. A quiet serial run is green only because
        # alphabetical order guarantees the cleaners run first. Reset the
        # queue (production's own test helper) so every test starts from
        # exactly the effects it creates: recovered == 1 keeps its exact
        # count semantics under any execution order.
        cosmos_studio_app._reset_approval_state()

    def tearDown(self) -> None:
        # Symmetric isolation: never leak this test's queue entries into
        # whichever tests share this shard process next.
        cosmos_studio_app._reset_approval_state()
        os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
        if os.path.exists(self._log_path):
            os.remove(self._log_path)

    def _submit_and_approve(self, description: str, scope: dict) -> str:
        entry = cosmos_studio_app.submit_effect(description, scope)
        cosmos_studio_app.approve_effect(entry["effect_id"])
        return entry["effect_id"]

    def test_content_digest_binding_approved_content_executes(self) -> None:
        """The exact approved content executes successfully."""
        scope = {"action": "terminal.exec", "command": "echo hello"}
        effect_id = self._submit_and_approve("Run echo", scope)
        error, entry = cosmos_studio_app._claim_approved_effect(
            {"command": "echo hello", "effect_id": effect_id},
            "terminal.exec", {"command": "echo hello"})
        self.assertIsNone(error)
        self.assertIn("content_digest", entry)

    def test_changed_command_after_approval_denied(self) -> None:
        """A command changed after approval is denied (digest mismatch)."""
        scope = {"action": "terminal.exec", "command": "echo original"}
        effect_id = self._submit_and_approve("Run original", scope)
        error, _ = cosmos_studio_app._claim_approved_effect(
            {"command": "echo EVIL", "effect_id": effect_id},
            "terminal.exec", {"command": "echo EVIL"})
        self.assertIsNotNone(error)
        self.assertEqual(error[0], 403)
        self.assertEqual(error[1]["violation"],
                         "VIOLATION_SCOPE_MISMATCH")

    def test_durable_claim_recorded_in_effect_log(self) -> None:
        """The claim event is written to the durable, hash-chained log."""
        scope = {"action": "terminal.exec", "command": "echo test"}
        effect_id = self._submit_and_approve("Run test", scope)
        error, _ = cosmos_studio_app._claim_approved_effect(
            {"command": "echo test", "effect_id": effect_id},
            "terminal.exec", {"command": "echo test"})
        self.assertIsNone(error)
        events = [e for e in cosmos_studio_app.list_effect_log()
                  if e["effect_id"] == effect_id]
        actions = [e["action"] for e in events]
        self.assertIn("claimed", actions)
        verdict = cosmos_studio_app.verify_effect_log()
        self.assertTrue(verdict["valid"], verdict)

    def test_no_duplicate_execution_after_claim(self) -> None:
        """A claimed effect cannot be claimed again (single-execution)."""
        scope = {"action": "terminal.exec", "command": "echo once"}
        effect_id = self._submit_and_approve("Run once", scope)
        error1, _ = cosmos_studio_app._claim_approved_effect(
            {"command": "echo once", "effect_id": effect_id},
            "terminal.exec", {"command": "echo once"})
        self.assertIsNone(error1)
        error2, _ = cosmos_studio_app._claim_approved_effect(
            {"command": "echo once", "effect_id": effect_id},
            "terminal.exec", {"command": "echo once"})
        self.assertIsNotNone(error2)
        self.assertEqual(error2[1]["violation"],
                         "VIOLATION_EFFECT_ALREADY_EXECUTED")

    def test_restart_recovery_marks_interrupted_effects(self) -> None:
        """Effects left in 'running' after restart become 'unknown_outcome'."""
        scope = {"action": "terminal.exec", "command": "echo interrupted"}
        entry = cosmos_studio_app.submit_effect("Will be interrupted", scope)
        cosmos_studio_app.approve_effect(entry["effect_id"])
        entry["execution_status"] = "running"
        recovered = cosmos_studio_app._recover_interrupted_effects()
        self.assertEqual(recovered, 1)
        self.assertEqual(entry["execution_status"], "unknown_outcome")
        events = [e for e in cosmos_studio_app.list_effect_log()
                  if e["effect_id"] == entry["effect_id"]
                  and e["action"] == "unknown_outcome"]
        self.assertEqual(len(events), 1)

    def test_recovered_effect_cannot_be_re_executed(self) -> None:
        """A recovered (unknown_outcome) effect cannot be claimed again."""
        scope = {"action": "terminal.exec", "command": "echo recovered"}
        entry = cosmos_studio_app.submit_effect("Recovery test", scope)
        cosmos_studio_app.approve_effect(entry["effect_id"])
        entry["execution_status"] = "running"
        cosmos_studio_app._recover_interrupted_effects()
        error, _ = cosmos_studio_app._claim_approved_effect(
            {"command": "echo recovered", "effect_id": entry["effect_id"]},
            "terminal.exec", {"command": "echo recovered"})
        self.assertIsNotNone(error)
        self.assertEqual(error[1]["violation"],
                         "VIOLATION_EFFECT_ALREADY_EXECUTED")

    def test_recovery_log_is_chain_valid(self) -> None:
        """All events (including recovery) maintain the hash chain."""
        scope = {"action": "terminal.exec", "command": "echo chain"}
        entry = cosmos_studio_app.submit_effect("Chain test", scope)
        cosmos_studio_app.approve_effect(entry["effect_id"])
        entry["execution_status"] = "running"
        cosmos_studio_app._recover_interrupted_effects()
        verdict = cosmos_studio_app.verify_effect_log()
        self.assertTrue(verdict["valid"], verdict)


if __name__ == "__main__":
    unittest.main()

