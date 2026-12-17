"""LC1.11 — live-attestation schema + capability completion contracts (K1).

Focused, non-self-certifying tests for the completion-contract half of
``tools/cosmos_levels_of_done.py`` (DEC-2026-0927-01 "Live Means Live"):

* ``classify_work_kind`` — artifact/document vs operational capability work,
  fail-closed to operational whenever evidence is absent or ambiguous;
* ``completion_requirements`` — the per-capability contract (live attestation,
  integration, auto-trigger, support scope, minimum level) and its schema;
* ``assured_below_operational`` — ASSURED/CERTIFIED below real OPERATIONAL
  evidence must be denied;
* one single completion model: ``LADDER`` only, both spellings round-trip.

Run: ``python -m unittest runtime.tests.test_levels_of_done_k1 -v``
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_levels_of_done as L

REPO_ROOT = Path(__file__).resolve().parents[2]


class ClassifyWorkKindTests(unittest.TestCase):
    """classify_work_kind: deterministic, label-free, fail-closed classification."""

    # --- artifact/document work -------------------------------------------
    def test_record_roots_are_artifact(self):
        for path in (
            "docs/ROADMAP.md",
            "docs/verification/evidence/some-proof.json",
            "spec/context-binding/BINDING-RECORD.md",
            "releases/notes.md",
            "governance/decisions/DEC-2026-0927-01-LC1-LIVE-MEANS-LIVE.md",
            "governance/obligations/ledger.jsonl",
        ):
            with self.subTest(path=path):
                self.assertEqual(L.classify_work_kind(changed_paths=[path]), "artifact")

    def test_markdown_anywhere_is_artifact(self):
        for path in ("README.md", "tools/README.md", "runtime/tests/NOTES.md", "AGENTS.md"):
            with self.subTest(path=path):
                self.assertEqual(L.classify_work_kind(changed_paths=[path]), "artifact")

    def test_test_sources_are_artifact(self):
        for path in (
            "runtime/tests/test_context_binding.py",
            "tests/cosmos16/test_codex_harness_profile.py",
            "tools/test_helper.py",
            "integrations/deepseek-harness/tests/test_effects.py",
            "eval/some_suite_test.py",
        ):
            with self.subTest(path=path):
                self.assertEqual(L.classify_work_kind(changed_paths=[path]), "artifact")

    def test_path_normalization_forms_agree(self):
        forms = ["docs/plans/plan.md", "./docs/plans/plan.md", "docs\\plans\\plan.md",
                 "docs/plans/", "/absolute/checkout/docs/plans/plan.md", " ../docs/x.md "]
        for path in forms:
            with self.subTest(path=path):
                self.assertEqual(L.classify_work_kind(changed_paths=[path]), "artifact")

    # --- operational capability work ---------------------------------------
    def test_code_config_and_enforcement_paths_are_operational(self):
        for path in (
            "tools/cosmos_check_runner.py",
            "runtime/cosmos_runtime/store.py",
            "integrations/deepseek-harness/plugins/cosmos-effects/main.py",
            ".github/workflows/ci.yml",
            ".githooks/pre-commit",
            "governance/policy/decision-autonomy.json",
            "governance/checks/required-checks.json",
            "catalogs/adapters.json",
            "schemas/cosmos-certification.schema.json",
            "install.sh",
            "pyproject.toml",
            "fixtures/developer/authorization-cases.json",
            "smoke_ac019_daemon.py",
            "runtime/cosmos_runtime/cli.py",
        ):
            with self.subTest(path=path):
                self.assertEqual(L.classify_work_kind(changed_paths=[path]), "operational")

    def test_mixed_paths_are_operational(self):
        paths = ["docs/PLAN.md", "tools/cosmos_thing.py"]
        self.assertEqual(L.classify_work_kind(changed_paths=paths), "operational")

    def test_capability_id_dominates_document_paths(self):
        # A capability claim requires live evidence even when the diff is docs.
        self.assertEqual(
            L.classify_work_kind(changed_paths=["docs/CAPABILITIES.md"], capability_id="some-cap"),
            "operational",
        )

    # --- fail-closed defaults ----------------------------------------------
    def test_unknown_capability_id_is_operational(self):
        self.assertEqual(L.classify_work_kind(capability_id="definitely-not-a-known-id"), "operational")

    def test_no_evidence_is_operational(self):
        self.assertEqual(L.classify_work_kind(), "operational")
        self.assertEqual(L.classify_work_kind(changed_paths=None), "operational")
        self.assertEqual(L.classify_work_kind(changed_paths=[]), "operational")
        self.assertEqual(L.classify_work_kind(changed_paths=["", "   "]), "operational")
        self.assertEqual(L.classify_work_kind(changed_paths=["tools/x.py"], capability_id=""), "operational")

    def test_empty_capability_id_with_document_paths_is_artifact(self):
        self.assertEqual(
            L.classify_work_kind(changed_paths=["docs/x.md"], capability_id="  "), "artifact"
        )

    def test_unusable_path_junk_fails_closed(self):
        self.assertEqual(L.classify_work_kind(changed_paths=[{"not": "a path"}]), "operational")

    # --- purity / determinism ----------------------------------------------
    def test_inputs_are_never_mutated_and_results_are_deterministic(self):
        paths = ["docs/a.md", "tools/b.py"]
        snapshot = list(paths)
        first = L.classify_work_kind(changed_paths=paths)
        second = L.classify_work_kind(changed_paths=paths)
        self.assertEqual(paths, snapshot)
        self.assertEqual(first, second)

    def test_classification_does_not_touch_the_filesystem_or_labels(self):
        # Pure: no file is read even when the named paths do not exist, and no
        # docs/CAPABILITIES.md label can influence the result.
        with mock.patch("builtins.open", side_effect=AssertionError("levels-of-done must not open files")):
            self.assertEqual(L.classify_work_kind(changed_paths=["docs/ghost-xyz.md"]), "artifact")
            self.assertEqual(L.classify_work_kind(changed_paths=["tools/ghost_xyz.py"]), "operational")
            self.assertEqual(L.classify_work_kind(capability_id="ghost-cap"), "operational")
            self.assertFalse(L.assured_below_operational("ASSURED", "artifact"))
            _ = L.completion_requirements("ghost-cap")


class CompletionRequirementsTests(unittest.TestCase):
    """completion_requirements: the machine-readable completion contract."""

    def test_unknown_capability_id_fail_closed_contract(self):
        req = L.completion_requirements("totally-unknown-capability-xyz")
        self.assertEqual(req["work_kind"], "operational")
        self.assertIs(req["requires_live_attestation"], True)
        self.assertEqual(req["min_level"], "OPERATIONAL")
        self.assertIsInstance(req["requires_auto_trigger"], bool)
        self.assertIsInstance(req["support_scope"], list)
        self.assertTrue(all(isinstance(m, str) for m in req["support_scope"]))
        self.assertIs(req["requires_integration"], True)
        self.assertEqual(req["kind_basis"], "capability-scoped-fail-closed")

    def test_min_level_is_the_ladder_rung_under_its_canonical_name(self):
        # One completion model: the uppercase contract spelling round-trips to
        # the single LADDER rung.
        req = L.completion_requirements("some-capability")
        self.assertEqual(req["min_level"], L.level_name(L.OPERATIONAL))
        self.assertEqual(req["min_level"], "OPERATIONAL")
        self.assertEqual(L.normalize_level(req["min_level"]), req["min_rung"])
        self.assertEqual(L.rank(req["min_level"]), L.rank(L.OPERATIONAL))

    def test_contract_carries_every_required_field(self):
        req = L.completion_requirements("some-capability")
        for field in L.REQUIRED_COMPLETION_FIELDS:
            with self.subTest(field=field):
                self.assertIn(field, req)
        self.assertEqual(L.validate_completion_requirements(req), [])

    def test_auto_trigger_required_for_commissioned_automatic_capabilities(self):
        for cap in (
            "check-runner",
            "obligation-ledger",
            "session-hooks",
            "binding-continuity",
            "subagent-binding",
            "git-hooks",
            "file-access guard",
            "daemon",
            "watcher",
            "loop-controller",
            "objective-convergence",
            "capability-health",
            "attestation-invalidation",
            "autonomous continuation",
            "Isolated check runner",
        ):
            with self.subTest(capability_id=cap):
                self.assertIs(L.completion_requirements(cap)["requires_auto_trigger"], True)
                self.assertEqual(L.completion_requirements(cap)["auto_trigger_basis"], "commissioned-automatic")

    def test_auto_trigger_not_demanded_where_not_commissioned(self):
        for cap in ("retrieval-index", "control-center", "mcp-tools", "semantic-embeddings",
                    "nexus-gateway", "world-binding", "runtime-loop"):
            with self.subTest(capability_id=cap):
                self.assertIs(L.completion_requirements(cap)["requires_auto_trigger"], False)

    def test_adapter_capability_declares_the_complete_commissioned_scope(self):
        req = L.completion_requirements("harness-adapters")
        self.assertEqual(len(req["support_scope"]), 57)
        self.assertEqual(len(set(req["support_scope"])), 57)
        self.assertIn("claude-code", req["support_scope"])
        self.assertIn("chatdev", req["support_scope"])

    def test_declared_adapter_scope_matches_the_catalog_exactly(self):
        # Drift between the declared contract scope and catalogs/adapters.json
        # must fail loudly (LC1.31: the count may not be reduced without an
        # operator decision).
        catalog = json.loads((REPO_ROOT / "catalogs" / "adapters.json").read_text(encoding="utf-8"))
        members = list(catalog["adapters"].keys())
        self.assertEqual(sorted(L.ADAPTER_SCOPE), sorted(members))
        self.assertEqual(len(members), 57)

    def test_non_aggregate_capability_has_empty_declared_scope(self):
        self.assertEqual(L.completion_requirements("retrieval-index")["support_scope"], [])

    def test_artifact_contract_via_paths(self):
        req = L.completion_requirements(None, changed_paths=["docs/PLAN.md"])
        self.assertEqual(req["work_kind"], "artifact")
        self.assertIs(req["requires_live_attestation"], False)
        self.assertIs(req["requires_auto_trigger"], False)
        self.assertIs(req["requires_integration"], False)
        self.assertEqual(req["min_level"], "VERIFIED")
        self.assertEqual(req["support_scope"], [])
        self.assertEqual(L.validate_completion_requirements(req), [])

    def test_capability_id_still_dominates_paths_in_contract(self):
        req = L.completion_requirements("some-cap", changed_paths=["docs/PLAN.md"])
        self.assertEqual(req["work_kind"], "operational")
        self.assertIs(req["requires_live_attestation"], True)
        self.assertEqual(req["min_level"], "OPERATIONAL")

    def test_contract_is_deterministic_and_side_effect_free(self):
        with mock.patch("builtins.open", side_effect=AssertionError("no I/O")):
            first = L.completion_requirements("check-runner")
            second = L.completion_requirements("check-runner")
        self.assertEqual(first, second)


class CompletionSchemaTests(unittest.TestCase):
    """validate_completion_requirements + COMPLETION_REQUIREMENTS_SCHEMA."""

    def test_schema_is_json_serialisable_and_covers_every_required_field(self):
        schema = json.loads(json.dumps(L.COMPLETION_REQUIREMENTS_SCHEMA))
        self.assertEqual(schema["required"], list(L.REQUIRED_COMPLETION_FIELDS))
        for field in L.REQUIRED_COMPLETION_FIELDS:
            with self.subTest(field=field):
                self.assertIn(field, schema["properties"])
        self.assertEqual(schema["type"], "object")

    def test_valid_contracts_have_no_errors(self):
        self.assertEqual(L.validate_completion_requirements(L.completion_requirements("check-runner")), [])
        self.assertEqual(L.validate_completion_requirements(L.completion_requirements("doc-only")), [])
        self.assertEqual(L.validate_completion_requirements(L.completion_requirements(None, changed_paths=["docs/x.md"])), [])

    def test_non_dict_contract_is_rejected(self):
        self.assertTrue(L.validate_completion_requirements(None))
        self.assertTrue(L.validate_completion_requirements("ASSURED"))

    def test_missing_required_field_is_named(self):
        for field in L.REQUIRED_COMPLETION_FIELDS:
            contract = dict(L.completion_requirements("some-cap"))
            contract.pop(field)
            errors = L.validate_completion_requirements(contract)
            with self.subTest(field=field):
                self.assertTrue(any(field in e and "missing required field" in e for e in errors), errors)

    def test_wrong_types_are_rejected(self):
        base = dict(L.completion_requirements("some-cap"))
        bad_flag = dict(base, requires_live_attestation="yes")
        self.assertTrue(any("requires_live_attestation" in e for e in L.validate_completion_requirements(bad_flag)))
        bad_flag2 = dict(base, requires_auto_trigger=1)
        self.assertTrue(any("requires_auto_trigger" in e for e in L.validate_completion_requirements(bad_flag2)))
        bad_scope = dict(base, support_scope={"claude-code"})
        self.assertTrue(any("support_scope" in e for e in L.validate_completion_requirements(bad_scope)))
        bad_scope2 = dict(base, support_scope=["ok", ""])
        self.assertTrue(any("support_scope" in e for e in L.validate_completion_requirements(bad_scope2)))
        bad_kind = dict(base, work_kind="kind-of-done")
        self.assertTrue(any("work_kind" in e for e in L.validate_completion_requirements(bad_kind)))
        bad_level = dict(base, min_level="DONE")
        self.assertTrue(any("min_level" in e for e in L.validate_completion_requirements(bad_level)))

    def test_operational_contract_below_operational_evidence_is_rejected(self):
        # ASSURED/CERTIFIED claims live in the same rung space; a completion
        # contract that floors operational work below OPERATIONAL is invalid.
        weakened = dict(L.completion_requirements("some-cap"), min_level="VERIFIED", min_rung="verified")
        errors = L.validate_completion_requirements(weakened)
        self.assertTrue(any("at least OPERATIONAL" in e for e in errors), errors)

        weakened2 = dict(L.completion_requirements("some-cap"), requires_live_attestation=False)
        errors2 = L.validate_completion_requirements(weakened2)
        self.assertTrue(any("live attestation" in e for e in errors2), errors2)

    def test_operational_contract_at_or_above_operational_is_valid(self):
        for level in ("OPERATIONAL", "operational", "ASSURED", "CERTIFIED"):
            with self.subTest(min_level=level):
                contract = dict(L.completion_requirements("some-cap"), min_level=level)
                if L.normalize_level(level) != L.OPERATIONAL:
                    contract["min_rung"] = L.normalize_level(level)
                else:
                    contract["min_rung"] = L.OPERATIONAL
                self.assertEqual(L.validate_completion_requirements(contract), [])

    def test_artifact_contract_cannot_demand_the_operational_rung(self):
        unsatisfiable = dict(
            L.completion_requirements(None, changed_paths=["docs/x.md"]), min_level="OPERATIONAL",
            min_rung="operational",
        )
        errors = L.validate_completion_requirements(unsatisfiable)
        self.assertTrue(any("documents are not operational" in e for e in errors), errors)

        too_weak = dict(
            L.completion_requirements(None, changed_paths=["docs/x.md"]), min_level="PLANNED",
            min_rung="planned",
        )
        errors2 = L.validate_completion_requirements(too_weak)
        self.assertTrue(any("at least VERIFIED" in e for e in errors2), errors2)

    def test_disagreeing_min_level_and_min_rung_is_rejected(self):
        contract = dict(L.completion_requirements("some-cap"), min_rung="verified")
        errors = L.validate_completion_requirements(contract)
        self.assertTrue(any("disagree" in e for e in errors), errors)


class AssuredBelowOperationalTests(unittest.TestCase):
    """assured_below_operational: the denial predicate for the kernel gate."""

    def test_signature_accepts_level_and_kind_positionally(self):
        self.assertIsInstance(L.assured_below_operational("ASSURED", "operational"), bool)

    # --- deny: assurance below real OPERATIONAL evidence --------------------
    def test_level_below_operational_is_denied_for_operational_work(self):
        for level in ("VERIFIED", "verified", "IMPLEMENTED", "PLANNED", "FUNCTIONAL", "INTEGRATED", "ROBUST"):
            with self.subTest(level=level):
                self.assertTrue(L.assured_below_operational(level, "operational"))

    def test_assurance_claim_without_separate_evidence_fails_closed(self):
        self.assertTrue(L.assured_below_operational("ASSURED", "operational"))
        self.assertTrue(L.assured_below_operational("CERTIFIED", "operational"))
        self.assertTrue(L.assured_below_operational("assured", "operational"))

    def test_assurance_with_evidence_below_operational_is_denied(self):
        self.assertTrue(
            L.assured_below_operational("ASSURED", "operational", evidence_level="VERIFIED")
        )
        self.assertTrue(
            L.assured_below_operational("CERTIFIED", "operational", evidence_level="integrated")
        )

    def test_missing_level_fails_closed(self):
        self.assertTrue(L.assured_below_operational(None, "operational"))
        self.assertTrue(L.assured_below_operational("banana", "operational"))

    def test_unknown_capability_id_is_treated_as_operational(self):
        # Fail-closed default: unknown capability id → operational + live
        # attestation required → assurance without evidence is denied.
        self.assertTrue(L.assured_below_operational("ASSURED", None, capability_id="unknown-cap-id"))
        self.assertTrue(L.assured_below_operational("ASSURED", "banana", capability_id="unknown-cap-id"))
        self.assertTrue(L.assured_below_operational(None, None))

    def test_explicit_operational_evidence_clears_an_assurance_claim(self):
        self.assertFalse(
            L.assured_below_operational("ASSURED", "operational", evidence_level="operational")
        )
        self.assertFalse(
            L.assured_below_operational("CERTIFIED", "operational", evidence_level="ASSURED")
        )
        self.assertFalse(
            L.assured_below_operational(
                "ASSURED", "operational", evidence_level=L.OPERATIONAL, capability_id="unknown-cap-id"
            )
        )

    def test_validated_live_attestation_boolean_is_the_same_fact_as_a_rung(self):
        # Callers that hold a kernel-verified attestation (LC1.13) pass the
        # boolean form instead of a rung.
        self.assertFalse(
            L.assured_below_operational("ASSURED", "operational", live_attestation_valid=True)
        )
        self.assertFalse(
            L.assured_below_operational("VERIFIED", "operational", live_attestation_valid=True)
        )
        self.assertTrue(
            L.assured_below_operational("ASSURED", "operational", live_attestation_valid=False)
        )
        self.assertTrue(
            L.assured_below_operational("OPERATIONAL", "operational", live_attestation_valid=False)
        )
        # None contributes nothing: the fail-closed default still denies.
        self.assertTrue(
            L.assured_below_operational("ASSURED", "operational", live_attestation_valid=None)
        )
        # Conflicting inputs (explicit evidence below OPERATIONAL, boolean True)
        # fail closed.
        self.assertTrue(
            L.assured_below_operational(
                "ASSURED", "operational", evidence_level="VERIFIED", live_attestation_valid=True
            )
        )

    def test_operational_level_with_operational_evidence_is_not_denied(self):
        self.assertFalse(L.assured_below_operational("OPERATIONAL", "operational"))
        self.assertFalse(L.assured_below_operational("operational", "operational", evidence_level="operational"))

    # --- allow: artifact work ----------------------------------------------
    def test_artifact_work_is_out_of_scope_for_this_predicate(self):
        self.assertFalse(L.assured_below_operational("ASSURED", "artifact"))
        self.assertFalse(L.assured_below_operational("ASSURED", "ARTIFACT"))
        self.assertFalse(L.assured_below_operational("VERIFIED", "artifact"))

    def test_invalid_kind_fails_closed_to_operational(self):
        self.assertTrue(L.assured_below_operational("VERIFIED", "banana"))
        self.assertTrue(L.assured_below_operational("VERIFIED", 42))

    def test_pure_and_deterministic(self):
        with mock.patch("builtins.open", side_effect=AssertionError("no I/O")):
            first = L.assured_below_operational("ASSURED", "operational")
            second = L.assured_below_operational("ASSURED", "operational")
        self.assertIs(first, True)
        self.assertIs(first, second)


class SingleCompletionModelTests(unittest.TestCase):
    """LC1.11 gate: no competing second completion model exists."""

    def test_ladder_is_unchanged(self):
        self.assertEqual(
            L.LADDER,
            (
                "planned", "implemented", "functional", "integrated",
                "verified", "robust", "operational", "assured",
            ),
        )

    def test_both_spellings_round_trip_on_one_ladder(self):
        for rung in L.LADDER:
            with self.subTest(rung=rung):
                name = L.level_name(rung)
                self.assertIsNotNone(name)
                self.assertEqual(L.normalize_level(name), rung)
                self.assertEqual(L.rank(name), L.rank(rung))
                self.assertEqual(name, rung.upper())

    def test_obligation_vocabulary_certified_aliases_to_assured(self):
        self.assertEqual(L.normalize_level("CERTIFIED"), L.ASSURED)
        self.assertEqual(L.rank("CERTIFIED"), L.rank(L.ASSURED))
        self.assertIsNone(L.normalize_level("DONE"))

    def test_unknown_values_rank_below_planned(self):
        self.assertEqual(L.rank("banana"), -1)
        self.assertEqual(L.rank(None), -1)
        self.assertEqual(L.rank(7), -1)

    def test_level_at_least_fail_closed_both_ways(self):
        self.assertTrue(L.level_at_least("OPERATIONAL", "OPERATIONAL"))
        self.assertTrue(L.level_at_least("assured", "operational"))
        self.assertTrue(L.level_at_least("CERTIFIED", "assured"))
        self.assertFalse(L.level_at_least("implemented", "operational"))
        self.assertFalse(L.level_at_least(None, "operational"))
        # Unreadable floor → strongest rung demanded; unreadable level meets nothing.
        self.assertFalse(L.level_at_least("operational", "banana"))
        self.assertTrue(L.level_at_least("assured", "banana"))

    def test_existing_vocabulary_mappings_still_hold(self):
        # The completion contract extends the existing mappings; it does not
        # replace or fork them.
        self.assertEqual(L.from_cas_status("WORKING"), L.OPERATIONAL)
        self.assertEqual(L.from_obligation_state("CERTIFIED"), L.ASSURED)
        self.assertEqual(L.from_capabilities_label("VERIFIED"), L.VERIFIED)
        self.assertEqual(
            L.for_capability(cas_status="WORKING", has_certification_receipt=True), L.ASSURED
        )


if __name__ == "__main__":
    unittest.main()
