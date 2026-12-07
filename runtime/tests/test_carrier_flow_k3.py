"""LC1.13 — carrier-flow integration: certify → carrier-commit → still valid.

End-to-end proof of the subject-vs-carrier semantics (K4 ``65f8f51``,
``CARRIER_ADMISSIBLE_PATHS``) from the certification path's side, on a temp
fixture with the REAL kernel modules (K1 classifier, K2 signer, K3 gate, K4
invalidation) — never the real repository:

1. an artifact-class obligation is certified through the real ``certify()``
   gate (durable receipt copy + ledger ``CERTIFIED`` written), then ONLY the
   carrier files (durable receipts / ledger / signed attestation) are
   committed — and the certification must REMAIN valid:

   (a) the certify-side re-check — K4 ``is_stale`` called exactly the way
       step 9 of ``_enforce_live_proof`` calls it (same
       ``_k4_live_observations`` inputs: live head, ``observe_host()``, the
       bound probe) — reports NOT stale on the carrier commit;
   (b) a second certify-side validity pass is clean: ``scan_and_reopen``
       reports no reopen, the projection still presents ``CERTIFIED``,
       ``plan_sync`` plans no reopen, and a second ``certify()`` is refused
       at the already-CERTIFIED gate (no re-grant, no drift);
   (c) the ``CERTIFIED`` evidence still names the receipt's bound commit —
       the certified artifact (subject) — not the carrier HEAD;

   (d) material drift AFTER the carrier (a bound activation path changed and
       committed) makes K4 report stale again, naming the offending path.

2. metadata tampering fails closed (both as tests): byte-level tampering of
   the durable receipt copy makes the projection present NOT-certified and
   ``plan_sync`` plan ``closure evidence inadmissible: ...``; byte-level
   tampering of the ledger breaks ``verify_ledger``'s chain check and
   ``load_registry`` refuses to replay.

Discipline: throwaway git fixture in a private temp dir, private Ed25519 key
dir, fixture-only ledger; the real repository is read-only here and no
obligation of this repository is ever certified (producers never self-certify).

    python -m unittest runtime.tests.test_carrier_flow_k3 -v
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
from tools import cosmos_obligations as obl
from tools.cosmos_check_runner import seal_receipt

OID = "OBL-PROGRAM-W1a.07"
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


class CarrierFlowBase(unittest.TestCase):
    """Fixture state after the full flow: subject certified, carrier committed.

    Layout of the fixture history::

        base    sources + tracker(done) + bound config/deps/evidence + anchor
        subject docs-only work-unit commit (Work-Unit: W1a.07)  <- certified artifact
        carrier ONLY governance/obligations/{receipts,ledger.jsonl,attestations}
    """

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="cosmos-lc113-carrier-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = base / "repo"
        self.key_dir = base / "keys"
        self.root.mkdir()

        _git(self.root, "-c", "init.defaultBranch=main", "init", "-q")
        _git(self.root, "config", "user.name", "LC1.13 Carrier Fixture")
        _git(self.root, "config", "user.email", "k3-carrier@example.invalid")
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

        # trust anchor material is committed BEFORE the subject (it is
        # material by policy — only the three obligations families are carrier)
        la.init_trust_anchor(self.root, key_dir=self.key_dir)
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "fixture base with trust anchor")

        # SUBJECT: the certified artifact — a docs-only work-unit commit, so
        # the real K1 classifier calls it artifact-class work.
        self.write("docs/report.md", "# carrier flow report\n")
        _git(self.root, "add", "docs")
        _git(self.root, "commit", "-q", "-m", "update docs\n\nWork-Unit: W1a.07")
        self.subject = _git(self.root, "rev-parse", "HEAD")

        obl.sync(self.root)

        # sealed PASS receipt bound to the subject commit/tree
        sealed = seal_receipt({
            "schema": "cosmos.check-receipt/1",
            "runner_version": "1.0.0",
            "target": {"commit": self.subject, "tree": self._tree_of(self.subject),
                       "includes_uncommitted": False},
            "checks": [{"id": "unit-tests", "required": True, "verdict": "PASS", "failing_tests": []}],
            "verdict": "PASS", "gate_verdict": "PASS",
        })
        self.receipt_id = sealed["receipt_id"]
        directory = self.root / obl.RECEIPTS_RELATIVE
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{self.receipt_id}.json").write_text(json.dumps(sealed), encoding="utf-8")
        self.receipt = sealed

        # a real K2-signed attestation bound to the subject (certify's
        # artifact path does not require it; K4's bound-state evaluation and
        # the production scanner use it as the subject's declared binding)
        attestation = la.create_attestation(
            self.root,
            capability_id="capability:demo-wiring",
            obligation_id=OID,
            work_unit="W1a.07",
            integration_entry_point="tools/demo.py:main",
            probe={"identity": "cosmos.live-probe/lc1.13", "version": "1.0.0"},
            observed_live_result={
                "status": "PASS",
                "summary": "live probe observed real consumption on the execution path",
                "observed_at": utc(),
                "evidence": "evidence/probe.json",
            },
            bound_paths=("config/app.json",),
            dependency_paths=("deps/lib.txt",),
            commit=self.subject,
            key_dir=self.key_dir,
        )
        body = {k: v for k, v in attestation.items()
                if k not in ("signature", "attestation_digest", "attestation_id")}
        body["receipt_id"] = self.receipt_id  # cite the durable receipt (carrier scan resolves it)
        self.attestation = la.sign_attestation(body, key_dir=self.key_dir)
        self.install(self.attestation)

        # the real gate: artifact-class work certifies with the receipt alone
        result = obl.certify(self.root, OID, self.receipt_id)
        self.assertEqual(result["state"], obl.CERTIFIED)
        self.assertNotIn("live_attestation", result["evidence"],
                         "artifact-class evidence must stay artifact-shaped")
        self.assertTrue(
            (self.root / obl.DURABLE_RECEIPTS_RELATIVE / f"{self.receipt_id}.json").is_file(),
            "certify() must have written the durable receipt copy",
        )

        # CARRIER COMMIT: only the three admissible families
        _git(self.root, "add",
             str(obl.DURABLE_RECEIPTS_RELATIVE),
             str(obl.ledger_path(self.root).relative_to(self.root)),
             str(obl.ATTESTATIONS_RELATIVE))
        _git(self.root, "commit", "-q", "-m", "chore: certification carrier metadata")
        self.carrier = _git(self.root, "rev-parse", "HEAD")

    # -- helpers ------------------------------------------------------------
    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def _tree_of(self, commit: str) -> str:
        return _git(self.root, "rev-parse", f"{commit}^{{tree}}")

    def install(self, attestation: dict) -> Path:
        path = self.root / obl.ATTESTATIONS_RELATIVE / f"{OID}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(attestation, indent=2, sort_keys=True), encoding="utf-8")
        return path

    def observed(self) -> dict:
        """The exact observation set step 9 of ``_enforce_live_proof`` builds:
        live HEAD, K4's own ``observe_host()``, the bound probe declaration."""
        return obl._k4_live_observations(self.root, self.attestation, ci)

    def certified_event(self) -> dict:
        events = [e for e in obl.read_events(self.root)
                  if e.get("event") == "CERTIFIED" and e.get("obligation_id") == OID]
        self.assertEqual(len(events), 1, "exactly one certification event")
        return events[0]

    def step9_recheck(self) -> tuple[bool, list[str]]:
        """Certify-side re-check: K4 is_stale called the way step 9 does."""
        receipt = json.loads(
            (self.root / obl.RECEIPTS_RELATIVE / f"{self.receipt_id}.json").read_text(encoding="utf-8")
        )
        return ci.is_stale(self.root, OID, self.attestation, receipt, observed=self.observed())


class CarrierAdvanceValidityTests(CarrierFlowBase):
    def test_carrier_commit_diff_contains_only_admissible_carrier_paths(self) -> None:
        changed = _git(self.root, "diff", "--name-only", "--no-renames",
                       self.subject, self.carrier).splitlines()
        self.assertTrue(changed, "the carrier commit must actually change something")
        for path in changed:
            self.assertTrue(
                any(path == entry.rstrip("/") or path.startswith(entry)
                    for entry in ci.CARRIER_ADMISSIBLE_PATHS),
                f"carrier commit contains a NON-carrier path: {path!r}",
            )

    def test_a_step9_recheck_reports_not_stale_on_the_carrier_commit(self) -> None:
        self.assertNotEqual(self.subject, self.carrier, "HEAD must have advanced past the subject")
        stale, reasons = self.step9_recheck()
        self.assertFalse(stale, f"carrier-only advance must not be stale: {reasons}")

    def test_b_second_validity_pass_is_clean_after_the_carrier_commit(self) -> None:
        # (b1) the production scanner finds the bound state congruent: no reopen.
        scan = ci.scan_and_reopen(self.root, observed=self.observed())
        self.assertEqual(scan["scanned"], 1, scan)
        self.assertEqual(scan["errors"], [], scan)
        self.assertEqual(scan["reopen"], [], "a carrier-only advance must not reopen")
        self.assertTrue(scan["clean"], scan)
        # (b2) the projection still presents the certification as valid.
        registry = obl.load_registry(self.root)
        self.assertEqual(registry[OID].state, obl.CERTIFIED)
        self.assertIs(registry[OID].evidence_admissible, True)
        # (b3) the plan proposes no reopen for this obligation.
        pending, _ = obl.plan_sync(self.root)
        self.assertEqual([e for e in pending
                          if e["event"] == "REOPENED" and e.get("obligation_id") == OID], [])
        # (b4) a second certify() is refused at the already-CERTIFIED gate —
        # the closure stands; there is no re-grant and no drift to exploit.
        with self.assertRaises(obl.ObligationError) as ctx:
            obl.certify(self.root, OID, self.receipt_id)
        self.assertIn("already CERTIFIED", str(ctx.exception))

    def test_c_certified_evidence_still_names_the_receipt_bound_subject(self) -> None:
        evidence = self.certified_event()["evidence"]
        self.assertEqual(evidence["type"], "check-receipt")
        self.assertEqual(evidence["receipt_id"], self.receipt_id)
        self.assertEqual(evidence["commit"], self.subject,
                         "the certified artifact is the receipt's bound commit (subject)")
        self.assertEqual(evidence["commit"], self.receipt["target"]["commit"])
        self.assertNotEqual(evidence["commit"], self.carrier,
                            "the carrier commit is metadata, never the certified artifact")

    def test_d_material_drift_after_the_carrier_reports_stale(self) -> None:
        # (d) material change: a bound activation path changes and is committed
        self.write("config/app.json", '{"mode": "live", "drifted": true}\n')
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "drift bound configuration")
        stale, reasons = self.step9_recheck()
        self.assertTrue(stale, "material drift after the carrier must be stale")
        joined = " ".join(reasons)
        self.assertIn("config/app.json", joined,
                      f"the stale reason must name the offending bound path: {reasons}")
        # the production scanner now proposes a reopen for this obligation
        scan = ci.scan_and_reopen(self.root, observed=self.observed())
        self.assertEqual(len(scan["reopen"]), 1, scan)
        self.assertEqual(scan["reopen"][0]["obligation_id"], OID)
        self.assertIn("config/app.json", " ".join(scan["reopen"][0]["reasons"]))


class MetadataTamperingTests(CarrierFlowBase):
    def test_tampered_durable_receipt_presents_not_certified_and_plans_reopen(self) -> None:
        # byte-level tampering of the durable receipt copy (kept parseable so
        # the tamper is only caught by digest verification)
        path = self.root / obl.DURABLE_RECEIPTS_RELATIVE / f"{self.receipt_id}.json"
        original = path.read_text(encoding="utf-8")
        tampered = original.replace('"gate_verdict": "PASS"', '"gate_verdict": "FAIL"')
        self.assertNotEqual(tampered, original, "fixture must actually alter receipt bytes")
        path.write_text(tampered, encoding="utf-8")

        # the ledger itself is untouched — the chain still verifies
        self.assertTrue(obl.verify_ledger(self.root)["chain_valid"])
        # but the closure's evidence no longer re-validates: NOT certified
        registry = obl.load_registry(self.root)
        self.assertNotEqual(registry[OID].state, obl.CERTIFIED)
        self.assertEqual(registry[OID].state, obl.CLAIMED_UNCERTIFIED)
        self.assertIs(registry[OID].evidence_admissible, False)
        # and the durable reopen pass claims it
        pending, _ = obl.plan_sync(self.root)
        reopens = [e for e in pending
                   if e["event"] == "REOPENED" and e.get("obligation_id") == OID]
        self.assertEqual(len(reopens), 1)
        self.assertIn("closure evidence inadmissible", reopens[0]["reason"])
        self.assertIn("failed verification", reopens[0]["reason"])

    def test_tampered_ledger_breaks_chain_verification_and_refuses_replay(self) -> None:
        ledger = self.root / obl.ledger_path(self.root).relative_to(self.root)
        lines = ledger.read_text(encoding="utf-8").splitlines()
        self.assertGreaterEqual(len(lines), 3)
        event = json.loads(lines[1])
        event["prev_digest"] = "0" * 64  # still valid JSON, broken hash chain
        lines[1] = json.dumps(event, sort_keys=True, ensure_ascii=False)
        ledger.write_text("\n".join(lines) + "\n", encoding="utf-8")

        verdict = obl.verify_ledger(self.root)
        self.assertFalse(verdict["chain_valid"], verdict["errors"])
        self.assertTrue(verdict["errors"])
        with self.assertRaises(obl.ObligationError) as ctx:
            obl.load_registry(self.root)
        self.assertIn("integrity check failed", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
