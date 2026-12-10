"""PV-D3: decision lineage tests (AC-036 extension 3).

The gate: invalidating a claim correctly identifies every dependent
decision and task — root-cause repair scope — while unrelated decisions
stay untouched. Plus graded claims carrying their admission verdict,
chain integrity, and read-only projection.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_effect_log
from tools.cosmos_lineage import (
    impact_of_invalidation,
    invalidate_claim,
    record_claim,
    record_decision,
)

DOCS = {"kind": "official_docs", "ref": "docs.provider.com/oauth"}
INFERENCE = {"kind": "model_inference", "ref": "the model said so"}


class TestDecisionLineage(unittest.TestCase):
    def setUp(self) -> None:
        fd, self._log_path = tempfile.mkstemp(
            prefix="lineage-fixture-", suffix=".jsonl")
        os.close(fd)
        os.environ["COSMOS_STUDIO_EFFECT_LOG"] = self._log_path
        cosmos_effect_log._EFFECT_LOG_CHAIN_STATE["loaded"] = False

    def tearDown(self) -> None:
        cosmos_effect_log._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
        if os.path.exists(self._log_path):
            os.remove(self._log_path)

    def test_invalidation_identifies_affected_decision_and_task(self) -> None:
        claim = record_claim(
            claim="Provider X supports OAuth implicit flow for native clients",
            claim_type="provider_api_behavior",
            evidence_sources=[DOCS],
            task_ref="cosmos:task:auth")
        decision = record_decision(
            decision="Build the CLI auth on OAuth implicit flow",
            task_ref="cosmos:task:auth",
            claim_refs=[claim["effect_id"]])
        invalidate_claim(claim_ref=claim["effect_id"],
                         reason="Provider removed implicit flow in API v5")

        impact = impact_of_invalidation(claim["effect_id"],
                                        log_path=self._log_path)
        self.assertTrue(impact["invalidated"])
        self.assertEqual(impact["invalidation_reason"],
                         "Provider removed implicit flow in API v5")
        self.assertEqual(len(impact["affected_decisions"]), 1)
        self.assertEqual(impact["affected_decisions"][0]["decision"],
                         "Build the CLI auth on OAuth implicit flow")
        self.assertEqual(impact["affected_tasks"], ["cosmos:task:auth"])

    def test_unrelated_decisions_are_unaffected(self) -> None:
        claim = record_claim(claim="Cache TTL of 60s is acceptable",
                             claim_type="general_practice",
                             evidence_sources=[{"kind": "community_post",
                                                "ref": "forum"}],
                             task_ref="cosmos:task:cache")
        record_decision(decision="Use 60s cache TTL",
                        task_ref="cosmos:task:cache",
                        claim_refs=[claim["effect_id"]])
        other_claim = record_claim(claim="Unrelated claim",
                                   claim_type="general_practice",
                                   evidence_sources=[{"kind": "community_post",
                                                      "ref": "forum2"}],
                                   task_ref="cosmos:task:other")
        record_decision(decision="Unrelated decision",
                        task_ref="cosmos:task:other",
                        claim_refs=[other_claim["effect_id"]])
        invalidate_claim(claim_ref=claim["effect_id"], reason="Superseded")

        impact = impact_of_invalidation(claim["effect_id"],
                                        log_path=self._log_path)
        self.assertEqual(len(impact["affected_decisions"]), 1)
        self.assertEqual(impact["affected_tasks"], ["cosmos:task:cache"])
        self.assertNotIn("Unrelated decision",
                         json.dumps(impact["affected_decisions"]))

    def test_one_claim_can_span_multiple_tasks(self) -> None:
        claim = record_claim(claim="Shared rate limiter is sufficient",
                             claim_type="performance_claim",
                             evidence_sources=[{"kind": "benchmark",
                                                "ref": "bench/run-7"}],
                             task_ref="cosmos:task:api")
        record_decision(decision="Ship shared limiter for API",
                        task_ref="cosmos:task:api",
                        claim_refs=[claim["effect_id"]])
        record_decision(decision="Reuse limiter for webhooks",
                        task_ref="cosmos:task:webhooks",
                        claim_refs=[claim["effect_id"]])
        invalidate_claim(claim_ref=claim["effect_id"],
                         reason="Benchmark did not cover webhook burst load")
        impact = impact_of_invalidation(claim["effect_id"],
                                        log_path=self._log_path)
        self.assertEqual(len(impact["affected_decisions"]), 2)
        self.assertEqual(impact["affected_tasks"],
                         ["cosmos:task:api", "cosmos:task:webhooks"])

    def test_dependents_listed_even_before_invalidation_recorded(self) -> None:
        claim = record_claim(claim="Claim pending verification",
                             claim_type="general_practice",
                             evidence_sources=[{"kind": "community_post",
                                                "ref": "forum"}],
                             task_ref="cosmos:task:x")
        record_decision(decision="Provisional decision",
                        task_ref="cosmos:task:x",
                        claim_refs=[claim["effect_id"]])
        impact = impact_of_invalidation(claim["effect_id"],
                                        log_path=self._log_path)
        self.assertFalse(impact["invalidated"])
        self.assertIsNone(impact["invalidation_reason"])
        self.assertEqual(len(impact["affected_decisions"]), 1)

    def test_claims_carry_admission_verdict_from_graded_evidence(self) -> None:
        admitted = record_claim(claim="Docs say implicit flow works",
                                claim_type="provider_api_behavior",
                                evidence_sources=[DOCS],
                                task_ref="cosmos:task:auth")
        self.assertTrue(admitted["scope"]["admitted"])
        not_admitted = record_claim(claim="Inference says implicit flow works",
                                    claim_type="provider_api_behavior",
                                    evidence_sources=[INFERENCE],
                                    task_ref="cosmos:task:auth")
        self.assertFalse(not_admitted["scope"]["admitted"])
        self.assertEqual(not_admitted["scope"]["best_class"], "D")

    def test_projection_is_read_only_and_chain_stays_valid(self) -> None:
        claim = record_claim(claim="c", claim_type="general_practice",
                             evidence_sources=[{"kind": "community_post",
                                                "ref": "f"}],
                             task_ref="cosmos:task:t")
        record_decision(decision="d", task_ref="cosmos:task:t",
                        claim_refs=[claim["effect_id"]])
        invalidate_claim(claim_ref=claim["effect_id"], reason="r")
        before = Path(self._log_path).read_bytes()
        impact_of_invalidation(claim["effect_id"], log_path=self._log_path)
        impact_of_invalidation(claim["effect_id"], log_path=self._log_path)
        self.assertEqual(Path(self._log_path).read_bytes(), before)
        self.assertTrue(cosmos_effect_log.verify_effect_log()["valid"])


if __name__ == "__main__":
    unittest.main()

