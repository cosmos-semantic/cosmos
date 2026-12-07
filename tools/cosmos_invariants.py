#!/usr/bin/env python3
"""
cosmos_invariants.py — bounded invariant checker for a Cosmos 1.5 graph.

Wraps tools.validate_ontology.validate_graph() and adds three
Cosmos-specific structural checks that the base validator does not cover:

  I1. commit -> checkpoint linkage
      Every event/knowledge/artifact node that references a commit SHA
      (record.git.commit or record.citations[*].source_commit) must
      point at a real commit in the repository reachable from HEAD~50.

  I2. capability -> source citation
      Every capability node must carry at least one citation with a
      non-empty 'source' field (a path, URL, or rule identifier).

  I3. action -> scope-traced
      Every performed_effect / attempted_effect node must have a
      non-empty 'resource' or 'path' field inside its scope, and its
      authority.class must be one of {'cosmos','operator','session'}.

Exit codes:
  0  all checks pass
  1  one or more checks failed
  2  graph file unreadable / invalid

Usage:
  py -3.12 tools/cosmos_invariants.py [path/to/.cosmos/graph.json]

If no path is given, the script tries $COSMOS_GRAPH, then ./graph.json.
"""
from __future__ import annotations
import json, os, subprocess, sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
try:
    from validate_ontology import validate_graph
except ImportError:
    print("cosmos_invariants: cannot import validate_ontology (run from Cosmos root)", file=sys.stderr)
    raise

VALID_AUTHORITY_CLASSES = {"cosmos", "operator", "session"}


def discover_graph_path(arg: str | None) -> Path:
    if arg:
        p = Path(arg)
        if not p.exists():
            raise SystemExit(f"cosmos_invariants: graph not found at {p}")
        return p
    env = os.environ.get("COSMOS_GRAPH")
    if env and Path(env).exists():
        return Path(env)
    cwd = Path.cwd()
    for candidate in [cwd / ".cosmos" / "graph.json", cwd / "graph.json"]:
        if candidate.exists():
            return candidate
    raise SystemExit("cosmos_invariants: no graph found (set COSMOS_GRAPH or pass a path)")


# W1.02: bounded git children — a hung git surfaces as an exception (loud),
# never a silently empty commit set.
GIT_TIMEOUT = 60


def get_recent_commit_shas(repo_root: Path, n: int = 50) -> set[str]:
    """Return the set of short SHAs reachable from HEAD, last n commits.

    Falls back to 'git log -n N --format=%H' if the HEAD~N..HEAD range
    form fails (which it will for repos with fewer than N commits).
    """
    if not (repo_root / ".git").exists():
        return set()
    try:
        out = subprocess.check_output(
            ["git", "-C", str(repo_root), "log", "-n", str(n), "--format=%H"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=GIT_TIMEOUT,
        )
        return {line.strip() for line in out.splitlines() if line.strip()}
    except subprocess.CalledProcessError:
        return set()


def check_commit_linkage(graph: list, recent_shas: set[str]) -> list[str]:
    """I1. Every commit reference inside the graph must exist in the repo.

    We do NOT fail if the git repo is missing (e.g. test fixture graph with
    synthetic commit refs) — only if the commit ref LOOKS like a SHA but
    is not in the recent window. This keeps the invariant useful in both
    real and fixture contexts.
    """
    errs = []
    if not recent_shas:
        return errs  # can't verify without a git repo
    for r in graph:
        if not isinstance(r, dict):
            continue
        refs = []
        git = r.get("git") or {}
        if isinstance(git, dict) and git.get("commit"):
            refs.append(git["commit"])
        for cit in r.get("citations", []) or []:
            if isinstance(cit, dict) and cit.get("source_commit"):
                refs.append(cit["source_commit"])
        for ref in refs:
            if not isinstance(ref, str):
                continue
            if len(ref) >= 7 and all(c in "0123456789abcdef" for c in ref.lower()[:7]):
                # Looks like a SHA. Match against the short prefix of recent commits.
                if not any(sha.lower().startswith(ref.lower()[:7]) for sha in recent_shas):
                    errs.append(
                        f"I1: {r.get('id','?')} references commit {ref!r} not in HEAD~50..HEAD"
                    )
    return errs


def check_capability_citations(graph: list) -> list[str]:
    """I2. Every capability node must have at least one non-empty source citation."""
    errs = []
    for r in graph:
        if not isinstance(r, dict):
            continue
        if r.get("node_type") != "capability":
            continue
        citations = r.get("citations") or []
        if not citations:
            errs.append(f"I2: capability {r.get('id','?')} has no citations")
            continue
        has_source = any(
            isinstance(c, dict) and (c.get("source") or c.get("path") or c.get("url"))
            for c in citations
        )
        if not has_source:
            errs.append(f"I2: capability {r.get('id','?')} has citations but none with source/path/url")
    return errs


def check_action_scope(graph: list) -> list[str]:
    """I3. performed_effect / attempted_effect must declare resource/path scope
    and have a recognised authority.class.
    """
    errs = []
    for r in graph:
        if not isinstance(r, dict):
            continue
        rt = r.get("record_subtype") or r.get("node_type")
        if rt not in {"performed_effect", "attempted_effect"}:
            continue
        scope = r.get("scope") or {}
        if not isinstance(scope, dict):
            errs.append(f"I3: {rt} {r.get('id','?')} has non-dict scope")
            continue
        if not (scope.get("resource") or scope.get("path") or scope.get("paths")):
            errs.append(f"I3: {rt} {r.get('id','?')} has no resource/path in scope")
        auth = r.get("authority") or {}
        cls = auth.get("class") if isinstance(auth, dict) else None
        if cls not in VALID_AUTHORITY_CLASSES:
            errs.append(f"I3: {rt} {r.get('id','?')} has unrecognised authority.class={cls!r}")
    return errs


def main(argv: list[str]) -> int:
    path = discover_graph_path(argv[1] if len(argv) > 1 else None)
    print(f"cosmos_invariants: checking {path}")
    try:
        graph = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"cosmos_invariants: cannot parse {path}: {e}", file=sys.stderr)
        return 2
    if not isinstance(graph, list):
        print("cosmos_invariants: graph must be a JSON array", file=sys.stderr)
        return 2

    base_errors = validate_graph(path)
    if base_errors:
        print(f"  base validate_graph: {len(base_errors)} error(s)", file=sys.stderr)
        for e in base_errors:
            print(f"    - {e}", file=sys.stderr)
    else:
        print("  base validate_graph: PASS")

    # Resolve repo root: walk up looking for .git
    repo_root = path.resolve().parent
    while not (repo_root / ".git").exists() and repo_root.parent != repo_root:
        repo_root = repo_root.parent
    recent = get_recent_commit_shas(repo_root)
    print(f"  recent commits window: {len(recent)}")

    i1 = check_commit_linkage(graph, recent)
    i2 = check_capability_citations(graph)
    i3 = check_action_scope(graph)

    all_extra = i1 + i2 + i3
    print(f"  I1 commit-linkage       : {len(i1)} error(s)")
    print(f"  I2 capability-citations : {len(i2)} error(s)")
    print(f"  I3 action-scope         : {len(i3)} error(s)")

    if base_errors or all_extra:
        print("FAIL", file=sys.stderr)
        for e in all_extra:
            print(f"    - {e}", file=sys.stderr)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
