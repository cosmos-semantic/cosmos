"""Regression guards for decision autonomy (EXECUTION-PROTOCOL §18, DEC-2026-0917-01).

Operator directive 2026-09-17: agents decide low and medium risk choices by
picking the option that strengthens Cosmos and aligns closest to its documents;
only high and critical risk, or genuinely inseparable options, go to the
operator. The verdict is computed by the system from the policy, never by the
agent.
"""
from __future__ import annotations

import copy
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tools import cosmos_decisions as decisions

REPO_ROOT = Path(__file__).resolve().parents[2]


def option(oid, *, strength="strengthens", score=8, risk=("local_reversible",), change_class="A", summary=None):
    return {"id": oid, "summary": summary or f"Option {oid}", "pros": ["p"], "cons": ["c"], "strength": strength,
            "alignment_score": score, "risk_factors": list(risk), "change_class": change_class,
            "citations": ["docs/EXECUTION-PROTOCOL.md §18"]}


class DecisionAutonomyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-decisions-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "governance" / "policy").mkdir(parents=True)
        shutil.copy(REPO_ROOT / decisions.POLICY_RELATIVE, self.root / decisions.POLICY_RELATIVE)
        (self.root / "docs").mkdir()
        (self.root / "docs" / "EXECUTION-PROTOCOL.md").write_text("# Protocol\n", encoding="utf-8")

    def envelope(self, options, recommendation, blocks_all_work=False):
        return {"schema": decisions.ENVELOPE_SCHEMA, "question": "How should live sessions run Cosmos?",
                "context": "ctx", "options": options, "recommendation": recommendation, "blocks_all_work": blocks_all_work}

    def decide(self, env, session_id="s-1"):
        return decisions.decide(self.root, env, session_id)

    def test_low_and_medium_risk_proceed_with_top_ranked_option(self):
        env = self.envelope([option("serve-main", score=9, risk=("changes_live_environment_reversibly",)),
                             option("switch-checkout", score=6), option("stay", strength="weakens", score=3)], "serve-main")
        result = self.decide(env)
        self.assertEqual(result["verdict"], decisions.PROCEED)
        self.assertEqual(result["chosen"], "serve-main")
        self.assertEqual(result["risk"], "MEDIUM")
        self.assertEqual(decisions.pending(self.root), [])

    def test_high_and_critical_risk_require_operator_parked_or_stopped(self):
        env = self.envelope([option("deploy", risk=("external_or_outward_facing",)), option("b", score=5), option("c", score=4)], "deploy")
        result = self.decide(env)
        self.assertEqual((result["verdict"], result["risk"], result["handling"]), (decisions.OPERATOR_REQUIRED, "HIGH", "PARK"))
        env = self.envelope([option("rotate", risk=("irreversible",)), option("b", score=5), option("c", score=4)], "rotate", True)
        result = self.decide(env)
        self.assertEqual((result["verdict"], result["risk"], result["handling"]), (decisions.OPERATOR_REQUIRED, "CRITICAL", "STOP"))
        self.assertEqual(len(decisions.pending(self.root)), 2)

    def test_scope_expansion_and_weakening_classes_are_high_risk(self):
        for change_class in ("C", "D"):
            env = self.envelope([option("x", change_class=change_class), option("y", score=5), option("z", score=4)], "x")
            self.assertEqual(self.decide(env)["verdict"], decisions.OPERATOR_REQUIRED, change_class)

    def test_weakening_recommendation_is_rejected_when_stronger_option_exists(self):
        env = self.envelope([option("fast", strength="weakens", score=10), option("robust", score=7), option("c", score=5)], "fast")
        result = self.decide(env)
        self.assertEqual(result["verdict"], decisions.REJECTED)
        self.assertIn("weakens Cosmos", result["reasons"][0])
        self.assertIn("robust", result["reasons"][0])

    def test_strength_outranks_alignment_score_and_convenience(self):
        env = self.envelope([option("convenient", strength="neutral", score=10), option("stronger", score=6), option("c", strength="weakens", score=9)], "stronger")
        result = self.decide(env)
        self.assertEqual((result["verdict"], result["chosen"]), (decisions.PROCEED, "stronger"))

    def test_recommendation_contradicting_own_scoring_is_rejected(self):
        env = self.envelope([option("a", score=9), option("b", score=6), option("c", score=5)], "b")
        result = self.decide(env)
        self.assertEqual(result["verdict"], decisions.REJECTED)
        self.assertIn("contradicts", result["reasons"][0])

    def test_inseparable_options_go_to_operator_with_recommendation(self):
        env = self.envelope([option("a", score=8), option("b", score=8), option("c", score=5)], "a")
        result = self.decide(env)
        self.assertEqual(result["verdict"], decisions.OPERATOR_REQUIRED)
        self.assertIn("inseparable", result["reasons"][0])
        env = self.envelope([option("a", score=8), option("b", score=8, risk=("modifies_durable_or_shared_state",)), option("c", score=5)], "a")
        self.assertEqual(self.decide(env)["verdict"], decisions.PROCEED)  # lower risk separates them

    def test_invalid_envelopes_are_rejected(self):
        good = self.envelope([option("a"), option("b", score=5), option("c", score=4)], "a")
        cases = {
            "two options": lambda e: e.update(options=e["options"][:2]),
            "duplicate ids": lambda e: e["options"][1].update(id="a"),
            "same summary": lambda e: e["options"][1].update(summary=e["options"][0]["summary"]),
            "no cons": lambda e: e["options"][0].update(cons=[]),
            "bad strength": lambda e: e["options"][0].update(strength="great"),
            "score range": lambda e: e["options"][0].update(alignment_score=11),
            "unknown factor": lambda e: e["options"][0].update(risk_factors=["probably_fine"]),
            "missing citation file": lambda e: e["options"][0].update(citations=["docs/NOT-A-DOC.md"]),
            "citation outside project": lambda e: e["options"][0].update(citations=["../../etc/passwd"]),
            "recommendation not an option": lambda e: e.update(recommendation="z"),
            "blocks flag": lambda e: e.update(blocks_all_work="no"),
        }
        for name, mutate in cases.items():
            env = copy.deepcopy(good)
            mutate(env)
            self.assertEqual(self.decide(env)["verdict"], decisions.REJECTED, name)

    def test_log_is_hash_chained_and_tamper_blocks_new_decisions(self):
        env = self.envelope([option("a"), option("b", score=5), option("c", score=4)], "a")
        self.decide(env)
        self.decide(env)
        self.assertTrue(decisions.verify_log(self.root)["chain_valid"])
        path = decisions.log_path(self.root)
        lines = path.read_text(encoding="utf-8").splitlines()
        event = json.loads(lines[0])
        self.assertEqual(event["verdict"], decisions.PROCEED)
        event["verdict"] = decisions.OPERATOR_REQUIRED  # forge a different outcome
        lines[0] = json.dumps(event, sort_keys=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertFalse(decisions.verify_log(self.root)["chain_valid"])
        with self.assertRaises(decisions.DecisionError):
            self.decide(env)

    def test_policy_cannot_make_high_risk_autonomous(self):
        path = self.root / decisions.POLICY_RELATIVE
        policy = json.loads(path.read_text(encoding="utf-8"))
        policy["autonomous_levels"] = ["LOW", "MEDIUM", "HIGH"]
        path.write_text(json.dumps(policy), encoding="utf-8")
        with self.assertRaises(decisions.DecisionError):
            decisions.load_policy(self.root)

    def test_operator_questions_allowed_only_with_recent_pending_decision(self):
        verdict = decisions.operator_question_allowed(self.root, "s-1")
        self.assertFalse(verdict["allowed"])
        self.assertIn("§18", verdict["reason"])
        env = self.envelope([option("deploy", risk=("external_or_outward_facing",)), option("b", score=5), option("c", score=4)], "deploy")
        result = self.decide(env, session_id="s-1")
        self.assertTrue(decisions.operator_question_allowed(self.root, "s-1")["allowed"])
        self.assertFalse(decisions.operator_question_allowed(self.root, "s-other")["allowed"])
        later = datetime.now(timezone.utc) + timedelta(hours=2)
        self.assertFalse(decisions.operator_question_allowed(self.root, "s-1", now=later)["allowed"])
        with self.assertRaises(decisions.DecisionError):
            decisions.resolve(self.root, result["decision_id"], "deploy", interactive=False)
        decisions.resolve(self.root, result["decision_id"], "b", interactive=True)
        self.assertEqual(decisions.pending(self.root), [])

    def test_repository_policy_is_valid(self):
        policy = decisions.load_policy(REPO_ROOT)
        self.assertEqual(policy["autonomous_levels"], ["LOW", "MEDIUM"])


if __name__ == "__main__":
    unittest.main()
