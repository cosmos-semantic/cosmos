"""Regression guards for session lifecycle detection (W0.5.08, decisions D9/D23).

Audit RC-6: nothing gated the end of a session, so work was left uncommitted,
unpushed and claimed done without evidence, and nobody noticed. Detect mode:
every end state is recorded and surfaced at the next SessionStart.
"""
from __future__ import annotations

import json
import os
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tools import cosmos_session_lifecycle as lifecycle
from tools import cosmos_session_start as session_start

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "tools" / "cosmos_session_lifecycle.py"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
                          check=True, capture_output=True, text=True, timeout=60).stdout.strip()


def _ts(minutes_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-lifecycle-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        _git(self.root, "init", "-q")
        self.write("cosmos.environment.json", json.dumps({"environment_id": "cosmos:environment:developer:sample"}))
        self.write("docs/TRACKER.md", "- [ ] W2.01 Build kernel\n- [x] W1a.07 Evidence\n")
        self.write("governance/obligations/sources.json", json.dumps({"schema": "cosmos.obligation-sources/1", "sources": [
            {"namespace": "PROGRAM", "path": "docs/TRACKER.md", "extractors": ["checkbox"]}]}))
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-q", "-m", "init")
        from tools import cosmos_obligations as obl
        obl.sync(self.root)
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-q", "-m", "seed")

    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def events(self):
        return lifecycle.read_events(self.root)

    def append(self, **event):
        session_start.record_event(self.root, {"schema": session_start.EVENT_SCHEMA, **event})

    def start(self, session_id: str):
        return json.loads(session_start.handle_hook(self.root, json.dumps({"session_id": session_id, "source": "startup"}), refresh=False))

    def test_stop_records_turn_heartbeat_without_output(self):
        self.write("wip.txt", "unfinished\n")
        lifecycle.handle_hook(self.root, "Stop", json.dumps({"session_id": "s-1", "stop_hook_active": False}))
        event = self.events()[-1]
        self.assertEqual(event["event"], "turn_end")
        self.assertEqual(event["uncommitted"], 1)
        self.assertEqual(event["head"], _git(self.root, "rev-parse", "HEAD"))

    def test_session_end_checkpoints_uncommitted_work_without_touching_index_or_branch(self):
        self.start("s-2")
        self.write("wip.txt", "unfinished work\n")
        branch_before = _git(self.root, "rev-parse", "HEAD")
        lifecycle.handle_hook(self.root, "SessionEnd", json.dumps({"session_id": "s-2", "reason": "prompt_input_exit"}))
        event = self.events()[-1]
        self.assertEqual(event["event"], "session_end")
        ref = event["checkpoint"]["ref"]
        self.assertEqual(ref, "refs/cosmos/checkpoints/s-2")
        self.assertEqual(_git(self.root, "show", f"{ref}:wip.txt"), "unfinished work")
        self.assertEqual(_git(self.root, "rev-parse", "HEAD"), branch_before)
        self.assertIn("?? wip.txt", _git(self.root, "status", "--porcelain"))
        self.assertEqual(_git(self.root, "diff", "--cached", "--name-only"), "")

    def test_session_end_reports_newly_claimed_uncertified_obligations(self):
        self.start("s-3")
        self.write("docs/TRACKER.md", "- [x] W2.01 Build kernel\n- [x] W1a.07 Evidence\n")
        lifecycle.handle_hook(self.root, "SessionEnd", json.dumps({"session_id": "s-3", "reason": "other"}))
        self.assertEqual(self.events()[-1]["newly_claimed_uncertified"], ["OBL-PROGRAM-W2.01"])

    def test_clean_end_without_baseline_says_unknown_not_empty(self):
        lifecycle.handle_hook(self.root, "SessionEnd", json.dumps({"session_id": "no-baseline"}))
        self.assertIsNone(self.events()[-1]["newly_claimed_uncertified"])

    def test_unclean_session_is_reported_once_at_next_session_start(self):
        self.append(event="session_start", session_id="dead", at=_ts(120), model="claude-opus-5")
        self.append(event="turn_end", session_id="dead", at=_ts(90), head="a" * 40, uncommitted=7, unpushed=2)
        context = self.start("next")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("ended UNCLEANLY", context)
        self.assertIn("dead — last turn_end 1 h ago; 7 uncommitted path(s), 2 unpushed commit(s)", context)
        again = self.start("after")["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn("dead", again)

    def test_recent_session_is_active_not_unclean_and_current_session_is_excluded(self):
        self.append(event="session_start", session_id="parallel", at=_ts(5))
        self.append(event="turn_end", session_id="me", at=_ts(1), uncommitted=0)
        report = lifecycle.analyse(self.root, current_session_id="me")
        self.assertEqual([a["session_id"] for a in report["active"]], ["parallel"])
        self.assertEqual(report["unclean"], [])

    def test_clean_end_with_dirty_state_is_surfaced(self):
        self.append(event="session_start", session_id="left-mess", at=_ts(200))
        self.append(event="session_end", session_id="left-mess", at=_ts(180), reason="logout", uncommitted=3,
                    head="b" * 40, checkpoint={"ref": "refs/cosmos/checkpoints/left-mess"},
                    newly_claimed_uncertified=["OBL-PROGRAM-W2.01"])
        self.append(event="session_start", session_id="tidy", at=_ts(100))
        self.append(event="session_end", session_id="tidy", at=_ts(90), uncommitted=0, newly_claimed_uncertified=[])
        lines = lifecycle.render(lifecycle.analyse(self.root))
        text = "\n".join(lines)
        self.assertIn("left-mess ended (logout) leaving 3 uncommitted path(s)", text)
        self.assertIn("work preserved at refs/cosmos/checkpoints/left-mess", text)
        self.assertIn("OBL-PROGRAM-W2.01", text)
        self.assertNotIn("tidy", text)

    def test_resumed_session_ending_cleanly_is_clean(self):
        self.append(event="session_start", session_id="r", at=_ts(300))
        self.append(event="session_end", session_id="r", at=_ts(280), uncommitted=0)
        self.append(event="session_start", session_id="r", at=_ts(200), source="resume")
        self.append(event="session_end", session_id="r", at=_ts(150), uncommitted=0)
        report = lifecycle.analyse(self.root)
        self.assertEqual((report["unclean"], report["dirty_ends"], report["active"]), ([], [], []))

    def test_old_and_torn_events_are_ignored(self):
        self.append(event="session_start", session_id="ancient", at=_ts(60 * 24 * 30))
        with open(self.root / session_start.EVENTS_RELATIVE, "a", encoding="utf-8") as handle:
            handle.write('{"event": "turn_end", "session_id": "tor')
        report = lifecycle.analyse(self.root)
        self.assertEqual(report["unclean"], [])

    def test_hook_failure_is_recorded_not_raised(self):
        with unittest.mock.patch.object(lifecycle, "_tree_event", side_effect=RuntimeError("git gone")):
            lifecycle.handle_hook(self.root, "Stop", json.dumps({"session_id": "s-err"}))
        self.assertIn("RuntimeError: git gone", self.events()[-1]["error"])

    def test_session_ids_cannot_escape_state_or_ref_namespace(self):
        lifecycle.save_baseline(self.root, "../../escape")
        self.assertTrue((self.root / lifecycle.STATE_RELATIVE / "______escape.json").is_file())
        self.write("wip.txt", "x\n")
        result = lifecycle.checkpoint(self.root, "../../refs/heads/main")
        self.assertTrue(result["ref"].startswith("refs/cosmos/checkpoints/"))
        self.assertNotIn("/", result["ref"][len("refs/cosmos/checkpoints/"):])

    def test_install_adds_stop_and_session_end_preserving_other_hooks(self):
        session_start.install(self.root)
        lifecycle.install(self.root)
        lifecycle.install(self.root)
        hooks = json.loads((self.root / ".claude/settings.local.json").read_text(encoding="utf-8"))["hooks"]
        # session_start.install now also wires UserPromptSubmit (per-turn continuity, §20).
        self.assertEqual(sorted(hooks), ["SessionEnd", "SessionStart", "Stop", "UserPromptSubmit"])
        self.assertEqual(len(hooks["Stop"]), 1)
        self.assertTrue(lifecycle.uninstall(self.root))
        hooks = json.loads((self.root / ".claude/settings.local.json").read_text(encoding="utf-8"))["hooks"]
        self.assertEqual(sorted(hooks), ["SessionStart", "UserPromptSubmit"])

    def test_product_path_stop_hook(self):
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
        completed = subprocess.run([sys.executable, str(SCRIPT), "hook", "Stop", "--root", str(self.root)],
                                   input=json.dumps({"session_id": "s-p"}), cwd=tempfile.gettempdir(), env=env,
                                   capture_output=True, text=True, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
        self.assertEqual(completed.stdout, "")
        self.assertEqual(self.events()[-1]["session_id"], "s-p")


import unittest.mock  # noqa: E402

if __name__ == "__main__":
    unittest.main()
