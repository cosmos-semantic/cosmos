"""The profile weakening rules (F-008, H-18) and the one-time ledger adoption (H-16). Pure rules, with a temporary gate home."""
from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from unittest import mock

from runtime.tests.gate_local_support import isolated_gate_env
from tools import cosmos_gate as gate
from tools import cosmos_gate_governance as governance
from tools import cosmos_gate_profile as rules
from tools import cosmos_vault as vault

BASE = {
    "strict": True,
    "required": [
        {"name": "compile", "class": "compile", "always": True, "argv": ["C:/Python314/python.exe", "-m", "compileall", "-q", "tools"]},
        {"name": "test:x", "class": "test", "module": "runtime/tests/x.py", "when_changed": ["tools/cosmos_gate"],
         "argv": ["C:/Python314/python.exe", "-m", "unittest", "runtime.tests.x"]},
        {"name": "demo:m2", "class": "demo", "always": True, "argv": ["powershell.exe", "-File", "scripts/demo/m2.ps1"]},
    ],
    "advisory": [{"name": "model:m4", "class": "model", "on_demand": True, "argv": ["powershell.exe", "scripts/demo/m4.ps1"]}],
    "holdout": {"cases_file": "C:/home/holdout/cases.json"},
    "real_projects": [{"name": "agent-web-graph", "path": "C:/p", "task": "add a hover", "expect": ["mem:1"]}],
    "budget_seconds": 5400,
}


def changed(fn):
    doc = copy.deepcopy(BASE)
    fn(doc)
    return doc


class WeakeningTests(unittest.TestCase):
    def test_adding_a_required_check_is_not_weaker(self):
        added = changed(lambda d: d["required"].append({"name": "new", "always": True, "argv": ["x"]}))
        self.assertEqual(rules.weakenings(BASE, added), [])

    def test_the_interpreter_path_alone_is_normalised(self):
        other = changed(lambda d: d["required"][0].__setitem__("argv", ["D:/Other/python.exe", "-m", "compileall", "-q", "tools"]))
        self.assertEqual(rules.weakenings(BASE, other), [])

    def test_removing_a_required_check_is_weaker(self):
        removed = changed(lambda d: d["required"].pop(2))
        self.assertIn("demo:m2 was removed", rules.weakenings(BASE, removed)[0]["reason"])

    def test_demoting_a_required_check_to_advisory_is_weaker(self):
        def demote(doc):
            step = doc["required"].pop(2)
            doc["advisory"].append(step)
        self.assertIn("moved to advisory", rules.weakenings(BASE, changed(demote))[0]["reason"])

    def test_moving_a_required_check_to_on_demand_is_weaker(self):
        self.assertTrue(rules.weakenings(BASE, changed(lambda d: d["required"][2].__setitem__("on_demand", True))))

    def test_changing_the_argv_of_a_required_check_is_weaker(self):
        self.assertIn("command", rules.weakenings(BASE, changed(lambda d: d["required"][2].__setitem__("argv", ["x"])))[0]["reason"])

    def test_narrowing_a_path_filter_is_weaker(self):
        narrowed = changed(lambda d: d["required"][1].__setitem__("when_changed", ["tools/cosmos_gate/x.py"]))
        self.assertIn("narrowed", rules.weakenings(BASE, narrowed)[0]["reason"])

    def test_widening_a_path_filter_is_not_weaker(self):
        wider = changed(lambda d: d["required"][1].__setitem__("when_changed", ["tools/"]))
        self.assertEqual(rules.weakenings(BASE, wider), [])

    def test_cutting_the_budget_is_weaker(self):
        self.assertIn("budget was cut", rules.weakenings(BASE, changed(lambda d: d.__setitem__("budget_seconds", 60)))[0]["reason"])

    def test_dropping_the_holdout_is_weaker(self):
        self.assertIn("holdout set was dropped", rules.weakenings(BASE, changed(lambda d: d.__setitem__("holdout", None)))[0]["reason"])

    def test_extending_the_real_projects_is_not_weaker(self):
        more = changed(lambda d: d["real_projects"].append({"name": "b", "path": "C:/b", "task": "t", "expect": ["x"]}))
        self.assertEqual(rules.weakenings(BASE, more), [])

    def test_dropping_a_real_project_is_weaker(self):
        self.assertTrue(rules.weakenings(BASE, changed(lambda d: d.__setitem__("real_projects", []))))

    def test_changing_strict_is_weaker(self):
        self.assertTrue(rules.weakenings(BASE, changed(lambda d: d.__setitem__("strict", False))))


class AutoApprovalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-gate-profile-rules-")
        self.addCleanup(temp.cleanup)
        env = mock.patch.dict(os.environ, isolated_gate_env(temp.name))
        env.start()
        self.addCleanup(env.stop)

    def test_the_first_profile_needs_the_owner(self):
        approved, reasons, _record = gate.try_auto_approve("o/r", BASE)
        self.assertFalse(approved)
        self.assertIn("no profile was ever approved", reasons[0]["reason"])

    def test_a_not_weaker_profile_is_accepted_and_advances_the_baseline(self):
        """F-009: the acceptance is recorded in the accepted-profile baseline, never by rewriting the owner's per-SHA
        approvals; the baseline is what the next profile is judged against."""
        gate.approve_profile("o/r", gate.profile_hash(BASE), "owner", content=BASE)
        added = changed(lambda d: d["required"].append({"name": "new", "always": True, "argv": ["x"]}))
        approved, reasons, decision = gate.try_auto_approve("o/r", added)
        self.assertTrue(approved)
        self.assertEqual(reasons, [])
        self.assertTrue(decision["advanced"])
        stored = vault.read_baseline(gate.rules_home())
        self.assertEqual(stored["chain"], 1)
        self.assertEqual(stored["accepted_sha256"], gate.profile_hash(added))
        self.assertTrue(stored["by"].startswith("cosmos: not weaker than"))
        self.assertEqual(stored["diff"]["added"], ["new"])
        self.assertFalse(gate.profile_approved("o/r", gate.profile_hash(added)))
        self.assertEqual(gate.approved_profile_content("o/r"), BASE)

    def test_a_second_acceptance_bounds_a_weaker_successor(self):
        """The monotonicity the old approvals-only baseline lost: after A and A+ are accepted, a profile weaker than A+
        (but not weaker than the owner's A) is refused."""
        gate.approve_profile("o/r", gate.profile_hash(BASE), "owner", content=BASE)
        added = changed(lambda d: d["required"].append({"name": "new", "always": True, "argv": ["x"]}))
        other = changed(lambda d: d["required"].append({"name": "other", "always": True, "argv": ["y"]}))
        self.assertTrue(gate.try_auto_approve("o/r", added)[0])
        approved, reasons, _decision = gate.try_auto_approve("o/r", other)
        self.assertFalse(approved)
        self.assertIn("new", reasons[0]["reason"])

    def test_a_weaker_profile_is_not_approved_and_the_reason_is_named(self):
        gate.approve_profile("o/r", gate.profile_hash(BASE), "owner", content=BASE)
        cut = changed(lambda d: d.__setitem__("budget_seconds", 60))
        approved, reasons, _record = gate.try_auto_approve("o/r", cut)
        self.assertFalse(approved)
        self.assertIn("budget was cut", reasons[0]["reason"])
        self.assertTrue(reasons[0]["alternative"])
        self.assertFalse(gate.profile_approved("o/r", gate.profile_hash(cut)))


VALID = {
    "strict": True,
    "required": [
        {"name": "compile", "class": "compile", "always": True, "argv": ["C:/Python314/python.exe", "-m", "compileall", "-q", "tools"]},
        {"name": "guard", "class": "guard", "always": True, "argv": ["C:/Python314/python.exe", "-c", "pass"]},
        {"name": "demo:m2_attach", "class": "demo", "always": True, "argv": ["x"]},
        {"name": "demo:m3_bind", "class": "demo", "always": True, "argv": ["x"]},
        {"name": "demo:m4_remember", "class": "demo", "always": True, "argv": ["x"]},
    ],
    "advisory": [],
    "holdout": {"cases_file": "C:/home/holdout/cases.json"},
    "real_projects": [{"name": "agent-web-graph", "path": "C:/p", "task": "add a hover", "expect": ["mem:1"]}],
    "budget_seconds": 5400,
}


class ProfileStageAuthorityTests(unittest.TestCase):
    """Every accepted valid profile goes through the authoritative baseline decision, including an exactly owner-approved
    one: the owner approves WHAT may run, the acceptance decides whether it is recorded and how the baseline moves."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-gate-profile-stage-")
        self.addCleanup(temp.cleanup)
        env = mock.patch.dict(os.environ, isolated_gate_env(temp.name, COSMOS_VAULT_HOME=""))
        env.start()
        self.addCleanup(env.stop)

    def stage(self, profile):
        return gate.profile_stage("o/r", profile, dry_run=False)

    def test_an_owner_approved_stronger_profile_advances_the_baseline_and_a_weaker_one_then_refuses(self):
        self.assertEqual(gate.profile_stage("o/r", VALID, True)[2], [])  # the fixture is a valid profile
        gate.approve_profile("o/r", gate.profile_hash(VALID), "owner", content=VALID)
        _sha, approved, _problems, refusals, _state = self.stage(VALID)
        self.assertTrue(approved, refusals)
        self.assertEqual(vault.read_baseline(gate.rules_home())["chain"], 1)

        stronger = copy.deepcopy(VALID)
        stronger["required"].append({"name": "extra", "class": "test", "always": True, "argv": ["x"]})
        gate.approve_profile("o/r", gate.profile_hash(stronger), "owner", content=stronger)
        _sha, approved, _problems, refusals, _state = self.stage(stronger)
        self.assertTrue(approved, refusals)
        stored = vault.read_baseline(gate.rules_home())
        self.assertEqual(stored["chain"], 2)
        self.assertEqual(stored["accepted_sha256"], gate.profile_hash(stronger))

        _sha, approved, _problems, refusals, _state = self.stage(VALID)  # the approval record now names the stronger one
        self.assertFalse(approved)
        self.assertTrue(any("removed" in reason or "weaker" in reason for reason in refusals), refusals)
        self.assertEqual(vault.read_baseline(gate.rules_home())["accepted_sha256"], gate.profile_hash(stronger))

    def test_an_owner_approved_weaker_profile_runs_as_an_override_without_lowering_the_baseline(self):
        gate.approve_profile("o/r", gate.profile_hash(VALID), "owner", content=VALID)
        self.stage(VALID)
        stronger = copy.deepcopy(VALID)
        stronger["required"].append({"name": "extra", "class": "test", "always": True, "argv": ["x"]})
        gate.approve_profile("o/r", gate.profile_hash(stronger), "owner", content=stronger)
        self.stage(stronger)
        gate.approve_profile("o/r", gate.profile_hash(VALID), "owner", content=VALID)  # a fresh owner approval
        _sha, approved, _problems, refusals, _state = self.stage(VALID)
        self.assertTrue(approved, refusals)  # runs as the owner's override
        stored = vault.read_baseline(gate.rules_home())
        self.assertEqual(stored["chain"], 2)
        self.assertEqual(stored["accepted_sha256"], gate.profile_hash(stronger))  # the stronger link stays stored


class AdoptionTests(unittest.TestCase):
    ADOPTED = '{"duties": [{"id": "H-16", "status": "handed_over", "held_by": "gate", "taken_over_by": "gate", "backlog": "F-101"}]}'
    PRESENT = '{"duties": [{"id": "H-01", "status": "held", "held_by": "agent", "taken_over_by": "cosmos next", "backlog": "F-101"}]}'

    def test_adoption_without_the_owners_approval_is_refused(self):
        result = governance.ledger_result(None, self.ADOPTED, {}, False, adoption_approved=False)
        self.assertEqual(result["status"], "fail")
        self.assertIn("per-SHA approval", result["tail"])

    def test_adoption_with_the_owners_approval_is_accepted_in_any_status(self):
        self.assertEqual(governance.ledger_result(None, self.ADOPTED, {}, False, adoption_approved=True)["status"], "pass")

    def test_after_adoption_deleting_the_ledger_is_refused(self):
        self.assertEqual(governance.ledger_result(self.ADOPTED, None, {}, False, adoption_approved=True)["status"], "fail")


class FastGateSelectionTests(unittest.TestCase):
    """F-015's proof is test:test_cosmos_gate_fast (it holds the binder-deadline and interrupted-cohort controls). PR #410
    changed tools/cosmos_proc.py, tools/cosmos_scorecard.py and that test file, yet the check watched only
    tools/cosmos_gate: it was never selected, so the Proof line matched no required check (backlog:proof failed). The
    registered check keeps its existing watch and also watches the process code, the scorecard code and its own tests."""

    PROOF = "python -m unittest runtime.tests.test_cosmos_gate_fast"

    def setUp(self):
        from tools.cosmos_gate_service import strict_profile
        self.profile = strict_profile("C:/Python312/python.exe")
        self.step = next(s for s in self.profile["required"] if s["name"] == "test:test_cosmos_gate_fast")

    def selected(self, changed_paths):
        return gate.select_steps(self.profile, changed_paths)

    def test_the_existing_watch_is_kept_and_the_process_scorecard_and_test_paths_are_added(self):
        for watch in ("tools/cosmos_gate", "tools/cosmos_proc", "tools/cosmos_scorecard",
                      "runtime/tests/test_cosmos_gate_fast.py"):
            self.assertIn(watch, self.step["when_changed"])

    def test_a_change_to_each_covered_path_selects_the_fast_gate_check(self):
        for path in ("tools/cosmos_gate.py", "tools/cosmos_gate_fast.py", "tools/cosmos_proc.py",
                     "tools/cosmos_scorecard.py", "runtime/tests/test_cosmos_gate_fast.py"):
            with self.subTest(path=path):
                self.assertIn("test:test_cosmos_gate_fast", [s["name"] for s in self.selected([path])])

    def test_the_f015_proof_maps_to_the_selected_fast_gate_check(self):
        from tools import cosmos_gate_backlog as backlog
        steps = self.selected(["tools/cosmos_proc.py", "tools/cosmos_scorecard.py"])
        self.assertEqual(backlog.proof_match(self.PROOF, steps), "test:test_cosmos_gate_fast")

    def test_an_unrelated_change_does_not_select_it(self):
        self.assertNotIn("test:test_cosmos_gate_fast", [s["name"] for s in self.selected(["docs/notes.md"])])

    def test_the_watchlist_change_is_additive_not_weaker(self):
        before = copy.deepcopy(self.profile)
        next(s for s in before["required"] if s["name"] == "test:test_cosmos_gate_fast")["when_changed"] = \
            ["tools/cosmos_gate"]
        self.assertEqual(rules.weakenings(before, self.profile), [])
        self.assertNotEqual(rules.weakenings(self.profile, before), [], "dropping the added watches is a narrowing")

    def test_the_proof_module_holds_the_deadline_and_cohort_controls_it_stands_for(self):
        from runtime.tests import test_cosmos_gate_fast as proof
        for case, test in (("BuiltinDeadlineTests", "test_expiry_stops_the_binder_child_the_parent_started"),
                           ("RuntimeCohortTests", "test_a_cohort_with_only_interrupted_judgments_is_shown")):
            self.assertTrue(hasattr(getattr(proof, case), test), f"{case}.{test}")


if __name__ == "__main__":
    unittest.main()
