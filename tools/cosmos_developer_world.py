from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import re
import subprocess
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MANIFEST_NAME = "cosmos.environment.json"
GRAPH_RELATIVE = ".cosmos/graph.json"
CURRENT_RELATIVE = ".cosmos/CURRENT.md"
STATE_RELATIVE = ".cosmos/project-state.json"
MANAGED_EXTENSION = "cosmos_developer_projection"
ID_EPOCH_MS = 1788264000000

AUTHORITY_NAME_RE = re.compile(
    r"(?:^|[-_.])(CONSTITUTION|REQUIREMENTS?|DECISIONS?|STATUS|ROADMAP|PLAN|"
    r"GAP[-_ ]?ANALYSIS|POLICY|GOVERNANCE|SPECIFICATION|SPEC|README)(?:[-_.]|$)",
    re.IGNORECASE,
)
LABEL_RE = re.compile(
    r"^\s*\*\*(Current phase|Current task|Next|Status|Overall progress)\s*:\*\*\s*(.+?)\s*$",
    re.IGNORECASE,
)
BINDING_RE = re.compile(
    r"\b(STOP|BLOCKED|BLOCKER|MUST|MUST NOT|DO NOT|SHALL|REQUIRED|REQUIRES|UNTIL|BINDING)\b",
    re.IGNORECASE,
)
CURRENT_RE = re.compile(
    r"\b(CURRENT|NEXT|NOW|IN PROGRESS|READY|AFTER|BEFORE)\b",
    re.IGNORECASE,
)


def _run_git(root: Path, *args: str, check: bool = True) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        check=check,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _project_root(path: Path | str) -> Path:
    candidate = Path(path).resolve()
    if not candidate.is_dir():
        raise ValueError(f"project root is not a directory: {candidate}")
    try:
        return Path(_run_git(candidate, "rev-parse", "--show-toplevel")).resolve()
    except subprocess.CalledProcessError as exc:
        raise ValueError("Developer Cosmos projection requires an existing Git repository") from exc


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _stable_ref(identity: str, semantic_key: str) -> str:
    timestamp_hex = f"{ID_EPOCH_MS & ((1 << 48) - 1):012x}"
    digest = hashlib.sha256(
        ("cosmos-developer-project:" + identity + ":" + semantic_key).encode()
    ).hexdigest()
    rand_a = digest[:3]
    rand_b = "8" + digest[3:6]
    rand_c = digest[6:18]
    return (
        f"cosmos:{timestamp_hex[:8]}-{timestamp_hex[8:12]}-"
        f"7{rand_a}-{rand_b}-{rand_c}"
    )


def _remote_or_root(root: Path) -> str:
    remote = _run_git(root, "config", "--get", "remote.origin.url", check=False)
    return remote or root.as_uri()


def _locator(identity: str, path: str, revision: str, *, external_id: str | None = None) -> dict[str, str]:
    normalized = Path(path).as_posix()
    locator = {
        "system": "git",
        "uri": f"{identity}#{normalized}",
        "revision": revision,
        "display": normalized,
    }
    if external_id:
        locator["external_id"] = external_id
    return locator


def _managed(kind: str, **extra: Any) -> dict[str, Any]:
    return {MANAGED_EXTENSION: {"managed": True, "kind": kind, **extra}}


def _derived_envelope(locator: dict[str, str], observed_at: str):
    return (
        {"class": "derived", "source": locator},
        [{"relation": "observed_from", "source": locator, "observed_at": observed_at}],
        {"created_at": observed_at, "observed_at": observed_at},
    )


def _external_envelope(locator: dict[str, str], observed_at: str):
    return (
        {"class": "external", "source": locator},
        [{"relation": "observed_from", "source": locator, "observed_at": observed_at}],
        {"created_at": observed_at, "observed_at": observed_at},
    )


def _edge(*, identity: str, key: str, relation: str, source: str, target: str, locator: dict[str, str], observed_at: str):
    authority, provenance, temporal = _derived_envelope(locator, observed_at)
    return {
        "id": _stable_ref(identity, f"edge:{key}"),
        "schema": "cosmos.edge/1",
        "record_type": "edge",
        "authority": authority,
        "provenance": provenance,
        "temporal": temporal,
        "extensions": _managed("edge"),
        "relation_type": relation,
        "source": source,
        "target": target,
    }


def _artifact_type(path: str) -> str:
    p = Path(path)
    low = path.lower()
    if low.startswith(".github/workflows/"):
        return "software.workflow"
    if "/test" in f"/{low}" or low.startswith("test/") or low.startswith("tests/"):
        return "software.test_file"
    if p.suffix.lower() in {".md", ".mdx", ".rst", ".txt"}:
        return "project.document"
    if p.suffix.lower() in {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".kt", ".cs", ".cpp", ".c", ".h", ".hpp", ".rb", ".php", ".swift", ".scala", ".sh", ".ps1"}:
        return "software.source_file"
    if p.suffix.lower() in {".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".xml", ".lock"}:
        return "software.configuration"
    return "repository.file"


def _project_files(root: Path) -> list[str]:
    raw = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        check=True,
        capture_output=True,
    ).stdout.decode("utf-8", errors="surrogateescape")
    paths = []
    for value in raw.split("\0"):
        if not value:
            continue
        path = Path(value).as_posix()
        if path == MANIFEST_NAME or path == "CLAUDE.local.md" or path.startswith(".cosmos/") or path.startswith(".git/") or path.startswith(".claude/plans/"):
            continue
        if (root / path).is_file():
            paths.append(path)
    return sorted(set(paths))


def _fingerprint(root: Path, paths: list[str]) -> str:
    payload = [_run_git(root, "rev-parse", "HEAD")]
    for path in paths:
        target = root / path
        try:
            stat = target.stat()
            payload.append(f"{path}:{stat.st_size}:{stat.st_mtime_ns}")
        except FileNotFoundError:
            payload.append(path + ":missing")
    return hashlib.sha256("\n".join(payload).encode()).hexdigest()


def _content_hash(path: Path):
    try:
        if path.stat().st_size > 2_000_000:
            return None
        return {"algorithm": "sha256", "value": hashlib.sha256(path.read_bytes()).hexdigest()}
    except OSError:
        return None


def _artifact(*, identity: str, project_ref: str, repository_ref: str, path: str, revision: str, observed_at: str):
    locator = _locator(identity, path, revision)
    authority, provenance, temporal = _external_envelope(locator, observed_at)
    node = {
        "id": _stable_ref(identity, f"artifact:{path}"),
        "schema": "cosmos.artifact/1",
        "record_type": "node",
        "node_type": "artifact",
        "display_name": path,
        "authority": authority,
        "provenance": provenance,
        "temporal": temporal,
        "extensions": _managed("artifact", source_path=path),
        "artifact_type": _artifact_type(path),
        "locations": [locator],
        "revision": revision,
    }
    guessed, _ = mimetypes.guess_type(path)
    if guessed:
        node["media_type"] = guessed
    edges = [
        _edge(identity=identity, key=f"repository-contains:{path}", relation="core.contains", source=repository_ref, target=node["id"], locator=locator, observed_at=observed_at),
        _edge(identity=identity, key=f"artifact-about-project:{path}", relation="core.about", source=node["id"], target=project_ref, locator=locator, observed_at=observed_at),
    ]
    return node, edges


def _authority_rank(path: str) -> int:
    name = Path(path).name
    score = 120 if AUTHORITY_NAME_RE.search(name) else 0
    if path.lower().startswith("docs/"):
        score += 20
    upper = name.upper()
    if "STATUS" in upper:
        score += 80
    if "DECISION" in upper or "CONSTITUTION" in upper or "REQUIREMENT" in upper:
        score += 70
    if "ROADMAP" in upper or "PLAN" in upper:
        score += 40
    return score


def _markdown_blocks(text: str):
    blocks = []
    lines = text.splitlines()
    buffer = []
    start = 1
    in_fence = False

    def flush():
        nonlocal buffer
        if buffer:
            value = " ".join(item.strip() for item in buffer if item.strip()).strip()
            if value and not value.startswith("#"):
                blocks.append((start, value))
        buffer = []

    for index, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("~~~") or stripped.startswith(chr(96) * 3):
            flush()
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if not stripped or stripped.startswith("#"):
            flush()
            continue
        if LABEL_RE.match(stripped):
            flush()
            blocks.append((index, stripped))
            continue
        if not buffer:
            start = index
        buffer.append(line)
    flush()
    return blocks


def _knowledge_candidates(root: Path, paths: list[str]):
    candidates = []
    for path in paths:
        if Path(path).suffix.lower() not in {".md", ".mdx", ".rst", ".txt"}:
            continue
        authority = _authority_rank(path)
        if authority <= 0:
            continue
        target = root / path
        try:
            if target.stat().st_size > 750_000:
                continue
            text = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        total_lines = max(1, len(text.splitlines()))
        for line_no, statement in _markdown_blocks(text):
            if len(statement) < 12:
                continue
            label_match = LABEL_RE.match(statement)
            label = label_match.group(1).lower() if label_match else None
            if label_match:
                statement = label_match.group(2).strip()
            binding = bool(BINDING_RE.search(statement))
            current = bool(CURRENT_RE.search(statement))
            score = authority
            score += {"next": 1000, "current task": 950, "current phase": 700, "status": 550, "overall progress": 450}.get(label, 0)
            if binding:
                score += 300
            if current:
                score += 120
            score += int(40 * (line_no / total_lines))
            if label is None and not binding and not current:
                continue
            candidates.append({
                "path": path,
                "line": line_no,
                "statement": statement[:1600],
                "score": score,
                "label": label,
                "binding": binding,
                "current": current,
            })
    candidates.sort(key=lambda item: (-int(item["score"]), item["path"], int(item["line"])))
    seen = set()
    unique = []
    for item in candidates:
        normalized = re.sub(r"\s+", " ", str(item["statement"]).lower()).strip()
        if normalized not in seen:
            seen.add(normalized)
            unique.append(item)
    return unique[:64]


def _knowledge_node(*, identity: str, project_ref: str, candidate: dict[str, Any], revision: str, observed_at: str):
    path = str(candidate["path"])
    line = int(candidate["line"])
    locator = _locator(identity, path, revision, external_id=f"L{line}")
    authority, provenance, temporal = _derived_envelope(locator, observed_at)
    label = str(candidate.get("label") or "project signal")
    return {
        "id": _stable_ref(identity, f"knowledge:{path}:{line}:{candidate['statement']}"),
        "schema": "cosmos.knowledge/1",
        "record_type": "node",
        "node_type": "knowledge",
        "display_name": f"{label.title()} — {path}:{line}",
        "authority": authority,
        "provenance": provenance,
        "temporal": temporal,
        "extensions": _managed("knowledge", source_path=path, source_line=line, score=int(candidate["score"]), signal_label=candidate.get("label")),
        "knowledge_class": "rule" if candidate.get("binding") else "claim",
        "statement": str(candidate["statement"]),
        "lifecycle_state": "active",
        "scope_refs": [project_ref],
    }


def _current_objective(candidates):
    for wanted in ("next", "current task"):
        for candidate in candidates:
            if candidate.get("label") == wanted:
                return str(candidate["statement"]), candidate
    if candidates:
        return str(candidates[0]["statement"]), candidates[0]
    return "Inspect the current project state and determine the next required work.", None


def _recent_commits(root: Path, limit: int = 8):
    raw = _run_git(root, "log", f"-n{limit}", "--format=%H%x1f%cI%x1f%s", check=False)
    result = []
    for line in raw.splitlines():
        try:
            result.append(tuple(line.split("\x1f", 2)))
        except ValueError:
            continue
    return [item for item in result if len(item) == 3]


def _base_refs(graph):
    project = next((r for r in graph if r.get("record_type") == "node" and r.get("node_type") == "entity" and r.get("entity_type") == "core.project"), None)
    repository = next((r for r in graph if r.get("record_type") == "node" and r.get("node_type") == "artifact" and r.get("artifact_type") == "software.source_tree"), None)
    if project is None or repository is None:
        raise ValueError("Developer Cosmos graph must contain the bootstrap project and repository nodes")
    return str(project["id"]), str(repository["id"])


def _is_managed(record):
    return bool((record.get("extensions") or {}).get(MANAGED_EXTENSION, {}).get("managed"))


def _validate_graph_records(records, root: Path):
    from tools.validate_ontology import validate_graph
    temp_path = root / ".cosmos" / "graph.next.json"
    temp_path.write_text(json.dumps(records, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    errors = validate_graph(temp_path)
    if errors:
        raise ValueError("projected Cosmos graph failed validation:\n" + "\n".join(errors))
    temp_path.unlink(missing_ok=True)


def _render_current(*, environment_id, revision, fingerprint, objective, task_ref, current_source, candidates, graph, observed_at):
    node_count = sum(r.get("record_type") == "node" for r in graph)
    edge_count = sum(r.get("record_type") == "edge" for r in graph)
    lines = [
        "# Cosmos current project state", "",
        f"- Environment: {environment_id}",
        f"- Git revision: {revision}",
        f"- Projection fingerprint: {fingerprint[:16]}",
        f"- Refreshed: {observed_at}",
        f"- World size: {node_count} nodes / {edge_count} edges",
        "", "## Current task", "", f"**{objective}**", "", f"Task node: {task_ref}",
    ]
    if current_source:
        lines.append(f"Source: {current_source['path']}:{current_source['line']} (signal: {current_source.get('label') or 'project state'})")
    lines.extend(["", "## Current project signals", ""])
    for candidate in candidates[:8]:
        lines.append(f"- {candidate['path']}:{candidate['line']} — {candidate['statement']}")
    lines.extend([
        "", "## Navigate the world", "",
        "Do not reconstruct the whole project by default. Start from the current task and traverse outward only when needed.", "",
        "From Claude Code, use its normal shell/tooling to query Cosmos:", "",
        "powershell -NoProfile -ExecutionPolicy Bypass -File .cosmos/cosmos-world.ps1 current",
        "powershell -NoProfile -ExecutionPolicy Bypass -File .cosmos/cosmos-world.ps1 neighborhood <cosmos-ref> --hops 2",
        "powershell -NoProfile -ExecutionPolicy Bypass -File .cosmos/cosmos-world.ps1 follow <cosmos-ref>",
        "powershell -NoProfile -ExecutionPolicy Bypass -File .cosmos/cosmos-world.ps1 search <terms>", "",
        "The navigator refreshes the projection before answering, so normal repository changes become visible without replacing Claude Code's tools.", "",
    ])
    return "\n".join(lines)


def refresh_project_world(project_root: Path | str, *, force: bool = False):
    root = _project_root(project_root)
    manifest_path = root / MANIFEST_NAME
    graph_path = root / GRAPH_RELATIVE
    if not manifest_path.is_file() or not graph_path.is_file():
        raise FileNotFoundError("project must already be attached to Cosmos before projection")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    environment_id = str(manifest["environment_id"])
    if str(manifest.get("environment_kind")) != "developer":
        raise ValueError("generic project projection currently requires a Developer Cosmos environment")
    original_graph = json.loads(graph_path.read_text(encoding="utf-8"))
    base_graph = [record for record in original_graph if not _is_managed(record)]
    project_ref, repository_ref = _base_refs(base_graph)
    identity = _remote_or_root(root)
    revision = _run_git(root, "rev-parse", "HEAD")
    observed_at = _now()
    paths = _project_files(root)
    fingerprint = _fingerprint(root, paths)
    state_path = root / STATE_RELATIVE
    if not force and state_path.is_file():
        try:
            prior = json.loads(state_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            prior = {}
        if prior.get("fingerprint") == fingerprint and (root / CURRENT_RELATIVE).is_file() and any(_is_managed(record) for record in original_graph):
            return {**prior, "refreshed": False, "graph": str(graph_path), "current": str(root / CURRENT_RELATIVE)}

    graph = list(base_graph)
    artifact_refs = {}
    for path in paths:
        node, edges = _artifact(identity=identity, project_ref=project_ref, repository_ref=repository_ref, path=path, revision=revision, observed_at=observed_at)
        content_hash = _content_hash(root / path)
        if content_hash:
            node["content_hash"] = content_hash
        try:
            node["size_bytes"] = (root / path).stat().st_size
        except OSError:
            pass
        graph.append(node)
        graph.extend(edges)
        artifact_refs[path] = node["id"]

    candidates = _knowledge_candidates(root, paths)
    knowledge_by_candidate = []
    for candidate in candidates:
        knowledge = _knowledge_node(identity=identity, project_ref=project_ref, candidate=candidate, revision=revision, observed_at=observed_at)
        graph.append(knowledge)
        knowledge_by_candidate.append((candidate, knowledge))
        locator = _locator(identity, str(candidate["path"]), revision, external_id=f"L{candidate['line']}")
        graph.append(_edge(identity=identity, key=f"knowledge-references:{knowledge['id']}", relation="core.references", source=knowledge["id"], target=artifact_refs[str(candidate["path"])], locator=locator, observed_at=observed_at))
        graph.append(_edge(identity=identity, key=f"knowledge-about-project:{knowledge['id']}", relation="core.about", source=knowledge["id"], target=project_ref, locator=locator, observed_at=observed_at))

    objective, current_source = _current_objective(candidates)
    task_ref = _stable_ref(identity, "task:current-project-work")
    task_locator = _locator(identity, str(current_source["path"]) if current_source else "README.md", revision, external_id=(f"L{current_source['line']}" if current_source else None))
    task_authority, task_provenance, task_temporal = _derived_envelope(task_locator, observed_at)
    graph.append({
        "id": task_ref,
        "schema": "cosmos.task/1",
        "record_type": "node",
        "node_type": "task",
        "display_name": "Current project work",
        "authority": task_authority,
        "provenance": task_provenance,
        "temporal": task_temporal,
        "extensions": _managed("current_task", source_path=(current_source["path"] if current_source else None), source_line=(current_source["line"] if current_source else None)),
        "objective": objective,
        "task_state": "pending",
        "completion_evidence_refs": [],
    })
    graph.append(_edge(identity=identity, key="project-contains-current-task", relation="core.contains", source=project_ref, target=task_ref, locator=task_locator, observed_at=observed_at))

    for index, pair in enumerate(knowledge_by_candidate):
        if index >= 12:
            break
        candidate, knowledge = pair
        relation = "core.governed_by" if candidate.get("binding") else "core.requires"
        if not candidate.get("binding") and candidate.get("label") not in {"next", "current task", "current phase", "status"}:
            continue
        graph.append(_edge(identity=identity, key=f"current-task-{relation}:{knowledge['id']}", relation=relation, source=task_ref, target=knowledge["id"], locator=_locator(identity, str(candidate["path"]), revision, external_id=f"L{candidate['line']}"), observed_at=observed_at))

    for sha, timestamp, subject in _recent_commits(root):
        locator = {"system": "git", "uri": identity, "external_id": sha, "revision": sha, "display": f"{sha[:12]} {subject}"}
        authority, provenance, temporal = _external_envelope(locator, observed_at)
        commit_ref = _stable_ref(identity, f"commit:{sha}")
        graph.append({
            "id": commit_ref,
            "schema": "cosmos.artifact/1",
            "record_type": "node",
            "node_type": "artifact",
            "display_name": f"{sha[:12]} — {subject}",
            "authority": authority,
            "provenance": provenance,
            "temporal": temporal,
            "extensions": _managed("commit", commit_timestamp=timestamp),
            "artifact_type": "software.commit",
            "locations": [locator],
            "revision": sha,
        })
        graph.append(_edge(identity=identity, key=f"repository-contains-commit:{sha}", relation="core.contains", source=repository_ref, target=commit_ref, locator=locator, observed_at=observed_at))

    _validate_graph_records(graph, root)
    graph_path.write_text(json.dumps(graph, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    current_path = root / CURRENT_RELATIVE
    current_path.write_text(_render_current(environment_id=environment_id, revision=revision, fingerprint=fingerprint, objective=objective, task_ref=task_ref, current_source=current_source, candidates=candidates, graph=graph, observed_at=observed_at), encoding="utf-8")
    state = {
        "environment_id": environment_id,
        "environment_kind": "developer",
        "revision": revision,
        "fingerprint": fingerprint,
        "refreshed_at": observed_at,
        "current_task_ref": task_ref,
        "current_objective": objective,
        "current_source": current_source,
        "project_file_count": len(paths),
        "knowledge_signal_count": len(candidates),
        "node_count": sum(r.get("record_type") == "node" for r in graph),
        "edge_count": sum(r.get("record_type") == "edge" for r in graph),
    }
    state_path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**state, "refreshed": True, "graph": str(graph_path), "current": str(current_path)}


def _load_graph(root: Path):
    return json.loads((root / GRAPH_RELATIVE).read_text(encoding="utf-8"))


def _node_summary(record):
    result = {"id": record.get("id"), "node_type": record.get("node_type"), "display_name": record.get("display_name")}
    for key in ("entity_type", "artifact_type", "knowledge_class", "lifecycle_state", "statement", "objective", "task_state", "description", "revision"):
        if record.get(key) is not None:
            result[key] = record.get(key)
    extensions = (record.get("extensions") or {}).get(MANAGED_EXTENSION)
    if extensions:
        result["projection"] = extensions
    return result


def follow_node(project_root, ref, *, relation=None, direction="both", refresh=True):
    root = _project_root(project_root)
    if refresh:
        refresh_project_world(root)
    graph = _load_graph(root)
    nodes = {r["id"]: r for r in graph if r.get("record_type") == "node"}
    if ref not in nodes:
        raise KeyError(f"unknown Cosmos ref: {ref}")
    relations = []
    for edge in graph:
        if edge.get("record_type") != "edge" or (relation and edge.get("relation_type") != relation):
            continue
        other_ref = None
        edge_direction = None
        if direction in {"both", "out"} and edge.get("source") == ref:
            other_ref, edge_direction = edge.get("target"), "out"
        elif direction in {"both", "in"} and edge.get("target") == ref:
            other_ref, edge_direction = edge.get("source"), "in"
        if other_ref is not None:
            other = nodes.get(str(other_ref))
            relations.append({"direction": edge_direction, "relation": edge.get("relation_type"), "edge_id": edge.get("id"), "node": _node_summary(other) if other else {"id": other_ref}})
    return {"ref": ref, "node": _node_summary(nodes[ref]), "relations": relations}


def current_project_state(project_root):
    root = _project_root(project_root)
    refresh = refresh_project_world(root)
    state = json.loads((root / STATE_RELATIVE).read_text(encoding="utf-8"))
    graph = _load_graph(root)
    task = next(r for r in graph if r.get("id") == state["current_task_ref"])
    related = follow_node(root, state["current_task_ref"], refresh=False)
    return {
        "environment_id": state["environment_id"],
        "revision": state["revision"],
        "refreshed": refresh["refreshed"],
        "current_task": _node_summary(task),
        "relations": related["relations"],
        "world": {k: state[k] for k in ("node_count", "edge_count", "project_file_count", "knowledge_signal_count")},
    }


def get_node(project_root, ref, *, refresh=True):
    root = _project_root(project_root)
    if refresh:
        refresh_project_world(root)
    record = next((r for r in _load_graph(root) if r.get("id") == ref), None)
    if record is None:
        raise KeyError(f"unknown Cosmos ref: {ref}")
    return record


def neighborhood(project_root, ref, *, hops=2, limit=64):
    root = _project_root(project_root)
    refresh_project_world(root)
    graph = _load_graph(root)
    nodes = {r["id"]: r for r in graph if r.get("record_type") == "node"}
    if ref not in nodes:
        raise KeyError(f"unknown Cosmos ref: {ref}")
    edges = [r for r in graph if r.get("record_type") == "edge"]
    seen = {ref}
    queue = deque([(ref, 0)])
    discovered = []
    traversed = []
    while queue and len(discovered) < limit:
        current, depth = queue.popleft()
        if depth >= hops:
            continue
        for edge in edges:
            other = None
            direction = None
            if edge.get("source") == current:
                other, direction = str(edge.get("target")), "out"
            elif edge.get("target") == current:
                other, direction = str(edge.get("source")), "in"
            if other is None:
                continue
            traversed.append({"from": current, "direction": direction, "relation": edge.get("relation_type"), "to": other})
            if other in seen or other not in nodes:
                continue
            seen.add(other)
            discovered.append(_node_summary(nodes[other]))
            queue.append((other, depth + 1))
            if len(discovered) >= limit:
                break
    return {"anchor": _node_summary(nodes[ref]), "hops": hops, "nodes": discovered, "edges": traversed[: limit * 4]}


def search_world(project_root, query, *, limit=20):
    root = _project_root(project_root)
    refresh_project_world(root)
    terms = [t.lower() for t in re.findall(r"[A-Za-z0-9_.#/-]+", query) if t]
    scored = []
    for record in _load_graph(root):
        if record.get("record_type") != "node":
            continue
        haystack = " ".join(str(record.get(k) or "") for k in ("display_name", "statement", "objective", "description", "artifact_type", "entity_type")).lower()
        hits = sum(term in haystack for term in terms)
        if hits:
            scored.append((hits, record))
    scored.sort(key=lambda item: (-item[0], str(item[1].get("display_name") or item[1].get("id"))))
    return {"query": query, "results": [{"score": score, **_node_summary(record)} for score, record in scored[:limit]]}


def watch_project(project_root, *, interval=2.0):
    root = _project_root(project_root)
    last = None
    while True:
        result = refresh_project_world(root)
        fingerprint = result["fingerprint"]
        if fingerprint != last:
            print(json.dumps({"event": "cosmos.world.refreshed" if result["refreshed"] else "cosmos.world.current", "fingerprint": fingerprint, "revision": result["revision"], "current_objective": result["current_objective"], "node_count": result["node_count"], "edge_count": result["edge_count"]}), flush=True)
            last = fingerprint
        time.sleep(max(0.5, interval))


def main():
    parser = argparse.ArgumentParser(prog="cosmos-developer-world", description="Project, refresh, and navigate a generic Developer Cosmos world.")
    parser.add_argument("project_root", type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    refresh_parser = sub.add_parser("refresh")
    refresh_parser.add_argument("--force", action="store_true")
    sub.add_parser("current")
    node_parser = sub.add_parser("node")
    node_parser.add_argument("ref")
    follow_parser = sub.add_parser("follow")
    follow_parser.add_argument("ref")
    follow_parser.add_argument("--relation")
    follow_parser.add_argument("--direction", choices=["both", "in", "out"], default="both")
    neighborhood_parser = sub.add_parser("neighborhood")
    neighborhood_parser.add_argument("ref")
    neighborhood_parser.add_argument("--hops", type=int, default=2)
    neighborhood_parser.add_argument("--limit", type=int, default=64)
    search_parser = sub.add_parser("search")
    search_parser.add_argument("query", nargs="+")
    search_parser.add_argument("--limit", type=int, default=20)
    watch_parser = sub.add_parser("watch")
    watch_parser.add_argument("--interval", type=float, default=2.0)
    args = parser.parse_args()

    if args.command == "refresh":
        result = refresh_project_world(args.project_root, force=args.force)
    elif args.command == "current":
        result = current_project_state(args.project_root)
    elif args.command == "node":
        result = get_node(args.project_root, args.ref)
    elif args.command == "follow":
        result = follow_node(args.project_root, args.ref, relation=args.relation, direction=args.direction)
    elif args.command == "neighborhood":
        result = neighborhood(args.project_root, args.ref, hops=max(0, args.hops), limit=max(1, args.limit))
    elif args.command == "search":
        result = search_world(args.project_root, " ".join(args.query), limit=max(1, args.limit))
    elif args.command == "watch":
        watch_project(args.project_root, interval=args.interval)
        return 0
    else:
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
