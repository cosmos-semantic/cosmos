"""X-162: one per-repository merge policy, enforced by the Guard and shown in every binding.

The contract under test:

* ``.cosmos/policy.json`` defaults to ``manual`` (never a surprise lockdown), and the CLI
  round-trips ``manual`` / ``pr_only`` / ``gate`` while preserving an existing policy.
* ``G-MERGE-01`` refuses ``gh pr merge``, a push to a protected branch, and ``git merge`` on a
  protected branch under ``pr_only`` and ``gate`` -- with the exact operator-facing message --
  and never blocks the ordinary read-only or feature-branch commands.
* Every refusal lands in the unified receipt ledger as ``guard.blocked``.
* Per-turn continuity, SessionStart, and the MCP binding carry the active directive.
* A scout ``verify_contract`` ignores ``.cosmos/policy.json`` as Cosmos's own store.
"""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from tools import cosmos_proc as subprocess

from tools import cosmos
from tools import cosmos_bind as binder
from tools import cosmos_guard as guard
from tools import cosmos_packet as packet
from tools import cosmos_policy as policy_store
from tools import cosmos_receipts as receipts
from tools import cosmos_session_start as session

GATE_MESSAGE = ("Blocked by merge_policy=gate: this repository uses an automated merge gate. "
                "Push your feature branch/PR and let the gate merge.")
PR_ONLY_MESSAGE = ("Blocked by merge_policy=pr_only: push your feature branch and open or update a pull request "
                   "for review instead of merging directly.")


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), "-c", "user.email=t@example.invalid", "-c", "user.name=t",
                           *args], capture_output=True, text=True, timeout=60)


def _make_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q", "-b", "main")
    (root / "README.md").write_text("# test project\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "initial")
    return root


def _decision(root: Path, command: str) -> dict | None:
    return guard.pre_tool_decision({
        "hook_event_name": "PreToolUse", "session_id": "s-merge-policy", "cwd": str(root),
        "tool_name": "Bash", "tool_input": {"command": command},
    })


class PolicyStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-merge-policy-store-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_default_is_manual_when_no_policy_exists(self) -> None:
        active = policy_store.read_repo_policy(self.root)
        self.assertEqual(active["merge_policy"], "manual")
        self.assertEqual(active["protected_branches"], ["main", "master"])
        self.assertEqual(active["schema"], policy_store.SCHEMA)
        self.assertIsNone(active["updated_at"])
        self.assertEqual(
            policy_store.merge_policy_directive(active),
            "Merge policy: manual - run cosmos packet verify; merge only after verification passes "
            "or the owner approves.",
        )
        self.assertFalse((self.root / ".cosmos" / "policy.json").exists(), "reading must never create the store")

    def test_every_directive_is_ascii_for_windows_consoles(self) -> None:
        """X-163: CP1252 terminals must never print a replacement character."""
        for mode in policy_store.VALID_MERGE_POLICIES:
            directive = policy_store.merge_policy_directive({"merge_policy": mode})
            directive.encode("ascii")
            self.assertNotIn("\u2014", directive)
            self.assertIn("Merge policy:", directive)

    def test_write_read_roundtrip_and_branch_preservation(self) -> None:
        written = policy_store.write_repo_policy(self.root, "gate")
        self.assertEqual(written["merge_policy"], "gate")
        self.assertIsNotNone(written["updated_at"])
        stored = json.loads((self.root / ".cosmos" / "policy.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["schema"], "cosmos.repo-policy/1")
        self.assertEqual(stored["merge_policy"], "gate")

        # Changing the mode keeps the branches already configured.
        updated = policy_store.write_repo_policy(self.root, "pr_only")
        self.assertEqual(updated["protected_branches"], ["main", "master"])
        self.assertEqual(policy_store.read_repo_policy(self.root)["merge_policy"], "pr_only")
        self.assertIn("Merge policy: pr_only", policy_store.merge_policy_directive(updated))

    def test_invalid_file_degrades_to_manual(self) -> None:
        policy_path = self.root / ".cosmos" / "policy.json"
        policy_path.parent.mkdir(parents=True)
        policy_path.write_text("{not json", encoding="utf-8")
        self.assertEqual(policy_store.read_repo_policy(self.root)["merge_policy"], "manual")
        policy_path.write_text(json.dumps({"merge_policy": "anything-goes"}), encoding="utf-8")
        self.assertEqual(policy_store.read_repo_policy(self.root)["merge_policy"], "manual")

    def test_write_rejects_an_unknown_mode(self) -> None:
        with self.assertRaises(ValueError):
            policy_store.write_repo_policy(self.root, "yolo")
        self.assertFalse((self.root / ".cosmos" / "policy.json").exists())

    def test_find_repo_policy_root_walks_up_from_a_subdirectory(self) -> None:
        policy_store.write_repo_policy(self.root, "gate")
        nested = self.root / "src" / "deep"
        nested.mkdir(parents=True)
        self.assertEqual(policy_store.find_repo_policy_root(nested), self.root.resolve())
        with tempfile.TemporaryDirectory(prefix="cosmos-merge-policy-none-") as other:
            self.assertIsNone(policy_store.find_repo_policy_root(other))


class PolicyCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-merge-policy-cli-")
        self.addCleanup(self._tmp.cleanup)
        self.root = _make_repo(Path(self._tmp.name) / "project")

    def _run(self, argv: list[str]) -> str:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            self.assertEqual(cosmos.cmd_policy(argv), 0)
        return buffer.getvalue()

    def test_show_defaults_to_manual_and_prints_the_directive(self) -> None:
        text = self._run(["show", str(self.root)])
        self.assertIn("merge_policy: manual", text)
        self.assertIn("protected_branches: main, master", text)
        self.assertIn("Merge policy: manual", text)

    def test_policy_shorthand_and_json(self) -> None:
        text = self._run([str(self.root), "--json"])
        payload = json.loads(text)
        self.assertEqual(payload["merge_policy"], "manual")
        self.assertIn("directive", payload)

    def test_merge_sets_the_policy_and_show_reads_it_back(self) -> None:
        text = self._run(["merge", "gate", str(self.root)])
        self.assertIn("merge_policy: gate", text)
        stored = json.loads((self.root / ".cosmos" / "policy.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["merge_policy"], "gate")
        self.assertEqual(json.loads(self._run(["show", str(self.root), "--json"]))["merge_policy"], "gate")

    def test_init_writes_preserves_and_defaults_the_policy(self) -> None:
        bootstrap = {"environment_id": "cosmos:environment:developer:test", "first_read_path": "README.md"}
        retired = {"removed": [], "deleted_committed": [], "hooks_path_unset": False, "kept_user_files": []}
        with mock.patch.object(cosmos, "bootstrap_developer_project", return_value=bootstrap), \
             mock.patch.object(cosmos, "_init_retrieval_index", return_value="index built"), \
             mock.patch.object(cosmos, "retire_cosmos_hooks", return_value=retired), \
             mock.patch.object(cosmos, "git_hooks_state", return_value={"message": "no hooks"}):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cosmos.cmd_init(self.root, merge_policy="gate"), 0)
            self.assertEqual(policy_store.read_repo_policy(self.root)["merge_policy"], "gate")

            # Omitting --merge-policy preserves the configured policy.
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cosmos.cmd_init(self.root), 0)
            self.assertEqual(policy_store.read_repo_policy(self.root)["merge_policy"], "gate")

            # A project with no policy file starts at the safe historical default.
            fresh = _make_repo(Path(self._tmp.name) / "fresh")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cosmos.cmd_init(fresh), 0)
            self.assertEqual(policy_store.read_repo_policy(fresh)["merge_policy"], "manual")


class GuardMergePolicyTests(unittest.TestCase):
    BLOCKED = [
        "gh pr merge 12",
        "gh pr merge --squash 12",
        "gh pr merge 12 --admin",
        "gh pr merge --auto 12",
        "cd . && gh pr merge 12",
        "git push origin main",
        "git push origin HEAD:main",
        "git push --force origin main",
        "git push origin refs/heads/main",
        "git push origin +main:main",
        "git push origin :main",
        "git push main",
        "git push",
        "git push origin",
        "git merge feature",
        "git merge --no-ff feature",
        "git checkout main && git merge feature",
        "git switch main && git merge feature",
    ]
    ALLOWED = [
        "gh pr view 12",
        "gh pr checks 12",
        "gh pr create --title x --body y",
        "git push origin feat/my-branch",
        "git push origin HEAD:feat/my-branch",
        "git push --tags",
        "git push --delete origin feat/old-branch",
        "git merge-base main HEAD",
        "git log --merges",
        "git rev-list --no-merges",
        "git branch --merged",
        "git log --oneline --grep merge",
        'git commit -m "Fix merge policy"',
        'echo "git merge main"',
        "git merge --abort",
    ]

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-merge-policy-guard-")
        self.addCleanup(self._tmp.cleanup)
        self.root = _make_repo(Path(self._tmp.name) / "project")

    def _assert_blocked(self, command: str, message: str) -> None:
        decision = _decision(self.root, command)
        self.assertIsNotNone(decision, command)
        reason = decision["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn(message, reason)
        self.assertIn("G-MERGE-01", reason)

    def test_gate_blocks_every_direct_merge_route(self) -> None:
        policy_store.write_repo_policy(self.root, "gate")
        for command in self.BLOCKED:
            with self.subTest(command=command):
                self._assert_blocked(command, GATE_MESSAGE)

    def test_pr_only_blocks_with_its_own_message(self) -> None:
        policy_store.write_repo_policy(self.root, "pr_only")
        for command in self.BLOCKED:
            with self.subTest(command=command):
                self._assert_blocked(command, PR_ONLY_MESSAGE)

    def test_manual_never_blocks_merges(self) -> None:
        policy_store.write_repo_policy(self.root, "manual")
        for command in self.BLOCKED:
            with self.subTest(command=command):
                self.assertIsNone(_decision(self.root, command), command)

    def test_zero_false_positives(self) -> None:
        policy_store.write_repo_policy(self.root, "gate")
        for command in self.ALLOWED:
            with self.subTest(command=command):
                self.assertIsNone(_decision(self.root, command), command)

    def test_bare_push_allows_a_feature_branch_and_blocks_the_protected_branch(self) -> None:
        policy_store.write_repo_policy(self.root, "gate")
        self.assertEqual(_git(self.root, "checkout", "-q", "-b", "feat/safe").returncode, 0)
        self.assertIsNone(_decision(self.root, "git push origin"), "a bare push of a feature branch is allowed")
        self.assertIsNone(_decision(self.root, "git merge feature"), "a merge on a feature branch is allowed")
        self.assertEqual(_git(self.root, "checkout", "-q", "main").returncode, 0)
        self._assert_blocked("git push origin", GATE_MESSAGE)

    def test_every_block_emits_a_scrubbed_receipt(self) -> None:
        policy_store.write_repo_policy(self.root, "gate")
        self._assert_blocked("git push origin main", GATE_MESSAGE)
        loaded = receipts.load_receipts(self.root, kind="guard.blocked")
        self.assertEqual(len(loaded["receipts"]), 1)
        row = loaded["receipts"][0]
        self.assertEqual(row["kind"], "guard.blocked")
        self.assertIn("G-MERGE-01", row["details"]["rules"])
        self.assertEqual(row["details"]["decision"], "deny")
        self.assertEqual(row["session_id"], "s-merge-policy")

    def test_the_merge_rule_cannot_be_weakened_by_a_policy_file(self) -> None:
        policy_dir = self.root / "governance" / "policy"
        policy_dir.mkdir(parents=True)
        (policy_dir / "guard-policy.json").write_text(json.dumps({
            "schema": "cosmos.guard-policy/1",
            "rules": {"G-MERGE-01": {"mode": "off"}},
        }), encoding="utf-8")
        self.assertEqual(guard.load_policy(self.root).mode("G-MERGE-01"), "block")


class BindingSurfacesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-merge-policy-binding-")
        self.addCleanup(self._tmp.cleanup)
        self.root = _make_repo(Path(self._tmp.name) / "project")
        policy_store.write_repo_policy(self.root, "gate")
        self.directive = policy_store.merge_policy_directive(policy_store.read_repo_policy(self.root))

    def test_continuity_anchor_carries_the_directive_and_state(self) -> None:
        text, state = session.continuity_anchor(self.root)
        self.assertIn(self.directive, text)
        self.assertEqual(state["merge_policy"], "gate")

    def test_continuity_hook_carries_the_directive(self) -> None:
        output = json.loads(session.handle_continuity_hook(self.root, json.dumps({"session_id": "s-bind"})))
        self.assertIn(self.directive, output["hookSpecificOutput"]["additionalContext"])

    def test_session_start_envelope_carries_the_directive(self) -> None:
        envelope = session.binding_envelope(self.root)
        self.assertEqual(envelope["merge_policy"]["merge_policy"], "gate")
        self.assertIn(self.directive, session.render_envelope(envelope))
        self.assertIn(self.directive, session.bind("test-adapter", self.root)["text"])

    def test_session_start_render_carries_the_directive(self) -> None:
        self.assertIn(self.directive, session.render(session.collect(self.root), "test"))

    def test_mcp_bind_texts_carry_the_directive(self) -> None:
        self.assertIn(self.directive, binder.project_text(self.root))
        summary = binder.project_summary(self.root)
        self.assertEqual(summary["merge_policy"], "gate")
        self.assertEqual(summary["merge_policy_directive"], self.directive)


class ContractExemptionTests(unittest.TestCase):
    def test_verify_contract_ignores_the_policy_store(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cosmos-merge-policy-contract-") as tmp:
            root = _make_repo(Path(tmp) / "project")
            head = _git(root, "rev-parse", "HEAD").stdout.strip()
            packet.create_contract(root, task_id="X-162", mode="scout", base_sha=head)
            policy_store.write_repo_policy(root, "gate")
            self.assertTrue((root / ".cosmos" / "policy.json").is_file())
            report = packet.verify_contract(root, root / ".cosmos" / "contracts" / "X-162.json")
            self.assertEqual(report["verdict"], "PASS", report.get("unverified_deviations"))
            self.assertEqual(report["unauthorized_files"], [])


if __name__ == "__main__":
    unittest.main()
