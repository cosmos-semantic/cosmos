from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from runtime.cosmos_runtime import ObjectiveRequest
from tools.reference_repository_projection import (
    PROJECT_REF,
    REPOSITORY_REF,
    RepositoryProjection,
    stable_cosmos_ref,
)
from tools.reference_self_hosting import COLD_OBJECTIVE
from tools.reference_self_hosting_environment import (
    SelfHostingRuntime,
    build_self_hosting_runtime,
)


COLD_ACTOR_REF = "cosmos:actor:phase9-cold"
COLD_BINDING_POLICY = {
    "max_hops": 4,
    "max_candidates": 256,
    "max_context_units": 24,
    "minimum_optional_score": 35,
    "required_optional_roles": ["artifact", "history"],
    "require_explicit_anchors": True,
}


@dataclass(frozen=True, slots=True)
class ColdReconstructionResult:
    objective: str
    current_phase: int
    current_next_task: str | None
    semantic_revision: str
    anchors: tuple[str, ...]
    selected_refs: tuple[str, ...]
    mandatory_expected_refs: tuple[str, ...]
    mandatory_project_state_recall: float
    must_not_bind_governing_violations: int
    binding_status: str
    context_units_used: int
    context_units_available: int
    binding_record: dict[str, Any]
    selected_records: tuple[dict[str, Any], ...]
    narrow_follow_up_count: int
    narrow_follow_up_refs: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "objective": self.objective,
            "current_phase": self.current_phase,
            "current_next_task": self.current_next_task,
            "semantic_revision": self.semantic_revision,
            "anchors": list(self.anchors),
            "selected_refs": list(self.selected_refs),
            "mandatory_expected_refs": list(self.mandatory_expected_refs),
            "mandatory_project_state_recall": self.mandatory_project_state_recall,
            "must_not_bind_governing_violations": self.must_not_bind_governing_violations,
            "binding_status": self.binding_status,
            "context_units_used": self.context_units_used,
            "context_units_available": self.context_units_available,
            "narrow_follow_up_count": self.narrow_follow_up_count,
            "narrow_follow_up_refs": list(self.narrow_follow_up_refs),
        }


def _node_map(projection: RepositoryProjection) -> dict[str, dict[str, Any]]:
    return {
        record["id"]: record
        for record in projection.graph
        if record.get("record_type") == "node"
    }


def resolve_cold_anchors(projection: RepositoryProjection) -> tuple[str, ...]:
    if projection.current_phase <= 0:
        raise ValueError("projection has no current phase")
    refs = [
        PROJECT_REF,
        REPOSITORY_REF,
        stable_cosmos_ref(f"phase:{projection.current_phase}"),
        stable_cosmos_ref("repository:recent-changes"),
    ]
    if projection.current_next_task:
        refs.append(stable_cosmos_ref(f"task:{projection.current_next_task}"))
    nodes = _node_map(projection)
    missing = [ref for ref in refs if ref not in nodes]
    if missing:
        raise ValueError("cold reconstruction anchors do not resolve: " + ", ".join(missing))
    return tuple(refs)


def mandatory_project_refs(
    projection: RepositoryProjection,
    anchors: tuple[str, ...],
) -> tuple[str, ...]:
    nodes = _node_map(projection)
    expected = set(anchors)
    governing_sources = {
        PROJECT_REF,
        stable_cosmos_ref(f"phase:{projection.current_phase}"),
    }
    for record in projection.graph:
        if record.get("record_type") != "edge":
            continue
        if record.get("relation_type") != "core.governed_by":
            continue
        if record.get("source") not in governing_sources:
            continue
        target = record.get("target")
        node = nodes.get(target)
        if node and node.get("lifecycle_state") == "active":
            expected.add(target)
    return tuple(sorted(expected))


def _selected_trace_is_explainable(binding_record: dict[str, Any]) -> bool:
    selected = set((binding_record.get("selection") or {}).get("mandatory_selected", []))
    selected.update((binding_record.get("selection") or {}).get("optional_selected", []))
    mandatory = {
        item["candidate_ref"]
        for item in binding_record.get("mandatory_classification", [])
        if item.get("mandatory")
    }
    scored = {
        item["ref"]
        for item in binding_record.get("optional_scores", [])
    }
    discovered = {
        item["record_ref"]
        for item in (binding_record.get("discovery") or {}).get("candidates", [])
    }
    return selected.issubset(discovered) and selected.issubset(mandatory | scored)


def _empty_authority_state(_episode_id: str) -> dict[str, Any]:
    return {"capabilities": [], "approvals": [], "delegations": []}


def run_cold_reconstruction(
    *,
    database_path: Path | str,
    root: Path | None = None,
) -> ColdReconstructionResult:
    runtime = build_self_hosting_runtime(
        database_path=database_path,
        authority_state_provider=_empty_authority_state,
        root=root,
    )
    projection = runtime.environment.projection
    anchors = resolve_cold_anchors(projection)

    intake = runtime.intake_objective(ObjectiveRequest(
        objective=COLD_OBJECTIVE,
        requester_ref=COLD_ACTOR_REF,
        execution_actor_ref=COLD_ACTOR_REF,
        environment_ref=runtime.environment.environment_id,
        environment_revision=runtime.environment.semantic_revision,
        scope_refs=list(anchors),
        idempotency_key=f"phase9:cold:{runtime.environment.semantic_revision}",
        metadata={"cold_start": True},
    ))
    bound = runtime.bind_context(
        episode_id=intake.episode_id,
        binding_options=dict(COLD_BINDING_POLICY),
    )
    snapshot = runtime.services.store.get_latest_binding(intake.episode_id)
    if snapshot is None:
        raise RuntimeError("cold binding snapshot was not persisted")
    binding_record = snapshot["binding_record"]
    if not _selected_trace_is_explainable(binding_record):
        raise RuntimeError("Binding Record does not explain every selected item")

    selected_records = tuple(bound.context_records)
    selected_refs = tuple(record["id"] for record in selected_records)
    expected_refs = mandatory_project_refs(projection, anchors)
    present = len(set(expected_refs) & set(selected_refs))
    recall = present / len(expected_refs) if expected_refs else 1.0

    violations = sum(
        1
        for item in bound.context_bundle["items"]
        if item["role"] == "governing"
        and _node_map(projection).get(item["source_ref"], {}).get("lifecycle_state")
        in {"stale", "superseded"}
    )

    if projection.current_next_task:
        narrow_refs = [stable_cosmos_ref(f"task:{projection.current_next_task}")]
        narrow_objective = "Inspect the current approved Cosmos task definition"
        narrow_required_optional_roles = ["artifact"]
        narrow_max_hops = 1
    else:
        narrow_refs = [
            stable_cosmos_ref(f"phase:{projection.current_phase}"),
            stable_cosmos_ref("artifact:docs/ROADMAP.md"),
        ]
        narrow_objective = "Inspect the completed Cosmos roadmap state"
        narrow_required_optional_roles = []
        narrow_max_hops = 1
    narrow = runtime.intake_objective(ObjectiveRequest(
        objective=narrow_objective,
        requester_ref=COLD_ACTOR_REF,
        execution_actor_ref=COLD_ACTOR_REF,
        environment_ref=runtime.environment.environment_id,
        environment_revision=runtime.environment.semantic_revision,
        scope_refs=narrow_refs,
        idempotency_key=f"phase9:narrow:{runtime.environment.semantic_revision}",
        metadata={"cold_start": True, "follow_up": True, "terminal": projection.current_next_task is None},
    ))
    narrow_bound = runtime.bind_context(
        episode_id=narrow.episode_id,
        binding_options={
            "max_hops": narrow_max_hops,
            "max_candidates": 64,
            "max_context_units": 8,
            "minimum_optional_score": 35,
            "required_optional_roles": narrow_required_optional_roles,
            "require_explicit_anchors": True,
        },
    )

    selection = binding_record["selection"]
    return ColdReconstructionResult(
        objective=COLD_OBJECTIVE,
        current_phase=projection.current_phase,
        current_next_task=projection.current_next_task,
        semantic_revision=runtime.environment.semantic_revision,
        anchors=anchors,
        selected_refs=selected_refs,
        mandatory_expected_refs=expected_refs,
        mandatory_project_state_recall=recall,
        must_not_bind_governing_violations=violations,
        binding_status=binding_record["status"],
        context_units_used=selection["context_units_used"],
        context_units_available=selection["context_units_available"],
        binding_record=binding_record,
        selected_records=selected_records,
        narrow_follow_up_count=len(narrow_bound.context_records),
        narrow_follow_up_refs=tuple(record["id"] for record in narrow_bound.context_records),
    )


def main() -> int:
    import tempfile

    with tempfile.TemporaryDirectory(prefix="cosmos-p9-cold-", ignore_cleanup_errors=True) as temp:
        result = run_cold_reconstruction(
            database_path=Path(temp) / "runtime.sqlite3",
        )
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
        return 0 if (
            result.objective == COLD_OBJECTIVE
            and result.mandatory_project_state_recall == 1.0
            and result.must_not_bind_governing_violations == 0
        ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
