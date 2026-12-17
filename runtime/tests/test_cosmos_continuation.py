"""Regression guards for continuation enforcement (P2.1, EXECUTION-PROTOCOL §18).

Operator directive 2026-09-17: agents must not stop because a task finished
when the next task is known; only a decision that blocks all remaining work, an
explicit operator pause, or a genuine stall may end the work. The system — the
Stop hook — enforces it.
"""
from __future__ import annotations

import json
import os
import shutil
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_continuation as continuation
from tools import cosmos_decisions as decisions
from tools import cosmos_session_lifecycle as lifecycle

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "tools" / "cosmos_session_lifecycle.py"


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
                   check=True, capture_output=True, text=True, timeout=60)


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-continuation-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "docs" / "plans").mkdir(parents=True)
        (self.root / "governance" / "policy").mkdir(parents=True)
        shutil.copy(REPO_ROOT / decisions.POLICY_RELATIVE, self.root / decisions.POLICY_RELATIVE)
        (self.root / "docs" / "EXECUTION-PROTOCOL.md").write_text("# Protocol\n", encoding="utf-8")
        self.tracker = self.root / "docs" / "plans" / "2026-09-16-ASSURANCE-KERNEL-TRACKER.md"
        self.tracker.write_text("# Tracker\n\n<!-- cosmos:current-task: P2.1 Enforce continuation -->\n", encoding="utf-8")
        _git(self.root, "init", "-q")
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-q", "-m", "init")
        self.transcript = self.root / "transcript.jsonl"

    def say(self, assistant: str | None = None, operator: str | None = None) -> None:
        with open(self.transcript, "a", encoding="utf-8") as handle:
            if operator is not None:
                handle.write(json.dumps({"type": "user", "message": {"role": "user", "content": operator}}) + "\n")
            if assistant is not None:
                handle.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": assistant}]}}) + "\n")

    def stop(self, active: bool = False, session_id: str = "s-1") -> str:
        return continuation.stop_hook_output(self.root, {"session_id": session_id, "stop_hook_active": active,
                                                         "transcript_path": str(self.transcript)})

    def test_finished_task_with_known_next_task_is_sent_back_to_work(self):
        self.say(operator="continue", assistant="W0.5.08 is merged. Everything passes.")
        output = json.loads(self.stop())
        self.assertEqual(output["decision"], "block")
        self.assertIn("Continue with the current task: P2.1 Enforce continuation", output["reason"])

    def test_question_to_operator_without_required_decision_cites_section_18(self):
        self.say(assistant="I built three options.\n\nWhich option do you want me to take?")
        output = json.loads(self.stop())
        self.assertIn("Do not stop to ask the operator", output["reason"])
        self.assertIn("cosmos_decisions.py decide", output["reason"])

    def test_explicit_operator_stop_or_pause_is_honoured(self):
        for prompt in ("stop", "Pause work for now.", "wait", "hold on"):
            self.say(operator=prompt, assistant="Understood.")
            self.assertEqual(self.stop(), "", prompt)

    def test_operator_mentioning_stop_inside_a_sentence_is_not_a_pause(self):
        self.say(operator="make the Stop hook enforce continuation", assistant="Done with step one.")
        self.assertNotEqual(self.stop(), "")

    def test_console_pause_allows_stop_and_cannot_be_set_non_interactively(self):
        with self.assertRaises(PermissionError):
            continuation.pause(self.root, "agent trying to escape", interactive=False)
        continuation.pause(self.root, "lunch", interactive=True)
        self.assertEqual(self.stop(), "")
        self.assertTrue(continuation.resume(self.root))
        self.assertNotEqual(self.stop(), "")

    def test_blocking_operator_decision_allows_stop_but_parked_one_does_not(self):
        option = lambda oid, **kw: {"id": oid, "summary": oid, "pros": ["p"], "cons": ["c"], "strength": "strengthens",
                                     "alignment_score": kw.get("score", 8), "risk_factors": kw.get("risk", ["local_reversible"]),
                                     "change_class": "A", "citations": ["docs/EXECUTION-PROTOCOL.md"]}
        envelope = lambda blocks: {"schema": decisions.ENVELOPE_SCHEMA, "question": "q", "context": "c", "recommendation": "a",
                                   "blocks_all_work": blocks, "options": [option("a", risk=["external_or_outward_facing"]),
                                                                          option("b", score=5), option("c", score=4)]}
        decisions.decide(self.root, envelope(False))
        output = json.loads(self.stop())
        self.assertIn("parked for the operator", output["reason"])
        decisions.decide(self.root, envelope(True))
        self.assertEqual(self.stop(), "")

    def test_no_declared_task_allows_stop(self):
        self.tracker.write_text("# Tracker\n\nNothing declared.\n", encoding="utf-8")
        self.assertEqual(self.stop(), "")

    def test_repeated_blocks_without_progress_are_a_recorded_stall(self):
        self.say(assistant="Done.")
        self.assertNotEqual(self.stop(active=False), "")
        self.assertNotEqual(self.stop(active=True), "")   # first repeat, no progress
        self.assertEqual(self.stop(active=True), "")      # second repeat without progress: stall, stop allowed
        log = [json.loads(line) for line in (self.root / continuation.LOG_RELATIVE).read_text(encoding="utf-8").splitlines()]
        self.assertTrue(log[-1].get("stalled"))

    def test_progress_resets_the_stall_counter(self):
        self.say(assistant="Done.")
        self.stop(active=False)
        self.stop(active=True)
        (self.root / "new-work.txt").write_text("progress\n", encoding="utf-8")
        self.assertNotEqual(self.stop(active=True), "")

    def test_detect_mode_records_but_does_not_block(self):
        path = self.root / decisions.POLICY_RELATIVE
        policy = json.loads(path.read_text(encoding="utf-8"))
        policy["continuation"] = {"mode": "detect"}
        path.write_text(json.dumps(policy), encoding="utf-8")
        self.say(assistant="Done.")
        self.assertEqual(self.stop(), "")
        entry = json.loads((self.root / continuation.LOG_RELATIVE).read_text(encoding="utf-8").splitlines()[-1])
        self.assertFalse(entry["allowed"])
        self.assertFalse(entry["enforced"])

    def test_internal_failure_never_traps_the_agent(self):
        with mock.patch("tools.cosmos_session_start.current_task_facts", side_effect=RuntimeError("world exploded")):
            self.assertEqual(self.stop(), "")

    def test_tool_results_and_system_text_are_not_operator_prompts(self):
        with open(self.transcript, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "content": "stop"}]}}) + "\n")
            handle.write(json.dumps({"type": "user", "message": {"content": "<system-reminder>stop</system-reminder>"}}) + "\n")
        self.say(assistant="Done.")
        self.assertNotEqual(self.stop(), "")

    def test_product_path_stop_hook_prints_block_decision(self):
        self.say(assistant="Task complete.")
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
        env["PYTHONIOENCODING"] = "utf-8"
        payload = json.dumps({"session_id": "s-p", "stop_hook_active": False, "transcript_path": str(self.transcript)})
        completed = subprocess.run([sys.executable, str(SCRIPT), "hook", "Stop", "--root", str(self.root)], input=payload,
                                   capture_output=True, text=True, encoding="utf-8", timeout=120, env=env, cwd=tempfile.gettempdir())
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
        self.assertEqual(json.loads(completed.stdout)["decision"], "block")
        self.assertEqual(lifecycle.read_events(self.root)[-1]["event"], "turn_end")


    def test_generated_backlog_task_advances_and_stops_when_complete(self) -> None:
        import os
        import shutil
        from unittest import mock
        from tools import cosmos_continuation as cont
        from tools import cosmos_next as nxt
        from tools import cosmos_proc as subprocess

        claims = Path(tempfile.mkdtemp(prefix="cosmos-cont-claims-"))
        root = Path(tempfile.mkdtemp(prefix="cosmos-cont-backlog-"))
        self.addCleanup(shutil.rmtree, claims, True)
        self.addCleanup(shutil.rmtree, root, True)
        (root / "docs" / "plans").mkdir(parents=True)
        (root / "docs" / "plans" / "2026-09-16-ASSURANCE-KERNEL-TRACKER.md").write_text(
            "# Tracker\n\n<!-- cosmos:current-task: FOUR-WAVE PLAN ACTIVE -->\n", encoding="utf-8"
        )
        backlog_path = root / "docs" / "backlog.json"
        backlog_path.write_text(
            json.dumps({
                "schema": "cosmos.backlog/1",
                "items": [{"id": "F-013", "kind": "feature", "status": "open",
                           "title": "Cosmos dispatches the next task itself",
                           "now_possible": "Agents see next task", "proof": "python scripts/demo/next.py"}],
            }),
            encoding="utf-8",
        )
        for args in (["init", "-q", "-b", "main"], ["config", "user.name", "t"], ["config", "user.email", "t@e.invalid"],
                     ["add", "-A"], ["commit", "-q", "-m", "seed"]):
            subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True, timeout=60)

        with mock.patch.dict(os.environ, {nxt.HOME_ENV: str(claims)}):
            first = cont.evaluate(root, {"stop_hook_active": False})
            self.assertFalse(first["allow"])
            self.assertIn("F-013", first["reason"])
            self.assertIn("open or update its gate PR", first["reason"])
            self.assertNotIn("FOUR-WAVE PLAN ACTIVE", first["reason"])
            self.assertNotIn("update the tracker", first["reason"])

            fp1 = cont._progress_fingerprint(root)
            backlog_path.write_text(
                json.dumps({
                    "schema": "cosmos.backlog/1",
                    "items": [{"id": "F-013", "kind": "feature", "status": "done",
                               "title": "Cosmos dispatches the next task itself",
                               "now_possible": "Agents see next task", "proof": "python scripts/demo/next.py"}],
                }),
                encoding="utf-8",
            )
            fp2 = cont._progress_fingerprint(root)
            self.assertNotEqual(fp1["backlog_digest"], fp2["backlog_digest"])
            done = cont.evaluate(root, {"stop_hook_active": False})
            self.assertTrue(done["allow"])


if __name__ == "__main__":
    unittest.main()
