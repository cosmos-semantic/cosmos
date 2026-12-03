"""LC1.17 — the ObjectiveLoopController drives the REAL execution path.

DEC-2026-0927-01 (Live Means Live): a controller that is implemented but not
wired into the live run path is dormant, not delivered. These tests exercise
`ExecutionEngine.run_objective` itself — real intake, real authorization, real
adapters, real Invariant-1 result observation — and prove that runtime
task/obligation convergence is *performed* on that path (state advancing from
observed results, agreement with the spine verified and recorded) rather than
merely detectable afterwards by a read-only checker.
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
import uuid
from pathlib import Path

from runtime.cosmos_runtime import (
    ActionRequest,
    ActorRequest,
    ActorResponse,
    AdapterRegistry,
    AdapterResult,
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
from runtime.cosmos_runtime.controller import ObjectiveLoopController
from runtime.cosmos_runtime.execution import (
    OBJECTIVE_CONVERGED_EVENT,
    OBJECTIVE_DIVERGENCE_EVENT,
    PreparedCycle,
)
from runtime.cosmos_runtime.ids import new_runtime_id
from runtime.cosmos_runtime.model import RESULT_OBSERVED_EVENT, ExecutionState, TaskState, utc_now
from tools import cosmos_objective_convergence as C
from tools import cosmos_obligations as O

ACTOR = "cosmos:test:actor"
RESOURCE = "tool:echo"
OBLIGATION_DONE = "OBL-LC1-LIVE17"   # spine says claimed-done -> never "OPEN"
OBLIGATION_OPEN = "OBL-LC1-LIVE17B"  # spine says open -> completing would be drift


def _write_spine(root: Path) -> None:
    """A minimal, hash-chained obligation ledger for an isolated checkout.

    The runtime only ever *reads* this spine; nothing in the objective path
    writes it (obligation closure belongs to the obligation process).
    """
    (root / "governance" / "obligations").mkdir(parents=True, exist_ok=True)
    (root / "governance" / "obligations" / "sources.json").write_text("{}", encoding="utf-8")
    now = "2026-09-27T00:00:00Z"
    O._append_events(root, [
        {"event": "OPENED", "ts": now, "obligation_id": OBLIGATION_DONE,
         "namespace": "LC1", "local_id": "LIVE17", "kind": "work-unit"},
        {"event": "CITATION_ADDED", "ts": now, "obligation_id": OBLIGATION_DONE,
         "citation_key": "docs/LC1.17.md#1",
         "citation": {"path": "docs/LC1.17.md", "line": 1, "state": "done",
                      "kind": "checkbox", "statement": "LC1.17 live activation",
                      "heading": "", "severity": None, "fingerprint": "sha256:lc117a"}},
        {"event": "OPENED", "ts": now, "obligation_id": OBLIGATION_OPEN,
         "namespace": "LC1", "local_id": "LIVE17B", "kind": "work-unit"},
        {"event": "CITATION_ADDED", "ts": now, "obligation_id": OBLIGATION_OPEN,
         "citation_key": "docs/LC1.17.md#2",
         "citation": {"path": "docs/LC1.17.md", "line": 2, "state": "open",
                      "kind": "checkbox", "statement": "still open in the sources",
                      "heading": "", "severity": None, "fingerprint": "sha256:lc117b"}},
    ])


def _echo(authorized) -> AdapterResult:
    return AdapterResult(
        actual_action="tool.invoke",
        actual_resource_ref=RESOURCE,
        actual_parameters=dict(authorized.effect.parameters),
        output={"value": authorized.effect.parameters.get("value")},
        evidence=({"kind": "tool_receipt", "verified": True},),
    )


class ObjectiveLivePathTests(unittest.TestCase):
    """The objective path itself, not an isolated probe."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="cosmos-objective-live-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.root = Path(self.tmp)
        _write_spine(self.root)
        self.services = build_services(RuntimeConfig(
            database_path=self.root / ".cosmos" / "runtime.sqlite3",
            environment_ref="cosmos:test"))
        self.store = self.services.store
        self.state = {"capabilities": [], "approvals": [], "delegations": []}
        self.authorization = AuthorizationGateway(self.services, lambda _: self.state)
        self.adapters = AdapterRegistry()
        self.adapters.register("tool.invoke", _echo)
        self.current_episode: dict[str, str | None] = {"id": None}
        self.verifier_calls = {"n": 0}

    # -- fixtures ---------------------------------------------------------

    def intake(self, obligation_ref: str | None = None):
        result = self.services.intake_objective(ObjectiveRequest(
            objective="drive a real objective end to end",
            requester_ref=ACTOR,
            execution_actor_ref=ACTOR,
            environment_ref="cosmos:test",
            idempotency_key=f"lc117-{uuid.uuid4().hex}",
            obligation_ref=obligation_ref,
        ))
        self.state["capabilities"].append({
            "capability_id": "cap:echo",
            "grantee_refs": [ACTOR],
            "action": "tool.invoke",
            "decision": "allow",
            "resources": [RESOURCE],
            "constraints": {},
            "task_ref": result.task.task_ref,
        })
        return result

    def engine(self, *, responses, verified_from_call: int = 1, controller=None) -> ExecutionEngine:
        actor = DeterministicActorAdapter(
            ModelProfile(adapter_id="test", provider="test", model="test"),
            responses=responses,
        )

        def hook(task, effects, evidence, artifacts):
            return [EvidenceRecord(
                evidence_ref=new_runtime_id("verify"),
                episode_id=self.current_episode["id"],
                evidence_kind="verification",
                source_ref=task.task_ref,
                data={"verified_effects": [x.performed_effect_id for x in effects]},
                verified=True,
                recorded_at=utc_now(),
            )]

        def verifier(task, effects, evidence, artifacts) -> CompletionDecision:
            self.verifier_calls["n"] += 1
            refs = tuple(
                e.evidence_ref for e in evidence
                if e.evidence_kind == "verification" and e.verified
            )
            ok = bool(refs) and self.verifier_calls["n"] >= verified_from_call
            return CompletionDecision(
                ok, "independent verification present" if ok else "verification pending", refs)

        return ExecutionEngine(
            services=self.services,
            actor=actor,
            authorization=self.authorization,
            adapters=self.adapters,
            completion_verifier=verifier,
            verification_hook=hook,
            controller=controller,
        )

    def prepare(self, intake):
        """The live preparation step: ready the episode and derive the envelope.

        Cycle 1 reuses intake's episode; every later cycle opens a real new
        episode for the same task, exactly as a repeated run of the objective
        would.
        """
        state = {"n": 0}

        def _prepare(task_ref: str) -> PreparedCycle:
            if state["n"] == 0:
                episode_id = intake.episode_id
                self.store.transition_episode(
                    episode_id, ExecutionState.PREPARING, expected_state=ExecutionState.CREATED)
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
            self.current_episode["id"] = episode_id
            return PreparedCycle(
                episode_id=episode_id,
                actor_request=ActorRequest(objective="drive a real objective end to end"),
                expected_envelope_digest=envelope.envelope_digest,
            )

        return _prepare

    @staticmethod
    def act_then_stop() -> list[ActorResponse]:
        """One real effect, then the actor stops (consumed within one run())."""
        return [
            ActorResponse(
                action_requests=(
                    ActionRequest("r1", "tool.invoke", RESOURCE, {"value": 3}, "echo"),
                ),
                finish_reason="tool_calls"),
            ActorResponse(text="done", finish_reason="stop"),
        ]

    def events_for(self, task_ref: str) -> list:
        episode = self.store.get_latest_episode_for_task(task_ref)
        assert episode is not None
        return self.store.list_events(episode.episode_id)

    # -- the controller drives the real engine ----------------------------

    def test_controller_drives_real_engine_to_verified_completion(self):
        intake = self.intake()
        controller = self.services.controller()
        # verification only lands on the second cycle: cycle 1 must BLOCK, the
        # controller must decide REPAIR, and cycle 2 must actually run.
        engine = self.engine(
            responses=self.act_then_stop() + [ActorResponse(text="done", finish_reason="stop")],
            verified_from_call=2,
            controller=controller,
        )
        outcome = engine.run_objective(
            task_ref=intake.task.task_ref, prepare=self.prepare(intake))

        self.assertIs(engine.controller, controller,
                      "the live engine must drive the controller it was built with")
        self.assertIsInstance(engine.controller, ObjectiveLoopController)
        self.assertEqual(outcome.decision, "finish")
        self.assertEqual(outcome.cycles, 2,
                         "ONE run_objective() drove two real execution cycles")
        self.assertIn("repair", outcome.history,
                      "the controller — not the caller — decided to repair after an "
                      "unverified cycle")

        task = self.store.get_task(intake.task.task_ref)
        self.assertEqual(task.task_state, TaskState.COMPLETED)
        self.assertTrue(task.completion_evidence_refs)
        self.assertEqual(sorted(outcome.evidence_refs),
                         sorted(task.completion_evidence_refs))
        self.assertTrue(outcome.converged,
                        "unlinked objective: task state == observed evidence")

        # both cycles really executed through the engine: a performed effect on
        # the blocked episode, a recorded result observation on the completed one.
        first = self.store.get_episode(intake.episode_id)
        self.assertEqual(first.state, ExecutionState.SUSPENDED)
        latest = self.store.get_latest_episode_for_task(intake.task.task_ref)
        self.assertEqual(latest.state, ExecutionState.COMPLETED)
        kinds = {e.event_type for e in self.store.list_events(latest.episode_id)}
        self.assertIn(RESULT_OBSERVED_EVENT, kinds)
        self.assertIn("runtime.effect.performed",
                      {e.event_type for e in self.store.list_events(intake.episode_id)})

    def test_engine_constructs_a_controller_by_default_and_accepts_one(self):
        default_engine = ExecutionEngine(
            services=self.services,
            actor=DeterministicActorAdapter(
                ModelProfile(adapter_id="t", provider="t", model="t"), responses=[]),
            authorization=self.authorization,
            adapters=self.adapters,
        )
        self.assertIsInstance(default_engine.controller, ObjectiveLoopController)
        self.assertIs(default_engine.controller.store, self.store)

        explicit = self.services.controller()
        explicit_engine = ExecutionEngine(
            services=self.services,
            actor=DeterministicActorAdapter(
                ModelProfile(adapter_id="t", provider="t", model="t"), responses=[]),
            authorization=self.authorization,
            adapters=self.adapters,
            controller=explicit,
        )
        self.assertIs(explicit_engine.controller, explicit)

    def test_live_construction_sites_pass_the_controller(self):
        root = Path(__file__).resolve().parents[2]
        sites = (
            "tools/cosmos15_operator.py",
            "tools/reference_environment_harness.py",
            "tools/reference_self_hosting_environment.py",
        )
        for rel in sites:
            text = (root / rel).read_text(encoding="utf-8")
            calls = []
            start = 0
            while True:
                idx = text.find("ExecutionEngine(", start)
                if idx < 0:
                    break
                open_paren = idx + len("ExecutionEngine(") - 1
                depth, j = 1, open_paren + 1
                while j < len(text) and depth:
                    if text[j] == "(":
                        depth += 1
                    elif text[j] == ")":
                        depth -= 1
                    j += 1
                calls.append(text[idx:j])
                start = j
            self.assertTrue(calls, f"{rel} no longer constructs an ExecutionEngine")
            for call in calls:
                self.assertIn("controller=", call,
                              f"{rel} does not pass the ObjectiveLoopController into the "
                              "ExecutionEngine it constructs")

    # -- evidence-gated completion (Invariant 1) on the real path ----------

    def test_completion_without_any_evidence_is_rejected(self):
        intake = self.intake()
        self.store.complete_task(
            intake.task.task_ref, evidence_refs=[], result_summary="trust me")
        ran = {"n": 0}

        def prepare(task_ref: str) -> PreparedCycle:
            ran["n"] += 1
            raise AssertionError("a terminal task must not trigger another ACT cycle")

        engine = self.engine(responses=[])
        outcome = engine.run_objective(
            task_ref=intake.task.task_ref, prepare=prepare)

        self.assertEqual(outcome.decision, "escalate")
        self.assertTrue(outcome.requires_human)
        self.assertFalse(outcome.converged)
        self.assertEqual(ran["n"], 0, "no cycle may run for an already-terminal claim")
        self.assertTrue(outcome.divergences)
        self.assertIn("Invariant 1", outcome.reason)
        kinds = {e.payload.get("kind") for e in self.events_for(intake.task.task_ref)
                 if e.event_type == OBJECTIVE_DIVERGENCE_EVENT}
        self.assertIn("unobserved_completion", kinds)

    def test_completion_with_evidence_but_no_observed_result_is_rejected(self):
        # The task even carries evidence refs — but no episode ever recorded a
        # `runtime.result.observed` event, so the completion is a claim.
        intake = self.intake()
        self.store.complete_task(
            intake.task.task_ref, evidence_refs=["ev:claimed"], result_summary="claimed")
        engine = self.engine(responses=[])
        outcome = engine.run_objective(
            task_ref=intake.task.task_ref, prepare=lambda ref: None)

        self.assertEqual(outcome.decision, "escalate")
        self.assertFalse(outcome.converged)
        self.assertIn("no result was observed", outcome.reason)
        self.assertEqual(self.store.get_task(intake.task.task_ref).task_state,
                         TaskState.COMPLETED, "the store state is untouched; only the "
                                              "objective verdict is refused")

    # -- objective-level convergence with the obligation spine -------------

    def test_live_objective_converges_with_the_obligation_spine(self):
        intake = self.intake(obligation_ref=OBLIGATION_DONE)
        engine = self.engine(responses=self.act_then_stop())
        outcome = engine.run_objective(
            task_ref=intake.task.task_ref, prepare=self.prepare(intake))

        self.assertEqual(outcome.decision, "finish")
        self.assertEqual(outcome.cycles, 1)
        self.assertTrue(outcome.converged)
        self.assertEqual(outcome.obligation_ref, OBLIGATION_DONE)
        self.assertEqual(outcome.spine_state, "CLAIMED_UNCERTIFIED")
        self.assertEqual(outcome.divergences, [])
        self.assertTrue(outcome.evidence_refs)

        converged = [e for e in self.events_for(intake.task.task_ref)
                     if e.event_type == OBJECTIVE_CONVERGED_EVENT]
        self.assertEqual(len(converged), 1, "the convergence act is recorded durably")
        payload = converged[0].payload
        self.assertEqual(payload["obligation_ref"], OBLIGATION_DONE)
        self.assertEqual(payload["spine_state"], "CLAIMED_UNCERTIFIED")
        self.assertTrue(payload["evidence_refs"])
        self.assertEqual(payload["task_ref"], intake.task.task_ref)

        # the read-only checker agrees with what the live path already did
        report = C.check(self.root)
        self.assertEqual(report["divergences"], [])
        self.assertGreaterEqual(report["linked"], 1)

    def test_spine_disagreement_is_surfaced_by_the_live_path_not_hidden(self):
        intake = self.intake(obligation_ref=OBLIGATION_OPEN)
        engine = self.engine(responses=self.act_then_stop())
        outcome = engine.run_objective(
            task_ref=intake.task.task_ref, prepare=self.prepare(intake))

        # The work is done and observed, so the loop terminates honestly...
        self.assertEqual(outcome.decision, "finish")
        self.assertEqual(self.store.get_task(intake.task.task_ref).task_state,
                         TaskState.COMPLETED)
        # ...but convergence is NOT claimed, and the disagreement is durable.
        self.assertFalse(outcome.converged)
        self.assertTrue(outcome.requires_human)
        self.assertEqual(outcome.spine_state, "OPEN")
        self.assertTrue(any("still OPEN" in d for d in outcome.divergences))
        kinds = {e.payload.get("kind") for e in self.events_for(intake.task.task_ref)
                 if e.event_type == OBJECTIVE_DIVERGENCE_EVENT}
        self.assertIn("state_drift", kinds)
        drifted = [e for e in self.events_for(intake.task.task_ref)
                   if e.event_type == OBJECTIVE_DIVERGENCE_EVENT
                   and e.payload.get("kind") == "state_drift"]
        self.assertTrue(drifted[0].payload.get("evidence_refs"),
                        "the divergence record carries the evidence reconciliation needs")

        report = C.check(self.root)
        self.assertIn(C.STATE_DRIFT, {d["kind"] for d in report["divergences"]})

    def test_broken_spine_link_is_refused_before_any_cycle_runs(self):
        intake = self.intake(obligation_ref="OBL-NOT-IN-LEDGER")
        ran = {"n": 0}

        def prepare(task_ref: str) -> PreparedCycle:
            ran["n"] += 1
            raise AssertionError("a broken obligation link must be refused before ACT")

        engine = self.engine(responses=self.act_then_stop())
        outcome = engine.run_objective(
            task_ref=intake.task.task_ref, prepare=prepare)

        self.assertEqual(outcome.decision, "escalate")
        self.assertEqual(outcome.cycles, 0)
        self.assertEqual(ran["n"], 0)
        self.assertFalse(outcome.converged)
        self.assertTrue(any("absent from the ledger" in d for d in outcome.divergences))
        kinds = {e.payload.get("kind") for e in self.events_for(intake.task.task_ref)
                 if e.event_type == OBJECTIVE_DIVERGENCE_EVENT}
        self.assertIn("missing_obligation", kinds)


if __name__ == "__main__":
    unittest.main()
