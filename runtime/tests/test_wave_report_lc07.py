"""LC0.7 regression guards: the deterministic wave-closure report.

Proves the schema + validator + fixture matrix for ``cosmos_wave_report``:

``generate`` and ``validate`` share ONE derivation kernel, so a generated
report always validates while a tampered or stale report is rejected because
the validator recomputes every field from canonical state (git range, obligation
ledger, durable receipts, commissioned capability register).

Required fixture proofs: a valid complete report; wrong base/head SHA; omitted
work-unit; fabricated changed file; missing and mismatched receipts; stale
receipt; false PASS result; capability-delta mismatch; unresolved-obligation
mismatch; hidden regression; missing verifier identity/source; and deterministic
byte-stable repeatability.
"""
from __future__ import annotations

import json
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_wave_report as wr
from tools.cosmos_check_runner import RECEIPT_SCHEMA, seal_receipt
from tools import cosmos_obligations as obl


PLAN = "docs/plans/TEST.md"
CAPS = "docs/CAPABILITIES.md"
PHANTOM_SHA = "0" * 40


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    return proc.stdout.strip()


def _caps(version: int) -> str:
    header = (
        "# Capabilities\n\n"
        "| Capability | What | Implementation | Verification | Reveal |\n"
        "| --- | --- | --- | --- | --- |\n"
    )
    if version == 1:
        rows = ["| Alpha | does a | `tools/a.py` | VERIFIED | x |"]
    else:
        rows = [
            "| Alpha | does a | `tools/a.py` | PARTIAL | x |",
            "| Beta | does b | `tools/b.py` | VERIFIED | y |",
        ]
    return header + "\n".join(rows) + "\n"


def _seal_receipt(target: str, gate_verdict: str, new_failures: dict | None) -> dict:
    body = {
        "schema": RECEIPT_SCHEMA,
        "verdict": "PASS" if gate_verdict == "PASS" else "FAIL",
        "gate": "ratchet",
        "gate_verdict": gate_verdict,
        "ratchet": {
            "baseline_receipt_id": None,
            "baseline_commit": None,
            "new_failures": new_failures or {},
            "fixed": {},
            "reasons": [],
            "verdict": "PASS" if not new_failures else "FAIL",
        },
        "target": {"commit": target, "includes_uncommitted": False, "requested": "HEAD"},
        "runner_version": "1.0.0",
        "checks": [{
            "id": "runtime-unittest",
            "verdict": "PASS" if gate_verdict == "PASS" else "FAIL",
            "failures": 0 if gate_verdict == "PASS" else 1,
            "errors": 0,
            "tests_run": 1,
        }],
    }
    return seal_receipt(body)


def make_report_repo(root: Path, *, gate_verdict: str = "PASS", new_failures: dict | None = None,
                     phantom_target: bool = False) -> dict:
    """Governed fixture with base..head, one certified work-unit bound at head,
    durable evidence receipt, a capability delta (Alpha VERIFIED->PARTIAL, Beta
    added), and LC0.9 left unresolved."""
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "cosmos-test@example.invalid")
    git(root, "config", "user.name", "Cosmos LC0.7 Tests")
    git(root, "config", "commit.gpgsign", "false")
    git(root, "config", "core.hooksPath", ".lc07-hooks-disabled")

    (root / "docs" / "plans").mkdir(parents=True, exist_ok=True)
    (root / PLAN).write_text("- **LC0.6** — fixture task 0.6\n- **LC0.9** — fixture task 0.9\n", encoding="utf-8")
    obl_dir = root / "governance" / "obligations"
    obl_dir.mkdir(parents=True, exist_ok=True)
    (obl_dir / "sources.json").write_text(json.dumps({
        "schema": "cosmos.obligation-sources/1",
        "description": "LC0.7 fixture registry (test-only).",
        "sources": [{"namespace": "LAUNCH", "path": PLAN, "extractors": ["work-unit-bullet"]}],
    }, indent=2) + "\n", encoding="utf-8")
    (root / CAPS).write_text(_caps(1), encoding="utf-8")

    obl.sync(root)  # materialize LC0.6 + LC0.9 as declared (OPEN)
    git(root, "add", "-A")
    git(root, "commit", "-m", "chore: fixture base")
    base_sha = git(root, "rev-parse", "HEAD")

    target = PHANTOM_SHA if phantom_target else base_sha
    receipt = _seal_receipt(target, gate_verdict, new_failures)
    rid = receipt["receipt_id"]
    receipt_dir = root / obl.DURABLE_RECEIPTS_RELATIVE
    receipt_dir.mkdir(parents=True, exist_ok=True)
    (receipt_dir / f"{rid}.json").write_text(
        json.dumps(receipt, sort_keys=True) + "\n", encoding="utf-8",
    )
    obl._append_events(root, [{
        "event": "CERTIFIED", "ts": "2026-09-24T00:00:00Z", "obligation_id": "OBL-LAUNCH-LC0.6",
        "evidence": {"type": "check-receipt", "receipt_id": rid, "gate_verdict": gate_verdict},
    }])

    (root / "tools").mkdir(parents=True, exist_ok=True)
    (root / "tools" / "new_feature.py").write_text("FEATURE = True\n", encoding="utf-8")
    (root / CAPS).write_text(_caps(2), encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-m", "feat: fixture head\n\nWork-Unit: LC0.6")
    head_sha = git(root, "rev-parse", "HEAD")
    return {"root": root, "base": base_sha, "head": head_sha, "receipt_id": rid}


def _skel(base: str, head: str) -> dict:
    return {
        "schema": wr.WAVE_REPORT_SCHEMA,
        "base_sha": base, "head_sha": head,
        "work_unit_ids": [], "changed_files": [], "evidence_receipts": [],
        "test_check_results": [],
        "capability_deltas": {"added": [], "removed": [], "changed": []},
        "unresolved_obligations": [], "regressions": [],
        "verifier": {"identity": "test", "source": "deterministic-kernel"},
    }


class WaveReportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-lc07-")
        self.addCleanup(self._tmp.cleanup)
        self.fixture = make_report_repo(Path(self._tmp.name) / "valid")
        self.root = self.fixture["root"]
        self.base = self.fixture["base"]
        self.head = self.fixture["head"]
        self.report = wr.generate(self.root, base=self.base, head=self.head)

    def test_valid_complete_wave_report(self):
        ok, reason = wr.validate(self.root, self.report, expected_base=self.base, expected_head=self.head)
        self.assertTrue(ok, reason)
        # Required fields, derived from canonical state:
        self.assertEqual(self.report["base_sha"], self.base)
        self.assertEqual(self.report["head_sha"], self.head)
        self.assertEqual(self.report["work_unit_ids"], ["LC0.6"])
        self.assertIn("tools/new_feature.py", self.report["changed_files"])
        self.assertEqual(self.report["evidence_receipts"], [self.fixture["receipt_id"]])
        self.assertEqual(self.report["test_check_results"][0]["verdict"], "PASS")
        self.assertEqual(self.report["capability_deltas"]["added"], ["Beta"])
        self.assertEqual(
            self.report["capability_deltas"]["changed"],
            [{"name": "Alpha", "from_verification": "VERIFIED", "to_verification": "PARTIAL"}],
        )
        self.assertIn("OBL-LAUNCH-LC0.9", self.report["unresolved_obligations"])
        self.assertEqual(self.report["regressions"], [])
        self.assertEqual(self.report["verifier"]["source"], "deterministic-kernel")

    def test_wrong_base_sha_rejected(self):
        tampered = dict(self.report, base_sha="1" * 40)
        ok, reason = wr.validate(self.root, tampered, expected_base=self.base, expected_head=self.head)
        self.assertFalse(ok)
        self.assertIn("wrong base", reason)

    def test_wrong_head_sha_rejected(self):
        tampered = dict(self.report, head_sha="2" * 40)
        ok, reason = wr.validate(self.root, tampered, expected_base=self.base, expected_head=self.head)
        self.assertFalse(ok)
        self.assertIn("wrong head", reason)

    def test_omitted_work_unit_rejected(self):
        tampered = dict(self.report, work_unit_ids=[])
        ok, reason = wr.validate(self.root, tampered, expected_base=self.base, expected_head=self.head)
        self.assertFalse(ok)
        self.assertIn("work_unit_ids mismatch", reason)

    def test_fabricated_changed_file_rejected(self):
        tampered = dict(self.report, changed_files=self.report["changed_files"] + ["tools/fabricated.py"])
        ok, reason = wr.validate(self.root, tampered, expected_base=self.base, expected_head=self.head)
        self.assertFalse(ok)
        self.assertIn("changed_files mismatch", reason)

    def test_missing_receipt_rejected(self):
        rid = self.report["evidence_receipts"][0]
        (self.root / obl.DURABLE_RECEIPTS_RELATIVE / f"{rid}.json").unlink()
        ok, reason = wr.validate(self.root, self.report, expected_base=self.base, expected_head=self.head)
        self.assertFalse(ok, reason)
        # R1: a vanished cited receipt is inadmissible, so recomputation drops it
        # from canonical evidence — rejection must name THAT claim (the report
        # cites a receipt canonical no longer has), never merely an empty report.
        self.assertIn("evidence_receipts mismatch", reason)
        self.assertIn(rid, reason)
        admissible, why = obl._closure_receipt_admissible(
            self.root, {"type": "check-receipt", "receipt_id": rid},
        )
        self.assertFalse(admissible, "the missing receipt must be inadmissible at the R1 layer")
        self.assertIn("does not exist", why)

    def test_mismatched_receipt_rejected(self):
        rid = self.report["evidence_receipts"][0]
        path = self.root / obl.DURABLE_RECEIPTS_RELATIVE / f"{rid}.json"
        receipt = json.loads(path.read_text(encoding="utf-8"))
        receipt["gate_verdict"] = "FAIL"  # tamper content -> digest no longer verifies
        path.write_text(json.dumps(receipt, sort_keys=True) + "\n", encoding="utf-8")
        ok, reason = wr.validate(self.root, self.report, expected_base=self.base, expected_head=self.head)
        self.assertFalse(ok, reason)
        # R1: the tampered receipt fails digest verification, is inadmissible and
        # drops out of canonical evidence — rejection must name the receipt claim.
        self.assertIn("evidence_receipts mismatch", reason)
        self.assertIn(rid, reason)
        admissible, why = obl._closure_receipt_admissible(
            self.root, {"type": "check-receipt", "receipt_id": rid},
        )
        self.assertFalse(admissible, "a tampered receipt must be inadmissible at the R1 layer")
        self.assertIn("failed verification", why)

    def test_stale_receipt_rejected(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc07-stale-") as tmp:
            fixture = make_report_repo(Path(tmp) / "stale", phantom_target=True)
            root, base, head = fixture["root"], fixture["base"], fixture["head"]
            # A stale receipt must not yield an authoritative report...
            with self.assertRaises(wr.WaveReportError) as caught:
                wr.generate(root, base=base, head=head)
            self.assertIn("stale", str(caught.exception))
            # ...and a claimed report is rejected by recomputation.
            skel = _skel(base, head)
            ok, reason = wr.validate(root, skel, expected_base=base, expected_head=head)
            self.assertFalse(ok)
            self.assertIn("stale", reason)

    def test_false_pass_result_rejected(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc07-fail-") as tmp:
            fixture = make_report_repo(Path(tmp) / "fail", gate_verdict="FAIL")
            root, base, head = fixture["root"], fixture["base"], fixture["head"]
            report = wr.generate(root, base=base, head=head)
            # Reality on disk is still FAIL…
            stored = json.loads(
                (root / obl.DURABLE_RECEIPTS_RELATIVE / f"{fixture['receipt_id']}.json")
                .read_text(encoding="utf-8")
            )
            self.assertEqual(stored["gate_verdict"], "FAIL")
            # …so under R1 that FAIL-gated certification never projects at all:
            # canonical carries no PASS result for it and the obligation stays
            # unresolved (pre-R1 it was CERTIFIED-with-FAIL and canonical carried
            # a FAIL row; the same invariant, at the stronger locus).
            self.assertEqual(report["test_check_results"], [])
            self.assertEqual(report["evidence_receipts"], [])
            self.assertIn("OBL-LAUNCH-LC0.6", report["unresolved_obligations"])
            # Reality is FAIL; claiming PASS must be rejected — non-vacuously:
            # the claim invents a PASS row for a receipt canonical excludes.
            tampered = dict(report, test_check_results=[{
                "receipt_id": fixture["receipt_id"], "verdict": "PASS",
                "source": "check-receipt",
            }])
            ok, reason = wr.validate(root, tampered, expected_base=base, expected_head=head)
            self.assertFalse(ok, "a claimed PASS result must not survive recomputation")
            self.assertIn("test_check_results mismatch", reason)
            self.assertIn(fixture["receipt_id"], reason)

    def test_capability_delta_mismatch_rejected(self):
        tampered = dict(
            self.report,
            capability_deltas=dict(self.report["capability_deltas"], added=["Gamma"]),
        )
        ok, reason = wr.validate(self.root, tampered, expected_base=self.base, expected_head=self.head)
        self.assertFalse(ok)
        self.assertIn("capability_deltas mismatch", reason)

    def test_unresolved_obligation_mismatch_rejected(self):
        tampered = dict(self.report, unresolved_obligations=[])
        ok, reason = wr.validate(self.root, tampered, expected_base=self.base, expected_head=self.head)
        self.assertFalse(ok)
        self.assertIn("unresolved_obligations mismatch", reason)

    def test_hidden_regression_rejected(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc07-regress-") as tmp:
            fixture = make_report_repo(
                Path(tmp) / "regress", new_failures={"runtime-unittest": ["test_new.regression"]},
            )
            root, base, head = fixture["root"], fixture["base"], fixture["head"]
            report = wr.generate(root, base=base, head=head)
            self.assertTrue(report["regressions"], "fixture receipt carries an explicit new_failure")
            tampered = dict(report, regressions=[])  # hide the regression
            ok, reason = wr.validate(root, tampered, expected_base=base, expected_head=head)
            self.assertFalse(ok)
            self.assertIn("regressions mismatch", reason)

    def test_missing_verifier_rejected(self):
        tampered = {k: v for k, v in self.report.items() if k != "verifier"}
        ok, reason = wr.validate(self.root, tampered, expected_base=self.base, expected_head=self.head)
        self.assertFalse(ok)
        self.assertIn("verifier", reason)

    def test_missing_required_field_rejected(self):
        tampered = {k: v for k, v in self.report.items() if k != "changed_files"}
        ok, reason = wr.validate(self.root, tampered, expected_base=self.base, expected_head=self.head)
        self.assertFalse(ok)
        self.assertIn("missing required field", reason)

    def test_deterministic_repeatability(self):
        a = wr.generate(self.root, base=self.base, head=self.head)
        b = wr.generate(self.root, base=self.base, head=self.head)
        self.assertEqual(a, b)
        self.assertEqual(wr.dumps(a), wr.dumps(b))

    def test_non_ancestor_base_rejected(self):
        # head cannot be the base of its own parent -> wrong range.
        ok, reason = wr.validate(
            self.root, _skel(self.head, self.base), expected_base=self.head, expected_head=self.base,
        )
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
