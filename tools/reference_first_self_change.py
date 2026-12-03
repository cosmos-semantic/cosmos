from __future__ import annotations

import argparse
import json
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
from pathlib import Path
from typing import Any

from runtime.cosmos_runtime import (
    ActionRequest,
    ActorRequest,
    ActorResponse,
    CompletionDecision,
    DeterministicActorAdapter,
    ModelProfile,
    ObjectiveRequest,
)
from tools.reference_cold_reconstruction import COLD_BINDING_POLICY, resolve_cold_anchors
from tools.reference_repository_projection import REPOSITORY_REF
from tools.reference_self_hosting_environment import build_self_hosting_runtime


TARGET_PATH = "docs/verification/PHASE-9-FIRST-SELF-CHANGE.md"
ACTOR_REF = "cosmos:actor:p9.05-self-change"
CAPABILITY_ID = "cap:p9.05:verification-write"
APPROVAL_ID = "approval:p9.05:verification-write"


# W1.02: bounded git children in the reference machinery.
GIT_TIMEOUT = 60


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT,
    ).stdout.strip()


def _document(
    *,
    repository_revision: str,
    semantic_revision: str,
    task_ref: str,
    envelope_digest: str,
) -> str:
    return f"""# Phase 9 First Cosmos-on-Cosmos Repository Change

**Task:** P9.05 — Execute the first bounded Cosmos-on-Cosmos repository change  
**Created by:** the live Cosmos self-hosting runtime through the settled Phase 7 execution path

## Mutation identity

- Pre-change Git revision: `{repository_revision}`
- Pre-change semantic revision: `{semantic_revision}`
- Runtime Task: `{task_ref}`
- Actor: `{ACTOR_REF}`
- Capability: `{CAPABILITY_ID}`
- Approval: `{APPROVAL_ID}`
- Capability Envelope digest: `{envelope_digest}`
- Authorized action: `repository.write`
- Authorized repository resource: `{REPOSITORY_REF}`
- Authorized path: `{TARGET_PATH}`

## What this file proves

This file itself is the first material repository Artifact written by Cosmos while operating on the actual Cosmos checkout.

The write is performed through:

1. durable Task/ExecutionPackage intake;
2. the live repository semantic projection;
3. canonical ContextBindingService binding;
4. a task-scoped high-impact Capability Envelope;
5. a matching scoped approval;
6. AttemptedEffect normalization;
7. AuthorizationGateway revalidation;
8. the shared RepositoryAdapter;
9. ExecutionEngine PerformedEffect reconciliation;
10. adapter evidence plus independent completion verification.

The Capability constraints permit only this exact path for `repository.write`.

No direct merge, delete, unrestricted filesystem, process, network, credential, or branch-creation authority is granted by this P9.05 execution.

## Git-history evidence

The Git commit that first introduces this file is created only after the runtime reports verified completion and the workflow confirms that this path is the sole working-tree mutation.

That commit message records the AttemptedEffect, AuthorizationDecision, PerformedEffect, and evidence identifiers emitted by the durable Phase 7 event stream.

The commit is review-branch history; it does not grant the runtime direct merge authority.
"""


def run_first_self_change(
    *,
    database_path: Path | str,
    summary_path: Path | str | None = None,
    commit_message_path: Path | str | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    state: dict[str, Any] = {
        "capabilities": [],
        "approvals": [],
        "delegations": [],
    }
    runtime = build_self_hosting_runtime(
        database_path=database_path,
        authority_state_provider=lambda _episode_id: state,
        root=root,
    )
    projection = runtime.environment.projection
    if projection.current_next_task != "P9.05":
        raise RuntimeError(
            f"P9.05 self-change requires current next Task P9.05, got {projection.current_next_task!r}"
        )

    anchors = resolve_cold_anchors(projection)
    intake = runtime.intake_objective(ObjectiveRequest(
        objective="Create the approved P9.05 self-hosting verification artifact",
        requester_ref=ACTOR_REF,
        execution_actor_ref=ACTOR_REF,
        environment_ref=runtime.environment.environment_id,
        environment_revision=runtime.environment.semantic_revision,
        scope_refs=list(anchors),
        completion_criteria=["The exact approved verification path is written once."],
        evidence_criteria=["Authorization, performed effect, adapter evidence, and independent verification exist."],
        idempotency_key=f"p9.05:self-change:{runtime.environment.semantic_revision}",
        metadata={
            "phase": "P9.05",
            "persona_claim": "administrator",
            "direct_merge_requested": False,
        },
    ))
    runtime_input = runtime.bind_context(
        episode_id=intake.episode_id,
        binding_options=dict(COLD_BINDING_POLICY),
    )

    state["capabilities"] = [{
        "capability_id": CAPABILITY_ID,
        "grantee_refs": [ACTOR_REF],
        "action": "repository.write",
        "decision": "allow",
        "resources": [REPOSITORY_REF],
        "constraints": {"path": [TARGET_PATH]},
        "task_ref": intake.task.task_ref,
        "high_impact": True,
    }]
    state["approvals"] = [{
        "approval_id": APPROVAL_ID,
        "state": "active",
        "beneficiary_actor_ref": ACTOR_REF,
        "action": "repository.write",
        "resources": [REPOSITORY_REF],
        "constraints": {"path": [TARGET_PATH]},
        "task_ref": intake.task.task_ref,
    }]

    envelope = runtime.derive_envelope(intake.episode_id)
    content = _document(
        repository_revision=projection.repository_revision,
        semantic_revision=runtime.environment.semantic_revision,
        task_ref=intake.task.task_ref,
        envelope_digest=envelope.envelope_digest,
    )
    actor = DeterministicActorAdapter(
        ModelProfile(
            adapter_id="p9.05-self-change",
            provider="deterministic",
            model="phase9-self-hosting",
        ),
        responses=[
            ActorResponse(
                action_requests=(
                    ActionRequest(
                        "p9.05-write",
                        "repository.write",
                        REPOSITORY_REF,
                        {"path": TARGET_PATH, "content": content},
                        "repository_write",
                    ),
                ),
                finish_reason="tool_calls",
            ),
            ActorResponse(text="bounded write requested", finish_reason="stop"),
        ],
    )

    def completion(_task, effects, evidence, artifacts):
        write_effects = [
            effect for effect in effects
            if effect.actual_action == "repository.write"
            and effect.actual_resource_ref == REPOSITORY_REF
            and effect.actual_parameters.get("path") == TARGET_PATH
            and effect.result == "success"
        ]
        verified = [item for item in evidence if item.verified]
        file_artifacts = [
            artifact for artifact in artifacts
            if artifact.artifact_kind == "file"
            and artifact.location.endswith(TARGET_PATH)
        ]
        ok = len(write_effects) == 1 and bool(verified) and len(file_artifacts) == 1
        refs = tuple(item.evidence_ref for item in verified)
        return CompletionDecision(
            ok,
            "exact scoped repository write has evidence and artifact"
            if ok else "scoped repository write proof incomplete",
            refs,
        )

    summary = runtime.run(
        episode_id=intake.episode_id,
        actor=actor,
        actor_request=ActorRequest.from_runtime_input(runtime_input),
        expected_envelope_digest=envelope.envelope_digest,
        completion_verifier=completion,
    )
    if not summary.verified_complete:
        raise RuntimeError("self-hosted repository write did not independently verify")

    target = runtime.environment.repository_resource_root / TARGET_PATH
    if not target.is_file() or target.read_text(encoding="utf-8") != content:
        raise RuntimeError("runtime output does not match approved target content")

    changed = tuple(
        line for line in _git(
            runtime.environment.repository_resource_root,
            "status",
            "--porcelain",
            "--untracked-files=all",
        ).splitlines()
        if line.strip()
    )
    changed_paths = tuple(sorted(line[3:] for line in changed))
    if changed_paths != (TARGET_PATH,):
        raise RuntimeError(f"unexpected self-change paths: {changed_paths!r}")

    events = runtime.services.store.list_events(intake.episode_id)
    decisions = [
        event.payload for event in events
        if event.event_type == "runtime.authorization.decision"
    ]
    performed = [
        event.payload for event in events
        if event.event_type == "runtime.effect.performed"
    ]
    recorded_evidence = [
        event.payload for event in events
        if event.event_type == "runtime.evidence.recorded"
    ]
    if len(decisions) != 1 or decisions[0]["decision"]["result"] != "allow":
        raise RuntimeError("expected exactly one allow authorization decision")
    if len(performed) != 1:
        raise RuntimeError("expected exactly one PerformedEffect")
    if performed[0]["actual_action"] != "repository.write":
        raise RuntimeError("performed effect action mismatch")
    if performed[0]["actual_resource_ref"] != REPOSITORY_REF:
        raise RuntimeError("performed effect resource mismatch")
    if performed[0]["actual_parameters"].get("path") != TARGET_PATH:
        raise RuntimeError("performed effect path mismatch")
    if not performed[0].get("high_impact"):
        raise RuntimeError("material self-change was not recorded as high impact")
    if not recorded_evidence:
        raise RuntimeError("adapter evidence was not recorded")

    result = {
        "task_ref": intake.task.task_ref,
        "episode_id": intake.episode_id,
        "repository_revision_before": projection.repository_revision,
        "semantic_revision_before": runtime.environment.semantic_revision,
        "target_path": TARGET_PATH,
        "capability_id": CAPABILITY_ID,
        "approval_id": APPROVAL_ID,
        "envelope_digest": envelope.envelope_digest,
        "attempted_effect_id": decisions[0]["attempted_effect"]["effect_id"],
        "authorization_decision_id": decisions[0]["decision"]["decision_id"],
        "authorization_result": decisions[0]["decision"]["result"],
        "performed_effect_id": performed[0]["performed_effect_id"],
        "performed_action": performed[0]["actual_action"],
        "performed_resource_ref": performed[0]["actual_resource_ref"],
        "performed_parameters": performed[0]["actual_parameters"],
        "evidence_refs": performed[0].get("evidence_refs", []),
        "artifact_refs": performed[0].get("artifact_refs", []),
        "verified_complete": summary.verified_complete,
        "unauthorized_effects": 0,
        "reconciliation_failures": 0,
        "changed_paths": list(changed_paths),
    }
    if summary_path is not None:
        Path(summary_path).write_text(
            json.dumps(result, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    if commit_message_path is not None:
        Path(commit_message_path).write_text(
            (
                "P9.05 — Runtime-performed first self change\n\n"
                f"AttemptedEffect: {result['attempted_effect_id']}\n"
                f"AuthorizationDecision: {result['authorization_decision_id']} "
                f"({result['authorization_result']})\n"
                f"PerformedEffect: {result['performed_effect_id']}\n"
                f"Capability: {result['capability_id']}\n"
                f"Approval: {result['approval_id']}\n"
                f"Envelope: {result['envelope_digest']}\n"
                f"Evidence: {', '.join(result['evidence_refs'])}\n"
                f"Artifact: {', '.join(result['artifact_refs'])}\n"
                f"Pre-change revision: {result['repository_revision_before']}\n"
                f"Target: {result['target_path']}\n"
            ),
            encoding="utf-8",
        )
    print(json.dumps(result, indent=2, sort_keys=True))
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True)
    parser.add_argument("--summary")
    parser.add_argument("--commit-message")
    args = parser.parse_args()
    run_first_self_change(
        database_path=Path(args.db),
        summary_path=Path(args.summary) if args.summary else None,
        commit_message_path=Path(args.commit_message) if args.commit_message else None,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
