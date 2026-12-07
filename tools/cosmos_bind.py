"""Task-bound project context (M3, quality pass M3.4).

``bind(root, task, terms=...)`` answers: for this task, what in this project's world matters,
and why?

How it works:

1. Refresh the world projection, and make sure the retrieval index exists and is current
   (``tools.cosmos_retrieval``; persisted under ``.cosmos/``, so warm calls are cheap).
2. Anchors. The task words, plus any ``terms`` the calling agent adds (synonyms and likely
   technical words), are normalised with a light stemmer and matched against:
     * knowledge statements (decisions, rules, claims) and file paths, scored by IDF over the
       world's own units, so a rare word counts for more than a common one;
     * file contents, through the retrieval index's BM25 search over the project's files.
   Housekeeping files (.githooks/, .cosmos/, CLAUDE.local.md, .mcp.json,
   cosmos.environment.json) are never candidates.
3. The real 1.5 binder (``tools.reference_context_binder.bind_case``) runs over the project
   graph. The task is a transient Task node whose edges point at the anchors (core.governed_by
   to knowledge, core.changes to files), with require_explicit_anchors: every anchor is
   mandatory, and project-wide rules are bound to every task.
4. Items are returned best first, each with its reason, kind, source and mandatory flag.

Traversal hygiene. Every artifact is ``core.about`` the project entity, and the whole tree is
one repository node; traversing either would make every file reachable from every task. The
copy the binder traverses drops those hub edges, the repository node, and the projection's
current-task nodes. Stored records are never modified.

Only this world's graph is read; items from other worlds cannot appear.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

from tools import reference_context_binder as binder
from tools import cosmos_policy
from tools import cosmos_wrong_direction as wrong_direction
from tools.cosmos_retrieval.text import STOPWORDS

MANIFEST_NAME = "cosmos.environment.json"
GRAPH_RELATIVE = ".cosmos/graph.json"
DEFAULT_LIMIT = 12
MAX_LIMIT = 40
MAX_PROJECT_ITEMS = 8
GIT_TIMEOUT = 30
CONTENT_RESULTS = 30
RELATIVE_CUTOFF = 0.25  # an anchor must score at least this share of the best anchor
CONTENT_WEIGHT = 1.0  # content evidence (0-1) counts as much as the best name match (1)
MAX_REMEMBERED = 25  # remembered items always bound when they match; bounded so a huge memory cannot flood a bundle
FILE_RESERVE = 4  # slots that labelled Decision:/Rule: lines may never take: files need room in the default bundle
AUTO_KNOWLEDGE_CAP = 3  # auto-extracted lines from docs that may be bound in one bundle; they compete with files on score


def _is_remembered(node: dict[str, Any]) -> bool:
    """A decision, rule, fact or lesson the project itself recorded with cosmos_remember."""
    from tools.cosmos_memory import MEMORY_FILE
    projection = (node.get("extensions") or {}).get("cosmos_developer_projection") or {}
    return projection.get("source_path") == MEMORY_FILE


def _tier(node: dict[str, Any]) -> int:
    """Bundle priority: 0 remembered, 1 explicitly labelled Decision:/Rule: line, 2 everything else."""
    if _is_remembered(node):
        return 0
    if node.get("node_type") == "knowledge" and _managed(node).get("signal_label") in ("decision", "rule"):
        return 1
    return 2

# Cosmos's own housekeeping: never offered as context for a task.
HOUSEKEEPING_PREFIXES = (".githooks/", ".cosmos/")
HOUSEKEEPING_FILES = ("CLAUDE.local.md", ".mcp.json", MANIFEST_NAME)

# Words that carry no task meaning, on top of the retrieval stopword list.
GENERIC_WORDS = frozenset({
    "change", "changes", "add", "make", "update", "fix", "work", "task", "code", "project",
    "file", "files", "new", "use", "uses", "start", "begin", "need", "needs", "want", "how",
    "now", "get", "gets", "getting", "let", "lets", "way", "thing", "things", "something",
    "anything", "too", "very", "more", "less", "all", "any", "each",
})
STOP = frozenset(STOPWORDS) | GENERIC_WORDS

_WORD_RE = re.compile(r"[a-z0-9]+")
_CAMEL_RE = re.compile(r"(?<=[a-z])(?=[A-Z])")
_SUFFIXES = ("ations", "ation", "ings", "ing", "ions", "ion", "ers", "er", "ies", "ied",
             "ed", "ly", "es", "s", "y", "e")

# The binder's omission categories, in plain words for the bundle.
OMISSION_REASONS = {
    "not_applicable": "not applicable to this task",
    "below_optional_threshold": "below the relevance threshold",
    "redundant_for_sufficiency": "not needed: the bundle already covers it",
}


def light(word: str) -> str:
    """A light, deterministic stemmer applied to both sides of every match.

    ``installer``, ``install`` and ``installation`` meet at ``install``; ``sessions``,
    ``session`` and ``sessioning`` meet at ``sess``; ``expiry``, ``expire`` and ``expired``
    meet at ``expir``. Stems keep at least four letters, so short words stay whole.
    """
    w = word.lower()
    changed = True
    while changed and len(w) > 4:
        changed = False
        for suffix in _SUFFIXES:
            if w.endswith(suffix) and len(w) - len(suffix) >= 4:
                w = w[: -len(suffix)]
                changed = True
                break
    return w


def tokens(text: str) -> list[str]:
    """Normalised, non-stopword tokens of a text, with camelCase and punctuation split."""
    out: list[str] = []
    for word in _WORD_RE.findall(_CAMEL_RE.sub(" ", str(text)).lower()):
        if len(word) < 2 or word in STOP:
            continue
        out.append(light(word))
    return out


def path_tokens(path: str) -> list[str]:
    return tokens(re.sub(r"[/\\._-]", " ", path))


def is_housekeeping(path: str) -> bool:
    return path.startswith(HOUSEKEEPING_PREFIXES) or path in HOUSEKEEPING_FILES


def _managed(node: dict[str, Any]) -> dict[str, Any]:
    return (node.get("extensions") or {}).get("cosmos_developer_projection") or {}


def _kind(node: dict[str, Any]) -> str:
    if node.get("node_type") == "knowledge":
        return str(node.get("knowledge_class") or "claim")
    if node.get("node_type") == "artifact":
        return "doc" if node.get("artifact_type") == "project.document" else "file"
    return str(node.get("node_type"))


def _source(node: dict[str, Any]) -> str | None:
    managed = _managed(node)
    path = managed.get("source_path")
    if not path:
        return None
    if node.get("node_type") == "knowledge" and managed.get("source_line"):
        return f"{path}:{managed['source_line']}"
    return str(path)


def _statement(node: dict[str, Any]) -> str:
    if node.get("node_type") == "knowledge":
        return str(node.get("statement") or node.get("display_name") or "")
    return str(_managed(node).get("source_path") or node.get("display_name") or "")


def _is_project_rule(node: dict[str, Any]) -> bool:
    return (
        node.get("node_type") == "knowledge"
        and node.get("knowledge_class") == "rule"
        and _managed(node).get("signal_label") == "rule"
        and node.get("lifecycle_state") == "active"
    )


def _git_head(root: Path) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=GIT_TIMEOUT, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip() if completed.returncode == 0 else None


def _load(root: Path) -> tuple[str | None, list[dict[str, Any]]]:
    graph = root / GRAPH_RELATIVE
    records = json.loads(graph.read_text(encoding="utf-8")) if graph.is_file() else []
    # Remembered items (cosmos-memory.jsonl) are merged at read time; the stored graph is never changed.
    from tools.cosmos_memory import memory_records
    records = records + memory_records(root)
    environment = None
    manifest = root / MANIFEST_NAME
    if manifest.is_file():
        environment = json.loads(manifest.read_text(encoding="utf-8")).get("environment_id")
    return environment, records


def _refresh(root: Path) -> float:
    from tools.cosmos_developer_world import refresh_project_world
    started = time.perf_counter()
    refresh_project_world(root)
    return round(time.perf_counter() - started, 3)


REFRESH_LOCK_S = 3600  # a refresh lock older than this is treated as abandoned


def _refresh_lock(root: Path) -> Path:
    from tools.cosmos_retrieval import index_path_for
    return index_path_for(root).with_suffix(".refresh.lock")


def start_background_refresh(root: Path) -> str:
    """Start the incremental index refresh in a detached process, at most one per project. Never blocks the caller.

    Returns "started" or "running". The refresh may re-embed changed chunks (minutes), so it must never run inside a
    bind: the bind answers from the index as it is and says the index is refreshing.
    """
    lock = _refresh_lock(root)
    if lock.is_file() and time.time() - lock.stat().st_mtime < REFRESH_LOCK_S:
        return "running"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(str(time.time()), encoding="utf-8")
    code_root = Path(__file__).resolve().parents[1]
    flags = 0  # tools/cosmos_proc adds CREATE_NO_WINDOW and strips DETACHED_PROCESS on every launch
    subprocess.Popen([sys.executable, "-m", "tools.cosmos_bind", "--refresh-index", str(root)], cwd=str(code_root),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=flags, close_fds=True)
    return "started"


def _copy_index(live: Path, temp: Path) -> bool:
    """A consistent copy of the live index into ``temp`` (SQLite backup API). False when the live index cannot be
    read, in which case the refresh builds from nothing."""
    if not live.is_file():
        return False
    try:
        src = sqlite3.connect(f"{live.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
        dst = sqlite3.connect(str(temp))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return True
    except sqlite3.Error:
        temp.unlink(missing_ok=True)
        return False


def _swap_in(temp: Path, live: Path, *, attempts: int = 120, pause_s: float = 0.5) -> None:
    """Replace the live index with the finished build, atomically (os.replace). Readers keep the old file until the
    swap and see the new one after it; a reader holding the old file open makes Windows refuse the replace for a
    moment, so the swap is retried. A leftover journal of the old file is removed first: it would otherwise be applied
    to the new file."""
    journal = live.with_name(live.name + "-journal")
    for attempt in range(attempts):
        try:
            journal.unlink(missing_ok=True)
            os.replace(temp, live)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(pause_s)


def _refresh_index_main(root: Path) -> int:
    """The detached refresh: build a copy of the index next to the live one, swap it in, release the lock.

    The live index is never written: readers always see a complete index, and the bind never waits on this process.
    """
    from tools.cosmos_retrieval import build_index, index_path_for
    live = index_path_for(root)
    temp = live.with_name(live.name + ".building")
    try:
        temp.unlink(missing_ok=True)
        _copy_index(live, temp)
        build_index(root, index_path=temp)
        _swap_in(temp, live)
        return 0
    finally:
        temp.unlink(missing_ok=True)
        _refresh_lock(root).unlink(missing_ok=True)


def ensure_index(root: Path) -> dict[str, Any]:
    """Look at the retrieval index without blocking the bind.

    A readable index is used as it is, at once. A stale one gets an incremental refresh in a background process, and
    the bind says so ("index refreshing"). A full build embeds every chunk (about 22 minutes on this machine with the
    dense model), so it is an explicit step: ``python -m tools.cosmos retrieval build``. A missing or unreadable index
    is reported, and binding continues on name and statement matching.
    """
    from tools.cosmos_retrieval import index_path_for, status as retrieval_status
    started = time.perf_counter()
    if not index_path_for(root).is_file():
        return {"action": "missing", "seconds": round(time.perf_counter() - started, 3),
                "hint": "run: python -m tools.cosmos retrieval build"}
    try:
        report = retrieval_status(root)
        if report.get("unreadable"):
            return {"action": "unreadable", "seconds": round(time.perf_counter() - started, 3),
                    "reason": report.get("unreadable_reason") or "index unreadable",
                    "hint": "run: python -m tools.cosmos retrieval build"}
        if report.get("stale", (report.get("freshness") or {}).get("stale", False)):
            # On by default: the refresh builds a copy and swaps it in atomically, so binds never wait on it.
            if os.environ.get("COSMOS_BIND_BACKGROUND_REFRESH", "1") != "0":
                state = start_background_refresh(root)
                return {"action": "refreshing", "state": state, "seconds": round(time.perf_counter() - started, 3)}
            return {"action": "stale", "seconds": round(time.perf_counter() - started, 3)}
    except Exception as exc:  # noqa: BLE001 - binding degrades to name/statement matching, visibly
        return {"action": "unavailable", "error": f"{type(exc).__name__}: {exc}",
                "seconds": round(time.perf_counter() - started, 3)}
    return {"action": "current", "seconds": round(time.perf_counter() - started, 3)}


def content_hits(root: Path, query_tokens: list[str]) -> tuple[list[dict[str, Any]], str | None, float]:
    """(file hits, error, seconds) from the retrieval index for the query tokens."""
    from tools.cosmos_retrieval import RetrievalError, search
    if not query_tokens:
        return [], None, 0.0
    started = time.perf_counter()
    try:
        # dense=False: a bind never loads the dense model or embeds the query inside the request (lexical ranking)
        report = search(root, " ".join(query_tokens), limit=CONTENT_RESULTS, max_per_file=1,
                        include_freshness=False, dense=False)
    except RetrievalError as exc:
        return [], str(exc), round(time.perf_counter() - started, 3)
    return list(report.get("results", [])), None, round(time.perf_counter() - started, 3)


def _query(task: str, terms: list[str] | None) -> tuple[list[str], dict[str, str]]:
    """Ordered unique query tokens, and the first original word each came from (for the reasons)."""
    ordered: list[str] = []
    origin: dict[str, str] = {}
    for source in [task] + [t for t in (terms or []) if isinstance(t, str)]:
        for word in _WORD_RE.findall(_CAMEL_RE.sub(" ", str(source)).lower()):
            if len(word) < 2 or word in STOP:
                continue
            stem = light(word)
            if stem not in origin:
                origin[stem] = word
                ordered.append(stem)
    return ordered, origin


def bind(root: Path | str, task: str, *, limit: int = DEFAULT_LIMIT,
         terms: list[str] | None = None) -> dict[str, Any]:
    root = Path(root).resolve()
    limit = max(1, min(int(limit), MAX_LIMIT))
    task = " ".join(str(task).split())
    timings: dict[str, float] = {}
    started = time.perf_counter()

    timings["refresh"] = _refresh(root)
    index = ensure_index(root)
    timings["index"] = index["seconds"]
    environment, records = _load(root)
    head = _git_head(root)
    nodes = {r["id"]: r for r in records if r.get("record_type") == "node"}
    policy = cosmos_policy.read_repo_policy(root)
    directive = cosmos_policy.merge_policy_directive(policy)
    base = {"task": task, "project_root": str(root), "world": environment, "head": head,
            "limit": limit, "terms": list(terms or []), "policy": binder.POLICY, "index": index,
            "merge_policy": policy["merge_policy"], "protected_branches": policy["protected_branches"],
            "merge_policy_directive": directive}

    query, origin = _query(task, terms)
    if not query:
        timings["total"] = round(time.perf_counter() - started, 3)
        return {**base, "status": "no_task_terms", "anchors": [], "items": [],
                "excluded": {"count": 0, "reasons": {}}, "timings": timings,
                "text": "Describe the task in words that name its subject (for example: login, invoice, sessions)."}
    query_set = set(query)

    # 1) Units: knowledge statements and file paths. IDF over these units weights rare words up.
    units: dict[str, set[str]] = {}
    for node in nodes.values():
        if node.get("lifecycle_state", "active") != "active":
            continue
        if node.get("node_type") == "knowledge":
            about = " ".join(str(a) for a in (_managed(node).get("about") or []))
            units[node["id"]] = set(tokens(f"{node.get('statement') or ''} {about}"))
        elif node.get("node_type") == "artifact" and node.get("artifact_type") != "software.source_tree":
            path = str(_managed(node).get("source_path") or "")
            if path and not is_housekeeping(path):
                units[node["id"]] = set(path_tokens(path))
    doc_count = max(1, len(units))
    df: dict[str, int] = {}
    for toks in units.values():
        for tok in toks:
            df[tok] = df.get(tok, 0) + 1

    def idf(tok: str) -> float:
        return math.log((doc_count + 1) / (df.get(tok, 0) + 1)) + 1.0

    # 2) Two sources of evidence, each put on a 0-1 scale before they are combined:
    #    name: a unit's IDF-weighted share of the best name match (path or statement);
    #    contents: the retrieval index's BM25 score for the file's best chunk, relative to the best hit.
    #    Without this, IDF sums (about 10-20) would drown content hits (at most 1).
    name_scores: dict[str, tuple[float, list[str]]] = {}
    for ref, toks in units.items():
        matched = sorted(query_set & toks, key=lambda t: (-idf(t), t))
        if matched:
            name_scores[ref] = (sum(idf(t) for t in matched), matched)
    best_name = max((score for score, _ in name_scores.values()), default=0.0) or 1.0
    hits, content_error, content_seconds = content_hits(root, query)
    timings["content"] = content_seconds
    by_path = {str(_managed(n).get("source_path") or ""): n["id"] for n in nodes.values()
               if n.get("node_type") == "artifact" and _managed(n).get("source_path")}
    best_hit = max((float(h.get("score") or 0.0) for h in hits), default=0.0) or 1.0
    content_scores: dict[str, tuple[float, list[str]]] = {}
    for hit in hits:
        path = str(hit.get("path") or "")
        if is_housekeeping(path) or path not in by_path:
            continue
        snippet_tokens = set(tokens(hit.get("snippet") or ""))
        matched = sorted(query_set & snippet_tokens, key=lambda t: (-idf(t), t))
        if not matched:
            continue
        ref = by_path[path]
        share = float(hit.get("score") or 0.0) / best_hit
        if ref not in content_scores or share > content_scores[ref][0]:
            content_scores[ref] = (share, matched)

    scored: dict[str, dict[str, Any]] = {}
    for ref in set(name_scores) | set(content_scores):
        name_score, name_matched = name_scores.get(ref, (0.0, []))
        content_score, content_matched = content_scores.get(ref, (0.0, []))
        matched = sorted(set(name_matched) | set(content_matched), key=lambda t: (-idf(t), t))
        via = ("name and contents" if name_matched and content_matched
               else "name or statement" if name_matched else "contents")
        scored[ref] = {"score": name_score / best_name + CONTENT_WEIGHT * content_score,
                       "matched": matched, "via": via}

    # 3) Anchors: candidates whose score is near the best one, best first.
    rules = [n for n in nodes.values() if _is_project_rule(n)]
    rule_ids = {n["id"] for n in rules}
    ranked = sorted(((ref, entry) for ref, entry in scored.items() if ref not in rule_ids),
                    key=lambda kv: (-kv[1]["score"], kv[0]))
    best = ranked[0][1]["score"] if ranked else 0.0
    cutoff = RELATIVE_CUTOFF * best
    eligible = [(ref, entry) for ref, entry in ranked if entry["score"] >= cutoff]
    # Priority, in order:
    #   (a) remembered items that match the task (the project's own memory; always bound, capped);
    #   (b) explicitly labelled Decision: / Rule: lines that match (they fill after (a), keeping FILE_RESERVE slots);
    #   (c) everything else auto-extracted from docs competes with the files on score, capped at AUTO_KNOWLEDGE_CAP.
    # Auto-extracted lines used to take the slots ahead of files; that pushed out the code a task needs.
    remembered = [(ref, entry) for ref, entry in ranked if _is_remembered(nodes[ref]) and entry["matched"]]
    remembered = remembered[:MAX_REMEMBERED]
    taken_ids = {ref for ref, _ in remembered}
    labelled = [(ref, entry) for ref, entry in eligible
                if ref not in taken_ids and _tier(nodes[ref]) == 1]
    room = max(1, limit - len(rules) - len(remembered))
    labelled_taken = labelled[:max(0, room - FILE_RESERVE)]
    taken_ids |= {ref for ref, _ in labelled_taken}
    room_left = room - len(labelled_taken)
    rest: list[tuple[str, dict[str, Any]]] = []
    auto_knowledge = 0
    for ref, entry in eligible:
        tier = _tier(nodes[ref])
        if ref in taken_ids or tier in (0, 1):  # remembered overflow and labelled lines are handled above
            continue
        if nodes[ref].get("node_type") == "knowledge":
            if auto_knowledge >= AUTO_KNOWLEDGE_CAP:
                continue
            auto_knowledge += 1
        rest.append((ref, entry))
    anchors = remembered + labelled_taken + rest[:room_left]
    anchor_ids = {ref for ref, _ in anchors}
    over_budget = sum(1 for ref, _ in eligible if ref not in anchor_ids)

    # 4) Transient task node and edges, in the binder's anchor vocabulary.
    task_ref = "cosmos:bind-task:" + hashlib.sha1(
        (task + "|" + "|".join(terms or [])).encode("utf-8")).hexdigest()[:16]
    task_node = {"id": task_ref, "record_type": "node", "node_type": "task", "display_name": task[:120],
                 "authority": {"class": "cosmos"}, "lifecycle_state": "active", "scope_refs": []}
    edges: list[dict[str, Any]] = []
    for index_no, (ref, _entry) in enumerate(anchors):
        node = nodes[ref]
        relation = "core.governed_by" if node.get("node_type") == "knowledge" else "core.changes"
        edges.append({"id": f"synthetic:{task_ref}:{index_no}", "record_type": "edge", "relation_type": relation,
                      "source": task_ref, "target": ref})
    for index_no, rule in enumerate(rules):
        edges.append({"id": f"synthetic:{task_ref}:rule:{index_no}", "record_type": "edge",
                      "relation_type": "core.governed_by", "source": task_ref, "target": rule["id"]})

    # 5) The real binder. Anchors are mandatory; rules are project-wide.
    case = {
        "case_id": "cosmos-bind",
        "task_ref": task_ref,
        # Anchors are mandatory, so the binder's budget must hold them all; remembered items can exceed `limit`.
        "binding": {"max_context_units": max(limit, len(anchors) + len(rules)), "require_explicit_anchors": True, "max_hops": 3,
                    "max_candidates": 256},
    }
    knowledge_anchor_ids = {ref for ref, _ in anchors if nodes[ref].get("node_type") == "knowledge"} | rule_ids
    traversal = [
        {**r, "scope_refs": list(r.get("scope_refs") or []) + [r["id"]]}
        if r.get("record_type") == "node" and r.get("id") in knowledge_anchor_ids else r
        for r in _traversal_records(records)
    ] + [task_node] + edges
    binder_started = time.perf_counter()
    result = binder.bind_case(traversal, case)
    timings["binder"] = round(time.perf_counter() - binder_started, 3)

    # 6) Items, best first; project-wide rules after the matched items.
    matched_by_ref = {ref: entry for ref, entry in anchors}
    paths = (result.get("discovery") or {}).get("paths", {})
    items: list[dict[str, Any]] = []
    for item in (result.get("bundle_preview") or {}).get("items", []):
        ref = item["source_ref"]
        node = nodes.get(ref, {})
        entry = matched_by_ref.get(ref)
        project_wide = _is_project_rule(node)
        reasons: list[str] = []
        if entry:
            words = ", ".join(origin.get(t, t) for t in entry["matched"][:6])
            reasons.append(f"matches the task on: {words} ({entry['via']})")
        if project_wide:
            reasons.append("project-wide rule: bound to every task")
        remembered = _managed(node).get("remembered")
        if remembered:
            reasons.append(f"remembered {remembered}")
        if not reasons:
            reasons.append("bound by the binder")
        items.append({
            "kind": _kind(node),
            "ref": ref,
            "statement": _statement(node),
            "source": _source(node),
            "mandatory": bool(item["mandatory"]),
            "project_wide": project_wide,
            "score": round(entry["score"], 3) if entry else None,
            "role": item["role"],
            "why": "; ".join(reasons),
            "relation_path": [step["relation"] for step in paths.get(ref, [])],
        })
    # A document whose own statements are bound is not also listed as a separate match (it would
    # repeat the same decisions). Counted as covered, not as missing.
    bound_documents = {i["source"].split(":")[0] for i in items
                       if i["kind"] in ("decision", "rule", "claim") and i["source"]}
    covered = [i for i in items if i["kind"] == "doc" and i["source"] in bound_documents]
    covered_refs = {i["ref"] for i in covered}
    items = [i for i in items if i["ref"] not in covered_refs]
    # Display follows the bundle priority: remembered, then labelled Decision/Rule, then the rest by score.
    tier_of = {ref: _tier(nodes[ref]) for ref in (i["ref"] for i in items)}
    items.sort(key=lambda i: (i["project_wide"], tier_of[i["ref"]], -(i["score"] or 0.0), i["source"] or ""))
    for rank, item in enumerate(items, start=1):
        item["rank"] = rank

    # 7) Exclusions as counts and reasons only; excluded statements are never echoed.
    reasons_count: dict[str, int] = {}
    if over_budget > 0:
        reasons_count["over the item limit"] = over_budget
    for omission in (result.get("selection") or {}).get("omissions", []):
        key = OMISSION_REASONS.get(str(omission.get("reason")), str(omission.get("reason")))
        reasons_count[key] = reasons_count.get(key, 0) + 1
    if covered:
        reasons_count["covered by a bound statement from the same document"] = len(covered)
    shown = {i["ref"] for i in items} | covered_refs | {o.get("ref") for o in (result.get("selection") or {}).get("omissions", [])}
    considered = {ref for ref, toks in units.items() if toks}
    not_connected = len(considered - shown - {ref for ref, _ in anchors})
    if not_connected:
        reasons_count["not connected to this task"] = not_connected
    excluded_count = sum(reasons_count.values())

    timings["total"] = round(time.perf_counter() - started, 3)
    status = result.get("status") or "unknown"
    compliance = wrong_direction.task_compliance(task)  # F-020: the verdict on the task itself, at bind time
    text = _bind_text(environment, head, task, items, excluded_count, status,
                      index_line=_index_line(index, root, content_error), policy_line=directive)
    if compliance["verdict"] != "COMPLIANT":
        text = f"WRONG DIRECTION: {compliance['note']}\n\n{text}"
    # F-013: tell any opening agent what to build next and what proves it, straight from the backlog.
    try:
        from tools import cosmos_next as _next_mod
        _ptr = _next_mod.pointer(root)
        if _ptr:
            text = text + "\n\n" + _ptr
    except Exception:  # never let a missing backlog break a bind
        pass
    return {
        **base,
        "compliance": compliance,
        "status": status,
        "anchors": [{"ref": ref, "kind": _kind(nodes[ref]), "source": _source(nodes[ref]),
                     "matched_terms": [origin.get(t, t) for t in entry["matched"]], "via": entry["via"],
                     "score": round(entry["score"], 3)} for ref, entry in anchors],
        "items": items,
        "excluded": {"count": excluded_count, "reasons": dict(sorted(reasons_count.items()))},
        "timings": timings,
        "content_matching": ({"available": False, "reason": content_error} if content_error
                             else {"available": True, "files_with_hits": len(hits)}),
        "text": text,
    }


def _traversal_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The records the binder may traverse for one task.

    Dropped: the project entity's ``core.about`` hub edges, the repository node, and the
    projection's own current-task nodes (with their edges).
    """
    nodes = {r["id"]: r for r in records if r.get("record_type") == "node"}
    project_ids = {r["id"] for r in nodes.values()
                   if r.get("node_type") == "entity" and r.get("entity_type") == "core.project"}
    repository_ids = {r["id"] for r in nodes.values() if r.get("artifact_type") == "software.source_tree"}
    task_ids = {r["id"] for r in nodes.values() if r.get("node_type") == "task"}
    excluded_ids = repository_ids | task_ids
    kept = []
    for record in records:
        if record.get("record_type") == "edge":
            if record.get("relation_type") == "core.about" and record.get("target") in project_ids:
                continue
            if record.get("source") in excluded_ids or record.get("target") in excluded_ids:
                continue
        if record.get("record_type") == "node" and record.get("id") in excluded_ids:
            continue
        kept.append(record)
    return kept


def _index_line(index: dict[str, Any], root: Path, content_error: str | None) -> str | None:
    """One line when content matching is off or the index was just refreshed; None when it is current."""
    from tools.cosmos_retrieval import index_path_for
    rebuild = f"python -m tools.cosmos retrieval build --root {root}"
    action = index.get("action")
    if action == "refreshing":
        return ("The retrieval index is refreshing in the background (it was stale): this bind uses it as it is now; "
                "the next bind will have the refreshed index.")
    if action == "stale":
        return ("The retrieval index is stale: this bind uses it as it is. Refresh it with: "
                "python -m tools.cosmos retrieval build --root " + str(root))
    if action == "refreshed":
        return "The retrieval index was stale and was refreshed for this task."
    if action == "missing":
        return f"Content matching is off: the retrieval index is not built. Fix: {rebuild}"
    if action == "unreadable":
        return (f"Content matching is off: the retrieval index is unreadable ({index.get('reason')}). "
                f"Fix: delete {index_path_for(root)}, then run {rebuild}")
    if action == "unavailable":
        return f"Content matching is off: the retrieval index could not be checked ({index.get('error')}). Fix: {rebuild}"
    if content_error:
        return f"Content matching is off: {content_error}"
    return None


def _bind_text(environment, head, task, items, excluded_count, status, index_line=None, policy_line=None) -> str:
    lines = [f"Cosmos world {environment or 'unbound'}" + (f" at HEAD {head[:12]}" if head else "") + ".",
             f"Task: {task}"]
    if policy_line:
        lines.append(policy_line)
    if index_line and index_line.startswith("Content matching is off"):
        # A degraded bind says so first, so no reader can take the lines below for the full answer.
        lines.insert(1, "DEGRADED BIND: " + index_line)
    elif index_line:
        lines.append(index_line)
    if status != "success":
        lines.append(f"The binder reported status '{status}'; the bundle below is partial.")
    if not items:
        lines.append("No project knowledge or files match this task. Name the subject more precisely, "
                     "pass terms, or read the project directly.")
    for item in items:
        where = f" ({item['source']})" if item["source"] else ""
        lines.append(f"- [{item['kind']}] {item['statement']}{where}: {item['why']}")
    if excluded_count:
        lines.append(f"Not included: {excluded_count} other world item(s) are not relevant to this task.")
    return "\n".join(lines)


def project_summary(root: Path | str) -> dict[str, Any]:
    """World id, HEAD and freshness for a project. No governance fields."""
    root = Path(root).resolve()
    environment, records = _load(root)
    manifest_bound = (root / MANIFEST_NAME).is_file()
    state_path = root / ".cosmos" / "project-state.json"
    state_revision = None
    if state_path.is_file():
        try:
            state_revision = json.loads(state_path.read_text(encoding="utf-8")).get("revision")
        except (OSError, json.JSONDecodeError):
            state_revision = None
    head = _git_head(root)
    from tools.cosmos_session_start import current_task_facts
    task = current_task_facts(root)
    policy = cosmos_policy.read_repo_policy(root)
    return {
        "bound": manifest_bound,
        "project_root": str(root),
        "world": environment,
        "head": head,
        "world_stale": bool(head) and state_revision != head,
        "current_task": task.get("objective") if task.get("declared") else None,
        "current_task_source": task.get("source"),
        "merge_policy": policy["merge_policy"],
        "protected_branches": policy["protected_branches"],
        "merge_policy_directive": cosmos_policy.merge_policy_directive(policy),
        "knowledge_nodes": sum(1 for r in records if r.get("node_type") == "knowledge"),
    }


def project_text(root: Path | str) -> str:
    """Project-first context for the MCP handshake and cosmos_bind_context by default.

    Governance (obligations, unattested decisions, enforcement, forge protection) is not in
    this text. It is available through an explicit ``detail="governance"`` request.
    """
    root = Path(root).resolve()
    environment, records = _load(root)
    head = _git_head(root)
    from tools.cosmos_session_start import current_task_facts

    task = current_task_facts(root)
    nodes = [r for r in records if r.get("record_type") == "node"]
    rules = [n for n in nodes if _is_project_rule(n)][:MAX_PROJECT_ITEMS]
    decisions = [n for n in nodes if n.get("node_type") == "knowledge" and n.get("knowledge_class") == "decision"
                 and n.get("lifecycle_state") == "active"][:MAX_PROJECT_ITEMS]
    lines = [f"Cosmos world {environment or 'unbound'}" + (f" at HEAD {head[:12]}" if head else "") + "."]
    if task.get("declared"):
        lines.append(f"Current task: {task['objective']}" + (f" (from {task['source']})" if task.get("source") else ""))
    else:
        lines.append("Current task: not declared.")
    lines.append(cosmos_policy.merge_policy_directive(cosmos_policy.read_repo_policy(root)))
    if rules:
        lines.append("Rules that always apply:")
        lines += [f"- {_statement(n)} ({_source(n)})" for n in rules]
    if decisions:
        lines.append("Decisions:")
        lines += [f"- {_statement(n)} ({_source(n)})" for n in decisions]
    recent = _recent_files(root)
    if recent:
        lines.append("Recently changed files: " + ", ".join(recent))
    lines.append("Before starting work on a task, call cosmos_bind with a description of the task and any likely terms.")
    try:
        from tools import cosmos_next as _next_mod
        _eb = _next_mod.entry_brief(root)
        if _eb:
            lines.append("\n" + _eb)
    except Exception:  # never let a missing backlog break a bind
        pass
    return "\n".join(lines)


def _recent_files(root: Path, limit: int = 10) -> list[str]:
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "log", "-n", "8", "--name-only", "--pretty=format:"],
            capture_output=True, text=True, timeout=GIT_TIMEOUT, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if completed.returncode != 0:
        return []
    seen: list[str] = []
    for line in completed.stdout.splitlines():
        path = line.strip()
        if path and path not in seen and not is_housekeeping(path):
            seen.append(path)
        if len(seen) >= limit:
            break
    return seen


if __name__ == "__main__":  # the detached index refresh: python -m tools.cosmos_bind --refresh-index <root>
    if len(sys.argv) == 3 and sys.argv[1] == "--refresh-index":
        sys.exit(_refresh_index_main(Path(sys.argv[2])))
    sys.exit(2)
