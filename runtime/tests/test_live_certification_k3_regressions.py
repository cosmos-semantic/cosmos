"""LC1.13/LC1.15 — K3 regression suite: the certification path itself (worker K3).

Focused regressions for the findings routed to the K3 lane after V1's
independent adversarial proof (LC1.15) and V2's verification addendum — every
test runs against the REAL kernel modules (K1 ``cosmos_levels_of_done``, K2
``cosmos_live_attestation``, K3 ``cosmos_obligations``, K4
``cosmos_cert_invalidation``) with no stubs:

* **F2** — the K1 contract governs auto-trigger: when
  ``completion_requirements(capability)["requires_auto_trigger"]`` commissions
  automatic action, an attestation that declares "not required" is DENIED
  (never the signer's self-declaration), and a real K2 proof grants.
* **F4** — ``certify()`` consults K4's ``is_stale`` with LIVE observations
  (head, host via ``observe_host()``, probe) before any operational grant;
  after a durable K4 reopen for host drift, re-certifying with the identical
  pre-invalidation attestation is DENIED with the stored K4 reason, while a
  freshly re-attested binding may grant again; an unavailable K4 module fails
  closed.
* **D6** — a pathless dependency with no live observation is stale by
  construction: ``dependency-unverifiable`` ⇒ DENIED (K4 fail-closed).
* **F5** — replay-time, read-only receipt re-validation feeding the durable
  reopen pass: for EVERY CERTIFIED closure (R1: declared-only work-units
  included, not just claimed-done sources) a missing, digest-inconsistent or
  non-PASS cited receipt projects as NOT certified and ``plan_sync``
  durably reopens it; genuine declared-only certifications (durable receipt
  written by ``certify()``) still project CERTIFIED, and a valid claimed-done
  certification keeps a clean plan.
* **reopen()** — the public durable reopen API (D7): chain-valid REOPENED
  append, unknown ids refused, idempotent double-reopen, and wave derivation
  flips back to active.

Discipline: every fixture is a throwaway git repository in a private temp
directory with its own Ed25519 key dir and its own ledger; the real
repository, its ledger, attestations, receipts and anchor are read-only for
this suite. Producers never self-certify; tests never write the real ledger.

    python -m unittest runtime.tests.test_live_certification_k3_regressions -v
"""
from __future__ import annotations

import json
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import tools.cosmos_live_attestation as la
import tools.cosmos_levels_of_done as lod
from tools import cosmos_obligations as obl
from tools.cosmos_check_runner import seal_receipt

OID = "OBL-PROGRAM-W1a.07"
CAP_DEMO = "capability:demo-wiring"            # operational, no auto-trigger contract
CAP_AUTO = "capability:cosmos-check-runner"    # K1 commissions auto-trigger
MISSING_RECEIPT = "chk-" + "0" * 20

TRACKER_DONE = "# Tracker\n\n- [x] W1a.07 Demo capability live activation\n"


def utc() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _git(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


class RegressionBase(unittest.TestCase):
    """Minimal honest world: sources claim done, a bound PASS receipt, a
    committed trust anchor, a work-unit commit — the kernel attacked on F2/F4/D6/F5."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="cosmos-lc113-reg-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = base / "repo"
        self.key_dir = base / "keys"
        self.root.mkdir()

        _git(self.root, "-c", "init.defaultBranch=main", "init", "-q")
        _git(self.root, "config", "user.name", "LC1.13 K3 Fixture")
        _git(self.root, "config", "user.email", "k3-fixture@example.invalid")
        _git(self.root, "config", "commit.gpgsign", "false")
        (self.root / ".no-hooks").mkdir()
        _git(self.root, "config", "core.hooksPath", ".no-hooks")

        self.write(str(obl.SOURCES_RELATIVE), json.dumps({
            "schema": obl.SOURCES_SCHEMA,
            "sources": [
                {"namespace": "PROGRAM", "path": "docs/TRACKER.md", "extractors": ["checkbox"]},
            ],
        }))
        self.write("docs/TRACKER.md", TRACKER_DONE)
        self.write("config/app.json", '{"mode": "live"}\n')
        self.write("deps/lib.txt", "lib-v1\n")
        self.write("evidence/probe.json", '{"status": "PASS", "probe": "cosmos.live-probe/lc1.13"}\n')
        self.write("tools/demo.py", "def main():\n    return 'live'\n")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "fixture base")

        la.init_trust_anchor(self.root, key_dir=self.key_dir)
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "register live-attestation trust anchor")

        self.write("tools/demo.py", "def main():\n    return 'live'\n\n\ndef activate():\n    return True\n")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "wire demo capability\n\nWork-Unit: W1a.07")
        self.work_commit = _git(self.root, "rev-parse", "HEAD")

        obl.sync(self.root)
        self.receipt_id = self._write_receipt(self.work_commit)

    # -- helpers ------------------------------------------------------------
    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def _tree_of(self, commit: str) -> str:
        return _git(self.root, "rev-parse", f"{commit}^{{tree}}")

    def _write_receipt(self, commit: str, *, gate_verdict: str = "PASS") -> str:
        sealed = seal_receipt({
            "schema": "cosmos.check-receipt/1",
            "runner_version": "1.0.0",
            "target": {"commit": commit, "tree": self._tree_of(commit), "includes_uncommitted": False},
            "checks": [{"id": "unit-tests", "required": True,
                        "verdict": "PASS" if gate_verdict == "PASS" else "FAIL",
                        "failing_tests": []}],
            "verdict": "PASS" if gate_verdict == "PASS" else "FAIL",
            "gate_verdict": gate_verdict,
        })
        directory = self.root / obl.RECEIPTS_RELATIVE
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{sealed['receipt_id']}.json").write_text(json.dumps(sealed), encoding="utf-8")
        return sealed["receipt_id"]

    def signed_attestation(
        self,
        *,
        capability: str = CAP_DEMO,
        commit: str | None = None,
        entry_point: str = "tools/demo.py:main",
        bound_paths=("config/app.json",),
        dependency_paths=("deps/lib.txt",),
        dependencies: tuple = (),
        evidence: str = "evidence/probe.json",
        auto_trigger_required: bool = False,
        auto_trigger_proof: dict | None = None,
        produced_at: str | None = None,
        extra_body: dict | None = None,
        key_dir: Path | None = None,
    ) -> dict:
        """An honest K2-signed attestation, completed for the K3 contract
        (``level`` hand-added and re-signed with the real machine-local key,
        exactly as any producer holding that key does)."""
        attestation = la.create_attestation(
            self.root,
            capability_id=capability,
            obligation_id=OID,
            work_unit="W1a.07",
            integration_entry_point=entry_point,
            probe={"identity": "cosmos.live-probe/lc1.13", "version": "1.0.0"},
            observed_live_result={
                "status": "PASS",
                "summary": "live probe observed real consumption on the execution path",
                "observed_at": utc(),
                "evidence": evidence,
            },
            bound_paths=list(bound_paths),
            dependency_paths=list(dependency_paths),
            dependencies=list(dependencies),
            auto_trigger_required=auto_trigger_required,
            auto_trigger_proof=auto_trigger_proof,
            commit=commit,
            produced_at=produced_at,
            key_dir=key_dir or self.key_dir,
        )
        body = {k: v for k, v in attestation.items()
                if k not in ("signature", "attestation_digest", "attestation_id")}
        body["level"] = "operational"
        if extra_body:
            body.update(extra_body)
        return la.sign_attestation(body, key_dir=key_dir or self.key_dir)

    def install(self, attestation: dict, obligation_id: str = OID) -> Path:
        path = self.root / obl.ATTESTATIONS_RELATIVE / f"{obligation_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(attestation, indent=2, sort_keys=True), encoding="utf-8")
        return path

    def certify_now(self, capability: str | None = CAP_DEMO) -> dict:
        return obl.certify(self.root, OID, self.receipt_id, capability_id=capability)

    def certified_events(self) -> list[dict]:
        return [e for e in obl.read_events(self.root)
                if e.get("event") == "CERTIFIED" and e.get("obligation_id") == OID]

    def assert_denied(self, *fragments: str, capability: str | None = CAP_DEMO,
                      side_effects: bool = True) -> str:
        with self.assertRaises(obl.ObligationError) as ctx:
            obl.certify(self.root, OID, self.receipt_id, capability_id=capability)
        message = str(ctx.exception)
        self.assertIn("CERTIFICATION DENIED:", message)
        for fragment in fragments:
            self.assertIn(fragment, message, f"reason {message!r} lacks {fragment!r}")
        if side_effects:
            self.assertEqual(self.certified_events(), [], "denial must append no CERTIFIED event")
            self.assertNotEqual(obl.load_registry(self.root)[OID].state, obl.CERTIFIED)
            self.assertFalse(
                (self.root / obl.DURABLE_RECEIPTS_RELATIVE / f"{self.receipt_id}.json").exists(),
                "denial must not persist a durable certification receipt",
            )
        return message

    def install_forged_closure(self, receipt_id: str, receipt_digest: str) -> None:
        """Chain-consistent manual CERTIFIED event on the fixture ledger only."""
        obl._append_events(self.root, [{
            "event": "CERTIFIED", "ts": utc(), "obligation_id": OID,
            "evidence": {"type": "check-receipt", "receipt_id": receipt_id,
                         "receipt_digest": receipt_digest, "gate_verdict": "PASS",
                         "note": "forged fixture event"},
        }])
        self.assertTrue(obl.verify_ledger(self.root)["chain_valid"])


# ---------------------------------------------------------------------------
# F2 — the K1 contract governs auto-trigger, never the attestation's claim
# ---------------------------------------------------------------------------


class F2ContractGovernsAutoTriggerTests(RegressionBase):
    def test_contract_required_but_attestation_declares_not_required_is_denied(self) -> None:
        requirements = lod.completion_requirements(CAP_AUTO)
        self.assertTrue(requirements["requires_auto_trigger"],
                        "the K1 contract commissions this capability to act automatically")
        # Honest K2-dialect attestation that simply never produced a proof:
        self.install(self.signed_attestation(capability=CAP_AUTO))
        self.assert_denied(
            "capability 'capability:cosmos-check-runner' requires auto-trigger proof but the "
            "attestation declares it not required (fail-closed)",
            capability=CAP_AUTO,
        )
        self.assertEqual(self.certified_events(), [],
                         "no CERTIFIED event, and therefore never auto_trigger_proven: true")

    def test_contract_required_with_real_k2_proof_is_granted(self) -> None:
        proof = {"trigger": "check-runner", "observed_at": utc(), "evidence": "chk-auto-trigger"}
        self.install(self.signed_attestation(
            capability=CAP_AUTO, auto_trigger_required=True, auto_trigger_proof=proof,
        ))
        result = self.certify_now(capability=CAP_AUTO)
        self.assertEqual(result["state"], obl.CERTIFIED)
        self.assertTrue(result["evidence"]["live_attestation"]["auto_trigger_proven"])
        self.assertEqual(len(self.certified_events()), 1)


# ---------------------------------------------------------------------------
# F4 — certify() consults K4 with live observations; stale never (re-)grants
# ---------------------------------------------------------------------------


class F4StaleRecertificationTests(RegressionBase):
    def observed_probe(self) -> dict:
        return {"probe": {"identity": "cosmos.live-probe/lc1.13", "version": "1.0.0"}}

    def test_recertification_after_host_drift_reopen_is_denied_with_the_k4_reason(self) -> None:
        import tools.cosmos_cert_invalidation as ci

        self.install(self.signed_attestation())
        self.certify_now()  # first grant: bound state congruent
        observed = {**self.observed_probe(), "host": {"harness_version": "9.9.9-stale"}}
        decision = ci.reopen_decision(self.root, OID, observed=observed)
        self.assertIs(decision["reopen"], True)
        self.assertTrue(decision["reason"].startswith("dependency 'host': "), decision["reason"])
        # durable reopen through the public API (chain stays valid)
        result = obl.reopen(self.root, OID, decision["reason"])
        self.assertTrue(result["reopened"])
        self.assertTrue(obl.verify_ledger(self.root)["chain_valid"])
        self.assertNotEqual(obl.load_registry(self.root)[OID].state, obl.CERTIFIED)

        # The IDENTICAL stale attestation must not re-granted — denied with the K4 reason.
        message = self.assert_denied(
            "CERTIFICATION DENIED: dependency 'host': host version changed",
            "9.9.9-stale",
            side_effects=False,  # the ORIGINAL grant's side effects remain; no new ones
        )
        self.assertEqual(len(self.certified_events()), 1, "only the original grant remains")
        self.assertNotEqual(obl.load_registry(self.root)[OID].state, obl.CERTIFIED)

    def test_fresh_reattestation_after_reopen_may_grant_again(self) -> None:
        import tools.cosmos_cert_invalidation as ci

        self.install(self.signed_attestation())
        self.certify_now()
        observed = {**self.observed_probe(), "host": {"harness_version": "9.9.9-stale"}}
        decision = ci.reopen_decision(self.root, OID, observed=observed)
        obl.reopen(self.root, OID, decision["reason"])

        # A NEW attestation, re-signed AFTER the reopen with the world
        # congruent again, clears the invalidation — the gate blocks stale
        # evidence, not the obligation.
        fresh = self.signed_attestation(produced_at=utc())
        self.install(fresh)
        result = self.certify_now()
        self.assertEqual(result["state"], obl.CERTIFIED)
        self.assertEqual(len(self.certified_events()), 2)

    def test_invalidation_kernel_unavailable_fails_closed(self) -> None:
        self.install(self.signed_attestation())
        with mock.patch.dict(sys.modules, {"tools.cosmos_cert_invalidation": None}):
            self.assert_denied("certification invalidation kernel unavailable", "fail-closed")

    def test_pathless_dependency_without_observation_is_denied(self) -> None:
        # D6: a declared dependency with NO repository path cannot be observed
        # live on the certification path — K4 must fail closed, K3 must deny.
        self.install(self.signed_attestation(
            dependency_paths=(),
            dependencies=({"name": "external-lib", "sha256": "sha256:" + "a" * 64},),
        ))
        self.assert_denied("no live observation was supplied")


# ---------------------------------------------------------------------------
# F5 — read-only receipt re-validation at projection time feeds the reopen pass
# ---------------------------------------------------------------------------


class F5ClosureEvidenceRevalidationTests(RegressionBase):
    def test_forged_closure_missing_receipt_projects_not_certified_and_reopens(self) -> None:
        self.install_forged_closure(MISSING_RECEIPT, "sha256:" + "0" * 64)
        # sources claim done, but the cited receipt does not exist anywhere
        registry = obl.load_registry(self.root)
        self.assertNotEqual(registry[OID].state, obl.CERTIFIED)
        self.assertEqual(registry[OID].state, obl.CLAIMED_UNCERTIFIED)
        summary = obl.status(self.root)
        self.assertEqual(summary["by_state"][obl.CERTIFIED], 0)

        pending, _ = obl.plan_sync(self.root)
        reopens = [e for e in pending
                   if e["event"] == "REOPENED" and e.get("obligation_id") == OID]
        self.assertEqual(len(reopens), 1)
        self.assertIn("closure evidence inadmissible", reopens[0]["reason"])
        self.assertIn("does not exist", reopens[0]["reason"])

        # durable repair through sync: closure reclaimed, ledger chain valid
        obl.sync(self.root)
        self.assertTrue(obl.verify_ledger(self.root)["chain_valid"])
        registry = obl.load_registry(self.root)
        self.assertIsNone(registry[OID].closure)
        self.assertNotEqual(registry[OID].state, obl.CERTIFIED)

    def test_forged_closure_with_wrong_digest_projects_not_certified(self) -> None:
        # a REAL receipt exists, but the forged event lies about its digest
        self.install_forged_closure(self.receipt_id, "sha256:" + "f" * 64)
        registry = obl.load_registry(self.root)
        self.assertNotEqual(registry[OID].state, obl.CERTIFIED)
        pending, _ = obl.plan_sync(self.root)
        reopens = [e for e in pending
                   if e["event"] == "REOPENED" and e.get("obligation_id") == OID]
        self.assertEqual(len(reopens), 1)
        self.assertIn("digest does not match", reopens[0]["reason"])

    def test_forged_closure_citing_gate_fail_receipt_projects_not_certified(self) -> None:
        failing = self._write_receipt(self.work_commit, gate_verdict="FAIL")
        self.install_forged_closure(failing, None)
        registry = obl.load_registry(self.root)
        self.assertNotEqual(registry[OID].state, obl.CERTIFIED)
        pending, _ = obl.plan_sync(self.root)
        reopens = [e for e in pending
                   if e["event"] == "REOPENED" and e.get("obligation_id") == OID]
        self.assertEqual(len(reopens), 1)
        self.assertIn("gate verdict is 'FAIL', not PASS", reopens[0]["reason"])

    def test_valid_certification_still_projects_certified_with_clean_plan(self) -> None:
        self.install(self.signed_attestation())
        result = self.certify_now()
        self.assertEqual(result["state"], obl.CERTIFIED)
        registry = obl.load_registry(self.root)
        self.assertEqual(registry[OID].state, obl.CERTIFIED)
        self.assertIs(registry[OID].evidence_admissible, True)
        pending, missing = obl.plan_sync(self.root)
        self.assertEqual([e for e in pending if e.get("obligation_id") == OID], [],
                         "an admissible certification must not be reopened by the plan")

    def test_declared_only_forged_closure_not_projected_and_wave_reblocks(self) -> None:
        """R1: a chain-consistent forged CERTIFIED closure on a DECLARED-ONLY
        work-unit (the LC1.x plan-bullet class) must not project as valid,
        must be durably reopened by plan_sync, and must re-block the wave
        gate — receipt truth is enforced at projection time for every
        CERTIFIED closure, declared-only sources included."""
        root = self.root
        sources = {"schema": obl.SOURCES_SCHEMA, "sources": [
            {"namespace": "LAUNCH", "path": "docs/PLAN.md", "extractors": ["work-unit-bullet"]},
        ]}
        (root / str(obl.SOURCES_RELATIVE)).write_text(json.dumps(sources), encoding="utf-8")
        self.write("docs/PLAN.md",
                   "- **LC1.1** — remediate stage one\n- **LC2.1** — stage two work\n")
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", "plan fixture")
        obl.sync(root)
        oid = "OBL-LAUNCH-LC1.1"
        self.assertEqual(obl.load_registry(root)[oid].state, obl.OPEN)
        # forged, chain-consistent CERTIFIED citing a receipt that exists nowhere
        obl._append_events(root, [{
            "event": "CERTIFIED", "ts": utc(), "obligation_id": oid,
            "evidence": {"type": "check-receipt", "receipt_id": MISSING_RECEIPT,
                         "receipt_digest": "sha256:" + "0" * 64, "gate_verdict": "PASS"},
        }])
        self.assertTrue(obl.verify_ledger(root)["chain_valid"])
        # projection: never CERTIFIED
        registry = obl.load_registry(root)
        self.assertNotEqual(registry[oid].state, obl.CERTIFIED)
        self.assertEqual(registry[oid].state, obl.OPEN)
        # plan: durable reopen with the evidence reason
        pending, _ = obl.plan_sync(root)
        reopens = [e for e in pending
                   if e["event"] == "REOPENED" and e.get("obligation_id") == oid]
        self.assertEqual(len(reopens), 1)
        self.assertIn("closure evidence inadmissible", reopens[0]["reason"])
        self.assertIn("does not exist", reopens[0]["reason"])
        # wave gate: LC1 stays active (LC1.1 unresolved) and LC2 activation re-blocked
        derived = obl.derive_waves(root)
        self.assertEqual(derived["active_wave"], "LC1")
        violation = obl.wave_binding_violation(
            root, message="stage two\n\nWork-Unit: LC2.1",
            changed_paths=["tools/x.py"],
        )
        self.assertIsNotNone(violation,
                             "a forged certification must not unblock the LC2 wave gate")
        # durable repair through sync
        obl.sync(root)
        self.assertTrue(obl.verify_ledger(root)["chain_valid"])
        registry = obl.load_registry(root)
        self.assertIsNone(registry[oid].closure)
        self.assertEqual(registry[oid].state, obl.OPEN)

    def test_declared_only_legitimate_certification_still_projects_certified(self) -> None:
        """Control (non-vacuous): a GENUINE declared-only certification —
        granted through certify(), which writes the durable receipt — must
        keep projecting CERTIFIED after R1; only receipts that fail truth
        re-validation are rejected."""
        root = self.root
        sources = {"schema": obl.SOURCES_SCHEMA, "sources": [
            {"namespace": "LAUNCH", "path": "docs/PLAN.md", "extractors": ["work-unit-bullet"]},
        ]}
        (root / str(obl.SOURCES_RELATIVE)).write_text(json.dumps(sources), encoding="utf-8")
        self.write("docs/PLAN.md", "- **LC9.1** — regression wave task\n")
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", "plan fixture")
        obl.sync(root)
        oid = "OBL-LAUNCH-LC9.1"
        self.assertEqual(obl.load_registry(root)[oid].state, obl.OPEN)
        # a docs-only work-unit commit (on a non-cited file, so citations stay
        # stable); receipt-gated declared path (LC0.3)
        self.write("docs/notes.md", "wave notes\n")
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", "update plan\n\nWork-Unit: LC9.1")
        commit = _git(root, "rev-parse", "HEAD")
        sealed = seal_receipt({
            "schema": "cosmos.check-receipt/1", "runner_version": "1.0.0",
            "target": {"commit": commit, "tree": self._tree_of(commit), "includes_uncommitted": False},
            "checks": [{"id": "unit-tests", "required": True, "verdict": "PASS", "failing_tests": []}],
            "verdict": "PASS", "gate_verdict": "PASS",
        })
        directory = root / obl.RECEIPTS_RELATIVE
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{sealed['receipt_id']}.json").write_text(json.dumps(sealed), encoding="utf-8")
        result = obl.certify(root, oid, sealed["receipt_id"])
        self.assertEqual(result["state"], obl.CERTIFIED)
        # projection: admissible evidence keeps the closure valid, plan stays clean
        registry = obl.load_registry(root)
        self.assertEqual(registry[oid].state, obl.CERTIFIED)
        self.assertIs(registry[oid].evidence_admissible, True)
        pending, _ = obl.plan_sync(root)
        self.assertEqual([e for e in pending
                          if e["event"] == "REOPENED" and e.get("obligation_id") == oid], [],
                         "a genuine declared-only certification must not be reopened")
        derived = obl.derive_waves(root)
        self.assertNotIn("LC9.1", derived["waves"]["9"]["unresolved"])


# ---------------------------------------------------------------------------
# reopen() — the public durable reopen path (D7) and its projection effects
# ---------------------------------------------------------------------------


class ReopenApiTests(RegressionBase):
    def test_reopen_appends_chain_valid_event_and_clears_closure(self) -> None:
        self.install(self.signed_attestation())
        self.certify_now()
        events_before = len(obl.read_events(self.root))
        result = obl.reopen(self.root, OID, "dependency 'host': host version changed (regression)")
        self.assertTrue(result["reopened"])
        self.assertEqual(result["event"], "REOPENED")
        self.assertEqual(result["state"], obl.CLAIMED_UNCERTIFIED)
        events = obl.read_events(self.root)
        self.assertEqual(len(events), events_before + 1)
        last = events[-1]
        self.assertEqual(last["event"], "REOPENED")
        self.assertEqual(last["obligation_id"], OID)
        self.assertEqual(last["reason"], "dependency 'host': host version changed (regression)")
        self.assertTrue(obl.verify_ledger(self.root)["chain_valid"], "reopen must extend the hash chain")
        # replay: closure cleared, never presented as CERTIFIED
        registry = obl.load_registry(self.root)
        self.assertIsNone(registry[OID].closure)
        self.assertNotEqual(registry[OID].state, obl.CERTIFIED)

    def test_reopen_refuses_unknown_ids_and_empty_reasons(self) -> None:
        with self.assertRaises(obl.ObligationError) as ctx:
            obl.reopen(self.root, "OBL-PROGRAM-DOES-NOT-EXIST", "some reason")
        self.assertIn("unknown obligation", str(ctx.exception))
        with self.assertRaises(obl.ObligationError) as ctx:
            obl.reopen(self.root, OID, "   ")
        self.assertIn("non-empty reason", str(ctx.exception))
        self.assertEqual(obl.read_events(self.root)[-1]["event"] != "REOPENED", True)

    def test_double_reopen_is_idempotent(self) -> None:
        self.install(self.signed_attestation())
        self.certify_now()
        first = obl.reopen(self.root, OID, "dependency 'probe': probe version changed (regression)")
        self.assertTrue(first["reopened"])
        events_after_first = len(obl.read_events(self.root))
        second = obl.reopen(self.root, OID, "dependency 'probe': probe version changed (regression)")
        self.assertFalse(second["reopened"])
        self.assertEqual(second["state"], obl.CLAIMED_UNCERTIFIED)
        self.assertIn("already open", second["detail"])
        self.assertEqual(len(obl.read_events(self.root)), events_after_first,
                         "a second reopen of an open obligation appends nothing")
        self.assertTrue(obl.verify_ledger(self.root)["chain_valid"])


class ReopenWaveDerivationTests(unittest.TestCase):
    """reopen() flips wave derivation back to active (LC0.6 spine)."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="cosmos-lc113-wave-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "repo"
        self.root.mkdir()
        _git(self.root, "-c", "init.defaultBranch=main", "init", "-q")
        _git(self.root, "config", "user.name", "LC1.13 Wave Fixture")
        _git(self.root, "config", "user.email", "k3-fixture@example.invalid")
        _git(self.root, "config", "commit.gpgsign", "false")
        (self.root / ".no-hooks").mkdir()
        _git(self.root, "config", "core.hooksPath", ".no-hooks")
        sources = self.root / obl.SOURCES_RELATIVE
        sources.parent.mkdir(parents=True, exist_ok=True)
        sources.write_text(json.dumps({
            "schema": obl.SOURCES_SCHEMA,
            "sources": [{"namespace": "LAUNCH", "path": "docs/PLAN.md",
                         "extractors": ["work-unit-bullet"]}],
        }), encoding="utf-8")
        plan = self.root / "docs" / "PLAN.md"
        plan.parent.mkdir(parents=True, exist_ok=True)
        plan.write_text("- **LC9.1** — regression wave task\n", encoding="utf-8")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "wave fixture")
        obl.sync(self.root)
        # a fully valid cited receipt so the closure is projection-admissible
        commit = _git(self.root, "rev-parse", "HEAD")
        tree = _git(self.root, "rev-parse", f"{commit}^{{tree}}")
        sealed = seal_receipt({
            "schema": "cosmos.check-receipt/1", "runner_version": "1.0.0",
            "target": {"commit": commit, "tree": tree, "includes_uncommitted": False},
            "checks": [{"id": "unit-tests", "required": True, "verdict": "PASS", "failing_tests": []}],
            "verdict": "PASS", "gate_verdict": "PASS",
        })
        directory = self.root / obl.RECEIPTS_RELATIVE
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{sealed['receipt_id']}.json").write_text(json.dumps(sealed), encoding="utf-8")
        obl._append_events(self.root, [{
            "event": "CERTIFIED", "ts": utc(), "obligation_id": "OBL-LAUNCH-LC9.1",
            "evidence": {"type": "check-receipt", "receipt_id": sealed["receipt_id"],
                         "receipt_digest": sealed["receipt_digest"], "gate_verdict": "PASS"},
        }])
        self.oid = "OBL-LAUNCH-LC9.1"

    def test_reopen_flips_wave_derivation_back_to_active(self) -> None:
        # certified projection: wave 9 resolved, no active wave
        registry = obl.load_registry(self.root)
        self.assertEqual(registry[self.oid].state, obl.CERTIFIED)
        before = obl.derive_waves(self.root)
        self.assertEqual(before["waves"]["9"]["unresolved"], [])
        self.assertIsNone(before["active_wave"])

        result = obl.reopen(
            self.root, self.oid,
            "dependency 'host': host version changed: simulated drift (regression)",
        )
        self.assertTrue(result["reopened"])
        self.assertEqual(result["state"], obl.OPEN, "replay must show the reopened obligation OPEN")
        self.assertTrue(obl.verify_ledger(self.root)["chain_valid"])

        # replay: OPEN, closure cleared
        registry = obl.load_registry(self.root)
        self.assertEqual(registry[self.oid].state, obl.OPEN)
        self.assertIsNone(registry[self.oid].closure)
        # wave derivation flips back: LC9.1 unresolved, LC9 active again
        after = obl.derive_waves(self.root)
        self.assertEqual(after["waves"]["9"]["unresolved"], ["LC9.1"])
        self.assertEqual(after["active_wave"], "LC9")

        # double-reopen stays safe: no extra event, chain still valid
        events_before = len(obl.read_events(self.root))
        again = obl.reopen(self.root, self.oid, "repeat reopen must be a no-op")
        self.assertFalse(again["reopened"])
        self.assertEqual(len(obl.read_events(self.root)), events_before)
        self.assertTrue(obl.verify_ledger(self.root)["chain_valid"])


if __name__ == "__main__":
    unittest.main()
