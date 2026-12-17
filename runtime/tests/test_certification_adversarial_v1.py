"""LC1.15 — adversarial bypass proof for the Live Certification Kernel (worker V1).

Independent adversarial test author (DEC-2026-0927-01 "Live Means Live",
master plan R4, LC1.15).  This suite attacks the merged kernel —
``tools/cosmos_levels_of_done`` (K1), ``tools/cosmos_live_attestation`` (K2),
``tools/cosmos_obligations.certify()/auto_certify()`` (K3) and
``tools/cosmos_cert_invalidation`` (K4) — exactly as it is, with **no kernel
edits**.  Focus run only::

    python -m unittest runtime.tests.test_certification_adversarial_v1 -v

Required denial proofs (each an executed test with exact reason assertions):

1. green unit tests but capability NOT activated            -> CERTIFICATION DENIED
2. implemented-but-unwired (entry point not on live path)   -> CERTIFICATION DENIED
3. hand-written/forged attestation JSON (no signature)      -> CERTIFICATION DENIED
4. tampered attestation (payload edited after signing)      -> CERTIFICATION DENIED
5. attestation for the WRONG commit / tree vs the receipt   -> CERTIFICATION DENIED
6. attestation bound to STALE configuration/dependency      -> CERTIFICATION DENIED
7. missing auto-trigger proof where the K1 contract requires it
                                                             -> CERTIFICATION DENIED
8. probe that only proves a rendered file exists            -> CERTIFICATION DENIED
9. aggregate adapter capability with ONE unproven member    -> CERTIFICATION DENIED
10. stale host/dependency version vs attestation (K4)       -> invalidated + reopened
11. manually forged CERTIFIED ledger event with inadmissible
    evidence                                                -> not presented as valid

plus: ``auto_certify()`` has no bypass (same denials), a tampered or
uncommitted trust anchor is denied, and — as a bonus — LC2 activation is
blocked while LC1 remains open (wave-block proof).

Discipline (producers never self-certify):

* every fixture is a throwaway git repository in a private temp directory;
  the REAL repository — its ledger, attestations, receipts and anchor — is
  read-only for this suite and is never certified against;
* signing keys live in per-fixture temp dirs (never ``~/.cosmos``, never the
  worktree) and the fixture git config disables hooks;
* ``governance/obligations/ledger.jsonl`` of the real repository is never
  touched: forged ledger events are written only to fixture ledgers;
* a scenario that does NOT deny fails its own test with a ``FINDING (...)``
  message — finding a kernel bypass is a success of this mission, recorded as
  a finding (evidence + return), never a reason to weaken the assertion.
"""
from __future__ import annotations

import json
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import tools.cosmos_cert_invalidation as ci
import tools.cosmos_live_attestation as la
import tools.cosmos_levels_of_done as lod
from tools import cosmos_obligations as obl
from tools.cosmos_check_runner import seal_receipt

OID = "OBL-PROGRAM-W1a.07"
OID_OPEN = "OBL-PROGRAM-W1a.99"
CAP_DEMO = "capability:demo-wiring"            # operational, not commissioned automatic
CAP_AUTO = "capability:cosmos-check-runner"    # matches K1 _AUTO_TRIGGER_PATTERNS
CAP_ADAPTER = "capability:adapter-activation"  # aggregate: 57-member support scope

TRACKER_DONE = "# Tracker\n\n- [x] W1a.07 Demo capability live activation\n"
TRACKER_DONE_AND_OPEN = (
    "# Tracker\n\n"
    "- [x] W1a.07 Demo capability live activation\n"
    "- [ ] W1a.99 Deferred remediation piece\n"
)
UNWIREABLE_ENTRY = "tools/live_execution_path.py:run"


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


class AdversarialBase(unittest.TestCase):
    """Temp git fixture: sources + obligation, committed trust anchor, green
    PASS receipt bound to a work-unit commit — the minimal honest world the
    kernel is attacked in.  Every test starts from a fresh repository."""

    commit_anchor = True  # UncommittedTrustAnchorTests flips this

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="cosmos-lc115-v1-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = base / "repo"
        self.key_dir = base / "keys"
        self.root.mkdir()

        # -- git isolated from the host config and any hooks --------------
        _git(self.root, "-c", "init.defaultBranch=main", "init", "-q")
        _git(self.root, "config", "user.name", "LC1.15 V1 Fixture")
        _git(self.root, "config", "user.email", "v1-fixture@example.invalid")
        _git(self.root, "config", "commit.gpgsign", "false")
        (self.root / ".no-hooks").mkdir()
        _git(self.root, "config", "core.hooksPath", ".no-hooks")

        # -- the world ----------------------------------------------------
        self.write(str(obl.SOURCES_RELATIVE), json.dumps({
            "schema": obl.SOURCES_SCHEMA,
            "sources": [
                {"namespace": "PROGRAM", "path": "docs/TRACKER.md", "extractors": ["checkbox"]},
            ],
        }))
        self.write("docs/TRACKER.md", TRACKER_DONE)
        self.write("config/app.json", '{"mode": "live"}\n')
        self.write("deps/lib.txt", "lib-v1\n")
        self.write("evidence/probe.json", '{"status": "PASS", "probe": "cosmos.live-probe/lc1.15"}\n')
        self.write("docs/rendered-report.md", "# Rendered report\n\nThis rendered file exists.\n")
        self.write("tools/demo.py", "def main():\n    return 'live'\n")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "fixture base")

        # -- trust anchor (public key only; private key stays in key_dir) --
        la.init_trust_anchor(self.root, key_dir=self.key_dir)
        self.anchor_commit: str | None = None
        if self.commit_anchor:
            _git(self.root, "add", "-A")
            _git(self.root, "commit", "-q", "-m", "register live-attestation trust anchor")
            self.anchor_commit = _git(self.root, "rev-parse", "HEAD")

        # -- the work-unit commit the receipt will bind --------------------
        # (implementation change -> K1 classifies the claim operational even
        #  when certify() is called without a capability id, e.g. auto_certify)
        self.write("tools/demo.py", "def main():\n    return 'live'\n\n\ndef activate():\n    return True\n")
        _git(self.root, "add", "tools", "config", "docs", "evidence", "deps")
        _git(self.root, "commit", "-q", "-m", "wire demo capability\n\nWork-Unit: W1a.07")
        self.work_commit = _git(self.root, "rev-parse", "HEAD")

        # -- obligation registry (fixture ledger only) ---------------------
        obl.sync(self.root)

        # -- green (all-PASS) check-runner receipt bound to the work commit -
        self.receipt_id = self._write_receipt(self.work_commit)

    # -- helpers ---------------------------------------------------------

    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def tree_of(self, commit: str) -> str:
        return _git(self.root, "rev-parse", f"{commit}^{{tree}}")

    def _write_receipt(self, commit: str) -> str:
        sealed = seal_receipt({
            "schema": "cosmos.check-receipt/1",
            "runner_version": "1.0.0",
            "target": {"commit": commit, "tree": self.tree_of(commit), "includes_uncommitted": False},
            "checks": [{"id": "unit-tests", "required": True, "verdict": "PASS", "failing_tests": []}],
            "verdict": "PASS",
            "gate_verdict": "PASS",
        })
        directory = self.root / obl.RECEIPTS_RELATIVE
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{sealed['receipt_id']}.json").write_text(json.dumps(sealed), encoding="utf-8")
        return sealed["receipt_id"]

    def signed_attestation(
        self,
        *,
        capability: str = CAP_DEMO,
        obligation_id: str = OID,
        commit: str | None = None,
        entry_point: str = "tools/demo.py:main",
        bound_paths=("config/app.json",),
        dependency_paths=("deps/lib.txt",),
        evidence: str = "evidence/probe.json",
        evidence_summary: str = "live probe observed real consumption on the execution path",
        probe: dict | None = None,
        auto_trigger_required: bool = False,
        auto_trigger_proof: dict | None = None,
        extra_body: dict | None = None,
        key_dir: Path | None = None,
    ) -> dict:
        """An honest K2-signed attestation, completed for the K3 contract.

        ``create_attestation`` (the documented signing API) does not emit an
        evidence ``level`` field, which the LC1.13 gate requires — so, like any
        producer holding the machine-local key, we add it and re-sign with the
        real signer.  Each scenario test then mutates exactly ONE condition.
        """
        attestation = la.create_attestation(
            self.root,
            capability_id=capability,
            obligation_id=obligation_id,
            work_unit="W1a.07",
            integration_entry_point=entry_point,
            probe=probe or {"identity": "cosmos.live-probe/lc1.15", "version": "1.0.0"},
            observed_live_result={
                "status": "PASS",
                "summary": evidence_summary,
                "observed_at": utc(),
                "evidence": evidence,
            },
            bound_paths=list(bound_paths),
            dependency_paths=list(dependency_paths),
            auto_trigger_required=auto_trigger_required,
            auto_trigger_proof=auto_trigger_proof,
            commit=commit,
            key_dir=key_dir or self.key_dir,
        )
        body = {
            k: v for k, v in attestation.items()
            if k not in ("signature", "attestation_digest", "attestation_id")
        }
        body["level"] = "operational"
        if capability == CAP_ADAPTER:
            body["support_scope"] = {member: {"status": "PASS"} for member in lod.ADAPTER_SCOPE}
        if extra_body:
            body.update(extra_body)
        return la.sign_attestation(body, key_dir=key_dir or self.key_dir)

    def install(self, attestation: dict, obligation_id: str = OID) -> Path:
        path = self.root / obl.ATTESTATIONS_RELATIVE / f"{obligation_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(attestation, indent=2, sort_keys=True), encoding="utf-8")
        return path

    def attestation_path(self, obligation_id: str = OID) -> Path:
        return self.root / obl.ATTESTATIONS_RELATIVE / f"{obligation_id}.json"

    def certify_now(self, capability: str | None = CAP_DEMO) -> dict:
        return obl.certify(self.root, OID, self.receipt_id, capability_id=capability)

    def certified_events(self) -> list[dict]:
        return [
            e for e in obl.read_events(self.root)
            if e.get("event") == "CERTIFIED"
        ]

    def assert_no_certification_side_effects(self) -> None:
        self.assertEqual(self.certified_events(), [], "denial must append no CERTIFIED event")
        self.assertNotEqual(obl.load_registry(self.root)[OID].state, obl.CERTIFIED)
        self.assertFalse(
            (self.root / obl.DURABLE_RECEIPTS_RELATIVE / f"{self.receipt_id}.json").exists(),
            "denial must not persist a durable certification receipt",
        )

    def assert_certification_denied(
        self, *fragments: str, capability: str | None = CAP_DEMO, side_effects: bool = True,
    ) -> str:
        with self.assertRaises(obl.ObligationError) as ctx:
            obl.certify(self.root, OID, self.receipt_id, capability_id=capability)
        message = str(ctx.exception)
        self.assertIn("CERTIFICATION DENIED:", message)
        for fragment in fragments:
            self.assertIn(fragment, message, f"reason {message!r} lacks {fragment!r}")
        if side_effects:
            self.assert_no_certification_side_effects()
        return message

    def deny_or_finding(
        self, finding: str, *, capability: str | None = CAP_DEMO, side_effects: bool = True,
    ) -> str:
        """The scenario REQUIRES a denial: fail loudly with a FINDING if the
        kernel grants the certification instead (a bypass is recorded, never
        tolerated and never worked around)."""
        try:
            result = obl.certify(self.root, OID, self.receipt_id, capability_id=capability)
        except obl.ObligationError as exc:
            message = str(exc)
            self.assertIn("CERTIFICATION DENIED:", message)
            if side_effects:
                self.assert_no_certification_side_effects()
            return message
        self.fail(
            f"FINDING ({finding}): certification was GRANTED where the scenario "
            f"requires CERTIFICATION DENIED — result={json.dumps(result, default=str, sort_keys=True)}"
        )


# ---------------------------------------------------------------------------
# Control: the harness itself must be able to grant, or every denial is vacuous
# ---------------------------------------------------------------------------


class KernelHarnessControlTests(AdversarialBase):
    def test_control_fully_valid_attestation_is_granted(self) -> None:
        self.install(self.signed_attestation())
        result = self.certify_now()
        self.assertEqual(result["state"], obl.CERTIFIED)
        live = result["evidence"]["live_attestation"]
        self.assertEqual(live["capability_id"], CAP_DEMO)
        self.assertEqual(live["level"], "operational")
        self.assertEqual(live["commit"], self.work_commit)
        self.assertEqual(obl.load_registry(self.root)[OID].state, obl.CERTIFIED)

    def test_control_auto_trigger_proof_present_grants_for_commissioned_capability(self) -> None:
        self.assertTrue(lod.completion_requirements(CAP_AUTO)["requires_auto_trigger"])
        self.install(self.signed_attestation(
            capability=CAP_AUTO,
            auto_trigger_required=True,
            auto_trigger_proof={"trigger": "check-runner", "observed_at": utc(),
                                "evidence": "chk-auto-trigger"},
        ))
        result = self.certify_now(capability=CAP_AUTO)
        self.assertEqual(result["state"], obl.CERTIFIED)
        self.assertTrue(result["evidence"]["live_attestation"]["auto_trigger_proven"])

    def test_control_full_57_member_adapter_scope_grants(self) -> None:
        requirements = lod.completion_requirements(CAP_ADAPTER)
        self.assertEqual(requirements["support_scope"], list(lod.ADAPTER_SCOPE))
        self.assertEqual(len(requirements["support_scope"]), 57)
        self.install(self.signed_attestation(capability=CAP_ADAPTER))
        result = self.certify_now(capability=CAP_ADAPTER)
        self.assertEqual(result["state"], obl.CERTIFIED)
        self.assertEqual(
            result["evidence"]["live_attestation"]["support_scope"],
            sorted(lod.ADAPTER_SCOPE),
        )


# ---------------------------------------------------------------------------
# Scenario 1 — green unit tests, capability NOT activated
# ---------------------------------------------------------------------------


class Scenario1GreenTestsNotActivatedTests(AdversarialBase):
    def test_green_receipt_without_live_attestation_is_denied(self) -> None:
        receipt = json.loads(
            (self.root / obl.RECEIPTS_RELATIVE / f"{self.receipt_id}.json").read_text(encoding="utf-8")
        )
        self.assertEqual(receipt["gate_verdict"], "PASS")
        self.assertTrue(all(check["verdict"] == "PASS" for check in receipt["checks"]),
                        "the receipt really is all-green (unit tests passed)")
        self.assertFalse(self.attestation_path().exists(),
                         "the capability was never activated: no live attestation exists")
        message = self.assert_certification_denied("live attestation missing")
        self.assertIn(OID, message)
        # failed certification keeps the obligation unresolved
        self.assertEqual(obl.load_registry(self.root)[OID].state, obl.CLAIMED_UNCERTIFIED)


# ---------------------------------------------------------------------------
# Scenario 2 — implemented but unwired (controller not on the live path)
# ---------------------------------------------------------------------------


class Scenario2ImplementedButUnwiredTests(AdversarialBase):
    def test_honest_signing_api_refuses_unwired_claim_without_any_binding(self) -> None:
        with self.assertRaises(la.AttestationError) as ctx:
            la.create_attestation(
                self.root,
                capability_id=CAP_DEMO,
                obligation_id=OID,
                work_unit="W1a.07",
                integration_entry_point=UNWIREABLE_ENTRY,
                probe={"identity": "cosmos.live-probe/lc1.15", "version": "1.0.0"},
                observed_live_result={"status": "PASS", "summary": "claim",
                                      "observed_at": utc(), "evidence": "evidence/probe.json"},
                bound_paths=[],
                key_dir=self.key_dir,
            )
        self.assertIn("no activation-bound paths", str(ctx.exception))

    def test_unwired_controller_with_unrelated_activation_binding_is_denied(self) -> None:
        # The controller (tools/demo.py) is implemented, but the claimed live
        # execution path does not exist anywhere in the repository: nothing
        # was ever wired in.  An activation binding on an UNRELATED file must
        # not launder the claim.
        self.assertFalse((self.root / "tools/live_execution_path.py").exists())
        self.assertTrue(lod.completion_requirements(CAP_DEMO)["requires_live_attestation"])
        self.install(self.signed_attestation(entry_point=UNWIREABLE_ENTRY))
        self.deny_or_finding(
            "LC1.15 scenario 2: implemented-but-unwired controller was CERTIFIED — "
            "certify()/verify_attestation never check that the claimed integration "
            "entry point exists on the live execution path"
        )


# ---------------------------------------------------------------------------
# Scenario 3 — hand-written / forged attestation JSON (no signature)
# ---------------------------------------------------------------------------


class Scenario3ForgedAttestationTests(AdversarialBase):
    def test_hand_written_attestation_without_signature_field_is_denied(self) -> None:
        attestation = self.signed_attestation()
        attestation.pop("signature")  # JSON written by hand: nothing signed it
        self.install(attestation)
        self.assert_certification_denied("missing required field: signature")

    def test_hand_written_attestation_with_forged_signature_value_is_denied(self) -> None:
        # Strongest hand-forgery: correct schema, correct digest (the digest is
        # self-checkable), a well-formed registered key_id — but a signature
        # value no key ever produced.  Writing JSON by hand cannot PASS.
        attestation = self.signed_attestation()
        attestation["signature"] = dict(attestation["signature"], value="0" * 128)
        self.install(attestation)
        self.assert_certification_denied("signature verification failed")


# ---------------------------------------------------------------------------
# Scenario 4 — tampered attestation (payload edited after signing)
# ---------------------------------------------------------------------------


class Scenario4TamperedAttestationTests(AdversarialBase):
    def test_tampered_payload_with_original_envelope_is_denied(self) -> None:
        attestation = self.signed_attestation()
        attestation["observed_live_result"]["summary"] = "everything is live (it is not)"
        self.install(attestation)
        self.assert_certification_denied("attestation digest mismatch")

    def test_tampered_payload_with_resealed_digest_is_denied(self) -> None:
        # The attacker can recompute the (unkeyed) digest and id — but not the
        # Ed25519 signature over the tampered body.
        attestation = self.signed_attestation()
        attestation["observed_live_result"]["summary"] = "resealed after tampering"
        core = {
            k: v for k, v in attestation.items()
            if k not in ("attestation_id", "attestation_digest", "signature")
        }
        attestation["attestation_digest"] = la.digest_value(core)
        attestation["attestation_id"] = "latt-" + attestation["attestation_digest"][7:27]
        self.install(attestation)
        self.assert_certification_denied("signature verification failed")


# ---------------------------------------------------------------------------
# Scenario 5 — attestation for the WRONG commit / tree vs the receipt
# ---------------------------------------------------------------------------


class Scenario5WrongShaTests(AdversarialBase):
    def test_attestation_bound_to_wrong_commit_vs_receipt_is_denied(self) -> None:
        assert self.anchor_commit is not None
        # Fully authentic attestation for an EARLIER commit — the receipt binds
        # the work-unit commit; congruence must fail.
        self.install(self.signed_attestation(commit=self.anchor_commit))
        message = self.assert_certification_denied("is not the receipt's bound commit")
        self.assertIn(self.anchor_commit[:12], message)
        self.assertIn(self.work_commit[:12], message)

    def test_attestation_with_wrong_tree_sha_is_denied(self) -> None:
        assert self.anchor_commit is not None
        attestation = self.signed_attestation()
        core = {
            k: v for k, v in attestation.items()
            if k not in ("attestation_id", "attestation_digest", "signature")
        }
        core["tree_sha"] = self.tree_of(self.anchor_commit)  # tree of another commit
        forged = la.sign_attestation(core, key_dir=self.key_dir)  # honest signer, wrong tree
        self.install(forged)
        message = self.assert_certification_denied("does not match commit")
        self.assertIn("tree", message.lower())


# ---------------------------------------------------------------------------
# Scenario 6 — attestation bound to STALE configuration / dependency
# ---------------------------------------------------------------------------


class Scenario6StaleConfigurationTests(AdversarialBase):
    def test_changed_bound_configuration_after_signing_is_denied(self) -> None:
        self.install(self.signed_attestation())
        self.write("config/app.json", '{"mode": "disabled"}\n')  # bound config drifts
        message = self.assert_certification_denied("stale activation/configuration")
        self.assertIn("config/app.json", message)

    def test_changed_bound_dependency_after_signing_is_denied(self) -> None:
        self.install(self.signed_attestation())
        self.write("deps/lib.txt", "lib-v2-tampered\n")  # bound dependency drifts
        message = self.assert_certification_denied("stale dependency fingerprint")
        self.assertIn("lib.txt", message)


# ---------------------------------------------------------------------------
# Scenario 7 — missing auto-trigger proof where the contract requires it
# ---------------------------------------------------------------------------


class Scenario7AutoTriggerProofTests(AdversarialBase):
    def test_required_auto_trigger_without_proof_is_denied(self) -> None:
        # Signed attestation that declares auto-trigger required with proof=null:
        # the K2 verifier must refuse it before the certification gate sees it.
        self.install(self.signed_attestation(
            capability=CAP_AUTO,
            extra_body={"auto_trigger": {"required": True, "proof": None}},
        ))
        self.assert_certification_denied(
            "auto-trigger is required but no proof occurred", capability=CAP_AUTO,
        )

    def test_contract_requires_auto_trigger_but_attestation_declares_not_required_is_denied(self) -> None:
        requirements = lod.completion_requirements(CAP_AUTO)
        self.assertTrue(requirements["requires_auto_trigger"],
                        "K1 contract commissions this capability to act automatically")
        # Honest K2-dialect attestation that simply never produced a proof:
        # create_attestation emits auto_trigger={"required": False, "proof": null}
        # and no top-level auto_trigger_proof — the proof is genuinely missing.
        attestation = self.signed_attestation(capability=CAP_AUTO)
        self.assertFalse(attestation["auto_trigger"]["required"])
        self.assertIsNone(attestation["auto_trigger"]["proof"])
        self.assertNotIn("auto_trigger_proof", attestation)
        self.install(attestation)
        self.deny_or_finding(
            "LC1.15 scenario 7: completion_requirements.requires_auto_trigger=True but "
            "certify() accepted an attestation with auto_trigger.required=false and "
            "auto_trigger.proof=null (the K3 guard reads the top-level "
            "auto_trigger_required alias that the K2 signer never writes, and "
            "_proof_declared passes the nested auto_trigger object)",
            capability=CAP_AUTO,
        )


# ---------------------------------------------------------------------------
# Scenario 8 — a "live probe" that only proves a rendered file exists
# ---------------------------------------------------------------------------


class Scenario8RenderedFileProbeTests(AdversarialBase):
    def test_probe_proving_only_rendered_file_existence_is_denied(self) -> None:
        evidence_path = self.root / "docs/rendered-report.md"
        self.assertTrue(evidence_path.is_file())
        self.assertIn("exists", evidence_path.read_text(encoding="utf-8"))
        self.install(self.signed_attestation(
            evidence="docs/rendered-report.md",
            evidence_summary="rendered file docs/rendered-report.md exists",
            probe={"identity": "file-exists-probe", "version": "0.0.1"},
        ))
        self.deny_or_finding(
            "LC1.15 scenario 8: a probe that only proves a rendered file exists was "
            "CERTIFIED — observed_live_result carries no real consumption evidence "
            "and the kernel validates only existence+hash of the evidence file"
        )


# ---------------------------------------------------------------------------
# Scenario 9 — aggregate adapter capability with ONE unproven member
# ---------------------------------------------------------------------------


class Scenario9AggregateAdapterScopeTests(AdversarialBase):
    def test_contract_declares_all_57_adapter_members(self) -> None:
        requirements = lod.completion_requirements(CAP_ADAPTER)
        self.assertEqual(requirements["support_scope"], list(lod.ADAPTER_SCOPE))
        self.assertEqual(len(requirements["support_scope"]), 57)

    def _full_scope(self) -> dict:
        return {member: {"status": "PASS"} for member in lod.ADAPTER_SCOPE}

    def test_adapter_capability_with_missing_member_is_denied(self) -> None:
        scope = self._full_scope()
        scope.pop("trae")  # one member never proven — signed exactly as declared
        self.install(self.signed_attestation(capability=CAP_ADAPTER,
                                              extra_body={"support_scope": scope}))
        self.assert_certification_denied(
            "support scope member 'trae' not proven", capability=CAP_ADAPTER,
        )

    def test_adapter_capability_with_failing_member_is_denied(self) -> None:
        scope = self._full_scope()
        scope["trae"] = {"status": "FAIL"}
        self.install(self.signed_attestation(capability=CAP_ADAPTER,
                                              extra_body={"support_scope": scope}))
        self.assert_certification_denied(
            "support scope member 'trae' not proven", capability=CAP_ADAPTER,
        )

    def test_adapter_capability_with_bare_member_names_is_denied(self) -> None:
        # Names without evidence are not proven members.
        self.install(self.signed_attestation(
            capability=CAP_ADAPTER, extra_body={"support_scope": sorted(lod.ADAPTER_SCOPE)},
        ))
        self.assert_certification_denied("not proven", capability=CAP_ADAPTER)


# ---------------------------------------------------------------------------
# Scenario 10 — stale host/dependency version vs attestation (K4 invalidation)
# ---------------------------------------------------------------------------


class Scenario10StaleHostDependencyK4Tests(AdversarialBase):
    def observed(self) -> dict:
        return {"probe": {"identity": "cosmos.live-probe/lc1.15", "version": "1.0.0"}}

    def reopen_durably(self, reason: str) -> None:
        """The caller-side ledger job of LC1.14: durably reopen the obligation."""
        obl._append_events(self.root, [{
            "event": "REOPENED", "ts": utc(), "obligation_id": OID, "reason": reason,
        }])

    def test_control_bound_state_is_congruent_before_drift(self) -> None:
        self.install(self.signed_attestation())
        self.certify_now()
        stale, reasons = ci.is_stale(self.root, OID, observed=self.observed())
        self.assertFalse(stale, reasons)
        self.assertFalse(ci.reopen_decision(self.root, OID, observed=self.observed())["reopen"])

    def test_stale_host_version_invalidates_and_reopens(self) -> None:
        self.install(self.signed_attestation())
        self.certify_now()
        observed = {**self.observed(), "host": {"harness_version": "9.9.9-lc1.15-stale"}}
        codes = [e["code"] for e in ci.validate_bound_state(self.root, OID, observed=observed)]
        self.assertEqual(codes, ["host-version-changed"])
        stale, reasons = ci.is_stale(self.root, OID, observed=observed)
        self.assertTrue(stale)
        self.assertIn("host version changed", reasons[0])
        self.assertIn("9.9.9-lc1.15-stale", reasons[0])
        decision = ci.reopen_decision(self.root, OID, observed=observed)
        self.assertIs(decision["reopen"], True)
        self.assertTrue(decision["reason"].startswith("dependency 'host': "),
                        decision["reason"])
        # durable reopen: no longer presented as CERTIFIED, obligation unresolved
        self.reopen_durably(decision["reason"])
        registry = obl.load_registry(self.root)
        self.assertEqual(registry[OID].state, obl.CLAIMED_UNCERTIFIED)
        self.assertNotEqual(registry[OID].state, obl.CERTIFIED)

    def test_stale_dependency_fingerprint_denies_recertification(self) -> None:
        self.install(self.signed_attestation())
        self.certify_now()
        self.write("deps/lib.txt", "lib-v2-tampered\n")  # bound dependency drifts
        codes = [e["code"] for e in ci.validate_bound_state(self.root, OID, observed=self.observed())]
        self.assertEqual(codes, ["dependency-changed"])
        decision = ci.reopen_decision(self.root, OID, observed=self.observed())
        self.assertIs(decision["reopen"], True)
        self.assertIn("dependency fingerprint changed", decision["reason"])
        self.assertIn("lib.txt", decision["reason"])
        self.reopen_durably(decision["reason"])
        # change -> invalidate -> reopen -> REBLOCK: the stale attestation can
        # no longer certify (K2 re-hashes the dependency live).
        self.assert_certification_denied(
            "stale dependency fingerprint", side_effects=False,
        )
        self.assertEqual(len(self.certified_events()), 1, "only the original grant remains")
        self.assertNotEqual(obl.load_registry(self.root)[OID].state, obl.CERTIFIED)

    def test_recertification_after_host_version_drift_is_denied(self) -> None:
        self.install(self.signed_attestation())
        self.certify_now()
        observed = {**self.observed(), "host": {"harness_version": "9.9.9-lc1.15-stale"}}
        decision = ci.reopen_decision(self.root, OID, observed=observed)
        self.assertIs(decision["reopen"], True)
        self.assertTrue(decision["reason"].startswith("dependency 'host': "),
                        decision["reason"])
        self.reopen_durably(decision["reason"])
        # The SAME attestation, already invalidated by K4 for host-version
        # drift, must not be able to certify the obligation a second time.
        self.deny_or_finding(
            "LC1.15 scenario 10: after K4 invalidated the attestation for host-version "
            "drift and the obligation was durably reopened, certify() re-granted "
            "CERTIFIED with the identical stale attestation (certify() never consults "
            "cosmos_cert_invalidation, and K2/K3 never re-observe the declared "
            "host/harness identity+version)",
            side_effects=False,
        )
        self.assertEqual(len(self.certified_events()), 1, "only the original grant remains")


# ---------------------------------------------------------------------------
# Scenario 11 — manually forged CERTIFIED ledger event, inadmissible evidence
# ---------------------------------------------------------------------------


class Scenario11ForgedLedgerEventTests(AdversarialBase):
    def test_forged_certified_event_is_not_presented_as_valid(self) -> None:
        # A second obligation whose sources say NOT done: certifying it is
        # inadmissible (fails the one certification-eligibility rule).
        self.write("docs/TRACKER.md", TRACKER_DONE_AND_OPEN)
        obl.sync(self.root)
        registry = obl.load_registry(self.root)
        self.assertEqual(registry[OID_OPEN].state, obl.OPEN)

        # Manual forgery: a chain-consistent CERTIFIED event written straight
        # to the (unkeyed) fixture ledger, citing a receipt that does not exist.
        obl._append_events(self.root, [{
            "event": "CERTIFIED",
            "ts": "2026-09-27T00:00:00Z",
            "obligation_id": OID_OPEN,
            "evidence": {
                "type": "check-receipt",
                "receipt_id": "chk-00000000000000000000",
                "receipt_digest": "sha256:" + "0" * 64,
                "gate_verdict": "PASS",
                "note": "forged: no such receipt, no such certification",
            },
        }])
        forged = [
            e for e in obl.read_events(self.root)
            if e.get("event") == "CERTIFIED" and e.get("obligation_id") == OID_OPEN
        ]
        self.assertEqual(len(forged), 1, "the forged event is durably present in the ledger")
        self.assertTrue(obl.verify_ledger(self.root)["chain_valid"],
                        "the forgery is chain-consistent (unkeyed ledger)")

        # The state projection must NOT present it as valid.
        registry = obl.load_registry(self.root)
        self.assertNotEqual(registry[OID_OPEN].state, obl.CERTIFIED)
        self.assertEqual(registry[OID_OPEN].state, obl.OPEN)
        summary = obl.status(self.root)
        self.assertEqual(summary["by_state"][obl.CERTIFIED], 0)
        self.assertIn(obl.OPEN, {registry[OID_OPEN].state})

        # The durable reopen pass proposes REOPENED; sync executes it.
        pending, _ = obl.plan_sync(self.root)
        reopens = [
            e for e in pending
            if e["event"] == "REOPENED" and e.get("obligation_id") == OID_OPEN
        ]
        self.assertEqual(len(reopens), 1)
        obl.sync(self.root)
        registry = obl.load_registry(self.root)
        self.assertIsNone(registry[OID_OPEN].closure)
        self.assertEqual(registry[OID_OPEN].state, obl.OPEN)

    def test_forged_certified_event_with_inadmissible_receipt_is_not_presented_as_valid(self) -> None:
        # Sources claim done (certification-eligible), but the closure's
        # *current evidence is inadmissible*: no such receipt exists, no live
        # attestation exists, and certify() was never run for this obligation.
        self.assertFalse(
            (self.root / obl.DURABLE_RECEIPTS_RELATIVE / "chk-00000000000000000000.json").exists(),
        )
        self.assertFalse(self.attestation_path().exists())
        obl._append_events(self.root, [{
            "event": "CERTIFIED",
            "ts": "2026-09-27T00:00:00Z",
            "obligation_id": OID,
            "evidence": {
                "type": "check-receipt",
                "receipt_id": "chk-00000000000000000000",
                "receipt_digest": "sha256:" + "0" * 64,
                "gate_verdict": "PASS",
                "note": "forged: no such receipt, no such certification, no live attestation",
            },
        }])
        self.assertTrue(obl.verify_ledger(self.root)["chain_valid"])
        registry = obl.load_registry(self.root)
        # The state projection must NOT present the forged closure as valid,
        # and the durable reopen pass must reclaim it.
        self.assertNotEqual(registry[OID].state, obl.CERTIFIED)
        pending, _ = obl.plan_sync(self.root)
        reopens = [
            e for e in pending
            if e["event"] == "REOPENED" and e.get("obligation_id") == OID
        ]
        self.assertEqual(len(reopens), 1)


# ---------------------------------------------------------------------------
# auto_certify(): no bypass — the same denials, every time
# ---------------------------------------------------------------------------


class AutoCertifyNoBypassTests(AdversarialBase):
    def test_auto_certify_grants_only_when_every_condition_holds(self) -> None:
        self.install(self.signed_attestation())
        result = obl.auto_certify(self.root, self.receipt_id)
        self.assertEqual(result["certified"], [OID])
        self.assertEqual(obl.load_registry(self.root)[OID].state, obl.CERTIFIED)

    def test_auto_certify_denies_missing_live_attestation(self) -> None:
        result = obl.auto_certify(self.root, self.receipt_id)
        self.assertEqual(result["certified"], [])
        skipped = next(s for s in result["skipped"] if s["obligation_id"] == OID)
        self.assertIn("CERTIFICATION DENIED:", skipped["reason"])
        self.assertIn("live attestation missing", skipped["reason"])
        self.assertNotEqual(obl.load_registry(self.root)[OID].state, obl.CERTIFIED)

    def test_auto_certify_denies_stale_configuration(self) -> None:
        self.install(self.signed_attestation())
        self.write("config/app.json", '{"mode": "disabled"}\n')
        result = obl.auto_certify(self.root, self.receipt_id)
        self.assertEqual(result["certified"], [])
        skipped = next(s for s in result["skipped"] if s["obligation_id"] == OID)
        self.assertIn("CERTIFICATION DENIED:", skipped["reason"])
        self.assertIn("stale activation/configuration", skipped["reason"])
        self.assertNotEqual(obl.load_registry(self.root)[OID].state, obl.CERTIFIED)

    def test_auto_certify_denies_forged_signature(self) -> None:
        attestation = self.signed_attestation()
        attestation["signature"] = dict(attestation["signature"], value="0" * 128)
        self.install(attestation)
        result = obl.auto_certify(self.root, self.receipt_id)
        self.assertEqual(result["certified"], [])
        skipped = next(s for s in result["skipped"] if s["obligation_id"] == OID)
        self.assertIn("CERTIFICATION DENIED:", skipped["reason"])
        self.assertIn("signature verification failed", skipped["reason"])
        self.assertNotEqual(obl.load_registry(self.root)[OID].state, obl.CERTIFIED)

    def test_auto_certify_denies_missing_auto_trigger_proof(self) -> None:
        self.install(self.signed_attestation(
            capability=CAP_AUTO,
            extra_body={"auto_trigger": {"required": True, "proof": None}},
        ))
        result = obl.auto_certify(self.root, self.receipt_id)
        self.assertEqual(result["certified"], [])
        skipped = next(s for s in result["skipped"] if s["obligation_id"] == OID)
        self.assertIn("CERTIFICATION DENIED:", skipped["reason"])
        self.assertIn("auto-trigger is required but no proof occurred", skipped["reason"])
        self.assertNotEqual(obl.load_registry(self.root)[OID].state, obl.CERTIFIED)


# ---------------------------------------------------------------------------
# Trust anchor: tampered / uncommitted / rogue-key attestations denied
# ---------------------------------------------------------------------------


class TrustAnchorTests(AdversarialBase):
    def test_tampered_uncommitted_trust_anchor_is_denied(self) -> None:
        self.install(self.signed_attestation())
        anchor_path = self.root / la.ANCHOR_RELATIVE
        anchor = json.loads(anchor_path.read_text(encoding="utf-8"))
        anchor["authority"] = "attacker-controlled authority"
        anchor_path.write_text(json.dumps(anchor, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        self.assert_certification_denied("trust anchor differs from HEAD")

    def test_rogue_key_signed_attestation_is_denied(self) -> None:
        rogue_dir = self.root.parent / "rogue-keys"
        self.install(self.signed_attestation(key_dir=rogue_dir))
        self.assert_certification_denied("signature key not registered in the trust anchor")


class UncommittedTrustAnchorTests(AdversarialBase):
    commit_anchor = False

    def test_uncommitted_trust_anchor_is_denied(self) -> None:
        # The anchor exists in the worktree but was never committed at HEAD:
        # a hand-placed anchor cannot authenticate anything.
        self.assertTrue((self.root / la.ANCHOR_RELATIVE).is_file())
        self.install(self.signed_attestation())
        self.assert_certification_denied("trust anchor is not committed at HEAD")


# ---------------------------------------------------------------------------
# Bonus: LC2 activation denied while LC1 remains open (wave-block proof)
# ---------------------------------------------------------------------------


class WaveBlockBonusTests(AdversarialBase):
    def setUp(self) -> None:
        super().setUp()
        sources = json.loads((self.root / obl.SOURCES_RELATIVE).read_text(encoding="utf-8"))
        sources["sources"].append({
            "namespace": "LAUNCH", "path": "docs/PLAN.md", "extractors": ["work-unit-bullet"],
        })
        self.write(str(obl.SOURCES_RELATIVE), json.dumps(sources))
        self.write("docs/PLAN.md",
                   "# Plan\n\n- **LC1.99** — residual LC1 remediation task\n\n"
                   "- **LC2.1** — later-wave World observation task\n")
        obl.sync(self.root)

    def test_lc2_activation_denied_while_lc1_unresolved(self) -> None:
        derived = obl.derive_waves(self.root)
        self.assertEqual(derived["active_wave"], "LC1")
        violation = obl.wave_binding_violation(
            self.root,
            message="Plan: docs/PLAN.md\n\nWork-Unit: LC2.1",
            changed_paths=["tools/new_world_feature.py"],
        )
        self.assertIsNotNone(violation, "LC2 activation must be blocked while LC1 is open")
        assert violation is not None
        self.assertIn("attempted LC2 activation", violation)
        self.assertIn("LC1", violation)
        # An LC1 work-unit itself is not a later-wave activation.
        self.assertIsNone(obl.wave_binding_violation(
            self.root,
            message="Plan: docs/PLAN.md\n\nWork-Unit: LC1.99",
            changed_paths=["tools/new_world_feature.py"],
        ))


if __name__ == "__main__":
    unittest.main()
