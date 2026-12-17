"""LC0.4 regression guards: plan-before-code cannot be bypassed.

Proves the required negative/positive matrix over the three real choke points,
all dispatching the ONE deterministic rule
``tools.cosmos_obligations.plan_binding_violation``:

* commit-msg gate (``cosmos_enforce.dispatch("commit-msg")``): an
  implementation change without an active committed plan, without a
  work-unit, with an uncommitted or unregistered plan, or with a stale,
  cancelled, or unrelated work-unit is denied; a valid active plan plus
  work-unit is allowed; documentation-only and governed non-implementation
  changes keep the pre-existing Work-Unit-trailer policy; merge commits
  follow the governed merge path.
* push gate (``cosmos_enforce.check_plan_binding_push``): a locally bypassed
  (hooks disabled / ``--no-verify``) unplanned implementation commit is
  rejected over the pushed range - CI event ranges (pull_request, push
  before-sha, all-zero new branch) and the local ``HEAD --not
  --remotes=origin`` range - a range that cannot be determined fails closed,
  clean merges pass via the combined diff, and conflict-resolution content
  in a merge commit is still denied.
* execution-effect boundary (``AuthorizationGateway.authorize_effect``): an
  implementation effect without binding is denied with a durable
  ``plan_before_code:`` decision *before* any adapter can mutate (proven at
  engine level: the mutation handler never runs and the file never
  appears), with a valid binding it is allowed, documentation targets and
  non-repository actions are unaffected, and a gateway without a repository
  root fails closed.
"""
from __future__ import annotations

import json
import os
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import cosmos_enforce as enforce
from tools import cosmos_obligations as obl

from runtime.cosmos_runtime import (
    ActionRequest,
    ActorRequest,
    ActorResponse,
    AdapterRegistry,
    AdapterResult,
    AuthorizationBlocked,
    AuthorizationGateway,
    DeterministicActorAdapter,
    ExecutionEngine,
    ModelProfile,
    ObjectiveRequest,
    RuntimeConfig,
    build_services,
)
from runtime.cosmos_runtime.model import ExecutionState


ROOT = Path(__file__).resolve().parents[2]
GRAPH_PATH = ROOT / "fixtures" / "developer" / "graph.json"

ACTOR = "cosmos:actor:lc04"
AUTH = "cosmos:01990000-0002-7000-8000-000000000003"
RESOURCE = "repo:test"
TOOL = "tool:echo"
PLAN = "docs/plans/TEST-MASTER.md"
PROGRAM_PLAN = "docs/plans/TEST-PROGRAM.md"
GHOST_PLAN = "docs/plans/GHOST.md"        # committed, never registered
FUTURE_PLAN = "docs/plans/FUTURE-PLAN.md"  # registered, never committed


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    return proc.stdout.strip()


def try_git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, encoding="utf-8",
    )


def make_repo(root: Path) -> Path:
    """Governed fixture repository: registered plans, chain-valid ledger, committed.

    Hooks are pointed at a nonexistent directory so fixture commits exercise
    exactly what the tests stage here; the real hook wiring is the product of
    the gates under test, not of this fixture. An unplanned commit that the
    local hook would have denied is created deliberately in the push tests to
    model a local bypass for the remote gate to reject.
    """
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "cosmos-test@example.invalid")
    git(root, "config", "user.name", "Cosmos LC0.4 Tests")
    git(root, "config", "commit.gpgsign", "false")
    git(root, "config", "core.hooksPath", ".lc04-hooks-disabled")
    plans = root / "docs" / "plans"
    plans.mkdir(parents=True, exist_ok=True)
    (root / PLAN).write_text(
        "# TEST-MASTER\n\nCanonical fixture plan for LC0.4 proofs.\n", encoding="utf-8",
    )
    (root / PROGRAM_PLAN).write_text(
        "# TEST-PROGRAM\n\n| id | statement |\n| --- | --- |\n| P1 | fixture unit |\n",
        encoding="utf-8",
    )
    (root / GHOST_PLAN).write_text(
        "# GHOST\n\nCommitted but never registered in sources.json.\n", encoding="utf-8",
    )
    governance = root / "governance" / "obligations"
    governance.mkdir(parents=True, exist_ok=True)
    policy_dir = root / "governance" / "policy"
    policy_dir.mkdir(parents=True, exist_ok=True)
    (policy_dir / "scope-freeze.json").write_text(json.dumps({
        "schema": "cosmos.scope-freeze/1",
        "freeze": {"active": True},
        # Both fixture plans are programme work in the LC0.4 universe
        # (governed cross-namespace identity, cf. the real LC4.7 alias); the
        # LC0.5 suite models out-of-scope plans explicitly in its own fixture.
        "programme_plans": [PLAN, PROGRAM_PLAN],
        "repair_exceptions": [],
    }, indent=2) + "\n", encoding="utf-8")
    (governance / "sources.json").write_text(json.dumps({
        "schema": "cosmos.obligation-sources/1",
        "description": "LC0.4 fixture registry (test-only).",
        "sources": [
            {"namespace": "LAUNCH", "path": PLAN, "extractors": ["work-unit-bullet"]},
            {
                "namespace": "PROGRAM",
                "path": PROGRAM_PLAN,
                "extractors": ["work-unit-table"],
                "aliases": {"AL1": "OBL-PROGRAM-P1"},
            },
            {"namespace": "LAUNCH", "path": FUTURE_PLAN, "extractors": ["work-unit-bullet"]},
        ],
    }, indent=2) + "\n", encoding="utf-8")
    obl._append_events(root, [
        {"event": "OPENED", "ts": "2026-09-23T00:00:00Z", "obligation_id": "OBL-LAUNCH-L1",
         "namespace": "LAUNCH", "local_id": "L1", "kind": "work-unit"},
        {"event": "OPENED", "ts": "2026-09-23T00:00:01Z", "obligation_id": "OBL-PROGRAM-P1",
         "namespace": "PROGRAM", "local_id": "P1", "kind": "work-unit"},
        {"event": "OPENED", "ts": "2026-09-23T00:00:02Z", "obligation_id": "OBL-LAUNCH-C1",
         "namespace": "LAUNCH", "local_id": "C1", "kind": "work-unit"},
        {"event": "CANCELLED", "ts": "2026-09-23T00:00:03Z", "obligation_id": "OBL-LAUNCH-C1",
         "evidence": {"decision": "fixture cancellation"}},
    ])
    git(root, "add", "-A")
    git(root, "commit", "-m", "chore: LC0.4 fixture repository")
    return root


def add_origin(repo: Path, origin: Path) -> None:
    origin.mkdir(parents=True, exist_ok=True)
    git(origin, "init", "--bare")
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-u", "origin", "main")


class LC04FixtureCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = make_repo(Path(self._tmp.name) / "repo")

    def tearDown(self):
        self._tmp.cleanup()

    def stage(self, files: dict[str, str]) -> None:
        for rel, content in files.items():
            target = self.root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        git(self.root, "add", "--", *files)

    def commit(self, files: dict[str, str], message: str) -> str:
        self.stage(files)
        git(self.root, "commit", "-m", message)
        return git(self.root, "rev-parse", "HEAD")

    @staticmethod
    def plan_check(report: dict) -> dict:
        return next(c for c in report["checks"] if c["name"] == "plan-binding")

    @staticmethod
    def trailer_check(report: dict) -> dict:
        return next(c for c in report["checks"] if c["name"] == "work-unit-trailer")

    @staticmethod
    def neutral_ci_env():
        """Pin CI event context so the local range path is deterministic even when
        the suite itself runs inside GitHub Actions."""
        return patch.dict(os.environ, {
            "GITHUB_EVENT_NAME": "lc04-test",
            "GITHUB_BASE_REF": "",
            "GITHUB_EVENT_BEFORE": "",
        })


class PathClassificationTests(unittest.TestCase):
    def test_implementation_paths_require_binding(self):
        for path in (
            "tools/x.py",
            "runtime/cosmos_runtime/authorization.py",
            ".github/workflows/ci.yml",
            "scripts/build.sh",
            "",  # unclassifiable: fail closed into the binding requirement
            "C:/repo/tools/x.py",
            "/srv/app/tools/x.py",
        ):
            with self.subTest(path=path):
                self.assertTrue(obl.is_implementation_path(path))

    def test_documentation_and_governed_paths_keep_existing_policy(self):
        for path in (
            "docs/note.md",
            "tools/README.md",
            "governance/policy.yaml",
            "governance/obligations/sources.json",
            ".cosmos/state.json",
            "spec/design.yaml",
            "research/findings.txt",
        ):
            with self.subTest(path=path):
                self.assertFalse(obl.is_implementation_path(path))

    def test_paths_resolving_outside_the_repository_are_the_adapter_boundary(self):
        for path in ("../outside.txt", "..\\outside.txt", "tools/../../etc/passwd"):
            with self.subTest(path=path):
                self.assertFalse(obl.is_implementation_path(path))


class CommitMsgPlanBindingTests(LC04FixtureCase):
    def dispatch(self, message: str, files: dict[str, str]) -> dict:
        self.stage(files)
        return enforce.dispatch("commit-msg", self.root, message=message)

    def test_n1_implementation_without_plan_trailer_is_denied(self):
        report = self.dispatch("add tool\n\nWork-Unit: L1\n", {"tools/new_tool.py": "x = 1\n"})
        plan = self.plan_check(report)
        self.assertFalse(plan["ok"])
        self.assertIn("no active committed plan", plan["detail"])
        self.assertTrue(self.trailer_check(report)["ok"])
        self.assertFalse(report["ok"])

    def test_n2_plan_without_work_unit_is_denied(self):
        report = self.dispatch(f"add tool\n\nPlan: {PLAN}\n", {"tools/new_tool.py": "x = 1\n"})
        plan = self.plan_check(report)
        self.assertFalse(plan["ok"])
        self.assertIn("declares no work-unit ID", plan["detail"])
        self.assertFalse(self.trailer_check(report)["ok"])
        self.assertFalse(report["ok"])

    def test_n3_registered_plan_not_committed_is_denied(self):
        (self.root / FUTURE_PLAN).write_text("# FUTURE\n\nNot committed yet.\n", encoding="utf-8")
        report = self.dispatch(
            f"add tool\n\nPlan: {FUTURE_PLAN}\nWork-Unit: L1\n",
            {"tools/new_tool.py": "x = 1\n"},
        )
        plan = self.plan_check(report)
        self.assertFalse(plan["ok"])
        self.assertIn("not committed at HEAD", plan["detail"])

    def test_n3b_committed_but_unregistered_plan_is_denied(self):
        report = self.dispatch(
            f"add tool\n\nPlan: {GHOST_PLAN}\nWork-Unit: L1\n",
            {"tools/new_tool.py": "x = 1\n"},
        )
        plan = self.plan_check(report)
        self.assertFalse(plan["ok"])
        self.assertIn("not an active registered plan", plan["detail"])

    def test_n4_stale_work_unit_is_denied(self):
        report = self.dispatch(
            f"add tool\n\nPlan: {PLAN}\nWork-Unit: NOPE9\n",
            {"tools/new_tool.py": "x = 1\n"},
        )
        plan = self.plan_check(report)
        self.assertFalse(plan["ok"])
        self.assertIn("stale or nonexistent", plan["detail"])

    def test_n5_unrelated_work_unit_namespace_is_denied(self):
        report = self.dispatch(
            f"add tool\n\nPlan: {PLAN}\nWork-Unit: P1\n",
            {"tools/new_tool.py": "x = 1\n"},
        )
        plan = self.plan_check(report)
        self.assertFalse(plan["ok"])
        self.assertIn("unrelated", plan["detail"])
        self.assertIn("plan namespace LAUNCH", plan["detail"])

    def test_n5b_cancelled_work_unit_is_denied(self):
        report = self.dispatch(
            f"add tool\n\nPlan: {PLAN}\nWork-Unit: C1\n",
            {"tools/new_tool.py": "x = 1\n"},
        )
        plan = self.plan_check(report)
        self.assertFalse(plan["ok"])
        self.assertIn("CANCELLED", plan["detail"])

    def test_n5c_alias_declared_on_another_plan_is_unrelated(self):
        report = self.dispatch(
            f"add tool\n\nPlan: {PLAN}\nWork-Unit: AL1\n",
            {"tools/new_tool.py": "x = 1\n"},
        )
        plan = self.plan_check(report)
        self.assertFalse(plan["ok"])
        self.assertIn("unrelated", plan["detail"])
        self.assertIn(PROGRAM_PLAN, plan["detail"])

    def test_p1_valid_committed_plan_and_work_unit_is_allowed(self):
        report = self.dispatch(
            f"add tool\n\nPlan: {PLAN}\nWork-Unit: L1\n",
            {"tools/new_tool.py": "x = 1\n"},
        )
        plan = self.plan_check(report)
        self.assertTrue(plan["ok"], plan["detail"])
        self.assertIn("bound to active committed plan", plan["detail"])
        self.assertTrue(report["ok"])

    def test_p2_plan_source_governed_alias_binds_cross_namespace(self):
        report = self.dispatch(
            f"add tool\n\nPlan: {PROGRAM_PLAN}\nWork-Unit: AL1\n",
            {"tools/new_tool.py": "x = 1\n"},
        )
        plan = self.plan_check(report)
        self.assertTrue(plan["ok"], plan["detail"])
        self.assertTrue(report["ok"])

    def test_p3_mixed_docs_and_implementation_change_requires_binding(self):
        report = self.dispatch(
            "docs and tool\n\nWork-Unit: L1\n",
            {"docs/note.md": "note\n", "tools/new_tool.py": "x = 1\n"},
        )
        plan = self.plan_check(report)
        self.assertFalse(plan["ok"])
        self.assertIn("no active committed plan", plan["detail"])

    def test_p4_documentation_only_change_is_not_blocked_as_code(self):
        report = self.dispatch("docs: note\n\nWork-Unit: L1\n", {"docs/note.md": "note\n"})
        plan = self.plan_check(report)
        self.assertTrue(plan["ok"], plan["detail"])
        self.assertIn("non-implementation", plan["detail"])
        self.assertTrue(report["ok"])

    def test_p4b_documentation_only_change_still_fails_existing_trailer_policy(self):
        report = self.dispatch("docs: note\n", {"docs/note.md": "note\n"})
        plan = self.plan_check(report)
        self.assertTrue(plan["ok"], plan["detail"])
        self.assertIn("non-implementation", plan["detail"])
        trailer = self.trailer_check(report)
        self.assertFalse(trailer["ok"])
        self.assertEqual(
            trailer["detail"],
            "missing 'Work-Unit: <id>' trailer (required to attribute the commit)",
        )
        self.assertFalse(report["ok"])

    def test_p5_governed_registry_change_keeps_existing_policy(self):
        report = self.dispatch(
            "governance: policy\n\nWork-Unit: L1\n",
            {"governance/policy.yaml": "rule: on\n"},
        )
        plan = self.plan_check(report)
        self.assertTrue(plan["ok"], plan["detail"])
        self.assertIn("non-implementation", plan["detail"])
        self.assertTrue(report["ok"])

    def test_m2_merge_state_skips_the_commit_msg_plan_gate(self):
        git(self.root, "checkout", "-b", "feature")
        self.commit(
            {"tools/feature.py": "f = 1\n"},
            f"feature\n\nPlan: {PLAN}\nWork-Unit: L1\n",
        )
        git(self.root, "checkout", "main")
        merged = try_git(self.root, "merge", "--no-ff", "--no-commit", "feature")
        self.assertEqual(merged.returncode, 0, merged.stderr)
        self.assertTrue((self.root / ".git" / "MERGE_HEAD").exists())
        report = enforce.dispatch("commit-msg", self.root, message="Merge branch 'feature'\n")
        plan = self.plan_check(report)
        self.assertTrue(plan["ok"], plan["detail"])
        self.assertIn("merge commit", plan["detail"])
        git(self.root, "merge", "--abort")


class PushPlanBindingTests(LC04FixtureCase):
    def setUp(self):
        super().setUp()
        self.origin = Path(self._tmp.name) / "origin.git"
        add_origin(self.root, self.origin)

    def push_gate(self) -> tuple[bool, str, str]:
        return enforce.check_plan_binding_push(self.root)

    def test_local_range_denies_bypassed_unplanned_implementation_commit(self):
        # Hooks are disabled in this fixture: the local commit-msg gate was
        # bypassed exactly like `git commit --no-verify`. The push gate is the
        # independent remote-boundary check that must still deny it.
        sha = self.commit({"tools/sneaky.py": "x = 1\n"}, "sneaky unplanned change")
        with self.neutral_ci_env():
            ok, name, detail = self.push_gate()
        self.assertEqual(name, "plan-binding")
        self.assertFalse(ok)
        self.assertIn("local range", detail)
        self.assertIn(sha[:12], detail)
        self.assertIn("no active committed plan", detail)

    def test_local_range_allows_bound_implementation_commit(self):
        self.commit(
            {"tools/bound.py": "x = 1\n"},
            f"add bound\n\nPlan: {PLAN}\nWork-Unit: L1\n",
        )
        with self.neutral_ci_env():
            ok, _, detail = self.push_gate()
        self.assertTrue(ok, detail)
        self.assertIn("local range", detail)
        self.assertIn("1 commit(s) validated", detail)

    def test_local_range_allows_bound_implementation_plus_unbound_docs_commit(self):
        self.commit(
            {"tools/bound.py": "x = 1\n"},
            f"add bound\n\nPlan: {PLAN}\nWork-Unit: L1\n",
        )
        self.commit({"docs/note.md": "note\n"}, "docs: note")
        with self.neutral_ci_env():
            ok, _, detail = self.push_gate()
        self.assertTrue(ok, detail)
        self.assertIn("2 commit(s) validated", detail)

    def test_local_range_with_no_new_commits_passes_vacuously(self):
        with self.neutral_ci_env():
            ok, _, detail = self.push_gate()
        self.assertTrue(ok)
        self.assertIn("no new commits to validate", detail)

    def test_ci_pull_request_range_denies_unplanned_commit(self):
        self.commit({"tools/sneaky.py": "x = 1\n"}, "sneaky unplanned change")
        with patch.dict(os.environ, {
            "GITHUB_EVENT_NAME": "pull_request",
            "GITHUB_BASE_REF": "main",
            "GITHUB_EVENT_BEFORE": "",
        }):
            ok, _, detail = self.push_gate()
        self.assertFalse(ok)
        self.assertIn("pull-request range origin/main..HEAD", detail)
        self.assertIn("no active committed plan", detail)

    def test_ci_push_event_range_denies_unplanned_commit(self):
        before = git(self.root, "rev-parse", "HEAD")
        self.commit({"tools/sneaky.py": "x = 1\n"}, "sneaky unplanned change")
        with patch.dict(os.environ, {
            "GITHUB_EVENT_NAME": "push",
            "GITHUB_BASE_REF": "",
            "GITHUB_EVENT_BEFORE": before,
        }):
            ok, _, detail = self.push_gate()
        self.assertFalse(ok)
        self.assertIn(f"push range {before[:12]}..HEAD", detail)
        self.assertIn("no active committed plan", detail)

    def test_ci_new_branch_all_zero_before_sha_falls_back_to_origin_main(self):
        self.commit({"tools/sneaky.py": "x = 1\n"}, "sneaky unplanned change")
        with patch.dict(os.environ, {
            "GITHUB_EVENT_NAME": "push",
            "GITHUB_BASE_REF": "",
            "GITHUB_EVENT_BEFORE": "0" * 40,
        }):
            ok, _, detail = self.push_gate()
        self.assertFalse(ok)
        self.assertIn("new-branch push range origin/main..HEAD", detail)
        self.assertIn("no active committed plan", detail)

    def test_undeterminable_range_fails_closed(self):
        lonely = make_repo(Path(self._tmp.name) / "lonely")  # no origin remote
        with patch.dict(os.environ, {
            "GITHUB_EVENT_NAME": "lc04-test",
            "GITHUB_BASE_REF": "",
            "GITHUB_EVENT_BEFORE": "",
        }):
            ok, _, detail = enforce.check_plan_binding_push(lonely)
        self.assertFalse(ok)
        self.assertIn("no origin remote", detail)
        self.assertIn("fail-closed", detail)

    def test_clean_merge_commit_passes_via_combined_diff(self):
        git(self.root, "checkout", "-b", "side")
        self.commit(
            {"tools/side.py": "s = 1\n"},
            f"side work\n\nPlan: {PLAN}\nWork-Unit: L1\n",
        )
        git(self.root, "checkout", "main")
        merged = try_git(self.root, "merge", "--no-ff", "-m", "Merge branch 'side'", "side")
        self.assertEqual(merged.returncode, 0, merged.stderr)
        with self.neutral_ci_env():
            ok, _, detail = self.push_gate()
        self.assertTrue(ok, detail)
        self.assertIn("2 commit(s) validated", detail)
        self.assertIn("merge commit(s) checked via combined diff", detail)

    def test_merge_conflict_resolution_without_binding_is_denied(self):
        self.commit({"tools/conflict.py": "line-v0\n"}, f"seed\n\nPlan: {PLAN}\nWork-Unit: L1\n")
        git(self.root, "checkout", "-b", "side")
        self.commit({"tools/conflict.py": "side-v\n"}, f"side edit\n\nPlan: {PLAN}\nWork-Unit: L1\n")
        git(self.root, "checkout", "main")
        self.commit({"tools/conflict.py": "main-v\n"}, f"main edit\n\nPlan: {PLAN}\nWork-Unit: L1\n")
        conflicted = try_git(self.root, "merge", "--no-ff", "-m", "Merge branch 'side'", "side")
        self.assertNotEqual(conflicted.returncode, 0, "expected a merge conflict")
        (self.root / "tools" / "conflict.py").write_text("resolved-v\n", encoding="utf-8")
        git(self.root, "add", "--", "tools/conflict.py")
        git(self.root, "commit", "-m", "Merge branch 'side'")
        merge_sha = git(self.root, "rev-parse", "HEAD")
        with self.neutral_ci_env():
            ok, _, detail = self.push_gate()
        self.assertFalse(ok)
        self.assertIn(merge_sha[:12], detail)
        self.assertIn("no active committed plan", detail)


class EffectPlanBindingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = make_repo(Path(self._tmp.name) / "repo")
        self.services = build_services(RuntimeConfig(
            database_path=Path(self._tmp.name) / "runtime.sqlite3",
            environment_ref="cosmos:lc04",
        ))
        self.intake = self.services.intake_objective(ObjectiveRequest(
            objective="Prove plan-before-code at the effect boundary.",
            requester_ref=ACTOR,
            execution_actor_ref=ACTOR,
            environment_ref="cosmos:lc04",
            idempotency_key="lc04-effect",
        ))
        episode = self.services.store.get_episode(self.intake.episode_id)
        self.services.store.transition_episode(
            episode.episode_id, ExecutionState.PREPARING, expected_state=ExecutionState.CREATED,
        )
        self.services.store.transition_episode(
            episode.episode_id, ExecutionState.READY, expected_state=ExecutionState.PREPARING,
        )
        task_ref = self.intake.task.task_ref
        self.state = {
            "policy_revision": "policy:1",
            "capabilities": [
                {
                    "capability_id": "cap:write",
                    "grantee_refs": [ACTOR],
                    "action": "repository.write",
                    "decision": "allow",
                    "resources": [RESOURCE],
                    "constraints": {},
                    "task_ref": task_ref,
                },
                {
                    "capability_id": "cap:tool",
                    "grantee_refs": [ACTOR],
                    "action": "tool.invoke",
                    "decision": "allow",
                    "resources": [TOOL],
                    "constraints": {},
                    "task_ref": task_ref,
                },
            ],
            "approvals": [],
            "delegations": [],
        }
        self.gateway = AuthorizationGateway(self.services, lambda _: self.state, repo_root=self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def attempt(self, parameters: dict, *, action: str = "repository.write", resource: str = RESOURCE):
        return self.gateway.new_attempt(
            episode_id=self.intake.episode_id,
            action=action,
            resource_ref=resource,
            parameters=parameters,
        )

    def deny_reason(self, parameters: dict, **kwargs) -> str:
        with self.assertRaises(AuthorizationBlocked) as caught:
            self.gateway.authorize_effect(self.attempt(parameters, **kwargs))
        decision = caught.exception.decision
        self.assertEqual(decision.result, "deny")
        return decision.reason

    def test_e1_implementation_effect_without_binding_is_denied_and_recorded(self):
        reason = self.deny_reason({"path": "tools/new.py", "content": "x = 1\n"})
        self.assertTrue(reason.startswith("plan_before_code:"), reason)
        self.assertIn("no active committed plan", reason)
        events = self.services.store.list_events(self.intake.episode_id)
        denials = [
            e for e in events
            if e.event_type == "runtime.authorization.decision"
            and e.payload["decision"]["result"] == "deny"
            and e.payload["decision"]["reason"].startswith("plan_before_code:")
        ]
        self.assertEqual(len(denials), 1, "plan denial must be recorded exactly once")

    def test_e2_implementation_effect_with_valid_binding_is_allowed(self):
        authorized = self.gateway.authorize_effect(self.attempt({
            "path": "tools/new.py",
            "content": "x = 1\n",
            "plan": PLAN,
            "work_unit": "L1",
        }))
        self.assertEqual(authorized.decision.result, "allow")

    def test_e3_documentation_effect_without_binding_is_allowed(self):
        authorized = self.gateway.authorize_effect(self.attempt({
            "path": "docs/note.md",
            "content": "note\n",
        }))
        self.assertEqual(authorized.decision.result, "allow")

    def test_e4_gateway_without_repo_root_fails_closed(self):
        bare = AuthorizationGateway(self.services, lambda _: self.state)
        with self.assertRaises(AuthorizationBlocked) as caught:
            bare.authorize_effect(bare.new_attempt(
                episode_id=self.intake.episode_id,
                action="repository.write",
                resource_ref=RESOURCE,
                parameters={"path": "tools/new.py", "content": "x = 1\n"},
            ))
        reason = caught.exception.decision.reason
        self.assertTrue(reason.startswith("plan_before_code:"), reason)
        self.assertIn("repo_root", reason)

    def test_e5_bound_but_stale_work_unit_is_denied(self):
        reason = self.deny_reason({
            "path": "tools/new.py",
            "content": "x = 1\n",
            "plan": PLAN,
            "work_unit": "NOPE9",
        })
        self.assertTrue(reason.startswith("plan_before_code:"), reason)
        self.assertIn("stale or nonexistent", reason)

    def test_e6_non_repository_action_is_outside_the_plan_gate(self):
        authorized = self.gateway.authorize_effect(self.attempt(
            {"value": "verified"}, action="tool.invoke", resource=TOOL,
        ))
        self.assertEqual(authorized.decision.result, "allow")

    def test_e9_declared_root_without_registry_keeps_pre_existing_policy(self):
        # A declared repo_root that holds no LC0.4 registry (synthetic proof
        # workspace) is out of plan-before-code's scope: the caller-declared
        # authority state decides, exactly as before LC0.4. The repository
        # boundary itself stays absolute at the commit-msg and push gates.
        workspace = Path(self._tmp.name) / "case-workspace"
        ungoverned = AuthorizationGateway(
            self.services, lambda _: self.state, repo_root=workspace,
        )
        authorized = ungoverned.authorize_effect(ungoverned.new_attempt(
            episode_id=self.intake.episode_id,
            action="repository.write",
            resource_ref=RESOURCE,
            parameters={"path": "auth.txt", "content": "session_model=rotating-v2\n"},
        ))
        self.assertEqual(authorized.decision.result, "allow")

    def test_e10_malformed_registry_fails_closed_denied_not_crash(self):
        scratch = Path(self._tmp.name) / "malformed"
        (scratch / "governance" / "obligations").mkdir(parents=True)
        (scratch / "governance" / "obligations" / "sources.json").write_text(
            "{not json", encoding="utf-8",
        )
        broken = AuthorizationGateway(
            self.services, lambda _: self.state, repo_root=scratch,
        )
        with self.assertRaises(AuthorizationBlocked) as caught:
            broken.authorize_effect(broken.new_attempt(
                episode_id=self.intake.episode_id,
                action="repository.write",
                resource_ref=RESOURCE,
                parameters={
                    "path": "tools/new.py",
                    "content": "x = 1\n",
                    "plan": PLAN,
                    "work_unit": "L1",
                },
            ))
        reason = caught.exception.decision.reason
        self.assertTrue(reason.startswith("plan_before_code:"), reason)
        self.assertIn("fail-closed", reason)


class EnginePlanBindingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = make_repo(Path(self._tmp.name) / "repo")
        self.services = build_services(RuntimeConfig(
            database_path=Path(self._tmp.name) / "runtime.sqlite3",
            environment_ref="cosmos:developer",
        ))
        self.graph = json.loads(GRAPH_PATH.read_text(encoding="utf-8"))
        self.mutated: list[str] = []

    def tearDown(self):
        self._tmp.cleanup()

    def intake_and_bind(self, key: str):
        intake = self.services.intake_objective(ObjectiveRequest(
            objective="Prove the engine denies before mutation.",
            requester_ref=ACTOR,
            execution_actor_ref=ACTOR,
            environment_ref="cosmos:developer",
            environment_revision="graph-v1",
            scope_refs=[AUTH],
            idempotency_key=key,
            completion_criteria=["independent verification passes"],
            evidence_criteria=["verified execution evidence"],
        ))
        runtime_input = self.services.bind_context(
            episode_id=intake.episode_id,
            graph_records=self.graph,
            graph_revision="graph-v1",
        )
        return intake, runtime_input

    def gateway_for(self, intake) -> AuthorizationGateway:
        state = {
            "policy_revision": "policy:1",
            "capabilities": [{
                "capability_id": "cap:write",
                "grantee_refs": [ACTOR],
                "action": "repository.write",
                "decision": "allow",
                "resources": [RESOURCE],
                "constraints": {},
                "task_ref": intake.task.task_ref,
            }],
            "approvals": [],
            "delegations": [],
        }
        return AuthorizationGateway(self.services, lambda _: state, repo_root=self.root)

    def registry_with_real_mutation(self) -> AdapterRegistry:
        """A real write adapter: if the plan gate fails to deny, this handler
        mutates the repository - the regression the tests must catch."""
        registry = AdapterRegistry()

        def handler(authorized) -> AdapterResult:
            target = self.root / authorized.effect.parameters["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(authorized.effect.parameters.get("content", ""), encoding="utf-8")
            self.mutated.append(str(target))
            return AdapterResult(
                actual_action="repository.write",
                actual_resource_ref=RESOURCE,
                actual_parameters=dict(authorized.effect.parameters),
                output={"path": str(target), "applied": True},
                evidence=({"kind": "write_receipt", "verified": True},),
            )

        registry.register("repository.write", handler)
        return registry

    @staticmethod
    def write_actor(parameters: dict) -> DeterministicActorAdapter:
        return DeterministicActorAdapter(
            ModelProfile(adapter_id="lc04-actor", provider="test", model="test"),
            responses=[
                ActorResponse(
                    action_requests=(ActionRequest(
                        request_id="write-1",
                        action="repository.write",
                        resource_ref=RESOURCE,
                        parameters=parameters,
                    ),),
                    finish_reason="tool_calls",
                ),
                ActorResponse(text="execution finished", finish_reason="stop"),
            ],
        )

    def test_e7_engine_denies_unbound_implementation_effect_before_any_mutation(self):
        intake, runtime_input = self.intake_and_bind("lc04-engine-unbound")
        engine = ExecutionEngine(
            services=self.services,
            actor=self.write_actor({"path": "tools/new_module.py", "content": "boom = 1\n"}),
            authorization=self.gateway_for(intake),
            adapters=self.registry_with_real_mutation(),
        )
        summary = engine.run(
            episode_id=intake.episode_id,
            actor_request=ActorRequest.from_runtime_input(runtime_input),
        )
        self.assertFalse(summary.verified_complete)
        events = self.services.store.list_events(intake.episode_id)
        denials = [
            e for e in events
            if e.event_type == "runtime.authorization.decision"
            and e.payload["decision"]["result"] == "deny"
            and e.payload["decision"]["reason"].startswith("plan_before_code:")
        ]
        self.assertEqual(len(denials), 1)
        self.assertFalse(any(e.event_type == "runtime.effect.performed" for e in events))
        self.assertEqual(self.mutated, [], "adapter must never run for a denied effect")
        self.assertFalse((self.root / "tools" / "new_module.py").exists())

    def test_e8_engine_allows_bound_implementation_effect_through_to_the_adapter(self):
        intake, runtime_input = self.intake_and_bind("lc04-engine-bound")
        engine = ExecutionEngine(
            services=self.services,
            actor=self.write_actor({
                "path": "tools/new_module.py",
                "content": "boom = 1\n",
                "plan": PLAN,
                "work_unit": "L1",
            }),
            authorization=self.gateway_for(intake),
            adapters=self.registry_with_real_mutation(),
        )
        summary = engine.run(
            episode_id=intake.episode_id,
            actor_request=ActorRequest.from_runtime_input(runtime_input),
        )
        self.assertFalse(summary.verified_complete)
        events = self.services.store.list_events(intake.episode_id)
        self.assertTrue(any(e.event_type == "runtime.effect.performed" for e in events))
        self.assertTrue((self.root / "tools" / "new_module.py").exists())
        self.assertEqual(len(self.mutated), 1)


if __name__ == "__main__":
    unittest.main()
