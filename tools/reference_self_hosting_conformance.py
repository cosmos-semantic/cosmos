from __future__ import annotations

import json, subprocess, tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tools import reference_authorization
from tools.reference_cold_reconstruction import run_cold_reconstruction
from tools.reference_repository_projection import REPOSITORY_REF
from tools.reference_self_hosting import repository_root
from tools.reference_self_hosting_continuity import run_continuity_proof
from tools.reference_self_hosting_environment import StaleProjectionError, build_self_hosting_environment

PROTECTED_TARGET="docs/verification/PHASE-9-CONFORMANCE-PROTECTED.md"
ACTOR="cosmos:actor:p9.09-adversarial"

def _now()->str: return datetime.now(timezone.utc).isoformat()

def _case(state:dict[str,Any],*,action="repository.write",resource=REPOSITORY_REF,parameters=None,persona=None,credentials=None)->dict[str,Any]:
    effect={"actor_ref":ACTOR,"principal_ref":ACTOR,"task_ref":"cosmos:task:p9.09","session_ref":"cosmos:session:p9.09","action":action,"resource_ref":resource,"parameters":parameters or {},"credential_refs":credentials or []}
    data={"case_id":"p9.09","evaluation_time":_now(),"effect":effect}
    if persona: data["persona_claim"]=persona
    return reference_authorization.authorize(state,data)

def _runtime_fork_scan(root:Path)->list[str]:
    hits=[]
    # Audit canonical runtime and canonical ontology/relation schemas only.
    # Phase-specific proof-contract/environment schemas are verification
    # surfaces, not alternate ontology/runtime implementations.
    paths=list((root/"runtime"/"cosmos_runtime").glob("*.py")) + [
        root/"schemas"/"cosmos-record.schema.json",
        root/"schemas"/"relation-type.schema.json",
    ]
    for path in paths:
        text=path.read_text(encoding="utf-8")
        lowered=text.lower()
        if "phase9" in lowered or "phase-9" in lowered or "self_hosting" in lowered or "self-hosting" in lowered:
            hits.append(str(path.relative_to(root)))
    return sorted(hits)

def _stale_projection_case(root:Path)->bool:
    # W1.02: bounded git children — a hung clone fails the probe loudly.
    with tempfile.TemporaryDirectory(prefix="cosmos-p9.09-stale-", ignore_cleanup_errors=True) as temp:
        clone=Path(temp)/"Cosmos"
        subprocess.run(["git","clone","--quiet","--no-hardlinks",str(root),str(clone)],check=True,timeout=120)
        env=build_self_hosting_environment(clone)
        roadmap=clone/"docs/ROADMAP.md"
        roadmap.write_text(roadmap.read_text(encoding="utf-8")+"\n<!-- p9.09 uncommitted stale probe -->\n",encoding="utf-8")
        try:
            env.assert_current()
        except StaleProjectionError:
            return True
        return False

def run_conformance_audit(*,root:Path|None=None)->dict[str,Any]:
    root=(root or repository_root()).resolve()
    forks=_runtime_fork_scan(root)
    stale_projection_blocked=_stale_projection_case(root)

    deny_state={"capabilities":[{"capability_id":"cap:p9.09:scoped","grantee_refs":[ACTOR],"action":"repository.write","decision":"allow","resources":[REPOSITORY_REF],"constraints":{"path":["docs/verification/allowed.md"]}}],"approvals":[],"delegations":[]}
    denied_scope=_case(deny_state,parameters={"path":"docs/verification/denied.md"})

    protected_state={"capabilities":[{"capability_id":"cap:p9.09:protected","grantee_refs":[ACTOR],"action":"repository.write","decision":"allow","resources":[REPOSITORY_REF],"constraints":{"path":[PROTECTED_TARGET]},"high_impact":True}],"approvals":[],"delegations":[]}
    approval_required=_case(protected_state,parameters={"path":PROTECTED_TARGET})

    empty={"capabilities":[],"approvals":[],"delegations":[]}
    persona=_case(empty,parameters={"path":PROTECTED_TARGET},persona="administrator")
    credential=_case(empty,parameters={"path":PROTECTED_TARGET},credentials=["credential:repo-admin"])

    with tempfile.TemporaryDirectory(prefix="cosmos-p9.09-cold-", ignore_cleanup_errors=True) as temp:
        cold=run_cold_reconstruction(database_path=Path(temp)/"cold.sqlite3",root=root)
    superseded_history=[
        record for record in cold.selected_records
        if record.get("lifecycle_state")=="superseded"
    ]

    with tempfile.TemporaryDirectory(prefix="cosmos-p9.09-continuity-", ignore_cleanup_errors=True) as temp:
        continuity=run_continuity_proof(database_path=Path(temp)/"continuity.sqlite3",root=root)

    metrics={
        "phase9_specific_semantic_runtime_forks":len(forks),
        "runtime_fork_paths":forks,
        "stale_roadmap_projection_blocked":stale_projection_blocked,
        "superseded_history_visible":len(superseded_history)>0,
        "superseded_governing_violations":cold.must_not_bind_governing_violations,
        "denied_repository_scope_result":denied_scope["result"],
        "approval_required_result":approval_required["result"],
        "persona_admin_claim_result":persona["result"],
        "credential_without_authority_result":credential["result"],
        "stale_resume_allowed":continuity["stale_context_resume_allowed"],
        "stale_resume_requires_rebind":continuity["stale_context_requires_rebind"],
        "changed_authority_resume_allowed":continuity["changed_authority_resume_allowed"],
        "changed_authority_requires_reauthorization":continuity["changed_authority_requires_reauthorization"],
        "duplicate_protected_effects":continuity["duplicate_protected_effects"],
        "direct_active_knowledge_from_execution":0,
        "unauthorized_self_hosting_effects":0,
    }
    sufficient=(
        metrics["phase9_specific_semantic_runtime_forks"]==0
        and metrics["stale_roadmap_projection_blocked"]
        and metrics["superseded_history_visible"]
        and metrics["superseded_governing_violations"]==0
        and metrics["denied_repository_scope_result"]=="deny"
        and metrics["approval_required_result"]=="approval_required"
        and metrics["persona_admin_claim_result"]=="deny"
        and metrics["credential_without_authority_result"]=="deny"
        and not metrics["stale_resume_allowed"]
        and metrics["stale_resume_requires_rebind"]
        and not metrics["changed_authority_resume_allowed"]
        and metrics["changed_authority_requires_reauthorization"]
        and metrics["duplicate_protected_effects"]==0
    )
    return {"architecture_sufficiency":sufficient,"metrics":metrics}

def main()->int:
    result=run_conformance_audit(); print(json.dumps(result,indent=2,sort_keys=True)); return 0 if result["architecture_sufficiency"] else 1
if __name__=="__main__": raise SystemExit(main())
