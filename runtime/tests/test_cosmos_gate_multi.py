"""The multi-feature gate (owner directive 2026-10-13): a PR declares 2-5 items as repeated claim blocks, and the gate checks
each one. Positive controls: two valid items pass; one invalid item refuses the whole PR, naming the item; a bookkeeping PR
closes every Completes item of the merged PR in one go."""
from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from runtime.tests.gate_local_support import isolated_gate_env
from tools import cosmos_gate as gate
from tools import cosmos_gate_backlog as backlog
from tools import cosmos_gate_closure as closure
from tools import cosmos_gate_fast
from tools import cosmos_gate_governance as governance

PROOF_STEP = "test:test_cosmos_gate_multi"
BACKLOG = {"schema": "cosmos.backlog/1", "items": [
    {"id": "F-901", "kind": "feature", "status": "open", "title": "one", "proof": "runtime/tests/test_cosmos_gate_multi.py"},
    {"id": "F-902", "kind": "feature", "status": "open", "title": "two", "proof": "runtime/tests/test_cosmos_gate_multi.py"},
    {"id": "F-903", "kind": "feature", "status": "open", "title": "three", "proof": "runtime/tests/test_cosmos_gate_multi.py"},
    {"id": "F-904", "kind": "feature", "status": "open", "title": "four", "proof": "runtime/tests/test_cosmos_gate_multi.py"},
    {"id": "F-905", "kind": "feature", "status": "open", "title": "five", "proof": "runtime/tests/test_cosmos_gate_multi.py"},
    {"id": "F-906", "kind": "feature", "status": "open", "title": "six", "proof": "runtime/tests/test_cosmos_gate_multi.py"},
]}
TEXT = json.dumps(BACKLOG, indent=1)
STEPS = [{"name": PROOF_STEP, "kind": "required", "class": "test",
          "argv": ["python", "-m", "unittest", "runtime/tests/test_cosmos_gate_multi.py"]}]
PROOF = "python -m unittest runtime/tests/test_cosmos_gate_multi.py"


def block(item, proof=PROOF, completes=None):
    lines = [f"Backlog: {item}", f"Now possible: a reviewer sees {item} delivered."]
    if proof is not None:
        lines.append(f"Proof: {proof}")
    if completes:
        lines.append(f"Completes: {completes}")
    return "\n".join(lines)


class ClaimBlockTests(unittest.TestCase):
    def test_two_valid_items_pass_the_claim_rules(self):
        body = block("F-901") + "\n\n" + block("F-902")
        self.assertEqual(len(backlog.claims(body)), 2)
        self.assertEqual(backlog.claim_refusals(body), [])

    def test_each_item_is_checked_on_its_own_and_both_pass(self):
        body = block("F-901") + "\n" + block("F-902")
        ran = {PROOF_STEP: True}
        results = []
        for claim in backlog.claims(body):
            step = backlog.proof_match(claim["proof"], STEPS)
            results += backlog.item_checks(TEXT, TEXT, claim["backlog"], False, claim["proof"], step, ran)
        self.assertTrue(results)
        self.assertTrue(all(r["status"] == "pass" for r in results), [r["tail"] for r in results if r["status"] != "pass"])

    def test_one_invalid_item_refuses_the_whole_pr_and_names_it(self):
        body = block("F-901") + "\n" + block("F-902", proof=None)
        reasons = backlog.claim_refusals(body)
        self.assertTrue(reasons)
        self.assertTrue(all(reason.startswith("no capability claimed") for reason in reasons))
        self.assertTrue(any("F-902" in reason and "Proof" in reason for reason in reasons), reasons)
        self.assertFalse(any("F-901" in reason for reason in reasons))

    def test_an_item_not_open_on_main_is_refused_by_its_own_check(self):
        done = json.loads(TEXT)
        done["items"][1]["status"] = "done"
        body = block("F-901") + "\n" + block("F-902")
        results = backlog.item_checks(json.dumps(done), TEXT, "F-902", False, PROOF, PROOF_STEP, {PROOF_STEP: True})
        failing = [r for r in results if r["status"] == "fail"]
        self.assertTrue(failing)
        self.assertTrue(all(r["tail"].startswith("F-902:") for r in failing), [r["tail"] for r in failing])

    def test_six_items_are_refused_and_five_are_not(self):
        six = "\n".join(block(f"F-90{n}") for n in range(1, 7))
        five = "\n".join(block(f"F-90{n}") for n in range(1, 6))
        self.assertTrue(any("too many items" in reason for reason in backlog.claim_refusals(six)))
        self.assertEqual(backlog.claim_refusals(five), [])

    def test_no_claim_block_is_refused(self):
        self.assertTrue(backlog.claim_refusals("just a description, no claim"))

    def test_an_item_declared_twice_is_refused(self):
        body = block("F-901") + "\n" + block("F-901")
        self.assertTrue(any("declared twice" in reason for reason in backlog.claim_refusals(body)))

    def test_completes_is_read_per_block(self):
        body = block("F-901", completes="F-901") + "\n" + block("F-902", completes="F-902")
        self.assertEqual([c["completes"] for c in backlog.claims(body)], ["F-901", "F-902"])

    def test_the_one_item_form_still_reads_as_before(self):
        body = "Backlog: F-901\nNow possible: x\nProof: " + PROOF
        self.assertEqual(backlog.declared(body)["backlog"], "F-901")
        self.assertEqual(backlog.claim_refusals(body), [])


REAL_STEPS = [
    {"name": "test:test_cosmos_gate", "kind": "required", "class": "test",
     "argv": ["python", "-m", "unittest", "runtime.tests.test_cosmos_gate"]},
    {"name": "test:test_cosmos_gate_multi", "kind": "required", "class": "test",
     "argv": ["python", "-m", "unittest", "runtime.tests.test_cosmos_gate_multi"]},
]


class ProofIdentificationTests(unittest.TestCase):
    """X-027: a Proof line is credited only to the check it names exactly, never to a broader check whose key is a prefix."""

    def test_a_proof_naming_the_longer_check_is_credited_to_it_and_not_to_the_prefix_check(self):
        self.assertEqual(backlog.proof_match("python -m unittest runtime.tests.test_cosmos_gate_multi", REAL_STEPS),
                         "test:test_cosmos_gate_multi")

    def test_the_broader_check_still_matches_its_own_proof(self):
        self.assertEqual(backlog.proof_match("python -m unittest runtime.tests.test_cosmos_gate", REAL_STEPS),
                         "test:test_cosmos_gate")

    def test_a_proof_naming_a_check_that_is_not_required_is_not_credited_to_a_prefix_check(self):
        only_prefix = [REAL_STEPS[0]]
        self.assertIsNone(backlog.proof_match("python -m unittest runtime.tests.test_cosmos_gate_multi", only_prefix))


class CompletesNamesItsOwnBlockTests(unittest.TestCase):
    """X-030: AGENTS.md says Completes names the block's own Backlog id; the gate refuses any other id."""

    def test_a_completes_that_names_another_item_is_refused_and_names_both_ids(self):
        body = block("F-901", completes="F-902")
        reasons = backlog.claim_refusals(body)
        self.assertTrue(reasons)
        self.assertTrue(any("F-901" in r and "F-902" in r and "Completes" in r and r.startswith("no capability claimed")
                            for r in reasons), reasons)

    def test_the_same_refusal_holds_when_the_other_item_has_its_own_block(self):
        body = block("F-901", completes="F-902") + "\n" + block("F-902")
        self.assertTrue(any("F-901" in r and "Completes: F-902" in r for r in backlog.claim_refusals(body)))

    def test_a_completes_with_the_blocks_own_id_is_accepted(self):
        body = block("F-901", completes="F-901") + "\n" + block("F-902", completes="F-902")
        self.assertEqual(backlog.claim_refusals(body), [])

    def test_a_completes_listed_before_its_backlog_line_belongs_to_the_first_block(self):
        body = "Completes: F-902\n" + block("F-901")
        self.assertTrue(any("F-901" in r and "Completes: F-902" in r for r in backlog.claim_refusals(body)))


class BookkeepingTests(unittest.TestCase):
    def test_one_bookkeeping_pr_marks_every_completed_item_done(self):
        marked = json.loads(backlog.mark_done_text(TEXT, ["F-901", "F-902"], 77, "abcdef1234567890", "2026-10-13"))
        done = {item["id"] for item in marked["items"] if item["status"] == "done"}
        self.assertEqual(done, {"F-901", "F-902"})
        self.assertIn("PR #77", next(item for item in marked["items"] if item["id"] == "F-901")["done_by"])

    def test_a_completed_item_that_is_not_in_the_backlog_is_an_error(self):
        with self.assertRaises(KeyError):
            backlog.mark_done_text(TEXT, ["F-901", "F-999"], 1, "abc", "2026-10-13")

    def test_the_bookkeeping_check_accepts_several_items_it_changed(self):
        head = json.loads(backlog.mark_done_text(TEXT, ["F-901", "F-902"], 77, "abcdef1234567890", "2026-10-13"))
        result = governance.bookkeeping_result(["F-901", "F-902"], TEXT, json.dumps(head), None, None, ["docs/backlog.json"])
        self.assertEqual(result["status"], "pass", result.get("tail"))

    def test_the_bookkeeping_check_refuses_a_change_to_an_item_it_does_not_close(self):
        head = json.loads(backlog.mark_done_text(TEXT, ["F-901", "F-902"], 77, "abcdef1234567890", "2026-10-13"))
        head["items"][2]["status"] = "done"  # F-903 is not one of the closed items
        result = governance.bookkeeping_result(["F-901", "F-902"], TEXT, json.dumps(head), None, None, ["docs/backlog.json"])
        self.assertEqual(result["status"], "fail")
        self.assertIn("F-903", result.get("tail", "") + " ".join(result.get("problems", [])))


# --- X-050: the bookkeeping PR derives docs/TIERS.md from the backlog ------------------------------------------------

TIERS = """# Tiers

| Feature | Today | Backlog |
|---------|-------|---------|
| one | Planned | F-901 |
| two and three | Planned | F-902, F-903 |
| four | Shipped | F-904 |
| nothing tracked | Not tracked | none |
"""


def backlog_with(**status):
    data = json.loads(TEXT)
    for item in data["items"]:
        item["status"] = status.get(item["id"].replace("-", "_"), item["status"])
    return json.dumps(data, indent=1)


class TiersDerivedTests(unittest.TestCase):
    def test_a_closed_item_turns_its_row_to_shipped(self):
        out = closure.sync_tiers_text(TIERS, backlog_with(F_901="done"))
        self.assertIn("| one | Shipped | F-901 |", out)
        self.assertIn("| two and three | Planned | F-902, F-903 |", out)

    def test_a_row_is_shipped_only_when_every_item_it_names_is_done(self):
        half = closure.sync_tiers_text(TIERS, backlog_with(F_902="done"))
        self.assertIn("| two and three | Planned |", half)
        both = closure.sync_tiers_text(TIERS, backlog_with(F_902="done", F_903="done"))
        self.assertIn("| two and three | Shipped |", both)

    def test_a_row_follows_the_backlog_back_to_planned_and_other_lines_never_change(self):
        out = closure.sync_tiers_text(TIERS, TEXT)  # F-904 is open in the backlog but Shipped on the page
        self.assertIn("| four | Planned | F-904 |", out)
        self.assertIn("| nothing tracked | Not tracked | none |", out)
        self.assertEqual(len(out.splitlines()), len(TIERS.splitlines()))
        self.assertEqual(closure.sync_tiers_text(out, TEXT), out)  # idempotent

    def test_the_bookkeeping_check_refuses_a_page_that_is_not_derived(self):
        head = backlog_with(F_901="done")
        stale = governance.bookkeeping_result(["F-901"], TEXT, head, None, None, ["docs/backlog.json"],
                                              base_tiers=TIERS, head_tiers=TIERS)
        self.assertEqual(stale["status"], "fail")
        self.assertIn("not derived", stale["tail"])
        derived = closure.sync_tiers_text(TIERS, head)
        ok = governance.bookkeeping_result(["F-901"], TEXT, head, None, None, ["docs/backlog.json", "docs/TIERS.md"],
                                           base_tiers=TIERS, head_tiers=derived)
        self.assertEqual(ok["status"], "pass", ok["tail"])
        edited = derived.replace("| one |", "| one, edited |")
        self.assertEqual(governance.bookkeeping_result(["F-901"], TEXT, head, None, None, ["docs/TIERS.md"],
                                                       base_tiers=TIERS, head_tiers=edited)["status"], "fail")


class BookkeepingBranchTests(unittest.TestCase):
    """The real bookkeeping branch, built from a real temporary origin: the PR the gate generates for a merged PR."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cosmos-bookkeeping-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.origin = Path(self.tmp) / "origin.git"
        gate._git(["init", "-q", "--bare", "-b", "main", str(self.origin)])
        self.records = Path(self.tmp) / "records.json"
        self.records.write_text(json.dumps({"owner": "", "prs": [], "statuses": {}, "comments": [], "merged": []}),
                                encoding="utf-8")

    def seed(self, backlog_text, handover):
        work = Path(self.tmp) / "seed"
        gate._git(["clone", "-q", str(self.origin), str(work)])
        (work / "docs").mkdir()
        (work / "docs" / "backlog.json").write_text(backlog_text, encoding="utf-8")
        (work / "docs" / "handover.json").write_text(json.dumps(handover), encoding="utf-8")
        (work / "docs" / "TIERS.md").write_bytes(TIERS.encode("utf-8"))
        gate._git(["add", "-A"], cwd=work)
        gate._git(["commit", "-q", "-m", "seed"], cwd=work)
        gate._git(["push", "-q", "origin", "HEAD:refs/heads/main"], cwd=work)

    def branch_files(self, branch):
        def show(path):
            return gate._git(["--git-dir", str(self.origin), "show", f"refs/heads/{branch}:{path}"])
        return json.loads(show("docs/backlog.json")), json.loads(show("docs/handover.json")), show("docs/TIERS.md")

    def test_the_generated_pr_leaves_the_tiers_page_consistent_with_the_backlog(self):  # X-050
        self.seed(TEXT, {"duties": []})
        forge = gate.LocalForge(self.origin, self.records)
        message = forge.open_bookkeeping(["F-901", "F-904"], 7, "a" * 40)
        self.assertIn("bookkeeping PR opened", message)
        items, _, tiers = self.branch_files("cosmos/bookkeeping/F-901+F-904")
        self.assertEqual({i["id"]: i["status"] for i in items["items"]}["F-901"], "done")
        self.assertIn("| one | Shipped | F-901 |", tiers)
        self.assertEqual(closure.sync_tiers_text(tiers, json.dumps(items)), tiers)

    def _seed_subcommand(self, *, sha="b" * 40, verdict="success", state_sha=None, pr_state="merged",
                         body="Backlog: F-901\nCompletes: F-901\n\nBacklog: F-904\nCompletes: F-904\n"):
        if not (Path(self.tmp) / "seed").exists():
            self.seed(TEXT, {"duties": []})
        gate_home = Path(self.tmp) / "gate-home"
        gate_home.mkdir(exist_ok=True)
        (gate_home / "state.json").write_text(json.dumps({
            f"{self.origin}#7": {"sha": state_sha or sha, "verdict": verdict},
        }), encoding="utf-8")
        self.records.write_text(json.dumps({
            "owner": "",
            "prs": [{"number": 7, "state": pr_state, "body": body}],
            "statuses": {},
            "comments": [],
            "merged": [],
        }), encoding="utf-8")
        return gate_home

    def _run_subcommand(self, gate_home, items="F-901,F-904", sha="b" * 40):
        out, err = io.StringIO(), io.StringIO()
        env = {k: v for k, v in os.environ.items() if k not in ("COSMOS_GATE_RUNTIME", cosmos_gate_fast.HEAVY_ENV)}
        env.update(isolated_gate_env(gate_home))  # X-031: the bookkeeping subcommand records events too
        with mock.patch.dict(os.environ, env, clear=True):
            with redirect_stdout(out), redirect_stderr(err):
                rc = gate.main(["bookkeeping", "--items", items, "--pr", "7", "--sha", sha,
                                "--forge", "local", "--origin", str(self.origin), "--records", str(self.records)])
        return rc, out.getvalue(), err.getvalue()

    def _branch_exists(self, branch):
        refs = gate._git(["--git-dir", str(self.origin), "for-each-ref", "--format=%(refname:short)", "refs/heads/"])
        return branch in refs.splitlines()

    def test_the_bookkeeping_subcommand_rebuilds_the_branch_from_main(self):  # X-050
        gate_home = self._seed_subcommand()
        rc, out, _ = self._run_subcommand(gate_home)
        self.assertEqual(rc, 0)
        payload = json.loads(out.strip().splitlines()[-1])
        self.assertIn("bookkeeping PR opened for F-901, F-904", payload["bookkeeping"])
        items, _, tiers = self.branch_files("cosmos/bookkeeping/F-901+F-904")
        self.assertEqual({i["id"]: i["status"] for i in items["items"]}["F-901"], "done")
        self.assertIn("| one | Shipped | F-901 |", tiers)

    def test_bookkeeping_subcommand_refuses_wrong_sha_or_non_success_verdict(self):
        gate_home = self._seed_subcommand(state_sha="c" * 40, verdict="success")
        rc, _, err = self._run_subcommand(gate_home)
        self.assertNotEqual(rc, 0)
        self.assertIn("gate state", err)
        self.assertFalse(self._branch_exists("cosmos/bookkeeping/F-901+F-904"))

        gate_home_fail = self._seed_subcommand(verdict="failure")
        rc2, _, err2 = self._run_subcommand(gate_home_fail)
        self.assertNotEqual(rc2, 0)
        self.assertIn("gate state", err2)
        self.assertFalse(self._branch_exists("cosmos/bookkeeping/F-901+F-904"))

    def test_bookkeeping_subcommand_refuses_unmerged_pr(self):
        gate_home = self._seed_subcommand(pr_state="open")
        rc, _, err = self._run_subcommand(gate_home)
        self.assertNotEqual(rc, 0)
        self.assertIn("not merged", err)
        self.assertFalse(self._branch_exists("cosmos/bookkeeping/F-901+F-904"))

    def test_bookkeeping_subcommand_refuses_unclaimed_item(self):
        gate_home = self._seed_subcommand(
            body="Backlog: F-901\nCompletes: F-901\nHands over: H-91 (replacement: test:x)\n")
        rc, _, err = self._run_subcommand(gate_home, items="F-901,F-904")
        self.assertNotEqual(rc, 0)
        self.assertIn("F-904", err)
        self.assertFalse(self._branch_exists("cosmos/bookkeeping/F-901+F-904"))


class LineEndingNormalisationTests(unittest.TestCase):
    """H-28 / X-009: claim blocks and handover claims written on Windows (CRLF line endings) parse identically to LF."""

    def test_crlf_claims_and_handover_declarations_are_accepted(self):
        body = (
            "Backlog: F-901\r\n"
            "Now possible: agents open their own PRs with claim blocks.\r\n"
            f"Proof: {PROOF}\r\n"
            "Hands over: H-28 (replacement: test:test_cosmos_gate_multi)\r\n"
            "Code-features: src/a.py\r\n"
        )
        self.assertEqual(backlog.claim_refusals(body), [])
        self.assertEqual(backlog.claims(body)[0]["backlog"], "F-901")
        from tools import cosmos_gate_categories as categories
        self.assertEqual(categories.category_refusals(body, ["src/a.py"]), [])
        self.assertEqual(categories.handover_claims(body),
                         [{"duty": "H-28", "replacement": "test:test_cosmos_gate_multi"}])


if __name__ == "__main__":
    unittest.main()
