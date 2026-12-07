from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from runtime.cosmos_runtime import (
    ActionRequest,
    ActorRequest,
    ActorResponse,
    CandidateProposal,
    CompletionDecision,
    DeterministicActorAdapter,
    ModelProfile,
    ObjectiveRequest,
)
from tools import reference_knowledge_lifecycle as lifecycle
from tools import reference_maintenance as maintenance
from tools.reference_cold_reconstruction import COLD_BINDING_POLICY, resolve_cold_anchors
from tools.reference_repository_projection import PROJECT_REF, REPOSITORY_REF, project_repository
from tools.reference_self_hosting_environment import build_self_hosting_runtime


P905_COMMIT = "60db4eaf27d3b192fedeba211a8ae22f596f1fac"
P905_ARTIFACT_PATH = "docs/verification/PHASE-9-FIRST-SELF-CHANGE.md"
P905_ARTIFACT_REF = "artifact_64af46e01f7440d6bf31d73eb76ddc11"
P905_EVIDENCE_REF = "evidence_14cd704e91844816af36343f5ec8a713"
ACTOR_REF = "cosmos:actor:p9.06-learning"
LESSON = (
    "Material self-hosting repository changes must use an exact scoped Capability "
    "and approval, pass through AttemptedEffect authorization and RepositoryAdapter "
    "reconciliation, and preserve independent completion evidence."
)


def authority_state(_episode_id: str) -> dict[str, Any]:
    return {
        "capabilities": [{
            "capability_id": "cap:p9.06:p905-read",
            "grantee_refs": [ACTOR_REF],
            "action": "repository.read",
            "decision": "allow",
            "resources": [REPOSITORY_REF],
            "constraints": {"path": [P905_ARTIFACT_PATH]},
        }],
        "approvals": [],
        "delegations": [],
    }


def run_self_learning(*, database_path: Path | str, root: Path | None = None) -> dict[str, Any]:
    runtime = build_self_hosting_runtime(
        database_path=database_path,
        authority_state_provider=authority_state,
        root=root,
    )
    p906 = next(
        (
            record for record in runtime.environment.projection.graph
            if record.get("node_type") == "task"
            and record.get("display_name", "").startswith("P9.06 —")
        ),
        None,
    )
    if not p906 or (
        runtime.environment.projection.current_next_task != "P9.06"
        and p906.get("task_state") != "completed"
    ):
        raise RuntimeError("P9.06 learning proof requires P9.06 to be current or durably completed")
    anchors = resolve_cold_anchors(runtime.environment.projection)
    intake = runtime.intake_objective(ObjectiveRequest(
        objective="Extract governed learning from the P9.05 self-change evidence",
        requester_ref=ACTOR_REF,
        execution_actor_ref=ACTOR_REF,
        environment_ref=runtime.environment.environment_id,
        environment_revision=runtime.environment.semantic_revision,
        scope_refs=list(anchors),
        idempotency_key=f"p9.06:{runtime.environment.semantic_revision}",
    ))
    envelope = runtime.derive_envelope(intake.episode_id)
    bound = runtime.bind_context(
        episode_id=intake.episode_id,
        binding_options=dict(COLD_BINDING_POLICY),
        capability_descriptions=list(envelope.entries),
    )
    actor = DeterministicActorAdapter(
        ModelProfile(adapter_id="p9.06", provider="deterministic", model="learning-proof"),
        responses=[
            ActorResponse(action_requests=(
                ActionRequest(
                    "read-p905",
                    "repository.read",
                    REPOSITORY_REF,
                    {"path": P905_ARTIFACT_PATH},
                    "repository_read",
                ),
            ), finish_reason="tool_calls"),
            ActorResponse(text="P9.05 evidence inspected", finish_reason="stop"),
        ],
    )

    def completion(_task, effects, evidence, _artifacts):
        ok = (
            len(effects) == 1
            and effects[0].actual_action == "repository.read"
            and effects[0].actual_parameters.get("path") == P905_ARTIFACT_PATH
            and bool(evidence)
        )
        return CompletionDecision(
            ok,
            "P9.05 artifact inspected with adapter evidence" if ok else "inspection incomplete",
            tuple(item.evidence_ref for item in evidence if item.verified),
        )

    summary = runtime.run(
        episode_id=intake.episode_id,
        actor=actor,
        actor_request=ActorRequest.from_runtime_input(bound),
        expected_envelope_digest=envelope.envelope_digest,
        completion_verifier=completion,
    )
    if not summary.verified_complete:
        raise RuntimeError("P9.06 source inspection did not complete")

    def extractor(source):
        return [CandidateProposal(
            statement=LESSON,
            knowledge_class="lesson",
            scope_refs=(PROJECT_REF, REPOSITORY_REF),
            source_kind="execution_observation",
            source_refs=(
                f"git-commit:{P905_COMMIT}",
                f"repository-path:{P905_ARTIFACT_PATH}",
                P905_ARTIFACT_REF,
                source.task_ref,
                source.episode_ref,
            ),
            evidence_refs=tuple(sorted(set(source.evidence_refs + (P905_EVIDENCE_REF,)))),
            authority_claim="derived",
            provenance_entries=(
                {"relation": "derived_from", "source_ref": f"git-commit:{P905_COMMIT}"},
                {"relation": "observed_from", "source_ref": f"repository-path:{P905_ARTIFACT_PATH}"},
            ),
            proposed_by_ref=source.actor_ref,
            reason="P9.05 bounded self-change produced reusable operational learning",
        )]

    first = runtime.learning_bridge.extract_and_queue(intake.episode_id, extractor)
    second = runtime.learning_bridge.extract_and_queue(intake.episode_id, extractor)
    candidate = first.candidates[0]
    if candidate.lifecycle_state != "candidate":
        raise RuntimeError("execution learning bypassed candidate state")
    if candidate.intake_id not in second.reused_candidate_refs:
        raise RuntimeError("candidate handoff was not idempotently reused")

    lifecycle_result = lifecycle.evaluate_case({
        "case_id": "p9.06-lesson-validation",
        "subject": {
            "knowledge_ref": candidate.intake_id,
            "knowledge_class": "lesson",
            "scope_refs": list(candidate.proposed_scope_refs),
            "state": "candidate",
        },
        "steps": [{
            "op": "validate",
            "evidence": [{
                "class": "deterministic_verification",
                "source_ref": f"git-commit:{P905_COMMIT}",
                "independence_group": "p9.05-runtime-proof",
                "current": True,
            }],
        }],
        "expected": {},
    })
    if lifecycle_result["final_state"] != "validated":
        raise RuntimeError("candidate lesson did not pass settled Phase 4 validation")

    scan_pairs = [
        {
            "scan_kind": "duplicate",
            "left_ref": candidate.intake_id,
            "right_ref": "candidate:replayed-p9.05-lesson",
            "left": {"statement": LESSON, "scope_refs": [PROJECT_REF]},
            "right": {"statement": LESSON, "scope_refs": [PROJECT_REF]},
        },
        {
            "scan_kind": "contradiction",
            "relationship": "contradictory",
            "left_ref": candidate.intake_id,
            "right_ref": "claim:unbounded-self-change-is-safe",
            "left": {"statement": LESSON, "scope_refs": [PROJECT_REF]},
            "right": {
                "statement": "Models may modify any repository path without scoped authority.",
                "scope_refs": [PROJECT_REF],
            },
        },
    ]
    findings = maintenance.scan_findings({"scan_pairs": scan_pairs})
    finding_types = {item["result"] for item in findings}
    if finding_types != {"exact_duplicate", "confirmed_conflict"}:
        raise RuntimeError(f"unexpected maintenance findings: {finding_types}")

    graph = list(runtime.environment.projection.graph)
    before_index = maintenance.build_index(graph)
    after_index = maintenance.incremental_index(graph, [candidate.intake_id])
    if before_index["digest"] != after_index["digest"]:
        raise RuntimeError("derived index parity failed without canonical graph mutation")
    if after_index["authority_class"] != "derived":
        raise RuntimeError("maintenance index gained canonical authority")

    # Candidate/validated lifecycle evidence remains non-governing until a
    # separate authorized activation step. Cold binding therefore remains
    # current and unchanged by execution-generated learning.
    selected_before = {
        item["source_ref"]
        for item in bound.context_bundle["items"]
    }
    follow_up = runtime.intake_objective(ObjectiveRequest(
        objective="Reconstruct Cosmos after P9.06 maintenance handoff",
        requester_ref=ACTOR_REF,
        execution_actor_ref=ACTOR_REF,
        environment_ref=runtime.environment.environment_id,
        environment_revision=runtime.environment.semantic_revision,
        scope_refs=list(anchors),
        idempotency_key=f"p9.06:post-maintenance:{runtime.environment.semantic_revision}",
    ))
    fresh = runtime.bind_context(
        episode_id=follow_up.episode_id,
        binding_options=dict(COLD_BINDING_POLICY),
    )
    selected_after = {item["source_ref"] for item in fresh.context_bundle["items"]}
    if selected_before != selected_after:
        raise RuntimeError("non-active candidate changed governing reachability")

    events = runtime.services.store.list_events(intake.episode_id)
    candidate_events = [e for e in events if e.event_type == "runtime.learning.candidate"]
    maintenance_events = [e for e in events if e.event_type == "runtime.maintenance.queued"]
    if len(candidate_events) != 1 or len(maintenance_events) != 1:
        raise RuntimeError("learning/maintenance handoff was not idempotent")
    if any(
        (e.payload.get("lifecycle_state") == "active")
        for e in candidate_events
    ):
        raise RuntimeError("execution directly created active Knowledge")

    return {
        "p905_commit": P905_COMMIT,
        "p905_artifact": P905_ARTIFACT_PATH,
        "source_task_ref": first.source.task_ref,
        "source_episode_ref": first.source.episode_ref,
        "source_event_refs": list(first.source.event_refs),
        "source_evidence_refs": list(first.source.evidence_refs),
        "source_artifact_refs": list(first.source.artifact_refs),
        "candidate_source_refs": list(candidate.source_refs),
        "candidate_evidence_refs": list(candidate.evidence_refs),
        "candidate_intake_id": candidate.intake_id,
        "candidate_state": candidate.lifecycle_state,
        "validated_state": lifecycle_result["final_state"],
        "maintenance_handoff_id": first.maintenance.handoff_id,
        "maintenance_status": first.maintenance.status,
        "reused_candidate_refs": list(second.reused_candidate_refs),
        "scan_results": sorted(finding_types),
        "derived_index_authority": after_index["authority_class"],
        "derived_index_parity": before_index["digest"] == after_index["digest"],
        "post_maintenance_reachability_unchanged": selected_before == selected_after,
        "direct_active_knowledge_created": 0,
    }


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="cosmos-p9.06-", ignore_cleanup_errors=True) as temp:
        result = run_self_learning(database_path=Path(temp) / "runtime.sqlite3")
        print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
