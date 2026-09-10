"""PV-D2: evidence classes A–D tests (AC-036 extension 1).

Classification, claim-type policy binding, the D-class rule (D evidence
can never satisfy A/B requirements), fail-closed unknowns, provenance
attachment, and the I-08 boundary (classification informs; it does not
gate reasoning).
"""

from __future__ import annotations

import unittest

from tools.cosmos_evidence import (
    GRADE_DEFINITIONS,
    classify_evidence,
    evidence_provenance,
    evaluate_claim,
    required_class_for_claim,
)


class TestEvidenceClasses(unittest.TestCase):
    def test_classification_covers_every_class(self) -> None:
        cases = [
            ({"kind": "official_docs", "ref": "docs.example.com/api"}, "A"),
            ({"kind": "source_code", "ref": "lib/http.py:42"}, "A"),
            ({"kind": "specification", "ref": "RFC 9110"}, "A"),
            ({"kind": "vendor_blog", "ref": "blog.provider.com/auth"}, "B"),
            ({"kind": "benchmark", "ref": "bench/run-7"}, "B"),
            ({"kind": "community_post", "ref": "forum.example.com/t/99"}, "C"),
            ({"kind": "model_inference", "ref": "claude-claim-1"}, "D"),
        ]
        for source, expected in cases:
            verdict = classify_evidence(source)
            self.assertEqual(verdict["grade"], expected, source)
            self.assertEqual(verdict["definition"], GRADE_DEFINITIONS[expected])

    def test_unknown_source_kind_fails_closed_to_d(self) -> None:
        verdict = classify_evidence({"kind": "mysterious_oracle"})
        self.assertEqual(verdict["grade"], "D")
        self.assertEqual(classify_evidence({})["grade"], "D")

    def test_declared_grade_is_honored(self) -> None:
        verdict = classify_evidence({"kind": "community_post",
                                     "grade": "B", "ref": "curated"})
        self.assertEqual(verdict["grade"], "B")

    def test_claim_types_bind_to_minimum_classes(self) -> None:
        self.assertEqual(required_class_for_claim("provider_api_behavior"), "A")
        self.assertEqual(required_class_for_claim("security_requirement"), "A")
        self.assertEqual(required_class_for_claim("performance_claim"), "B")
        self.assertEqual(required_class_for_claim("industry_standard"), "C")

    def test_unknown_claim_type_requires_a(self) -> None:
        self.assertEqual(required_class_for_claim("something_new"), "A")

    def test_provider_claim_with_only_docs_is_admitted(self) -> None:
        verdict = evaluate_claim("provider_api_behavior", [
            {"kind": "official_docs", "ref": "docs.provider.com/oauth"},
        ])
        self.assertTrue(verdict["admitted"])
        self.assertEqual(verdict["best_class"], "A")
        self.assertIn("satisfies", verdict["reason"])

    def test_d_class_cannot_satisfy_a_or_b_requirements(self) -> None:
        verdict = evaluate_claim("provider_api_behavior", [
            {"kind": "model_inference", "ref": "the model said implicit flow works"},
        ])
        self.assertFalse(verdict["admitted"])
        self.assertEqual(verdict["required_class"], "A")
        self.assertEqual(verdict["best_class"], "D")
        self.assertIn("D-class evidence cannot satisfy", verdict["reason"])

        verdict_b = evaluate_claim("performance_claim", [
            {"kind": "model_inference", "ref": "trust me, it's fast"},
        ])
        self.assertFalse(verdict_b["admitted"])
        self.assertEqual(verdict_b["required_class"], "B")

    def test_c_class_cannot_satisfy_a_requirement(self) -> None:
        verdict = evaluate_claim("dependency_capability", [
            {"kind": "community_post", "ref": "forum.example.com/t/42"},
        ])
        self.assertFalse(verdict["admitted"])
        self.assertEqual(verdict["best_class"], "C")
        self.assertEqual(verdict["required_class"], "A")

    def test_weaker_sources_never_compose_into_stronger(self) -> None:
        verdict = evaluate_claim("provider_api_behavior", [
            {"kind": "community_post", "ref": "a"},
            {"kind": "community_post", "ref": "b"},
            {"kind": "model_inference", "ref": "c"},
        ])
        self.assertFalse(verdict["admitted"])
        self.assertEqual(verdict["best_class"], "C")

    def test_no_evidence_is_admitted_nothing(self) -> None:
        verdict = evaluate_claim("provider_api_behavior", [])
        self.assertFalse(verdict["admitted"])
        self.assertIsNone(verdict["best_class"])
        self.assertIn("no evidence presented", verdict["reason"])

    def test_best_evidence_wins_over_weaker(self) -> None:
        verdict = evaluate_claim("industry_standard", [
            {"kind": "model_inference", "ref": "probably"},
            {"kind": "community_post", "ref": "forum"},
            {"kind": "technical_press", "ref": "press"},
        ])
        self.assertTrue(verdict["admitted"])
        self.assertEqual(verdict["best_class"], "B")

    def test_provenance_carries_the_class(self) -> None:
        provenance = evidence_provenance([
            {"kind": "official_docs", "ref": "docs"},
            {"kind": "model_inference", "ref": "claim"},
        ])
        self.assertEqual([p["grade"] for p in provenance], ["A", "D"])
        self.assertEqual([p["ref"] for p in provenance], ["docs", "claim"])


if __name__ == "__main__":
    unittest.main()
