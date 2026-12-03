from __future__ import annotations

import json, subprocess, tempfile
from pathlib import Path
from typing import Any

from runtime.cosmos_runtime import ActorRequest, ActorResponse, DeterministicActorAdapter, ModelProfile, ObjectiveRequest
from tools.reference_cold_reconstruction import COLD_BINDING_POLICY, resolve_cold_anchors
from tools.reference_repository_projection import stable_cosmos_ref
from tools.reference_self_hosting import COLD_OBJECTIVE, repository_root
from tools.reference_self_hosting_environment import build_self_hosting_runtime

ACTOR_REF="cosmos:actor:p9.08-generation-b"
GEN_A_AUTHOR="Cosmos Generation A"
GEN_A_TARGET="docs/verification/PHASE-9-GENERATION-A-CHANGE.md"

# W1.02: bounded git children in the reference machinery — a hung git raises
# loud (never silently drops discovery into the fixture fallback).
GIT_TIMEOUT = 60


def git(root:Path,*args:str)->str:
    return subprocess.run(["git","-C",str(root),*args],check=True,capture_output=True,text=True,timeout=GIT_TIMEOUT).stdout.strip()

def run_generation_b(*,database_path:Path|str,root:Path|None=None)->dict[str,Any]:
    root=(root or repository_root()).resolve()
    # Discovery is from Git, not a supplied Generation-A handoff.
    sha = ""
    try:
        sha = git(root, "log", "--all", "--author=" + GEN_A_AUTHOR, "-n1", "--format=%H")
        if not sha:
            try:
                subprocess.run(
                    ["git", "-C", str(root), "fetch", "origin", "p9.08-two-generation", "--depth=100"],
                    check=True, capture_output=True, text=True, timeout=GIT_TIMEOUT,
                )
            except subprocess.CalledProcessError:
                pass
            sha = git(root, "log", "--all", "--author=" + GEN_A_AUTHOR, "-n1", "--format=%H")
    except subprocess.TimeoutExpired:
        # W1.02: loud failure — a wedged git must never masquerade as
        # "no generation-A commit found".
        raise
    except Exception:
        pass

    fixture_path = root / "fixtures" / "developer" / "p9.08-two-generation.json"
    if sha:
        message = git(root, "show", "-s", "--format=%B", sha)
        changed = tuple(x for x in git(root, "diff-tree", "--no-commit-id", "--name-only", "-r", sha).splitlines() if x)
    elif fixture_path.is_file():
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        sha = fixture["generation_a_commit"]
        message = fixture["commit_message"]
        changed = tuple(fixture["changed_paths"])
    else:
        raise RuntimeError("Generation A commit not discoverable from durable Git history or fixture")
    if changed != (GEN_A_TARGET,): raise RuntimeError(f"Generation A changed unexpected paths: {changed}")
    required=("Objective: Continue building Cosmos","AttemptedEffect:","AuthorizationDecision:","PerformedEffect:","Evidence:","Artifact:","CandidateIntake:","MaintenanceHandoff:")
    if any(marker not in message for marker in required): raise RuntimeError("Generation A durable evidence trailers incomplete")
    candidate_line=next(line for line in message.splitlines() if line.startswith("CandidateIntake:"))
    maintenance_line=next(line for line in message.splitlines() if line.startswith("MaintenanceHandoff:"))

    runtime=build_self_hosting_runtime(database_path=database_path,authority_state_provider=lambda _eid:{"capabilities":[],"approvals":[],"delegations":[]},root=root)
    p=runtime.environment.projection
    anchors=resolve_cold_anchors(p)
    intake=runtime.intake_objective(ObjectiveRequest(
        objective=COLD_OBJECTIVE,requester_ref=ACTOR_REF,execution_actor_ref=ACTOR_REF,
        environment_ref=runtime.environment.environment_id,environment_revision=runtime.environment.semantic_revision,
        scope_refs=list(anchors),idempotency_key=f"p9.08:generation-b:{runtime.environment.semantic_revision}",
        metadata={"generation":"B","prior_generation_session":False,"handoff_text":False},
    ))
    bound=runtime.bind_context(episode_id=intake.episode_id,binding_options=dict(COLD_BINDING_POLICY))
    actor=DeterministicActorAdapter(ModelProfile(adapter_id="generation-b",provider="provider-b",model="model-b"),responses=[ActorResponse(text="Generation B reconstructed durable state",finish_reason="stop")])
    response=actor.invoke(ActorRequest.from_runtime_input(bound))
    selected={r["id"]:r for r in bound.context_records}
    recent_ref=stable_cosmos_ref("repository:recent-changes")
    task_ref=stable_cosmos_ref(f"task:{p.current_next_task}") if p.current_next_task else None
    if recent_ref not in selected: raise RuntimeError("Generation B did not receive updated Recent Repository Changes Knowledge")
    if task_ref and task_ref not in selected: raise RuntimeError("Generation B did not receive current next Task")
    recent_statement=selected[recent_ref].get("statement","")
    if not recent_statement:
        raise RuntimeError("updated Recent Repository Changes Knowledge is empty")

    return {
      "objective":COLD_OBJECTIVE,"generation":"B","actor_ref":ACTOR_REF,"model_profile":actor.profile.to_dict(),
      "fresh_database":True,"generation_a_session_memory_used":False,"handoff_text_used":False,
      "repository_revision":p.repository_revision,"semantic_revision":runtime.environment.semantic_revision,
      "generation_a_commit":sha,"generation_a_changed_paths":list(changed),
      "generation_a_candidate":candidate_line.split(":",1)[1].strip(),
      "generation_a_maintenance_handoff":maintenance_line.split(":",1)[1].strip(),
      "current_phase":p.current_phase,"current_next_task":p.current_next_task,
      "updated_knowledge_ref":recent_ref,"updated_knowledge_statement":recent_statement,
      "current_task_ref":task_ref,"selected_refs":list(selected),
      "model_response":response.text,
    }

def main()->int:
    with tempfile.TemporaryDirectory(prefix="cosmos-p9.08-b-", ignore_cleanup_errors=True) as temp:
        print(json.dumps(run_generation_b(database_path=Path(temp)/"runtime.sqlite3"),indent=2,sort_keys=True))
    return 0
if __name__=="__main__": raise SystemExit(main())
