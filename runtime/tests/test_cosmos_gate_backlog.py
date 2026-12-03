"""Feature-first, enforced (G-05): the claim, the item rules, the peripheral rule, the Proof mapping, the done rules.
Pure functions only: no git, no PR, no window."""
from __future__ import annotations

import json
import unittest

from tools import cosmos_gate_backlog as backlog

BACKLOG = {"schema": "x", "rule": "x", "items": [
    {"id": "F-100", "kind": "feature", "status": "open", "title": "Price by unit"},
    {"id": "F-101", "kind": "feature", "status": "done", "title": "Old feature"},
    {"id": "P-200", "kind": "peripheral", "status": "open", "title": "Cosmetic"},
    {"id": "X-300", "kind": "failure", "status": "open", "title": "A user-visible failure"},
]}
HEAD = json.dumps(BACKLOG)
ALL_DONE = json.dumps({"items": [dict(item, status="done") if item["id"] == "P-200" else item
                                 for item in BACKLOG["items"]]})
STEPS = [
    {"name": "compile", "kind": "required", "class": "compile", "argv": ["py", "-m", "compileall", "-q", "tools"]},
    {"name": "demo:m2_attach", "kind": "required", "class": "demo", "argv": ["ps", "-File", "scripts/demo/m2_attach.ps1"]},
    {"name": "test:test_cosmos_gate", "kind": "required", "class": "test",
     "argv": ["py", "-m", "unittest", "runtime.tests.test_cosmos_gate"]},
    {"name": "model:m2 -WithClaude", "kind": "advisory", "class": "model", "on_demand": True,
     "argv": ["ps", "-File", "scripts/demo/m4_remember.ps1", "-WithClaude"]},
]

# One check key is a proper prefix of another (the X-027 case): test:test_cosmos_gate's key is a prefix of
# test:test_cosmos_gate_multi's key. The matcher must resolve to the specific check.
PREFIX_STEPS = [
    {"name": "test:test_cosmos_gate", "kind": "required", "class": "test",
     "argv": ["python", "-m", "unittest", "runtime.tests.test_cosmos_gate"]},
    {"name": "test:test_cosmos_gate_multi", "kind": "required", "class": "test",
     "argv": ["python", "-m", "unittest", "runtime.tests.test_cosmos_gate_multi"]},
]


class ClaimTests(unittest.TestCase):
    def test_a_body_with_all_three_lines_is_accepted(self):
        body = "Backlog: F-100\nNow possible: A user prices by unit.\nProof: scripts/demo/m2_attach.ps1"
        self.assertEqual(backlog.claim_refusals(body), [])

    def test_each_missing_line_is_refused_with_no_capability_claimed(self):
        for body, missing in (("Now possible: x\nProof: scripts/demo/m2_attach.ps1", "Backlog"),
                              ("Backlog: F-100\nProof: scripts/demo/m2_attach.ps1", "Now possible"),
                              ("Backlog: F-100\nNow possible: x", "Proof"),
                              ("", "Backlog")):
            reasons = backlog.claim_refusals(body)
            self.assertTrue(reasons, body)
            self.assertTrue(all(r.startswith("no capability claimed") for r in reasons), reasons)
            self.assertTrue(any(missing in r for r in reasons), (missing, reasons))

    def test_the_backlog_id_must_be_an_F_X_or_P_id(self):
        self.assertTrue(backlog.claim_refusals("Backlog: banana\nNow possible: x\nProof: scripts/demo/m2_attach.ps1"))


class ItemTests(unittest.TestCase):
    def check(self, item_id, approved=False, proof_step="demo:m2_attach", head=HEAD, base=HEAD):
        ran = {"demo:m2_attach": True, "test:test_cosmos_gate": True, "compile": True}
        return {r["name"]: r for r in backlog.item_checks(head, base, item_id, approved, "x", proof_step, ran)}

    def test_an_open_feature_item_passes(self):
        self.assertEqual(self.check("F-100")["backlog:item"]["status"], "pass")

    def test_an_item_that_is_not_in_the_backlog_is_refused(self):
        result = self.check("F-999")["backlog:item"]
        self.assertEqual(result["status"], "fail")
        self.assertIn("no capability claimed", result["tail"])

    def test_a_done_item_is_refused(self):
        self.assertEqual(self.check("F-101")["backlog:item"]["status"], "fail")

    def test_an_item_done_on_main_is_refused_even_if_the_branch_says_open(self):
        result = self.check("P-200", base=ALL_DONE)["backlog:item"]
        self.assertEqual(result["status"], "fail")

    def test_a_peripheral_waits_while_a_feature_or_failure_item_is_open(self):
        result = self.check("P-200")["backlog:peripheral"]
        self.assertEqual(result["status"], "fail")
        self.assertIn("F-100", result["tail"])

    def test_an_owner_approved_peripheral_passes(self):
        self.assertEqual(self.check("P-200", approved=True)["backlog:peripheral"]["status"], "pass")

    def test_a_proof_that_names_no_required_check_is_refused(self):
        self.assertEqual(self.check("F-100", proof_step=None)["backlog:proof"]["status"], "fail")

    def test_a_proof_check_that_did_not_pass_is_refused(self):
        ran = {"demo:m2_attach": False}
        results = {r["name"]: r for r in backlog.item_checks(HEAD, HEAD, "F-100", False, "x", "demo:m2_attach", ran)}
        self.assertEqual(results["backlog:proof"]["status"], "fail")


class ProofMappingTests(unittest.TestCase):
    def test_a_proof_naming_a_required_demo_maps_to_it(self):
        self.assertEqual(backlog.proof_match("scripts/demo/m2_attach.ps1", STEPS), "demo:m2_attach")

    def test_a_proof_naming_a_required_test_module_maps_to_it(self):
        self.assertEqual(backlog.proof_match("python -m unittest runtime.tests.test_cosmos_gate", STEPS),
                         "test:test_cosmos_gate")

    def test_an_on_demand_or_advisory_check_is_not_a_proof(self):
        self.assertIsNone(backlog.proof_match("scripts/demo/m4_remember.ps1 -WithClaude", STEPS))

    def test_an_arbitrary_command_is_never_a_proof(self):
        self.assertIsNone(backlog.proof_match("rm -rf / && echo ok", STEPS))

    def test_an_exact_key_still_matches_its_own_check(self):  # X-027 control
        self.assertEqual(
            backlog.proof_match("python -m unittest runtime.tests.test_cosmos_gate", PREFIX_STEPS),
            "test:test_cosmos_gate",
        )

    def test_a_prefix_key_does_not_steal_the_longer_check(self):  # X-027 regression
        # test:test_cosmos_gate's key is a bare prefix of test:test_cosmos_gate_multi's key; the longer,
        # more specific check must win.
        self.assertEqual(
            backlog.proof_match("python -m unittest runtime.tests.test_cosmos_gate_multi", PREFIX_STEPS),
            "test:test_cosmos_gate_multi",
        )


class DoneRuleTests(unittest.TestCase):
    def test_a_pr_that_marks_an_item_done_is_refused(self):
        reasons = backlog.done_refusals(HEAD, ALL_DONE)
        self.assertTrue(reasons and "only the gate marks" in reasons[0])

    def test_an_unchanged_backlog_is_not_refused(self):
        self.assertEqual(backlog.done_refusals(HEAD, HEAD), [])

    def test_the_gate_marks_an_item_done_with_the_pr_sha_and_date(self):
        marked = json.loads(backlog.mark_done_text(HEAD, "F-100", 42, "abcdef1234567890", "2026-10-11"))
        item = [i for i in marked["items"] if i["id"] == "F-100"][0]
        self.assertEqual(item["status"], "done")
        self.assertIn("PR #42", item["done_by"])
        self.assertIn("abcdef123456", item["done_by"])
        self.assertIn("2026-10-11", item["done_by"])
        self.assertEqual(marked["schema"], "x")

    def test_marking_an_unknown_item_is_an_error(self):
        with self.assertRaises(KeyError):
            backlog.mark_done_text(HEAD, "F-999", 1, "abc", "2026-10-11")



class ParkingAndOrderChangeTests(unittest.TestCase):
    """F-009: parking an item and the owner's dispatch order are approved like a proof change; an unchanged backlog passes."""

    @staticmethod
    def backlog(items=None, order=None) -> str:
        data = {"schema": "x", "rule": "x", "items": [dict(i) for i in (items or BACKLOG["items"])]}
        if order is not None:
            data["order"] = order
        return json.dumps(data)

    @staticmethod
    def with_item(item_id, **fields):
        return [dict(i, **fields) if i["id"] == item_id else i for i in BACKLOG["items"]]

    def test_an_unchanged_backlog_passes_with_or_without_approval(self):
        self.assertEqual(backlog.proof_change_result(HEAD, HEAD, approved=False)["status"], "pass")
        self.assertEqual(backlog.proof_change_result(HEAD, HEAD, approved=True)["status"], "pass")

    def test_parking_an_item_needs_the_owners_approval(self):
        parked = self.backlog(self.with_item("F-100", parked="mem:8bf09d065a8d088f"))
        refused = backlog.proof_change_result(HEAD, parked, approved=False)
        self.assertEqual(refused["status"], "fail")
        self.assertIn("the parked mark of F-100", refused["tail"])
        self.assertEqual(backlog.proof_change_result(HEAD, parked, approved=True)["status"], "pass")

    def test_changing_or_removing_a_parked_mark_needs_the_owners_approval(self):
        parked = self.backlog(self.with_item("F-100", parked="mem:1"))
        changed = self.backlog(self.with_item("F-100", parked="mem:2"))
        self.assertEqual(backlog.proof_change_result(parked, changed, approved=False)["status"], "fail")
        self.assertEqual(backlog.proof_change_result(parked, changed, approved=True)["status"], "pass")
        self.assertEqual(backlog.proof_change_result(parked, HEAD, approved=False)["status"], "fail")
        self.assertEqual(backlog.proof_change_result(parked, HEAD, approved=True)["status"], "pass")

    def test_adding_a_new_item_that_is_already_parked_needs_the_owners_approval(self):
        new = BACKLOG["items"] + [{"id": "F-200", "kind": "feature", "status": "open", "title": "New", "parked": "mem:3"}]
        head = self.backlog(new)
        self.assertEqual(backlog.proof_change_result(HEAD, head, approved=False)["status"], "fail")
        self.assertEqual(backlog.proof_change_result(HEAD, head, approved=True)["status"], "pass")

    def test_changing_the_order_needs_the_owners_approval(self):
        ordered = self.backlog(order=["F-100"])
        self.assertEqual(backlog.proof_change_result(HEAD, ordered, approved=False)["status"], "fail")
        self.assertEqual(backlog.proof_change_result(HEAD, ordered, approved=True)["status"], "pass")
        reordered = self.backlog(order=["P-200", "F-100"])
        refused = backlog.proof_change_result(ordered, reordered, approved=False)
        self.assertEqual(refused["status"], "fail")
        self.assertIn("the top-level order", refused["tail"])
        self.assertEqual(backlog.proof_change_result(ordered, reordered, approved=True)["status"], "pass")

    def test_an_unapproved_proof_change_still_fails_with_the_same_wording(self):
        proof_changed = self.backlog(self.with_item("F-100", proof="scripts/demo/other.ps1"))
        refused = backlog.proof_change_result(HEAD, proof_changed, approved=False)
        self.assertEqual(refused["status"], "fail")
        self.assertEqual(refused["tail"], "changing the proof of an item on main needs the owner's per-SHA approval "
                                          "(cosmos gate approve): F-100")
        approved = backlog.proof_change_result(HEAD, proof_changed, approved=True)
        self.assertEqual(approved["status"], "pass")
        self.assertEqual(approved["tail"], "the owner approved the proof change of F-100 for this SHA")

    def test_a_proof_change_with_a_parking_change_names_both(self):
        both = self.backlog(self.with_item("F-100", proof="scripts/demo/other.ps1", parked="mem:9"))
        refused = backlog.proof_change_result(HEAD, both, approved=False)
        self.assertEqual(refused["status"], "fail")
        self.assertIn("the proof of F-100", refused["tail"])
        self.assertIn("the parked mark of F-100", refused["tail"])

    def test_a_change_that_is_neither_proof_nor_parking_nor_order_passes(self):
        retitled = self.backlog(self.with_item("F-100", title="Price by the case"))
        self.assertEqual(backlog.proof_change_result(HEAD, retitled, approved=False)["status"], "pass")


if __name__ == "__main__":
    unittest.main()
