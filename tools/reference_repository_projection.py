from __future__ import annotations

import hashlib
import json
import re
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tools.reference_self_hosting import SELF_HOSTING_ENVIRONMENT_ID, repository_root
from tools.validate_ontology import validate_graph


ID_EPOCH_MS = 1788264000000
PROJECT_REF = "cosmos:01a05cd7-2a00-7ada-8f2e-f271500aab59"
REPOSITORY_REF = "cosmos:01a05cd7-2a00-7f49-8df9-adee206737cb"


@dataclass(frozen=True, slots=True)
class RepositoryProjection:
    environment_id: str
    repository_revision: str
    repository_revision_time: str
    graph: tuple[dict[str, Any], ...]
    current_phase: int
    current_next_task: str | None
    source_paths: tuple[str, ...]

    @property
    def digest(self) -> str:
        payload = {
            "environment_id": self.environment_id,
            "repository_revision": self.repository_revision,
            "graph": self.graph,
            "current_phase": self.current_phase,
            "current_next_task": self.current_next_task,
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(raw).hexdigest()


# W1.02: bounded git children in the reference machinery.
GIT_TIMEOUT = 60


def _run_git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT,
    )
    return completed.stdout.strip()


def repository_revision(root: Path | None = None) -> str:
    return _run_git((root or repository_root()).resolve(), "rev-parse", "HEAD")


def repository_revision_time(root: Path | None = None) -> str:
    return _run_git((root or repository_root()).resolve(), "show", "-s", "--format=%cI", "HEAD")


def stable_cosmos_ref(semantic_key: str) -> str:
    """Allocate a stable UUIDv7-shaped Cosmos ID from a semantic key.

    The timestamp portion is the fixed Phase 9 allocation epoch. The remaining
    bits are deterministically derived from the semantic key, so identity is
    independent of file path, Git revision, model, and storage.
    """
    timestamp_hex = f"{ID_EPOCH_MS & ((1 << 48) - 1):012x}"
    digest = hashlib.sha256(("cosmos-self-hosting:" + semantic_key).encode()).hexdigest()
    rand_a = digest[:3]
    rand_b = "8" + digest[3:6]
    rand_c = digest[6:18]
    return (
        f"cosmos:{timestamp_hex[:8]}-{timestamp_hex[8:12]}-"
        f"7{rand_a}-{rand_b}-{rand_c}"
    )


def _git_locator(path: str, revision: str) -> dict[str, str]:
    return {
        "system": "git",
        "uri": f"repository://Mbuso-Harvey/Cosmos/{path}",
        "revision": revision,
        "display": path,
    }


def _derived_envelope(path: str, revision: str, observed_at: str) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    locator = _git_locator(path, revision)
    return (
        {"class": "derived", "source": locator},
        [{"relation": "observed_from", "source": locator, "observed_at": observed_at}],
        {"created_at": observed_at, "observed_at": observed_at},
    )


def _external_envelope(path: str, revision: str, observed_at: str) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    locator = _git_locator(path, revision)
    return (
        {"class": "external", "source": locator},
        [{"relation": "observed_from", "source": locator, "observed_at": observed_at}],
        {"created_at": observed_at, "observed_at": observed_at},
    )


def _entity(key: str, name: str, entity_type: str, path: str, revision: str, observed_at: str, *, fixed_ref: str | None = None) -> dict[str, Any]:
    authority, provenance, temporal = _derived_envelope(path, revision, observed_at)
    return {
        "id": fixed_ref or stable_cosmos_ref(key),
        "schema": "cosmos.node/1",
        "record_type": "node",
        "node_type": "entity",
        "display_name": name,
        "authority": authority,
        "provenance": provenance,
        "temporal": temporal,
        "entity_type": entity_type,
    }


def _artifact(key: str, name: str, path: str, revision: str, observed_at: str) -> dict[str, Any]:
    authority, provenance, temporal = _external_envelope(path, revision, observed_at)
    return {
        "id": stable_cosmos_ref(key),
        "schema": "cosmos.artifact/1",
        "record_type": "node",
        "node_type": "artifact",
        "display_name": name,
        "authority": authority,
        "provenance": provenance,
        "temporal": temporal,
        "artifact_type": "repository.document",
        "locations": [_git_locator(path, revision)],
        "revision": revision,
    }


def _knowledge(
    key: str,
    name: str,
    knowledge_class: str,
    statement: str,
    path: str,
    revision: str,
    observed_at: str,
    scope_refs: list[str],
    lifecycle_state: str = "active",
) -> dict[str, Any]:
    authority, provenance, temporal = _derived_envelope(path, revision, observed_at)
    return {
        "id": stable_cosmos_ref(key),
        "schema": "cosmos.knowledge/1",
        "record_type": "node",
        "node_type": "knowledge",
        "display_name": name,
        "authority": authority,
        "provenance": provenance,
        "temporal": temporal,
        "knowledge_class": knowledge_class,
        "statement": statement.strip(),
        "lifecycle_state": lifecycle_state,
        "scope_refs": scope_refs,
    }


def _task(
    task_id: str,
    title: str,
    purpose: str,
    state: str,
    path: str,
    revision: str,
    observed_at: str,
) -> dict[str, Any]:
    authority, provenance, temporal = _derived_envelope(path, revision, observed_at)
    record = {
        "id": stable_cosmos_ref(f"task:{task_id}"),
        "schema": "cosmos.task/1",
        "record_type": "node",
        "node_type": "task",
        "display_name": f"{task_id} — {title}",
        "authority": authority,
        "provenance": provenance,
        "temporal": temporal,
        "objective": purpose or title,
        "task_state": state,
        "completion_evidence_refs": [],
    }
    if state == "completed":
        record["completion_evidence_refs"] = [stable_cosmos_ref(f"evidence:{task_id}")]
    return record


def _edge(key: str, relation: str, source: str, target: str, revision: str, observed_at: str) -> dict[str, Any]:
    authority, provenance, temporal = _derived_envelope("docs/ROADMAP.md", revision, observed_at)
    return {
        "id": stable_cosmos_ref(f"edge:{key}"),
        "schema": "cosmos.edge/1",
        "record_type": "edge",
        "authority": authority,
        "provenance": provenance,
        "temporal": temporal,
        "relation_type": relation,
        "source": source,
        "target": target,
    }


def _first_paragraph_after_heading(text: str, heading: str) -> str:
    marker = re.search(rf"^###\s+{re.escape(heading)}[^\n]*\n+", text, flags=re.MULTILINE)
    if not marker:
        raise ValueError(f"missing heading: {heading}")
    tail = text[marker.end():]
    paragraph = re.split(r"\n\s*\n", tail, maxsplit=1)[0]
    return " ".join(line.strip() for line in paragraph.splitlines()).strip()


def _phase9_tasks(phase_text: str, roadmap_text: str) -> list[dict[str, str]]:
    matches = list(re.finditer(r"^###\s+(P9\.\d{2})\s+—\s+(.+)$", phase_text, flags=re.MULTILINE))
    tasks: list[dict[str, str]] = []
    for index, match in enumerate(matches):
        task_id, title = match.group(1), match.group(2).strip()
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(phase_text)
        section = phase_text[start:end]
        purpose_match = re.search(r"\*\*Purpose:\*\*\s*(.+)", section)
        purpose = purpose_match.group(1).strip() if purpose_match else title
        artifact_match = re.search(r"`(docs/verification/[^`]+)`", section)
        roadmap_match = re.search(rf"- \[([ x])\] {re.escape(task_id)}\s+—", roadmap_text)
        completed = bool(roadmap_match and roadmap_match.group(1) == "x")
        tasks.append({
            "task_id": task_id,
            "title": title,
            "purpose": purpose,
            "state": "completed" if completed else "pending",
            "evidence_path": artifact_match.group(1) if artifact_match else None,
        })
    return tasks


def _current_phase(roadmap_text: str) -> int:
    current = 0
    for match in re.finditer(r"^## Phase (\d+)\s+—.+?\n\n\*\*Status:\s*([^*]+)\*\*", roadmap_text, flags=re.MULTILINE):
        number = int(match.group(1))
        status = match.group(2).strip()
        if status.startswith("IN PROGRESS"):
            return number
        if status == "COMPLETE":
            current = max(current, number)
    return current


def _recent_commits(root: Path, limit: int = 5) -> list[tuple[str, str, str]]:
    raw = _run_git(root, "log", f"-n{limit}", "--format=%H%x1f%cI%x1f%s")
    if not raw:
        return []
    result = []
    for line in raw.splitlines():
        sha, timestamp, subject = line.split("\x1f", 2)
        result.append((sha, timestamp, subject))
    return result


def _phase9_decomposition_statement(tasks: list[dict[str, str]]) -> str:
    return "Approved Phase 9 sequence: " + " -> ".join(
        f"{task['task_id']} {task['title']}" for task in tasks
    )


def _execution_protocol_statement(text: str) -> str:
    rules = []
    for match in re.finditer(r"^##\s+\d+\.\s+(.+)$", text, flags=re.MULTILINE):
        rules.append(match.group(1).strip())
    return "Cosmos development protocol: " + "; ".join(rules)


def _recent_changes_statement(commits: list[tuple[str, str, str]]) -> str:
    return "Recent committed repository changes: " + "; ".join(
        f"{sha[:12]} {subject}" for sha, _timestamp, subject in commits
    )


def project_repository(root: Path | None = None) -> RepositoryProjection:
    root = (root or repository_root()).resolve()
    revision = repository_revision(root)
    observed_at = repository_revision_time(root)

    required_docs = {
        "README.md": root / "README.md",
        "docs/VISION.md": root / "docs/VISION.md",
        "docs/ARCHITECTURE.md": root / "docs/ARCHITECTURE.md",
        "docs/PRINCIPLES.md": root / "docs/PRINCIPLES.md",
        "docs/EXECUTION-PROTOCOL.md": root / "docs/EXECUTION-PROTOCOL.md",
        "docs/SYSTEM-BOUNDARY.md": root / "docs/SYSTEM-BOUNDARY.md",
        "docs/FAILURE-MODES.md": root / "docs/FAILURE-MODES.md",
        "docs/TERMINOLOGY.md": root / "docs/TERMINOLOGY.md",
        "docs/ORIGINAL-PLAN.md": root / "docs/ORIGINAL-PLAN.md",
        "docs/ROADMAP.md": root / "docs/ROADMAP.md",
        "docs/phases/PHASE-9.md": root / "docs/phases/PHASE-9.md",
        "docs/verification/PHASE-9-SELF-HOSTING-PROTOCOL.md": root / "docs/verification/PHASE-9-SELF-HOSTING-PROTOCOL.md",
        "docs/verification/PHASE-9-REPOSITORY-PROJECTION.md": root / "docs/verification/PHASE-9-REPOSITORY-PROJECTION.md",
        "runtime/README.md": root / "runtime/README.md",
        "research/README.md": root / "research/README.md",
        "docs/verification/PHASE-7-CLOSEOUT.md": root / "docs/verification/PHASE-7-CLOSEOUT.md",
    }
    missing = [path for path, file in required_docs.items() if not file.is_file()]
    if missing:
        raise FileNotFoundError("missing canonical repository sources: " + ", ".join(missing))

    content = {path: file.read_text(encoding="utf-8") for path, file in required_docs.items()}
    roadmap = content["docs/ROADMAP.md"]
    phase9 = content["docs/phases/PHASE-9.md"]
    principles = content["docs/PRINCIPLES.md"]
    architecture = content["docs/ARCHITECTURE.md"]
    vision = content["docs/VISION.md"]
    execution_protocol = content["docs/EXECUTION-PROTOCOL.md"]

    graph: list[dict[str, Any]] = []
    graph.append(_entity("project:cosmos", "Cosmos", "core.project", "README.md", revision, observed_at, fixed_ref=PROJECT_REF))
    graph.append(_entity("repository:cosmos", "Cosmos Repository", "software.repository", "README.md", revision, observed_at, fixed_ref=REPOSITORY_REF))

    source_artifacts: dict[str, str] = {}
    for path in required_docs:
        artifact = _artifact(f"artifact:{path}", path, path, revision, observed_at)
        graph.append(artifact)
        source_artifacts[path] = artifact["id"]
        graph.append(_edge(f"repo-contains-{path}", "core.contains", REPOSITORY_REF, artifact["id"], revision, observed_at))

    phase_refs: dict[int, str] = {}
    for number in range(1, 10):
        phase_ref = stable_cosmos_ref(f"phase:{number}")
        phase_refs[number] = phase_ref
        graph.append(_entity(
            f"phase:{number}",
            f"Phase {number}",
            "project.phase",
            "docs/ROADMAP.md",
            revision,
            observed_at,
            fixed_ref=phase_ref,
        ))
        graph.append(_edge(f"project-phase-{number}", "core.contains", PROJECT_REF, phase_ref, revision, observed_at))

    runtime_surface_ref = stable_cosmos_ref("runtime:surface")
    research_surface_ref = stable_cosmos_ref("research:surface")
    graph.append(_entity(
        "runtime:surface",
        "Cosmos Runtime",
        "software.runtime",
        "runtime/README.md",
        revision,
        observed_at,
        fixed_ref=runtime_surface_ref,
    ))
    graph.append(_entity(
        "research:surface",
        "Cosmos Research Provenance",
        "research.surface",
        "research/README.md",
        revision,
        observed_at,
        fixed_ref=research_surface_ref,
    ))
    graph.append(_edge("project-runtime", "core.contains", PROJECT_REF, runtime_surface_ref, revision, observed_at))
    graph.append(_edge("project-research", "core.contains", PROJECT_REF, research_surface_ref, revision, observed_at))
    graph.append(_edge(
        "runtime-readme",
        "core.references",
        runtime_surface_ref,
        source_artifacts["runtime/README.md"],
        revision,
        observed_at,
    ))
    graph.append(_edge(
        "research-readme",
        "core.references",
        research_surface_ref,
        source_artifacts["research/README.md"],
        revision,
        observed_at,
    ))

    runtime_components = [
        ("context-binding-service", "ContextBindingService", "runtime/cosmos_runtime/context.py"),
        ("authorization-gateway", "AuthorizationGateway", "runtime/cosmos_runtime/authorization.py"),
        ("execution-engine", "ExecutionEngine", "runtime/cosmos_runtime/execution.py"),
        ("learning-maintenance-bridge", "LearningMaintenanceBridge", "runtime/cosmos_runtime/learning.py"),
        ("checkpoint-manager", "CheckpointManager", "runtime/cosmos_runtime/resilience.py"),
        ("repository-adapter", "RepositoryAdapter", "runtime/cosmos_runtime/effects.py"),
    ]
    for key, name, path in runtime_components:
        component = _entity(
            f"runtime-component:{key}",
            name,
            "software.component",
            path,
            revision,
            observed_at,
        )
        graph.append(component)
        graph.append(_edge(
            f"runtime-component-{key}",
            "core.contains",
            runtime_surface_ref,
            component["id"],
            revision,
            observed_at,
        ))

    tasks = _phase9_tasks(phase9, roadmap)

    decisions = [
        ("decision:definition", "Cosmos Definition", "decision", _first_paragraph_after_heading(vision, "Definition") if "### Definition" in vision else "Cosmos is a Semantic Operating Environment for Interchangeable Intelligence.", "docs/VISION.md"),
        ("project:purpose", "Cosmos Purpose", "claim", "Make durable context, knowledge, relationships, state, provenance, capabilities, and learning properties of the environment rather than properties of one model session.", "docs/VISION.md"),
        ("governance:execution-protocol", "Cosmos Execution Protocol", "rule", _execution_protocol_statement(execution_protocol), "docs/EXECUTION-PROTOCOL.md"),
        ("principle:i01", "I-01 — Durable environment", "rule", _first_paragraph_after_heading(principles, "I-01 — The environment is durable; the model is replaceable"), "docs/PRINCIPLES.md"),
        ("principle:i03", "I-03 — Bind context", "rule", _first_paragraph_after_heading(principles, "I-03 — Bind context; do not stuff context"), "docs/PRINCIPLES.md"),
        ("principle:i05", "I-05 — One authoritative home", "rule", _first_paragraph_after_heading(principles, "I-05 — One authoritative home per durable fact"), "docs/PRINCIPLES.md"),
        ("principle:i08", "I-08 — Effect boundaries", "rule", _first_paragraph_after_heading(principles, "I-08 — Freedom of reasoning, hard boundaries on effects"), "docs/PRINCIPLES.md"),
        ("principle:i10", "I-10 — Cold-start recoverability", "rule", _first_paragraph_after_heading(principles, "I-10 — Cold-start recoverability"), "docs/PRINCIPLES.md"),
        ("governance:g01", "G-01 — Repository over conversation", "policy", _first_paragraph_after_heading(principles, "G-01 — Repository over conversation"), "docs/PRINCIPLES.md"),
        ("governance:g02", "G-02 — Evidence-backed completion", "policy", _first_paragraph_after_heading(principles, "G-02 — Evidence-backed completion"), "docs/PRINCIPLES.md"),
        ("architecture:thesis", "Architectural thesis", "decision", re.split(r"\n\s*\n", architecture.split("## Architectural thesis",1)[1].strip(), maxsplit=1)[0].replace("\n"," "), "docs/ARCHITECTURE.md"),
    ]
    for key, name, klass, statement, path in decisions:
        knowledge = _knowledge(key, name, klass, statement, path, revision, observed_at, [PROJECT_REF, phase_refs[9]])
        graph.append(knowledge)
        graph.append(_edge(f"project-governed-{key}", "core.governed_by", PROJECT_REF, knowledge["id"], revision, observed_at))
        graph.append(_edge(f"knowledge-source-{key}", "core.references", knowledge["id"], source_artifacts[path], revision, observed_at))

    decomposition = _knowledge(
        "governance:phase9-decomposition",
        "Approved Phase 9 Decomposition",
        "rule",
        _phase9_decomposition_statement(tasks),
        "docs/phases/PHASE-9.md",
        revision,
        observed_at,
        [PROJECT_REF, phase_refs[9]],
    )
    graph.append(decomposition)
    graph.append(_edge(
        "phase9-governed-by-decomposition",
        "core.governed_by",
        phase_refs[9],
        decomposition["id"],
        revision,
        observed_at,
    ))
    graph.append(_edge(
        "project-governed-phase9-decomposition",
        "core.governed_by",
        PROJECT_REF,
        decomposition["id"],
        revision,
        observed_at,
    ))
    graph.append(_edge(
        "phase9-decomposition-source",
        "core.references",
        decomposition["id"],
        source_artifacts["docs/phases/PHASE-9.md"],
        revision,
        observed_at,
    ))

    current_sandbox = _knowledge(
        "runtime:sandbox-current",
        "Process isolation hard boundary",
        "rule",
        "Arbitrary process execution has no unrestricted host subprocess fallback and requires Bubblewrap-equivalent isolation; otherwise it fails closed.",
        "docs/verification/PHASE-7-CLOSEOUT.md",
        revision,
        observed_at,
        [PROJECT_REF, runtime_surface_ref],
    )
    historical_sandbox = _knowledge(
        "runtime:sandbox-host-subprocess-history",
        "Historical process sandbox design",
        "decision",
        "The earlier process sandbox constrained working directory and environment but still invoked an ordinary host subprocess.",
        "docs/verification/PHASE-7-CLOSEOUT.md",
        revision,
        observed_at,
        [PROJECT_REF, runtime_surface_ref],
        lifecycle_state="superseded",
    )
    graph.extend([current_sandbox, historical_sandbox])
    graph.append(_edge(
        "project-governed-sandbox-current",
        "core.governed_by",
        PROJECT_REF,
        current_sandbox["id"],
        revision,
        observed_at,
    ))
    graph.append(_edge(
        "sandbox-current-supersedes-history",
        "core.supersedes",
        current_sandbox["id"],
        historical_sandbox["id"],
        revision,
        observed_at,
    ))
    graph.append(_edge(
        "sandbox-current-source",
        "core.references",
        current_sandbox["id"],
        source_artifacts["docs/verification/PHASE-7-CLOSEOUT.md"],
        revision,
        observed_at,
    ))
    graph.append(_edge(
        "sandbox-history-source",
        "core.references",
        historical_sandbox["id"],
        source_artifacts["docs/verification/PHASE-7-CLOSEOUT.md"],
        revision,
        observed_at,
    ))

    for task in tasks:
        evidence_path = task.get("evidence_path")
        if task["state"] == "completed" and evidence_path:
            if not (root / evidence_path).is_file():
                raise FileNotFoundError(
                    f"completed {task['task_id']} is missing canonical evidence artifact {evidence_path}"
                )
            evidence = _artifact(
                f"evidence:{task['task_id']}",
                f"{task['task_id']} Verification Evidence",
                evidence_path,
                revision,
                observed_at,
            )
            graph.append(evidence)
        task_record = _task(
            task["task_id"],
            task["title"],
            task["purpose"],
            task["state"],
            "docs/phases/PHASE-9.md",
            revision,
            observed_at,
        )
        graph.append(task_record)
        graph.append(_edge(f"phase9-task-{task['task_id']}", "core.contains", phase_refs[9], task_record["id"], revision, observed_at))
        graph.append(_edge(f"task-source-{task['task_id']}", "core.references", task_record["id"], source_artifacts["docs/phases/PHASE-9.md"], revision, observed_at))
        if task["state"] == "completed" and evidence_path:
            graph.append(_edge(
                f"task-evidence-{task['task_id']}",
                "core.verifies",
                stable_cosmos_ref(f"evidence:{task['task_id']}"),
                task_record["id"],
                revision,
                observed_at,
            ))

    for previous, current in zip(tasks, tasks[1:]):
        graph.append(_edge(
            f"task-dependency-{current['task_id']}",
            "core.depends_on",
            stable_cosmos_ref(f"task:{current['task_id']}"),
            stable_cosmos_ref(f"task:{previous['task_id']}"),
            revision,
            observed_at,
        ))

    recent_commits = _recent_commits(root)
    recent_changes = _knowledge(
        "repository:recent-changes",
        "Recent Repository Changes",
        "reference",
        _recent_changes_statement(recent_commits),
        "README.md",
        revision,
        observed_at,
        [PROJECT_REF, REPOSITORY_REF],
    )
    graph.append(recent_changes)
    graph.append(_edge(
        "repository-recent-changes",
        "core.about",
        recent_changes["id"],
        REPOSITORY_REF,
        revision,
        observed_at,
    ))

    for sha, timestamp, subject in recent_commits:
        authority, provenance, temporal = _external_envelope("README.md", sha, timestamp)
        event = {
            "id": stable_cosmos_ref(f"commit:{sha}"),
            "schema": "cosmos.event/1",
            "record_type": "node",
            "node_type": "event",
            "display_name": subject[:160],
            "authority": authority,
            "provenance": provenance,
            "temporal": temporal,
            "event_type": "repository.commit",
            "occurred_at": timestamp,
            "subject_refs": [REPOSITORY_REF],
            "actor_refs": [],
        }
        graph.append(event)
        graph.append(_edge(f"repo-commit-{sha}", "core.about", event["id"], REPOSITORY_REF, revision, observed_at))

    current_phase = _current_phase(roadmap)
    current_next = next((task["task_id"] for task in tasks if task["state"] != "completed"), None)

    projection = RepositoryProjection(
        environment_id=SELF_HOSTING_ENVIRONMENT_ID,
        repository_revision=revision,
        repository_revision_time=observed_at,
        graph=tuple(graph),
        current_phase=current_phase,
        current_next_task=current_next,
        source_paths=tuple(required_docs),
    )
    validate_projection(projection)
    return projection


def validate_projection(projection: RepositoryProjection) -> None:
    if projection.environment_id != SELF_HOSTING_ENVIRONMENT_ID:
        raise ValueError("projection environment identity mismatch")
    if not projection.repository_revision:
        raise ValueError("projection lacks repository revision")
    ids = [record["id"] for record in projection.graph]
    if len(ids) != len(set(ids)):
        raise ValueError("projection contains duplicate Cosmos IDs")

    with tempfile.TemporaryDirectory(prefix="cosmos-self-hosting-projection-") as temp:
        path = Path(temp) / "graph.json"
        path.write_text(json.dumps(list(projection.graph), indent=2) + "\n", encoding="utf-8")
        errors = validate_graph(path)
        if errors:
            raise ValueError("projection violates canonical ontology:\n" + "\n".join(errors))

    for record in projection.graph:
        if record["record_type"] != "node":
            continue
        authority = record.get("authority", {})
        if authority.get("class") in {"derived", "external"}:
            source = authority.get("source")
            if not isinstance(source, dict) or source.get("system") != "git":
                raise ValueError(f"projected record {record['id']} lacks Git source authority")
            if not source.get("revision"):
                raise ValueError(f"projected record {record['id']} lacks Git revision provenance")


def projection_summary(projection: RepositoryProjection) -> dict[str, Any]:
    nodes = [record for record in projection.graph if record["record_type"] == "node"]
    edges = [record for record in projection.graph if record["record_type"] == "edge"]
    return {
        "environment_id": projection.environment_id,
        "repository_revision": projection.repository_revision,
        "digest": projection.digest,
        "current_phase": projection.current_phase,
        "current_next_task": projection.current_next_task,
        "node_count": len(nodes),
        "edge_count": len(edges),
        "source_count": len(projection.source_paths),
        "node_types": sorted({record.get("node_type") for record in nodes if record.get("node_type")}),
        "relation_types": sorted({record["relation_type"] for record in edges}),
    }


def main() -> int:
    projection = project_repository()
    print(json.dumps(projection_summary(projection), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
