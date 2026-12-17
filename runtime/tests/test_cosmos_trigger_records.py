"""Auto-trigger firing records (LC1.33 G3, source LC1.32 recensus group G3).

The recensus found 14 commissioned-automatic capabilities with NO artifact-grade
trigger proof. LC1.20's bound fix for the five hook-owned rows: the hook path
itself appends one machine-matched record per real firing to
``.cosmos/triggers/<capability>.jsonl`` — capability id, trigger kind, HEAD at
fire time, UTC timestamp, result.

These tests pin the record schema, the commissioned capability ids (so a rename
cannot orphan the evidence), and the end-to-end firing through each real hook
entry point: SessionStart, SubagentStart, UserPromptSubmit, and the lifecycle
Stop/SessionEnd dispatch (which also fires the autonomous-continuation
evaluation on Stop).
"""
from __future__ import annotations

import json
import re
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from tools import cosmos_continuation as continuation
from tools import cosmos_session_lifecycle as lifecycle
from tools import cosmos_session_start as S

# The five G3 rows this lane owns; ids are the commissioned register ids from
# the LC1.32 recensus AUTO_CAPABILITIES_WITHOUT_TRIGGER_PROOF list.
COMMISSIONED_AUTO_IDS = {
    "sessionstart-binding",
    "subagent-world-binding",
    "per-turn-continuity-binding",
    "session-lifecycle-detection",
    "autonomous-continuation",
}

HEX40 = re.compile(r"^[0-9a-f]{40}$")


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=60).stdout.strip()


def _parse_z(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ")


class TriggerRecordTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-trigger-records-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "proj"
        self.root.mkdir(parents=True)
        _git(self.root, "init", "-q")
        _git(self.root, "config", "user.email", "t@t")
        _git(self.root, "config", "user.name", "t")
        (self.root / ".gitignore").write_text(".cosmos/\n", encoding="utf-8")
        (self.root / "seed.txt").write_text("seed\n", encoding="utf-8")
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-q", "-m", "init")

    # ------------------------------------------------------------------ helpers

    def records(self, capability: str) -> list[dict]:
        path = S.trigger_record_path(self.root, capability)
        if not path.is_file():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def assert_machine_matched(self, entry: dict) -> None:
        for field in S.TRIGGER_RECORD_FIELDS:
            self.assertIn(field, entry, f"record is missing required field {field!r}")
        self.assertEqual(entry["schema"], "cosmos.trigger-record/1")
        self.assertEqual(entry["head_sha"], _git(self.root, "rev-parse", "HEAD").lower())
        self.assertRegex(entry["head_sha"], HEX40)
        self.assertIsNotNone(_parse_z(entry["ts"]))
        self.assertTrue(entry["result"])
        self.assertTrue(entry["source"])

    # -------------------------------------------------------------------- schema

    def test_capability_ids_are_the_commissioned_auto_register_ids(self):
        self.assertEqual({
            S.TRIGGER_CAP_SESSION_START,
            S.TRIGGER_CAP_SUBAGENT_BIND,
            S.TRIGGER_CAP_CONTINUITY,
            S.TRIGGER_CAP_LIFECYCLE,
            S.TRIGGER_CAP_CONTINUATION,
        }, COMMISSIONED_AUTO_IDS)

    def test_record_trigger_writes_one_machine_matched_line(self):
        entry = S.record_trigger(self.root, "sessionstart-binding", "hook:SessionStart",
                                 "binding-projected", source="unit-test")
        self.assertIsNotNone(entry)
        lines = self.records("sessionstart-binding")
        self.assertEqual(len(lines), 1)
        self.assert_machine_matched(lines[0])
        self.assertEqual(lines[0]["capability"], "sessionstart-binding")
        self.assertEqual(lines[0]["trigger"], "hook:SessionStart")
        self.assertEqual(lines[0]["result"], "binding-projected")

    def test_records_append_and_never_dirty_the_tree(self):
        S.record_trigger(self.root, "sessionstart-binding", "hook:SessionStart",
                         "binding-projected", source="unit-test")
        S.record_trigger(self.root, "sessionstart-binding", "hook:SessionStart",
                         "binding-projected", source="unit-test")
        self.assertEqual(len(self.records("sessionstart-binding")), 2)
        # .cosmos/ is gitignored: a firing record must not create work progress.
        check = subprocess.run(["git", "-C", str(self.root), "check-ignore", "-q",
                                ".cosmos/triggers/sessionstart-binding.jsonl"], capture_output=True)
        self.assertEqual(check.returncode, 0, "trigger records must be ignored by git")
        self.assertEqual(_git(self.root, "status", "--porcelain"), "")

    def test_record_trigger_never_raises(self):
        # Root that is a file: mkdir/open must fail inside the writer, not out.
        blocker = self.root / "not-a-directory"
        blocker.write_text("x\n", encoding="utf-8")
        self.assertIsNone(S.record_trigger(blocker, "sessionstart-binding", "hook:SessionStart",
                                           "binding-projected", source="unit-test"))

    # ------------------------------------------------------- real hook entry points

    def test_session_start_hook_fires_record(self):
        S.handle_hook(self.root, json.dumps({"session_id": "s-1", "source": "startup"}), refresh=False)
        lines = self.records(S.TRIGGER_CAP_SESSION_START)
        self.assertEqual(len(lines), 1)
        self.assert_machine_matched(lines[0])
        self.assertEqual(lines[0]["trigger"], "hook:SessionStart")
        self.assertEqual(lines[0]["result"], "binding-projected")
        self.assertEqual(lines[0]["event"], "SessionStart")
        self.assertEqual(lines[0]["session_id"], "s-1")

    def test_subagent_start_hook_fires_record(self):
        S.handle_subagent_hook(self.root, json.dumps({"session_id": "s-2", "agent_type": "cosmos",
                                                      "agent_id": "a-1", "hook_event_name": "SubagentStart"}))
        lines = self.records(S.TRIGGER_CAP_SUBAGENT_BIND)
        self.assertEqual(len(lines), 1)
        self.assert_machine_matched(lines[0])
        self.assertEqual(lines[0]["trigger"], "hook:SubagentStart")
        self.assertIn(lines[0]["result"], {"binding-projected", "binding-unavailable"})
        self.assertEqual(lines[0]["detail"]["agent_type"], "cosmos")

    def test_user_prompt_submit_hook_fires_record(self):
        S.handle_continuity_hook(self.root, json.dumps({"session_id": "s-3",
                                                        "hook_event_name": "UserPromptSubmit"}))
        lines = self.records(S.TRIGGER_CAP_CONTINUITY)
        self.assertEqual(len(lines), 1)
        self.assert_machine_matched(lines[0])
        self.assertEqual(lines[0]["trigger"], "hook:UserPromptSubmit")
        self.assertIn(lines[0]["result"], {"anchor-projected", "anchor-unavailable"})
        self.assertEqual(lines[0]["event"], "UserPromptSubmit")

    def test_stop_fires_lifecycle_and_continuation_records(self):
        lifecycle.handle_hook(self.root, "Stop",
                              json.dumps({"session_id": "s-4", "stop_hook_active": False}))
        lifecycle_lines = self.records(S.TRIGGER_CAP_LIFECYCLE)
        self.assertEqual(len(lifecycle_lines), 1)
        self.assert_machine_matched(lifecycle_lines[0])
        self.assertEqual(lifecycle_lines[0]["trigger"], "hook:Stop")
        self.assertEqual(lifecycle_lines[0]["result"], "heartbeat-recorded")
        self.assertEqual(lifecycle_lines[0]["event"], "Stop")

        continuation_lines = self.records(S.TRIGGER_CAP_CONTINUATION)
        self.assertEqual(len(continuation_lines), 1)
        self.assert_machine_matched(continuation_lines[0])
        self.assertEqual(continuation_lines[0]["trigger"], "hook:Stop")
        self.assertIn(continuation_lines[0]["result"], {"stop-blocked", "stop-allowed"})
        self.assertIn(continuation_lines[0]["detail"]["mode"], {"block", "detect"})
        self.assertTrue(continuation_lines[0]["detail"]["reason"])

    def test_session_end_fires_record(self):
        lifecycle.handle_hook(self.root, "SessionEnd",
                              json.dumps({"session_id": "s-5", "reason": "prompt_input_exit"}))
        lines = self.records(S.TRIGGER_CAP_LIFECYCLE)
        self.assertEqual(len(lines), 1)
        self.assert_machine_matched(lines[0])
        self.assertEqual(lines[0]["trigger"], "hook:SessionEnd")
        self.assertEqual(lines[0]["result"], "session-end-recorded")
        # clean tree: no checkpoint ref is created for a clean SessionEnd
        self.assertNotIn("checkpoint_ref", lines[0].get("detail", {}))

    def test_continuation_evaluation_alone_writes_its_record(self):
        # The autonomous-continuation record belongs to the evaluation path
        # itself, so any Stop dispatch proves the controller fired.
        out = continuation.stop_hook_output(self.root, {"session_id": "s-6", "stop_hook_active": False})
        if out:  # block mode: the decision is a JSON block; detect mode returns ""
            self.assertEqual(json.loads(out).get("decision"), "block")
        lines = self.records(S.TRIGGER_CAP_CONTINUATION)
        self.assertEqual(len(lines), 1)
        self.assert_machine_matched(lines[0])
        self.assertEqual(lines[0]["source"], "tools/cosmos_continuation.py stop_hook_output")


if __name__ == "__main__":
    unittest.main()
