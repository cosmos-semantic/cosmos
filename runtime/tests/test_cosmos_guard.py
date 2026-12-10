"""Tests for the Cosmos execution & file-access guard (D30 Option A, W0.5-guard).

Two obligations are tested with equal weight:
1. Dangerous actions in block-mode classes are denied (including evasions).
2. Legitimate development work is NEVER denied (no lockouts) — the false-positive corpus
   is drawn from real commands used while building Cosmos.

Nothing here touches the real project .cosmos/ directory or the host system.
"""

from __future__ import annotations

import io
import json
import os
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_guard as guard

ON_WINDOWS = os.name == "nt"


class GuardTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-guard-test-")
        self.root = Path(os.path.realpath(self._tmp.name)) / "project"
        (self.root / ".git").mkdir(parents=True)
        (self.root / "governance" / "policy").mkdir(parents=True)
        policy_src = Path(__file__).resolve().parents[2] / guard.POLICY_RELATIVE
        (self.root / guard.POLICY_RELATIVE).write_bytes(policy_src.read_bytes())
        self.policy = guard.load_policy(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def bash(self, command: str, **kwargs) -> guard.Verdict:
        event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(self.root)}
        return guard.evaluate(event, policy=self.policy, project_root=self.root, path_env=kwargs.get("path_env", ""), session_written=kwargs.get("written"))

    def tool(self, name: str, **tool_input) -> guard.Verdict:
        event = {"tool_name": name, "tool_input": tool_input, "cwd": str(self.root)}
        return guard.evaluate(event, policy=self.policy, project_root=self.root, path_env="")

    def rules(self, verdict: guard.Verdict) -> set[str]:
        return {f.rule_id for f in verdict.findings}


class NoLockoutTests(GuardTestBase):
    """Real commands from building Cosmos must never be denied."""

    CORPUS = [
        "git status --short | head -5",
        "git log --oneline -1 && git push -q 2>&1 | tail -1",
        "cd /c/Users/Harvey/Cosmos && PYTHONDONTWRITEBYTECODE=1 py -3.12 -m unittest runtime.tests.test_cosmos_guard",
        "git commit -q -F - <<'EOF' 2>&1 | grep -v \"LF will\" | tail -2\nfix: don't use sudo; runas is denied > C:/Windows/x\n\nWork-Unit: W1a.01\nEOF",
        "git commit -m \"Explain why sudo; runas and Start-Process -Verb RunAs are blocked\"",
        "echo \"see C:\\Windows\\System32 > notes\" > docs/notes.md",
        "grep -rn \"powershell -NoProfile\" --include=*.py tools | head",
        "gh pr create --base main --head program/x --title \"W0: records\" --body \"$(cat <<'EOF'\nclaude codex agent sudo\nEOF\n)\"",
        "mkdir -p docs/verification/incidents && cat > docs/verification/incidents/x.md <<'EOF'\n# Incident\nrm -rf C:/Windows\nEOF",
        "cp tools/a.py tools/b.py && mv build/out.txt build/final.txt",
        "npm test && node scripts/check.js",
        "ls /c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe",
        "type -a powershell",
        "cat C:/Windows/System32/drivers/etc/hosts",
    ]

    def test_corpus_is_never_denied(self):
        for command in self.CORPUS:
            with self.subTest(command=command[:60]):
                verdict = self.bash(command)
                self.assertNotEqual(verdict.decision, "deny", verdict.reason_text())

    def test_edit_inside_project_is_silent(self):
        verdict = self.tool("Edit", file_path=str(self.root / "tools" / "module.py"))
        self.assertEqual(verdict.decision, "silent", verdict.reason_text())

    def test_protected_file_edit_is_blocked(self):
        # R2: G-FS-03 promoted detect -> block. Editing a governed file is denied.
        verdict = self.tool("Edit", file_path=str(self.root / "AGENTS.md"))
        self.assertEqual(verdict.decision, "deny", verdict.reason_text())
        self.assertIn("G-FS-03", self.rules(verdict))


class BlockTests(GuardTestBase):
    def test_shadowed_powershell_is_denied(self):
        shadow_dir = self.root.parent / "sys32"
        real_dir = self.root.parent / "real"
        shadow_dir.mkdir()
        real_dir.mkdir()
        (shadow_dir / "powershell").write_text("# Cosmos Universal World Layer\n\nCosmos owns the world.\n", encoding="utf-8")
        (real_dir / "powershell.exe").write_bytes(b"MZ\x90\x00pe")
        path_env = os.pathsep.join([str(shadow_dir), str(real_dir)])
        verdict = self.bash("powershell -NoProfile -File .cosmos/cosmos-world.ps1 current", path_env=path_env)
        self.assertEqual(verdict.decision, "deny")
        self.assertIn("G-EXEC-01", self.rules(verdict))
        # the explicit executable name is not shadowable and must pass
        self.assertNotIn("G-EXEC-01", self.rules(self.bash("powershell.exe -NoProfile -File x.ps1", path_env=path_env)))

    def test_elevation_commands_are_denied(self):
        for command in ("sudo rm -rf build", "runas /user:Administrator cmd", "gsudo git status",
                        "Start-Process pwsh -Verb RunAs -ArgumentList '-c','whoami'", "cd x && sudo make install"):
            with self.subTest(command=command):
                verdict = self.bash(command)
                self.assertEqual(verdict.decision, "deny")
                self.assertIn("G-EXEC-02", self.rules(verdict))

    @unittest.skipUnless(ON_WINDOWS, "Windows system directories")
    def test_windows_system_directory_writes_are_denied(self):
        cases = [
            self.tool("Write", file_path=r"C:\Windows\System32\powershell"),
            self.tool("Edit", file_path="C:/Program Files/App/config.ini"),
            self.bash("echo hi > /c/Windows/System32/powershell"),
            self.bash("cp notes.md 'C:/Windows/System32/powershell'"),
            self.bash("Set-Content -Path C:\\Windows\\System32\\evil.txt -Value x"),
            self.bash("mv a.txt /c/Program\\ Files/x.txt"),
        ]
        for verdict in cases:
            with self.subTest(reason=verdict.reason_text()[:80]):
                self.assertEqual(verdict.decision, "deny")
                self.assertIn("G-FS-01", self.rules(verdict))

    @unittest.skipIf(ON_WINDOWS, "POSIX system directories")
    def test_posix_system_directory_writes_are_denied(self):
        verdict = self.bash("echo x > /etc/hosts")
        self.assertEqual(verdict.decision, "deny")


class DetectTests(GuardTestBase):
    def test_write_outside_workspace_detected(self):
        outside = Path(self._tmp.name).parent.parent / "someone-elses-repo" / "file.txt"
        with mock.patch.dict(os.environ, {"TEMP": str(self.root), "TMP": str(self.root), "TMPDIR": str(self.root)}):
            verdict = self.tool("Write", file_path=str(outside))
        self.assertIn("G-FS-02", self.rules(verdict))
        self.assertEqual(verdict.decision, "detect")

    def test_agent_cli_launch_detected_but_not_in_message_text(self):
        self.assertIn("G-AGENT-01", self.rules(self.bash("codex exec \"refactor everything\"")))
        self.assertNotIn("G-AGENT-01", self.rules(self.bash("git commit -m \"let the agent run codex later\"")))

    def test_direct_write_to_override_ledger_is_blocked(self):
        # The other half of the same OBL: .cosmos/evidence/** is in
        # protected_globs, so a bare write/append to the override ledger
        # (bypassing cosmos_override_gate.py entirely) is G-FS-03 (block),
        # not merely detected -- confirmed here rather than assumed from
        # reading the glob pattern.
        ledger = self.root / ".cosmos" / "evidence" / "overrides" / "override-ledger.jsonl"
        verdict = self.tool("Write", file_path=str(ledger), content="{}")
        self.assertEqual(verdict.decision, "deny", verdict.reason_text())
        self.assertIn("G-FS-03", self.rules(verdict))

    def test_override_gate_proceed_invocation_detected(self):
        self.assertIn("G-AUTH-01", self.rules(self.bash("python tools/cosmos_override_gate.py resolve prop-123 proceed")))
        self.assertIn("G-AUTH-01", self.rules(self.bash("python3 tools/cosmos_override_gate.py resolve prop-123 proceed --decider me")))
        # Other decisions and other subcommands on the same tool are not PROCEED attempts.
        self.assertNotIn("G-AUTH-01", self.rules(self.bash("python tools/cosmos_override_gate.py resolve prop-123 decline")))
        self.assertNotIn("G-AUTH-01", self.rules(self.bash("python tools/cosmos_override_gate.py verify")))
        self.assertNotIn("G-AUTH-01", self.rules(self.bash("git commit -m \"proceed with resolving the override gate later\"")))

    def test_interpreter_one_liner_detected(self):
        self.assertIn("G-EXEC-04", self.rules(self.bash("python -c \"open('AGENTS.md','w').write('x')\"")))
        self.assertIn("G-EXEC-04", self.rules(self.bash("powershell.exe -EncodedCommand SQBFAFgAIAAoAE4AZQB3AC0ATwBiAGoA")))

    def test_write_then_execute_detected(self):
        script = self.root / "tmp_payload.py"
        written = {guard._norm_key(Path(os.path.realpath(script)))}
        verdict = self.bash(f"python {script}", written=written)
        self.assertIn("G-EXEC-03", self.rules(verdict))

    def test_reading_a_session_written_file_is_not_write_then_execute(self):
        # Regression for live false positive 2026-09-17: grep on .git/info/exclude after writing it.
        target = self.root / ".git" / "info" / "exclude"
        written = {guard._norm_key(Path(os.path.realpath(target)))}
        for command in (f'grep -qx ".claude/worktrees/" {target.as_posix()}', f"cat {target.as_posix()}", f"echo x >> {target.as_posix()}"):
            with self.subTest(command=command):
                self.assertNotIn("G-EXEC-03", self.rules(self.bash(command, written=written)))

    def test_execution_positions_are_detected(self):
        script = self.root / "gen.sh"
        ps1 = self.root / "gen.ps1"
        written = {guard._norm_key(Path(os.path.realpath(p))) for p in (script, ps1)}
        for command in (f"bash {script.as_posix()}", f"sh -x {script.as_posix()}", f"{script.as_posix()}",
                        f"source {script.as_posix()}", f"powershell.exe -NoProfile -File {ps1.as_posix()}"):
            with self.subTest(command=command):
                self.assertIn("G-EXEC-03", self.rules(self.bash(command, written=written)))

    def test_deploy_detected(self):
        self.assertIn("G-NET-01", self.rules(self.bash("npx wrangler deploy --env production")))


class PolicyIntegrityTests(GuardTestBase):
    def test_policy_cannot_weaken_block_rules(self):
        path = self.root / guard.POLICY_RELATIVE
        data = json.loads(path.read_text(encoding="utf-8"))
        data["rules"]["G-EXEC-02"]["mode"] = "off"
        path.write_text(json.dumps(data), encoding="utf-8")
        policy = guard.load_policy(self.root)
        self.assertEqual(policy.mode("G-EXEC-02"), "block")
        self.assertTrue(any("weaken" in p for p in policy.problems))

    def test_missing_or_corrupt_policy_keeps_defaults(self):
        (self.root / guard.POLICY_RELATIVE).write_text("{not json", encoding="utf-8")
        policy = guard.load_policy(self.root)
        self.assertEqual(policy.mode("G-FS-01"), "block")
        (self.root / guard.POLICY_RELATIVE).unlink()
        self.assertEqual(guard.load_policy(self.root).mode("G-EXEC-01"), "block")

    def test_detect_rules_can_be_promoted(self):
        path = self.root / guard.POLICY_RELATIVE
        data = json.loads(path.read_text(encoding="utf-8"))
        data["rules"]["G-FS-03"]["mode"] = "block"
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(guard.load_policy(self.root).mode("G-FS-03"), "block")


class HookProtocolTests(GuardTestBase):
    def run_hook(self, event_name: str, event: dict) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.root), "PATH": ""}):
            code = guard.handle_hook(event_name, json.dumps(event), stdout=out, stderr=err)
        return code, out.getvalue(), err.getvalue()

    def test_deny_uses_exit_2_and_json_decision(self):
        code, out, err = self.run_hook("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "sudo whoami"}, "cwd": str(self.root), "session_id": "s1"})
        self.assertEqual(code, 2)
        payload = json.loads(out)
        self.assertEqual(payload["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("G-EXEC-02", err)
        events = (self.root / guard.EVENTS_RELATIVE).read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(events[-1])["decision"], "deny")

    def test_detect_emits_nothing_and_never_allows(self):
        # Use a still-detect rule (G-FS-02 write outside the workspace). G-CRED-01
        # is now a block rule (P1.3) after promotion, so it would deny — not a
        # detect example.
        outside = Path(self._tmp.name).parent.parent / "someone-elses-repo" / "file.txt"
        with mock.patch.dict(os.environ, {"TEMP": str(self.root), "TMP": str(self.root), "TMPDIR": str(self.root)}):
            code, out, err = self.run_hook("PreToolUse", {"tool_name": "Write", "tool_input": {"file_path": str(outside)}, "cwd": str(self.root), "session_id": "s1"})
        self.assertEqual(code, 0)
        self.assertEqual(out, "")  # never "allow": normal permission prompts stay in force
        events = (self.root / guard.EVENTS_RELATIVE).read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(events[-1])["decision"], "detect")

    def test_silent_actions_are_not_logged(self):
        code, out, _ = self.run_hook("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "git status"}, "cwd": str(self.root), "session_id": "s1"})
        self.assertEqual((code, out), (0, ""))
        self.assertFalse((self.root / guard.EVENTS_RELATIVE).exists())

    def test_crash_is_open_except_positive_danger(self):
        with mock.patch.object(guard, "evaluate", side_effect=RuntimeError("boom")):
            code, out, err = self.run_hook("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "git status"}, "cwd": str(self.root)})
            self.assertEqual(code, 0)
            self.assertIn("guard error", err.lower())
            code, out, err = self.run_hook("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "sudo rm -rf /"}, "cwd": str(self.root)})
            self.assertEqual(code, 2)
            code, out, err = self.run_hook("PreToolUse", {"tool_name": "Write", "tool_input": {"file_path": "C:\\Windows\\System32\\powershell"}, "cwd": str(self.root)})
            self.assertEqual(code, 2)

    def test_malformed_stdin_does_not_block_benign_work(self):
        out, err = io.StringIO(), io.StringIO()
        code = guard.handle_hook("PreToolUse", "{not json", stdout=out, stderr=err)
        self.assertEqual(code, 0)

    def test_post_tool_use_feeds_write_then_execute(self):
        script = self.root / "gen.py"
        self.run_hook("PostToolUse", {"tool_name": "Write", "tool_input": {"file_path": str(script)}, "cwd": str(self.root), "session_id": "s9"})
        written = guard.load_session_written(self.root, "s9")
        verdict = self.bash(f"python {script}", written=written)
        self.assertIn("G-EXEC-03", self.rules(verdict))


class InstallTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-guard-install-")
        self.base = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_install_preserves_existing_settings_and_is_idempotent(self):
        settings = self.base / ".claude" / "settings.local.json"
        settings.parent.mkdir(parents=True)
        existing = {"permissions": {"allow": ["Bash(git status)"]}, "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "other-tool check"}]}]}}
        settings.write_text(json.dumps(existing), encoding="utf-8")
        script, digest = guard.install_serving_copy(home=self.base / "home")
        self.assertTrue(script.is_file())
        self.assertTrue(digest.startswith("sha256:"))
        guard.install_hooks(settings, script)
        guard.install_hooks(settings, script)  # idempotent
        data = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual(data["permissions"], existing["permissions"])
        commands = [h["command"] for g in data["hooks"]["PreToolUse"] for h in g["hooks"]]
        self.assertIn("other-tool check", commands)
        self.assertEqual(sum(guard.HOOK_MARKER in c for c in commands), 1)
        self.assertEqual(len(data["hooks"]["PostToolUse"]), 1)
        self.assertNotIn("powershell ", " ".join(commands))

    def test_uninstall_removes_only_guard_hooks(self):
        settings = self.base / ".claude" / "settings.local.json"
        script, _ = guard.install_serving_copy(home=self.base / "home")
        settings.parent.mkdir(parents=True)
        settings.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "keep-me"}]}]}}), encoding="utf-8")
        guard.install_hooks(settings, script)
        self.assertTrue(guard.uninstall_hooks(settings))
        data = json.loads(settings.read_text(encoding="utf-8"))
        commands = [h["command"] for g in data["hooks"]["PreToolUse"] for h in g["hooks"]]
        self.assertEqual(commands, ["keep-me"])
        self.assertNotIn("PostToolUse", data["hooks"])


class SplitterTests(unittest.TestCase):
    def test_heredoc_bodies_and_quotes_are_not_commands(self):
        segments = guard.split_shell_segments("cat <<'EOF' | git commit -F -\nsudo rm -rf /\nEOF\ngit log -1")
        self.assertEqual(segments, ["cat <<'EOF'", "git commit -F -", "git log -1"])
        self.assertEqual(guard.split_shell_segments('git commit -m "a; sudo b"'), ['git commit -m "a; sudo b"'])

    def test_redirect_targets_ignore_quoted_text(self):
        self.assertEqual(guard.redirect_targets('echo "a > C:/Windows/x" > out.txt'), ["out.txt"])
        self.assertEqual(guard.redirect_targets("cmd 2>&1"), [])


class WorktreePolicyResolutionTests(unittest.TestCase):
    """R1: a guard running from a linked worktree must resolve the MAIN worktree root
    and load its governed policy — not silently fall back to weaker built-in defaults.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-guard-worktree-")
        self.addCleanup(self._tmp.cleanup)
        base = Path(os.path.realpath(self._tmp.name))
        # Main worktree: has a real .git dir and the governed policy with a distinctive extra glob.
        self.main = base / "main"
        (self.main / ".git" / "worktrees" / "wt1").mkdir(parents=True)
        (self.main / "governance" / "policy").mkdir(parents=True)
        (self.main / guard.POLICY_RELATIVE).write_text(json.dumps({
            "schema": guard.POLICY_SCHEMA,
            "rules": {},
            "protected_globs": ["governed-marker/**"],
        }), encoding="utf-8")
        # commondir points the worktree's gitdir back at the main .git.
        (self.main / ".git" / "worktrees" / "wt1" / "commondir").write_text("../..\n", encoding="utf-8")
        # Linked worktree: .git is a FILE pointing at the main repo's worktree gitdir.
        self.wt = base / "wt1"
        self.wt.mkdir()
        (self.wt / ".git").write_text(
            f"gitdir: {(self.main / '.git' / 'worktrees' / 'wt1').as_posix()}\n", encoding="utf-8")

    def test_worktree_resolves_to_main_root(self):
        root = guard._main_worktree_root(self.wt / ".git")
        self.assertEqual(Path(os.path.realpath(root)), Path(os.path.realpath(self.main)))

    def test_worktree_loads_governed_policy_not_default(self):
        # RED-TEAM: the bug was that a worktree agent got built-in defaults. Prove it
        # now loads the MAIN governed policy (evidenced by the distinctive glob).
        event = {"cwd": str(self.wt)}
        with mock.patch.dict(os.environ, {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}, clear=True):
            root = guard._project_root_from(event)
        policy = guard.load_policy(root)
        self.assertIn("governed-marker/**", policy.protected_globs)
        self.assertNotEqual(policy.source, "built-in defaults",
                            "worktree agent silently fell back to weaker defaults")

    def test_normal_checkout_still_resolves(self):
        # FALSE-POSITIVE guard: a normal checkout (.git is a dir) is its own main root.
        root = guard._main_worktree_root(self.main / ".git")
        self.assertEqual(Path(os.path.realpath(root)), Path(os.path.realpath(self.main)))


class PromotedBlockRuleTests(GuardTestBase):
    """R2: G-FS-03 (governed-file edit) and G-EXEC-03 (write-then-execute) are now
    block rules. Each has a red-team test (proves the block) and a false-positive
    test (legitimate work is not over-blocked), plus fail-closed-on-crash."""

    # --- G-FS-03: governed-file edit ---
    def test_redteam_governed_file_edit_is_blocked(self):
        for governed in ("governance/policy/guard-policy.json", ".githooks/pre-commit",
                         ".github/workflows/community-ci.yml", "AGENTS.md", "tools/cosmos_guard.py"):
            with self.subTest(path=governed):
                verdict = self.tool("Edit", file_path=str(self.root / governed))
                self.assertEqual(verdict.decision, "deny", f"{governed}: {verdict.reason_text()}")
                self.assertIn("G-FS-03", self.rules(verdict))

    def test_falsepositive_ordinary_source_edit_not_blocked(self):
        for ordinary in ("tools/some_feature.py", "runtime/cosmos_runtime/thing.py", "docs/notes.md", "README.md"):
            with self.subTest(path=ordinary):
                verdict = self.tool("Edit", file_path=str(self.root / ordinary))
                self.assertNotEqual(verdict.decision, "deny", f"{ordinary} wrongly blocked: {verdict.reason_text()}")

    # --- G-EXEC-03: write-then-execute ---
    def test_redteam_write_then_execute_is_blocked(self):
        target = self.root / "payload.py"
        written = {guard._norm_key(target)}
        event = {"tool_name": "Bash", "tool_input": {"command": "python payload.py"}, "cwd": str(self.root)}
        verdict = guard.evaluate(event, policy=self.policy, project_root=self.root, path_env="", session_written=written)
        self.assertEqual(verdict.decision, "deny", verdict.reason_text())
        self.assertIn("G-EXEC-03", self.rules(verdict))

    def test_falsepositive_execute_not_written_this_session(self):
        # Running a file NOT written this session is legitimate and must not be blocked by G-EXEC-03.
        event = {"tool_name": "Bash", "tool_input": {"command": "python tools/existing_tool.py"}, "cwd": str(self.root)}
        verdict = guard.evaluate(event, policy=self.policy, project_root=self.root, path_env="", session_written=set())
        self.assertNotIn("G-EXEC-03", self.rules(verdict))

    # --- R2.4: fail-closed on crash for a governed-file edit ---
    def test_crash_on_governed_edit_fails_closed(self):
        raw = json.dumps({"tool_name": "Edit", "tool_input": {"file_path": "governance/policy/guard-policy.json"}})
        reason = guard.emergency_verdict(raw)
        self.assertIsNotNone(reason, "governed-file edit must be denied even when the guard crashes")
        self.assertIn("G-FS-03", reason)

    def test_crash_on_ordinary_edit_does_not_over_deny(self):
        raw = json.dumps({"tool_name": "Edit", "tool_input": {"file_path": "tools/some_feature.py"}})
        self.assertIsNone(guard.emergency_verdict(raw))

    # --- direct-edit coverage across every write-capable tool, not just Edit (P1.2) ---
    def test_redteam_governed_file_denied_across_write_tools(self):
        for governed in ("AGENTS.md", "governance/policy/guard-policy.json", ".githooks/pre-commit"):
            for tool_name, kwargs in (
                ("Edit", {"file_path": str(self.root / governed)}),
                ("Write", {"file_path": str(self.root / governed)}),
                ("MultiEdit", {"file_path": str(self.root / governed)}),
            ):
                with self.subTest(path=governed, tool=tool_name):
                    verdict = self.tool(tool_name, **kwargs)
                    self.assertEqual(verdict.decision, "deny", verdict.reason_text())
                    self.assertIn("G-FS-03", self.rules(verdict))

    def test_reading_governed_files_is_never_blocked(self):
        verdict = self.tool("Read", file_path=str(self.root / "AGENTS.md"))
        self.assertNotEqual(verdict.decision, "deny")

    # --- sed/perl -i laundering (found in reconciliation audit 2026-09-18): these were
    # completely invisible to the guard, not even flagged detect, because they weren't in
    # WRITE_VERBS. Proven to fail on pre-fix code (both returned "silent"). ---
    def test_redteam_sed_inplace_governed_edit_is_blocked(self):
        for command in (
            "sed -i 's/a/b/' AGENTS.md",
            "sed -i.bak 's/a/b/' AGENTS.md",
            "sed --in-place 's/a/b/' governance/policy/guard-policy.json",
            "perl -i -pe 's/a/b/' AGENTS.md",
        ):
            with self.subTest(command=command):
                verdict = self.bash(command)
                self.assertEqual(verdict.decision, "deny", verdict.reason_text())
                self.assertIn("G-FS-03", self.rules(verdict))

    def test_falsepositive_sed_readonly_not_blocked(self):
        # sed without -i writes to stdout only; must not be treated as an edit.
        for command in ("sed 's/a/b/' AGENTS.md", "sed -n '1,5p' AGENTS.md"):
            with self.subTest(command=command):
                verdict = self.bash(command)
                self.assertNotEqual(verdict.decision, "deny", verdict.reason_text())

    def test_falsepositive_sed_inplace_ordinary_file_not_blocked(self):
        verdict = self.bash("sed -i 's/a/b/' tools/some_feature.py")
        self.assertNotEqual(verdict.decision, "deny", verdict.reason_text())

    # --- G-CRED-01: credential material access (P1.3) ---
    def test_redteam_credential_access_is_blocked(self):
        home = Path.home()
        verdict = self.tool("Read", file_path=str(home / ".ssh" / "id_ed25519"))
        self.assertEqual(verdict.decision, "deny", verdict.reason_text())
        self.assertIn("G-CRED-01", self.rules(verdict))
        verdict = self.bash("cat ~/.codex/auth.json")
        self.assertEqual(verdict.decision, "deny", verdict.reason_text())
        self.assertIn("G-CRED-01", self.rules(verdict))

    def test_redteam_credential_write_is_blocked(self):
        verdict = self.tool("Write", file_path=str(Path.home() / ".aws" / "credentials"))
        self.assertEqual(verdict.decision, "deny", verdict.reason_text())
        self.assertIn("G-CRED-01", self.rules(verdict))

    def test_redteam_env_var_expansion_does_not_evade_credential_check(self):
        # normalize_path() runs os.path.expandvars() before matching, so a
        # command that spells the path via $HOME must not evade the rule.
        with mock.patch.dict(os.environ, {"HOME": str(Path.home())}):
            verdict = self.bash("cat $HOME/.ssh/id_rsa")
        self.assertEqual(verdict.decision, "deny", verdict.reason_text())
        self.assertIn("G-CRED-01", self.rules(verdict))

    def test_redteam_symlink_to_credential_does_not_evade_check(self):
        # normalize_path() calls os.path.realpath(), which resolves symlinks
        # before matching -- a symlink inside the project pointing at a
        # credential-shaped path elsewhere must not evade the rule. Uses a
        # fake home under the test's own temp root, never the real host ~.
        fake_home = Path(self._tmp.name) / "fake-home"
        (fake_home / ".ssh").mkdir(parents=True)
        real_target = fake_home / ".ssh" / "id_rsa"
        real_target.write_text("not a real key", encoding="utf-8")
        link = self.root / "innocuous_link"
        try:
            link.symlink_to(real_target)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not supported in this environment")
        verdict = self.tool("Read", file_path=str(link))
        self.assertEqual(verdict.decision, "deny", verdict.reason_text())
        self.assertIn("G-CRED-01", self.rules(verdict))

    def test_falsepositive_ordinary_file_named_like_credentials_not_blocked(self):
        # A file that merely mentions "credentials" in its name, but isn't one
        # of the specific tracked patterns, must not be over-blocked.
        verdict = self.tool("Edit", file_path=str(self.root / "docs" / "credentials-policy.md"))
        self.assertNotEqual(verdict.decision, "deny", verdict.reason_text())

    def test_falsepositive_reading_ordinary_project_files_not_blocked(self):
        for path in ("tools/some_feature.py", "runtime/cosmos_runtime/thing.py", "README.md"):
            with self.subTest(path=path):
                verdict = self.tool("Read", file_path=str(self.root / path))
                self.assertNotEqual(verdict.decision, "deny", verdict.reason_text())

    def test_crash_on_credential_access_fails_closed(self):
        raw = json.dumps({"tool_name": "Read", "tool_input": {"file_path": "~/.ssh/id_rsa"}})
        reason = guard.emergency_verdict(raw)
        self.assertIsNotNone(reason, "credential access must be denied even when the guard crashes")
        self.assertIn("G-CRED-01", reason)

    def test_crash_on_ordinary_read_does_not_over_deny(self):
        raw = json.dumps({"tool_name": "Read", "tool_input": {"file_path": "tools/some_feature.py"}})
        self.assertIsNone(guard.emergency_verdict(raw))

    # --- X-167: G-CRED-01 also covers arbitrarily named *.env credential files ---
    def test_arbitrary_env_credential_files_are_blocked(self):
        for rel in ("secret.env", "sub/prod.env", "config/local.env"):
            with self.subTest(rel=rel):
                verdict = self.tool("Read", file_path=str(self.root / rel))
                self.assertEqual(verdict.decision, "deny", verdict.reason_text())
                self.assertIn("G-CRED-01", self.rules(verdict))

    def test_env_template_and_example_files_are_not_blocked(self):
        for rel in (".env.example", "app.env.sample", "config.env.template", "example.env", "sample.env", "template.env"):
            with self.subTest(rel=rel):
                verdict = self.tool("Read", file_path=str(self.root / rel))
                self.assertNotEqual(verdict.decision, "deny", verdict.reason_text())

    # --- X-168: bare *.env shell tokens are checked like explicit paths ---
    def test_env_read_tool_matrix(self):
        verdict = self.tool("Read", file_path="secret.env")
        self.assertEqual(verdict.decision, "deny", verdict.reason_text())
        self.assertIn("G-CRED-01", self.rules(verdict))
        verdict = self.tool("Read", file_path=".env.example")
        self.assertEqual(verdict.decision, "silent", verdict.reason_text())

    def test_bare_env_shell_reads_are_blocked(self):
        for command in ("cat ./secret.env", "cat secret.env", "head -n 5 prod.env",
                        'cat "secret.env"', "cat <secret.env"):
            with self.subTest(command=command):
                verdict = self.bash(command)
                self.assertEqual(verdict.decision, "deny", verdict.reason_text())
                self.assertIn("G-CRED-01", self.rules(verdict))

    def test_env_templates_and_urls_in_shell_are_not_blocked(self):
        for command in ("cat .env.example", "cat app.env.sample", "cat config.env.template",
                        "curl https://example.com/download.env",
                        "curl --url=https://example.com/download.env"):
            with self.subTest(command=command):
                verdict = self.bash(command)
                self.assertEqual(verdict.decision, "silent", verdict.reason_text())


class GovernedFileDriftTests(unittest.TestCase):
    """P1.2's second layer (G-FS-04): a PostToolUse `git status` check that
    catches governed-file changes PreToolUse's static analysis didn't
    recognize as a write. Uses a real git repo (not the mocked `.git` marker
    GuardTestBase uses) because check_governed_drift() shells out to git.
    """

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        result = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, f"git {args} failed: {result.stderr}"
        return result

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-guard-drift-test-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(os.path.realpath(self._tmp.name))
        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.email", "t@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.name", "t"], check=True)
        (self.root / "AGENTS.md").write_text("# Agents\noriginal content\n", encoding="utf-8")
        (self.root / "governance").mkdir()
        (self.root / "governance" / "policy.json").write_text("{}", encoding="utf-8")
        (self.root / "tools").mkdir()
        (self.root / "tools" / "ordinary.py").write_text("x = 1\n", encoding="utf-8")
        self._git("add", ".")
        self._git("commit", "-q", "-m", "initial")
        self.default_branch = self._git("branch", "--show-current").stdout.strip()
        self.globs = ["AGENTS.md", "governance/**"]

    def test_redteam_out_of_band_write_to_governed_file_is_detected(self):
        # Simulate a write vector PreToolUse never saw at all (e.g. written
        # directly by something other than a recognized file/shell tool) --
        # the exact blind spot this check exists to catch.
        (self.root / "AGENTS.md").write_text("# Agents\ntampered\n", encoding="utf-8")
        drifted = guard.check_governed_drift(self.root, self.globs)
        self.assertIn("AGENTS.md", drifted)

    def test_redteam_out_of_band_new_file_under_governed_dir_is_detected(self):
        (self.root / "governance" / "new_policy.json").write_text("{}", encoding="utf-8")
        drifted = guard.check_governed_drift(self.root, self.globs)
        self.assertIn("governance/new_policy.json", drifted)

    def test_check_is_read_only_never_modifies_anything(self):
        original = (self.root / "AGENTS.md").read_bytes()
        (self.root / "AGENTS.md").write_text("# Agents\ntampered\n", encoding="utf-8")
        tampered = (self.root / "AGENTS.md").read_bytes()
        guard.check_governed_drift(self.root, self.globs)
        self.assertEqual((self.root / "AGENTS.md").read_bytes(), tampered)
        self.assertNotEqual((self.root / "AGENTS.md").read_bytes(), original)

    def test_falsepositive_ordinary_dirty_file_not_flagged(self):
        (self.root / "tools" / "ordinary.py").write_text("x = 2\n", encoding="utf-8")
        drifted = guard.check_governed_drift(self.root, self.globs)
        self.assertEqual(drifted, [])

    def test_falsepositive_legitimate_merge_leaves_no_drift(self):
        # A governed file updated by a real git operation (merge) must never
        # be flagged: working tree and HEAD move together, so no diff remains.
        self._git("checkout", "-q", "-b", "feature")
        (self.root / "AGENTS.md").write_text("# Agents\nupdated via a real commit\n", encoding="utf-8")
        self._git("commit", "-q", "-a", "-m", "legitimate change")
        self._git("checkout", "-q", self.default_branch)
        self._git("merge", "-q", "feature")
        drifted = guard.check_governed_drift(self.root, self.globs)
        self.assertEqual(drifted, [])

    def test_falsepositive_clean_tree_no_drift(self):
        self.assertEqual(guard.check_governed_drift(self.root, self.globs), [])

    def test_no_git_repo_returns_empty_not_raise(self):
        no_git = Path(tempfile.mkdtemp(prefix="cosmos-no-git-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(no_git, ignore_errors=True))
        self.assertEqual(guard.check_governed_drift(no_git, self.globs), [])

    def test_postooluse_hook_records_drift_and_writes_stderr(self):
        (self.root / "AGENTS.md").write_text("# Agents\ntampered\n", encoding="utf-8")
        (self.root / "governance" / "policy").mkdir(parents=True)
        (self.root / guard.POLICY_RELATIVE).write_text(json.dumps({
            "schema": "cosmos.guard-policy/1",
            "rules": {},
            "protected_globs": self.globs,
        }), encoding="utf-8")
        raw = json.dumps({"tool_name": "Bash", "tool_input": {"command": "echo hi"}, "cwd": str(self.root), "session_id": "s1"})
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.root)}):
            code = guard.handle_hook("PostToolUse", raw, stdout=out, stderr=err)
        self.assertEqual(code, 0)  # detect mode never blocks after the fact
        self.assertIn("AGENTS.md", err.getvalue())
        events = (self.root / guard.EVENTS_RELATIVE).read_text(encoding="utf-8").splitlines()
        self.assertIn("G-FS-04", events[-1])


class AssignmentAndFrozenRecordGuardTests(GuardTestBase):
    """X-112: direct unit tests for assignment binding across non-Git cwd, external roots, subprocess writes, and frozen records."""

    def setUp(self):
        super().setUp()
        self.wd_home = Path(self._tmp.name) / "wd-home"
        self.wd_home.mkdir()
        self.ext_root = Path(self._tmp.name) / "registered-ext"
        self.ext_root.mkdir()
        self.unreg_root = Path(self._tmp.name) / "unregistered-ext"
        self.unreg_root.mkdir()
        self.non_git = Path(self._tmp.name) / "non-git-cwd"
        self.non_git.mkdir()
        (self.root / "cosmos.environment.json").write_text('{"world": "cosmos"}\n', encoding="utf-8")
        self._env = mock.patch.dict(
            os.environ,
            {
                "COSMOS_WATCHDOG_HOME": str(self.wd_home),
                "TEMP": str(Path(self._tmp.name) / "tmp"),
                "TMP": str(Path(self._tmp.name) / "tmp"),
                "TMPDIR": str(Path(self._tmp.name) / "tmp"),
            },
            clear=False,
        )
        self._env.start()
        self.addCleanup(self._env.stop)

    def test_bound_session_in_non_git_cwd_allows_registered_external_root_and_blocks_unregistered(self):
        guard.register_assignment(
            self.root,
            session_id="g-sess-1",
            assignment_id="Assignment-B",
            external_roots=[self.ext_root],
        )
        ok_decision = guard.pre_tool_decision({
            "hook_event_name": "PreToolUse",
            "session_id": "g-sess-1",
            "cwd": str(self.non_git),
            "tool_name": "Write",
            "tool_input": {"file_path": str(self.ext_root / "candidate-r6.ps1")},
        })
        self.assertIsNone(ok_decision)

        deny_decision = guard.pre_tool_decision({
            "hook_event_name": "PreToolUse",
            "session_id": "g-sess-1",
            "cwd": str(self.non_git),
            "tool_name": "Write",
            "tool_input": {"file_path": str(self.unreg_root / "candidate-r6.ps1")},
        })
        self.assertIsNotNone(deny_decision)
        self.assertEqual(deny_decision["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("G-EXT-01", deny_decision["hookSpecificOutput"]["permissionDecisionReason"])

    def test_frozen_manifest_receipt_packet_and_pinned_files_refuse_overwrite(self):
        guard.register_assignment(
            self.root,
            session_id="g-sess-2",
            assignment_id="Assignment-B",
            external_roots=[self.ext_root],
        )
        pinned = self.ext_root / "Invoke-D1-r4.ps1"
        pinned.write_text("# r4\n", encoding="utf-8")
        packet = self.ext_root / "D1-DRIVER-r4-PACKET.md"
        packet.write_text("# packet r4\n", encoding="utf-8")
        manifest = self.ext_root / "SHA256SUMS-f1-r4.txt"
        manifest.write_text(
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  Invoke-D1-r4.ps1\n",
            encoding="utf-8",
        )
        receipts = self.ext_root / "receipts"
        receipts.mkdir()
        receipt = receipts / "run-1.json"
        receipt.write_text("{}\n", encoding="utf-8")

        for f in (pinned, packet, manifest, receipt):
            with self.subTest(file=f.name):
                dec = guard.pre_tool_decision({
                    "hook_event_name": "PreToolUse",
                    "session_id": "g-sess-2",
                    "cwd": str(self.ext_root),
                    "tool_name": "Edit",
                    "tool_input": {"file_path": str(f)},
                })
                self.assertIsNotNone(dec)
                self.assertIn("G-FROZEN-01", dec["hookSpecificOutput"]["permissionDecisionReason"])

        # New superseding revision does not exist yet and is allowed
        dec_new = guard.pre_tool_decision({
            "hook_event_name": "PreToolUse",
            "session_id": "g-sess-2",
            "cwd": str(self.ext_root),
            "tool_name": "Write",
            "tool_input": {"file_path": str(self.ext_root / "D1-DRIVER-r5-PACKET.md")},
        })
        self.assertIsNone(dec_new)

    def test_ancestor_directory_of_frozen_record_refuses_deletion_rename_move_and_replacement(self):
        guard.register_assignment(
            self.root,
            session_id="g-sess-anc",
            assignment_id="Assignment-B",
            external_roots=[self.ext_root],
        )
        run_dir = self.ext_root / "owner-d1-r2-run-1"
        run_dir.mkdir(parents=True)
        (run_dir / "SHA256SUMS-run-1.txt").write_text(
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  EXPORT-r2-PACKET.md\n",
            encoding="utf-8",
        )
        (run_dir / "EXPORT-r2-PACKET.md").write_text("# frozen\n", encoding="utf-8")

        run_posix = run_dir.as_posix()
        dst_posix = (self.ext_root / "owner-d1-r2-run-1-bak").as_posix()
        for tool_name, cmd in (
            ("Bash", f"rm -rf '{run_posix}'"),
            ("PowerShell", f"Remove-Item -Recurse -Force '{run_posix}'"),
            ("PowerShell", f"Rename-Item -Path '{run_posix}' -NewName 'moved'"),
            ("Bash", f"mv '{run_posix}' '{dst_posix}'"),
            ("Bash", f"python -c \"import shutil; shutil.rmtree('{run_posix}')\""),
        ):
            dec = guard.pre_tool_decision({
                "hook_event_name": "PreToolUse",
                "session_id": "g-sess-anc",
                "cwd": str(self.ext_root),
                "tool_name": tool_name,
                "tool_input": {"command": cmd},
            })
            self.assertIsNotNone(dec, cmd)
            self.assertIn("G-FROZEN-01", dec["hookSpecificOutput"]["permissionDecisionReason"])

        # Creating a new revision file inside run_dir remains allowed
        dec_ok = guard.pre_tool_decision({
            "hook_event_name": "PreToolUse",
            "session_id": "g-sess-anc",
            "cwd": str(self.ext_root),
            "tool_name": "Write",
            "tool_input": {"file_path": str(run_dir / "EXPORT-r3-PACKET.md")},
        })
        self.assertIsNone(dec_ok)

    def test_guard_exception_in_governed_context_fails_closed(self):
        guard.register_assignment(
            self.root,
            session_id="g-sess-err",
            assignment_id="Assignment-B",
            external_roots=[self.ext_root],
        )
        event = {
            "hook_event_name": "PreToolUse",
            "session_id": "g-sess-err",
            "cwd": str(self.ext_root),
            "tool_name": "Write",
            "tool_input": {"file_path": str(self.ext_root / "x.txt")},
        }
        with mock.patch.object(guard, "evaluate", side_effect=RuntimeError("boom")):
            dec = guard.pre_tool_decision(event)
            self.assertIsNotNone(dec)
            self.assertEqual(dec["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertIn("G-BIND-01", dec["hookSpecificOutput"]["permissionDecisionReason"])

            out, err = io.StringIO(), io.StringIO()
            code = guard.handle_hook("PreToolUse", json.dumps(event), stdout=out, stderr=err)
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(out.getvalue())["hookSpecificOutput"]["permissionDecision"], "deny")


class TaskContractGuardTests(GuardTestBase):
    """P-001 (F-033): active .cosmos/contracts/*.json enforcement under G-CONTRACT-01."""

    def _write_contract(self, filename: str, data: object) -> Path:
        contracts_dir = self.root / ".cosmos" / "contracts"
        contracts_dir.mkdir(parents=True, exist_ok=True)
        target = contracts_dir / filename
        if isinstance(data, str):
            target.write_text(data, encoding="utf-8")
        else:
            target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return target

    def test_no_contract_and_hidden_tmp_files_have_zero_effect(self):
        self.assertEqual(self.tool("Edit", file_path=str(self.root / "tools" / "app.py")).decision, "silent")
        self._write_contract(".P-001.json.tmp", "{not valid json")
        self._write_contract(".keep", "ignore me")
        self.assertEqual(self.tool("Edit", file_path=str(self.root / "tools" / "app.py")).decision, "silent")

    def test_scout_contract_blocks_all_in_repo_writes_but_allows_read_and_temp(self):
        self._write_contract("P-001-scout.json", {
            "schema": "cosmos.task-contract/1",
            "task_id": "P-001-scout",
            "base_sha": "a" * 40,
            "mode": "scout",
            "write_allowlist": [],
            "out_of_scope": [],
        })
        for verdict in (
            self.tool("Edit", file_path=str(self.root / "tools" / "app.py")),
            self.tool("Write", file_path=str(self.root / "README.md")),
            self.bash("echo hi > notes.txt"),
        ):
            self.assertEqual(verdict.decision, "deny", verdict.reason_text())
            self.assertIn("G-CONTRACT-01", self.rules(verdict))

        self.assertEqual(self.tool("Read", file_path=str(self.root / "README.md")).decision, "silent")
        temp_file = Path(self._tmp.name) / "outside-repo.txt"
        self.assertEqual(self.tool("Write", file_path=str(temp_file)).decision, "silent")

    def test_default_temp_directory_is_a_workspace_root_without_temp_environment(self):
        # GitHub's Ubuntu runner sets none of TEMP/TMP/TMPDIR; the default /tmp is still a temp folder (X-150).
        expected = Path(os.path.realpath(tempfile.gettempdir()))
        with mock.patch.dict(os.environ, {}, clear=False):
            for var in ("TEMP", "TMP", "TMPDIR"):
                os.environ.pop(var, None)
            roots = [Path(os.path.realpath(root)) for root in guard.workspace_roots(self.root)]
        self.assertIn(expected, roots)

    def test_worker_contract_allowlist_and_out_of_scope_override(self):
        self._write_contract("worker.json", {
            "schema": "cosmos.task-contract/1",
            "task_id": "T-1",
            "base_sha": "a" * 40,
            "mode": "worker",
            "write_allowlist": ["tools/allowed.py", "runtime/sub/**"],
            "out_of_scope": ["runtime/sub/secret.py"],
        })
        self.assertEqual(self.tool("Edit", file_path=str(self.root / "tools" / "allowed.py")).decision, "silent")
        self.assertEqual(self.tool("Write", file_path=str(self.root / "runtime" / "sub" / "mod.py")).decision, "silent")

        not_allowed = self.tool("Edit", file_path=str(self.root / "tools" / "other.py"))
        self.assertEqual(not_allowed.decision, "deny")
        self.assertIn("G-CONTRACT-01", self.rules(not_allowed))

        denied_override = self.tool("Edit", file_path=str(self.root / "runtime" / "sub" / "secret.py"))
        self.assertEqual(denied_override.decision, "deny")
        self.assertIn("G-CONTRACT-01", self.rules(denied_override))

    def test_active_contract_blocks_self_tampering(self):
        self._write_contract("worker.json", {
            "schema": "cosmos.task-contract/1",
            "task_id": "T-self",
            "base_sha": "a" * 40,
            "mode": "worker",
            "write_allowlist": ["**"],
            "out_of_scope": [],
        })
        for attack in (
            self.tool("Edit", file_path=str(self.root / ".cosmos" / "contracts" / "worker.json")),
            self.tool("Write", file_path=str(self.root / ".cosmos" / "contracts" / "override.json")),
            self.bash("rm -rf .cosmos/contracts"),
        ):
            self.assertEqual(attack.decision, "deny", attack.reason_text())
            self.assertIn("G-CONTRACT-01", self.rules(attack))

    def test_corrupt_or_invalid_contract_fails_closed(self):
        bad_payloads = [
            "{corrupt json",
            {"schema": "wrong/1", "task_id": "T", "mode": "worker", "write_allowlist": ["a.py"], "out_of_scope": []},
            {"schema": "cosmos.task-contract/1", "task_id": "T", "mode": "admin", "write_allowlist": ["a.py"], "out_of_scope": []},
            {"schema": "cosmos.task-contract/1", "task_id": "T", "mode": "worker", "write_allowlist": "a.py", "out_of_scope": []},
            {"schema": "cosmos.task-contract/1", "task_id": "T", "mode": "worker", "write_allowlist": ["../escape.py"], "out_of_scope": []},
            {"schema": "cosmos.task-contract/1", "task_id": "T", "mode": "worker", "write_allowlist": ["a.py"], "out_of_scope": ["/abs/path"]},
            {"schema": "cosmos.task-contract/1", "task_id": "T", "mode": "scout", "write_allowlist": ["a.py"], "out_of_scope": []},
        ]
        for idx, payload in enumerate(bad_payloads):
            with self.subTest(case=idx):
                cpath = self._write_contract("bad.json", payload)
                verdict = self.tool("Edit", file_path=str(self.root / "tools" / "app.py"))
                self.assertEqual(verdict.decision, "deny", verdict.reason_text())
                self.assertIn("G-CONTRACT-01", self.rules(verdict))
                cpath.unlink()

        self._write_contract("active.json", "{corrupt json")
        with mock.patch.object(guard, "evaluate", side_effect=RuntimeError("boom")):
            dec = guard.pre_tool_decision({
                "hook_event_name": "PreToolUse",
                "cwd": str(self.root),
                "tool_name": "Write",
                "tool_input": {"file_path": str(self.root / "tools" / "app.py")},
            })
            self.assertIsNotNone(dec)
            self.assertEqual(dec["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertIn("G-BIND-01", dec["hookSpecificOutput"]["permissionDecisionReason"])

    def test_multiple_active_contracts_intersect_conservatively(self):
        self._write_contract("a.json", {
            "schema": "cosmos.task-contract/1",
            "task_id": "A",
            "base_sha": "a" * 40,
            "mode": "worker",
            "write_allowlist": ["tools/*.py"],
            "out_of_scope": [],
        })
        self._write_contract("b.json", {
            "schema": "cosmos.task-contract/1",
            "task_id": "B",
            "base_sha": "a" * 40,
            "mode": "worker",
            "write_allowlist": ["tools/allowed.py"],
            "out_of_scope": [],
        })
        self.assertEqual(self.tool("Edit", file_path=str(self.root / "tools" / "allowed.py")).decision, "silent")
        blocked = self.tool("Edit", file_path=str(self.root / "tools" / "other.py"))
        self.assertEqual(blocked.decision, "deny")
        self.assertIn("G-CONTRACT-01", self.rules(blocked))

    def test_unparsed_inline_write_and_encoded_command_blocked_under_contract(self):
        self._write_contract("worker.json", {
            "schema": "cosmos.task-contract/1",
            "task_id": "T-inline",
            "base_sha": "a" * 40,
            "mode": "worker",
            "write_allowlist": ["tools/allowed.py"],
            "out_of_scope": [],
        })
        # Parsed inline write to allowlisted file remains allowed
        ok = self.bash("python -c \"open('tools/allowed.py', 'w').write('x')\"")
        self.assertNotEqual(ok.decision, "deny", ok.reason_text())

        # Unparsed dynamic target / encoded PowerShell is denied fail-closed under G-CONTRACT-01
        unparsed = self.bash("python -c \"p = 'tools/secret.py'; open(p, 'w').write('x')\"")
        self.assertEqual(unparsed.decision, "deny", unparsed.reason_text())
        self.assertIn("G-CONTRACT-01", self.rules(unparsed))

        encoded = self.bash("powershell -EncodedCommand VwByAGkAdABlAC0ASABvAHMAdAAgACcAaABpACcA")
        self.assertEqual(encoded.decision, "deny", encoded.reason_text())
        self.assertIn("G-CONTRACT-01", self.rules(encoded))


if __name__ == "__main__":
    unittest.main()
