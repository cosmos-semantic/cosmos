"""Regression guards for the Obligation Registry (W0.5.01, decision D16, audit RC-8).

Commitments must never evaporate, and agents must never certify themselves:
a checkbox tick yields CLAIMED_UNCERTIFIED, never CERTIFIED; closure needs a
verified check receipt bound to a Work-Unit commit, or an attested decision.
"""
from __future__ import annotations

import json
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_obligations as obl
from tools.cosmos_check_runner import seal_receipt

REPO_ROOT = Path(__file__).resolve().parents[2]


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
        check=True, capture_output=True, text=True, timeout=60,
    ).stdout.strip()


class ObligationTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-obligations-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.write_sources([
            {"namespace": "PROGRAM", "path": "docs/TRACKER.md", "extractors": ["checkbox"]},
            {"namespace": "PROGRAM", "path": "docs/PROGRAM.md", "extractors": ["findings-table", "work-unit-table", "ruling-table"]},
        ])

    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def write_sources(self, sources):
        self.write(str(obl.SOURCES_RELATIVE), json.dumps({"schema": obl.SOURCES_SCHEMA, "sources": sources}))

    def registry(self):
        return obl.load_registry(self.root)


class ExtractionTests(ObligationTestBase):
    def test_checkbox_states_ids_and_joined_ids(self):
        text = (
            "# Tracker\n\n## W1a\n"
            "- [x] W1a.07 Evidence tool hardened\n"
            "- [~] W1a.08 Authority work\n"
            "- [!] W0.11 Verify plan tier\n"
            "- [ ] OBL: capture is slow\n"
            "- [x] **D30-A guard implemented** (tests)\n"
            "- [~] W1a.05+W1a.10 helper agent review\n"
        )
        cites = obl.extract_text(text, path="docs/TRACKER.md", namespace="PROGRAM", extractors=["checkbox"])
        by_id = {c.obligation_id: c for c in cites}
        self.assertEqual(by_id["OBL-PROGRAM-W1a.07"].state, obl.CITE_DONE)
        self.assertEqual(by_id["OBL-PROGRAM-W1a.08"].state, obl.CITE_IN_PROGRESS)
        self.assertEqual(by_id["OBL-PROGRAM-W0.11"].state, obl.CITE_WAITING)
        self.assertIn("OBL-PROGRAM-D30-A", by_id)
        self.assertIn("OBL-PROGRAM-W1a.05", by_id)
        self.assertIn("OBL-PROGRAM-W1a.10", by_id)
        hashed = [c for c in cites if c.local_id is None]
        self.assertEqual(len(hashed), 1)
        self.assertTrue(hashed[0].obligation_id.startswith("OBL-PROGRAM-H"))

    def test_continuation_lines_join_the_item(self):
        text = "- [ ] Billing proposal fits existing policy (free\n  tier unchanged).\n- [ ] Next item\n"
        cites = obl.extract_text(text, path="x.md", namespace="GA", extractors=["checkbox"])
        self.assertEqual(len(cites), 2)
        self.assertIn("tier unchanged", cites[0].statement)

    def test_findings_table_skips_exists_and_keeps_code_pipes(self):
        text = (
            "| ID | Finding | Status | Sev | Evidence |\n|---|---|---|---|---|\n"
            "| A1 | Works fine | EXISTS | P2 | x |\n"
            "| C3 | Key = `sha256(domain | path)` forgeable | BROKEN | P0 | y |\n"
            "| D5 | Direct commits to main | P0 (process) | git log |\n"
        )
        cites = obl.extract_text(text, path="p.md", namespace="PROGRAM", extractors=["findings-table"])
        ids = {c.obligation_id: c for c in cites}
        self.assertNotIn("OBL-PROGRAM-AUDIT-A1", ids)
        self.assertIn("sha256(domain | path)", ids["OBL-PROGRAM-AUDIT-C3"].statement)
        self.assertEqual(ids["OBL-PROGRAM-AUDIT-C3"].severity, "P0")
        self.assertEqual(ids["OBL-PROGRAM-AUDIT-D5"].state, obl.CITE_OPEN)

    def test_priority_plan_ids_are_work_units(self):
        text = "| ID | Task | Owner |\n|---|---|---|\n| P0.1 | Serving plane live | lead |\n| P12.3a | Later | sub-agent |\n| Px | not an id | lead |\n"
        cites = obl.extract_text(text, path="docs/PLAN.md", namespace="PROGRAM", extractors=["work-unit-table"])
        self.assertEqual(sorted(c.obligation_id for c in cites), ["OBL-PROGRAM-P0.1", "OBL-PROGRAM-P12.3a"])

    def test_historical_documents_declare_no_obligations(self):
        text = "# Old\n\n- [ ] W9.99 never\n\n<!-- cosmos:historical: superseded -->\n"
        self.assertEqual(obl.extract_text(text, path="o.md", namespace="PROGRAM", extractors=["checkbox"]), [])

    def test_sources_validation_fails_closed(self):
        for bad in (
            {"namespace": "PROGRAM", "path": "/abs.md", "extractors": ["checkbox"]},
            {"namespace": "PROGRAM", "path": "../outside.md", "extractors": ["checkbox"]},
            {"namespace": "bad ns", "path": "a.md", "extractors": ["checkbox"]},
            {"namespace": "PROGRAM", "path": "a.md", "extractors": ["guess"]},
        ):
            self.write_sources([bad])
            with self.assertRaises(obl.ObligationError, msg=str(bad)):
                obl.load_sources(self.root)

    def test_repository_sources_are_valid_and_present(self):
        sources = obl.load_sources(REPO_ROOT)
        missing = [s["path"] for s in sources if not (REPO_ROOT / s["path"]).is_file()]
        self.assertEqual(missing, [])


class LedgerTests(ObligationTestBase):
    def test_sync_is_idempotent_and_a_tick_is_never_certification(self):
        self.write("docs/TRACKER.md", "- [ ] W1a.07 Evidence tool\n")
        first = obl.sync(self.root)
        self.assertEqual(first["by_event"], {"OPENED": 1, "CITATION_ADDED": 1})
        self.assertEqual(obl.sync(self.root)["appended"], 0)
        self.write("docs/TRACKER.md", "- [x] W1a.07 Evidence tool hardened (reworded)\n")
        obl.sync(self.root)
        obligation = self.registry()["OBL-PROGRAM-W1a.07"]
        self.assertEqual(obligation.state, obl.CLAIMED_UNCERTIFIED)
        self.assertEqual(len(self.registry()), 1)

    def test_removed_source_line_is_flagged_never_closed(self):
        self.write("docs/TRACKER.md", "- [ ] W2.01 Build kernel\n- [ ] OBL: something planned\n")
        obl.sync(self.root)
        self.write("docs/TRACKER.md", "# Tracker rewritten\n")
        result = obl.sync(self.root)
        self.assertEqual(result["by_event"], {"CITATION_MISSING": 2})
        for obligation in self.registry().values():
            self.assertEqual(obligation.state, obl.OPEN)
            self.assertTrue(obligation.missing_citations)
        (self.root / "docs/TRACKER.md").unlink()
        self.assertIn("docs/TRACKER.md", obl.sync(self.root)["missing_sources"])
        self.assertEqual(obl.status(self.root)["source_missing"], 2)

    def test_reworded_unidentified_item_opens_new_and_flags_old(self):
        self.write("docs/TRACKER.md", "- [ ] OBL: capture is slow\n")
        obl.sync(self.root)
        self.write("docs/TRACKER.md", "- [ ] OBL: capture takes 80 s\n")
        obl.sync(self.root)
        registry = self.registry()
        self.assertEqual(len(registry), 2)
        self.assertEqual(sum(1 for o in registry.values() if o.missing_citations), 1)

    def test_conflicting_citations_are_flagged(self):
        self.write("docs/TRACKER.md", "- [x] W1a.07 Done here\n")
        self.write("docs/OTHER.md", "- [ ] W1a.07 Still open here\n")
        self.write_sources([
            {"namespace": "PROGRAM", "path": "docs/TRACKER.md", "extractors": ["checkbox"]},
            {"namespace": "PROGRAM", "path": "docs/OTHER.md", "extractors": ["checkbox"]},
        ])
        obl.sync(self.root)
        obligation = self.registry()["OBL-PROGRAM-W1a.07"]
        self.assertEqual(obligation.state, obl.OPEN)
        self.assertTrue(obligation.conflicting_citations)

    def test_tampered_ledger_blocks_reads_and_appends(self):
        self.write("docs/TRACKER.md", "- [ ] W1a.07 Evidence tool\n- [ ] W1a.08 Authority\n")
        obl.sync(self.root)
        ledger = obl.ledger_path(self.root)
        lines = ledger.read_text(encoding="utf-8").splitlines()
        event = json.loads(lines[1])
        event["citation"]["state"] = "done"
        lines[1] = json.dumps(event, sort_keys=True)
        ledger.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertFalse(obl.verify_ledger(self.root)["chain_valid"])
        with self.assertRaises(obl.ObligationError):
            obl.load_registry(self.root)
        self.write("docs/TRACKER.md", "- [ ] W1a.07 Evidence tool\n- [ ] W1a.08 Authority\n- [ ] W1a.09 More\n")
        with self.assertRaises(obl.ObligationError):
            obl.sync(self.root)


class ClosureTests(ObligationTestBase):
    def setUp(self):
        super().setUp()
        _git(self.root, "init", "-q")
        self.write("docs/TRACKER.md", "- [x] W1a.07 Evidence tool hardened\n- [ ] W1a.08 Authority\n- [x] OBL: no id here\n")
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-q", "-m", "work\n\nWork-Unit: W1a.07")
        self.commit = _git(self.root, "rev-parse", "HEAD")
        obl.sync(self.root)

    def receipt(self, **overrides) -> str:
        body = {
            "schema": "cosmos.check-receipt/1", "runner_version": "1.0.0",
            "target": {"commit": self.commit, "includes_uncommitted": False},
            "checks": [], "verdict": "PASS", "gate_verdict": "PASS",
        }
        body.update(overrides)
        sealed = seal_receipt(body)
        directory = self.root / obl.RECEIPTS_RELATIVE
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{sealed['receipt_id']}.json").write_text(json.dumps(sealed), encoding="utf-8")
        return sealed["receipt_id"]

    def test_certify_with_verified_receipt_and_work_unit_commit(self):
        result = obl.certify(self.root, "OBL-PROGRAM-W1a.07", self.receipt())
        self.assertEqual(result["state"], obl.CERTIFIED)
        self.assertEqual(result["evidence"]["work_unit_commits"], [self.commit])
        self.assertEqual(self.registry()["OBL-PROGRAM-W1a.07"].state, obl.CERTIFIED)
        with self.assertRaises(obl.ObligationError):
            obl.certify(self.root, "OBL-PROGRAM-W1a.07", self.receipt())

    def test_auto_certify_ticks_the_box_from_a_verified_receipt(self):
        # EFF-1: the system certifies every obligation the receipt is bound to,
        # with no per-obligation manual step.
        result = obl.auto_certify(self.root, self.receipt())
        self.assertIn("OBL-PROGRAM-W1a.07", result["certified"])
        self.assertEqual(self.registry()["OBL-PROGRAM-W1a.07"].state, obl.CERTIFIED)
        # Idempotent: a second run certifies nothing new, and never raises.
        again = obl.auto_certify(self.root, self.receipt())
        self.assertEqual(again["certified"], [])
        self.assertTrue(any("already" in s["reason"] for s in again["skipped"]))

    def test_certify_writes_durable_receipt_copy_outside_gitignored_state(self):
        receipt_id = self.receipt()
        result = obl.certify(self.root, "OBL-PROGRAM-W1a.07", receipt_id)
        durable_path = self.root / obl.DURABLE_RECEIPTS_RELATIVE / f"{receipt_id}.json"
        self.assertTrue(durable_path.exists())
        ephemeral_path = self.root / obl.RECEIPTS_RELATIVE / f"{receipt_id}.json"
        durable = json.loads(durable_path.read_text(encoding="utf-8"))
        ephemeral = json.loads(ephemeral_path.read_text(encoding="utf-8"))
        self.assertEqual(durable, ephemeral)
        self.assertEqual(
            result["evidence"]["durable_copy"],
            f"governance/obligations/receipts/{receipt_id}.json",
        )

    def test_certify_rejects_missing_forged_failed_and_uncommitted_receipts(self):
        with self.assertRaises(obl.ObligationError):
            obl.certify(self.root, "OBL-PROGRAM-W1a.07", "chk-00000000000000000000")
        forged = self.receipt()
        path = self.root / obl.RECEIPTS_RELATIVE / f"{forged}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["gate_verdict"] = "PASS"
        data["verdict"] = "FAIL"  # content edited after sealing
        path.write_text(json.dumps(data), encoding="utf-8")
        for receipt in (
            forged,
            self.receipt(gate_verdict="FAIL"),
            self.receipt(target={"commit": self.commit, "includes_uncommitted": True}),
            self.receipt(target={"commit": "f" * 40, "includes_uncommitted": False}),
            "../../escape",
        ):
            with self.assertRaises(obl.ObligationError, msg=receipt):
                obl.certify(self.root, "OBL-PROGRAM-W1a.07", receipt)
        self.assertEqual(self.registry()["OBL-PROGRAM-W1a.07"].state, obl.CLAIMED_UNCERTIFIED)

    def test_certify_requires_work_unit_trailer_and_done_source(self):
        receipt = self.receipt()
        with self.assertRaises(obl.ObligationError):  # source still says open
            obl.certify(self.root, "OBL-PROGRAM-W1a.08", receipt)
        self.write("docs/TRACKER.md", "- [x] W1a.07 Evidence tool hardened\n- [x] W1a.08 Authority\n- [x] OBL: no id here\n")
        obl.sync(self.root)
        with self.assertRaises(obl.ObligationError) as ctx:  # no commit names W1a.08
            obl.certify(self.root, "OBL-PROGRAM-W1a.08", receipt)
        self.assertIn("Work-Unit: W1a.08", str(ctx.exception))
        hashed = next(o for o in self.registry() if o.startswith("OBL-PROGRAM-H"))
        with self.assertRaises(obl.ObligationError):  # no work-unit id at all
            obl.certify(self.root, hashed, receipt)

    def test_certified_obligation_reopens_when_source_reverts(self):
        obl.certify(self.root, "OBL-PROGRAM-W1a.07", self.receipt())
        self.write("docs/TRACKER.md", "- [ ] W1a.07 Evidence tool hardened\n- [ ] W1a.08 Authority\n- [x] OBL: no id here\n")
        result = obl.sync(self.root)
        self.assertEqual(result["by_event"].get("REOPENED"), 1)
        obligation = self.registry()["OBL-PROGRAM-W1a.07"]
        self.assertEqual(obligation.state, obl.OPEN)
        self.assertIsNone(obligation.closure)

    def test_cancel_requires_committed_attested_decision_naming_obligation(self):
        decision = "governance/decisions/DEC-TEST-01.md"
        with self.assertRaises(obl.ObligationError):  # not committed
            self.write(decision, "# DEC\n\n**Status:** ATTESTED\n\nCancels OBL-PROGRAM-W1a.08.\n")
            obl.cancel(self.root, "OBL-PROGRAM-W1a.08", decision)
        self.write(decision, "# DEC\n\n**Status:** DRAFT\n\nCancels OBL-PROGRAM-W1a.08.\n")
        _git(self.root, "add", decision)
        _git(self.root, "commit", "-q", "-m", "draft decision")
        with self.assertRaises(obl.ObligationError):  # draft
            obl.cancel(self.root, "OBL-PROGRAM-W1a.08", decision)
        for bad in ("../outside.md", "docs/TRACKER.md"):
            with self.assertRaises(obl.ObligationError):
                obl.cancel(self.root, "OBL-PROGRAM-W1a.08", bad)
        self.write(decision, "# DEC\n\n**Status:** ATTESTED\n\nCancels OBL-PROGRAM-W1a.08.\n")
        _git(self.root, "commit", "-q", "-am", "attest decision")
        result = obl.cancel(self.root, "OBL-PROGRAM-W1a.08", decision)
        self.assertEqual(result["state"], obl.CANCELLED)
        self.assertEqual(self.registry()["OBL-PROGRAM-W1a.08"].state, obl.CANCELLED)


if __name__ == "__main__":
    unittest.main()
