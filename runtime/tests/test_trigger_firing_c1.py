"""LC1.33 G3 firing tests — C1's two handed-off auto-trigger rows (LC1.17).

LP3 handed two G3 rows to this lane because their write sites live in
C1-owned files. This module proves both actually fire **through the
commissioned production path** (a real ``run_objective`` / a real
``intake_objective`` / a real ``cosmos_objective_convergence.check``), never by
calling ``record_trigger`` directly:

* row "Objective loop controller" → ``runtime:objective-loop-tick`` appended to
  ``.cosmos/triggers/objective-loop-controller.jsonl`` by
  ``ObjectiveLoopController.run``;
* row "Objective convergence" → ``runtime:objective-convergence`` appended to
  ``.cosmos/triggers/objective-convergence.jsonl`` by
  ``RuntimeServices.intake_objective`` and by ``check()``.

Every record is checked against the fixture repository's real HEAD
(``head_sha`` machine-match), and the writes are proven best-effort: with
``record_trigger`` sabotaged to raise, the loop, the intake and the checker all
still complete normally.

Run ONLY this module::

    python -m unittest runtime.tests.test_trigger_firing_c1 -v
"""
from __future__ import annotations

import json
from tools import cosmos_proc as subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from runtime.cosmos_runtime import (
    ActorRequest,
    ActorResponse,
    AdapterRegistry,
    AuthorizationGateway,
    CompletionDecision,
    DeterministicActorAdapter,
    EvidenceRecord,
    ExecutionEngine,
    ModelProfile,
    ObjectiveRequest,
    RuntimeConfig,
    build_services,
)
from runtime.cosmos_runtime.execution import PreparedCycle
from runtime.cosmos_runtime.ids import new_runtime_id
from runtime.cosmos_runtime.model import ExecutionState, utc_now
from tools import cosmos_objective_convergence as C

ACTOR = "cosmos:test:actor"
LOOP_FILE = ".cosmos/triggers/objective-loop-controller.jsonl"
CONV_FILE = ".cosmos/triggers/objective-convergence.jsonl"


def _run_git(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


class _FixtureRoot:
    """Throwaway git repo shaped like a Cosmos checkout (.cosmos/ ignored).

    The repo exists so ``record_trigger`` can stamp a real 40-hex ``head_sha``
    — the same machine match the production records carry.
    """

    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="cosmos-c1-trigger-")
        self.root = Path(self.tmp.name)
        subprocess.run(
            ["git", "-c", "init.defaultBranch=main", "init", "-q", str(self.root)],
            check=True, capture_output=True,
        )
        _run_git(self.root, "symbolic-ref", "HEAD", "refs/heads/main")
        _run_git(self.root, "config", "user.name", "C1 Fixture")
        _run_git(self.root, "config", "user.email", "c1-fixture@example.invalid")
        _run_git(self.root, "config", "commit.gpgsign", "false")
        _run_git(self.root, "config", "core.hooksPath", ".no-hooks")
        (self.root / ".no-hooks").mkdir()
        # Mirror the checkout's ignore rule so firing records stay out of git.
        (self.root / ".gitignore").write_text(".cosmos/\n", encoding="utf-8")
        (self.root / "seed.txt").write_text("c1 trigger fixture\n", encoding="utf-8")
        _run_git(self.root, "add", "-A")
        _run_git(self.root, "commit", "-q", "-m", "fixture")
        self.sha = _run_git(self.root, "rev-parse", "HEAD")

    def cleanup(self) -> None:
        self.tmp.cleanup()

    def records(self, relpath: str) -> list[dict]:
        path = self.root / relpath
        if not path.is_file():
            return []
        return [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def dirty(self) -> str:
        return _run_git(self.root, "status", "--porcelain")


class TriggerFiringTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = _FixtureRoot()
        self.addCleanup(self.fx.cleanup)
        self.services = build_services(RuntimeConfig(
            database_path=self.fx.root / ".cosmos" / "runtime.sqlite3",
            environment_ref="cosmos:test"))
        self.store = self.services.store
        self.state = {"capabilities": [], "approvals": [], "delegations": []}
        self.authorization = AuthorizationGateway(self.services, lambda _: self.state)
        self.adapters = AdapterRegistry()
        self.current: dict[str, str | None] = {"id": None}

    # -- fixtures ---------------------------------------------------------

    def intake(self, obligation_ref: str | None = None):
        result = self.services.intake_objective(ObjectiveRequest(
            objective="fire the real objective loop",
            requester_ref=ACTOR,
            execution_actor_ref=ACTOR,
            environment_ref="cosmos:test",
            idempotency_key=f"c1-trigger-{uuid.uuid4().hex}",
            obligation_ref=obligation_ref,
        ))
        self.state["capabilities"].append({
            "capability_id": "cap:echo", "grantee_refs": [ACTOR],
            "action": "tool.invoke", "decision": "allow",
            "resources": ["tool:echo"], "constraints": {},
            "task_ref": result.task.task_ref,
        })
        return result

    def prepare_for(self, intake):
        state = {"n": 0}

        def _prepare(task_ref: str) -> PreparedCycle:
            if state["n"] == 0:
                episode_id = intake.episode_id
            else:
                episode = self.services.new_episode(
                    task_ref=task_ref, actor_ref=ACTOR, environment_ref="cosmos:test")
                episode_id = episode.episode_id
            self.store.transition_episode(
                episode_id, ExecutionState.PREPARING, expected_state=ExecutionState.CREATED)
            self.store.transition_episode(
                episode_id, ExecutionState.READY, expected_state=ExecutionState.PREPARING)
            state["n"] += 1
            envelope = self.authorization.derive_envelope(episode_id)
            self.current["id"] = episode_id
            return PreparedCycle(
                episode_id=episode_id,
                actor_request=ActorRequest(objective="fire the real objective loop"),
                expected_envelope_digest=envelope.envelope_digest,
            )

        return _prepare

    def engine(self) -> ExecutionEngine:
        actor = DeterministicActorAdapter(
            ModelProfile(adapter_id="test", provider="test", model="test"),
            responses=[ActorResponse(text="done", finish_reason="stop")],
        )

        def hook(task, effects, evidence, artifacts):
            return [EvidenceRecord(
                evidence_ref=new_runtime_id("verify"),
                episode_id=self.current["id"],
                evidence_kind="verification",
                source_ref=task.task_ref,
                data={"verified_effects": [x.performed_effect_id for x in effects]},
                verified=True,
                recorded_at=utc_now(),
            )]

        return ExecutionEngine(
            services=self.services,
            actor=actor,
            authorization=self.authorization,
            adapters=self.adapters,
            completion_verifier=lambda *a: CompletionDecision(True, "verified", ()),
            verification_hook=hook,
            controller=self.services.controller(),
        )

    def write_spine(self) -> None:
        (self.fx.root / "governance" / "obligations").mkdir(parents=True, exist_ok=True)
        (self.fx.root / "governance" / "obligations" / "sources.json").write_text(
            "{}", encoding="utf-8")

    # -- row #6: objective loop controller ---------------------------------

    def test_real_run_objective_fires_loop_tick_records_with_head_sha(self):
        intake = self.intake()
        outcome = self.engine().run_objective(
            task_ref=intake.task.task_ref, prepare=self.prepare_for(intake))

        self.assertEqual(outcome.decision, "finish")
        records = self.fx.records(LOOP_FILE)
        self.assertGreaterEqual(len(records), 2, "one ACT tick + one terminal tick")
        for record in records:
            self.assertEqual(record["schema"], "cosmos.trigger-record/1")
            self.assertEqual(record["capability"], "objective-loop-controller")
            self.assertEqual(record["trigger"], "runtime:objective-loop-tick")
            self.assertEqual(
                record["source"],
                "runtime/cosmos_runtime/controller.py ObjectiveLoopController.run")
            self.assertEqual(record["head_sha"], self.fx.sha, "head_sha must match HEAD")
            self.assertTrue(record["ts"])
            self.assertEqual(record["detail"]["task_ref"], intake.task.task_ref)
            for key in ("cycle", "decision", "outcome"):
                self.assertIn(key, record["detail"])

        decisions = [r["detail"]["decision"] for r in records]
        self.assertIn("act", decisions, "the driven ACT tick is recorded")
        self.assertIn("finish", decisions, "the terminal tick is recorded")
        terminal = [r for r in records if r["detail"]["decision"] == "finish"][0]
        self.assertEqual(terminal["result"], "finish")
        self.assertEqual(terminal["detail"]["cycle"], outcome.cycles)
        self.assertEqual(terminal["detail"]["task_ref"], intake.task.task_ref)

    def test_loop_firing_never_raises_when_record_trigger_is_sabotaged(self):
        intake = self.intake()
        with mock.patch(
            "tools.cosmos_session_start.record_trigger",
            side_effect=RuntimeError("trigger store is down"),
        ):
            outcome = self.engine().run_objective(
                task_ref=intake.task.task_ref, prepare=self.prepare_for(intake))
        self.assertEqual(outcome.decision, "finish")
        self.assertEqual(self.fx.records(LOOP_FILE), [], "no record, no crash")

    # -- row #7: objective convergence -------------------------------------

    def test_real_intake_fires_objective_convergence_record_with_head_sha(self):
        intake = self.intake()
        records = self.fx.records(CONV_FILE)
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record["schema"], "cosmos.trigger-record/1")
        self.assertEqual(record["capability"], "objective-convergence")
        self.assertEqual(record["trigger"], "runtime:objective-convergence")
        self.assertEqual(
            record["source"], "runtime/cosmos_runtime/services.py intake_objective")
        self.assertEqual(record["head_sha"], self.fx.sha)
        self.assertEqual(record["result"], "converged")
        self.assertEqual(record["detail"]["objective_id"], intake.task.task_ref)
        self.assertEqual(record["detail"]["verdict"], "converged")
        self.assertEqual(record["detail"]["spine"], "unlinked")
        self.assertIsNone(record["detail"]["obligation_ref"])

    def test_intake_with_a_broken_spine_link_fires_not_converged(self):
        self.write_spine()
        intake = self.intake(obligation_ref="OBL-NOT-IN-LEDGER")
        records = self.fx.records(CONV_FILE)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["result"], "not-converged")
        self.assertEqual(records[0]["detail"]["spine"], "missing")
        self.assertEqual(records[0]["detail"]["objective_id"], intake.task.task_ref)
        self.assertEqual(records[0]["head_sha"], self.fx.sha)

    def test_real_convergence_check_fires_record_matching_the_report(self):
        report = C.check(self.fx.root)
        records = self.fx.records(CONV_FILE)
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(
            record["source"], "tools/cosmos_objective_convergence.py check")
        self.assertEqual(record["head_sha"], self.fx.sha)
        expected = "converged" if not report["divergences"] else "not-converged"
        self.assertEqual(record["result"], expected)
        self.assertEqual(record["detail"]["divergences"], len(report["divergences"]))

    def test_convergence_check_fires_not_converged_on_a_real_divergence(self):
        self.write_spine()
        now = "2026-09-29T00:00:00+00:00"
        from runtime.cosmos_runtime.model import TaskRecord, TaskState
        self.store.create_task(TaskRecord(
            task_ref="task:drift", objective="x", task_state=TaskState.PENDING,
            completion_evidence_refs=[], requested_by_ref=ACTOR,
            environment_ref="cosmos:test", scope_refs=[],
            idempotency_key="c1-trigger-drift", created_at=now, updated_at=now))
        self.store.link_obligation("task:drift", "OBL-NOT-IN-LEDGER")

        report = C.check(self.fx.root)
        self.assertEqual([d["kind"] for d in report["divergences"]],
                         [C.MISSING_OBLIGATION])
        records = self.fx.records(CONV_FILE)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["result"], "not-converged")
        self.assertEqual(records[0]["detail"]["kinds"], [C.MISSING_OBLIGATION])
        self.assertEqual(records[0]["detail"]["linked"], 1)
        self.assertEqual(records[0]["head_sha"], self.fx.sha)

    def test_convergence_firing_never_raises_when_record_trigger_is_sabotaged(self):
        with mock.patch(
            "tools.cosmos_session_start.record_trigger",
            side_effect=RuntimeError("trigger store is down"),
        ):
            intake = self.intake(obligation_ref="OBL-NOT-IN-LEDGER")
            report = C.check(self.fx.root)
        self.assertIsNotNone(intake.task)
        self.assertIn("divergences", report)
        self.assertEqual(self.fx.records(CONV_FILE), [], "no record, no crash")

    # -- both rows: records stay in gitignored runtime state ---------------

    def test_records_land_only_in_gitignored_triggers_state(self):
        intake = self.intake()
        self.engine().run_objective(
            task_ref=intake.task.task_ref, prepare=self.prepare_for(intake))
        C.check(self.fx.root)

        self.assertTrue(self.fx.records(LOOP_FILE))
        self.assertTrue(self.fx.records(CONV_FILE))
        self.assertEqual(
            self.fx.dirty(), "",
            "firing records must never dirty the checkout (.cosmos/ is gitignored)")

        repo_root = Path(__file__).resolve().parents[2]
        for rel in (LOOP_FILE, CONV_FILE):
            proc = subprocess.run(
                ["git", "-C", str(repo_root), "check-ignore", "-q", rel],
                capture_output=True,
            )
            self.assertEqual(
                proc.returncode, 0, f"{rel} must be gitignored in the real checkout")


if __name__ == "__main__":
    unittest.main()
