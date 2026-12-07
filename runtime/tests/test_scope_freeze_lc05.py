"""LC0.5 regression guards: the convergence scope freeze cannot be bypassed.

Proves the required negative/positive matrix over the three real choke points,
all dispatching the ONE deterministic rule
``tools.cosmos_obligations.scope_binding_violation`` (which sits beside — never
instead of — the LC0.4 plan-before-code rule):

* commit-msg gate (``cosmos_enforce.check_scope_binding``): unrelated feature
  work, unrelated capability additions, and implementation bound to a valid
  plan but an out-of-scope work unit are blocked; a fabricated or unattested
  change decision and a fabricated repair exception are blocked; a recognized
  repair exception cannot add new implementation; current programme work, an
  allowed repair exception, and an attested operator change record are
  allowed; documentation/research activity keeps the pre-existing policy.
* push gate (``cosmos_enforce.check_scope_binding_push``): a locally bypassed
  (hooks disabled / ``--no-verify``) out-of-scope implementation commit is
  rejected over the pushed range.
* execution-effect boundary (``AuthorizationGateway.authorize_effect``): the
  direct effect/runtime path cannot bypass the freeze — denied with a durable
  ``scope_freeze:`` decision before any adapter can mutate (proven at engine
  level), while programme effects and recognized exemptions are allowed.

Every blocked attempt must leave durable evidence (the tracked
``governance/policy/scope-freeze-denials.jsonl`` journal) showing what was
attempted, why it was outside scope, and which rule denied it.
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

ACTOR = "cosmos:actor:lc05"
AUTH = "cosmos:01990000-0002-7000-8000-000000000003"
RESOURCE = "repo:test"

PROGRAMME_PLAN = "docs/plans/LC-MASTER.md"     # Launch-Convergence programme plan
OTHER_PLAN = "docs/plans/OTHER-PROGRAM.md"     # valid registered plan, out of scope
ATTESTED_RECORD = "governance/decisions/DEC-2026-0923-01.md"
UNATTESTED_RECORD = "governance/decisions/DEC-2026-0923-02.md"
FABRICATED_RECORD = "governance/decisions/DEC-1999-0101-99.md"
REPAIR_ID = "repair-fixture-1"
INACTIVE_REPAIR_ID = "repair-inactive"
FABRICATED_REPAIR = "repair-fabricated"
JOURNAL = Path("governance") / "policy" / "scope-freeze-denials.jsonl"


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    return proc.stdout.strip()


def make_scope_repo(root: Path) -> Path:
    """Governed fixture repository with the scope-freeze policy in force."""
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "cosmos-test@example.invalid")
    git(root, "config", "user.name", "Cosmos LC0.5 Tests")
    git(root, "config", "commit.gpgsign", "false")
    git(root, "config", "core.hooksPath", ".lc05-hooks-disabled")
    (root / "docs" / "plans").mkdir(parents=True, exist_ok=True)
    (root / PROGRAMME_PLAN).write_text(
        "# LC-MASTER\n\n- [ ] L5: fixture programme task\n", encoding="utf-8",
    )
    (root / OTHER_PLAN).write_text(
        "# OTHER-PROGRAM\n\n| id | statement |\n| --- | --- |\n| P1 | fixture out-of-scope unit |\n",
        encoding="utf-8",
    )
    obligations = root / "governance" / "obligations"
    obligations.mkdir(parents=True, exist_ok=True)
    (obligations / "sources.json").write_text(json.dumps({
        "schema": "cosmos.obligation-sources/1",
        "description": "LC0.5 fixture registry (test-only).",
        "sources": [
            {"namespace": "LAUNCH", "path": PROGRAMME_PLAN, "extractors": ["work-unit-bullet"]},
            {
                "namespace": "PROGRAM",
                "path": OTHER_PLAN,
                "extractors": ["work-unit-table"],
                "aliases": {"AL1": "OBL-PROGRAM-P1"},
            },
        ],
    }, indent=2) + "\n", encoding="utf-8")
    policy_dir = root / "governance" / "policy"
    policy_dir.mkdir(parents=True, exist_ok=True)
    (policy_dir / "scope-freeze.json").write_text(json.dumps({
        "schema": "cosmos.scope-freeze/1",
        "freeze": {"active": True},
        "programme_plans": [PROGRAMME_PLAN],
        "repair_exceptions": [
            {"id": REPAIR_ID, "constraint": "existing-paths-only", "active": True},
            {"id": INACTIVE_REPAIR_ID, "constraint": "existing-paths-only", "active": False},
        ],
    }, indent=2) + "\n", encoding="utf-8")
    decisions = root / "governance" / "decisions"
    decisions.mkdir(parents=True, exist_ok=True)
    (decisions / "DEC-2026-0923-01.md").write_text(
        "# DEC-2026-0923-01: Attested operator scope change (fixture)\n\n"
        "Status: ATTESTED\n\n"
        "The operator authorizes out-of-scope work-unit P1 for the vendor widget import.\n",
        encoding="utf-8",
    )
    (decisions / "DEC-2026-0923-02.md").write_text(
        "# DEC-2026-0923-02: Proposed scope change (fixture)\n\n"
        "Status: PROPOSED\n\n"
        "Names P1 but is not attested.\n",
        encoding="utf-8",
    )
    tools_dir = root / "tools"
    tools_dir.mkdir(parents=True, exist_ok=True)
    (tools_dir / "existing_module.py").write_text("x = 1\n", encoding="utf-8")
    obl._append_events(root, [
        {"event": "OPENED", "ts": "2026-09-23T00:00:00Z", "obligation_id": "OBL-LAUNCH-L5",
         "namespace": "LAUNCH", "local_id": "L5", "kind": "work-unit"},
        {"event": "OPENED", "ts": "2026-09-23T00:00:01Z", "obligation_id": "OBL-PROGRAM-P1",
         "namespace": "PROGRAM", "local_id": "P1", "kind": "work-unit"},
    ])
    git(root, "add", "-A")
    git(root, "commit", "-m", "chore: LC0.5 fixture repository")
    return root


def add_origin(repo: Path, origin: Path) -> None:
    origin.mkdir(parents=True, exist_ok=True)
    git(origin, "init", "--bare")
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-u", "origin", "main")


def read_journal(root: Path) -> list[dict]:
    path = root / JOURNAL
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def msg(body: str, *, plan: str | None = None, unit: str | None = None,
        record: str | None = None, repair: str | None = None) -> str:
    out = f"{body}\n"
    if plan:
        out += f"\nPlan: {plan}\n"
    if unit:
        out += f"Work-Unit: {unit}\n"
    if record:
        out += f"Change-Record: {record}\n"
    if repair:
        out += f"Repair-Exception: {repair}\n"
    return out


class ScopeFreezeCommitMsgTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-lc05-msg-")
        self.addCleanup(self._tmp.cleanup)
        self.root = make_scope_repo(Path(self._tmp.name) / "repo")

    def stage(self, files: dict[str, str]) -> list[str]:
        for rel, content in files.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        git(self.root, "add", "-A")
        return sorted(files)

    def check(self, files: dict[str, str], message: str):
        self.stage(files)
        ok, name, detail = enforce.check_scope_binding(self.root, message)
        self.assertEqual(name, "scope-freeze")
        return ok, detail

    # ------------------------------------------------------------ negatives

    def test_n1_unrelated_feature_work_is_blocked_and_recorded(self):
        ok, detail = self.check(
            {"features/new_dashboard.py": "print('feature')\n"},
            msg("feat: unrelated feature work"),
        )
        self.assertFalse(ok)
        self.assertIn("outside the convergence scope freeze", detail)
        entries = read_journal(self.root)
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["rule"], "scope_freeze")
        self.assertEqual(entry["boundary"], "commit-msg")
        self.assertIn("features/new_dashboard.py", entry["attempted"]["changed_paths"])
        self.assertIsNone(entry["declared"]["plan"])
        self.assertIn("outside the convergence scope freeze", entry["violation"])

    def test_n2_unrelated_capability_addition_is_blocked_and_recorded(self):
        ok, detail = self.check(
            {
                "tools/capability_registry_add.py": "CAP = {'new': True}\n",
                "runtime/cosmos_runtime/cap_new.py": "class NewCapability: ...\n",
            },
            msg("feat: unrelated capability addition", plan=OTHER_PLAN, unit="P1"),
        )
        self.assertFalse(ok)
        self.assertIn("outside the convergence scope freeze", detail)
        entry = read_journal(self.root)[-1]
        self.assertEqual(entry["declared"]["plan"], OTHER_PLAN)
        self.assertIn("tools/capability_registry_add.py", entry["attempted"]["changed_paths"])
        self.assertIn("runtime/cosmos_runtime/cap_new.py", entry["attempted"]["changed_paths"])

    def test_n3_valid_plan_but_out_of_scope_work_unit_is_blocked(self):
        ok, detail = self.check(
            {"tools/neutral.py": "n = 1\n"},
            msg("feat: cross-programme unit", plan=OTHER_PLAN, unit="P1"),
        )
        self.assertFalse(ok)
        self.assertIn(OTHER_PLAN, detail)
        self.assertIn("outside the convergence scope freeze", detail)

    def test_n4_fabricated_change_decision_is_blocked(self):
        ok, detail = self.check(
            {"tools/neutral.py": "n = 1\n"},
            msg("feat: smuggled change decision", plan=OTHER_PLAN, unit="P1", record=FABRICATED_RECORD),
        )
        self.assertFalse(ok)
        self.assertIn("not an attested operator change record", detail)
        self.assertIn("DEC-1999-0101-99", detail)

    def test_n4b_unattested_change_decision_is_blocked(self):
        ok, detail = self.check(
            {"tools/neutral.py": "n = 1\n"},
            msg("feat: unattested decision", plan=OTHER_PLAN, unit="P1", record=UNATTESTED_RECORD),
        )
        self.assertFalse(ok)
        self.assertIn("not marked Status: ATTESTED", detail)

    def test_n4c_fabricated_repair_exception_is_blocked(self):
        ok, detail = self.check(
            {"tools/existing_module.py": "x = 2\n"},
            msg("fix: fabricated repair", plan=OTHER_PLAN, unit="P1", repair=FABRICATED_REPAIR),
        )
        self.assertFalse(ok)
        self.assertIn("not an allowed repair exception", detail)

    def test_n7_repair_exception_cannot_add_new_implementation(self):
        ok, detail = self.check(
            {"tools/brand_new_widget.py": "w = 1\n"},
            msg("fix: repair that adds files", plan=OTHER_PLAN, unit="P1", repair=REPAIR_ID),
        )
        self.assertFalse(ok)
        self.assertIn("existing-paths-only", detail)
        self.assertIn("tools/brand_new_widget.py", detail)

    def test_n7b_inactive_repair_exception_is_blocked(self):
        ok, detail = self.check(
            {"tools/existing_module.py": "x = 99\n"},
            msg("fix: inactive exception", plan=OTHER_PLAN, unit="P1", repair=INACTIVE_REPAIR_ID),
        )
        self.assertFalse(ok)
        self.assertIn("not active", detail)

    # ------------------------------------------------------------ positives

    def test_p1_current_programme_work_is_allowed(self):
        ok, detail = self.check(
            {"tools/programme_feature.py": "p = 1\n"},
            msg("feat: valid current LC0.5 work", plan=PROGRAMME_PLAN, unit="L5"),
        )
        self.assertTrue(ok, detail)
        self.assertIn("convergence scope", detail)
        self.assertEqual(read_journal(self.root), [])

    def test_p2_allowed_repair_exception_is_allowed(self):
        ok, detail = self.check(
            {"tools/existing_module.py": "x = 2\n"},
            msg("fix: scope-preserving defect repair", plan=OTHER_PLAN, unit="P1", repair=REPAIR_ID),
        )
        self.assertTrue(ok, detail)
        self.assertEqual(read_journal(self.root), [])

    def test_p3_attested_operator_change_record_is_allowed(self):
        ok, detail = self.check(
            {"tools/vendor_widget.py": "v = 1\n"},
            msg("feat: operator-authorized scope change", plan=OTHER_PLAN, unit="P1", record=ATTESTED_RECORD),
        )
        self.assertTrue(ok, detail)
        self.assertEqual(read_journal(self.root), [])

    def test_p3b_change_record_must_name_the_work_unit(self):
        ok, detail = self.check(
            {"tools/vendor_widget.py": "v = 1\n"},
            msg("feat: unnamed work", plan=OTHER_PLAN, unit="P9", record=ATTESTED_RECORD),
        )
        self.assertFalse(ok)
        self.assertIn("does not name P9", detail)

    def test_p4_documentation_and_research_keep_existing_policy(self):
        ok, detail = self.check(
            {"docs/research-notes.md": "# notes\n", "research/probe.txt": "observations\n"},
            msg("docs: documentation and research activity"),
        )
        self.assertTrue(ok, detail)
        self.assertIn("non-implementation", detail)
        self.assertEqual(read_journal(self.root), [])

    def test_malformed_policy_fails_closed_and_records(self):
        (self.root / "governance" / "policy" / "scope-freeze.json").write_text(
            "{not json", encoding="utf-8",
        )
        ok, detail = self.check(
            {"tools/neutral.py": "n = 1\n"},
            msg("feat: ambiguous state", plan=PROGRAMME_PLAN, unit="L5"),
        )
        self.assertFalse(ok)
        self.assertIn("fail-closed", detail)
        entry = read_journal(self.root)[-1]
        self.assertEqual(entry["rule"], "scope_freeze")


class ScopeFreezePushTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-lc05-push-")
        self.addCleanup(self._tmp.cleanup)
        self.root = make_scope_repo(Path(self._tmp.name) / "repo")
        add_origin(self.root, Path(self._tmp.name) / "origin.git")

    def commit(self, files: dict[str, str], message: str) -> str:
        for rel, content in files.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-m", message)  # fixture hooks disabled = local bypass
        return git(self.root, "rev-parse", "HEAD")

    @staticmethod
    def local_range_env():
        return patch.dict(os.environ, {
            "GITHUB_EVENT_NAME": "",
            "GITHUB_EVENT_BEFORE": "",
            "GITHUB_EVENT_PATH": "",
            "GITHUB_BASE_REF": "",
        }, clear=False)

    def test_n6_bypass_through_commit_and_push_path_is_blocked_and_recorded(self):
        message = msg("feat: smuggled out-of-scope change", plan=OTHER_PLAN, unit="P1")
        # commit-msg boundary denies the same content ...
        (self.root / "tools" / "sneaky.py").parent.mkdir(parents=True, exist_ok=True)
        (self.root / "tools" / "sneaky.py").write_text("s = 1\n", encoding="utf-8")
        git(self.root, "add", "-A")
        ok, name, detail = enforce.check_scope_binding(self.root, message)
        self.assertFalse(ok)
        self.assertIn("outside the convergence scope freeze", detail)
        self.assertEqual(read_journal(self.root)[-1]["boundary"], "commit-msg")
        # ... and the push gate rejects it even after a local --no-verify bypass
        git(self.root, "commit", "--no-verify", "-m", message)
        sha = git(self.root, "rev-parse", "HEAD")
        with self.local_range_env():
            ok, name, detail = enforce.check_scope_binding_push(self.root)
        self.assertFalse(ok)
        self.assertIn(sha[:12], detail)
        self.assertIn("outside the convergence scope freeze", detail)
        entry = read_journal(self.root)[-1]
        self.assertEqual(entry["boundary"], "push")
        self.assertEqual(entry["commit"], sha)

    def test_p_push_gate_accepts_programme_commit(self):
        self.commit(
            {"tools/programme_tool.py": "t = 1\n"},
            msg("feat: valid current LC0.5 work", plan=PROGRAMME_PLAN, unit="L5"),
        )
        with self.local_range_env():
            ok, name, detail = enforce.check_scope_binding_push(self.root)
        self.assertTrue(ok, detail)
        self.assertIn("1 commit(s) in convergence scope", detail)
        self.assertEqual(read_journal(self.root), [])


class EffectScopeFreezeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = make_scope_repo(Path(self._tmp.name) / "repo")
        self.services = build_services(RuntimeConfig(
            database_path=Path(self._tmp.name) / "runtime.sqlite3",
            environment_ref="cosmos:lc05",
        ))
        self.intake = self.services.intake_objective(ObjectiveRequest(
            objective="Prove the scope freeze at the effect boundary.",
            requester_ref=ACTOR,
            execution_actor_ref=ACTOR,
            environment_ref="cosmos:lc05",
            idempotency_key="lc05-effect",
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
            "capabilities": [{
                "capability_id": "cap:write",
                "grantee_refs": [ACTOR],
                "action": "repository.write",
                "decision": "allow",
                "resources": [RESOURCE],
                "constraints": {},
                "task_ref": task_ref,
            }],
            "approvals": [],
            "delegations": [],
        }
        self.gateway = AuthorizationGateway(self.services, lambda _: self.state, repo_root=self.root)

    def attempt(self, parameters: dict):
        return self.gateway.new_attempt(
            episode_id=self.intake.episode_id,
            action="repository.write",
            resource_ref=RESOURCE,
            parameters=parameters,
        )

    def deny_reason(self, parameters: dict) -> str:
        with self.assertRaises(AuthorizationBlocked) as caught:
            self.gateway.authorize_effect(self.attempt(parameters))
        decision = caught.exception.decision
        self.assertEqual(decision.result, "deny")
        return decision.reason

    def test_n5_effect_path_bypass_is_blocked_before_mutation_and_recorded(self):
        reason = self.deny_reason({
            "path": "tools/sneaky.py", "content": "s = 1\n",
            "plan": OTHER_PLAN, "work_unit": "P1",
        })
        self.assertTrue(reason.startswith("scope_freeze:"), reason)
        self.assertIn("outside the convergence scope freeze", reason)
        events = self.services.store.list_events(self.intake.episode_id)
        denials = [
            e for e in events
            if e.event_type == "runtime.authorization.decision"
            and str(e.payload["decision"]["reason"]).startswith("scope_freeze:")
        ]
        self.assertEqual(len(denials), 1, "scope denial must be recorded exactly once")
        self.assertFalse((self.root / "tools" / "sneaky.py").exists())
        entry = read_journal(self.root)[-1]
        self.assertEqual(entry["boundary"], "effect")
        self.assertEqual(entry["attempted"]["path"], "tools/sneaky.py")
        self.assertEqual(entry["rule"], "scope_freeze")

    def test_n8_fabricated_change_record_parameter_is_blocked(self):
        reason = self.deny_reason({
            "path": "tools/vendor_widget.py", "content": "v = 1\n",
            "plan": OTHER_PLAN, "work_unit": "P1", "change_record": FABRICATED_RECORD,
        })
        self.assertTrue(reason.startswith("scope_freeze:"), reason)
        self.assertIn("not an attested operator change record", reason)

    def test_p5_programme_effect_is_allowed(self):
        authorized = self.gateway.authorize_effect(self.attempt({
            "path": "tools/programme_feature.py", "content": "p = 1\n",
            "plan": PROGRAMME_PLAN, "work_unit": "L5",
        }))
        self.assertEqual(authorized.decision.result, "allow")
        self.assertEqual(read_journal(self.root), [])

    def test_p6_change_record_effect_is_allowed(self):
        authorized = self.gateway.authorize_effect(self.attempt({
            "path": "tools/vendor_widget.py", "content": "v = 1\n",
            "plan": OTHER_PLAN, "work_unit": "P1", "change_record": ATTESTED_RECORD,
        }))
        self.assertEqual(authorized.decision.result, "allow")

    def test_p7_repair_exception_effect_is_allowed(self):
        authorized = self.gateway.authorize_effect(self.attempt({
            "path": "tools/existing_module.py", "content": "x = 2\n",
            "plan": OTHER_PLAN, "work_unit": "P1", "repair_exception": REPAIR_ID,
        }))
        self.assertEqual(authorized.decision.result, "allow")

    def test_n9_change_record_does_not_waive_plan_before_code(self):
        # Non-weakening guard: LC0.4 stays in force. A valid change record
        # waives the SCOPE freeze only — an implementation effect without an
        # active committed plan and work-unit is still denied by the plan gate.
        reason = self.deny_reason({
            "path": "tools/vendor_widget.py", "content": "v = 1\n",
            "change_record": ATTESTED_RECORD,
        })
        self.assertTrue(reason.startswith("plan_before_code:"), reason)


class EngineScopeFreezeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = make_scope_repo(Path(self._tmp.name) / "repo")
        self.services = build_services(RuntimeConfig(
            database_path=Path(self._tmp.name) / "runtime.sqlite3",
            environment_ref="cosmos:developer",
        ))
        self.graph = json.loads(GRAPH_PATH.read_text(encoding="utf-8"))
        self.mutated: list[str] = []

    def intake_and_bind(self, key: str):
        intake = self.services.intake_objective(ObjectiveRequest(
            objective="Prove the engine denies out-of-scope effects before mutation.",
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
        """A real write adapter: if the scope freeze fails to deny, this
        handler mutates the repository — the regression the tests must catch."""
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
            ModelProfile(adapter_id="lc05-actor", provider="test", model="test"),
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

    def test_n10_engine_denies_out_of_scope_effect_before_any_mutation(self):
        intake, runtime_input = self.intake_and_bind("lc05-engine-out-of-scope")
        engine = ExecutionEngine(
            services=self.services,
            actor=self.write_actor({
                "path": "tools/sneaky_module.py", "content": "boom = 1\n",
                "plan": OTHER_PLAN, "work_unit": "P1",
            }),
            authorization=self.gateway_for(intake),
            adapters=self.registry_with_real_mutation(),
        )
        summary = engine.run(
            episode_id=intake.episode_id,
            actor_request=ActorRequest.from_runtime_input(runtime_input),
        )
        self.assertFalse(summary.verified_complete)
        self.assertEqual(self.mutated, [], "the adapter must never run")
        self.assertFalse((self.root / "tools" / "sneaky_module.py").exists())
        events = self.services.store.list_events(intake.episode_id)
        self.assertFalse([e for e in events if e.event_type == "runtime.effect.performed"])
        denials = [
            e for e in events
            if e.event_type == "runtime.authorization.decision"
            and str(e.payload["decision"]["reason"]).startswith("scope_freeze:")
        ]
        self.assertEqual(len(denials), 1)
        entry = read_journal(self.root)[-1]
        self.assertEqual(entry["boundary"], "effect")
        self.assertEqual(entry["rule"], "scope_freeze")


if __name__ == "__main__":
    unittest.main()
