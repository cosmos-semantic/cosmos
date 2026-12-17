"""G-08 (rule registry), G-09 (handover ledger, bookkeeping PR), and the Completes rule. Pure functions, no git."""
from __future__ import annotations

import json
import unittest

from tools import cosmos_gate_backlog as backlog
from tools import cosmos_gate_governance as gov

PRINCIPLES_BASE = "# P\n\n### G-01 — one\nold text\n\n### G-02 — two\nkeep\n"
PRINCIPLES_NEW_RULE = PRINCIPLES_BASE + "\n### G-99 — a new rule\nbody\n"
PRINCIPLES_EDITED = PRINCIPLES_BASE.replace("old text", "new text")
REGISTRY_OK = json.dumps({"rules": [{"rule": "G-99 a new rule", "status": "advisory", "reason": "documentation only"}]})
REGISTRY_UNKNOWN_CHECK = json.dumps({"rules": [{"rule": "G-99 a new rule", "status": "enforced",
                                                "checks": ["gate:made-up (nope)"]}]})
REGISTRY_REAL_CHECK = json.dumps({"rules": [{"rule": "G-99 a new rule", "status": "enforced",
                                             "checks": ["gate:enforcement-registry (this check)"]}]})


class RegistryTests(unittest.TestCase):
    def test_a_rule_added_without_an_entry_is_refused(self):
        r = gov.registry_result(PRINCIPLES_BASE, PRINCIPLES_NEW_RULE, "", "", json.dumps({"rules": []}))
        self.assertEqual(r["status"], "fail")
        self.assertIn("G-99 has no entry", r["tail"])

    def test_an_advisory_entry_with_a_reason_is_accepted(self):
        r = gov.registry_result(PRINCIPLES_BASE, PRINCIPLES_NEW_RULE, "", "", REGISTRY_OK)
        self.assertEqual(r["status"], "pass")

    def test_an_enforced_entry_must_name_a_check_the_gate_has(self):
        r = gov.registry_result(PRINCIPLES_BASE, PRINCIPLES_NEW_RULE, "", "", REGISTRY_UNKNOWN_CHECK)
        self.assertEqual(r["status"], "fail")
        self.assertIn("gate:made-up", r["tail"])

    def test_an_enforced_entry_naming_a_real_check_is_accepted(self):
        r = gov.registry_result(PRINCIPLES_BASE, PRINCIPLES_NEW_RULE, "", "", REGISTRY_REAL_CHECK)
        self.assertEqual(r["status"], "pass")

    def test_an_edited_rule_needs_an_entry_too(self):
        r = gov.registry_result(PRINCIPLES_BASE, PRINCIPLES_EDITED, "", "", json.dumps({"rules": []}))
        self.assertIn("G-01", r["tail"])

    def test_a_change_to_no_rule_passes(self):
        r = gov.registry_result(PRINCIPLES_BASE, PRINCIPLES_BASE + "\n## Notes\n\nA note, not a rule.\n", "", "",
                                json.dumps({"rules": []}))
        self.assertEqual(r["status"], "pass")


HANDOVER_BASE = json.dumps({"duties": [
    {"id": "H-01", "status": "held", "held_by": "agent", "taken_over_by": "cosmos next", "backlog": "F-013"},
    {"id": "H-02", "status": "handed_over", "held_by": "gate", "taken_over_by": "gate", "backlog": "F-013"}]})
BACKLOG_OPEN = json.dumps({"items": [{"id": "F-013", "kind": "feature", "status": "open"}]})


class LedgerTests(unittest.TestCase):
    def ledger(self, head_handover, bookkeeping=False):
        return gov.ledger_result(HANDOVER_BASE, head_handover, backlog.parse_backlog(BACKLOG_OPEN), bookkeeping)

    def edited(self, change):
        data = json.loads(HANDOVER_BASE)
        change(data["duties"])
        return json.dumps(data)

    def test_the_count_of_agent_held_duties_is_reported(self):
        self.assertEqual(gov.agent_held_count(HANDOVER_BASE), (1, 2))
        self.assertIn("agent-held duties: 1 of 2", self.ledger(HANDOVER_BASE)["tail"])

    def test_deleting_a_held_duty_is_refused(self):
        result = self.ledger(self.edited(lambda d: d.pop(0)))  # H-01 is held on main
        self.assertEqual(result["status"], "fail")
        self.assertIn("H-01 is on main and may not be removed", result["tail"])

    def test_handing_one_back_and_deleting_another_is_refused(self):
        def change(duties):
            duties[1]["status"] = "held"  # H-02 handed_over -> held: revert
            duties.pop(0)                  # H-01 deleted to keep the count flat
        result = self.ledger(self.edited(change))
        self.assertEqual(result["status"], "fail")
        self.assertIn("H-02 is handed_over on main", result["tail"])

    def test_reverting_a_handed_over_duty_is_refused(self):
        def change(duties):
            duties[1]["status"] = "held"
        result = self.ledger(self.edited(change))
        self.assertEqual(result["status"], "fail")
        self.assertIn("H-02 is handed_over on main and may not become held", result["tail"])

    def test_renaming_a_duty_id_is_a_removal_and_is_refused(self):
        def change(duties):
            duties[0]["id"] = "H-99"
        self.assertEqual(self.ledger(self.edited(change))["status"], "fail")

    def test_blanking_the_takeover_mechanism_of_a_held_duty_is_refused(self):
        def change(duties):
            duties[0]["taken_over_by"] = ""
        self.assertIn("lost its taken_over_by", self.ledger(self.edited(change))["tail"])

    def test_a_held_duty_whose_backlog_item_disappears_is_refused(self):
        self.assertEqual(gov.ledger_result(HANDOVER_BASE, HANDOVER_BASE, {}, False)["status"], "fail")

    def test_a_new_held_duty_with_a_takeover_and_an_open_backlog_item_is_accepted(self):
        def change(duties):
            duties.append({"id": "H-03", "status": "held", "held_by": "agent", "taken_over_by": "gate",
                           "backlog": "F-013"})
        result = self.ledger(self.edited(change))
        self.assertEqual(result["status"], "pass")
        self.assertIn("agent-held duties: 2 of 3", result["tail"])

    def test_a_new_held_duty_without_taken_over_by_is_refused(self):
        def change(duties):
            duties.append({"id": "H-03", "status": "held", "held_by": "agent", "backlog": "F-013"})
        self.assertIn("without taken_over_by", self.ledger(self.edited(change))["tail"])

    def test_a_new_held_duty_on_a_closed_backlog_item_is_refused(self):
        def change(duties):
            duties.append({"id": "H-03", "status": "held", "held_by": "agent", "taken_over_by": "gate",
                           "backlog": "F-999"})
        self.assertIn("no open backlog item", self.ledger(self.edited(change))["tail"])

    def test_a_pr_that_sets_a_duty_handed_over_is_refused(self):
        def change(duties):
            duties[0]["status"] = "handed_over"
        result = self.ledger(self.edited(change))
        self.assertEqual(result["status"], "fail")
        self.assertIn("only the gate's bookkeeping PR", result["tail"])

    def test_the_bookkeeping_PR_may_flip_a_held_duty_to_handed_over(self):
        def change(duties):
            duties[0]["status"] = "handed_over"
        self.assertEqual(self.ledger(self.edited(change), bookkeeping=True)["status"], "pass")

    def test_the_bookkeeping_PR_still_may_not_delete_a_duty(self):
        def change(duties):
            duties.pop(0)
        self.assertEqual(self.ledger(self.edited(change), bookkeeping=True)["status"], "fail")


BACKLOG_BASE = json.dumps({"items": [
    {"id": "F-110", "kind": "feature", "status": "open", "title": "t", "proof": "python -m unittest x"},
    {"id": "F-111", "kind": "feature", "status": "open", "title": "u"}]})
BACKLOG_CLOSED_110 = json.dumps({"items": [
    {"id": "F-110", "kind": "feature", "status": "done", "title": "t", "proof": "python -m unittest x",
     "done_by": "cosmos gate: PR #10 at abc on 2026-10-11"},
    {"id": "F-111", "kind": "feature", "status": "open", "title": "u"}]})
BACKLOG_RETITLED = json.dumps({"items": [
    {"id": "F-110", "kind": "feature", "status": "open", "title": "a different title", "proof": "python -m unittest x"},
    {"id": "F-111", "kind": "feature", "status": "open", "title": "u"}]})


class BookkeepingTests(unittest.TestCase):
    def check(self, head_backlog, changed=("docs/backlog.json",), handover=None):
        return gov.bookkeeping_result("F-110", BACKLOG_BASE, head_backlog, None, handover, list(changed))

    def test_closing_the_named_item_is_accepted(self):
        self.assertEqual(self.check(BACKLOG_CLOSED_110)["status"], "pass")

    def test_changing_any_other_field_is_refused(self):
        result = self.check(BACKLOG_RETITLED)
        self.assertEqual(result["status"], "fail")
        self.assertIn("also changes title", result["tail"])

    def test_changing_another_item_is_refused(self):
        other = json.loads(BACKLOG_CLOSED_110)
        other["items"][1]["status"] = "done"
        result = self.check(json.dumps(other))
        self.assertEqual(result["status"], "fail")
        self.assertIn("F-111", result["tail"])

    def test_touching_a_file_other_than_the_two_ledgers_is_refused(self):
        self.assertEqual(self.check(BACKLOG_CLOSED_110, changed=("docs/PRINCIPLES.md",))["status"], "fail")


class CompletesTests(unittest.TestCase):
    STEPS = [{"name": "test:x", "kind": "required", "class": "test", "argv": ["py", "-m", "unittest", "runtime.tests.x"]}]

    def test_an_item_with_a_gate_check_proof_closes_when_that_check_passed(self):
        body = "Backlog: F-110\nCompletes: F-110\nNow possible: x\nProof: python -m unittest runtime.tests.x"
        self.assertEqual(backlog.declared(body)["completes"], "F-110")
        proven = json.dumps({"items": [{"id": "F-110", "kind": "feature", "status": "open", "title": "t", "proof": "python -m unittest runtime.tests.x"}]})
        result = backlog.completes_result(proven, proven, "F-110", self.STEPS, {"test:x": True})
        self.assertEqual(result["status"], "pass")

    def test_an_item_whose_proof_is_not_a_gate_check_cannot_be_auto_closed(self):
        tbd = json.dumps({"items": [{"id": "F-112", "kind": "feature", "status": "open", "title": "t",
                                     "proof": "to be defined with the milestone"}]})
        result = backlog.completes_result(tbd, tbd, "F-112", self.STEPS, {"test:x": True})
        self.assertEqual(result["status"], "fail")
        self.assertIn("cannot be auto-closed", result["tail"])

    def test_a_proof_check_that_did_not_pass_blocks_the_close(self):
        result = backlog.completes_result(BACKLOG_BASE, BACKLOG_BASE, "F-110", self.STEPS, {"test:x": False})
        self.assertEqual(result["status"], "fail")


if __name__ == "__main__":
    unittest.main()
