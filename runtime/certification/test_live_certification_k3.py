"""LC1.13 — live-proof enforcement of certify()/auto_certify() (worker K3).

DEC-2026-0927-01 "Live Means Live": the single certification path must be
technically unable to certify an operational/capability claim that is not
actually live. These tests prove BOTH directions of the kernel gate:

* **deny-paths run against the real modules** — the K1 work-kind classifier
  is unavailable in the seed tree (capability/operational claims then fail
  closed) and the K2 live-attestation skeleton denies everything;
* **allow-paths use injected fakes** for the K1/K2 interfaces exactly as
  contracted (``classify_work_kind`` / ``completion_requirements`` /
  ``rank``; ``verify_attestation`` / ``load_trust_anchor`` /
  ``freshness_ok``), so a granted certification is only ever proven under a
  fully satisfied contract — never by the real kernel granting one.

Proven at minimum: denial when the live attestation is missing, invalid,
bound to the wrong commit or tree, stale, or lacking required auto-trigger
proof; allowance when every condition holds; and auto_certify() denying the
same way with no bypass. Purely artifact/documentation certification keeps
its pre-LC1.13 semantics (byte-for-byte evidence shape).

These tests only unit-test the functions in throwaway git fixtures; they
never certify this repository's own work (producers never self-certify).
"""
from __future__ import annotations

import json
from tools import cosmos_proc as subprocess
import sys
import tempfile
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from tools import cosmos_obligations as obl
from tools.cosmos_check_runner import seal_receipt
from tools.cosmos_levels_of_done import rank as _ladder_rank

CAPABILITY = "cap:lc1.13:demo"
DEFAULT_REQUIREMENTS: dict = {
    "requires_live_attestation": True,
    "requires_auto_trigger": True,
    "support_scope": ["cursor", "zed"],
    "min_level": "OPERATIONAL",
}
ARTIFACT_EVIDENCE_KEYS = {
    "type", "receipt_id", "receipt_digest", "commit", "gate_verdict",
    "work_unit_commits", "durable_copy", "assurance",
}


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
        check=True, capture_output=True, text=True, encoding="utf-8", timeout=60,
    ).stdout.strip()


def _tree_of(root: Path, commit: str) -> str:
    return _git(root, "rev-parse", f"{commit}^{{tree}}")


# --------------------------------------------------------------------- K1 fakes


def fake_levels(kind: str = "operational", requirements: dict | None = None,
                classify_error: Exception | None = None) -> types.ModuleType:
    """Injected stand-in for tools.cosmos_levels_of_done (worker K1)."""
    module = types.ModuleType("tools.cosmos_levels_of_done")

    def classify(changed_paths=None, capability_id=None):  # noqa: ANN001
        if classify_error is not None:
            raise classify_error
        return kind

    module.classify_work_kind = classify
    module.completion_requirements = (
        lambda capability_id: dict(requirements) if requirements is not None else dict(DEFAULT_REQUIREMENTS)
    )
    module.rank = _ladder_rank
    return module


@contextmanager
def classifier_unavailable():
    """Force the fail-closed fallback deterministically: the classifier
    attribute exists-but-is-unusable (works whether or not K1 has landed)."""
    import tools.cosmos_levels_of_done as lod

    with mock.patch.object(lod, "classify_work_kind", None, create=True):
        yield


@contextmanager
def kernel_stubs(levels: types.ModuleType | None = None,
                 live: types.ModuleType | None = None,
                 invalidation: types.ModuleType | None = None) -> None:
    """Inject K1/K2/K4 stand-ins. The invalidation kernel (K4) defaults to a
    congruent fake so allow-paths are proven under a fully satisfied contract
    (LC1.15 F4); pass an explicit module to shape its verdict."""
    modules: dict = {}
    if levels is not None:
        modules["tools.cosmos_levels_of_done"] = levels
    if live is not None:
        modules["tools.cosmos_live_attestation"] = live
    modules["tools.cosmos_cert_invalidation"] = invalidation or fake_invalidation()
    with mock.patch.dict(sys.modules, modules):
        yield


# --------------------------------------------------------------------- K2 fakes


def fake_live(verify: bool = True, fresh: bool = True, anchor: bool = True,
              reason: str = "kernel rejected the forged payload") -> types.ModuleType:
    """Injected stand-in for tools.cosmos_live_attestation (worker K2)."""
    module = types.ModuleType("tools.cosmos_live_attestation")
    module.load_trust_anchor = lambda root: {"schema": "cosmos.live-attestation/1", "activated": anchor}
    module.verify_attestation = lambda root, attestation: (verify, "verified" if verify else reason)
    module.freshness_ok = lambda attestation, now=None: fresh
    return module


# --------------------------------------------------------------------- K4 fakes


def fake_invalidation(stale: bool = False, reasons: list[str] | None = None) -> types.ModuleType:
    """Injected stand-in for tools.cosmos_cert_invalidation (worker K4).

    Congruent by default; records every ``is_stale`` consultation in
    ``module.calls`` so tests can prove certify() actually consults K4.
    """
    module = types.ModuleType("tools.cosmos_cert_invalidation")
    module.calls: list = []

    def is_stale(root, obligation_id, attestation=None, receipt=None, *, observed=None, now=None):  # noqa: ANN001
        module.calls.append({"root": root, "obligation_id": obligation_id, "observed": observed})
        return (True, list(reasons or ["dependency 'fixture': stale (fake)"])) if stale else (False, [])

    module.is_stale = is_stale
    module.observe_host = lambda: {
        "identity": "host-fixture0000000", "platform": "test",
        "harness": "unittest", "harness_version": "1.0.0",
    }
    module.validate_bound_state = lambda *args, **kwargs: []
    module.reopen_decision = lambda *args, **kwargs: {"reopen": False, "reason": "no changed or failed dependency"}
    return module


# ------------------------------------------------------------------- fixtures


class LiveCertificationBase(unittest.TestCase):
    """Temp git project with one claimed-done documentation obligation."""

    OID = "OBL-PROGRAM-W1a.07"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-lc113-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.write(
            str(obl.SOURCES_RELATIVE),
            json.dumps({"schema": obl.SOURCES_SCHEMA, "sources": [
                {"namespace": "PROGRAM", "path": "docs/TRACKER.md", "extractors": ["checkbox"]},
            ]}),
        )
        self.write("docs/TRACKER.md", "# Tracker\n\n- [x] W1a.07 Evidence tool hardened\n")
        _git(self.root, "init", "-q")
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-q", "-m", "harden evidence doc\n\nWork-Unit: W1a.07")
        self.doc_commit = _git(self.root, "rev-parse", "HEAD")
        obl.sync(self.root)

    # -- helpers ------------------------------------------------------------
    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def receipt(self, commit: str, **overrides) -> str:
        body = {
            "schema": "cosmos.check-receipt/1", "runner_version": "1.0.0",
            "target": {"commit": commit, "tree": _tree_of(self.root, commit),
                       "includes_uncommitted": False},
            "checks": [], "verdict": "PASS", "gate_verdict": "PASS",
        }
        body.update(overrides)
        sealed = seal_receipt(body)
        directory = self.root / obl.RECEIPTS_RELATIVE
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{sealed['receipt_id']}.json").write_text(json.dumps(sealed), encoding="utf-8")
        return sealed["receipt_id"]

    def commit_impl(self) -> str:
        """A work-unit commit that changes implementation (operational surface)."""
        self.write("tools/fake_activation.py", "def activate():\n    return True\n")
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-q", "-m", "activate capability\n\nWork-Unit: W1a.07")
        return _git(self.root, "rev-parse", "HEAD")

    def attestation_path(self, obligation_id: str | None = None) -> Path:
        return self.root / obl.ATTESTATIONS_RELATIVE / f"{obligation_id or self.OID}.json"

    def write_attestation(self, bound_commit: str, **overrides) -> dict:
        attestation = {
            "schema": "cosmos.live-attestation/1",
            "obligation_id": self.OID,
            "capability_id": CAPABILITY,
            "commit": bound_commit,
            "tree": _tree_of(self.root, bound_commit),
            "level": "operational",
            "probe": {"identity": "cosmos.probe/lc1.13", "version": "1.0.0"},
            "support_scope": {"cursor": {"status": "PASS"}, "zed": {"status": "PASS"}},
            "auto_trigger_proof": {"status": "PASS", "rule": "activation gate"},
            "produced_at": "2026-09-27T00:00:00Z",
        }
        attestation.update(overrides)
        path = self.attestation_path()  # always this obligation's file; binding lives in content
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(attestation, indent=2, sort_keys=True), encoding="utf-8")
        return attestation

    def certified_events(self) -> list[dict]:
        return [e for e in obl.read_events(self.root) if e.get("event") == "CERTIFIED"]

    def assertDenied(self, exc: Exception, *fragments: str) -> None:
        message = str(exc)
        self.assertIn("CERTIFICATION DENIED:", message)
        for fragment in fragments:
            self.assertIn(fragment, message)

    def assert_operational_denied(self, fragments, *, requirements: dict | None = None,
                                  attestation_overrides: dict | None = None,
                                  receipt_overrides: dict | None = None,
                                  invalidation: types.ModuleType | None = None,
                                  live_kwargs: dict | None = None) -> None:
        commit = self.commit_impl()
        receipt = self.receipt(commit, **(receipt_overrides or {}))
        self.write_attestation(commit, **(attestation_overrides or {}))
        with kernel_stubs(levels=fake_levels(requirements=requirements),
                          live=fake_live(**(live_kwargs or {})), invalidation=invalidation):
            with self.assertRaises(obl.ObligationError) as ctx:
                obl.certify(self.root, self.OID, receipt)
        self.assertDenied(ctx.exception, *fragments)
        self.assertEqual(self.certified_events(), [], "denial must append no CERTIFIED event")


# ------------------------------------------------- deny paths against REAL modules


class RealKernelFallbackTests(LiveCertificationBase):
    """K1 classifier unavailable + K2 skeleton: capability/operational claims
    must be denied; documentation certification keeps today's semantics."""

    def test_implementation_claim_denied_when_classifier_unavailable(self) -> None:
        commit = self.commit_impl()
        receipt = self.receipt(commit)
        with classifier_unavailable():
            with self.assertRaises(obl.ObligationError) as ctx:
                obl.certify(self.root, self.OID, receipt)
        self.assertDenied(ctx.exception, "work-kind classifier unavailable", "fail-closed")
        # Denial leaves no certification side effect at all.
        self.assertEqual(self.certified_events(), [])
        self.assertNotEqual(obl.load_registry(self.root)[self.OID].state, obl.CERTIFIED)
        self.assertFalse((self.root / obl.DURABLE_RECEIPTS_RELATIVE / f"{receipt}.json").exists())

    def test_capability_claim_denied_when_classifier_unavailable(self) -> None:
        with classifier_unavailable():
            with self.assertRaises(obl.ObligationError) as ctx:
                obl.certify(self.root, self.OID, self.receipt(self.doc_commit),
                            capability_id="cap:declared")
        self.assertDenied(ctx.exception, "capability claim", "classifier unavailable")

    def test_documentation_certification_semantics_unchanged(self) -> None:
        with classifier_unavailable():
            result = obl.certify(self.root, self.OID, self.receipt(self.doc_commit))
        self.assertEqual(result["state"], obl.CERTIFIED)
        self.assertEqual(set(result["evidence"]), ARTIFACT_EVIDENCE_KEYS,
                         "artifact-path evidence must stay byte-for-byte unchanged")
        self.assertEqual(obl.load_registry(self.root)[self.OID].state, obl.CERTIFIED)

    def test_auto_certify_denies_implementation_claim_the_same_way(self) -> None:
        receipt = self.receipt(self.commit_impl())
        with classifier_unavailable():
            result = obl.auto_certify(self.root, receipt)
        self.assertEqual(result["certified"], [])
        skipped = next(s for s in result["skipped"] if s["obligation_id"] == self.OID)
        self.assertDenied(Exception(skipped["reason"]), "CERTIFICATION DENIED")
        self.assertNotEqual(obl.load_registry(self.root)[self.OID].state, obl.CERTIFIED)

    def test_real_live_attestation_skeleton_denies_a_complete_claim(self) -> None:
        """K2 seed module: anchor unactivated + verify always False ⇒ deny."""
        commit = self.commit_impl()
        receipt = self.receipt(commit)
        self.write_attestation(commit)  # perfectly congruent, but kernel not activated
        with kernel_stubs(levels=fake_levels()):
            with self.assertRaises(obl.ObligationError) as ctx:
                obl.certify(self.root, self.OID, receipt)
        self.assertDenied(ctx.exception, "fail-closed")
        self.assertNotEqual(obl.load_registry(self.root)[self.OID].state, obl.CERTIFIED)

    def test_kernel_import_failure_fails_closed(self) -> None:
        commit = self.commit_impl()
        receipt = self.receipt(commit)
        self.write_attestation(commit)
        with kernel_stubs(levels=fake_levels(), live=None), \
                mock.patch.dict(sys.modules, {"tools.cosmos_live_attestation": None}):
            with self.assertRaises(obl.ObligationError) as ctx:
                obl.certify(self.root, self.OID, receipt)
        self.assertDenied(ctx.exception, "live attestation kernel unavailable")


# ---------------------------------------------------- enforcement with injected fakes


class LiveProofGateTests(LiveCertificationBase):
    """Every LC1.13 condition, proven individually, against injected fakes."""

    def certify_operational(self, requirements: dict | None = None, *,
                            invalidation: types.ModuleType | None = None, **live_kwargs) -> dict:
        commit = self.commit_impl()
        receipt = self.receipt(commit)
        self.write_attestation(commit)
        with kernel_stubs(levels=fake_levels(requirements=requirements),
                          live=fake_live(**live_kwargs), invalidation=invalidation):
            return obl.certify(self.root, self.OID, receipt)

    # -- allow ---------------------------------------------------------------
    def test_allow_when_every_condition_holds(self) -> None:
        result = self.certify_operational()
        self.assertEqual(result["state"], obl.CERTIFIED)
        live = result["evidence"]["live_attestation"]
        self.assertEqual(live["capability_id"], CAPABILITY)
        self.assertEqual(live["level"], "operational")
        self.assertEqual(live["support_scope"], ["cursor", "zed"])
        self.assertTrue(live["auto_trigger_proven"])
        self.assertEqual(obl.load_registry(self.root)[self.OID].state, obl.CERTIFIED)

    def test_artifact_verdict_from_classifier_keeps_artifact_semantics(self) -> None:
        # K1 classifies the implementation commit as artifact work: no
        # attestation needed, evidence shape unchanged.
        commit = self.commit_impl()
        receipt = self.receipt(commit)
        with kernel_stubs(levels=fake_levels(kind="artifact"), live=None), \
                mock.patch.dict(sys.modules, {"tools.cosmos_live_attestation": None}):
            result = obl.certify(self.root, self.OID, receipt)
        self.assertEqual(result["state"], obl.CERTIFIED)
        self.assertEqual(set(result["evidence"]), ARTIFACT_EVIDENCE_KEYS)

    def test_no_auto_trigger_required_needs_no_proof(self) -> None:
        requirements = dict(DEFAULT_REQUIREMENTS, requires_auto_trigger=False)
        commit = self.commit_impl()
        receipt = self.receipt(commit)
        self.write_attestation(commit, auto_trigger_proof=None)
        with kernel_stubs(levels=fake_levels(requirements=requirements), live=fake_live()):
            result = obl.certify(self.root, self.OID, receipt)
        self.assertEqual(result["state"], obl.CERTIFIED)

    # -- denial: attestation missing / invalid / stale ------------------------
    def test_attestation_missing_is_denied(self) -> None:
        commit = self.commit_impl()
        receipt = self.receipt(commit)  # no attestation file written
        with kernel_stubs(levels=fake_levels(), live=fake_live()):
            with self.assertRaises(obl.ObligationError) as ctx:
                obl.certify(self.root, self.OID, receipt)
        self.assertDenied(ctx.exception, "live attestation missing")

    def test_attestation_invalid_is_denied(self) -> None:
        self.assert_operational_denied(
            ("live attestation invalid", "forged payload"),
            live_kwargs={"verify": False, "reason": "forged payload"},
        )

    def test_stale_attestation_is_denied(self) -> None:
        self.assert_operational_denied(("stale", "freshness"), live_kwargs={"fresh": False})

    def test_unactivated_trust_anchor_is_denied(self) -> None:
        self.assert_operational_denied(("trust anchor", "not activated"),
                                       live_kwargs={"anchor": False})

    # -- denial: congruence ---------------------------------------------------
    def test_wrong_commit_is_denied(self) -> None:
        self.assert_operational_denied(("is not the receipt's bound commit",),
                                       attestation_overrides={"commit": "f" * 40})

    def test_wrong_tree_is_denied(self) -> None:
        self.assert_operational_denied(("is not the receipt's bound tree",),
                                       attestation_overrides={"tree": "e" * 40})

    def test_missing_congruence_fields_are_denied(self) -> None:
        self.assert_operational_denied(("is not the receipt's bound commit",),
                                       attestation_overrides={"commit": None})

    def test_receipt_declaring_a_foreign_tree_is_denied(self) -> None:
        commit = self.commit_impl()
        receipt = self.receipt(commit, target={"commit": commit, "tree": "d" * 40,
                                               "includes_uncommitted": False})
        self.write_attestation(commit)
        with kernel_stubs(levels=fake_levels(), live=fake_live()):
            with self.assertRaises(obl.ObligationError) as ctx:
                obl.certify(self.root, self.OID, receipt)
        self.assertDenied(ctx.exception, "receipt declares tree")

    # -- denial: wrong binding ------------------------------------------------
    def test_attestation_for_another_obligation_is_denied(self) -> None:
        self.assert_operational_denied(("binds obligation",),
                                       attestation_overrides={"obligation_id": "OBL-OTHER-X"})

    def test_attestation_without_capability_id_is_denied(self) -> None:
        self.assert_operational_denied(("does not declare a capability id",),
                                       attestation_overrides={"capability_id": None})

    def test_attestation_capability_mismatch_is_denied(self) -> None:
        commit = self.commit_impl()
        receipt = self.receipt(commit)
        self.write_attestation(commit)
        with kernel_stubs(levels=fake_levels(), live=fake_live()):
            with self.assertRaises(obl.ObligationError) as ctx:
                obl.certify(self.root, self.OID, receipt, capability_id="cap:declared-other")
        self.assertDenied(ctx.exception, "does not match declared capability")

    # -- denial: evidence level ----------------------------------------------
    def test_level_below_required_minimum_is_denied(self) -> None:
        self.assert_operational_denied(("below required", "operational"),
                                       attestation_overrides={"level": "implemented"})

    def test_missing_evidence_level_is_denied(self) -> None:
        self.assert_operational_denied(("no evidence level",),
                                       attestation_overrides={"level": None})

    # -- denial: auto-trigger proof ------------------------------------------
    def test_missing_auto_trigger_proof_is_denied(self) -> None:
        self.assert_operational_denied(("auto-trigger proof missing",),
                                       attestation_overrides={"auto_trigger_proof": None})

    def test_empty_auto_trigger_proof_is_denied(self) -> None:
        self.assert_operational_denied(("auto-trigger proof missing",),
                                       attestation_overrides={"auto_trigger_proof": {}})

    def test_attestation_denying_required_auto_trigger_is_denied(self) -> None:
        self.assert_operational_denied(("declares it not required",),
                                       attestation_overrides={"auto_trigger_required": False})

    def test_declaration_envelope_as_proof_is_denied(self) -> None:
        # {required: true, proof: ...} is a declaration envelope, not proof
        # content: after unwrapping there must be actual proof left (LC1.15 F2).
        self.assert_operational_denied(
            ("auto-trigger proof missing",),
            attestation_overrides={
                "auto_trigger_proof": None,
                "auto_trigger": {"required": True, "proof": {"required": True}},
            },
        )

    # -- denial: support scope ------------------------------------------------
    def test_incomplete_support_scope_is_denied(self) -> None:
        self.assert_operational_denied(("support scope member 'zed'",),
                                       attestation_overrides={
                                           "support_scope": {"cursor": {"status": "PASS"}},
                                       })

    def test_unproven_support_scope_member_is_denied(self) -> None:
        self.assert_operational_denied(("not proven",),
                                       attestation_overrides={
                                           "support_scope": {"cursor": {"status": "PASS"},
                                                             "zed": {"status": "FAIL"}},
                                       })

    def test_unsupported_scope_member_is_denied(self) -> None:
        self.assert_operational_denied(("unsupported member 'trae'",),
                                       attestation_overrides={
                                           "support_scope": {"cursor": {"status": "PASS"},
                                                             "zed": {"status": "PASS"},
                                                             "trae": {"status": "PASS"}},
                                       })

    def test_bare_scope_member_name_without_evidence_is_denied(self) -> None:
        self.assert_operational_denied(("not proven",),
                                       attestation_overrides={"support_scope": ["cursor", "zed"]})

    # -- denial: contract / classifier plumbing -------------------------------
    def test_requirements_contract_unavailable_is_denied(self) -> None:
        commit = self.commit_impl()
        receipt = self.receipt(commit)
        self.write_attestation(commit)
        levels = fake_levels()
        del levels.completion_requirements  # classifier present, contract absent
        with kernel_stubs(levels=levels, live=fake_live()):
            with self.assertRaises(obl.ObligationError) as ctx:
                obl.certify(self.root, self.OID, receipt)
        self.assertDenied(ctx.exception, "completion-requirements contract unavailable")

    def test_requirements_disabling_live_attestation_are_denied(self) -> None:
        self.assert_operational_denied(
            ("disable live attestation", "fail-closed"),
            requirements=dict(DEFAULT_REQUIREMENTS, requires_live_attestation=False),
        )

    def test_classifier_exception_is_denied(self) -> None:
        receipt = self.receipt(self.commit_impl())
        with kernel_stubs(levels=fake_levels(classify_error=RuntimeError("boom")), live=None):
            with self.assertRaises(obl.ObligationError) as ctx:
                obl.certify(self.root, self.OID, receipt)
        self.assertDenied(ctx.exception, "work-kind classification failed", "boom")

    def test_classifier_unknown_verdict_is_denied(self) -> None:
        receipt = self.receipt(self.commit_impl())
        with kernel_stubs(levels=fake_levels(kind="probably-operational"), live=None):
            with self.assertRaises(obl.ObligationError) as ctx:
                obl.certify(self.root, self.OID, receipt)
        self.assertDenied(ctx.exception, "probably-operational", "expected 'artifact' or 'operational'")


# --------------------------------- K4 invalidation gate: stale never (re-)grants


class InvalidationGateTests(LiveCertificationBase):
    """LC1.15 F4: certify() consults the invalidation kernel (K4) BEFORE every
    operational grant — stale means CERTIFICATION DENIED with the K4 reason,
    an unavailable K4 module fails closed, and the consultation actually
    happens (recorded by the fake)."""

    def test_staleness_check_is_consulted_before_a_grant(self) -> None:
        commit = self.commit_impl()
        receipt = self.receipt(commit)
        self.write_attestation(commit)
        gate = fake_invalidation()
        with kernel_stubs(levels=fake_levels(), live=fake_live(), invalidation=gate):
            result = obl.certify(self.root, self.OID, receipt)
        self.assertEqual(result["state"], obl.CERTIFIED)
        self.assertEqual(len(gate.calls), 1, "certify() must consult K4 is_stale before granting")
        observed = gate.calls[0]["observed"]
        self.assertIn("host", observed, "live host observation must be supplied")
        self.assertIn("head", observed, "live head observation must be supplied")
        self.assertIn("probe", observed, "probe observation must be supplied")

    def test_stale_bound_state_is_denied_with_the_k4_reason(self) -> None:
        self.assert_operational_denied(
            ("dependency 'host'", "host version changed"),
            invalidation=fake_invalidation(stale=True, reasons=[
                "dependency 'host': host version changed: attestation binds "
                "host.harness_version='1.0.0' but observed harness_version='9.9.9-stale'",
            ]),
        )

    def test_invalidation_kernel_unavailable_is_denied(self) -> None:
        commit = self.commit_impl()
        receipt = self.receipt(commit)
        self.write_attestation(commit)
        with kernel_stubs(levels=fake_levels(), live=fake_live()), \
                mock.patch.dict(sys.modules, {"tools.cosmos_cert_invalidation": None}):
            with self.assertRaises(obl.ObligationError) as ctx:
                obl.certify(self.root, self.OID, receipt)
        self.assertDenied(ctx.exception, "certification invalidation kernel unavailable", "fail-closed")
        self.assertEqual(self.certified_events(), [], "denial must append no CERTIFIED event")
        self.assertNotEqual(obl.load_registry(self.root)[self.OID].state, obl.CERTIFIED)

    def test_auto_certify_runs_the_same_invalidation_gate(self) -> None:
        commit = self.commit_impl()
        receipt = self.receipt(commit)
        self.write_attestation(commit)
        gate = fake_invalidation(stale=True, reasons=["dependency 'probe': probe version changed (fake)"])
        with kernel_stubs(levels=fake_levels(), live=fake_live(), invalidation=gate):
            result = obl.auto_certify(self.root, receipt)
        self.assertEqual(result["certified"], [], "auto_certify must not bypass the K4 gate")
        skipped = next(s for s in result["skipped"] if s["obligation_id"] == self.OID)
        self.assertDenied(Exception(skipped["reason"]), "probe version changed")
        self.assertEqual(len(gate.calls), 1)


# ------------------------------------------------- auto_certify: same gate, no bypass


class AutoCertifyGateTests(LiveCertificationBase):
    """auto_certify delegates to certify: identical enforcement, no bypass."""

    def test_auto_certifies_operational_work_when_all_conditions_hold(self) -> None:
        commit = self.commit_impl()
        receipt = self.receipt(commit)
        self.write_attestation(commit)
        with kernel_stubs(levels=fake_levels(), live=fake_live()):
            result = obl.auto_certify(self.root, receipt)
        self.assertEqual(result["certified"], [self.OID])
        self.assertEqual(obl.load_registry(self.root)[self.OID].state, obl.CERTIFIED)

    def test_auto_certify_denies_missing_attestation_the_same_way(self) -> None:
        receipt = self.receipt(self.commit_impl())  # no attestation file
        with kernel_stubs(levels=fake_levels(), live=fake_live()):
            result = obl.auto_certify(self.root, receipt)
        self.assertEqual(result["certified"], [])
        skipped = next(s for s in result["skipped"] if s["obligation_id"] == self.OID)
        self.assertDenied(Exception(skipped["reason"]), "live attestation missing")
        self.assertNotEqual(obl.load_registry(self.root)[self.OID].state, obl.CERTIFIED)

    def test_auto_certify_denies_stale_attestation(self) -> None:
        commit = self.commit_impl()
        receipt = self.receipt(commit)
        self.write_attestation(commit)
        with kernel_stubs(levels=fake_levels(), live=fake_live(fresh=False)):
            result = obl.auto_certify(self.root, receipt)
        self.assertEqual(result["certified"], [])
        skipped = next(s for s in result["skipped"] if s["obligation_id"] == self.OID)
        self.assertDenied(Exception(skipped["reason"]), "stale")
        self.assertNotEqual(obl.load_registry(self.root)[self.OID].state, obl.CERTIFIED)

    def test_auto_certify_has_no_bypass_for_missing_auto_trigger_proof(self) -> None:
        commit = self.commit_impl()
        receipt = self.receipt(commit)
        self.write_attestation(commit, auto_trigger_proof=None)
        with kernel_stubs(levels=fake_levels(), live=fake_live()):
            result = obl.auto_certify(self.root, receipt)
        self.assertEqual(result["certified"], [])
        skipped = next(s for s in result["skipped"] if s["obligation_id"] == self.OID)
        self.assertDenied(Exception(skipped["reason"]), "auto-trigger proof missing")


if __name__ == "__main__":
    unittest.main()
