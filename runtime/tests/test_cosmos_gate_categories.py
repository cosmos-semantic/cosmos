"""Code categories and handover claims (owner directive 2026-10-13, wave 1). A PR declares every changed file in one category,
and a handover claim is verified by a required check that passed on the same SHA; the bookkeeping PR then flips the duty."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from tools import cosmos_gate_categories as categories
from tools import cosmos_gate_replacements as replacements
from tools import cosmos_gate_scope as scope

HANDOVER = json.dumps({"schema": "x", "duties": [
    {"id": "H-08", "duty": "merge", "held_by": "reviewer", "taken_over_by": "gate", "backlog": "F-008", "status": "held"},
    {"id": "H-16", "duty": "old", "held_by": "reviewer", "taken_over_by": "gate", "backlog": "F-008",
     "status": "handed_over"},
    {"id": "H-07", "duty": "owner", "held_by": "owner", "taken_over_by": "vault", "backlog": "F-009", "status": "held",
     "authority": True},
]}, indent=2)
STEPS = [{"name": "demo:g_gate_run", "kind": "required", "class": "demo", "argv": ["python", "scripts/demo/g_gate_run.py"]},
         {"name": "compile", "kind": "required", "class": "compile", "argv": ["python", "-m", "compileall"]}]


class CategoryTests(unittest.TestCase):
    def test_every_changed_file_declared_once_passes(self):
        body = ("Code-features: tools/a.py, tools/b.py\n"
                "Code-handover: tools/c.py\n"
                "Code-other: docs/x.md (reason: the documentation of a and b)\n")
        self.assertEqual(categories.category_refusals(body, ["tools/a.py", "tools/b.py", "tools/c.py", "docs/x.md"]), [])

    def test_an_uncategorised_file_is_refused_and_named(self):
        body = "Code-features: tools/a.py\n"
        reasons = categories.category_refusals(body, ["tools/a.py", "tools/new.py"])
        self.assertTrue(any("tools/new.py" in reason for reason in reasons), reasons)

    def test_a_code_other_entry_without_a_reason_is_refused(self):
        body = "Code-other: docs/x.md\n"
        reasons = categories.category_refusals(body, ["docs/x.md"])
        self.assertTrue(any("docs/x.md" in reason and "no reason" in reason for reason in reasons), reasons)

    def test_a_file_in_two_categories_is_refused(self):
        body = "Code-features: tools/a.py\nCode-handover: tools/a.py\n"
        self.assertTrue(any("two categories" in reason for reason in categories.category_refusals(body, ["tools/a.py"])))

    def test_changed_lines_are_summed_per_category(self):
        body = "Code-features: tools/a.py\nCode-other: docs/x.md (reason: notes)\n"
        numstat = "3\t1\ttools/a.py\n2\t2\tdocs/x.md\n5\t0\ttools/nope.py\n"
        totals = categories.changed_lines(numstat, categories.declared_categories(body))
        self.assertEqual(totals["features"], 4)
        self.assertEqual(totals["other"], 4)
        self.assertEqual(totals["undeclared"], 5)


class HandoverClaimTests(unittest.TestCase):
    def test_a_claim_with_a_passing_required_check_is_verified(self):
        claims = categories.handover_claims("Hands over: H-08 (replacement: demo:g_gate_run)\n")
        self.assertEqual(claims, [{"duty": "H-08", "replacement": "demo:g_gate_run"}])
        self.assertEqual(categories.handover_refusals(claims, HANDOVER, STEPS, {"demo:g_gate_run": True}), [])

    def test_a_replacement_that_did_not_pass_is_refused(self):
        claims = [{"duty": "H-08", "replacement": "demo:g_gate_run"}]
        reasons = categories.handover_refusals(claims, HANDOVER, STEPS, {"demo:g_gate_run": False})
        self.assertTrue(any("H-08" in reason and "did not run and pass" in reason for reason in reasons), reasons)

    def test_a_replacement_that_is_not_a_required_check_is_refused(self):
        claims = [{"duty": "H-08", "replacement": "the gate service"}]
        reasons = categories.handover_refusals(claims, HANDOVER, STEPS, {})
        self.assertTrue(any("not a required check" in reason for reason in reasons), reasons)

    def test_the_built_in_real_projects_check_can_carry_a_duty_when_it_ran_and_passed(self):  # H-05
        claims = categories.handover_claims("Hands over: H-08 (replacement: real-projects)\n")
        self.assertEqual(categories.handover_refusals(claims, HANDOVER, STEPS, {"real-projects": True}), [])

    def test_the_built_in_real_projects_check_that_failed_or_did_not_run_does_not_carry_a_duty(self):
        claims = [{"duty": "H-08", "replacement": "real-projects"}]
        failed = categories.handover_refusals(claims, HANDOVER, STEPS, {"real-projects": False})
        self.assertTrue(any("did not run and pass" in reason for reason in failed), failed)
        absent = categories.handover_refusals(claims, HANDOVER, STEPS, {})
        self.assertTrue(any("not a required check" in reason for reason in absent), absent)

    def test_an_already_handed_over_or_unknown_duty_is_refused(self):
        claims = [{"duty": "H-16", "replacement": "compile"}, {"duty": "H-99", "replacement": "compile"}]
        reasons = categories.handover_refusals(claims, HANDOVER, STEPS, {"compile": True})
        self.assertTrue(any("already handed over" in reason for reason in reasons), reasons)
        self.assertTrue(any("H-99" in reason for reason in reasons), reasons)

    def test_the_ledger_counts_hold_out_authority_and_handed_over_duties(self):
        self.assertEqual(categories.ledger_counts(HANDOVER), (1, 3))  # H-08 only: H-16 is handed over, H-07 is authority

    def test_flipping_a_duty_sets_it_handed_over_and_nothing_else(self):
        flipped = json.loads(categories.flip_duties_text(HANDOVER, ["H-08"]))
        status = {row["id"]: row["status"] for row in flipped["duties"]}
        self.assertEqual(status, {"H-08": "handed_over", "H-16": "handed_over", "H-07": "held"})

    def test_flipping_an_unknown_duty_is_an_error(self):
        with self.assertRaises(KeyError):
            categories.flip_duties_text(HANDOVER, ["H-99"])


def _backlog(*items):
    return json.dumps({"schema": "x", "items": list(items)})


ITEM_A = {"id": "F-901", "kind": "feature", "status": "open", "title": "alpha", "now_possible": "a user can do alpha",
          "proof": "python -m unittest runtime.tests.test_a"}
ITEM_B = {"id": "F-902", "kind": "feature", "status": "open", "title": "beta", "now_possible": "a user can do beta",
          "proof": "python -m unittest runtime.tests.test_b"}
NL = chr(10)
PLAN = NL.join(["| Wave | Owner | Features | Duties handed over |", "|---|---|---|---|", "| 1 | coder | F-901 alpha | H-01 |",
                "| 2 | coder | F-902 beta | H-02, H-03 |", ""])


def _verdict(base_items, head_items, approved=False, base_plan=PLAN, head_plan=PLAN, base_duties=HANDOVER, head_duties=HANDOVER):
    return scope.scope_result(_backlog(*base_items), _backlog(*head_items), base_duties, head_duties, base_plan, head_plan,
                              approved)


class ScopeChangeTests(unittest.TestCase):
    """X-028: an item, duty or wave slot added, removed, narrowed or moved needs the owner's per-SHA approval."""

    def refused(self, result, *words):
        self.assertEqual(result["status"], "fail", result["tail"])
        for word in words:
            self.assertIn(word, result["tail"])

    def test_no_change_passes(self):
        self.assertEqual(_verdict([ITEM_A, ITEM_B], [ITEM_A, ITEM_B])["status"], "pass")

    def test_a_removed_item_is_refused_without_approval_and_passes_with_it(self):
        self.refused(_verdict([ITEM_A, ITEM_B], [ITEM_A]), "F-902", "removed")
        self.assertEqual(_verdict([ITEM_A, ITEM_B], [ITEM_A], approved=True)["status"], "pass")

    def test_a_narrowed_now_possible_or_a_changed_title_or_kind_is_refused(self):
        self.refused(_verdict([ITEM_A], [{**ITEM_A, "now_possible": "a user can do a little alpha"}]), "F-901", "now_possible")
        self.refused(_verdict([ITEM_A], [{**ITEM_A, "title": "alpha lite"}]), "F-901", "title")
        self.refused(_verdict([ITEM_A], [{**ITEM_A, "kind": "peripheral"}]), "F-901", "kind")

    def test_an_item_retracted_or_deferred_by_hand_is_refused(self):
        self.refused(_verdict([ITEM_A], [{**ITEM_A, "status": "retracted"}]), "F-901", "retracted")

    def test_a_new_feature_item_is_refused_but_a_new_failure_item_is_free_intake(self):
        self.refused(_verdict([ITEM_A], [ITEM_A, {**ITEM_B, "id": "F-903"}]), "F-903", "added")
        intake = {"id": "X-999", "kind": "failure", "status": "open", "title": "t", "now_possible": "n", "proof": "p"}
        self.assertEqual(_verdict([ITEM_A], [ITEM_A, intake])["status"], "pass")

    def test_a_proof_text_change_alone_is_not_a_scope_change_here(self):
        # X-007 judges proof changes with the same owner approval, in its own check
        self.assertEqual(_verdict([ITEM_A], [{**ITEM_A, "proof": "python -m unittest runtime.tests.test_other"}])["status"], "pass")

    def test_a_dropped_or_moved_wave_slot_is_refused(self):
        dropped = PLAN.replace("| 2 | coder | F-902 beta | H-02, H-03 |" + NL, "")
        self.refused(_verdict([ITEM_A], [ITEM_A], base_plan=PLAN, head_plan=dropped), "wave 2", "dropped")
        moved = PLAN.replace("F-902 beta | H-02, H-03", "F-902 beta | H-02")  # a duty moved out of the slot
        self.refused(_verdict([ITEM_A], [ITEM_A], base_plan=PLAN, head_plan=moved), "wave 2", "changed")
        self.assertEqual(_verdict([ITEM_A], [ITEM_A], base_plan=PLAN, head_plan=moved, approved=True)["status"], "pass")

    def test_a_reworded_duty_or_a_duty_moved_to_another_item_is_refused(self):
        reworded = json.loads(HANDOVER)
        reworded["duties"][0]["duty"] = "merge sometimes"
        self.refused(_verdict([ITEM_A], [ITEM_A], head_duties=json.dumps(reworded)), "H-08", "duty")
        moved = json.loads(HANDOVER)
        moved["duties"][0]["backlog"] = "F-999"
        self.refused(_verdict([ITEM_A], [ITEM_A], head_duties=json.dumps(moved)), "H-08", "backlog")

    def test_a_disclosed_new_duty_is_not_a_scope_change(self):
        more = json.loads(HANDOVER)
        more["duties"].append({"id": "H-77", "duty": "new", "held_by": "agent", "taken_over_by": "gate", "backlog": "F-901",
                               "status": "held"})
        self.assertEqual(_verdict([ITEM_A], [ITEM_A], head_duties=json.dumps(more))["status"], "pass")

    def test_the_real_plan_has_five_wave_slots(self):
        text = Path(__file__).resolve().parents[2].joinpath(scope.PLAN_PATH).read_text(encoding="utf-8")
        self.assertEqual(sorted(scope.wave_slots(text)), ["1", "2", "3", "4", "5+"])


class ReplacementMapTests(unittest.TestCase):
    """X-029: a duty is handed over only by the check the owner mapped to it, on main's map; compile cannot replace H-03."""
    DUTIES = {"H-03": {"id": "H-03", "status": "partial"}, "H-04": {"id": "H-04", "status": "partial"},
              "H-07": {"id": "H-07", "status": "held", "authority": True, "held_by": "owner"}}
    MAP = json.dumps({"schema": "x", "replacements": {"H-03": ["demo:g_gate_run"], "H-07": ["compile"]}})

    def refusals(self, claims, base=MAP, head=MAP, approved=False):
        return replacements.claim_refusals(claims, self.DUTIES, base, head, approved)

    def test_the_mapped_replacement_is_accepted(self):
        self.assertEqual(self.refusals([{"duty": "H-03", "replacement": "demo:g_gate_run"}]), [])

    def test_compile_cannot_replace_a_duty_it_is_not_mapped_to(self):  # the case X-029 names
        reasons = self.refusals([{"duty": "H-03", "replacement": "compile"}])
        self.assertTrue(any("H-03" in r and "compile" in r and "demo:g_gate_run" in r for r in reasons), reasons)

    def test_a_duty_with_no_mapped_replacement_is_not_handed_over(self):
        reasons = self.refusals([{"duty": "H-04", "replacement": "holdout"}])
        self.assertTrue(any("H-04" in r and "no replacement is mapped" in r for r in reasons), reasons)

    def test_the_owners_own_duty_is_never_handed_over_even_if_a_map_names_it(self):
        reasons = self.refusals([{"duty": "H-07", "replacement": "compile"}])
        self.assertTrue(any("H-07" in r and "never handed over" in r for r in reasons), reasons)

    def test_a_pr_cannot_grant_itself_a_replacement_through_its_own_map(self):
        head = json.dumps({"schema": "x", "replacements": {"H-03": ["demo:g_gate_run"], "H-04": ["compile"]}})
        claim = [{"duty": "H-04", "replacement": "compile"}]
        self.assertTrue(self.refusals(claim, head=head))  # judged on main's map: H-04 is not mapped there
        self.assertTrue(replacements.map_change_refusals(self.MAP, head, approved=False))
        self.assertTrue(self.refusals(claim, head=head, approved=True))  # even an approval of a changed map does not apply it retroactively
        self.assertEqual(replacements.map_change_refusals(self.MAP, head, approved=True), [])

    def test_adopting_the_map_needs_the_owners_approval_and_then_governs_the_claims_it_brings(self):
        claim = [{"duty": "H-03", "replacement": "demo:g_gate_run"}]
        self.assertTrue(self.refusals(claim, base=None, head=self.MAP, approved=False))
        self.assertEqual(self.refusals(claim, base=None, head=self.MAP, approved=True), [])
        self.assertTrue(replacements.map_change_refusals(None, self.MAP, approved=False))
        self.assertEqual(replacements.map_change_refusals(None, self.MAP, approved=True), [])

    def test_an_unchanged_map_is_not_a_change(self):
        self.assertEqual(replacements.map_change_refusals(self.MAP, self.MAP, approved=False), [])

    def test_the_failure_reaches_gate_handover(self):
        steps = [{"name": "compile", "kind": "required", "class": "compile", "argv": ["python"]},
                 {"name": "demo:g_gate_run", "kind": "required", "class": "demo", "argv": ["python", "g.py"]}]
        ledger = json.dumps({"duties": [{"id": "H-03", "status": "partial"}]})
        claims = [{"duty": "H-03", "replacement": "compile"}]
        mapped = replacements.claim_refusals(claims, categories._duties(ledger), self.MAP, self.MAP, False)
        result = categories.handover_result(claims, ledger, steps, {"compile": True, "demo:g_gate_run": True}, mapped)
        self.assertEqual(result["status"], "fail")
        self.assertIn("demo:g_gate_run", result["tail"])

    def test_the_real_map_names_only_duties_of_the_ledger_and_none_the_owner_holds(self):
        root = Path(__file__).resolve().parents[2]
        mapping = replacements.parse((root / replacements.MAP_PATH).read_text(encoding="utf-8"))
        ledger = categories._duties((root / "docs" / "handover.json").read_text(encoding="utf-8"))
        for duty, checks in mapping.items():
            self.assertIn(duty, ledger, f"{duty} is in the map but not in the ledger")
            self.assertFalse(ledger[duty].get("authority"), f"{duty} is the owner's own duty")
            self.assertTrue(checks, f"{duty} maps to no check")
        self.assertEqual(mapping["H-03"], ["demo:g_gate_run"])


if __name__ == "__main__":
    unittest.main()
