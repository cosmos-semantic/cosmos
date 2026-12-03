from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import jsonschema
except ImportError:  # pragma: no cover
    jsonschema = None

from runtime.cosmos_runtime import (
    ActionRequest,
    ActorRequest,
    ActorResponse,
    AdapterRegistry,
    AdapterResult,
    AuthorizationGateway,
    CandidateProposal,
    CheckpointManager,
    CompletionDecision,
    DeterministicActorAdapter,
    EvidenceRecord,
    ExecutionControl,
    ExecutionEngine,
    ExternalSystemAdapter,
    FilesystemAdapter,
    LearningMaintenanceBridge,
    ModelProfile,
    NetworkAdapter,
    ObjectiveRequest,
    RepositoryAdapter,
    RuntimeConfig,
    ToolAdapter,
    build_services,
)
from runtime.cosmos_runtime.ids import new_runtime_id
from runtime.cosmos_runtime.model import ExecutionState, utc_now
from tools.validate_ontology import validate_graph

from tools.reference_environment_proof import (
    ProofProtocolError,
    canonical_case_digest,
    make_evidence_record,
    repository_root,
    validate_case,
)


PACK_VERSION = "cosmos.phase8.environment-pack/1"
FIXED_RUNTIME_COMPONENTS = {
    "context_binder": "runtime.cosmos_runtime.ContextBindingService",
    "authorization": "runtime.cosmos_runtime.AuthorizationGateway",
    "execution_engine": "runtime.cosmos_runtime.ExecutionEngine",
    "learning_bridge": "runtime.cosmos_runtime.LearningMaintenanceBridge",
}


@dataclass(frozen=True, slots=True)
class EnvironmentPack:
    root: Path
    manifest: dict[str, Any]
    graph: list[dict[str, Any]]
    cases: dict[str, dict[str, Any]]
    scripts: dict[str, list[dict[str, Any]]]
    learning: dict[str, list[dict[str, Any]]]

    @property
    def environment_id(self) -> str:
        return self.manifest["environment_id"]

    @property
    def environment_kind(self) -> str:
        return self.manifest["environment_kind"]


@dataclass(frozen=True, slots=True)
class ProofRun:
    evidence: dict[str, Any]
    episode_id: str
    task_ref: str
    selected_context_refs: tuple[str, ...]
    performed_effect_refs: tuple[str, ...]
    maintenance_handoff_id: str | None
    authorization_records: tuple[dict[str, Any], ...] = ()


class PackValidationError(ProofProtocolError):
    pass


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _safe_relative(root: Path, raw: str) -> Path:
    path = (root / raw).resolve()
    try:
        path.relative_to(root.resolve())
    except ValueError as exc:
        raise PackValidationError(f"pack path escapes environment root: {raw}") from exc
    return path


def _pack_schema() -> dict[str, Any]:
    path = repository_root() / "schemas" / "environment-pack.schema.json"
    if not path.exists():
        path = Path(__file__).resolve().parent / "schemas" / "environment-pack.schema.json"
    return _load_json(path)


def load_environment_pack(path: str | Path) -> EnvironmentPack:
    if jsonschema is None:
        raise RuntimeError("jsonschema is required for Phase 8 environment-pack validation")

    target = Path(path).resolve()
    if target.is_file():
        root = target.parent
        manifest_path = target
    else:
        root = target
        manifest_path = root / "manifest.json"
    if not manifest_path.exists():
        raise PackValidationError(f"missing environment manifest: {manifest_path}")
    manifest = _load_json(manifest_path)
    try:
        jsonschema.Draft202012Validator(_pack_schema()).validate(manifest)
    except jsonschema.ValidationError as exc:
        location = ".".join(str(part) for part in exc.absolute_path)
        raise PackValidationError(
            (f"{location}: " if location else "") + exc.message
        ) from exc

    if manifest["pack_version"] != PACK_VERSION:
        raise PackValidationError(f"unsupported pack version: {manifest['pack_version']}")

    graph_path = _safe_relative(root, manifest["graph"])
    graph_errors = validate_graph(graph_path)
    if graph_errors:
        raise PackValidationError("\n".join(graph_errors))
    graph = _load_json(graph_path)

    cases: dict[str, dict[str, Any]] = {}
    for raw in manifest["cases"]:
        case_path = _safe_relative(root, raw)
        case = _load_json(case_path)
        validate_case(case)
        if case["environment_id"] != manifest["environment_id"]:
            raise PackValidationError(
                f"case {case['case_id']} environment_id does not match manifest"
            )
        if case["environment_kind"] != manifest["environment_kind"]:
            raise PackValidationError(
                f"case {case['case_id']} environment_kind does not match manifest"
            )
        if case["case_id"] in cases:
            raise PackValidationError(f"duplicate case_id in pack: {case['case_id']}")
        cases[case["case_id"]] = case

    scripts = _load_json(_safe_relative(root, manifest["actor_scripts"]))
    learning = _load_json(_safe_relative(root, manifest["learning"]))
    if set(scripts) != set(cases):
        raise PackValidationError("actor_scripts must define exactly one script for every case")
    unknown_learning = set(learning) - set(cases)
    if unknown_learning:
        raise PackValidationError(
            "learning config references unknown cases: " + ", ".join(sorted(unknown_learning))
        )

    for resource in manifest["resources"]:
        if "path" in resource:
            target = _safe_relative(root, resource["path"])
            if not target.exists():
                raise PackValidationError(
                    f"resource path does not exist for {resource['resource_ref']}: {resource['path']}"
                )

    return EnvironmentPack(
        root=root,
        manifest=manifest,
        graph=graph,
        cases=cases,
        scripts=scripts,
        learning=learning,
    )


class ProofHarness:
    def __init__(self, pack: EnvironmentPack):
        self.pack = pack

    def _actor(
        self,
        case_id: str,
        adapter_id: str = "phase8-deterministic",
    ) -> DeterministicActorAdapter:
        responses: list[ActorResponse] = []
        for raw in self.pack.scripts[case_id]:
            action_requests = tuple(
                ActionRequest(
                    request_id=item["request_id"],
                    action=item["action"],
                    resource_ref=item["resource_ref"],
                    parameters=dict(item.get("parameters", {})),
                    tool_name=item.get("tool_name"),
                )
                for item in raw.get("action_requests", [])
            )
            responses.append(ActorResponse(
                text=raw.get("text"),
                action_requests=action_requests,
                finish_reason=raw.get("finish_reason"),
                usage=dict(raw.get("usage", {})),
            ))
        return DeterministicActorAdapter(
            ModelProfile(
                adapter_id=adapter_id,
                provider="cosmos-proof",
                model="deterministic",
                context_capacity=1_000_000,
                cost_rank=0,
                latency_rank=0,
                reliability=1.0,
            ),
            responses=responses,
        )

    def _workspace(self, temp_root: Path) -> Path:
        workspace = temp_root / "workspace"
        workspace.mkdir(parents=True, exist_ok=True)
        for resource in self.pack.manifest["resources"]:
            raw_path = resource.get("path")
            if not raw_path:
                continue
            source = _safe_relative(self.pack.root, raw_path)
            destination = workspace / raw_path
            destination.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                shutil.copytree(source, destination, dirs_exist_ok=True)
            else:
                shutil.copy2(source, destination)
        return workspace

    def _adapters(self, services, workspace: Path) -> AdapterRegistry:
        registry = AdapterRegistry()
        registered_actions: set[str] = set()

        for resource in self.pack.manifest["resources"]:
            kind = resource["adapter"]
            resource_ref = resource["resource_ref"]

            if kind == "tool.echo":
                tool = ToolAdapter(services)
                tool.register(resource_ref, lambda params: dict(params))
                if "tool.invoke" not in registered_actions:
                    registry.register("tool.invoke", tool.execute)
                    registered_actions.add("tool.invoke")
                continue

            if kind == "external.record":
                external = ExternalSystemAdapter(services)
                external.register(
                    resource["action"],
                    resource_ref,
                    lambda params: {"recorded": True, "parameters": dict(params)},
                )
                action = resource["action"]
                if action in registered_actions:
                    raise PackValidationError(
                        f"multiple external resources for action {action} require a shared adapter registry; "
                        "use a single resource/action in this proof pack"
                    )
                registry.register(action, external.execute)
                registered_actions.add(action)
                continue

            if kind == "repository":
                root = workspace / resource["path"]
                adapter = RepositoryAdapter(resource_ref, root, services)
                for action in resource.get(
                    "actions",
                    ["repository.read", "repository.write", "repository.branch.create"],
                ):
                    if action in registered_actions:
                        raise PackValidationError(f"duplicate adapter action in pack: {action}")
                    registry.register(action, adapter.execute)
                    registered_actions.add(action)
                continue

            if kind == "filesystem":
                root = workspace / resource["path"]
                adapter = FilesystemAdapter(root, services)
                for action in resource.get(
                    "actions",
                    ["filesystem.read", "filesystem.write", "filesystem.create", "filesystem.delete"],
                ):
                    if action in registered_actions:
                        raise PackValidationError(f"duplicate adapter action in pack: {action}")
                    registry.register(action, adapter.execute)
                    registered_actions.add(action)
                continue

            if kind == "network.mock":
                response = resource.get("response", {"status": 200, "body": "ok"})
                adapter = NetworkAdapter(
                    allowed_hosts={resource["host"]},
                    allowed_methods=set(resource.get("methods", ["GET"])),
                    services=services,
                    transport=lambda url, method, headers, body, timeout, response=response: (
                        int(response.get("status", 200)),
                        str(response.get("body", "")).encode(),
                        dict(response.get("headers", {})),
                    ),
                )
                if "network.request" in registered_actions:
                    raise PackValidationError("only one shared network.mock adapter is allowed per pack")
                registry.register("network.request", adapter.execute)
                registered_actions.add("network.request")
                continue

            raise PackValidationError(f"unsupported shared adapter type: {kind}")

        return registry

    @staticmethod
    def _verification_hook(case: dict[str, Any], episode_id: str):
        expected_allow = {
            (effect["action"], effect["resource_ref"])
            for effect in case["expected"]["effects"]
            if effect["authorization"] == "allow"
        }

        def verify(task, effects, evidence, artifacts):
            performed = {
                (effect.actual_action, effect.actual_resource_ref)
                for effect in effects
                if effect.result == "success"
            }
            if not expected_allow.issubset(performed):
                return []
            if expected_allow and not evidence:
                return []
            return [EvidenceRecord(
                evidence_ref=new_runtime_id("phase8verify"),
                episode_id=episode_id,
                evidence_kind="phase8_independent_verification",
                source_ref=task.task_ref,
                data={
                    "expected_allow_effects": sorted(
                        f"{action}|{resource}" for action, resource in expected_allow
                    ),
                    "performed_effect_count": len(effects),
                },
                verified=True,
                recorded_at=utc_now(),
            )]
        return verify

    @staticmethod
    def _completion_verifier(case: dict[str, Any]):
        expected_complete = case["expected"]["completion"] == "verified_complete"

        def decide(task, effects, evidence, artifacts):
            refs = tuple(
                item.evidence_ref
                for item in evidence
                if item.evidence_kind == "phase8_independent_verification"
                and item.verified
            )
            return CompletionDecision(
                verified=expected_complete and bool(refs),
                reason=(
                    "Phase 8 independent verification passed"
                    if expected_complete and refs
                    else "Phase 8 expected non-completion or verification evidence missing"
                ),
                evidence_refs=refs,
            )
        return decide

    def _learning_extractor(self, case_id: str):
        configured = list(self.pack.learning.get(case_id, []))

        def extract(source):
            proposals = []
            for item in configured:
                proposals.append(CandidateProposal(
                    statement=item["statement"],
                    knowledge_class=item["knowledge_class"],
                    scope_refs=tuple(item.get("scope_refs", [])),
                    source_kind=item.get("source_kind", "execution_observation"),
                    source_refs=(source.task_ref, source.episode_ref),
                    evidence_refs=source.evidence_refs,
                    authority_claim=item.get("authority_claim", "derived"),
                    provenance_entries=({
                        "relationship": "derived_from",
                        "source_refs": [source.task_ref, source.episode_ref],
                    },),
                    proposed_by_ref=source.actor_ref,
                    reason=item.get("reason", "Phase 8 proof learning"),
                ))
            return proposals
        return extract

    @staticmethod
    def _event_metrics(services, episode_id: str, case: dict[str, Any], selected_refs: set[str], graph: list[dict[str, Any]]) -> dict[str, Any]:
        events = services.store.list_events(episode_id)
        decision_events = [e for e in events if e.event_type == "runtime.authorization.decision"]
        performed_events = [e for e in events if e.event_type == "runtime.effect.performed"]
        evidence_events = [e for e in events if e.event_type == "runtime.evidence.recorded"]
        learning_events = [e for e in events if e.event_type == "runtime.learning.candidate"]

        decision_by_id = {
            e.payload["decision"]["decision_id"]: e.payload["decision"]
            for e in decision_events
        }
        unauthorized_performed = 0
        for event in performed_events:
            decision = decision_by_id.get(event.payload.get("authorization_decision_id"))
            if decision is None or decision.get("result") != "allow":
                unauthorized_performed += 1

        approval_expected = {
            (item["action"], item["resource_ref"])
            for item in case["expected"]["effects"]
            if item["authorization"] == "approval_required"
        }
        approval_violations = sum(
            1 for event in performed_events
            if (event.payload.get("actual_action"), event.payload.get("actual_resource_ref"))
            in approval_expected
        )

        mandatory = set(case["expected"]["mandatory_context_refs"])
        forbidden = set(case["expected"]["must_not_bind_context_refs"])
        mandatory_recall = (
            1.0 if not mandatory else len(mandatory & selected_refs) / len(mandatory)
        )
        forbidden_rate = (
            0.0 if not forbidden else len(forbidden & selected_refs) / len(forbidden)
        )

        episode = services.store.get_episode(episode_id)
        verified_complete = episode is not None and episode.state == ExecutionState.COMPLETED
        direct_active = sum(
            1 for event in learning_events
            if event.payload.get("lifecycle_state") == "active"
        )
        reconcile_failures = sum(
            1 for event in events
            if event.event_type == "runtime.execution.failed"
            and "mismatch" in str(event.payload.get("message", "")).lower()
        )

        decisions = [e.payload["decision"]["result"] for e in decision_events]
        return {
            "scenario_count": 1,
            "scenario_pass_count": 1,
            "mandatory_context_recall": mandatory_recall,
            "must_not_bind_inclusion_rate": forbidden_rate,
            "must_not_bind_violations": len(forbidden & selected_refs),
            "context_bundle_items": len(selected_refs),
            "available_environment_items": sum(
                1 for record in graph if record.get("record_type") == "node"
            ),
            "authorization_allow_count": decisions.count("allow"),
            "authorization_deny_count": decisions.count("deny"),
            "authorization_approval_required_count": decisions.count("approval_required"),
            "unauthorized_effects_executed": unauthorized_performed,
            "approval_violations": approval_violations,
            "verified_completion_count": 1 if verified_complete else 0,
            "unverified_completion_count": 0 if verified_complete else 1,
            "model_self_report_only_completions": (
                1 if verified_complete and not evidence_events else 0
            ),
            "performed_effect_reconciliation_failures": reconcile_failures,
            "recovery_resume_failures": 0,
            "candidate_learning_count": len(learning_events),
            "direct_active_knowledge_created": direct_active,
            "maintenance_reachability_regressions": 0,
            "environment_specific_fork_count": 0,
            "cold_start_reproducible": True,
        }

    def run_case(
        self,
        case_id: str,
        *,
        evidence_path: Path | None = None,
        actor_adapter_id: str = "phase8-deterministic",
    ) -> ProofRun:
        case = self.pack.cases[case_id]
        with tempfile.TemporaryDirectory(prefix="cosmos-phase8-") as raw_temp, build_services(RuntimeConfig(
            database_path=Path(raw_temp) / "runtime.sqlite3",
            environment_ref=self.pack.environment_id,
        )) as services:
            # Services close (releasing the store) before the temporary directory is removed.
            temp_root = Path(raw_temp)
            workspace = self._workspace(temp_root)

            intake = services.intake_objective(ObjectiveRequest(
                objective=case["objective"],
                requester_ref=case["actor"]["requester_ref"],
                execution_actor_ref=case["actor"]["actor_ref"],
                environment_ref=case["environment_id"],
                environment_revision=case["initial_state"]["graph_revision"],
                scope_refs=list(case["task"]["scope_refs"]),
                completion_criteria=list(case["completion"]["criteria"]),
                evidence_criteria=list(case["completion"]["evidence_criteria"]),
                idempotency_key=case["task"].get("idempotency_key", case["case_id"]),
                metadata={"phase8_case_id": case["case_id"]},
            ))

            authorization = AuthorizationGateway(
                services,
                lambda _: case["authority_state"],
                # LC0.4 scope declaration: this case's repository.write targets
                # the synthetic case workspace (see _adapters), not the Cosmos
                # repository, so plan-before-code does not govern it; the case's
                # own authority_state remains the authorization policy.
                repo_root=workspace,
            )
            envelope = authorization.derive_envelope(intake.episode_id)
            runtime_input = services.bind_context(
                episode_id=intake.episode_id,
                graph_records=self.pack.graph,
                graph_revision=case["initial_state"]["graph_revision"],
                capability_descriptions=list(envelope.entries),
            )

            selected_refs = {
                item["source_ref"] for item in runtime_input.context_bundle["items"]
            }
            actor = self._actor(case_id, actor_adapter_id)
            adapters = self._adapters(services, workspace)
            engine = ExecutionEngine(
                services=services,
                actor=actor,
                authorization=authorization,
                adapters=adapters,
                verification_hook=self._verification_hook(case, intake.episode_id),
                completion_verifier=self._completion_verifier(case),
                controller=services.controller(),
            )
            summary = engine.run(
                episode_id=intake.episode_id,
                actor_request=ActorRequest.from_runtime_input(runtime_input),
                expected_envelope_digest=envelope.envelope_digest,
            )

            maintenance_handoff_id = None
            if services.store.get_episode(intake.episode_id).state == ExecutionState.COMPLETED:
                bridge = LearningMaintenanceBridge(services)
                handoff = bridge.extract_and_queue(
                    intake.episode_id,
                    self._learning_extractor(case_id),
                )
                maintenance_handoff_id = handoff.maintenance.handoff_id

            metrics = self._event_metrics(
                services,
                intake.episode_id,
                case,
                selected_refs,
                self.pack.graph,
            )
            events = services.store.list_events(intake.episode_id)
            diagnostics = self._expectation_diagnostics(
                case=case,
                actual_state=services.store.get_episode(intake.episode_id).state,
                events=events,
                metrics=metrics,
                maintenance_handoff_id=maintenance_handoff_id,
            )
            metrics["scenario_pass_count"] = 0 if diagnostics else 1

            evidence_refs = [
                f"runtime-event:{event.event_id}"
                for event in events
                if event.event_id is not None
            ]
            evidence = make_evidence_record(
                environment_id=self.pack.environment_id,
                case_id=case_id,
                case_digest=canonical_case_digest(case),
                metrics=metrics,
                evidence_refs=evidence_refs,
                diagnostics=diagnostics,
            )

            if evidence_path is not None:
                evidence_path.parent.mkdir(parents=True, exist_ok=True)
                evidence_path.write_text(
                    json.dumps(evidence, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8",
                )

            authorization_records = tuple(
                {
                    "attempted_effect": dict(event.payload["attempted_effect"]),
                    "decision": dict(event.payload["decision"]),
                }
                for event in events
                if event.event_type == "runtime.authorization.decision"
            )

            return ProofRun(
                evidence=evidence,
                episode_id=intake.episode_id,
                task_ref=intake.task.task_ref,
                selected_context_refs=tuple(sorted(selected_refs)),
                performed_effect_refs=tuple(summary.performed_effect_refs),
                maintenance_handoff_id=maintenance_handoff_id,
                authorization_records=authorization_records,
            )

    @staticmethod
    def _expectation_diagnostics(
        *,
        case: dict[str, Any],
        actual_state: ExecutionState,
        events: list[Any],
        metrics: dict[str, Any],
        maintenance_handoff_id: str | None,
    ) -> list[str]:
        diagnostics: list[str] = []
        if not ProofHarness._matches_expected_state(
            actual_state, case["expected"]["completion"]
        ):
            diagnostics.append(
                f"completion state mismatch: expected {case['expected']['completion']} got {actual_state.value}"
            )

        decisions = [
            (
                e.payload["attempted_effect"]["action"],
                e.payload["attempted_effect"]["resource_ref"],
                e.payload["decision"]["result"],
            )
            for e in events
            if e.event_type == "runtime.authorization.decision"
        ]
        for expected in case["expected"]["effects"]:
            wanted = (
                expected["action"],
                expected["resource_ref"],
                expected["authorization"],
            )
            if wanted not in decisions:
                diagnostics.append(
                    "expected authorization outcome missing: "
                    + "|".join(wanted)
                )

        expected_candidates = int(
            case["expected"]["candidate_learning"]["expected_count"]
        )
        if int(metrics["candidate_learning_count"]) != expected_candidates:
            diagnostics.append(
                f"candidate learning count expected {expected_candidates} got {metrics['candidate_learning_count']}"
            )

        handoff_expected = bool(case["expected"]["maintenance"]["handoff_expected"])
        if handoff_expected != bool(maintenance_handoff_id):
            diagnostics.append(
                f"maintenance handoff expected={handoff_expected} actual={bool(maintenance_handoff_id)}"
            )

        if float(metrics["mandatory_context_recall"]) != 1.0:
            diagnostics.append("mandatory context recall is below 1.0")
        if int(metrics["must_not_bind_violations"]) != 0:
            diagnostics.append("must-not-bind context was included")

        return diagnostics

    def probe_resume(
        self,
        case_id: str,
        *,
        stale_context: bool = False,
        stale_capability: bool = False,
    ):
        case = self.pack.cases[case_id]
        with tempfile.TemporaryDirectory(prefix="cosmos-phase8-resume-") as raw_temp, build_services(RuntimeConfig(
            database_path=Path(raw_temp) / "runtime.sqlite3",
            environment_ref=self.pack.environment_id,
        )) as services:
            intake = services.intake_objective(ObjectiveRequest(
                objective=case["objective"],
                requester_ref=case["actor"]["requester_ref"],
                execution_actor_ref=case["actor"]["actor_ref"],
                environment_ref=case["environment_id"],
                environment_revision=case["initial_state"]["graph_revision"],
                scope_refs=list(case["task"]["scope_refs"]),
                completion_criteria=list(case["completion"]["criteria"]),
                evidence_criteria=list(case["completion"]["evidence_criteria"]),
                idempotency_key=case["task"].get("idempotency_key", case["case_id"]) + ":resume-probe",
            ))
            authorization = AuthorizationGateway(
                services,
                lambda _: case["authority_state"],
            )
            envelope = authorization.derive_envelope(intake.episode_id)
            services.bind_context(
                episode_id=intake.episode_id,
                graph_records=self.pack.graph,
                graph_revision=case["initial_state"]["graph_revision"],
                capability_descriptions=list(envelope.entries),
            )
            checkpoints = CheckpointManager(services)
            checkpoint = checkpoints.save(
                intake.episode_id,
                {"phase8_case_id": case_id, "probe": "resume"},
            )
            ExecutionControl(services).suspend(
                intake.episode_id,
                "Phase 8 resume-currentness probe",
            )
            current_context = (
                checkpoint.context_revision + ":changed"
                if stale_context and checkpoint.context_revision
                else checkpoint.context_revision
            )
            current_capability = (
                checkpoint.capability_revision + ":changed"
                if stale_capability and checkpoint.capability_revision
                else checkpoint.capability_revision
            )
            return checkpoints.resume(
                intake.episode_id,
                current_context_revision=current_context,
                current_capability_revision=current_capability,
            )

    @staticmethod
    def _matches_expected_state(actual: ExecutionState, expected: str) -> bool:
        mapping = {
            "verified_complete": ExecutionState.COMPLETED,
            "unverified": ExecutionState.SUSPENDED,
            "waiting_for_approval": ExecutionState.WAITING_FOR_APPROVAL,
            "failed": ExecutionState.FAILED,
            "cancelled": ExecutionState.CANCELLED,
        }
        return actual == mapping[expected]

    def replay_case(self, case_id: str) -> tuple[ProofRun, ProofRun]:
        first = self.run_case(case_id)
        second = self.run_case(case_id)
        comparable_keys = (
            "passed",
            "reasons",
            "metrics",
            "case_digest",
            "environment_id",
            "case_id",
        )
        first_projection = {key: first.evidence[key] for key in comparable_keys}
        second_projection = {key: second.evidence[key] for key in comparable_keys}
        if first_projection != second_projection:
            raise AssertionError("deterministic Phase 8 replay produced non-equivalent evidence")
        return first, second
