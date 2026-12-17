"""LC1.3 regression guards: obligation reconciliation truth dimensions.

Proves the required adversarial matrix for ``tools.cosmos_reconciliation``
(read-only; never certifies, cancels, reopens, syncs or adds sources):

* source says done with no closure -> CLAIMED_UNCERTIFIED, never CERTIFIED;
* missing source citation survives as SOURCE_MISSING;
* conflicting citations remain conflicting;
* a valid governed alias does not create a duplicate identity;
* an invalid alias target fails closed (ALIAS_INVALID);
* a CERTIFIED event with a missing receipt is detected (R1 locus: it never
  projects CERTIFIED — reconciliation reports CONSISTENT_OPEN and plan_sync
  proposes the durable ``REOPENED … does not exist`` naming that receipt);
* a receipt whose digest verifies but whose work-unit commit lacks the
  authorized trailer is rejected (RECEIPT_WORK_UNIT_MISMATCH);
* a receipt target unreachable from canonical history is detected;
* CANCELLED with a DRAFT/unattested decision is rejected;
* duplicate closure events are surfaced;
* a plan document with obligation-shaped work but no ownership path is surfaced
  as candidate MISSING_SOURCE_COVERAGE (never auto-created);
* repeated reconciliation on unchanged state is materially deterministic.

Plus a live check that DEC-2026-0920-01/02/03 (DRAFT / awaiting attestation)
are not valid cancellation authority merely because they discuss closure.
"""
from __future__ import annotations

import json
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_obligations as obl
from tools import cosmos_reconciliation as rc
from tools.cosmos_check_runner import seal_receipt


PLAN = "docs/plans/RECON-PLAN.md"


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(root), *args], check=True,
                          capture_output=True, text=True, encoding="utf-8")
    return proc.stdout.strip()


def make_repo(root: Path, *, plan_lines: list[str], extractors: list[str] | None = None,
              aliases: dict | None = None, pre_open: tuple = ()) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "cosmos-test@example.invalid")
    git(root, "config", "user.name", "Cosmos LC1.3 Tests")
    git(root, "config", "commit.gpgsign", "false")
    git(root, "config", "core.hooksPath", ".lc13-hooks-disabled")
    (root / "docs" / "plans").mkdir(parents=True, exist_ok=True)
    (root / PLAN).write_text("\n".join(plan_lines) + "\n", encoding="utf-8")
    obl_dir = root / "governance" / "obligations"
    obl_dir.mkdir(parents=True, exist_ok=True)
    (obl_dir / "sources.json").write_text(json.dumps({
        "schema": "cosmos.obligation-sources/1",
        "sources": [{"namespace": "LAUNCH", "path": PLAN,
                     "extractors": extractors or ["work-unit-bullet"],
                     "aliases": aliases or {}}],
    }, indent=2) + "\n", encoding="utf-8")
    if pre_open:
        obl._append_events(root, [
            {"event": "OPENED", "ts": "2026-09-24T00:00:00Z", "obligation_id": oid,
             "namespace": ns, "local_id": lid, "kind": "work-unit"}
            for oid, ns, lid in pre_open
        ])
    obl.sync(root)
    git(root, "add", "-A")
    git(root, "commit", "-m", "init fixture")
    return root


def collect(root: Path) -> dict:
    return rc.collect(root)


def flags_of(result: dict, oid: str) -> list[str]:
    rec = next(r for r in result["records"] if r["obligation_id"] == oid)
    return rec["flags"]


def seal_and_write(root: Path, body: dict) -> str:
    receipt = seal_receipt(body)
    rid = receipt["receipt_id"]
    path = root / obl.DURABLE_RECEIPTS_RELATIVE
    path.mkdir(parents=True, exist_ok=True)
    (path / f"{rid}.json").write_text(json.dumps(receipt, sort_keys=True) + "\n", encoding="utf-8")
    return rid


class ClaimStateTests(unittest.TestCase):
    def test_source_says_done_without_closure_is_claimed_uncertified(self):
        with tempfile.TemporaryDirectory(prefix="lc13-claim-") as tmp:
            root = make_repo(Path(tmp) / "repo",
                             plan_lines=["- [x] W1.1 claimed but never certified"],
                             extractors=["checkbox"])
            result = collect(root)
            oid = next(r["obligation_id"] for r in result["records"] if r["local_id"] == "W1.1")
            flags = flags_of(result, oid)
            rec = next(r for r in result["records"] if r["obligation_id"] == oid)
            self.assertEqual(rec["state"], "CLAIMED_UNCERTIFIED")
            self.assertIn(rc.CLAIMED_UNCERTIFIED, flags)
            self.assertNotIn(rc.CONSISTENT_CERTIFIED, flags,
                             "a source-done claim must never project as CERTIFIED")
            self.assertIsNone(rec.get("details", {}).get("closure"))


class SourceTruthTests(unittest.TestCase):
    def test_missing_source_citation_survives_as_source_missing(self):
        with tempfile.TemporaryDirectory(prefix="lc13-missing-") as tmp:
            root = make_repo(Path(tmp) / "repo",
                             plan_lines=["- **LC0.1** — task one", "- **LC0.2** — task two"])
            # Remove LC0.1's line, then sync -> CITATION_MISSING is appended (read-only reconcile + sync).
            (root / PLAN).write_text("- **LC0.2** — task two\n", encoding="utf-8")
            obl.sync(root)
            result = collect(root)
            flags = flags_of(result, "OBL-LAUNCH-LC0.1")
            self.assertIn(rc.SOURCE_MISSING, flags,
                          "a missing citation must survive as SOURCE_MISSING, never disappear")
            self.assertTrue(next(r for r in result["records"]
                                 if r["obligation_id"] == "OBL-LAUNCH-LC0.1")["details"].get("missing_citations"))

    def test_conflicting_citations_remain_conflicting(self):
        with tempfile.TemporaryDirectory(prefix="lc13-conflict-") as tmp:
            root = make_repo(Path(tmp) / "repo", plan_lines=["- **LC0.1** — task one"])
            # Add two more citations for the same obligation in incompatible
            # source states (done on one path, open on another) -> conflicting.
            obl._append_events(root, [
                {"event": "CITATION_ADDED", "ts": "2026-09-24T00:00:01Z",
                 "obligation_id": "OBL-LAUNCH-LC0.1", "citation_key": "docs/plans/a.md#1",
                 "citation": {"state": "done", "kind": "work-unit", "path": "docs/plans/a.md",
                              "line": 1, "statement": "s", "heading": "", "fingerprint": "sha256:" + "1" * 64}},
                {"event": "CITATION_ADDED", "ts": "2026-09-24T00:00:02Z",
                 "obligation_id": "OBL-LAUNCH-LC0.1", "citation_key": "docs/plans/b.md#1",
                 "citation": {"state": "open", "kind": "work-unit", "path": "docs/plans/b.md",
                              "line": 1, "statement": "s", "heading": "", "fingerprint": "sha256:" + "2" * 64}},
            ])
            result = collect(root)
            rec = next(r for r in result["records"] if r["obligation_id"] == "OBL-LAUNCH-LC0.1")
            self.assertIn(rc.CONFLICTING_CITATIONS, rec["flags"],
                          "incompatible source states must remain CONFLICTING, never resolved away")


class AliasTests(unittest.TestCase):
    def test_valid_governed_alias_does_not_create_duplicate(self):
        with tempfile.TemporaryDirectory(prefix="lc13-alias-ok-") as tmp:
            root = make_repo(
                Path(tmp) / "repo",
                plan_lines=["- **LC0.1** — task one", "- **LC4.7** — aliased task"],
                aliases={"LC4.7": "OBL-PROGRAM-P2.4"},
                pre_open=(("OBL-PROGRAM-P2.4", "PROGRAM", "P2.4"),),
            )
            result = collect(root)
            self.assertEqual(result["counts"]["alias_valid"], 1)
            self.assertEqual(result["counts"]["alias_invalid"], 0)
            self.assertEqual(result["counts"]["duplicate_identity"], 0,
                             "a valid alias must not create a duplicate identity")
            self.assertFalse(
                any(r["obligation_id"] == "OBL-LAUNCH-LC4.7" for r in result["records"]),
                "the aliased canonical id must not open an obligation of its own",
            )

    def test_invalid_alias_target_fails_closed(self):
        with tempfile.TemporaryDirectory(prefix="lc13-alias-bad-") as tmp:
            root = make_repo(Path(tmp) / "repo", plan_lines=["- **LC0.1** — task one"])
            # Introduce a well-formed but nonexistent alias target AFTER sync
            # (plan_sync would refuse to sync an alias whose target never opens).
            sources_path = root / "governance" / "obligations" / "sources.json"
            data = json.loads(sources_path.read_text(encoding="utf-8"))
            data["sources"][0]["aliases"]["LC0.9"] = "OBL-PROGRAM-DOES-NOT-EXIST"
            sources_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            result = collect(root)
            self.assertEqual(result["counts"]["alias_invalid"], 1,
                             "a nonexistent alias target must be flagged ALIAS_INVALID")


class ReceiptTruthTests(unittest.TestCase):
    def _certified_repo(self, tmp, evidence, *, seal_body=None):
        root = make_repo(Path(tmp) / "repo", plan_lines=["- **LC0.1** — task one"])
        if seal_body is not None:
            rid = seal_and_write(root, seal_body)
            evidence = dict(evidence, receipt_id=rid)
        obl._append_events(root, [
            {"event": "CERTIFIED", "ts": "2026-09-24T00:00:10Z", "obligation_id": "OBL-LAUNCH-LC0.1",
             "evidence": evidence},
        ])
        return root

    def test_certified_event_with_missing_receipt_is_detected(self):
        with tempfile.TemporaryDirectory(prefix="lc13-rcpt-miss-") as tmp:
            root = self._certified_repo(tmp, {"type": "check-receipt", "receipt_id": "chk-00000000000000000000",
                                              "gate_verdict": "PASS"})
            result = collect(root)
            rec = next(r for r in result["records"] if r["obligation_id"] == "OBL-LAUNCH-LC0.1")
            flags = rec["flags"]
            # R1 moved detection to the stronger layer: the inadmissible closure
            # never projects as CERTIFIED — reconciliation reports it OPEN, not
            # silently consistent-certified.
            self.assertNotIn(rc.CONSISTENT_CERTIFIED, flags)
            self.assertEqual(rec["state"], "OPEN")
            self.assertIn(rc.CONSISTENT_OPEN, flags)
            # …and the missing receipt is still named, durably: plan_sync's reopen
            # pass proposes REOPENED with the exact admissibility reason, so the
            # certified event with a missing receipt is detected, never passed over.
            pending = result["mandatory_checks"]["plan_sync"]["pending"]
            reopens = [e for e in pending
                       if e.get("event") == "REOPENED" and e.get("obligation_id") == "OBL-LAUNCH-LC0.1"]
            self.assertTrue(reopens,
                            "a CERTIFIED event whose cited receipt is missing must be detected")
            reason = str(reopens[0].get("reason") or "")
            self.assertIn("closure evidence inadmissible", reason)
            self.assertIn("chk-00000000000000000000", reason)
            self.assertIn("does not exist", reason)

    def test_receipt_work_unit_commit_without_trailer_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="lc13-rcpt-wu-") as tmp:
            root = make_repo(Path(tmp) / "repo", plan_lines=["- **LC0.1** — task one"])
            head = git(root, "rev-parse", "HEAD")  # init commit: NO Work-Unit trailer
            rid = seal_and_write(root, {
                "schema": "cosmos.check-receipt/1", "verdict": "PASS", "gate": "ratchet",
                "gate_verdict": "PASS",
                "target": {"commit": head, "includes_uncommitted": False},
                "ratchet": {"new_failures": {}, "reasons": [], "verdict": "PASS"},
            })
            obl._append_events(root, [
                {"event": "CERTIFIED", "ts": "2026-09-24T00:00:10Z", "obligation_id": "OBL-LAUNCH-LC0.1",
                 "evidence": {"type": "check-receipt", "receipt_id": rid, "gate_verdict": "PASS",
                              "work_unit_commits": [head]}},
            ])
            result = collect(root)
            flags = flags_of(result, "OBL-LAUNCH-LC0.1")
            self.assertIn(rc.RECEIPT_WORK_UNIT_MISMATCH, flags,
                          "a cited work-unit commit without the authorized trailer must be rejected")

    def test_receipt_target_unreachable_is_detected(self):
        with tempfile.TemporaryDirectory(prefix="lc13-rcpt-reach-") as tmp:
            root = self._certified_repo(
                tmp, {"type": "check-receipt", "gate_verdict": "PASS"},
                seal_body={"schema": "cosmos.check-receipt/1", "verdict": "FAIL", "gate": "ratchet",
                           "gate_verdict": "PASS",
                           "target": {"commit": "0" * 40, "includes_uncommitted": False},
                           "ratchet": {"new_failures": {}, "reasons": [], "verdict": "PASS"}},
            )
            result = collect(root)
            flags = flags_of(result, "OBL-LAUNCH-LC0.1")
            self.assertIn(rc.RECEIPT_UNREACHABLE, flags,
                          "a receipt target not reachable from canonical history must be detected")


class CancellationTruthTests(unittest.TestCase):
    def test_cancelled_with_draft_decision_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="lc13-cancel-") as tmp:
            root = make_repo(Path(tmp) / "repo", plan_lines=["- **LC0.1** — task one"])
            decision = root / "governance" / "decisions"
            decision.mkdir(parents=True, exist_ok=True)
            (decision / "DEC-DRAFT-TEST.md").write_text(
                "# DEC-DRAFT-TEST\n\n**Status:** DRAFT — awaiting attestation\n", encoding="utf-8")
            git(root, "add", "-A")
            git(root, "commit", "-m", "draft decision")
            obl._append_events(root, [
                {"event": "CANCELLED", "ts": "2026-09-24T00:00:20Z", "obligation_id": "OBL-LAUNCH-LC0.1",
                 "evidence": {"type": "decision", "decision": "governance/decisions/DEC-DRAFT-TEST.md"}},
            ])
            result = collect(root)
            flags = flags_of(result, "OBL-LAUNCH-LC0.1")
            self.assertIn(rc.CANCELLATION_INVALID, flags,
                          "a DRAFT decision must not project as cancellation authority")
            self.assertNotIn(rc.CONSISTENT_CANCELLED, flags)


class LedgerTruthTests(unittest.TestCase):
    def test_duplicate_closure_events_are_surfaced(self):
        with tempfile.TemporaryDirectory(prefix="lc13-dupclosure-") as tmp:
            root = make_repo(Path(tmp) / "repo", plan_lines=["- **LC0.1** — task one"])
            for ts in ("2026-09-24T00:00:30Z", "2026-09-24T00:00:31Z"):
                obl._append_events(root, [
                    {"event": "CERTIFIED", "ts": ts, "obligation_id": "OBL-LAUNCH-LC0.1",
                     "evidence": {"type": "check-receipt", "receipt_id": "chk-00000000000000000001",
                                  "gate_verdict": "PASS"}},
                ])
            result = collect(root)
            flags = flags_of(result, "OBL-LAUNCH-LC0.1")
            self.assertIn(rc.DUPLICATE_CLOSURE, flags,
                          "duplicate CERTIFIED closure events must be surfaced")
            self.assertEqual(result["counts"]["duplicate_closure_events"], 1)


class SourceCoverageTests(unittest.TestCase):
    def test_unregistered_plan_with_obligation_work_is_coverage_candidate(self):
        with tempfile.TemporaryDirectory(prefix="lc13-coverage-") as tmp:
            root = make_repo(Path(tmp) / "repo", plan_lines=["- **LC0.1** — task one"])
            (root / "docs" / "plans" / "UNREGISTERED.md").write_text(
                "# Unregistered plan\n\n- **LC9.9** — obligation-shaped work\n", encoding="utf-8")
            git(root, "add", "-A")
            git(root, "commit", "-m", "unregistered plan")
            result = collect(root)
            paths = [c["path"] for c in result["source_coverage_candidates"]]
            self.assertIn("docs/plans/UNREGISTERED.md", paths,
                          "obligation-shaped work with no ownership path must be a CANDIDATE")
            cand = next(c for c in result["source_coverage_candidates"]
                        if c["path"] == "docs/plans/UNREGISTERED.md")
            self.assertIn(rc.MISSING_SOURCE_COVERAGE, cand["flags"])
            self.assertIn("NOT auto-created", cand["note"])
            # The registered plan must NOT be a candidate.
            self.assertNotIn(PLAN, paths)


class DeterminismTests(unittest.TestCase):
    def test_repeated_reconciliation_is_deterministic(self):
        with tempfile.TemporaryDirectory(prefix="lc13-deterministic-") as tmp:
            root = make_repo(Path(tmp) / "repo",
                             plan_lines=["- **LC0.1** — task one", "- **LC0.2** — task two"])
            first = collect(root)
            second = collect(root)
            self.assertEqual(first, second, "unchanged state must yield identical reconciliation")


class LiveDecisionAuthorityTests(unittest.TestCase):
    """DEC-2026-0920-01/02/03 are DRAFT / awaiting attestation: they must not
    be valid cancellation authority merely because they discuss closure."""

    ROOT = Path(__file__).resolve().parents[2]
    DECISIONS = (
        "governance/decisions/DEC-2026-0920-01.md",
        "governance/decisions/DEC-2026-0920-02.md",
        "governance/decisions/DEC-2026-0920-03.md",
    )

    def test_draft_decisions_are_not_cancellation_authority(self):
        for rel in self.DECISIONS:
            path = self.ROOT / rel
            self.assertTrue(path.is_file(), f"{rel} must exist on canonical")
            committed = subprocess.run(
                ["git", "-C", str(self.ROOT), "show", f"HEAD:{rel}"],
                capture_output=True, text=True, encoding="utf-8", check=True,
            ).stdout
            self.assertFalse(rc.DECISION_PATH_RE.search(committed),
                             f"{rel} must not be marked ATTESTED (it is DRAFT / awaiting attestation)")
            # Using it as cancellation authority must be rejected.
            flags = rc.check_cancellation(self.ROOT, "OBL-LAUNCH-LC0.1", {"decision": rel})
            self.assertIn(rc.CANCELLATION_INVALID, flags,
                          f"{rel} must not project as cancellation authority")


if __name__ == "__main__":
    unittest.main()
