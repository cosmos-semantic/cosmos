"""Automatic context push: the bundle text, the time budget, the daemon's answers for both tools, watchdog messages
delivered through the push, and the OpenCode plugin's installation by `cosmos setup`."""
from __future__ import annotations

import json
import os
from tools import cosmos_proc as subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_memory, cosmos_push, cosmos_setup, cosmos_watchdog as wd


def _format(statements, cap=1500):
    return cosmos_push.format_items([{"kind": "decision", "statement": s, "source": "docs/x.md"} for s in statements], cap)


class BundleTextTests(unittest.TestCase):
    def test_no_match_injects_nothing(self):
        self.assertIsNone(cosmos_push.format_items([], 1500))
        self.assertIsNone(_format(["   "]))

    def test_the_bundle_stops_before_the_cap(self):
        text = _format(["a" * 300 for _ in range(20)], cap=1000)
        self.assertLessEqual(len(text), 1000)
        self.assertTrue(text.startswith(cosmos_push.HEADER))
        self.assertGreater(text.count("\n- "), 0)

    def test_each_item_names_its_kind_and_source(self):
        text = _format(["Payment webhooks are verified with a secret."])
        self.assertIn("- [decision] Payment webhooks are verified with a secret. (docs/x.md)", text)


class PushThroughTheDaemonTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-push-test-")
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.project = base / "project"
        self.project.mkdir()
        subprocess.run(["git", "-C", str(self.project), "init", "-q"], check=True, capture_output=True, timeout=120)
        (self.project / "src").mkdir()
        (self.project / "src" / "webhook.py").write_text("def webhook():\n    pass\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.project), "add", "."], check=True, capture_output=True, timeout=120)
        subprocess.run(["git", "-C", str(self.project), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "commit", "-q", "-m", "seed"], check=True, capture_output=True, timeout=120)
        subprocess.run([sys.executable, "-m", "tools.cosmos", "init", str(self.project)], check=True,
                       capture_output=True, timeout=300)
        cosmos_memory.remember(self.project, "Payment webhooks must be verified with the HMAC secret ZETA-42.",
                               kind="decision", about=["src/webhook.py"])
        (base / "long.json").write_text(json.dumps({"interval_s": 3600}), encoding="utf-8")
        # X-010: this test's daemons (if any) use a free port of their own, never the product's default port
        import socket
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            free_port = probe.getsockname()[1]
        env = mock.patch.dict(os.environ, {wd.HOME_ENV: str(base / "home"), wd.POLICY_ENV: str(base / "long.json"),
                                           "COSMOS_WATCHDOG_PORT": str(free_port)})
        env.start()
        self.addCleanup(env.stop)
        for patch in (mock.patch.object(wd, "leftover_children", return_value={"available": False, "reason": "t"}),
                      mock.patch.object(wd, "_windows_notify", return_value="test")):
            patch.start()
            self.addCleanup(patch.stop)

    def _prompt(self, text, session="push-1", harness=None):
        payload = {"hook_event_name": "UserPromptSubmit", "session_id": session, "cwd": str(self.project),
                   "prompt": text}
        if harness:
            payload["harness"] = harness
        return cosmos_push.injection(payload, harness or "claude", wd.git_top(self.project, wd.load_policy()))

    def test_a_matching_prompt_gets_the_decision_for_claude_as_additional_context(self):
        text = self._prompt("I'm about to add a payment webhook endpoint. What does this project require?")
        self.assertIsNotNone(text)
        self.assertIn("ZETA-42", text)

    def test_the_same_context_for_opencode(self):
        text = self._prompt("I'm about to add a payment webhook endpoint.", session="push-oc", harness="opencode")
        self.assertIn("ZETA-42", text or "")

    def test_an_irrelevant_prompt_injects_nothing(self):
        self.assertIsNone(self._prompt("What is the weather in Paris today?", session="push-2"))

    def test_the_budget_is_honoured_and_the_binding_is_kept_for_the_next_prompt(self):
        question = "Describe how the payment webhook is verified for this project."
        with mock.patch.dict(os.environ, {}):
            policy_path = Path(os.environ[wd.POLICY_ENV]).parent / "budget.json"
            policy_path.write_text(json.dumps({"interval_s": 3600, "push_budget_s": 0}), encoding="utf-8")
            with mock.patch.dict(os.environ, {wd.POLICY_ENV: str(policy_path)}):
                self.assertIsNone(self._prompt(question, session="push-3"))  # not finished in 0 s: nothing injected
        root = wd.git_top(self.project, wd.load_policy())
        text, how = cosmos_push.bundle(root, question, budget_s=60, cap=1500)  # the binding finishes
        self.assertEqual(how, "cached")
        text = self._prompt(question, session="push-3")
        self.assertIn("ZETA-42", text or "")

    def test_a_pending_watchdog_message_is_delivered_once_with_the_next_prompt(self):
        session = "observed-1"
        self._prompt("payment webhook", session=session)  # starts the session's state
        path = wd._session_path(session)
        state = wd._load_state(path)
        wd._set_pending_flag(True)  # what the observer does when it leaves a message
        state["message_pending"] = "[cosmos watchdog] STUCK: test message"
        wd._save_state(path, state)
        first = self._prompt("payment webhook", session="push-4")
        self.assertIn("[cosmos watchdog] STUCK: test message", first or "")
        second = self._prompt("payment webhook", session="push-5")
        self.assertNotIn("[cosmos watchdog] STUCK: test message", second or "")

    def test_the_opencode_pending_poll_returns_and_clears_the_message(self):
        session = "observed-2"
        self._prompt("payment webhook", session=session)
        path = wd._session_path(session)
        state = wd._load_state(path)
        wd._set_pending_flag(True)  # what the observer does when it leaves a message
        state["message_pending"] = "[cosmos watchdog] WARNING: poll test"
        wd._save_state(path, state)
        self.assertEqual(wd.take_pending(self.project), ["[cosmos watchdog] WARNING: poll test"])
        self.assertEqual(wd.take_pending(self.project), [])

    def test_every_injection_is_recorded_with_its_time(self):
        self._prompt("payment webhook", session="push-6")
        rows = [json.loads(line) for line in (wd.watchdog_home() / "push.log").read_text(encoding="utf-8").splitlines()]
        self.assertTrue(rows)
        self.assertIn("ms", rows[-1])
        self.assertIn(rows[-1]["bundle"], ("bound", "cached", "over_budget", "no_project", "no_task"))


class OpenCodePluginInstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-push-setup-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "home"
        self.home.mkdir()
        self.python = "C:\\Python\\python.exe"
        self.plugin = self.home / ".config" / "opencode" / "plugins" / "cosmos-push.js"

    def test_setup_writes_the_global_plugin_with_python_and_port_filled_in(self):
        report = cosmos_setup.apply(self.home, self.python)
        self.assertEqual(report["watchdog_opencode"]["status"], "written")
        body = self.plugin.read_text(encoding="utf-8")
        self.assertIn(cosmos_setup.OPENCODE_PLUGIN_MARK, body)
        self.assertNotIn("__PYTHON__", body)
        self.assertNotIn("__PORT__", body)
        self.assertIn(json.dumps(self.python), body)
        self.assertIn(str(wd.default_port()), body)

    def test_setup_is_idempotent_and_remove_deletes_only_its_own_file(self):
        cosmos_setup.apply(self.home, self.python)
        self.assertEqual(cosmos_setup.apply(self.home, self.python)["watchdog_opencode"]["status"], "unchanged")
        self.assertEqual(cosmos_setup.apply(self.home, self.python, remove=True)["watchdog_opencode"]["status"],
                         "removed")
        self.assertFalse(self.plugin.exists())

    def test_a_foreign_file_with_the_same_name_is_refused_not_overwritten(self):
        self.plugin.parent.mkdir(parents=True)
        self.plugin.write_text("// someone else's plugin\n", encoding="utf-8")
        report = cosmos_setup.apply(self.home, self.python)
        self.assertEqual(report["watchdog_opencode"]["status"], "refused")
        self.assertEqual(self.plugin.read_text(encoding="utf-8"), "// someone else's plugin\n")

    def test_the_plugin_has_no_npm_imports_and_talks_to_the_daemon_only(self):
        body = cosmos_setup.OPENCODE_PLUGIN_SOURCE.read_text(encoding="utf-8")
        for line in body.splitlines():
            if line.startswith("import "):
                self.assertNotIn(' from "@', line)
        self.assertIn("/cosmos-watchdog/event", body)
        self.assertIn("__MODE__", body)
        self.assertIn('ctx.session.hook("context"', body)


if __name__ == "__main__":
    unittest.main()
