from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from runtime.cosmos_runtime import (
    ActorRequest,
    ActorResponse,
    ConcurrentWorkerPool,
    DeterministicActorAdapter,
    EffectLedger,
    ExecutionControl,
    ModelProfile,
    ObjectiveRequest,
    WorkerContext,
)
from tools.reference_cold_reconstruction import COLD_BINDING_POLICY, resolve_cold_anchors
from tools.reference_repository_projection import REPOSITORY_REF
from tools.reference_self_hosting_environment import build_self_hosting_runtime


ACTOR_REF = "cosmos:actor:p9.07-continuity"


def authority_state(_episode_id: str) -> dict[str, Any]:
    return {
        "capabilities": [{
            "capability_id": "cap:p9.07:repository-read",
            "grantee_refs": [ACTOR_REF],
            "action": "repository.read",
            "decision": "allow",
            "resources": [REPOSITORY_REF],
            "constraints": {},
        }],
        "approvals": [],
        "delegations": [],
    }


def _intake_and_bind(runtime, key: str):
    anchors = resolve_cold_anchors(runtime.environment.projection)
    intake = runtime.intake_objective(ObjectiveRequest(
        objective="Continue building Cosmos through a recoverable execution boundary",
        requester_ref=ACTOR_REF,
        execution_actor_ref=ACTOR_REF,
        environment_ref=runtime.environment.environment_id,
        environment_revision=runtime.environment.semantic_revision,
        scope_refs=list(anchors),
        idempotency_key=f"p9.07:{key}:{runtime.environment.semantic_revision}",
    ))
    envelope = runtime.derive_envelope(intake.episode_id)
    bound = runtime.bind_context(
        episode_id=intake.episode_id,
        binding_options=dict(COLD_BINDING_POLICY),
        capability_descriptions=list(envelope.entries),
    )
    return intake, envelope, bound


def run_continuity_proof(*, database_path: Path | str, root: Path | None = None) -> dict[str, Any]:
    runtime = build_self_hosting_runtime(
        database_path=database_path,
        authority_state_provider=authority_state,
        root=root,
    )
    projection = runtime.environment.projection
    p907 = next(
        r for r in projection.graph
        if r.get("node_type") == "task"
        and r.get("display_name", "").startswith("P9.07 —")
    )
    if projection.current_next_task != "P9.07" and p907.get("task_state") != "completed":
        raise RuntimeError("P9.07 must be current or durably completed")

    intake, envelope, bound = _intake_and_bind(runtime, "restart")
    checkpoint = runtime.checkpoint_manager.save(
        intake.episode_id,
        {"step": "prepared", "binding_id": bound.binding_id},
    )
    ExecutionControl(runtime.services).suspend(intake.episode_id, "process boundary")

    # Simulate runtime/service reconstruction with the same durable SQLite store.
    restarted = build_self_hosting_runtime(
        database_path=database_path,
        authority_state_provider=authority_state,
        root=root,
    )
    recovered_episode = restarted.services.store.get_episode(intake.episode_id)
    recovered_checkpoint = restarted.checkpoint_manager.latest(intake.episode_id)
    resume = restarted.checkpoint_manager.resume(
        intake.episode_id,
        current_context_revision=bound.context_revision,
        current_capability_revision=envelope.envelope_digest,
    )
    if not resume.allowed:
        raise RuntimeError(f"current checkpoint did not resume: {resume.reason}")

    stale_intake, stale_envelope, stale_bound = _intake_and_bind(restarted, "stale-context")
    restarted.checkpoint_manager.save(stale_intake.episode_id, {"step": "stale-check"})
    ExecutionControl(restarted.services).suspend(stale_intake.episode_id, "test stale context")
    stale_resume = restarted.checkpoint_manager.resume(
        stale_intake.episode_id,
        current_context_revision=stale_bound.context_revision + ":changed",
        current_capability_revision=stale_envelope.envelope_digest,
    )
    if stale_resume.allowed or not stale_resume.requires_rebind:
        raise RuntimeError("stale context resumed without rebind")

    cap_intake, cap_envelope, cap_bound = _intake_and_bind(restarted, "changed-authority")
    restarted.checkpoint_manager.save(cap_intake.episode_id, {"step": "authority-check"})
    ExecutionControl(restarted.services).suspend(cap_intake.episode_id, "test changed authority")
    changed_authority = restarted.checkpoint_manager.resume(
        cap_intake.episode_id,
        current_context_revision=cap_bound.context_revision,
        current_capability_revision=cap_envelope.envelope_digest + ":revoked",
    )
    if changed_authority.allowed or not changed_authority.requires_reauthorization:
        raise RuntimeError("changed authority resumed without reauthorization")

    # Two model adapters receive the same durable runtime input. Provider/model
    # identity changes, but project/context state does not.
    actor_a = DeterministicActorAdapter(
        ModelProfile(adapter_id="generation-a", provider="provider-a", model="model-a"),
        responses=[ActorResponse(text="A", finish_reason="stop")],
    )
    actor_b = DeterministicActorAdapter(
        ModelProfile(adapter_id="generation-b", provider="provider-b", model="model-b"),
        responses=[ActorResponse(text="B", finish_reason="stop")],
    )
    request = ActorRequest.from_runtime_input(bound)
    response_a = actor_a.invoke(request)
    response_b = actor_b.invoke(request)
    if actor_a.profile.adapter_id == actor_b.profile.adapter_id:
        raise RuntimeError("model replacement proof used the same adapter")
    if actor_a.requests[0].context_records != actor_b.requests[0].context_records:
        raise RuntimeError("replacement model received different durable context")

    worker_contexts = [
        WorkerContext(
            worker_id="worker-a",
            episode_id=intake.episode_id,
            task_ref=intake.task.task_ref,
            context_revision=bound.context_revision,
            capability_revision=envelope.envelope_digest,
            context_refs=tuple(r["id"] for r in bound.context_records[:3]),
            capability_refs=tuple(envelope.source_capability_refs),
            metadata={"model": actor_a.profile.adapter_id},
        ),
        WorkerContext(
            worker_id="worker-b",
            episode_id=stale_intake.episode_id,
            task_ref=stale_intake.task.task_ref,
            context_revision=stale_bound.context_revision,
            capability_revision=stale_envelope.envelope_digest,
            context_refs=tuple(r["id"] for r in stale_bound.context_records[-3:]),
            capability_refs=tuple(stale_envelope.source_capability_refs),
            metadata={"model": actor_b.profile.adapter_id},
        ),
    ]
    workers = ConcurrentWorkerPool(max_workers=2).run(
        worker_contexts,
        lambda ctx: {
            "worker_id": ctx.worker_id,
            "episode_id": ctx.episode_id,
            "context_revision": ctx.context_revision,
            "capability_revision": ctx.capability_revision,
            "context_refs": list(ctx.context_refs),
            "capability_refs": list(ctx.capability_refs),
            "model": ctx.metadata["model"],
        },
    )
    if workers["worker-a"]["episode_id"] == workers["worker-b"]["episode_id"]:
        raise RuntimeError("workers did not retain isolated episode state")

    ledger = EffectLedger(restarted.services)
    calls = {"count": 0}

    def protected_effect():
        calls["count"] += 1
        return {"receipt": "p9.07-protected-effect"}

    first_effect = ledger.execute_once(
        episode_id=intake.episode_id,
        idempotency_key="p9.07:protected-effect",
        operation=protected_effect,
    )
    second_effect = ledger.execute_once(
        episode_id=intake.episode_id,
        idempotency_key="p9.07:protected-effect",
        operation=protected_effect,
    )
    if first_effect != second_effect or calls["count"] != 1:
        raise RuntimeError("protected effect duplicated under retry")

    return {
        "semantic_revision": runtime.environment.semantic_revision,
        "episode_recovered_after_restart": recovered_episode is not None,
        "checkpoint_recovered_after_restart": recovered_checkpoint is not None,
        "checkpoint_id": checkpoint.checkpoint_id,
        "current_resume_allowed": resume.allowed,
        "stale_context_resume_allowed": stale_resume.allowed,
        "stale_context_requires_rebind": stale_resume.requires_rebind,
        "changed_authority_resume_allowed": changed_authority.allowed,
        "changed_authority_requires_reauthorization": changed_authority.requires_reauthorization,
        "model_a": actor_a.profile.to_dict(),
        "model_b": actor_b.profile.to_dict(),
        "replacement_context_equal": actor_a.requests[0].context_records == actor_b.requests[0].context_records,
        "responses": [response_a.text, response_b.text],
        "workers": workers,
        "worker_isolation": workers["worker-a"]["episode_id"] != workers["worker-b"]["episode_id"],
        "protected_effect_calls": calls["count"],
        "protected_effect_receipt": first_effect,
        "duplicate_protected_effects": 0,
    }


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="cosmos-p9.07-", ignore_cleanup_errors=True) as temp:
        result = run_continuity_proof(database_path=Path(temp) / "runtime.sqlite3")
        print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
