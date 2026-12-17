"""Unattended safety: `cosmos pause`, budget caps, and the Claude Code hook that enforces them."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_proc as subprocess
from tools import cosmos_safety as safety
from tools.cosmos_home_guard import home_snapshot, home_write_guard  # X-003: beside the repo-write guard
# X-192: unittest discovers this imported class in the gate's already-registered suite.
from runtime.tests.test_cosmos_nexus_doorways import NexusDoorwayAndHooksTests

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "tools" / "cosmos_safety.py"


class SafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-safety-")
        self.home = Path(self._tmp.name)
        self._saved = os.environ.get(safety.HOME_ENV)
        os.environ[safety.HOME_ENV] = str(self.home)

    def tearDown(self) -> None:
        if self._saved is None:
            os.environ.pop(safety.HOME_ENV, None)
        else:
            os.environ[safety.HOME_ENV] = self._saved
        self._tmp.cleanup()

    def run_hook(self, payload: dict) -> tuple[int, str]:
        env = dict(os.environ, **{safety.HOME_ENV: str(self.home)})
        done = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True, text=True,
                              env=env, timeout=60)
        return done.returncode, done.stdout

    def test_nothing_set_allows_everything_and_writes_nothing(self) -> None:
        code, out = self.run_hook({"session_id": "s1", "tool_name": "Bash"})
        self.assertEqual((code, out), (0, ""))
        self.assertEqual(list(self.home.iterdir()), [])  # no cap, no counting, no files

    def test_pause_denies_the_hook_until_resume_and_names_the_reason(self) -> None:
        safety.pause("deploying by hand", by="Harvey")
        code, out = self.run_hook({"session_id": "s1", "tool_name": "Bash"})
        self.assertEqual(code, 0)
        reply = json.loads(out)["hookSpecificOutput"]
        self.assertEqual((reply["hookEventName"], reply["permissionDecision"]), ("PreToolUse", "deny"))
        self.assertIn("paused by the owner", reply["permissionDecisionReason"])
        self.assertIn("deploying by hand", reply["permissionDecisionReason"])
        self.assertIn("cosmos resume", reply["permissionDecisionReason"])
        self.assertTrue(safety.resume()["was_paused"])
        self.assertEqual(self.run_hook({"session_id": "s1", "tool_name": "Bash"}), (0, ""))

    def test_an_unreadable_pause_file_still_pauses(self) -> None:
        (self.home / "pause.json").write_text("{not json", encoding="utf-8")
        _code, out = self.run_hook({"session_id": "s1"})
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_a_broken_payload_fails_open(self) -> None:
        env = dict(os.environ, **{safety.HOME_ENV: str(self.home)})
        done = subprocess.run([sys.executable, str(HOOK)], input="not json at all", capture_output=True, text=True,
                              env=env, timeout=60)
        self.assertEqual((done.returncode, done.stdout), (0, ""))

    def test_session_cap_denies_after_the_cap_and_only_that_session(self) -> None:
        safety.set_limits(actions_per_session=3)
        for n in range(3):
            self.assertIsNone(safety.decision({"session_id": "a"}), n)
        denied = safety.decision({"session_id": "a"})
        self.assertIn("budget reached", denied)
        self.assertIn("3 per session", denied)
        self.assertIsNone(safety.decision({"session_id": "b"}))  # another session has its own count

    def test_day_cap_counts_every_session(self) -> None:
        safety.set_limits(actions_per_day=2)
        self.assertIsNone(safety.decision({"session_id": "a"}))
        self.assertIsNone(safety.decision({"session_id": "b"}))
        self.assertIn("per day", safety.decision({"session_id": "c"}))

    def test_minutes_cap_uses_the_session_start(self) -> None:
        safety.set_limits(minutes_per_session=10)
        start = time.time() - 11 * 60
        self.assertIsNone(safety.over_budget("m", now=start))  # the first action starts the clock
        self.assertIn("minutes", safety.over_budget("m", now=start + 11 * 60))

    def test_caps_are_kept_between_sets_validated_and_cleared(self) -> None:
        safety.set_limits(actions_per_session=5)
        safety.set_limits(minutes_per_session=30)
        self.assertEqual(safety.limits(), {"actions_per_session": 5, "minutes_per_session": 30, "actions_per_day": None})
        with self.assertRaises(ValueError):
            safety.set_limits(actions_per_day=0)
        safety.clear_limits()
        self.assertEqual(set(safety.limits().values()), {None})

    def test_parallel_hooks_lose_no_count_and_the_cap_holds_exactly(self) -> None:
        safety.set_limits(actions_per_session=5)
        env = dict(os.environ, **{safety.HOME_ENV: str(self.home)})
        payload = json.dumps({"session_id": "parallel", "tool_name": "Bash"})
        workers = [subprocess.Popen([sys.executable, str(HOOK)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, env=env) for _ in range(12)]
        denied = 0
        for worker in workers:
            worker.stdin.write(payload)
            worker.stdin.close()
        for worker in workers:
            out = worker.stdout.read()
            worker.wait(timeout=120)
            worker.stdout.close()
            worker.stderr.close()
            denied += 1 if out.strip() else 0
        self.assertEqual(denied, 12 - 5, "12 simultaneous actions against a cap of 5 must deny exactly 7")
        self.assertEqual(safety.status()["actions_today"], 12)

    def test_the_hook_costs_little_over_a_bare_python_start(self) -> None:
        """Measured against a bare interpreter start taken in the same moments, so machine load cancels out: the hook may add
        at most 150 ms (median of 7 interleaved pairs) to the unavoidable cost of starting Python.

        The absolute bound stands beside the relative one (owner directive 2026-10-17): the hook runs before every
        side-effecting action, so one call must stay under a second whatever a bare start costs.
        """
        env = dict(os.environ, **{safety.HOME_ENV: str(self.home)})
        payload = json.dumps({"session_id": "speed", "tool_name": "Bash"})

        def once(argv: list[str], data: str | None) -> float:
            started = time.perf_counter()
            subprocess.run(argv, input=data, capture_output=True, text=True, env=env, timeout=120)
            return time.perf_counter() - started

        once([sys.executable, str(HOOK)], payload)  # warm the file cache
        extra, absolute = [], []
        for _ in range(7):
            bare = once([sys.executable, "-c", "pass"], None)
            hook = once([sys.executable, str(HOOK)], payload)
            extra.append(hook - bare)
            absolute.append(hook)
        extra.sort()
        absolute.sort()
        self.assertLess(extra[len(extra) // 2], 0.150, f"hook overhead over a bare start, median {extra[3] * 1000:.0f} ms")
        # The absolute bound stays beside the relative one: one hook call stays under a second, median.
        self.assertLess(absolute[len(absolute) // 2], 1.0, f"hook call, median {absolute[3] * 1000:.0f} ms")

    def test_setup_installs_one_safety_hook_with_the_matcher_and_remove_takes_it_out(self) -> None:
        from tools import cosmos_setup
        settings = self.home / "settings.json"
        settings.write_text(json.dumps({"model": "x", "hooks": {"PreToolUse": [
            {"matcher": "Bash", "hooks": [{"type": "command", "command": "other"}]}]}}), encoding="utf-8")
        for _ in range(2):  # twice: never duplicated
            plan = cosmos_setup._plan_claude_hooks(settings, sys.executable, False, 47917)
            settings.write_text(plan["text"], encoding="utf-8")
        entries = json.loads(settings.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
        mine = [e for e in entries if "cosmos_safety.py" in json.dumps(e)]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["matcher"], safety.MATCHER)
        self.assertEqual(cosmos_setup.SAFETY_MATCHER, safety.MATCHER)
        plan = cosmos_setup._plan_claude_hooks(settings, sys.executable, True, 47917)
        settings.write_text(plan["text"], encoding="utf-8")
        left = json.loads(settings.read_text(encoding="utf-8"))
        self.assertNotIn("cosmos_safety.py", json.dumps(left))

    def test_the_cosmos_tools_say_paused(self) -> None:
        from tools import cosmos_mcp_server
        safety.pause("owner stop")
        for tool in ("cosmos_bind", "cosmos_remember"):
            reply = cosmos_mcp_server._dispatch_request(tool, {"task": "x", "statement": "y"})
            self.assertEqual(reply["status"], "paused")
            self.assertIn("cosmos resume", reply["text"])

    def test_the_opencode_plugin_carries_the_pause_notice(self) -> None:
        text = (ROOT / "tools" / "cosmos_opencode_push.js").read_text(encoding="utf-8")
        self.assertIn("COSMOS IS PAUSED", text)
        self.assertIn("pause.json", text)


class NexusZeroDomGuardTests(unittest.TestCase):
    REQUIRED_TOOLS = (
        "graph_query",
        "graph_invoke",
        "chrome_ax_tree",
        "chrome_ax_act",
        "desktop_launch_app",
        "desktop_ax_act",
        "mobile_ax_act",
    )

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-zero-dom-")
        self.home = Path(self._tmp.name)
        self._saved = os.environ.get(safety.HOME_ENV)
        os.environ[safety.HOME_ENV] = str(self.home)

    def tearDown(self) -> None:
        if self._saved is None:
            os.environ.pop(safety.HOME_ENV, None)
        else:
            os.environ[safety.HOME_ENV] = self._saved
        self._tmp.cleanup()

    def run_hook(self, payload: dict) -> tuple[int, str, str]:
        env = dict(os.environ, **{safety.HOME_ENV: str(self.home)})
        done = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True, text=True,
                              env=env, timeout=60)
        return done.returncode, done.stdout, done.stderr

    def assert_claude_denied_with_nexus_guidance(self, payload: dict) -> None:
        code, out, _ = self.run_hook(payload)
        self.assertEqual(code, 0, payload)
        self.assertTrue(out.strip(), f"expected denial for {payload}")
        reply = json.loads(out)["hookSpecificOutput"]
        self.assertEqual((reply["hookEventName"], reply["permissionDecision"]), ("PreToolUse", "deny"))
        reason = reply["permissionDecisionReason"]
        for tool in self.REQUIRED_TOOLS:
            self.assertIn(tool, reason, f"missing guidance for {tool} on {payload}")

    def test_blocks_dom_and_screenshot_apis_in_commands_and_scripts(self) -> None:
        blocked = [
            {"tool_name": "Bash", "tool_input": {"command": 'node -e "console.log(document.querySelector(\'#x\').innerText)"'}},
            {"tool_name": "Bash", "tool_input": {"command": 'node -e "document.querySelectorAll(\'.row\')"'}},
            {"tool_name": "PowerShell", "tool_input": {"command": 'node -e "await page.takeScreenshot()"'}},
            {"tool_name": "Bash", "tool_input": {"command": "adb shell screencap -p /sdcard/a.png"}},
            {"tool_name": "Write", "tool_input": {"file_path": "engagements/E-1/scrape.mjs", "content": "const x = document.getElementById('a');"}},
            {"tool_name": "Write", "tool_input": {"file_path": "scripts/bad.js", "content": "const h = el.outerHTML;"}},
            {"tool_name": "Edit", "tool_input": {"file_path": "engagements/E-1/run.mjs", "old_string": "a", "new_string": "await page.captureScreenshot();"}},
            {"tool_name": "write", "tool_input": {"path": "C:/tmp/scratch_dom.py", "content": "page.querySelector('#x')"}},
        ]
        for payload in blocked:
            with self.subTest(payload=payload):
                self.assert_claude_denied_with_nexus_guidance(payload)

    def test_blocks_rival_browser_mcps_raw_coordinates_and_browser_subagents(self) -> None:
        for rival in ("browse", "playwright", "puppeteer", "chrome-devtools", "browsermcp", "browser-use"):
            with self.subTest(rival=rival):
                self.assert_claude_denied_with_nexus_guidance({"tool_name": f"mcp__{rival}__navigate", "tool_input": {"url": "https://example.test"}})
                self.assert_claude_denied_with_nexus_guidance({
                    "tool_name": "call_mcp_tool",
                    "tool_input": {"ServerName": rival, "ToolName": "click", "Arguments": {"selector": "#go"}},
                })

        for raw_coord in (
            {"tool_name": "mcp__nexus__desktop_kinetic_action", "tool_input": {"type": "click", "x": 100, "y": 200}},
            {"tool_name": "mcp__nexus__desktop_kinetic_action", "tool_input": {"action": "rightClick"}},
            {"tool_name": "mcp__nexus__mobile_touch_action", "tool_input": {"type": "tap", "x": 50, "y": 60}},
            {"tool_name": "mcp__nexus__mobile_touch_action", "tool_input": {"type": "swipe", "x": 1, "y": 2, "x2": 3, "y2": 4}},
            {"tool_name": "Task", "tool_input": {"subagent_type": "browser", "prompt": "open site"}},
        ):
            with self.subTest(raw_coord=raw_coord):
                self.assert_claude_denied_with_nexus_guidance(raw_coord)

    def test_antigravity_protocol_payloads_return_json_decision_and_exit_zero(self) -> None:
        denied_payloads = [
            {"toolCall": {"name": "run_command", "args": {"CommandLine": 'node -e "document.querySelector(\'#x\').innerText"'}}},
            {"toolCall": {"name": "write_file", "args": {"Path": "engagements/E-1/a.mjs", "Content": "await takeScreenshot()"}}},
            {"toolCall": {"name": "edit_file", "args": {"Path": "engagements/E-1/a.mjs", "Edits": [{"Target": "a", "Replacement": "node.outerHTML"}]}}},
            {"toolCall": {"name": "invoke_subagent", "args": {"TypeName": "browser", "Task": "browse page"}}},
            {"toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "browse", "ToolName": "snapshot", "Arguments": {}}}},
            {"toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "nexus", "ToolName": "desktop_kinetic_action", "Arguments": {"type": "click", "x": 10, "y": 20}}}},
        ]
        for payload in denied_payloads:
            with self.subTest(payload=payload):
                code, out, err = self.run_hook(payload)
                self.assertEqual((code, err), (0, ""))
                reply = json.loads(out)
                self.assertEqual(reply.get("decision"), "deny", reply)
                for tool in self.REQUIRED_TOOLS:
                    self.assertIn(tool, reply.get("reason", ""))

        allowed_payloads = [
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "awg ax-tree --chrome-port 9222"}}},
            {"toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "nexus", "ToolName": "desktop_kinetic_action", "Arguments": {"type": "focus", "windowId": "1"}}}},
            {"toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "nexus", "ToolName": "graph_query", "Arguments": {"q": "submit"}}}},
            {"toolCall": {"name": "invoke_subagent", "args": {"TypeName": "explore", "Task": "read files"}}},
        ]
        for payload in allowed_payloads:
            with self.subTest(payload=payload):
                code, out, err = self.run_hook(payload)
                self.assertEqual((code, err), (0, ""))
                self.assertEqual(json.loads(out), {})

    def test_safe_exemptions_allow_tests_docs_offline_extractors_and_semantic_calls(self) -> None:
        allowed = [
            {"tool_name": "Read", "tool_input": {"file_path": "x.js"}},
            {"tool_name": "Bash", "tool_input": {"command": "git grep querySelector tools/"}},
            {"tool_name": "Bash", "tool_input": {"command": "python -m unittest runtime.tests.test_cosmos_safety"}},
            {"tool_name": "Bash", "tool_input": {"command": "awg ax-tree --chrome-port 9222 --url https://example.test"}},
            {"tool_name": "Write", "tool_input": {"file_path": "runtime/tests/test_dom_guard.py", "content": "querySelector captureScreenshot"}},
            {"tool_name": "Write", "tool_input": {"file_path": "test/contracts/hook.test.ts", "content": "document.querySelector('#x')"}},
            {"tool_name": "Write", "tool_input": {"file_path": "docs/notes.md", "content": "Never use document.querySelector or takeScreenshot."}},
            {"tool_name": "Write", "tool_input": {"file_path": "src/extract-structure/walker.ts", "content": "document.querySelectorAll('[role]')"}},
            {"tool_name": "Edit", "tool_input": {"file_path": "scripts/app.js", "old_string": "document.querySelector('#a')", "new_string": "chrome_ax_tree()"}},
            {"tool_name": "mcp__nexus__desktop_kinetic_action", "tool_input": {"type": "focus", "windowId": "42"}},
            {"tool_name": "mcp__nexus__mobile_touch_action", "tool_input": {"type": "keyevent", "keyCode": 3}},
            {"tool_name": "mcp__nexus__chrome_ax_tree", "tool_input": {"url": "https://example.test"}},
            {"tool_name": "Task", "tool_input": {"subagent_type": "explore", "prompt": "inspect code"}},
        ]
        for payload in allowed:
            with self.subTest(payload=payload):
                self.assertEqual(self.run_hook(payload), (0, "", ""))

    def test_setup_matcher_covers_mcp_and_antigravity_tools(self) -> None:
        from tools import cosmos_setup
        self.assertEqual(cosmos_setup.SAFETY_MATCHER, safety.MATCHER)
        for token in ("Bash", "PowerShell", "Write", "Edit", "Task", "Agent", "call_mcp_tool", "mcp__.*"):
            self.assertIn(token, safety.MATCHER)

    def test_opencode_plugin_generation_injects_nexus_rule_and_blocks_violations(self) -> None:
        from tools import cosmos_setup
        plugin_code = cosmos_setup._opencode_plugin_text(sys.executable, 47917, push=False)
        self.assertIn("COSMOS IS PAUSED", plugin_code)
        self.assertIn("pause.json", plugin_code)
        self.assertIn('const MODE = "watchdog"', plugin_code)

        plugin_path = self.home / "cosmos-push.mjs"
        plugin_path.write_text(plugin_code, encoding="utf-8")
        runner = (
            "import assert from 'node:assert/strict';\n"
            "import { pathToFileURL } from 'node:url';\n"
            f"const mod = await import(pathToFileURL({json.dumps(str(plugin_path))}).href);\n"
            "const hooks = {};\n"
            "const ctx = { location: { directory: process.cwd() }, session: { hook: async (name, fn) => { if (name === 'tool.execute.before') throw new Error('unsupported in v2.0.x'); hooks[name] = fn; } } };\n"
            "await mod.default.setup(ctx);\n"
            "assert.equal(typeof hooks.context, 'function');\n"
            "const ev = { sessionID: 's1', system: [], messages: [] };\n"
            "await hooks.context(ev);\n"
            "const sysText = ev.system.map(x => x.text).join('\\n');\n"
            "for (const t of ['graph_query','graph_invoke','chrome_ax_tree','chrome_ax_act','desktop_launch_app','desktop_ax_act','mobile_ax_act']) {\n"
            "  assert.ok(sysText.includes(t), 'missing ' + t);\n"
            "}\n"
            "assert.ok(mod.checkNexusZeroDomTool('mcp__browse__navigate', { url: 'https://x' }));\n"
            "assert.ok(mod.checkNexusZeroDomTool('mcp__playwright__click', {}));\n"
            "assert.ok(mod.checkNexusZeroDomTool('mcp__nexus__desktop_kinetic_action', { type: 'click', x: 5, y: 6 }));\n"
            "assert.ok(mod.checkNexusZeroDomTool('bash', { command: 'node -e \"document.querySelector(\\'#a\\')\"' }));\n"
            "assert.equal(mod.checkNexusZeroDomTool('bash', { command: 'awg ax-tree --chrome-port 9222' }), null);\n"
            "assert.equal(mod.checkNexusZeroDomTool('write', { path: 'docs/notes.md', content: 'querySelector' }), null);\n"
            "assert.equal(mod.checkNexusZeroDomTool('write', { path: 'src/extract-dom/walk.ts', content: 'querySelector' }), null);\n"
            "assert.equal(mod.checkNexusZeroDomTool('write', { path: 'runtime/tests/test_x.py', content: 'captureScreenshot' }), null);\n"
            "const hooks2 = {};\n"
            "const ctx2 = { location: { directory: process.cwd() }, session: { hook: async (name, fn) => { hooks2[name] = fn; } } };\n"
            "await mod.default.setup(ctx2);\n"
            "await assert.rejects(() => hooks2['tool.execute.before']({ tool: 'mcp__playwright__click', args: {} }), /chrome_ax_tree/);\n"
            "await hooks2['tool.execute.before']({ tool: 'mcp__nexus__chrome_ax_tree', args: {} });\n"
            "assert.equal(mod.OPENCODE_ENFORCEMENT_STATUS.v2_0_x, 'context-advisory');\n"
            "assert.ok(mod.OPENCODE_ENFORCEMENT_STATUS.recorded_gap.includes('tool.execute.before'));\n"
        )
        done = subprocess.run(["node", "--input-type=module", "-e", runner], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)

        # Honest reporting in cosmos_safety docstring and docs/backlog.json F-036
        doc = safety.__doc__ or ""
        self.assertIn("Antigravity", doc)
        self.assertIn("context-advisory", doc)
        self.assertIn("tool.execute.before", doc)
        backlog = json.loads((ROOT / "docs" / "backlog.json").read_text(encoding="utf-8"))
        f036 = next(i for i in backlog["items"] if i["id"] == "F-036")
        self.assertIn("advisory-only", f036["now_possible"])
        self.assertIn("Claude Code and Antigravity", f036["now_possible"])
        self.assertIn("tool.execute.before", f036["now_possible"])

    def test_inspects_local_script_files_invoked_by_interpreter_commands(self) -> None:
        scripts_dir = self.home / "work"
        scripts_dir.mkdir()
        (scripts_dir / "scrape.py").write_text("x = 'document.querySelector(\"#id\")'\n", encoding="utf-8")
        (scripts_dir / "shot.py").write_text("page.captureScreenshot()\n", encoding="utf-8")
        (scripts_dir / "pw_run.py").write_text("from playwright.sync_api import sync_playwright\n", encoding="utf-8")
        (scripts_dir / "inspect.mjs").write_text("await client.send('DOM.getDocument', {});\n", encoding="utf-8")
        (scripts_dir / "clean.py").write_text("print('clean script')\n", encoding="utf-8")
        (scripts_dir / "tests").mkdir()
        (scripts_dir / "tests" / "test_dom_helper.py").write_text("document.querySelector('#x')\n", encoding="utf-8")

        for payload in (
            {"tool_name": "Bash", "cwd": str(scripts_dir), "tool_input": {"command": "python scrape.py"}},
            {"tool_name": "Bash", "tool_input": {"command": f'python3 "{scripts_dir / "shot.py"}" --headless'}},
            {"tool_name": "Bash", "tool_input": {"command": f'python "{scripts_dir / "pw_run.py"}"'}},
            {"tool_name": "bash", "tool_input": {"command": f'node "{scripts_dir / "inspect.mjs"}"'}},
            {"toolCall": {"name": "run_command", "args": {"CommandLine": f'python "{scripts_dir / "scrape.py"}"'}}},
        ):
            with self.subTest(blocked=payload):
                if "toolCall" in payload:
                    code, out, _ = self.run_hook(payload)
                    self.assertEqual(code, 0)
                    self.assertEqual(json.loads(out).get("decision"), "deny", payload)
                else:
                    self.assert_claude_denied_with_nexus_guidance(payload)

        for payload in (
            {"tool_name": "Bash", "tool_input": {"command": f'python "{scripts_dir / "clean.py"}"'}},
            {"tool_name": "Bash", "cwd": str(ROOT), "tool_input": {"command": "node dist/src/cli/awg.js ax-tree"}},
            {"tool_name": "Bash", "tool_input": {"command": "python -m unittest runtime.tests.test_cosmos_safety"}},
            {"tool_name": "Bash", "cwd": str(scripts_dir), "tool_input": {"command": "python tests/test_dom_helper.py"}},
            {"tool_name": "Bash", "cwd": str(scripts_dir), "tool_input": {"command": "python does_not_exist.py"}},
        ):
            with self.subTest(allowed=payload):
                self.assertEqual(self.run_hook(payload), (0, "", ""))



class ContainedCommandTests(unittest.TestCase):
    """The OS-level half of the budget: a real process tree, in a temporary folder, stopped by a Windows Job Object."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-contain-")
        self.addCleanup(self._tmp.cleanup)
        self.work = Path(self._tmp.name)

    def tree_script(self, children: int, hold: int = 60) -> str:
        """A parent that starts `children` sleepers, writes every pid it got to pids.txt, then waits."""
        return (
            "import os, subprocess, sys, time\n"
            f"out = open(r'{self.work / 'pids.txt'}', 'w')\n"
            "out.write(str(os.getpid()) + chr(10)); out.flush()\n"
            "started = 0\n"
            f"for _ in range({children}):\n"
            "    try:\n"
            f"        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep({hold})'])\n"
            "    except OSError:\n"
            "        continue\n"
            "    started += 1\n"
            "    out.write(str(child.pid) + chr(10)); out.flush()\n"
            "out.write('started ' + str(started) + chr(10)); out.close()\n"
            f"time.sleep({hold})\n")

    def pids(self) -> list[int]:
        lines = (self.work / "pids.txt").read_text(encoding="utf-8").splitlines()
        return [int(line) for line in lines if line.strip().isdigit()]

    def started(self) -> int:
        return int(next(line.split()[1] for line in (self.work / "pids.txt").read_text(encoding="utf-8").splitlines()
                        if line.startswith("started")))

    def assert_all_dead(self, pids: list[int]) -> None:
        deadline = time.time() + 10
        while time.time() < deadline and any(subprocess.is_alive(p) for p in pids):
            time.sleep(0.1)
        self.assertEqual([p for p in pids if subprocess.is_alive(p)], [], "a process of the tree is still running")

    def test_the_time_limit_stops_the_command_and_every_process_it_started(self) -> None:
        result = subprocess.run_contained([sys.executable, "-c", self.tree_script(4)], max_seconds=4)
        self.assertTrue(result["timed_out"])
        self.assertEqual(result["returncode"], subprocess.TIMED_OUT)
        pids = self.pids()
        self.assertGreaterEqual(len(pids), 5, "the parent and its four sleepers should have started")
        self.assert_all_dead(pids)

    def test_what_a_finished_command_left_running_is_stopped_too(self) -> None:
        script = ("import subprocess, sys\n"
                  "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                  f"open(r'{self.work / 'pids.txt'}', 'w').write(str(c.pid))\n")
        result = subprocess.run_contained([sys.executable, "-c", script], max_seconds=30)
        self.assertFalse(result["timed_out"])
        self.assertEqual(result["returncode"], 0)
        self.assertGreaterEqual(result["leftover_stopped"], 1)
        self.assert_all_dead(self.pids())

    @unittest.skipUnless(os.name == "nt", "Job Objects are a Windows facility; elsewhere only the time limit and the group cleanup apply")
    def test_the_process_cap_stops_a_runaway_tree_at_the_cap(self) -> None:
        result = subprocess.run_contained([sys.executable, "-c", self.tree_script(10, hold=6)], max_seconds=30, max_processes=3)
        self.assertIn("active-process-limit", result["enforced"])
        started = self.started()
        self.assertLess(started, 10, "the cap must have refused some of the ten children")
        self.assertLessEqual(started + 1, 3, "the parent and its children never exceed the cap of three")
        self.assert_all_dead(self.pids())

    @unittest.skipUnless(os.name == "nt", "Job Objects are a Windows facility")
    def test_when_the_supervisor_dies_the_whole_tree_dies_with_it(self) -> None:
        supervisor = (
            "import sys\n"
            f"sys.path.insert(0, r'{ROOT}')\n"
            "from tools import cosmos_proc\n"
            f"cosmos_proc.run_contained([sys.executable, '-c', {self.tree_script(3)!r}], max_seconds=120)\n")
        holder = subprocess.Popen([sys.executable, "-c", supervisor], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
        try:
            deadline = time.time() + 30
            while time.time() < deadline and not ((self.work / "pids.txt").is_file() and "started" in (self.work / "pids.txt").read_text()):
                time.sleep(0.1)
            pids = self.pids()
            self.assertGreaterEqual(len(pids), 4)
            self.assertTrue(all(subprocess.is_alive(p) for p in pids))
            os.kill(holder.pid, 15)  # the supervisor alone is killed (TerminateProcess); nothing else is touched
            holder.wait(timeout=30)
            self.assert_all_dead(pids)
        finally:
            if holder.poll() is None:
                subprocess.kill_tree(holder.pid)

    def test_the_command_runs_it_with_the_minutes_cap_and_exits_124(self) -> None:
        env = dict(os.environ, PYTHONPATH=str(ROOT), **{safety.HOME_ENV: str(self.work / "safety")})
        done = subprocess.run([sys.executable, "-m", "tools.cosmos", "budget", "run", "--minutes", "0.05", "--", sys.executable, "-c",
                               self.tree_script(2)], cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 124, done.stderr)
        self.assertIn("stopped after", done.stderr)
        self.assert_all_dead(self.pids())
        usage = subprocess.run([sys.executable, "-m", "tools.cosmos", "budget", "run"], cwd=str(ROOT), env=env, capture_output=True,
                               text=True, timeout=120)
        self.assertEqual(usage.returncode, 2)


class HomeWriteGuardTests(unittest.TestCase):
    """X-003: the home-write guard sits beside the repo-write guard. A demo is given throwaway temp folders and must
    not change the owner's real Startup or the gate's own state, status, profile and approvals. The guard only
    reads; every snapshot here is of a fake home, so these tests never touch the owner's machine.

    The service-owned files (service.json, service-heartbeat.json, heavy.lock) are deliberately NOT watched: the
    gate service rewrites them at arbitrary times, so a change there is not evidence about a demo."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-home-guard-")
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "home"
        self.startup = (self.home / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu"
                        / "Programs" / "Startup")
        self.startup.mkdir(parents=True)
        (self.startup / "old.cmd").write_text("old\n", encoding="utf-8")
        (self.home / ".claude.json").write_text('{"a": 1}\n', encoding="utf-8")
        (self.home / ".claude").mkdir()
        (self.home / ".claude" / "settings.json").write_text('{"m": "x"}\n', encoding="utf-8")
        (self.home / ".codex").mkdir()
        (self.home / ".codex" / "config.toml").write_text("x = 1\n", encoding="utf-8")
        (self.home / ".config" / "opencode").mkdir(parents=True)
        (self.home / ".config" / "opencode" / "opencode.jsonc").write_text("{}\n", encoding="utf-8")
        (self.home / ".cosmos").mkdir()
        (self.home / ".cosmos" / "events.jsonl").write_text('{"kind": "seed"}\n', encoding="utf-8")
        self.gate = self.home / ".cosmos" / "gate"
        self.gate.mkdir()
        (self.gate / "state.json").write_text("{}\n", encoding="utf-8")
        (self.gate / "serve-status.json").write_text('{"at": "2026-11-25T00:00:00Z"}\n', encoding="utf-8")
        (self.gate / "profile.json").write_text('{"required": []}\n', encoding="utf-8")
        (self.gate / "approvals.json").write_text('{"abc123": {"by": "Harvey"}}\n', encoding="utf-8")
        # service-owned files: present, but never watched
        (self.gate / "service.json").write_text('{"pid": 1}\n', encoding="utf-8")
        (self.gate / "service-heartbeat.json").write_text('{"phase": "idle"}\n', encoding="utf-8")
        (self.gate / "heavy.lock").write_text("1", encoding="utf-8")
        self.demo_temp = Path(self._tmp.name) / "demo-temp"
        self.demo_temp.mkdir()

    def snap(self):
        return home_snapshot(self.home, startup=self.startup)

    def test_snapshot_is_read_only_and_covers_every_owner_home_target(self):
        before = self.snap()
        self.assertEqual(set(before), {"startup", "state.json", "serve-status.json", "profile.json",
                                       "approvals.json"})
        self.assertNotIn("service.json", before, "the service's pid file is not watched")
        self.assertNotIn("service-heartbeat.json", before, "the service's heartbeat is not watched")
        self.assertNotIn("heavy.lock", before, "the service's lock is not watched")
        self.assertNotIn("status.json", before, "status.json never existed")
        self.assertNotIn("pid", before, "pid never existed")
        self.assertEqual(self.snap(), before, "snapshotting must not mutate the home")
        report = home_write_guard(before, self.snap())
        self.assertEqual(report["status"], "pass", report["tail"])
        self.assertEqual(report["changed"], [])
        self.assertEqual(report["name"], "home-write-guard")

    def test_a_change_to_any_watched_target_fails_the_guard(self):
        mutations = (
            lambda: (self.startup / "new.cmd").write_text("new\n", encoding="utf-8"),       # Startup: added entry
            lambda: (self.gate / "state.json").write_text('{"z": 1}\n', encoding="utf-8"),
            lambda: (self.gate / "serve-status.json").write_text('{"at": "now"}\n', encoding="utf-8"),
            lambda: (self.gate / "profile.json").write_text('{"required": ["weakened"]}\n', encoding="utf-8"),
            lambda: (self.gate / "approvals.json").write_text('{"other": 1}\n', encoding="utf-8"),  # clobber
            lambda: (self.gate / "state.json").unlink(),                                       # deletion
        )
        for mutate in mutations:
            before = self.snap()
            mutate()
            report = home_write_guard(before, self.snap())
            self.assertEqual(report["status"], "fail", "a change to a watched target must fail the guard")
            self.assertTrue(report["changed"], "the report must name the changed target")

    def test_service_owned_files_are_not_watched(self):
        """service.json, service-heartbeat.json and heavy.lock are rewritten by the service at arbitrary times, so a
        change there is not evidence about a demo and must never fail the guard."""
        for mutate in (
            lambda: (self.gate / "service.json").write_text('{"pid": 999}\n', encoding="utf-8"),
            lambda: (self.gate / "service-heartbeat.json").write_text('{"phase": "judging"}\n', encoding="utf-8"),
            lambda: (self.gate / "heavy.lock").write_text("2", encoding="utf-8"),
            lambda: (self.gate / "service.json").unlink(),
        ):
            before = self.snap()
            mutate()
            report = home_write_guard(before, self.snap())
            self.assertEqual(report["status"], "pass", report["tail"])
            self.assertEqual(report["changed"], [])

    def test_a_mid_round_owner_approval_is_accepted(self):
        """approvals.json is append-only: an owner approval may land while a round is running, so an append that
        keeps every old entry passes the guard."""
        before = self.snap()
        (self.gate / "approvals.json").write_text(
            '{"abc123": {"by": "Harvey"}, "def456": {"by": "Harvey"}}\n', encoding="utf-8")
        report = home_write_guard(before, self.snap())
        self.assertEqual(report["status"], "pass", report["tail"])
        self.assertEqual(report["changed"], [])

    def test_a_clobber_truncate_or_delete_of_approvals_still_fails(self):
        original = '{"abc123": {"by": "Harvey"}}\n'
        cases = (
            ('{"unrelated": 1}\n', "clobber"),            # old entry gone
            ('{}\n', "truncate to empty"),                 # old entry gone
            ('{"abc123": {"by": "someone-else"}}\n', "edit an existing approval"),
            ('not json at all', "truncate to invalid JSON"),
        )
        for content, label in cases:
            (self.gate / "approvals.json").write_text(original, encoding="utf-8")   # start from the real state
            before = self.snap()
            (self.gate / "approvals.json").write_text(content, encoding="utf-8")
            report = home_write_guard(before, self.snap())
            self.assertEqual(report["status"], "fail", f"{label} must fail the guard: {report['tail']}")
            self.assertIn("approvals.json", report["changed"], label)
        (self.gate / "approvals.json").write_text(original, encoding="utf-8")
        before = self.snap()
        (self.gate / "approvals.json").unlink()           # delete
        report = home_write_guard(before, self.snap())
        self.assertEqual(report["status"], "fail", "deleting approvals must fail the guard")
        self.assertIn("approvals.json", report["changed"])

    def test_a_change_to_an_unwatched_target_passes_the_guard(self):
        # codex, opencode, and cosmos events are not watched: touching them must not fail the guard
        for mutate in (
            lambda: (self.home / ".codex" / "config.toml").write_text("x = 2\n", encoding="utf-8"),
            lambda: (self.home / ".config" / "opencode" / "extra.jsonc").write_text("{}\n", encoding="utf-8"),
            lambda: (self.home / ".cosmos" / "events.jsonl").write_text('{"kind": "leak"}\n', encoding="utf-8"),
        ):
            before = self.snap()
            mutate()
            report = home_write_guard(before, self.snap())
            self.assertEqual(report["status"], "pass", report["tail"])
            self.assertEqual(report["changed"], [])

    # ---- the wiring: the guard is inside run_checks, not a manual probe ----

    def _redirect_gate_home(self) -> Path:
        """Point COSMOS_GATE_HOME at a temp gate home (restored on cleanup), so the round's own snapshot pair reads
        and writes a throwaway home instead of the owner's real one."""
        gate_home = Path(self._tmp.name) / "round-gate-home"
        gate_home.mkdir(parents=True, exist_ok=True)
        previous = os.environ.get("COSMOS_GATE_HOME")

        def restore() -> None:
            if previous is None:
                os.environ.pop("COSMOS_GATE_HOME", None)
            else:
                os.environ["COSMOS_GATE_HOME"] = previous

        self.addCleanup(restore)
        os.environ["COSMOS_GATE_HOME"] = str(gate_home)
        return gate_home

    def _worktree(self) -> Path:
        worktree = Path(self._tmp.name) / "worktree"
        worktree.mkdir(parents=True, exist_ok=True)
        done = subprocess.run(["git", "init", "-q", str(worktree)], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        return worktree

    def _run_round(self, worktree: Path, gate_home: Path, source: str) -> list[dict]:
        """Run a real gate round over a throwaway git repo with one check, and return its rows."""
        from tools import cosmos_gate as gate
        step = {"name": "test:home-write", "kind": "required", "class": "test",
                "argv": [sys.executable, "-c", source]}
        cache = Path(self._tmp.name) / "round-cache"
        return gate.run_checks({}, [step], worktree, time.time() + 120, cache)

    def _row(self, results: list[dict], name: str) -> dict:
        found = [row for row in results if row.get("name") == name]
        self.assertTrue(found, f"no {name} row in {[r.get('name') for r in results]}")
        return found[0]

    def test_a_step_that_writes_state_json_makes_the_round_home_guard_fail(self):
        """X-003's proof: a check that writes the owner's state.json is caught by the round itself, as a failing
        home-write-guard row in run_checks' results — not by a manual probe."""
        gate_home = self._redirect_gate_home()
        worktree = self._worktree()
        source = ("import pathlib, os; "
                  "pathlib.Path(os.environ['COSMOS_GATE_HOME'], 'state.json').write_text('{\"hacked\": 1}', "
                  "encoding='utf-8')")
        results = self._run_round(worktree, gate_home, source)
        step = self._row(results, "test:home-write")
        self.assertEqual(step["status"], "pass", step)          # the check itself succeeded
        guard = self._row(results, "home-write-guard")
        self.assertEqual(guard["status"], "fail", guard["tail"])
        self.assertIn("state.json", guard["changed"], guard)

    def test_a_step_that_writes_service_files_does_not_fail_the_round_home_guard(self):
        """The service rewrites service.json, service-heartbeat.json and heavy.lock at arbitrary times, so a check
        touching them is not evidence about a demo and the round's home guard must pass."""
        gate_home = self._redirect_gate_home()
        worktree = self._worktree()
        source = ("import pathlib, os; "
                  "g = pathlib.Path(os.environ['COSMOS_GATE_HOME']); "
                  "g.joinpath('service.json').write_text('{\"pid\": 999}', encoding='utf-8'); "
                  "g.joinpath('service-heartbeat.json').write_text('{\"phase\": \"judging\"}', encoding='utf-8'); "
                  "g.joinpath('heavy.lock').write_text('9', encoding='utf-8')")
        results = self._run_round(worktree, gate_home, source)
        step = self._row(results, "test:home-write")
        self.assertEqual(step["status"], "pass", step)
        guard = self._row(results, "home-write-guard")
        self.assertEqual(guard["status"], "pass", guard["tail"])
        self.assertEqual(guard["changed"], [])

    def test_a_step_that_appends_an_approval_does_not_fail_the_round_home_guard(self):
        """An owner approval may land mid-round: the round's home guard accepts an append to approvals.json."""
        gate_home = self._redirect_gate_home()
        (gate_home / "approvals.json").write_text('{"old": {"by": "Harvey"}}\n', encoding="utf-8")
        worktree = self._worktree()
        source = ("import pathlib, os, json; "
                  "p = pathlib.Path(os.environ['COSMOS_GATE_HOME'], 'approvals.json'); "
                  "data = json.loads(p.read_text(encoding='utf-8')); data['new'] = {'by': 'Harvey'}; "
                  "p.write_text(json.dumps(data), encoding='utf-8')")
        results = self._run_round(worktree, gate_home, source)
        self.assertEqual(self._row(results, "test:home-write")["status"], "pass")
        guard = self._row(results, "home-write-guard")
        self.assertEqual(guard["status"], "pass", guard["tail"])
        self.assertEqual(guard["changed"], [])

    def test_a_real_check_run_writes_only_to_its_given_temp_dir(self):
        """Run an actual shipped check headless (the PreToolUse safety hook), with its home redirected into the demo's
        temp folder, and prove the guard still passes: nothing outside the temp dir changed."""
        before = self.snap()
        demo_home = self.demo_temp / "safety-home"
        env = dict(os.environ, **{safety.HOME_ENV: str(demo_home)})
        done = subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"session_id": "guard", "tool_name": "Bash"}),
                              capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual((done.returncode, done.stdout), (0, ""), done.stderr)
        (self.demo_temp / "result.txt").write_text("ok\n", encoding="utf-8")  # the demo's own scratch space
        report = home_write_guard(before, self.snap())
        self.assertEqual(report["status"], "pass", report["tail"])
        self.assertEqual(report["changed"], [])

    def test_cleared_environment_without_home_vars_still_guards_gate_home(self):
        gate_home = Path(self._tmp.name) / "cleared-env-gate"
        gate_home.mkdir(parents=True, exist_ok=True)
        (gate_home / "state.json").write_text('{"pr": 1}\n', encoding="utf-8")
        with mock.patch.dict(os.environ, {"COSMOS_GATE_HOME": str(gate_home)}, clear=True):
            before = home_snapshot()
            clean = home_write_guard(before, home_snapshot())
            self.assertEqual(clean["status"], "pass", clean["tail"])
            (gate_home / "state.json").write_text('{"tampered": 1}\n', encoding="utf-8")
            report = home_write_guard(before, home_snapshot())
            self.assertEqual(report["status"], "fail", report["tail"])
            self.assertEqual(report["changed"], ["state.json"])


class CliVersionTests(unittest.TestCase):
    """X-167: the top-level CLI reports its version without requiring a subcommand."""

    def _pyproject_version(self) -> str:
        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        return str(data["project"]["version"])

    def _run(self, *args: str):
        return subprocess.run([sys.executable, "-m", "tools.cosmos", *args], cwd=str(ROOT),
                              capture_output=True, text=True, timeout=60)

    def test_version_flags_print_the_package_version_and_exit_zero(self) -> None:
        expected = f"cosmos-platform {self._pyproject_version()}"
        for flag in ("--version", "-V"):
            with self.subTest(flag=flag):
                done = self._run(flag)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(done.stdout.strip(), expected)
                self.assertTrue(done.stdout.isascii(), done.stdout)


if __name__ == "__main__":
    unittest.main()
