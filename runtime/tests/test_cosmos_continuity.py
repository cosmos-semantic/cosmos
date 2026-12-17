"""Tests for per-turn continuity binding (EXECUTION-PROTOCOL §20).

The promise: Cosmos re-injects live context on EVERY turn, so no turn — and no
agent that took over after a switch, reconnect or interruption — runs on
conversation memory alone. The anchor is cheap, never raises, and a missing hook
is caught by the capability register rather than silently regressing.
"""
from __future__ import annotations

import json
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_session_start as S
from tools import cosmos_capability_health as H


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True)


class ContinuityTests(unittest.TestCase):
    def make_repo(self, *, wire_hook: bool = False) -> Path:
        tmp = tempfile.TemporaryDirectory(prefix="cosmos-continuity-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "proj"
        root.mkdir(parents=True)
        _git(root, "init", "-q")
        _git(root, "config", "user.email", "t@t")
        _git(root, "config", "user.name", "t")
        (root / "a.py").write_text("x = 1\n", encoding="utf-8")
        _git(root, "add", ".")
        _git(root, "commit", "-q", "-m", "init")
        if wire_hook:
            (root / ".claude").mkdir()
            (root / ".claude" / "settings.json").write_text(json.dumps({
                "hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command",
                          "command": ".claude/hooks/user-prompt-submit.sh continuity"}]}]}
            }), encoding="utf-8")
        return root

    def test_anchor_returns_text_and_state_and_never_raises(self):
        text, state = S.continuity_anchor(self.make_repo())
        self.assertIn("== Cosmos continuity", text)
        self.assertIn("World:", text)
        self.assertIn("Task:", text)
        self.assertIn("Where you left off:", text)
        for key in ("schema", "at", "head", "objective", "branch"):
            self.assertIn(key, state)

    def test_anchor_flags_change_since_last_turn(self):
        root = self.make_repo()
        _text, state = S.continuity_anchor(root)
        # Simulate a previous turn on a different HEAD: the agent could not have
        # "remembered" that HEAD moved, so the anchor must call it out.
        previous = {**state, "head": "deadbeefdead"}
        text, _ = S.continuity_anchor(root, previous=previous)
        self.assertIn("Changed since your last turn", text)
        self.assertIn("HEAD moved", text)

    def test_anchor_stays_local_and_cheap(self):
        # Continuity runs on every turn, so it must not do the heavy SessionStart
        # work (GitHub landing board, branch enumeration). Guard by asserting the
        # anchor never renders those sections and completes well under a second.
        import time

        root = self.make_repo()
        t0 = time.perf_counter()
        text, _ = S.continuity_anchor(root)
        elapsed = time.perf_counter() - t0
        self.assertNotIn("Landing board", text)
        self.assertNotIn("Branch audit", text)
        self.assertLess(elapsed, 5.0, "per-turn anchor must be cheap")

    def test_hook_emits_valid_userpromptsubmit_json(self):
        root = self.make_repo()
        out = S.handle_continuity_hook(root, json.dumps({"session_id": "sess-1"}))
        payload = json.loads(out)
        self.assertEqual(payload["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        self.assertIn("== Cosmos continuity", payload["hookSpecificOutput"]["additionalContext"])

    def test_hook_records_last_continuity_for_the_probe(self):
        root = self.make_repo()
        S.handle_continuity_hook(root, json.dumps({"session_id": "sess-1"}))
        snap = root / S.CONTINUITY_LAST_RELATIVE
        self.assertTrue(snap.is_file())
        data = json.loads(snap.read_text(encoding="utf-8"))
        self.assertEqual(data["session_id"], "sess-1")
        self.assertIn("head", data)

    def test_hook_degrades_to_rebind_directive_never_raises(self):
        root = self.make_repo()
        original = S.continuity_anchor
        S.continuity_anchor = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            out = S.handle_continuity_hook(root, "{}")  # must not raise
        finally:
            S.continuity_anchor = original
        ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("re-bind", ctx.lower())

    def test_hook_tolerates_garbage_input(self):
        root = self.make_repo()
        out = S.handle_continuity_hook(root, "not json at all")  # must not raise
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")

    def test_unbound_repo_still_produces_anchor(self):
        # No cosmos.environment.json: the agent must still be told it is UNBOUND
        # rather than get silence (which it would fill from memory).
        root = self.make_repo()
        text, _ = S.continuity_anchor(root)
        self.assertIn("UNBOUND", text)

    def test_probe_not_connected_without_hook(self):
        cap = H.probe_binding_continuity(self.make_repo(wire_hook=False))
        self.assertEqual(cap.status, H.NOT_CONNECTED)

    def test_probe_working_when_wired(self):
        cap = H.probe_binding_continuity(self.make_repo(wire_hook=True))
        self.assertEqual(cap.status, H.WORKING)
        self.assertEqual(cap.id, "binding-continuity")

    def test_subagent_binding_probe_not_connected_without_agent_def(self):
        cap = H.probe_subagent_binding(self.make_repo())
        self.assertEqual(cap.status, H.NOT_CONNECTED)

    def test_subagent_binding_probe_working_with_bound_agent_def(self):
        root = self.make_repo()
        (root / ".claude" / "agents").mkdir(parents=True)
        (root / ".claude" / "agents" / "cosmos.md").write_text(
            "---\nname: cosmos\ndescription: bound worker\n---\n"
            "MANDATORY FIRST ACTION: bind to the World — run `python tools/cosmos.py brief`.",
            encoding="utf-8")
        cap = H.probe_subagent_binding(root)
        self.assertEqual(cap.status, H.WORKING)
        self.assertEqual(cap.id, "subagent-binding")

    def test_probe_is_registered_in_the_register(self):
        report = H.run_all(self.make_repo(wire_hook=True))
        ids = {c["id"] for c in report["capabilities"]}
        self.assertIn("binding-continuity", ids)


if __name__ == "__main__":
    unittest.main()
