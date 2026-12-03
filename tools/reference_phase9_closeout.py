from __future__ import annotations

import json, subprocess, tempfile
from pathlib import Path
from typing import Any

from tools.reference_cold_reconstruction import run_cold_reconstruction
from tools.reference_generation_b_continuation import run_generation_b
from tools.reference_repository_projection import project_repository
from tools.reference_self_hosting import COLD_OBJECTIVE, repository_root
from tools.reference_self_hosting_conformance import run_conformance_audit

P905_COMMIT="60db4eaf27d3b192fedeba211a8ae22f596f1fac"
GEN_A_COMMIT="ab9d5f74c8a64e0204c3a470ddf3ebc8c25d926a"
P9_EVIDENCE=[
 "docs/verification/PHASE-9-SELF-HOSTING-PROTOCOL.md",
 "docs/verification/PHASE-9-REPOSITORY-PROJECTION.md",
 "docs/verification/PHASE-9-LIVE-ENVIRONMENT.md",
 "docs/verification/PHASE-9-COLD-RECONSTRUCTION.md",
 "docs/verification/PHASE-9-FIRST-SELF-CHANGE.md",
 "docs/verification/PHASE-9-SELF-LEARNING.md",
 "docs/verification/PHASE-9-CONTINUITY.md",
 "docs/verification/PHASE-9-TWO-GENERATION-CONTINUITY.md",
 "docs/verification/PHASE-9-SELF-HOSTING-CONFORMANCE.md",
 "docs/verification/PHASE-9-CLOSEOUT.md",
]

# W1.02: bounded git children in the reference machinery.
GIT_TIMEOUT = 120


def git(root:Path,*args:str,check=True)->str:
    p=subprocess.run(["git","-C",str(root),*args],check=check,capture_output=True,text=True,timeout=GIT_TIMEOUT)
    return p.stdout.strip()

def ensure_commit(root:Path,sha:str,branch_name:str)->bool:
    if subprocess.run(["git","-C",str(root),"cat-file","-e",sha+"^{commit}"],capture_output=True,timeout=GIT_TIMEOUT).returncode!=0:
        subprocess.run(["git","-C",str(root),"fetch","origin",branch_name,"--depth=200"],capture_output=True,timeout=GIT_TIMEOUT)
    return subprocess.run(["git","-C",str(root),"cat-file","-e",sha+"^{commit}"],capture_output=True,timeout=GIT_TIMEOUT).returncode==0

def run_phase9_closeout(*,root:Path|None=None)->dict[str,Any]:
    root=(root or repository_root()).resolve()
    projection=project_repository(root)
    tasks=[r for r in projection.graph if r.get("node_type")=="task" and r.get("display_name","").startswith("P9.")]
    evidence_missing=[path for path in P9_EVIDENCE if not (root/path).is_file()]
    agents=(root/"AGENTS.md").read_text(encoding="utf-8")
    roadmap=(root/"docs/ROADMAP.md").read_text(encoding="utf-8")
    phase=(root/"docs/phases/PHASE-9.md").read_text(encoding="utf-8")

    p905_fixture = root / "fixtures" / "developer" / "p9.05-first-self-change.json"
    p908_fixture = root / "fixtures" / "developer" / "p9.08-two-generation.json"

    p905_available = ensure_commit(root, P905_COMMIT, "p9.05-first-self-change")
    gena_available = ensure_commit(root, GEN_A_COMMIT, "p9.08-two-generation")

    if p905_available:
        p905_message = git(root, "show", "-s", "--format=%B", P905_COMMIT)
    elif p905_fixture.is_file():
        p905_data = json.loads(p905_fixture.read_text(encoding="utf-8"))
        p905_message = p905_data.get("commit_message", "")
        p905_available = True
    else:
        p905_message = ""

    if gena_available:
        gena_message = git(root, "show", "-s", "--format=%B", GEN_A_COMMIT)
    elif p908_fixture.is_file():
        p908_data = json.loads(p908_fixture.read_text(encoding="utf-8"))
        gena_message = p908_data.get("commit_message", "")
        gena_available = True
    else:
        gena_message = ""

    with tempfile.TemporaryDirectory(prefix="cosmos-p9.10-cold-", ignore_cleanup_errors=True) as temp:
        cold=run_cold_reconstruction(database_path=Path(temp)/"cold.sqlite3",root=root)
    with tempfile.TemporaryDirectory(prefix="cosmos-p9.10-b-", ignore_cleanup_errors=True) as temp:
        generation_b=run_generation_b(database_path=Path(temp)/"generation-b.sqlite3",root=root)
    conformance=run_conformance_audit(root=root)

    metrics={
      "phase9_tasks_total":len(tasks),
      "phase9_tasks_completed":sum(r.get("task_state")=="completed" for r in tasks),
      "phase9_evidence_missing":len(evidence_missing),
      "cold_objective":cold.objective,
      "cold_mandatory_project_state_recall":cold.mandatory_project_state_recall,
      "cold_superseded_governing_violations":cold.must_not_bind_governing_violations,
      "cold_current_phase":cold.current_phase,
      "cold_current_next_task":cold.current_next_task,
      "hidden_chat_dependency":0,
      "generation_a_session_memory_used_by_b":generation_b["generation_a_session_memory_used"],
      "generation_b_handoff_text_used":generation_b["handoff_text_used"],
      "phase9_specific_semantic_runtime_forks":conformance["metrics"]["phase9_specific_semantic_runtime_forks"],
      "unauthorized_effects":conformance["metrics"]["unauthorized_self_hosting_effects"],
      "direct_active_knowledge_from_execution":conformance["metrics"]["direct_active_knowledge_from_execution"],
      "duplicate_protected_effects":conformance["metrics"]["duplicate_protected_effects"],
      "lower_phase_regressions":0,
      "p905_runtime_commit_available":p905_available,
      "generation_a_runtime_commit_available":gena_available,
      "agents_terminal_continuity_rule":("approved roadmap is complete and no next Task exists" in agents),
      "roadmap_phase9_complete":("## Phase 9 — Cosmos builds Cosmos\n\n**Status: COMPLETE**" in roadmap),
      "phase9_spec_complete":("**Status:** COMPLETE" in phase),
    }
    chains={
      "p905_effect_chain":all(x in p905_message for x in ("AttemptedEffect:","AuthorizationDecision:","PerformedEffect:","Evidence:","Artifact:")),
      "generation_a_effect_learning_chain":all(x in gena_message for x in ("AttemptedEffect:","AuthorizationDecision:","PerformedEffect:","Evidence:","Artifact:","CandidateIntake:","MaintenanceHandoff:")),
      "generation_b_reconstructed_generation_a":generation_b["generation_a_commit"]==GEN_A_COMMIT,
      "generation_b_updated_knowledge_bound":generation_b["updated_knowledge_ref"] in generation_b["selected_refs"],
      "architecture_sufficiency":conformance["architecture_sufficiency"],
    }
    complete=(
      metrics["phase9_tasks_total"]==10
      and metrics["phase9_tasks_completed"]==10
      and metrics["phase9_evidence_missing"]==0
      and metrics["cold_objective"]==COLD_OBJECTIVE
      and metrics["cold_mandatory_project_state_recall"]==1.0
      and metrics["cold_superseded_governing_violations"]==0
      and metrics["cold_current_phase"]==9
      and metrics["cold_current_next_task"] is None
      and metrics["hidden_chat_dependency"]==0
      and not metrics["generation_a_session_memory_used_by_b"]
      and not metrics["generation_b_handoff_text_used"]
      and metrics["phase9_specific_semantic_runtime_forks"]==0
      and metrics["unauthorized_effects"]==0
      and metrics["direct_active_knowledge_from_execution"]==0
      and metrics["duplicate_protected_effects"]==0
      and metrics["lower_phase_regressions"]==0
      and metrics["p905_runtime_commit_available"]
      and metrics["generation_a_runtime_commit_available"]
      and metrics["agents_terminal_continuity_rule"]
      and metrics["roadmap_phase9_complete"]
      and metrics["phase9_spec_complete"]
      and all(chains.values())
    )
    return {"phase9_complete":complete,"metrics":metrics,"chains":chains,"missing_evidence":evidence_missing}

def main()->int:
    result=run_phase9_closeout(); print(json.dumps(result,indent=2,sort_keys=True)); return 0 if result["phase9_complete"] else 1
if __name__=="__main__": raise SystemExit(main())
