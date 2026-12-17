"""LC1.12/LC1.22 — commissioning of the live-attestation kernel and the
retrieval-index probe registration (LP16, LC1.13 batch).

Focused, non-self-certifying proofs for Decisions 2 and 3 of the final
substantive batch:

* **commissioned capability row** — ``docs/CAPABILITIES.md`` carries exactly
  55 commissioned rows (65 less the ten Studio/Observatory/Control Center rows
  retired by X-170) including the honest ``Live attestation kernel`` row
  (cited implementation paths exist), and every hard-coded population site
  was swept 65 → 55 (health ``--gate`` count, reconciliation invariants);
  adapters stay exactly 57;
* **K1 completion contract entry** — ``completion_requirements`` declares the
  kernel's probe identity with ``min_level=OPERATIONAL`` and
  ``requires_live_attestation=True``; auto-trigger follows the contract's own
  convention; the merge can only add a requirement, never weaken one;
* **governed probe identity + REAL live probe** — the probe is registered in
  ``PROBES`` and exercises the real sign/verify machinery (the test runs it:
  anchor integrity + a throwaway attestation signed by the real key and
  verified, with a tampered copy denied), and its first probe-attributed
  evidence is committed under ``lc135-attest-evidence/``;
* **retrieval-index attribution** — the committed evidence records the real
  fresh-index observation hash-bound to its index, and ``_probe_declarations``
  resolves both identities;
* **F3 identity substitution still denied** — an attestation whose probe is
  another capability's identity (including the forbidden
  ``capability-assurance-register`` aggregator) is denied with a precise
  reason, while the correctly attributed probe resolves.

Run: ``python -m unittest runtime.tests.test_lc112_live_attestation_commission -v``
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import unittest
from pathlib import Path

from tools import cosmos_capability_health as H
from tools import cosmos_capability_reconciliation as cr
from tools import cosmos_live_attestation as la
from tools import cosmos_levels_of_done as lod

REPO_ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = REPO_ROOT / "docs/verification/evidence/2026-09-27-lc1-reopen/lc135-attest-evidence"
KERNEL_EVIDENCE = EVIDENCE_DIR / "live-attestation-kernel.json"
RETRIEVAL_EVIDENCE = EVIDENCE_DIR / "retrieval-index.json"
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")

EXPECTED_POPULATION = 55  # 65 at LC1.12, less the ten web-UI rows X-170 retires
ADAPTER_POPULATION = 57


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _fake_probe_report() -> dict:
    """Injected probe results: every mapped probe id, never a real probe run."""
    return {
        "capabilities": [
            {"id": pid, "status": "UNKNOWN", "detail": "injected fixture"}
            for pid in sorted(set(H._PROBE_MAP.values()))
        ],
        "head": "injected",
        "summary": {},
        "attention": [],
    }


class CommissionedPopulationTests(unittest.TestCase):
    """The commissioned register is exact: 55 capabilities, 57 adapters."""

    def test_capability_population_is_exactly_55(self) -> None:
        rows = H.parse_commissioned(REPO_ROOT)
        self.assertEqual(len(rows), EXPECTED_POPULATION)
        kernel = [r for r in rows if r["name"].lower() == "live attestation kernel"]
        self.assertEqual(len(kernel), 1, "exactly one commissioned live-attestation-kernel row")
        self.assertEqual(kernel[0]["verification"], "VERIFIED")

    def test_kernel_row_cites_paths_that_exist(self) -> None:
        rows = H.parse_commissioned(REPO_ROOT)
        kernel = next(r for r in rows if r["name"].lower() == "live attestation kernel")
        cited = [p for p in H._cited_paths(kernel["implementation"])]
        self.assertTrue(cited, "the row must cite checkable implementation paths")
        for rel in cited:
            with self.subTest(path=rel):
                self.assertTrue(H._path_present(REPO_ROOT, rel), f"missing cited path {rel}")

    def test_health_gate_reports_55_and_no_claim_drift(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = H.main(["--root", str(REPO_ROOT), "--gate", "--json"])
        payload = json.loads(out.getvalue())
        self.assertEqual(rc, 0, payload)
        self.assertEqual(payload["commissioned_total"], EXPECTED_POPULATION)
        self.assertEqual(payload["claim_drift"], [])

    def test_reconciliation_population_invariants_swept_to_55(self) -> None:
        report = cr.collect(REPO_ROOT, probe_report=_fake_probe_report())
        checks = report["required_checks"]
        self.assertTrue(checks["exactly_55_commissioned_once"], checks)
        self.assertFalse("exactly_65_commissioned_once" in checks,
                         "the population key must be swept with the population")
        self.assertTrue(checks["stated_label_distribution_visible"], checks)
        self.assertTrue(checks["probe_mapping_not_generalized"], checks)
        self.assertEqual(report["commissioned_total_rows"], EXPECTED_POPULATION)

    def test_adapter_population_stays_exactly_57(self) -> None:
        catalog = _read(REPO_ROOT / "catalogs/adapters.json")
        self.assertEqual(len(catalog["adapters"]), ADAPTER_POPULATION)
        self.assertEqual(sorted(lod.ADAPTER_SCOPE), sorted(catalog["adapters"]))
        self.assertEqual(len(lod.ADAPTER_SCOPE), ADAPTER_POPULATION)
        self.assertEqual(
            len(lod.completion_requirements("harness-adapters")["support_scope"]),
            ADAPTER_POPULATION,
        )


class K1ContractEntryTests(unittest.TestCase):
    """The commissioned contract entry (probe + floors) and its fail-closed merge."""

    def test_kernel_contract_entry(self) -> None:
        contract = lod.completion_requirements("live-attestation-kernel")
        self.assertEqual(contract["probe"], "live-attestation-kernel")
        self.assertEqual(contract["min_level"], "OPERATIONAL")
        self.assertEqual(contract["min_rung"], lod.OPERATIONAL)
        self.assertTrue(contract["requires_live_attestation"])
        self.assertEqual(contract["requires_auto_trigger"],
                      lod.commissioned_auto_trigger("live-attestation-kernel"),
                      "auto-trigger must follow the contract's own convention")
        self.assertEqual(contract["auto_trigger_basis"], "not-declared-automatic")
        self.assertEqual(contract["support_scope"], [])
        self.assertEqual(lod.validate_completion_requirements(contract), [])

    def test_retrieval_contract_entry(self) -> None:
        contract = lod.completion_requirements("retrieval-index")
        self.assertEqual(contract["probe"], "retrieval-index")
        self.assertTrue(contract["requires_live_attestation"])
        self.assertEqual(lod.validate_completion_requirements(contract), [])

    def test_entry_merge_can_only_add_never_weaken(self) -> None:
        computed = {
            "min_level": "OPERATIONAL", "min_rung": lod.OPERATIONAL,
            "requires_live_attestation": True, "requires_auto_trigger": True,
            "probe": None,
        }
        merged = lod._merge_contract_entry(
            computed,
            {"min_level": "VERIFIED", "requires_live_attestation": False,
             "requires_auto_trigger": False, "probe": "some-probe"},
        )
        self.assertEqual(merged["min_level"], "OPERATIONAL", "a weaker floor must be ignored")
        self.assertEqual(merged["min_rung"], lod.OPERATIONAL)
        self.assertTrue(merged["requires_live_attestation"])
        self.assertTrue(merged["requires_auto_trigger"], "an entry can never remove a commission")
        self.assertEqual(merged["probe"], "some-probe")


class ProbeCommissioningTests(unittest.TestCase):
    """Governed probe identity, the REAL live probe, and its committed evidence."""

    def test_probe_is_registered_in_the_register(self) -> None:
        self.assertIn(H.probe_live_attestation_kernel, H.PROBES)
        self.assertEqual(H._probe_pid(H.probe_live_attestation_kernel), "live-attestation-kernel")
        self.assertEqual(H._PROBE_MAP["live attestation kernel"], "live-attestation-kernel")

    def test_probe_runs_the_real_machinery_and_works(self) -> None:
        result = H.probe_live_attestation_kernel(REPO_ROOT)
        self.assertEqual(result.id, "live-attestation-kernel")
        self.assertEqual(result.status, H.WORKING, result.detail)
        # Both legs really ran: the signed attestation verified AND the
        # tampered copy was denied (a documentation check could say neither).
        self.assertIn("throwaway attestation signed by the real key and verified", result.detail)
        self.assertIn("tampered copy denied", result.detail)
        self.assertIn("anchor active+committed-clean", result.detail)

    def test_first_probe_attributed_evidence_is_committed_for_both_ids(self) -> None:
        for identity, path in (("live-attestation-kernel", KERNEL_EVIDENCE),
                               ("retrieval-index", RETRIEVAL_EVIDENCE)):
            with self.subTest(identity=identity):
                self.assertTrue(path.is_file(), f"missing committed evidence for {identity}")
                declarations = la._probe_declarations(REPO_ROOT, identity)
                sources = {d["source"] for d in declarations}
                self.assertIn(
                    path.relative_to(REPO_ROOT).as_posix(), sources,
                    f"_probe_declarations must resolve {identity} to its committed evidence file",
                )

    def test_kernel_evidence_records_the_real_probe_observation(self) -> None:
        data = _read(KERNEL_EVIDENCE)
        self.assertEqual(data["schema"], "cosmos.live-probe-evidence/1")
        self.assertEqual(data["capability_id"], "live-attestation-kernel")
        self.assertEqual(data["probe"], {"identity": "live-attestation-kernel", "version": "1.0.0"})
        self.assertEqual(data["probe_identity"], "live-attestation-kernel")
        self.assertEqual(str(data["status"]).upper(), "PASS")
        self.assertEqual(str(data["result"]).upper(), "PASS")
        self.assertEqual(data["register_status"], H.WORKING)
        self.assertEqual(data["register_rung"], "operational")
        self.assertRegex(str(data["observed_at"]), r"T\d\d:")
        self.assertRegex(str(data["source"]["register_head"]), HEX40)
        self.assertRegex(str(data["source"]["anchor_sha256"]), HEX64,
                         "the trust anchor must be hash-bound in the evidence")
        self.assertIn("tampered copy denied", data["detail"])
        self.assertIn("sha256:", data["detail"], "the anchor digest must be recorded (hash-bound)")
        self.assertEqual(data["work_unit"], "LC1.12")

    def test_retrieval_evidence_records_a_fresh_index_observation(self) -> None:
        data = _read(RETRIEVAL_EVIDENCE)
        self.assertEqual(data["schema"], "cosmos.live-probe-evidence/1")
        self.assertEqual(data["capability_id"], "retrieval-index")
        self.assertEqual(data["probe"], {"identity": "retrieval-index", "version": "1.0.0"})
        self.assertEqual(data["probe_identity"], "retrieval-index")
        self.assertEqual(str(data["status"]).upper(), "PASS")
        self.assertEqual(str(data["result"]).upper(), "PASS")
        self.assertEqual(data["register_status"], H.WORKING)
        self.assertEqual(data["register_rung"], "operational")
        self.assertRegex(str(data["source"]["register_head"]), HEX40)
        self.assertRegex(str(data["source"]["index_sha256"]), HEX64,
                         "the observed index must be hash-bound")
        detail = str(data["detail"])
        self.assertIn("fresh", detail, "the recorded observation must be a fresh index")
        self.assertIn("backend=", detail)
        # "proven dense model": the dense path is separately proven live by the
        # register's own semantic-embeddings probe observation, recorded here.
        dense = data["source"]["dense_probe"]
        self.assertEqual(dense["id"], "semantic-embeddings")
        self.assertEqual(dense["status"], "WORKING")
        self.assertIn("loadable", dense["detail"])
        self.assertEqual(data["work_unit"], "LC1.22")


class F3IdentitySubstitutionTests(unittest.TestCase):
    """Wrong capability/probe identity still fails F3 (identity substitution)."""

    def probe_reason(self, capability_id: str, identity: str, evidence: str) -> str | None:
        anchor = la.load_trust_anchor(REPO_ROOT)
        attestation = {
            "probe": {"identity": identity, "version": "1.0.0"},
            "capability_id": capability_id,
            "observed_live_result": {"evidence": evidence},
        }
        return la._probe_reason(REPO_ROOT, attestation, anchor)

    def assertDenied(self, capability_id: str, identity: str, *fragments: str) -> str:
        reason = self.probe_reason(capability_id, identity, "docs/CAPABILITIES.md")
        self.assertIsNotNone(reason, f"probe {identity!r} for {capability_id!r} must be denied")
        for fragment in fragments:
            self.assertIn(fragment, reason)
        return reason

    def test_register_aggregator_identity_is_not_a_substitute_for_the_kernel(self) -> None:
        self.assertDenied(
            "live-attestation-kernel", "capability-assurance-register",
            "does not match the probe declared by the completion contract",
            "'live-attestation-kernel'", "'capability-assurance-register'",
        )

    def test_register_aggregator_identity_is_not_a_substitute_for_retrieval(self) -> None:
        self.assertDenied(
            "retrieval-index", "capability-assurance-register",
            "does not match the probe declared by the completion contract",
            "'retrieval-index'",
        )

    def test_cross_capability_probe_identity_is_denied(self) -> None:
        self.assertDenied(
            "live-attestation-kernel", "retrieval-index",
            "does not match the probe declared by the completion contract",
        )

    def test_unknown_probe_identity_is_denied(self) -> None:
        self.assertDenied(
            "retrieval-index", "not-registered-anywhere",
            "does not match the probe declared by the completion contract",
        )

    def test_correctly_attributed_probe_resolves(self) -> None:
        for capability_id, evidence in (
            ("live-attestation-kernel", KERNEL_EVIDENCE),
            ("retrieval-index", RETRIEVAL_EVIDENCE),
        ):
            with self.subTest(capability_id=capability_id):
                reason = self.probe_reason(
                    capability_id, capability_id, evidence.relative_to(REPO_ROOT).as_posix())
                self.assertIsNone(reason, reason)


if __name__ == "__main__":
    unittest.main()
