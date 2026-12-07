from __future__ import annotations

import unittest

from tools.reference_first_self_change import (
    ACTOR_REF,
    APPROVAL_ID,
    CAPABILITY_ID,
    TARGET_PATH,
)
from tools.reference_repository_projection import REPOSITORY_REF
from tools.reference_self_hosting import repository_root


RUNTIME_COMMIT = "60db4eaf27d3b192fedeba211a8ae22f596f1fac"


class FirstSelfChangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = repository_root()

    def test_runtime_generated_artifact_records_exact_scope(self):
        text = (self.root / TARGET_PATH).read_text(encoding="utf-8")
        self.assertIn(f"Actor: `{ACTOR_REF}`", text)
        self.assertIn(f"Capability: `{CAPABILITY_ID}`", text)
        self.assertIn(f"Approval: `{APPROVAL_ID}`", text)
        self.assertIn("Authorized action: `repository.write`", text)
        self.assertIn(
            f"Authorized repository resource: `{REPOSITORY_REF}`",
            text,
        )
        self.assertIn(f"Authorized path: `{TARGET_PATH}`", text)
        self.assertIn("No direct merge", text)

    def test_durable_phase_record_names_runtime_authored_commit(self):
        phase = (self.root / "docs/phases/PHASE-9.md").read_text(encoding="utf-8")
        self.assertIn(RUNTIME_COMMIT, phase)
        self.assertIn("successful one-shot self-change run 33533897880", phase)

    def test_first_change_artifact_declares_full_phase7_effect_path(self):
        text = (self.root / TARGET_PATH).read_text(encoding="utf-8")
        for marker in (
            "ContextBindingService",
            "Capability Envelope",
            "AttemptedEffect",
            "AuthorizationGateway",
            "RepositoryAdapter",
            "ExecutionEngine PerformedEffect",
            "independent completion verification",
        ):
            self.assertIn(marker, text)

    def test_no_broader_authority_is_claimed(self):
        text = (self.root / TARGET_PATH).read_text(encoding="utf-8")
        for forbidden_authority in (
            "direct merge",
            "delete",
            "unrestricted filesystem",
            "process",
            "network",
            "credential",
            "branch-creation",
        ):
            self.assertIn(forbidden_authority, text)


if __name__ == "__main__":
    unittest.main()
