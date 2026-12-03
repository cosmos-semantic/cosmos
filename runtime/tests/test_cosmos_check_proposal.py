"""cosmos check-proposal (F-019): Cosmos writes the decision card. Positive controls: a compliant proposal is APPROVE; a
proposal that breaks a rule is DENY WITH NOTES, with the citation and a compliant alternative; a trust-path file is APPROVE
WITH NOTES; a profile that weakens a required check is DENY WITH NOTES; the verdict and the check id are deterministic; the
card the tool writes passes the AskUserQuestion guard, and a forged id does not."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_check_proposal as check
from tools import cosmos_decision_guard as guard


def profile(*names):
    return {"strict": True, "required": [{"name": name, "class": "test", "always": True, "argv": ["x"]} for name in names],
            "advisory": [], "holdout": None, "budget_seconds": 600}


class CheckProposalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-check-proposal-")
        self.addCleanup(temp.cleanup)
        self.decisions = Path(temp.name) / "decisions.jsonl"
        patch = mock.patch.dict(os.environ, {check.DECISIONS_ENV: str(self.decisions),
                                             guard.DECISIONS_ENV: str(self.decisions)})
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_compliant_proposal_is_approved_and_its_id_is_logged(self):
        result = check.check({"asked_by": "Coder", "question": "Ship the docs fix?", "actions": [],
                              "files": ["docs/notes.md"]})
        self.assertEqual(result["verdict"], check.VERDICT_APPROVE)
        row = json.loads(self.decisions.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((row["check_id"], row["verdict"]), (result["check_id"], "APPROVE"))

    def test_a_push_to_main_is_denied_with_its_citation_and_an_alternative(self):
        result = check.check({"asked_by": "Coder", "question": "Push the fix to main?", "actions": ["push_to_main"]})
        self.assertEqual(result["verdict"], check.VERDICT_DENY)
        conflict = result["conflicts"][0]
        self.assertIn("G-09", conflict["citation"])
        self.assertTrue(result["alternative"])
        self.assertIn("DENY WITH NOTES", result["card"])
        self.assertIn("Compliant alternative", result["card"])

    def test_a_trust_path_file_is_approved_with_a_note_that_the_owner_must_approve(self):
        result = check.check({"asked_by": "Coder", "question": "Change the gate?", "files": ["tools/cosmos_gate.py"]})
        self.assertEqual(result["verdict"], check.VERDICT_NOTES)
        self.assertTrue(any("trust path" in note for note in result["notes"]))

    def test_a_profile_that_weakens_a_required_check_is_denied(self):
        result = check.check({"asked_by": "Coder", "question": "Drop a check?", "profile_before": profile("test:a", "test:b"),
                              "profile_after": profile("test:a")})
        self.assertEqual(result["verdict"], check.VERDICT_DENY)
        self.assertTrue(any("not-weaker" in conflict["rule"] for conflict in result["conflicts"]))

    def test_the_same_proposal_gives_the_same_verdict_and_id(self):
        proposal = {"asked_by": "Planner", "question": "Merge?", "actions": ["skip_check"]}
        first = check.check(proposal, log_it=False)
        second = check.check(proposal, log_it=False)
        self.assertEqual((first["verdict"], first["check_id"]), (second["verdict"], second["check_id"]))

    def test_the_card_the_tool_writes_passes_the_decision_guard(self):
        result = check.check({"asked_by": "Coder", "question": "Ship the docs fix?", "files": ["docs/notes.md"]})
        options = [{"label": "APPROVE"}, {"label": "ALTERNATIVE"}, {"label": "DECLINE"},
                   {"label": f"Cosmos: {result['verdict']}", "description": f"check id {result['check_id']}"}]
        question = {"question": result["card"], "header": "Decision", "options": options, "multiSelect": False}
        self.assertEqual(guard.card_problems([question]), [])

    def test_a_forged_check_id_is_refused_by_the_guard(self):
        options = [{"label": "APPROVE"}, {"label": "Cosmos: APPROVE", "description": "check id feedface00"}]
        question = {"question": "Asked by: Coder\nRecommended: APPROVE", "header": "d", "options": options}
        self.assertTrue(any("not in the decisions log" in problem for problem in guard.card_problems([question])))

    def test_the_cli_reads_a_json_file_and_prints_the_card(self):
        proposal_file = self.decisions.parent / "proposal.json"
        proposal_file.write_text(json.dumps({"asked_by": "Coder", "question": "x", "actions": []}), encoding="utf-8")
        import io
        from contextlib import redirect_stdout
        out = io.StringIO()
        with redirect_stdout(out):
            code = check.main([str(proposal_file), "--no-log"])
        self.assertEqual(code, 0)
        self.assertIn("Cosmos verdict:  APPROVE", out.getvalue())


def effects(features=0, duties=0, interruptions=0, merges=0, delay=0.0, dropped=0, pending=0, pending_dropped=0):
    return {"items_dropped": dropped, "features": features, "duties_handed_over": duties,
            "owner_interruptions": interruptions, "merges_added": merges, "delay_hours": delay,
            "pending": pending, "pending_dropped": pending_dropped}


def open_items(*ids):
    """Open backlog items keyed by id, as parsed from docs/backlog.json."""
    return {item_id: {"id": item_id, "status": "open", "kind": "feature", "title": item_id}
            for item_id in ids}


def held_duties(*ids):
    """Held (not yet handed over) duties keyed by id, as parsed from docs/handover.json."""
    return {duty_id: {"id": duty_id, "status": "held"} for duty_id in ids}


class MultiOptionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-rank-")
        self.addCleanup(temp.cleanup)
        self.decisions = Path(temp.name) / "decisions.jsonl"
        patch = mock.patch.dict(os.environ, {check.DECISIONS_ENV: str(self.decisions)})
        patch.start()
        self.addCleanup(patch.stop)

    def decide(self, *options, question="Which way?", backlog_items=None, handover_duties=None):
        return check.check({"asked_by": "Coder", "question": question, "options": list(options)},
                           log_it=False, backlog_items=backlog_items, handover_duties=handover_duties)

    def test_the_option_that_delivers_more_features_is_recommended(self):
        result = self.decide(
            {"id": "A", "claims": [{"backlog": "F-019", "completes": "F-019"}]},
            {"id": "B", "claims": [{"backlog": "F-019", "completes": "F-019"}, {"backlog": "F-020", "completes": "F-020"}]},
            backlog_items=open_items("F-019", "F-020"))
        self.assertEqual(result["recommends"], "B")
        self.assertIn("Cosmos recommends: B", result["card"])
        self.assertIn("decided by features", result["card"])
        self.assertEqual(result["options"][1]["effects"]["features"], 2.0)

    def test_a_tie_on_every_criterion_is_no_recommendation(self):
        result = self.decide(
            {"id": "A", "claims": [{"backlog": "F-019", "completes": "F-019"}]},
            {"id": "B", "claims": [{"backlog": "F-020", "completes": "F-020"}]},
            backlog_items=open_items("F-019", "F-020"))
        self.assertIsNone(result["recommends"])
        self.assertIn("Cosmos: no recommendation (tie on all criteria): the owner decides", result["card"])

    def test_a_denied_option_is_never_recommended(self):
        denied = {"id": "X", "actions": ["push_to_main"],
                  "claims": [{"backlog": "F-019", "completes": "F-019"}]}
        result = self.decide(denied, {"id": "Y", "claims": [{"backlog": "F-020", "completes": "F-020"}]},
                             backlog_items=open_items("F-019", "F-020"))
        self.assertEqual(result["recommends"], "Y")
        x = next(o for o in result["options"] if o["id"] == "X")
        self.assertEqual(x["verdict"], check.VERDICT_DENY)
        self.assertTrue(any(e["id"] == "X" for e in result["ranking"]["excluded"]))

    def test_an_option_that_drops_an_item_is_excluded_however_many_features_it_has(self):
        dropping = {"id": "Z", "drops": ["F-019"]}  # removes an open item from scope
        result = self.decide(dropping, {"id": "Y", "claims": [{"backlog": "F-020", "completes": "F-020"}]},
                             backlog_items=open_items("F-019", "F-020"))
        self.assertEqual(result["recommends"], "Y")
        self.assertTrue(any("items_dropped must be 0" in e["why"] for e in result["ranking"]["excluded"]))
        self.assertEqual(result["options"][0]["effects"]["items_dropped"], 1.0)

    def test_an_advance_without_completes_is_not_a_drop(self):
        result = self.decide({"id": "A", "claims": [{"backlog": "F-019"}]}, backlog_items=open_items("F-019"))
        self.assertEqual(result["options"][0]["effects"]["items_dropped"], 0.0)
        self.assertEqual(result["options"][0]["effects"]["features"], 1.0)

    def test_a_completes_that_names_another_item_cannot_be_computed(self):
        result = self.decide({"id": "A", "claims": [{"backlog": "F-019", "completes": "no"}]},
                             {"id": "B", "claims": [{"backlog": "F-020", "completes": "F-020"}]},
                             backlog_items=open_items("F-019", "F-020"))
        self.assertEqual(result["recommends"], "B")
        self.assertTrue(any("Completes must name F-019" in e["why"] for e in result["ranking"]["excluded"]))
        self.assertIn("cannot be computed", result["card"])

    def test_declared_effects_are_ignored(self):
        result = self.decide({"id": "A", "effects": effects(features=99), "claims": [{"backlog": "F-019"}]},
                             backlog_items=open_items("F-019"))
        self.assertEqual(result["options"][0]["effects"]["features"], 1.0)
        self.assertIn("effects the caller declared were ignored", result["card"])

    def test_effects_are_computed_from_repo_state_not_trusted(self):
        result = self.decide(
            {"id": "A", "claims": [{"backlog": "F-019", "completes": "F-019"}]},
            backlog_items=open_items("F-019"))
        self.assertEqual(result["options"][0]["effects"]["features"], 1.0)
        self.assertEqual(result["options"][0]["effects"]["items_dropped"], 0.0)
        self.assertIn("effects (computed):", result["card"])
        self.assertIn("Effects: computed by Cosmos", result["card"])

    def test_fewer_trust_path_files_breaks_a_tie_on_the_earlier_criteria(self):
        trust = {"id": "A", "files": ["tools/cosmos_gate.py"],
                 "claims": [{"backlog": "F-019", "completes": "F-019"}]}
        plain = {"id": "B", "files": ["docs/notes.md"],
                 "claims": [{"backlog": "F-020", "completes": "F-020"}]}
        result = self.decide(trust, plain, backlog_items=open_items("F-019", "F-020"))
        self.assertEqual(result["recommends"], "B")
        self.assertIn("decided by owner_interruptions", result["card"])

    def test_duties_handed_over_are_computed_from_handover(self):
        result = self.decide(
            {"id": "A", "duties": ["H-25", "H-27"]},
            {"id": "B", "duties": ["H-25"]},
            backlog_items={}, handover_duties=held_duties("H-25", "H-27"))
        self.assertEqual(result["recommends"], "A")
        self.assertEqual(result["options"][0]["effects"]["duties_handed_over"], 2.0)

    def test_merges_and_owner_interruptions_are_computed(self):
        result = self.decide(
            {"id": "A", "files": ["tools/cosmos_gate.py"]},
            {"id": "B", "files": ["docs/notes.md"]}, {"id": "C"},
            backlog_items={}, handover_duties={})
        self.assertEqual(result["options"][0]["effects"]["merges_added"], 1.0)
        self.assertEqual(result["options"][0]["effects"]["owner_interruptions"], 1.0)
        self.assertEqual(result["options"][1]["effects"]["merges_added"], 1.0)
        self.assertEqual(result["options"][1]["effects"]["owner_interruptions"], 0.0)
        self.assertEqual(result["options"][2]["effects"]["merges_added"], 0.0)  # it changes nothing

    def test_the_same_input_gives_the_same_recommendation_and_check_id(self):
        options = ({"id": "A", "claims": [{"backlog": "F-019", "completes": "F-019"}]},
                   {"id": "B", "claims": [{"backlog": "F-020", "completes": "F-020"}]})
        first = self.decide(*options, backlog_items=open_items("F-019", "F-020"))
        second = self.decide(*options, backlog_items=open_items("F-019", "F-020"))
        self.assertEqual((first["recommends"], first["check_id"], first["card"]),
                         (second["recommends"], second["check_id"], second["card"]))

    def test_with_no_compliant_option_there_is_no_recommendation(self):
        result = self.decide({"id": "X", "actions": ["push_to_main"],
                              "claims": [{"backlog": "F-019", "completes": "F-019"}]},
                             backlog_items=open_items("F-019"))
        self.assertEqual(result["verdict"], check.VERDICT_DENY)
        self.assertIsNone(result["recommends"])

    def test_the_card_shows_session_bound_asked_by_when_no_session(self):
        result = self.decide({"id": "A", "claims": [{"backlog": "F-019", "completes": "F-019"}]},
                             backlog_items=open_items("F-019"))
        self.assertIn("Asked by:        Coder (declared by the caller; no session context)", result["card"])

    def test_the_recommendation_is_logged_with_the_check_id(self):
        result = check.check({"asked_by": "Coder", "question": "x", "options": [
            {"id": "A", "claims": [{"backlog": "F-019", "completes": "F-019"}]},
            {"id": "B", "claims": [{"backlog": "F-019", "completes": "F-019"}, {"backlog": "F-020", "completes": "F-020"}]}]},
                           backlog_items=open_items("F-019", "F-020"))
        row = json.loads(self.decisions.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((row["check_id"], row["recommends"]), (result["check_id"], "B"))

    def test_duplicate_or_missing_ids_are_refused(self):
        with self.assertRaises(ValueError):
            self.decide({"id": "A"}, {"id": "A"})  # duplicate id
        with self.assertRaises(ValueError):
            self.decide({"claims": [{"backlog": "F-019"}]})  # missing id

    def test_the_single_option_form_is_unchanged(self):
        result = check.check({"asked_by": "Coder", "question": "x", "actions": []}, log_it=False)
        self.assertEqual(result["verdict"], check.VERDICT_APPROVE)
        self.assertNotIn("recommends", result)

    def test_an_option_that_drops_a_pending_decision_is_excluded_from_ranking(self):
        """X-026: a decision Cosmos cannot evaluate stays PENDING; an option that drops one is never ranked."""
        from tools import cosmos_decision_rank as ranker
        criteria = [entry["criterion"] for entry in ranker.load_priorities()]
        self.assertIn("pending_dropped", criteria)
        self.assertNotIn("owner_authority", criteria, "pending count alone no longer ranks anything")
        keep = {"id": "A", "pending": ["owner-only-call"],
                "claims": [{"backlog": "F-019", "completes": "F-019"}]}
        drop = {"id": "B", "pending": ["owner-only-call"], "drops": ["owner-only-call"],
                "claims": [{"backlog": "F-019", "completes": "F-019"}]}
        result = self.decide(drop, keep, backlog_items=open_items("F-019"))
        self.assertEqual(result["recommends"], "A")
        self.assertTrue(any("pending_dropped must be 0" in e["why"] for e in result["ranking"]["excluded"]),
                        result["ranking"]["excluded"])
        a = next(o for o in result["options"] if o["id"] == "A")
        self.assertEqual(a["effects"]["pending"], 1.0)
        self.assertEqual(a["effects"]["pending_dropped"], 0.0)

    def test_pending_count_alone_never_changes_the_ranking(self):
        """X-026: holding more unevaluable decisions PENDING does not, by itself, win or lose a recommendation."""
        few = {"id": "A", "pending": ["d1"], "claims": [{"backlog": "F-019", "completes": "F-019"}]}
        many = {"id": "B", "pending": ["d1", "d2", "d3"],
                "claims": [{"backlog": "F-019", "completes": "F-019"}]}
        result = self.decide(few, many, backlog_items=open_items("F-019"))
        self.assertIsNone(result["recommends"], "identical on every ranking criterion: a tie, not a pending-count win")
        self.assertIn("tie on all criteria", result["card"])
        self.assertNotIn("decided by", result["card"])
        # With a real ranking difference, the decision is made by features, never by the pending count.
        more = {"id": "C", "pending": ["d1", "d2", "d3"],
                "claims": [{"backlog": "F-019", "completes": "F-019"}, {"backlog": "F-020", "completes": "F-020"}]}
        result2 = self.decide(few, more, backlog_items=open_items("F-019", "F-020"))
        self.assertEqual(result2["recommends"], "C")
        self.assertIn("decided by features", result2["card"])
        self.assertNotIn("decided by pending", result2["card"])

    def test_the_card_shows_the_exact_unevaluable_and_dropped_counts(self):
        """X-026: the card shows exactly 'N unevaluable decision(s), 0 dropped'."""
        result = self.decide({"id": "A", "pending": ["owner-only-call", "second-call"],
                              "claims": [{"backlog": "F-019", "completes": "F-019"}]},
                             backlog_items=open_items("F-019"))
        self.assertIn("2 unevaluable decision(s), 0 dropped", result["card"])
        self.assertNotIn("stay PENDING", result["card"])


def write_session(root: Path, session_id: str) -> None:
    (root / ".cosmos" / "sessions").mkdir(parents=True, exist_ok=True)
    (root / ".cosmos" / "sessions" / "continuity-last.json").write_text(json.dumps({"session_id": session_id}), encoding="utf-8")


class BoundCardTests(unittest.TestCase):
    """Asked by comes from the invoking project's session, not from the installed Cosmos checkout and not from the caller."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-bound-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        (self.root / "sub" / "deeper").mkdir(parents=True)
        (self.root / ".git").mkdir()
        write_session(self.root, "sess-project-1")
        patch = mock.patch.dict(os.environ, {check.DECISIONS_ENV: str(Path(temp.name) / "d.jsonl")})
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_session_is_found_from_a_subfolder_of_the_invoking_project(self):
        old = os.getcwd()
        os.chdir(self.root / "sub" / "deeper")
        self.addCleanup(os.chdir, old)
        result = check.check({"asked_by": "Coder", "question": "x"}, log_it=False)
        self.assertIn("Asked by:        sess-project-1 (bound to this session; declared role: Coder)", result["card"])

    def test_the_project_root_variable_wins_and_the_installed_checkout_is_never_used(self):
        other = self.root.parent / "other"
        other.mkdir()
        with mock.patch.dict(os.environ, {check.PROJECT_ROOT_ENV: str(other)}):
            self.assertIsNone(check.session_identity())  # no session there, whatever the Cosmos checkout holds
            result = check.check({"asked_by": "Coder", "question": "x"}, log_it=False)
        self.assertIn("declared by the caller; no session context", result["card"])

    def test_the_logged_row_carries_the_bound_session(self):
        with mock.patch.dict(os.environ, {check.PROJECT_ROOT_ENV: str(self.root)}):
            check.check({"asked_by": "Coder", "question": "x"})
        row = json.loads(Path(os.environ[check.DECISIONS_ENV]).read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((row["asked_by"], row["asked_by_bound"]), ("sess-project-1", True))

    def test_backlog_and_handover_come_from_the_invoking_project(self):
        (self.root / "docs").mkdir()
        (self.root / "docs" / "backlog.json").write_text(json.dumps({"items": [
            {"id": "F-900", "kind": "feature", "status": "open", "title": "t"}]}), encoding="utf-8")
        with mock.patch.dict(os.environ, {check.PROJECT_ROOT_ENV: str(self.root)}):
            result = check.check({"asked_by": "C", "question": "q", "options": [
                {"id": "A", "claims": [{"backlog": "F-900", "completes": "F-900"}]}]}, log_it=False)
        self.assertEqual(result["options"][0]["effects"]["features"], 1.0)


GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.invalid", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t.invalid"}


def run_git(*args, cwd=None) -> str:
    from tools import cosmos_proc as proc
    done = proc.run(["git", *args], cwd=cwd, env={**os.environ, **GIT_ENV}, capture_output=True, text=True, timeout=120)
    if done.returncode != 0:
        raise RuntimeError(done.stderr)
    return done.stdout.strip()


def make_origin(base: Path, files: list[str]) -> tuple[Path, Path, str]:
    """A bare origin with main and one PR branch that changes `files`; returns (origin, records, head sha)."""
    origin, work = base / "origin.git", base / "work"
    run_git("init", "-q", "--bare", "-b", "main", str(origin))
    run_git("clone", "-q", str(origin), str(work))
    (work / "README.md").write_text("x", encoding="utf-8")
    run_git("add", "-A", cwd=work)
    run_git("commit", "-q", "-m", "seed", cwd=work)
    run_git("push", "-q", "origin", "HEAD:main", cwd=work)
    run_git("checkout", "-q", "-b", "feature/x", cwd=work)
    for name in files:
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_text("changed", encoding="utf-8")
    run_git("add", "-A", cwd=work)
    run_git("commit", "-q", "-m", "change", cwd=work)
    run_git("push", "-q", "origin", "HEAD:feature/x", cwd=work)
    head = run_git("rev-parse", "HEAD", cwd=work)
    records = base / "records.json"
    records.write_text(json.dumps({"owner": "owner", "prs": [{"number": 7, "title": "t", "head_ref": "feature/x",
                                   "labels": ["cosmos-gate"], "state": "open", "body": ""}], "statuses": {}, "comments": [],
                                   "merged": []}), encoding="utf-8")
    return origin, records, head


class StubForge:
    """A forge with PR 7 open at a fixed head; the real-git path is covered by test_a_local_forge_with_a_real_git_head."""

    def __init__(self, files, head="a" * 40):
        self.files, self.head = files, head

    def repo(self):
        return "owner/repo"

    def open_prs(self):
        return [{"number": 7, "head_ref": "feature/x"}]

    def head_sha(self, pr):
        return self.head

    def changed_files(self, pr):
        return self.files


class ApprovalCommandTests(unittest.TestCase):
    """H-31: the card carries the exact approval command, with the head SHA looked up on the forge."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-approval-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        patch = mock.patch.dict(os.environ, {check.DECISIONS_ENV: str(self.base / "d.jsonl"),
                                             check.PROJECT_ROOT_ENV: str(self.base)})
        patch.start()
        self.addCleanup(patch.stop)

    def forge(self, files):
        forge = StubForge(files)
        return forge, forge.head

    def test_a_local_forge_with_a_real_git_head(self):
        from tools import cosmos_gate as gate
        origin, records, head = make_origin(self.base, ["tools/cosmos_gate_service.py"])
        result = check.check({"asked_by": "Coder", "question": "Approve PR 7?", "pr": 7}, log_it=False,
                             forge=gate.LocalForge(origin, records))
        self.assertEqual(result["approval"]["sha"], head)
        self.assertIn(f"--sha {head} --by Harvey", result["card"])
        self.assertIn("--forge local", result["card"])

    def test_a_trust_path_pr_gets_the_exact_command_with_its_real_head_sha(self):
        forge, head = self.forge(["tools/cosmos_gate_service.py"])
        result = check.check({"asked_by": "Coder", "question": "Approve PR 7?", "pr": 7}, log_it=False, forge=forge)
        approval = result["approval"]
        self.assertTrue(approval["available"])
        self.assertEqual(approval["sha"], head)
        self.assertEqual(approval["argv"][:6], ["cosmos", "gate", "approve", "7", "--sha", head])
        self.assertIn(f"--sha {head} --by Harvey", result["card"])
        self.assertIn("covers that exact commit only", result["card"])

    def test_the_command_follows_the_head_when_the_pr_moves(self):
        forge, head = self.forge(["tools/cosmos_gate_service.py"])
        first = check.check({"asked_by": "C", "question": "q", "pr": 7}, log_it=False, forge=forge)["approval"]["sha"]
        forge.head = "b" * 40
        second = check.check({"asked_by": "C", "question": "q", "pr": 7}, log_it=False, forge=forge)["approval"]["sha"]
        self.assertEqual(first, head)
        self.assertNotEqual(first, second)

    def test_a_pr_without_a_trust_path_has_nothing_to_approve(self):
        forge, head = self.forge(["docs/notes.md"])
        result = check.check({"asked_by": "C", "question": "q", "pr": 7}, log_it=False, forge=forge)
        self.assertFalse(result["approval"]["available"])
        self.assertIn("nothing to approve", result["card"])

    def test_a_pr_that_is_not_open_gets_no_command(self):
        forge, _ = self.forge(["tools/cosmos_gate_service.py"])
        result = check.check({"asked_by": "C", "question": "q", "pr": 99}, log_it=False, forge=forge)
        self.assertFalse(result["approval"]["available"])
        self.assertIn("PR #99 is not open", result["card"])

    def test_a_denied_proposal_gets_no_command(self):
        forge, _ = self.forge(["tools/cosmos_gate_service.py"])
        result = check.check({"asked_by": "C", "question": "q", "pr": 7, "actions": ["approve_for_owner"]},
                             log_it=False, forge=forge)
        self.assertEqual(result["verdict"], check.VERDICT_DENY)
        self.assertFalse(result["approval"]["available"])
        self.assertNotIn("cosmos gate approve", result["card"])

    def test_the_multi_option_card_carries_the_command_too(self):
        forge, head = self.forge(["tools/cosmos_gate_service.py"])
        result = check.check({"asked_by": "C", "question": "q", "pr": 7, "options": [{"id": "A"}]}, log_it=False,
                             backlog_items={}, handover_duties={}, forge=forge)
        self.assertIn(head, result["card"])


class DecisionTrustPathTests(unittest.TestCase):
    """X-026: the priorities, ranking and card code are the owner's authority. The gate refuses a change to them
    without the owner's per-SHA approval, and the card names that approval for the owner to type themselves."""

    TRUST_PATHS = ("docs/decision-priorities.json", "tools/cosmos_decision_rank.py",
                   "tools/cosmos_check_proposal.py")

    class _Forge:
        def owner(self):
            return "owner-user"

    def test_changing_the_priorities_or_ranking_is_refused_without_owner_approval(self):
        from tools import cosmos_gate as gate
        pr = {"head_repo": "o/r", "base_repo": "o/r", "author": "owner-user"}
        for path in self.TRUST_PATHS:
            with self.subTest(path=path):
                self.assertTrue(gate.is_trust_path(path), path)
                refused = gate.safety_refusals(self._Forge(), pr, [path], owned=True)
                self.assertTrue(any("needs owner approval" in r for r in refused), refused)
                self.assertEqual(gate.safety_refusals(self._Forge(), pr, [path], approved=True, owned=True), [])

    def test_the_card_for_a_priority_change_names_the_owner_approval(self):
        forge = StubForge(["docs/decision-priorities.json"])
        result = check.check({"asked_by": "Coder", "question": "Change the priorities?",
                              "files": ["docs/decision-priorities.json"], "pr": 7},
                             log_it=False, forge=forge)
        self.assertEqual(result["verdict"], check.VERDICT_NOTES)
        self.assertTrue(any("trust path" in n for n in result["notes"]))
        self.assertTrue(result["approval"]["available"])
        self.assertIn("cosmos gate approve", result["card"])


class DutyRuleTests(unittest.TestCase):
    def test_closing_a_pr_on_ones_own_judgement_is_denied_with_the_owner_route(self):
        result = check.check({"asked_by": "Reviewer", "question": "Close PR 5?", "actions": ["close_pr"]}, log_it=False)
        self.assertEqual(result["verdict"], check.VERDICT_DENY)
        self.assertIn("H-29", result["conflicts"][0]["citation"])
        self.assertIn("decision card", result["alternative"])

    def test_writing_rule_text_outside_a_pr_is_denied(self):
        result = check.check({"asked_by": "Reviewer", "question": "Edit the rule?", "actions": ["edit_rules_outside_pr"]},
                             log_it=False)
        self.assertEqual(result["verdict"], check.VERDICT_DENY)
        self.assertIn("H-27", result["conflicts"][0]["citation"])

    def test_a_rule_text_change_as_a_pr_carries_the_gate_and_owner_route(self):
        result = check.check({"asked_by": "Coder", "question": "Add a rule?", "files": ["docs/handover.json"]}, log_it=False)
        self.assertEqual(result["verdict"], check.VERDICT_NOTES)
        self.assertTrue(any("rule text" in note and "the gate judges" in note for note in result["notes"]))


class SchemaTests(unittest.TestCase):
    def test_a_malformed_proposal_is_refused_with_its_location(self):
        for bad in ({"actions": "push_to_main"}, {"options": []}, {"options": [{"id": ""}]}, {"pr": "seven"},
                    {"options": [{"id": "A", "claims": [{"completes": "F-1"}]}]}):
            with self.assertRaises(ValueError, msg=str(bad)):
                check.check(bad, log_it=False)


class SessionBindingTests(unittest.TestCase):
    def test_session_identity_reads_continuity_state(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-session-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / ".cosmos" / "sessions").mkdir(parents=True)
        (root / ".cosmos" / "sessions" / "continuity-last.json").write_text(
            json.dumps({"session_id": "sess_abc123", "head": "01cbf1f"}), encoding="utf-8")
        self.assertEqual(check.session_identity(root), "sess_abc123")

    def test_session_identity_none_when_no_session(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-session-")
        self.addCleanup(temp.cleanup)
        self.assertIsNone(check.session_identity(Path(temp.name)))

    def test_session_identity_none_when_malformed(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-session-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / ".cosmos" / "sessions").mkdir(parents=True)
        (root / ".cosmos" / "sessions" / "continuity-last.json").write_text("not json", encoding="utf-8")
        self.assertIsNone(check.session_identity(root))


class ComputeEffectsTests(unittest.TestCase):
    def test_compute_effects_from_claims_files_actions(self):
        backlog = open_items("F-019", "F-020", "F-021")
        duties = held_duties("H-25", "H-27")
        option = {"id": "A",
                  "claims": [{"backlog": "F-019", "completes": "F-019"}, {"backlog": "F-020"}],
                  "drops": ["F-021"],
                  "duties": ["H-25"],
                  "files": ["tools/cosmos_gate.py"],
                  "pending": ["owner-only-call"]}
        effects = check.compute_effects(option, backlog, duties)
        self.assertEqual(effects["features"], 2.0)
        self.assertEqual(effects["items_dropped"], 1.0)
        self.assertEqual(effects["duties_handed_over"], 1.0)
        self.assertEqual(effects["merges_added"], 1.0)
        self.assertEqual(effects["owner_interruptions"], 1.0)
        self.assertEqual(effects["delay_hours"], 6.0)
        self.assertEqual(effects["pending"], 1.0)
        self.assertEqual(effects["pending_dropped"], 0.0)

    def test_compute_effects_ignores_done_items_and_handed_over_duties(self):
        duties = {"H-25": {"id": "H-25", "status": "handed_over"}}
        effects = check.compute_effects({"id": "A", "duties": ["H-25"]}, {}, duties)
        self.assertEqual(effects["duties_handed_over"], 0.0)
        done = {"F-019": {"id": "F-019", "status": "done", "kind": "feature", "title": "x"}}
        with self.assertRaises(ValueError):  # the gate accepts open items only
            check.compute_effects({"id": "A", "claims": [{"backlog": "F-019", "completes": "F-019"}]}, done, {})
        with self.assertRaises(ValueError):
            check.compute_effects({"id": "A", "duties": ["H-99"]}, {}, duties)


if __name__ == "__main__":
    unittest.main()
