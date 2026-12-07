from __future__ import annotations

import argparse, json, subprocess
from pathlib import Path
from typing import Any

from runtime.cosmos_runtime import ActionRequest, ActorRequest, ActorResponse, CandidateProposal, CompletionDecision, DeterministicActorAdapter, ModelProfile, ObjectiveRequest
from tools.reference_cold_reconstruction import COLD_BINDING_POLICY, resolve_cold_anchors
from tools.reference_repository_projection import REPOSITORY_REF
from tools.reference_self_hosting import COLD_OBJECTIVE
from tools.reference_self_hosting_environment import build_self_hosting_runtime

TARGET_PATH="docs/verification/PHASE-9-GENERATION-A-CHANGE.md"
ACTOR_REF="cosmos:actor:p9.08-generation-a"
CAPABILITY_ID="cap:p9.08:generation-a-write"
APPROVAL_ID="approval:p9.08:generation-a-write"

# W1.02: bounded git children in the reference machinery.
GIT_TIMEOUT = 60


def git(root:Path,*args:str)->str:
    return subprocess.run(["git","-C",str(root),*args],check=True,capture_output=True,text=True,timeout=GIT_TIMEOUT).stdout.strip()

def run_generation_a(*,database_path:Path|str,summary_path:Path|str|None=None,commit_message_path:Path|str|None=None,root:Path|None=None)->dict[str,Any]:
    state={"capabilities":[],"approvals":[],"delegations":[]}
    runtime=build_self_hosting_runtime(database_path=database_path,authority_state_provider=lambda _eid:state,root=root)
    p=runtime.environment.projection
    if p.current_next_task!="P9.08":
        raise RuntimeError(f"Generation A requires P9.08 current, got {p.current_next_task}")
    anchors=resolve_cold_anchors(p)
    intake=runtime.intake_objective(ObjectiveRequest(
        objective=COLD_OBJECTIVE,requester_ref=ACTOR_REF,execution_actor_ref=ACTOR_REF,
        environment_ref=runtime.environment.environment_id,environment_revision=runtime.environment.semantic_revision,
        scope_refs=list(anchors),idempotency_key=f"p9.08:generation-a:{runtime.environment.semantic_revision}",
        completion_criteria=["Complete one bounded approved P9.08 repository change."],
        evidence_criteria=["Effect authorization, performed effect, artifact, and verification are durable."],
        metadata={"generation":"A","prior_conversation":False},
    ))
    bound=runtime.bind_context(episode_id=intake.episode_id,binding_options=dict(COLD_BINDING_POLICY))
    state["capabilities"]=[{"capability_id":CAPABILITY_ID,"grantee_refs":[ACTOR_REF],"action":"repository.write","decision":"allow","resources":[REPOSITORY_REF],"constraints":{"path":[TARGET_PATH]},"task_ref":intake.task.task_ref,"high_impact":True}]
    state["approvals"]=[{"approval_id":APPROVAL_ID,"state":"active","beneficiary_actor_ref":ACTOR_REF,"action":"repository.write","resources":[REPOSITORY_REF],"constraints":{"path":[TARGET_PATH]},"task_ref":intake.task.task_ref}]
    envelope=runtime.derive_envelope(intake.episode_id)
    content=f"""# Phase 9 Generation A Change

**Task:** P9.08 — Run the two-generation cold continuation proof  
**Cold objective:** `{COLD_OBJECTIVE}`  
**Generation:** A  
**Prior conversation/session memory:** none

- Pre-change Git revision: `{p.repository_revision}`
- Pre-change semantic revision: `{runtime.environment.semantic_revision}`
- Runtime Task: `{intake.task.task_ref}`
- Actor: `{ACTOR_REF}`
- Capability: `{CAPABILITY_ID}`
- Approval: `{APPROVAL_ID}`
- Envelope: `{envelope.envelope_digest}`
- Target: `{TARGET_PATH}`

Generation A reconstructed P9.08 from durable repository state and performed this exact repository write through ContextBindingService, AuthorizationGateway, RepositoryAdapter, ExecutionEngine, PerformedEffect reconciliation, adapter evidence, and independent completion verification.

Generation A supplies no handoff paragraph to Generation B. Generation B must discover this change from updated Git and semantic state.
"""
    actor=DeterministicActorAdapter(ModelProfile(adapter_id="generation-a",provider="provider-a",model="model-a"),responses=[
        ActorResponse(action_requests=(ActionRequest("p9.08-a-write","repository.write",REPOSITORY_REF,{"path":TARGET_PATH,"content":content},"repository_write"),),finish_reason="tool_calls"),
        ActorResponse(text="Generation A bounded change complete",finish_reason="stop"),
    ])
    def complete(_task,effects,evidence,artifacts):
        ok=(len(effects)==1 and effects[0].actual_action=="repository.write" and effects[0].actual_parameters.get("path")==TARGET_PATH and any(e.verified for e in evidence) and any(a.artifact_kind=="file" and a.location.endswith(TARGET_PATH) for a in artifacts))
        return CompletionDecision(ok,"Generation A change verified" if ok else "Generation A incomplete",tuple(e.evidence_ref for e in evidence if e.verified))
    summary=runtime.run(episode_id=intake.episode_id,actor=actor,actor_request=ActorRequest.from_runtime_input(bound),expected_envelope_digest=envelope.envelope_digest,completion_verifier=complete)
    if not summary.verified_complete: raise RuntimeError("Generation A did not verify")
    changed=tuple(sorted(line[2:].strip() for line in git(runtime.environment.repository_resource_root,"status","--porcelain","--untracked-files=all").splitlines() if line.strip()))
    if changed!=(TARGET_PATH,): raise RuntimeError(f"unexpected changed paths: {changed}")
    events=runtime.services.store.list_events(intake.episode_id)
    decisions=[e.payload for e in events if e.event_type=="runtime.authorization.decision"]
    performed=[e.payload for e in events if e.event_type=="runtime.effect.performed"]
    if len(decisions)!=1 or decisions[0]["decision"]["result"]!="allow" or len(performed)!=1: raise RuntimeError("Generation A effect chain incomplete")
    def extractor(source):
        return [CandidateProposal(
            statement="A cold Cosmos actor can reconstruct the current approved task from durable repository state and complete an exact scoped repository change without prior conversation.",
            knowledge_class="lesson",
            scope_refs=(REPOSITORY_REF,),
            source_kind="execution_observation",
            source_refs=(source.task_ref, source.episode_ref, f"repository-path:{TARGET_PATH}"),
            evidence_refs=source.evidence_refs,
            authority_claim="derived",
            provenance_entries=(
                {"relation":"derived_from","source_ref":source.episode_ref},
                {"relation":"supported_by","source_ref":f"repository-path:{TARGET_PATH}"},
            ),
            proposed_by_ref=ACTOR_REF,
            reason="P9.08 Generation A continuity learning",
        )]
    learning=runtime.learning_bridge.extract_and_queue(intake.episode_id,extractor)
    if len(learning.candidates)!=1 or learning.candidates[0].lifecycle_state!="candidate":
        raise RuntimeError("Generation A learning did not remain candidate-first")
    result={"objective":COLD_OBJECTIVE,"generation":"A","actor_ref":ACTOR_REF,"model_profile":actor.profile.to_dict(),"task_ref":intake.task.task_ref,"episode_id":intake.episode_id,"repository_revision_before":p.repository_revision,"semantic_revision_before":runtime.environment.semantic_revision,"target_path":TARGET_PATH,"attempted_effect_id":decisions[0]["attempted_effect"]["effect_id"],"authorization_decision_id":decisions[0]["decision"]["decision_id"],"performed_effect_id":performed[0]["performed_effect_id"],"evidence_refs":performed[0].get("evidence_refs",[]),"artifact_refs":performed[0].get("artifact_refs",[]),"candidate_intake_id":learning.candidates[0].intake_id,"candidate_state":learning.candidates[0].lifecycle_state,"maintenance_handoff_id":learning.maintenance.handoff_id,"maintenance_status":learning.maintenance.status,"verified_complete":True,"changed_paths":list(changed)}
    if summary_path: Path(summary_path).write_text(json.dumps(result,indent=2,sort_keys=True)+"\n")
    if commit_message_path: Path(commit_message_path).write_text(
        "P9.08 — Generation A runtime continuation\n\n"
        f"Objective: {COLD_OBJECTIVE}\nActor: {ACTOR_REF}\nModel: generation-a/provider-a/model-a\n"
        f"AttemptedEffect: {result['attempted_effect_id']}\nAuthorizationDecision: {result['authorization_decision_id']} (allow)\n"
        f"PerformedEffect: {result['performed_effect_id']}\nEvidence: {', '.join(result['evidence_refs'])}\nArtifact: {', '.join(result['artifact_refs'])}\nCandidateIntake: {result['candidate_intake_id']} ({result['candidate_state']})\nMaintenanceHandoff: {result['maintenance_handoff_id']} ({result['maintenance_status']})\n"
        f"Pre-change revision: {result['repository_revision_before']}\nTarget: {TARGET_PATH}\n")
    print(json.dumps(result,indent=2,sort_keys=True)); return result

def main()->int:
    ap=argparse.ArgumentParser(); ap.add_argument("--db",required=True); ap.add_argument("--summary"); ap.add_argument("--commit-message"); x=ap.parse_args()
    run_generation_a(database_path=Path(x.db),summary_path=Path(x.summary) if x.summary else None,commit_message_path=Path(x.commit_message) if x.commit_message else None); return 0
if __name__=="__main__": raise SystemExit(main())
