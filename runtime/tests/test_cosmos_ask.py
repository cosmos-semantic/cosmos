"""F-032: `cosmos ask` gives the owner Cosmos's own decision card, unchanged, for a typed question, for a question with options, and for
a full proposal file. Every test logs to its own temporary decisions file (never the owner's ~/.cosmos/decisions.jsonl)."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_ask as ask
from tools import cosmos_check_proposal as check
from tools import cosmos_proc as proc

ROOT = Path(__file__).resolve().parents[2]
CHECK_ID = re.compile(r"check id ([0-9a-f]{12})")


class _Isolated(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp(prefix="cosmos-ask-test-"))
        self.addCleanup(shutil.rmtree, self.work, True)
        self.decisions = self.work / "decisions.jsonl"
        patcher = mock.patch.dict(os.environ, {check.DECISIONS_ENV: str(self.decisions)})
        patcher.start()
        self.addCleanup(patcher.stop)


class AskTests(_Isolated):
    def test_build_proposal_has_question_actions_files(self) -> None:
        proposal = ask.build_proposal("Should I merge?")
        self.assertEqual(proposal, {"asked_by": "the owner", "question": "Should I merge?", "actions": [], "files": []})

    def test_the_card_is_the_engines_output_unchanged(self) -> None:
        card = ask.ask("Should I merge this PR?", no_log=True)
        engine = check.check(ask.build_proposal("Should I merge this PR?"), log_it=False)["card"]
        self.assertEqual(card, engine)
        self.assertIn("DECISION NEEDED", card)
        self.assertIn("APPROVE  /  ALTERNATIVE  /  DECLINE  /  Cosmos:", card)
        self.assertIsNotNone(CHECK_ID.search(card))

    def test_same_question_same_check_id_and_a_different_question_a_different_one(self) -> None:
        one = CHECK_ID.search(ask.ask("a stable question", no_log=True)).group(1)
        again = CHECK_ID.search(ask.ask("a stable question", no_log=True)).group(1)
        other = CHECK_ID.search(ask.ask("another question", no_log=True)).group(1)
        self.assertEqual(one, again)
        self.assertNotEqual(one, other)

    def test_asking_logs_the_check_id_where_the_guard_looks(self) -> None:
        card = ask.ask("Is this logged?")
        row = json.loads(self.decisions.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(row["check_id"], CHECK_ID.search(card).group(1))
        self.assertEqual(row["asked_by"], "the owner")

    def test_no_log_writes_nothing(self) -> None:
        ask.ask("Is this logged?", no_log=True)
        self.assertFalse(self.decisions.exists())

    def test_options_give_the_options_card_with_a_recommendation_and_the_effects_line(self) -> None:
        card = ask.ask("Which first?", options=["A", "B"], no_log=True)
        self.assertIn("A [", card)
        self.assertIn("B [", card)
        self.assertIn("Recommended:", card)
        self.assertIn("Effects:", card)
        self.assertEqual(card, check.check(ask.build_proposal("Which first?", options=["A", "B"]), log_it=False)["card"])

    def test_a_forbidden_action_in_a_proposal_file_is_denied_with_its_rule_and_alternative(self) -> None:
        proposal = ask.validate({"question": "Push this to main?", "actions": ["push_to_main"]})
        card = ask.ask("", proposal=proposal, no_log=True)
        self.assertIn("DENY WITH NOTES", card)
        self.assertIn("agents never push to main", card)
        self.assertIn("Compliant alternative", card)

    def test_a_proposal_with_an_unknown_field_or_no_question_is_refused_with_the_reason(self) -> None:
        with self.assertRaisesRegex(ValueError, "question"):
            ask.validate({"actions": []})
        with self.assertRaisesRegex(ValueError, "colour"):
            ask.validate({"question": "q", "colour": "red"})
        with self.assertRaises(ValueError):
            ask.validate({"question": "q", "options": [{"actions": []}]})


class CommandTests(_Isolated):
    def _cosmos(self, *args: str) -> "proc.subprocess.CompletedProcess":
        env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8"}
        return proc.run([sys.executable, "-m", "tools.cosmos", "ask", *args], cwd=str(ROOT), env=env, capture_output=True,
                        text=True, timeout=120, stdin=proc.DEVNULL)

    def test_the_command_prints_the_card_and_exits_zero(self) -> None:
        done = self._cosmos("Should I merge this PR?")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, ask.ask("Should I merge this PR?", no_log=True))
        self.assertTrue(self.decisions.is_file())

    def test_no_question_is_a_usage_error(self) -> None:
        done = self._cosmos()
        self.assertEqual(done.returncode, 2)
        self.assertIn("type a question", done.stderr)
        self.assertFalse(self.decisions.exists())

    def test_a_proposal_file_is_read_and_a_bad_one_is_refused(self) -> None:
        good, bad = self.work / "good.json", self.work / "bad.json"
        good.write_text(json.dumps({"question": "Skip the check?", "actions": ["skip_check"]}), encoding="utf-8")
        bad.write_text(json.dumps({"actions": ["skip_check"]}), encoding="utf-8")
        done = self._cosmos("--proposal", str(good))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("a required check is never skipped", done.stdout)
        refused = self._cosmos("--proposal", str(bad))
        self.assertEqual(refused.returncode, 2)
        self.assertIn("question", refused.stderr)


if __name__ == "__main__":
    unittest.main()
