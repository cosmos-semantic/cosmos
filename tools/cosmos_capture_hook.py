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
Write scope: .cosmos/graph.json, .cosmos/hook-status.json (via --hook /
             --record-status), and the Developer World projection
             (tools.cosmos_developer_world.refresh_project_world), which is the
             canonical owner of the software.source_tree anchor and of
             .cosmos/CURRENT.md, and preserves every unmanaged record.
             refresh_project_world runs unconditionally when the anchor is
             absent (bootstrap, force=True) and, after every successful
             capture in a Developer Cosmos environment, once more
             (non-forced — a no-op unless tracked file content actually
             changed) so CURRENT.md never goes stale between commits (P0.6:
             docs/plans/2026-09-17-EXECUTION-PRIORITY-PLAN.md). This second
             call is what keeps CURRENT.md's "world size" counts and current-
             task derivation in sync with the commit just captured; if it
             raises, capture_commit still reports the *capture* honestly
             (the event was written) but downgrades the hook's exit code so
             the miss is never silently reported as "ok".

Hook status (W1a.04): every cosmos-managed git hook records its real outcome
in .cosmos/hook-status.json. Each hook keeps its own entry under "hooks"; the
top-level "status" is the worst outcome across hooks, so a broken capture is
never masked by a later successful checkout hook. "ok" is written only on
success.

This module is a sibling of cosmos15_operator.py and the rest of tools/.
It does not import from or modify the frozen Cosmos 1.5 core. Module-level
imports are stdlib-only so status can be recorded even when optional
dependencies (e.g. jsonschema) are missing.

v2 placeholders: a --watch flag and a single-writer daemon path are
designed for but not implemented (AC-018, AC-019).
"""

from __future__ import annotations

import argparse
import json
import os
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

# The import path is enabled BEFORE the import it enables: the git hooks start this file by its path, and then the
# tools folder, not the repository root, is on sys.path.
from tools import cosmos_proc as subprocess  # noqa: E402


# --- Exit codes (CAPTURE-BRIDGE.md §10) -----------------------------------
EX_OK = 0          # success (or idempotence hit, silent)
EX_BUG = 1         # internal bug / unexpected exception
EX_NO_GIT = 2      # not a git repo (cannot find git dir)
EX_NO_GRAPH = 3    # no .cosmos/graph.json or no env
EX_MALFORMED = 4   # refusal-on-malformed rule triggered
EX_WRITE = 5       # atomic write failed

EXIT_NAMES = {
    EX_OK: "EX_OK",
    EX_BUG: "EX_BUG",
    EX_NO_GIT: "EX_NO_GIT",
    EX_NO_GRAPH: "EX_NO_GRAPH",
    EX_MALFORMED: "EX_MALFORMED",
    EX_WRITE: "EX_WRITE",
}
# The World's state is unusable for capture (fix the World) vs. the run failed.
_BROKEN_CODES = {EX_NO_GIT, EX_NO_GRAPH, EX_MALFORMED}

HOOK_STATUS_RELATIVE = os.path.join(".cosmos", "hook-status.json")
HOOK_STATUSES = ("ok", "failed", "broken")
_STATUS_SEVERITY = {"ok": 0, "failed": 1, "broken": 2}


def stable_cosmos_ref(semantic_key: str) -> str:
    from tools.reference_repository_projection import stable_cosmos_ref as _stable

    return _stable(semantic_key)


def validate_graph(records, *, schema_scope=None):
    from tools.validate_ontology import validate_graph as _validate

    return _validate(records, schema_scope=schema_scope)


def record_hook_status(repo_root: str, hook: str, status: str, reason: str | None = None) -> dict:
    """Record one hook's real outcome in <repo>/.cosmos/hook-status.json.

    Per-hook entries live under "hooks"; the top-level status is the worst
    recorded outcome so no hook can mask another's failure. Written atomically.
    """
    if status not in HOOK_STATUSES:
        raise ValueError(f"unknown hook status: {status!r}")
    path = os.path.join(repo_root, HOOK_STATUS_RELATIVE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    hooks: dict[str, Any] = {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            prior = json.load(fh)
        if isinstance(prior, dict) and isinstance(prior.get("hooks"), dict):
            hooks = {
                name: entry for name, entry in prior["hooks"].items()
                if isinstance(entry, dict) and entry.get("status") in HOOK_STATUSES
            }
    except (OSError, ValueError):
        hooks = {}
    now = _utcnow_iso()
    entry: dict[str, Any] = {"status": status, "at": now}
    if reason:
        entry["reason"] = reason
    run_id = os.environ.get("COSMOS_HOOK_RUN_ID")
    if run_id:
        # Lets the shell hook verify this run really recorded its outcome.
        entry["run_id"] = run_id
    hooks[hook] = entry
    worst_name, worst = max(hooks.items(), key=lambda item: (_STATUS_SEVERITY[item[1]["status"]], item[1]["at"]))
    payload: dict[str, Any] = {
        "hook": hook,
        "status": worst["status"],
        "at": now,
        "hooks": hooks,
    }
    if worst["status"] != "ok":
        payload["reason"] = f"{worst_name}: {worst.get('reason') or worst['status']}"
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)
    return payload


def _utcnow_iso() -> str:
    """ISO-8601 UTC timestamp with 'Z' suffix."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# W1.02: bounded git children on the post-commit capture path.
GIT_TIMEOUT = 60


def _git(args: list[str], cwd: str) -> str:
    """Run a git subcommand and return stripped stdout. Raise on non-zero."""
    proc = subprocess.run(
        ["git", "-C", cwd, *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=GIT_TIMEOUT,
    )
    return proc.stdout.strip()


def _git_optional(args: list[str], cwd: str) -> str:
    """Run a git subcommand that may legitimately fail (e.g. no remote)."""
    proc = subprocess.run(
        ["git", "-C", cwd, *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=GIT_TIMEOUT,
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


def _ensure_repo_artifact(repo_root: str, graph_path: str, records: list[dict]) -> tuple[dict, list[dict], bool]:
    """Return (source_tree_node, records, projected).

    The Developer World projection (tools.cosmos_developer_world) owns the
    software.source_tree anchor: it projects one whenever the unmanaged graph
    (e.g. a prebuilt environment pack) lacks it. If the anchor is missing here,
    run that projection once instead of refusing every commit forever.
    """
    try:
        return _find_repo_artifact(records), records, False
    except LookupError:
        pass
    if not os.path.isfile(os.path.join(repo_root, "cosmos.environment.json")):
        raise LookupError(
            "no source-tree artifact node in graph.json and no cosmos.environment.json to project one"
        )
    try:
        from tools.cosmos_developer_world import refresh_project_world

        refresh_project_world(repo_root, force=True)
    except Exception as exc:  # noqa: BLE001
        raise LookupError(
            f"no source-tree artifact node in graph.json; World projection failed: {exc}"
        ) from exc
    records = _read_graph(graph_path)
    return _find_repo_artifact(records), records, True


def _new_validation_errors(candidate: list[dict], records: list[dict]) -> list[str]:
    """Errors the candidate introduces. Pre-existing graph defects never block capture.

    ``records`` is a prefix of ``candidate``, so record indices in messages align.
    Validation runs in memory: no side files, no locale-dependent decoding.

    JSON-Schema structural validation only needs to run on the records actually
    being appended this call (``candidate[len(records):]`` — the event node and
    its touches edge): ``records`` is what is already on disk right now, which
    only ever gets there via a previously-successful validated write (by this
    function or by ``cosmos_developer_world.refresh_project_world``), so it
    cannot have newly become schema-invalid. On a graph with thousands of
    projected artifact records this is what keeps a commit's capture fast
    (O(1) new records) instead of O(total graph size) (see P0.6). Cross-record
    checks (duplicate ids, references, edge shape) still cover the full
    ``candidate`` regardless, since a new record can reference an existing one.
    """
    schema_scope = range(len(records), len(candidate))
    errors = validate_graph(candidate, schema_scope=schema_scope)
    if not errors:
        return []
    existing = set(validate_graph(records))
    return [error for error in errors if error not in existing]


def _refresh_world_after_capture(repo_root: str) -> tuple[str, bool]:
    """Refresh CURRENT.md after a successful capture (P0.6). Returns (note, ok).

    A no-op (cheap, fingerprint fast-path) unless tracked file content actually
    changed — which a normal commit almost always does. Only Developer Cosmos
    environments are in scope; anything else (missing/unreadable manifest, a
    non-"developer" environment_kind) is simply not this hook's job and is
    reported as an ok no-op rather than a failure.
    """
    manifest_path = os.path.join(repo_root, "cosmos.environment.json")
    try:
        with open(manifest_path, "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
    except (OSError, ValueError):
        return "", True
    if str(manifest.get("environment_kind")) != "developer":
        return "", True
    try:
        from tools.cosmos_developer_world import refresh_project_world

        result = refresh_project_world(repo_root)
    except Exception as exc:  # noqa: BLE001
        return f"{type(exc).__name__}: {exc}", False
    return (
        "; world refreshed" if result.get("refreshed") else "; world already current",
        True,
    )


def capture_commit(repo_root: str) -> tuple[int, str]:
    """Capture the most recent commit; return (exit_code, human-readable outcome)."""

    def done(code: int, message: str) -> tuple[int, str]:
        print(f"[cosmos-capture] {message}", file=sys.stderr)
        return code, message

    try:
        if not _is_git_repo(repo_root):
            return done(EX_NO_GIT, f"not a git repo: {repo_root}")

        graph_path = os.path.join(repo_root, ".cosmos", "graph.json")
        if not os.path.isfile(graph_path):
            return done(EX_NO_GRAPH, f"no .cosmos/graph.json in {repo_root}")

        # 1. read existing graph + locate the repo artifact (subject_refs[0])
        try:
            records = _read_graph(graph_path)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            return done(EX_MALFORMED, f"graph.json malformed JSON: {exc}")
        if not isinstance(records, list):
            return done(EX_MALFORMED, "graph.json is not a JSON array of records")
        try:
            repo_artifact, records, projected = _ensure_repo_artifact(repo_root, graph_path, records)
        except LookupError as exc:
            return done(EX_MALFORMED, str(exc))
        except (json.JSONDecodeError, OSError) as exc:
            return done(EX_MALFORMED, f"graph.json unreadable after projection: {exc}")
        repo_artifact_id = repo_artifact["id"]
        operator_actor_id = _find_operator_actor(records)

        # 2. read git state
        pretty = "%H|%ae|%aI|%s"
        try:
            line = _git(["log", "-1", f"--pretty=format:{pretty}"], repo_root)
        except subprocess.CalledProcessError as exc:
            return done(EX_BUG, f"git log failed: {exc}")
        if not line or "|" not in line:
            return done(EX_BUG, "empty git log")
        commit_sha, author_email, author_date_iso, commit_subject = line.split("|", 3)

        try:
            commit_count = int(_git(["rev-list", "--count", "HEAD"], repo_root))
        except (subprocess.CalledProcessError, ValueError):
            commit_count = 1
        first_commit = commit_count == 1

        files_raw = _git_optional(
            ["diff-tree", "--no-commit-id", "--name-only", "-r", "--root", "HEAD"], repo_root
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
        if any(isinstance(r, dict) and r.get("id") == event_id for r in records):
            # no-op, exit 0 (CAPTURE-BRIDGE.md §6)
            return EX_OK, f"commit {commit_sha[:12]} already captured"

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

        # 6. refusal-on-malformed — validate before write (same duplicate-id /
        # unresolved-ref / edge-shape checks the operator runs).
        try:
            errors = _new_validation_errors(candidate, records)
        except Exception as exc:  # noqa: BLE001
            return done(EX_BUG, f"validator exception: {exc}")
        if errors:
            for error_line in errors:
                print(f"  - {error_line}", file=sys.stderr)
            return done(
                EX_MALFORMED,
                f"refusal-on-malformed: candidate graph invalid ({len(errors)} error(s)): {errors[0]}",
            )

        # 7. atomic write
        try:
            _atomic_write_graph(graph_path, candidate)
        except OSError as exc:
            return done(EX_WRITE, f"atomic write failed: {exc}")

        suffix = " (source-tree anchor projected first)" if projected else ""

        # 8. keep CURRENT.md fresh (P0.6): a fingerprint-checked refresh, cheap
        # (no-op) unless tracked file content actually changed. Never silently
        # skipped and never fabricated as "ok" if it fails — see module docstring.
        refresh_note, refresh_ok = _refresh_world_after_capture(repo_root)
        if not refresh_ok:
            return done(
                EX_BUG,
                f"captured {commit_sha[:12]} ({len(files_changed)} file(s)) -> {event_id}{suffix}, "
                f"but world refresh did not complete: {refresh_note}",
            )

        return done(
            EX_OK,
            f"captured {commit_sha[:12]} ({len(files_changed)} file(s)) -> {event_id}{suffix}{refresh_note}",
        )

    except Exception as exc:  # noqa: BLE001
        return done(EX_BUG, f"unexpected error: {exc}")


def capture_one_commit(repo_root: str) -> int:
    """Capture the most recent commit in `repo_root` into its .cosmos graph.

    Returns the exit code (0..5) for the caller (the git hook wrapper).
    """
    return capture_commit(repo_root)[0]


def run_live_read(repo_root: str) -> tuple[str, str]:
    """Run the read-only live inspection; return (status, reason). "ok" only if verified."""
    manifest = os.path.join(repo_root, "cosmos.environment.json")
    if not os.path.isfile(manifest):
        return "broken", "no cosmos.environment.json"
    try:
        from tools.cosmos15_operator import live_read_inspection

        result = live_read_inspection(
            manifest, database_path=os.path.join(repo_root, ".cosmos", "runtime.sqlite3")
        )
    except Exception as exc:  # noqa: BLE001
        return "failed", f"live-read raised {type(exc).__name__}: {exc}"
    if not result.get("verified_complete"):
        return "failed", "live-read did not reach verified_complete"
    return "ok", ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cosmos_capture_hook",
        description="Capture a git commit into a Developer Cosmos graph and record hook outcomes.",
    )
    parser.add_argument(
        "--repo",
        default=os.getcwd(),
        help="Path to the git repository root (default: cwd)",
    )
    parser.add_argument(
        "--hook",
        help="record this hook's capture outcome in .cosmos/hook-status.json",
    )
    parser.add_argument(
        "--live-read",
        metavar="HOOK",
        help="run the read-only live inspection instead of capture and record it for HOOK",
    )
    parser.add_argument(
        "--record-status",
        metavar="HOOK",
        help="only record --status/--reason for HOOK in .cosmos/hook-status.json",
    )
    parser.add_argument("--status", choices=HOOK_STATUSES)
    parser.add_argument("--reason")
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
    if args.record_status:
        if not args.status:
            parser.error("--record-status requires --status")
        record_hook_status(args.repo, args.record_status, args.status, args.reason)
        return EX_OK
    if args.live_read:
        try:
            status, reason = run_live_read(args.repo)
        except Exception as exc:  # noqa: BLE001
            status, reason = "failed", f"unexpected error: {exc}"
        record_hook_status(args.repo, args.live_read, status, reason or None)
        return EX_OK if status == "ok" else EX_BUG
    code, message = capture_commit(args.repo)
    if args.hook:
        if code == EX_OK:
            status = "ok"
        elif code in _BROKEN_CODES:
            status = "broken"
        else:
            status = "failed"
        try:
            record_hook_status(
                args.repo,
                args.hook,
                status,
                None if code == EX_OK else f"capture exit {code} ({EXIT_NAMES.get(code, '?')}): {message}",
            )
        except OSError as exc:
            print(f"[cosmos-capture] could not record hook status: {exc}", file=sys.stderr)
            return code or EX_WRITE
    return code


if __name__ == "__main__":
    sys.exit(main())
