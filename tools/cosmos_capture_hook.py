"""Cosmos 1.5 capture-bridge hook (AC-015 phase 1).

Implements the contract in docs/CAPTURE-BRIDGE.md:
  - Reads git working-tree state after a commit
  - Writes one schema-compliant event node + one event.touches edge into
    <repo>/.cosmos/graph.json
  - Idempotent: re-running for the same commit does not duplicate
  - Refuses to write if the candidate graph would be malformed
  - Atomic write via .tmp + os.replace
  - Exit codes 0..5 (see EX_OK..EX_WRITE below)

Read scope:  git working tree, .cosmos/graph.json
Write scope: .cosmos/graph.json ONLY

This module is a sibling of cosmos15_operator.py and the rest of tools/.
It does not import from or modify the frozen Cosmos 1.5 core.

v2 placeholders: a --watch flag and a single-writer daemon path are
designed for but not implemented (AC-018, AC-019).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

# Sibling imports — both already used and tested in the live-read probes.
# Add Cosmos root to sys.path so absolute imports work whether this script
# is invoked as `python tools/cosmos_capture_hook.py` or as a module.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_COSMOS_ROOT = os.path.dirname(_THIS_DIR)
if _COSMOS_ROOT not in sys.path:
    sys.path.insert(0, _COSMOS_ROOT)

from tools.validate_ontology import validate_graph  # noqa: E402
from tools.reference_repository_projection import stable_cosmos_ref  # noqa: E402


# --- Exit codes (CAPTURE-BRIDGE.md §10) -----------------------------------
EX_OK = 0          # success (or idempotence hit, silent)
EX_BUG = 1         # internal bug / unexpected exception
EX_NO_GIT = 2      # not a git repo (cannot find git dir)
EX_NO_GRAPH = 3    # no .cosmos/graph.json or no env
EX_MALFORMED = 4   # refusal-on-malformed rule triggered
EX_WRITE = 5       # atomic write failed


def _utcnow_iso() -> str:
    """ISO-8601 UTC timestamp with 'Z' suffix."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _git(args: list[str], cwd: str) -> str:
    """Run a git subcommand and return stripped stdout. Raise on non-zero."""
    proc = subprocess.run(
        ["git", "-C", cwd, *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _git_optional(args: list[str], cwd: str) -> str:
    """Run a git subcommand that may legitimately fail (e.g. no remote)."""
    proc = subprocess.run(
        ["git", "-C", cwd, *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip()


def _is_git_repo(cwd: str) -> bool:
    return _git_optional(["rev-parse", "--is-inside-work-tree"], cwd) == "true"


def _find_repo_artifact(records: list[dict]) -> dict:
    """Locate the source-tree artifact node for this project.

    The operator bootstrap emits exactly one such node with
    node_type=artifact and artifact_type=software.source_tree.
    """
    for r in records:
        if (
            r.get("record_type") == "node"
            and r.get("node_type") == "artifact"
            and r.get("artifact_type") == "software.source_tree"
        ):
            return r
    raise LookupError("no source-tree artifact node in graph.json")


def _find_operator_actor(records: list[dict]) -> str | None:
    """Best-effort lookup of the operator actor for provenance.source."""
    for r in records:
        if r.get("record_type") == "node" and r.get("node_type") == "actor":
            return r.get("id")
    return None


def _read_graph(graph_path: str) -> list[dict]:
    with open(graph_path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _atomic_write_graph(graph_path: str, records: list[dict]) -> None:
    """Write the record list atomically. Never leave a .tmp behind on success."""
    tmp = graph_path + ".tmp"
    # On Windows, os.replace is atomic on the same volume and overwrites
    # the destination if it exists.
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(records, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, graph_path)


def _build_event_node(
    *,
    event_id: str,
    commit_sha: str,
    commit_subject: str,
    author_email: str,
    author_date_iso: str,
    parents: list[str],
    files_changed: list[str],
    first_commit: bool,
    remote_uri: str,
    repo_artifact_id: str,
) -> dict:
    """Construct a schema-compliant event node."""
    payload: dict[str, Any] = {
        "commit_sha": commit_sha,
        "commit_subject": commit_subject,
        "parents": parents,
        "author_email": author_email,
        "files_changed": files_changed,
        "files_changed_count": len(files_changed),
        "first_commit": first_commit,
        "source": "git.post_commit",
    }
    node: dict[str, Any] = {
        "id": event_id,
        "schema": "cosmos.event/1",
        "record_type": "node",
        "node_type": "event",
        "event_type": "git.commit",
        "summary": f"git commit {commit_sha[:12]}: {commit_subject[:120]}",
        "occurred_at": author_date_iso,
        "subject_refs": [repo_artifact_id],
        "authority": {
            "class": "external",
            "source": {
                "system": "git",
                "uri": remote_uri or "git://local",
                "external_id": commit_sha,
                "display": commit_subject[:120],
            },
        },
        "temporal": {
            "created_at": _utcnow_iso(),
            "observed_at": _utcnow_iso(),
        },
        "provenance": [
            {
                "relation": "observed_from",
                "source": {
                    "system": "git",
                    "uri": remote_uri or "git://local",
                },
                "observed_at": _utcnow_iso(),
                "note": f"post-commit hook captured {commit_sha}",
            }
        ],
        "payload": payload,
    }
    return node


def _build_touches_edge(
    *,
    edge_id: str,
    event_id: str,
    repo_artifact_id: str,
    operator_actor_id: str | None,
    files_changed: list[str],
) -> dict:
    """Construct the event.touches edge (event -> repo artifact)."""
    edge: dict[str, Any] = {
        "id": edge_id,
        "schema": "cosmos.edge/1",
        "record_type": "edge",
        "relation_type": "event.touches",
        "source": event_id,
        "target": repo_artifact_id,
        "authority": {"class": "cosmos"},
        "temporal": {"created_at": _utcnow_iso()},
        "provenance": [
            {
                "relation": "created_by",
                "source": operator_actor_id or {
                    "system": "cosmos",
                    "uri": "tools/cosmos_capture_hook.py",
                },
                "observed_at": _utcnow_iso(),
                "note": "capture bridge wired files_changed list into edge payload",
            }
        ],
        "qualifiers": {
            "files_changed": files_changed,
            "files_changed_count": len(files_changed),
        },
    }
    return edge


def capture_one_commit(repo_root: str) -> int:
    """Capture the most recent commit in `repo_root` into its .cosmos graph.

    Returns the exit code (0..5) for the caller (the git hook wrapper).
    """
    try:
        if not _is_git_repo(repo_root):
            print(f"[cosmos-capture] not a git repo: {repo_root}", file=sys.stderr)
            return EX_NO_GIT

        graph_path = os.path.join(repo_root, ".cosmos", "graph.json")
        if not os.path.isfile(graph_path):
            print(f"[cosmos-capture] no .cosmos/graph.json in {repo_root}", file=sys.stderr)
            return EX_NO_GRAPH

        # 1. read existing graph + locate the repo artifact (subject_refs[0])
        try:
            records = _read_graph(graph_path)
        except json.JSONDecodeError as exc:
            print(f"[cosmos-capture] graph.json malformed JSON: {exc}", file=sys.stderr)
            return EX_MALFORMED
        try:
            repo_artifact = _find_repo_artifact(records)
        except LookupError as exc:
            print(f"[cosmos-capture] {exc}", file=sys.stderr)
            return EX_MALFORMED
        repo_artifact_id = repo_artifact["id"]
        operator_actor_id = _find_operator_actor(records)

        # 2. read git state
        pretty = "%H|%ae|%aI|%s"
        try:
            line = _git(["log", "-1", f"--pretty=format:{pretty}"], repo_root)
        except subprocess.CalledProcessError as exc:
            print(f"[cosmos-capture] git log failed: {exc}", file=sys.stderr)
            return EX_BUG
        if not line or "|" not in line:
            print("[cosmos-capture] empty git log", file=sys.stderr)
            return EX_BUG
        commit_sha, author_email, author_date_iso, commit_subject = line.split("|", 3)

        try:
            commit_count = int(_git(["rev-list", "--count", "HEAD"], repo_root))
        except (subprocess.CalledProcessError, ValueError):
            commit_count = 1
        first_commit = commit_count == 1

        files_raw = _git_optional(
            ["diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"], repo_root
        )
        files_changed = [f for f in files_raw.splitlines() if f.strip()]

        # parents — empty list for root commit
        parents_raw = _git_optional(["log", "-1", "--pretty=%P"], repo_root)
        parents = [p for p in parents_raw.split() if p]

        remote_uri = _git_optional(
            ["config", "--get", "remote.origin.url"], repo_root
        )

        # 3. mint IDs (UUIDv7 from stable_cosmos_ref)
        event_id = stable_cosmos_ref(f"event.commit.{commit_sha}")
        edge_id = stable_cosmos_ref(f"edge.event_touches.{commit_sha}")

        # 4. idempotence check — never duplicate an event for the same SHA
        if any(r.get("id") == event_id for r in records):
            # silent no-op, exit 0 (CAPTURE-BRIDGE.md §6)
            return EX_OK

        # 5. build candidate records
        event_node = _build_event_node(
            event_id=event_id,
            commit_sha=commit_sha,
            commit_subject=commit_subject,
            author_email=author_email,
            author_date_iso=author_date_iso,
            parents=parents,
            files_changed=files_changed,
            first_commit=first_commit,
            remote_uri=remote_uri,
            repo_artifact_id=repo_artifact_id,
        )
        touches_edge = _build_touches_edge(
            edge_id=edge_id,
            event_id=event_id,
            repo_artifact_id=repo_artifact_id,
            operator_actor_id=operator_actor_id,
            files_changed=files_changed,
        )

        candidate = records + [event_node, touches_edge]

        # 6. refusal-on-malformed — validate before write
        # validate_graph(path) does path.read_text() on a pathlib.Path, then
        # iterates the record list. We write the candidate to a sibling .candidate
        # file and pass that Path, so the operator's validator runs the same
        # duplicate-id / unresolved-ref / edge-shape checks the operator runs.
        cand_path = Path(graph_path + ".candidate")
        try:
            with open(cand_path, "w", encoding="utf-8") as fh:
                json.dump(candidate, fh, indent=2, ensure_ascii=False)
                fh.write("\n")
            errors = validate_graph(cand_path)
        except Exception as exc:  # noqa: BLE001
            print(f"[cosmos-capture] validator exception: {exc}", file=sys.stderr)
            return EX_BUG
        finally:
            if cand_path.exists():
                os.remove(cand_path)
        if errors:
            print(
                "[cosmos-capture] refusal-on-malformed: candidate graph invalid:",
                file=sys.stderr,
            )
            for line in errors:
                print(f"  - {line}", file=sys.stderr)
            return EX_MALFORMED

        # 7. atomic write
        try:
            _atomic_write_graph(graph_path, candidate)
        except OSError as exc:
            print(f"[cosmos-capture] atomic write failed: {exc}", file=sys.stderr)
            return EX_WRITE

        print(
            f"[cosmos-capture] captured {commit_sha[:12]} "
            f"({len(files_changed)} file(s)) -> {event_id}",
            file=sys.stderr,
        )
        return EX_OK

    except Exception as exc:  # noqa: BLE001
        print(f"[cosmos-capture] unexpected error: {exc}", file=sys.stderr)
        return EX_BUG


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cosmos_capture_hook",
        description="Capture a git commit into a Developer Cosmos graph.",
    )
    parser.add_argument(
        "--repo",
        default=os.getcwd(),
        help="Path to the git repository root (default: cwd)",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="[v2 placeholder] continuous FS-watcher mode (AC-018). Not implemented yet.",
    )
    args = parser.parse_args(argv)
    if args.watch:
        print(
            "[cosmos-capture] --watch not yet implemented (AC-018 placeholder).",
            file=sys.stderr,
        )
        return EX_BUG
    return capture_one_commit(args.repo)


if __name__ == "__main__":
    sys.exit(main())
