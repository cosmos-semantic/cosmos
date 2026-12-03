from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import os
import re
from tools import cosmos_proc as subprocess
import sys
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import cosmos_background as bg  # noqa: E402

MANIFEST_NAME = "cosmos.environment.json"
GRAPH_RELATIVE = ".cosmos/graph.json"
CURRENT_RELATIVE = ".cosmos/CURRENT.md"
STATE_RELATIVE = ".cosmos/project-state.json"
NAVIGATOR_RELATIVE = ".cosmos/cosmos-world.ps1"
MANAGED_EXTENSION = "cosmos_developer_projection"
# Bump when the shape of the managed projection changes so the fast path re-projects.
# 2: managed records are merged alongside prebuilt environment-pack graphs (W1a.03).
# 3: current_task derives from docs/backlog.json + docs/handover.json when present (X-122).
PROJECTION_VERSION = 3
ID_EPOCH_MS = 1788264000000

AUTHORITY_NAME_RE = re.compile(
    r"(?:^|[-_.])(CONSTITUTION|REQUIREMENTS?|DECISIONS?|STATUS|ROADMAP|PLAN|"
    r"GAP[-_ ]?ANALYSIS|POLICY|GOVERNANCE|SPECIFICATION|SPEC|README)(?:[-_.]|$)",
    re.IGNORECASE,
)
_LABEL_NAMES = r"Current next task|Current task|Next task|Next|Current phase|Status|Overall progress|Decision|Rule"
# Both "**Label:** value" and "**Label: value**" forms are declarations.
LABEL_RE = re.compile(
    rf"^\s*\*\*({_LABEL_NAMES})\s*:\*\*\s*(.+?)\s*$",
    re.IGNORECASE,
)
LABEL_INLINE_RE = re.compile(
    rf"^\s*\*\*({_LABEL_NAMES})\s*:\s*(.+?)\s*\*\*\s*$",
    re.IGNORECASE,
)
# Explicit, machine-readable declaration; takes precedence over every heuristic.
# Markers count only when they stand alone on a line (never when quoted or described in prose).
MARKER_RE = re.compile(r"^\s*<!--\s*cosmos:current-task:\s*(.+?)\s*-->\s*$", re.IGNORECASE)
# Whole-word matches only: "context-binding" is not a binding rule.
BINDING_RE = re.compile(
    r"(?<![\w-])(STOP|BLOCKED|BLOCKER|MUST|MUST NOT|DO NOT|SHALL|REQUIRED|REQUIRES|UNTIL|BINDING)(?![\w-])",
    re.IGNORECASE,
)
CURRENT_RE = re.compile(
    r"(?<![\w-])(CURRENT|NEXT|NOW|IN PROGRESS|READY|AFTER|BEFORE)(?![\w-])",
    re.IGNORECASE,
)
# Finished work is never the current objective.
COMPLETED_RE = re.compile(
    r"^\W*(COMPLETE|COMPLETED|CLOSED|DONE|SUPERSEDED|CERTIFIED|MERGED|NONE)(?![\w-])|(?<![\w-])is (closed|complete)(?![\w-])",
    re.IGNORECASE,
)
# Documents marked historical (e.g. dated verification records) never declare current work.
HISTORICAL_RE = re.compile(r"^\s*<!--\s*cosmos:historical\b[^>]*-->\s*$", re.IGNORECASE | re.MULTILINE)
# "see `docs/plans/TRACKER.md`" style pointers are followed one hop.
POINTER_RE = re.compile(r"^see\s+`?([^`\s]+\.(?:md|mdx|rst|txt))`?\s*\.?\s*$", re.IGNORECASE)
# Any "see ..." value is an indirection, never an objective in itself.
BARE_POINTER_RE = re.compile(r"^see(?![\w-])", re.IGNORECASE)
LABEL_WEIGHTS = {
    "marker": 2000,
    "current next task": 1100,
    "next": 1000,
    "next task": 1000,
    "current task": 950,
    "current phase": 700,
    "status": 550,
    "overall progress": 450,
}
OBJECTIVE_LABELS = ("current next task", "next", "next task", "current task")
UNDECLARED_OBJECTIVE = (
    "No current task is declared. Declare one with a `**Current task:**` label "
    "or a `<!-- cosmos:current-task: ... -->` marker."
)


def _match_label(statement: str):
    """Return (label, value) for a label declaration in either supported form, else None."""
    match = LABEL_RE.match(statement) or LABEL_INLINE_RE.match(statement)
    if not match:
        return None
    return match.group(1).lower(), match.group(2).strip()


# W1.02: bounded git children in the world builder.
GIT_TIMEOUT = 60


def _head_or_unborn(root: Path) -> str:
    """The commit HEAD points at, or "unborn" in a repository with no commit yet."""
    return _run_git(root, "rev-parse", "--verify", "-q", "HEAD", check=False) or "unborn"


def _run_git(root: Path, *args: str, check: bool = True) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        check=check,
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT,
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
        timeout=GIT_TIMEOUT,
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


def _stat_all(root: Path, paths: list[str]) -> dict[str, tuple[int, int] | None]:
    """Stat every project file once: (size, mtime_ns), or None if it vanished mid-walk.

    Shared by ``_fingerprint`` (whole-project change detection) and the artifact
    loop's per-file reuse decision, so a refresh stats each file exactly once
    regardless of file count — stat is cheap (no content read); the expensive
    work (_content_hash) is what per-file reuse actually saves.
    """
    stats: dict[str, tuple[int, int] | None] = {}
    for path in paths:
        try:
            st = (root / path).stat()
            stats[path] = (st.st_size, st.st_mtime_ns)
        except FileNotFoundError:
            stats[path] = None
    return stats


def _fingerprint(root: Path, paths: list[str], stats: dict[str, tuple[int, int] | None]) -> str:
    payload = [_head_or_unborn(root)]
    for path in paths:
        stat = stats.get(path)
        if stat is None:
            payload.append(path + ":missing")
        else:
            payload.append(f"{path}:{stat[0]}:{stat[1]}")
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
        if _match_label(stripped):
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
        candidates.extend(_candidates_from_text(root, path, text, authority, follow_pointers=True))
    candidates.sort(key=lambda item: (-int(item["score"]), item["path"], int(item["line"])))
    seen = set()
    unique = []
    for item in candidates:
        normalized = re.sub(r"\s+", " ", str(item["statement"]).lower()).strip()
        if normalized not in seen:
            seen.add(normalized)
            unique.append(item)
    return unique[:64]


def _knowledge_class(candidate: dict[str, Any]) -> str:
    # `**Decision:**` and `**Rule:**` are explicit kinds. A Rule is project-wide (bound to every
    # task); a Decision applies where a task matches it. Other binding-keyword sentences stay rules.
    label = candidate.get("label")
    if label in {"decision", "rule"}:
        return label
    return "rule" if candidate.get("binding") else "claim"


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
        "knowledge_class": _knowledge_class(candidate),
        "statement": str(candidate["statement"]),
        "lifecycle_state": "active",
        "scope_refs": [project_ref],
    }


def _candidates_from_text(root: Path, path: str, text: str, authority: int, *, follow_pointers: bool, via: str | None = None):
    """Extract knowledge and current-work candidates from one document."""
    found = []
    historical = bool(HISTORICAL_RE.search(text))
    total_lines = max(1, len(text.splitlines()))
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        marker = MARKER_RE.search(raw_line)
        if marker and not historical:
            found.append(_candidate(path, line_no, marker.group(1).strip(), authority + LABEL_WEIGHTS["marker"], "marker", via=via))
    for line_no, statement in _markdown_blocks(text):
        matched = _match_label(statement)
        if len(statement) < 12 and not matched:
            continue
        label = matched[0] if matched else None
        if matched:
            statement = matched[1]
        binding = bool(BINDING_RE.search(statement))
        current = bool(CURRENT_RE.search(statement))
        score = authority + LABEL_WEIGHTS.get(label, 0)
        if binding:
            score += 300
        if current:
            score += 120
        score += int(40 * (line_no / total_lines))
        if label is None and not binding and not current:
            continue
        candidate = _candidate(path, line_no, statement, score, label, binding=binding, current=current, via=via)
        if historical:
            # Historical records keep their knowledge signals but never declare current work.
            candidate["completed"] = True
            candidate["historical"] = True
        if label in OBJECTIVE_LABELS and BARE_POINTER_RE.match(statement):
            pointer = POINTER_RE.match(statement)
            candidate["pointer"] = pointer.group(1) if pointer else statement
            if pointer and follow_pointers:
                found.extend(_follow_pointer(root, path, pointer.group(1), authority))
        found.append(candidate)
    return found


def _candidate(path, line, statement, score, label, *, binding=False, current=False, via=None):
    candidate = {
        "path": path,
        "line": line,
        "statement": statement[:1600],
        "score": score,
        "label": label,
        "binding": binding,
        "current": current,
        "completed": bool(COMPLETED_RE.search(statement)),
    }
    if via:
        candidate["via"] = via
    return candidate


def _follow_pointer(root: Path, from_path: str, target: str, authority: int):
    """Follow a "see <file>" pointer one hop; only files inside the project root."""
    root_resolved = root.resolve()
    for candidate_path in (root / target, root / Path(from_path).parent / target):
        try:
            resolved = candidate_path.resolve()
            relative = resolved.relative_to(root_resolved).as_posix()
        except (OSError, ValueError):
            continue
        if not resolved.is_file():
            continue
        try:
            text = resolved.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        return _candidates_from_text(root, relative, text, authority, follow_pointers=False, via=from_path)
    return []


def _declaration_conflicts(candidates, chosen):
    """Other active current-task declarations that disagree with the chosen one.

    Competing declarations are a contradiction to surface, never something to resolve
    silently (e.g. a historical verification record still saying "Current next Task: P4.02").
    """
    chosen_statement = str(chosen["statement"]).strip().lower() if chosen else None
    conflicts = []
    seen = set()
    for candidate in candidates:
        if candidate.get("completed") or candidate.get("pointer"):
            continue
        if candidate.get("label") not in OBJECTIVE_LABELS + ("marker",):
            continue
        if candidate is chosen:
            continue
        statement = str(candidate["statement"]).strip()
        if statement.lower() == chosen_statement:
            continue
        key = (candidate["path"], candidate["line"])
        if key in seen:
            continue
        seen.add(key)
        conflicts.append({"path": candidate["path"], "line": candidate["line"], "label": candidate.get("label"), "statement": statement[:300]})
    return conflicts


def _current_objective(candidates):
    """Pick the declared current work: never a completed item, a pointer, or an arbitrary guess."""
    eligible = [c for c in candidates if not c.get("completed") and not c.get("pointer")]
    markers = [c for c in eligible if c.get("label") == "marker"]
    if markers:
        best = max(markers, key=lambda c: int(c["score"]))
        return str(best["statement"]), best
    for wanted in OBJECTIVE_LABELS:
        labelled = [c for c in eligible if c.get("label") == wanted]
        if labelled:
            best = max(labelled, key=lambda c: int(c["score"]))
            return str(best["statement"]), best
    return UNDECLARED_OBJECTIVE, None


def _recent_commits(root: Path, limit: int = 8):
    raw = _run_git(root, "log", f"-n{limit}", "--format=%H%x1f%cI%x1f%s", check=False)
    result = []
    for line in raw.splitlines():
        try:
            result.append(tuple(line.split("\x1f", 2)))
        except ValueError:
            continue
    return [item for item in result if len(item) == 3]


def _base_refs(graph, identity: str = "", *, root: Path | None = None, revision: str = "", observed_at: str = ""):
    """Resolve the project and repository anchors, projecting managed anchors when absent.

    Returns ``(project_ref, repository_ref, anchor_records)``. ``anchor_records`` are
    managed records that must be added to the projected graph because the unmanaged
    (bootstrap or prebuilt pack) graph lacks a ``core.project`` entity or a
    ``software.source_tree`` artifact. Every edge and capture event anchors on these,
    so they must always resolve; an arbitrary artifact is never used as the repository.
    """
    if not graph:
        raise ValueError("Developer Cosmos graph must contain at least one entity or artifact node")
    project = next((r for r in graph if r.get("record_type") == "node" and r.get("node_type") == "entity" and r.get("entity_type") == "core.project"), None)
    if project is None:
        project = next((r for r in graph if r.get("record_type") == "node" and r.get("node_type") == "entity" and r.get("entity_type") in ("software.package", "documentation.collection", "experiment.workspace")), None)
    if project is None:
        project = next((r for r in graph if r.get("record_type") == "node" and r.get("node_type") == "entity"), None)

    repository = next((r for r in graph if r.get("record_type") == "node" and r.get("node_type") == "artifact" and r.get("artifact_type") == "software.source_tree"), None)

    identity = identity or "default"
    observed_at = observed_at or _now()
    source = {"system": "git", "uri": identity}
    if revision:
        source["revision"] = revision
    anchors: list[dict[str, Any]] = []
    if project is not None:
        proj_id = str(project["id"])
    else:
        proj_id = _stable_ref(identity, "project")
        authority, provenance, temporal = _derived_envelope(source, observed_at)
        anchors.append({
            "id": proj_id,
            "schema": "cosmos.node/1",
            "record_type": "node",
            "node_type": "entity",
            "display_name": root.name if root is not None else identity,
            "authority": authority,
            "provenance": provenance,
            "temporal": temporal,
            "extensions": _managed("project_anchor"),
            "entity_type": "core.project",
            "description": "Project anchor projected by the Developer Cosmos world.",
        })
    if repository is not None:
        repo_id = str(repository["id"])
    else:
        repo_id = _stable_ref(identity, "repository")
        authority, provenance, temporal = _external_envelope(source, observed_at)
        node = {
            "id": repo_id,
            "schema": "cosmos.artifact/1",
            "record_type": "node",
            "node_type": "artifact",
            "display_name": f"{root.name if root is not None else identity} Repository",
            "authority": authority,
            "provenance": provenance,
            "temporal": temporal,
            "extensions": _managed("repository_anchor"),
            "artifact_type": "software.source_tree",
            "locations": [source],
        }
        if revision:
            node["revision"] = revision
        anchors.append(node)
        anchors.append(_edge(identity=identity, key="project-implemented-in-repository", relation="core.implemented_in", source=proj_id, target=repo_id, locator=source, observed_at=observed_at))
    return proj_id, repo_id, anchors


def write_navigator_wrapper(root: Path) -> Path:
    """Write ``.cosmos/cosmos-world.ps1``: the project's navigator.

    The wrapper runs the Cosmos package of the interpreter that wrote it, so it
    works from inside any attached project and never reaches into the Cosmos
    repository (the old wrapper called ``<project>/tools/...``, which exists only
    in the Cosmos repository). It runs from a neutral directory so that a
    ``tools`` package inside the project cannot shadow Cosmos's.
    """
    path = root / NAVIGATOR_RELATIVE
    path.parent.mkdir(parents=True, exist_ok=True)
    python = str(Path(sys.executable).resolve()).replace("'", "''")
    path.write_text(
        (
            "param(\n"
            "  [Parameter(Position=0, ValueFromRemainingArguments=$true)]\n"
            "  [string[]]$CosmosArgs\n"
            ")\n"
            "$ErrorActionPreference = 'Stop'\n"
            "$projectRoot = Split-Path -Parent $PSScriptRoot\n"
            f"$cosmosPython = '{python}'\n"
            "Push-Location $env:TEMP\n"
            "try {\n"
            "  & $cosmosPython -m tools.cosmos_developer_world $projectRoot @CosmosArgs\n"
            "  $exitCode = $LASTEXITCODE\n"
            "} finally {\n"
            "  Pop-Location\n"
            "}\n"
            "exit $exitCode\n"
        ),
        encoding="utf-8",
    )
    return path


def _is_managed(record):
    return bool((record.get("extensions") or {}).get(MANAGED_EXTENSION, {}).get("managed"))


def _managed_kind(record) -> str | None:
    info = (record.get("extensions") or {}).get(MANAGED_EXTENSION) or {}
    return info.get("kind") if info.get("managed") else None


def _artifact_record_ids(identity: str, path: str) -> tuple[str, str, str]:
    """The deterministic ids ``_artifact()`` gives a path's node and its two edges.

    Used to look a prior artifact record up by exact id rather than by scanning
    edge endpoints: an edge can reference an artifact node without being *that
    artifact's own* record (e.g. a knowledge-references edge targets one), so
    endpoint-matching would wrongly pull in unrelated edges.
    """
    node_id = _stable_ref(identity, f"artifact:{path}")
    contains_edge_id = _stable_ref(identity, f"edge:repository-contains:{path}")
    about_edge_id = _stable_ref(identity, f"edge:artifact-about-project:{path}")
    return node_id, contains_edge_id, about_edge_id


def _index_managed_artifacts_by_path(graph: list[dict], identity: str, paths: list[str]) -> dict[str, tuple[dict, list[dict]]]:
    """Index the previous refresh's managed artifact node+edges by source path.

    Used to reuse a file's projected artifact record verbatim (no recomputation,
    no re-hashing, no re-validation) when its (size, mtime) is unchanged since
    that record was generated — see the artifact loop in ``refresh_project_world``.
    Looks each path's node and edges up by their exact deterministic id, so a
    reused entry is guaranteed to be exactly the two records ``_artifact()``
    itself would have produced for that path — never a coincidentally-adjacent
    unrelated edge.
    """
    by_id = {record["id"]: record for record in graph if isinstance(record, dict) and "id" in record}
    result: dict[str, tuple[dict, list[dict]]] = {}
    for path in paths:
        node_id, contains_edge_id, about_edge_id = _artifact_record_ids(identity, path)
        node = by_id.get(node_id)
        contains_edge = by_id.get(contains_edge_id)
        about_edge = by_id.get(about_edge_id)
        if node is None or contains_edge is None or about_edge is None:
            continue
        if _managed_kind(node) != "artifact":
            continue
        result[path] = (node, [contains_edge, about_edge])
    return result


def _load_prior_state(state_path: Path) -> dict | None:
    """Best-effort read of the previous project-state.json; None if absent/corrupt."""
    if not state_path.is_file():
        return None
    try:
        return json.loads(state_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def _load_validate_graph():
    """Import the ontology validator whether this module runs as a package or as a script.

    The navigator (.cosmos/cosmos-world.ps1) executes this file directly with whichever
    Python is first on PATH, where the Cosmos repository root is not importable.
    """
    try:
        from tools.validate_ontology import validate_graph
    except ModuleNotFoundError:
        import sys

        repo_root = str(Path(__file__).resolve().parent.parent)
        if repo_root not in sys.path:
            sys.path.insert(0, repo_root)
        from tools.validate_ontology import validate_graph
    return validate_graph


def _validate_graph_records(records, base_records, *, schema_scope=None):
    """Validate the projected graph; the projection may never introduce new errors.

    Errors already present in the unmanaged base graph (e.g. a hand-maintained
    environment pack) are returned rather than raised: refusing to project over
    them would freeze the World forever, which is the defect this guards against.
    The base graph is a prefix of ``records`` so record indices in messages align.

    ``schema_scope``: forwarded to ``validate_graph`` — indices of ``records``
    that actually need (re-)validation this call (new or changed records). See
    that function's docstring for the soundness argument. Cross-record checks
    (duplicate ids, references, edge shape) always run over the full ``records``
    regardless, so correctness is unaffected by scoping.
    """
    validate_graph = _load_validate_graph()
    errors = validate_graph(list(records), schema_scope=schema_scope)
    if not errors:
        return []
    base_errors = set(validate_graph(list(base_records))) if base_records else set()
    introduced = [error for error in errors if error not in base_errors]
    if introduced:
        raise ValueError("projected Cosmos graph failed validation:\n" + "\n".join(introduced))
    return [error for error in errors if error in base_errors]


def _atomic_write_json(path: Path, value) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _render_current(*, environment_id, revision, fingerprint, objective, task_ref, current_source, candidates, graph, observed_at, conflicts=None):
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
    if conflicts:
        lines.extend(["", "## Conflicting current-task declarations", "",
                      "These documents still declare a different current task. Resolve them (update, or mark as historical) so the World has one answer:", ""])
        for conflict in conflicts[:20]:
            lines.append(f"- {conflict['path']}:{conflict['line']} ({conflict['label']}) — {conflict['statement']}")
    lines.extend(["", "## Current project signals", ""])
    for candidate in candidates[:8]:
        lines.append(f"- {candidate['path']}:{candidate['line']} — {candidate['statement']}")
    lines.extend([
        "", "## Navigate the world", "",
        "Do not reconstruct the whole project by default. Start from the current task and traverse outward only when needed.", "",
        "From Claude Code, use its normal shell/tooling to query Cosmos:", "",
        "powershell.exe -NoProfile -ExecutionPolicy Bypass -File .cosmos/cosmos-world.ps1 current",
        "powershell.exe -NoProfile -ExecutionPolicy Bypass -File .cosmos/cosmos-world.ps1 neighborhood <cosmos-ref> --hops 2",
        "powershell.exe -NoProfile -ExecutionPolicy Bypass -File .cosmos/cosmos-world.ps1 follow <cosmos-ref>",
        "powershell.exe -NoProfile -ExecutionPolicy Bypass -File .cosmos/cosmos-world.ps1 search <terms>", "",
        "The navigator refreshes the projection before answering, so normal repository changes become visible without replacing Claude Code's tools.", "",
    ])
    return "\n".join(lines)


def _fast_path_state(root: Path, state_path: Path, graph_path: Path, fingerprint: str):
    """Return the prior state when nothing needs re-projecting, else None.

    The fingerprint alone is not enough: the managed projection must actually be
    present in graph.json (an older projector, a regenerated pack, or a manual edit
    can leave the fingerprint current while the managed records are missing).
    """
    if not state_path.is_file():
        return None
    try:
        prior = json.loads(state_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    if prior.get("fingerprint") != fingerprint or prior.get("projection_version") != PROJECTION_VERSION:
        return None
    if not (root / CURRENT_RELATIVE).is_file() or not (root / NAVIGATOR_RELATIVE).is_file():
        return None
    try:
        graph = json.loads(graph_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    task_ref = prior.get("current_task_ref")
    if not any(isinstance(r, dict) and r.get("id") == task_ref and _is_managed(r) for r in graph):
        return None
    return prior


def refresh_project_world(project_root: Path | str, *, force: bool = False):
    """Project the repository into the Developer Cosmos World.

    Unmanaged records (the bootstrap graph, a prebuilt environment pack, captured
    commit events) are preserved verbatim. Managed records (artifacts, knowledge,
    the current task, commits, anchors and their edges; all tagged with
    MANAGED_EXTENSION) are dropped and re-projected whenever the fingerprint
    changes, so a refresh replaces rather than duplicates them.
    """
    root = _project_root(project_root)
    manifest_path = root / MANIFEST_NAME
    if not manifest_path.is_file():
        raise FileNotFoundError("project must already be attached to Cosmos before projection")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    graph_path = root / manifest.get("graph", GRAPH_RELATIVE)
    if not graph_path.is_file():
        raise FileNotFoundError("project must already be attached to Cosmos before projection")
    environment_id = str(manifest["environment_id"])
    if str(manifest.get("environment_kind")) != "developer":
        raise ValueError("generic project projection currently requires a Developer Cosmos environment")
    paths = _project_files(root)
    stats = _stat_all(root, paths)
    fingerprint = _fingerprint(root, paths, stats)
    (root / ".cosmos").mkdir(parents=True, exist_ok=True)
    state_path = root / STATE_RELATIVE
    if not force:
        prior = _fast_path_state(root, state_path, graph_path, fingerprint)
        if prior is not None:
            return {**prior, "refreshed": False, "graph": str(graph_path), "current": str(root / CURRENT_RELATIVE)}

    original_graph = json.loads(graph_path.read_text(encoding="utf-8"))
    base_graph = [record for record in original_graph if not _is_managed(record)]
    identity = _remote_or_root(root)
    revision = _head_or_unborn(root)
    observed_at = _now()
    project_ref, repository_ref, anchors = _base_refs(base_graph, identity, root=root, revision=revision, observed_at=observed_at)

    # Incremental artifact reuse: a record that is a byte-identical copy of one
    # already validated on a prior successful refresh can never have newly
    # become schema-invalid, so it is safe to skip re-running jsonschema on it
    # (fresh_ids tracks which records genuinely need (re-)validation this call).
    # This is what keeps a refresh triggered by a single-file commit cheap on a
    # large project instead of O(total tracked files): see PR description /
    # docs/plans/2026-09-17-EXECUTION-PRIORITY-PLAN.md P0.6 for the measurements.
    prior_state = _load_prior_state(state_path)
    prior_file_stats: dict[str, list[int]] = {}
    prior_artifacts_by_path: dict[str, tuple[dict, list[dict]]] = {}
    if prior_state is not None and prior_state.get("projection_version") == PROJECTION_VERSION:
        prior_file_stats = prior_state.get("file_stats") or {}
        prior_artifacts_by_path = _index_managed_artifacts_by_path(original_graph, identity, paths)

    fresh_ids: set[str] = {record["id"] for record in anchors}
    new_file_stats: dict[str, list[int]] = {}
    reused_artifact_count = 0
    rebuilt_artifact_count = 0

    graph = list(base_graph)
    graph.extend(anchors)
    artifact_refs = {}
    for path in paths:
        stat = stats.get(path)
        stat_key = [stat[0], stat[1]] if stat is not None else None
        cached = prior_artifacts_by_path.get(path)
        if stat_key is not None and cached is not None and prior_file_stats.get(path) == stat_key:
            node, edges = cached
            reused_artifact_count += 1
        else:
            node, edges = _artifact(identity=identity, project_ref=project_ref, repository_ref=repository_ref, path=path, revision=revision, observed_at=observed_at)
            content_hash = _content_hash(root / path)
            if content_hash:
                node["content_hash"] = content_hash
            try:
                node["size_bytes"] = (root / path).stat().st_size
            except OSError:
                pass
            fresh_ids.add(node["id"])
            fresh_ids.update(edge["id"] for edge in edges)
            rebuilt_artifact_count += 1
        graph.append(node)
        graph.extend(edges)
        artifact_refs[path] = node["id"]
        if stat_key is not None:
            new_file_stats[path] = stat_key

    candidates = _knowledge_candidates(root, paths)
    knowledge_by_candidate = []
    for candidate in candidates:
        knowledge = _knowledge_node(identity=identity, project_ref=project_ref, candidate=candidate, revision=revision, observed_at=observed_at)
        graph.append(knowledge)
        fresh_ids.add(knowledge["id"])
        knowledge_by_candidate.append((candidate, knowledge))
        locator = _locator(identity, str(candidate["path"]), revision, external_id=f"L{candidate['line']}")
        ref_edge = _edge(identity=identity, key=f"knowledge-references:{knowledge['id']}", relation="core.references", source=knowledge["id"], target=artifact_refs[str(candidate["path"])], locator=locator, observed_at=observed_at)
        about_edge = _edge(identity=identity, key=f"knowledge-about-project:{knowledge['id']}", relation="core.about", source=knowledge["id"], target=project_ref, locator=locator, observed_at=observed_at)
        graph.append(ref_edge)
        graph.append(about_edge)
        fresh_ids.add(ref_edge["id"])
        fresh_ids.add(about_edge["id"])

    from tools import cosmos_next as nxt

    generated = nxt.generated_current_task(root)
    if generated is not None:
        objective = generated["objective"]
        current_source = {"path": "docs/backlog.json", "line": 1, "label": "generated"}
        conflicts = []
    else:
        objective, current_source = _current_objective(candidates)
        conflicts = _declaration_conflicts(candidates, current_source)
    task_ref = _stable_ref(identity, "task:current-project-work")
    task_locator = _locator(identity, str(current_source["path"]) if current_source else "README.md", revision, external_id=(f"L{current_source['line']}" if current_source else None))
    task_authority, task_provenance, task_temporal = _derived_envelope(task_locator, observed_at)
    task_node = {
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
    }
    graph.append(task_node)
    fresh_ids.add(task_node["id"])
    task_edge = _edge(identity=identity, key="project-contains-current-task", relation="core.contains", source=project_ref, target=task_ref, locator=task_locator, observed_at=observed_at)
    graph.append(task_edge)
    fresh_ids.add(task_edge["id"])

    for index, pair in enumerate(knowledge_by_candidate):
        if index >= 12:
            break
        candidate, knowledge = pair
        relation = "core.governed_by" if candidate.get("binding") else "core.requires"
        if not candidate.get("binding") and candidate.get("label") not in {"next", "current task", "current phase", "status"}:
            continue
        rel_edge = _edge(identity=identity, key=f"current-task-{relation}:{knowledge['id']}", relation=relation, source=task_ref, target=knowledge["id"], locator=_locator(identity, str(candidate["path"]), revision, external_id=f"L{candidate['line']}"), observed_at=observed_at)
        graph.append(rel_edge)
        fresh_ids.add(rel_edge["id"])

    for sha, timestamp, subject in _recent_commits(root):
        locator = {"system": "git", "uri": identity, "external_id": sha, "revision": sha, "display": f"{sha[:12]} {subject}"}
        authority, provenance, temporal = _external_envelope(locator, observed_at)
        commit_ref = _stable_ref(identity, f"commit:{sha}")
        commit_node = {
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
        }
        graph.append(commit_node)
        fresh_ids.add(commit_node["id"])
        commit_edge = _edge(identity=identity, key=f"repository-contains-commit:{sha}", relation="core.contains", source=repository_ref, target=commit_ref, locator=locator, observed_at=observed_at)
        graph.append(commit_edge)
        fresh_ids.add(commit_edge["id"])

    schema_scope = [index for index, record in enumerate(graph) if record.get("id") in fresh_ids]
    preexisting_errors = _validate_graph_records(graph, base_graph, schema_scope=schema_scope)
    _atomic_write_json(graph_path, graph)
    current_signals = (
        [c for c in candidates if c.get("label") not in OBJECTIVE_LABELS + ("marker",)]
        if generated is not None
        else candidates
    )
    current_path = root / CURRENT_RELATIVE
    current_path.write_text(_render_current(environment_id=environment_id, revision=revision, fingerprint=fingerprint, objective=objective, task_ref=task_ref, current_source=current_source, candidates=current_signals, graph=graph, observed_at=observed_at, conflicts=conflicts), encoding="utf-8")
    write_navigator_wrapper(root)
    state = {
        "environment_id": environment_id,
        "environment_kind": "developer",
        "revision": revision,
        "fingerprint": fingerprint,
        "refreshed_at": observed_at,
        "current_task_ref": task_ref,
        "current_objective": objective,
        "current_source": current_source,
        "current_conflicts": conflicts,
        "project_file_count": len(paths),
        "knowledge_signal_count": len(candidates),
        "node_count": sum(r.get("record_type") == "node" for r in graph),
        "edge_count": sum(r.get("record_type") == "edge" for r in graph),
        "projection_version": PROJECTION_VERSION,
        "preserved_record_count": len(base_graph),
        "managed_record_count": len(graph) - len(base_graph),
        "repository_ref": repository_ref,
        "project_ref": project_ref,
        # Defects already present in the unmanaged graph; surfaced, never silently fixed.
        "base_graph_validation_errors": preexisting_errors[:50],
        # Per-file (size, mtime_ns) as of this refresh; lets the next refresh reuse an
        # unchanged file's artifact record verbatim instead of re-hashing + re-validating it.
        "file_stats": new_file_stats,
        "artifact_cache": {"reused": reused_artifact_count, "rebuilt": rebuilt_artifact_count},
    }
    _atomic_write_json(state_path, state)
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
    task = next((r for r in graph if r.get("id") == state["current_task_ref"]), None)
    if task is None:
        task = {
            "id": state["current_task_ref"],
            "node_type": "task",
            "display_name": "Current project work",
            "objective": state.get("current_objective", ""),
            "task_state": "active",
        }
    related = follow_node(root, state["current_task_ref"], refresh=False) if any(r.get("id") == state["current_task_ref"] for r in graph) else {"relations": []}
    return {
        "environment_id": state["environment_id"],
        "revision": state["revision"],
        "refreshed": refresh["refreshed"],
        "current_task": _node_summary(task),
        "relations": related.get("relations", []),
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


def ensure_attached(project_root: Path | str) -> Path:
    """Self-heal for the navigator CLI: bootstrap an unattached Git repo into a
    Developer Cosmos World before projecting it.

    A fresh clone of a Cosmos-attached repository has no ``cosmos.environment.json``
    or ``.cosmos/graph.json`` (both are git-ignored, D29). The SessionStart
    background refresh spawns ``cosmos_developer_world.py <root> current``; without
    this step that call died with ``FileNotFoundError`` ("project must already be
    attached") and left every cold session UNBOUND -- agents blind on the very
    repository Cosmos exists to keep them oriented in. Bootstrapping here makes a
    cold clone self-bind on first refresh. Deliberately kept out of
    ``refresh_project_world`` so the library contract (refuse to project an
    unattached project) is unchanged for its other callers and tests.
    """
    root = _project_root(project_root)
    if (root / MANIFEST_NAME).is_file() and (root / GRAPH_RELATIVE).is_file():
        return root
    # Lazy import: cosmos15_operator pulls in heavy dependencies and can itself
    # import this module, so importing it at call time avoids an import cycle.
    from tools.cosmos15_operator import bootstrap_developer_project

    bootstrap_developer_project(root)
    return root


def main():
    # W3.04: Cosmos starts this World refresh detached; contain its whole
    # subtree so its git descendants never flash a console.
    bg.enforce_containment()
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
        ensure_attached(args.project_root)
        result = refresh_project_world(args.project_root, force=args.force)
    elif args.command == "current":
        ensure_attached(args.project_root)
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
