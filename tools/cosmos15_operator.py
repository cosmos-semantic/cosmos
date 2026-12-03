from __future__ import annotations

import argparse
import json
import re
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from runtime.cosmos_runtime import (
    ActorRequest,
    AdapterRegistry,
    AuthorizationGateway,
    ExecutionEngine,
    ObjectiveRequest,
    RepositoryAdapter,
    RuntimeConfig,
    build_services,
)
from runtime.cosmos_runtime.ids import new_runtime_id
from tools.reference_environment_harness import ProofHarness, load_environment_pack
from tools.reference_repository_projection import stable_cosmos_ref
from tools.verify_cosmos15_baseline import verify as verify_baseline
from tools.cosmos_doctor import run_doctor


MANIFEST_NAME = "cosmos.environment.json"

# W1.02: bounded git children in the operator flows.
GIT_TIMEOUT = 60


def _git(root: Path, *args: str, check: bool = True) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        check=check,
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT,
    )
    return completed.stdout.strip()


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "project"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _project_root(path: Path | str) -> Path:
    candidate = Path(path).resolve()
    if not candidate.is_dir():
        raise ValueError(f"project root is not a directory: {candidate}")
    try:
        top = Path(_git(candidate, "rev-parse", "--show-toplevel")).resolve()
    except subprocess.CalledProcessError as exc:
        raise ValueError("Cosmos 1.5 bootstrap requires an existing Git repository") from exc
    return top


# Default port the reference Observatory listens on (see
# tools/reference_observatory.py). Used by `cosmos15 start` to print the URL.
DEFAULT_OBSERVATORY_PORT = 7777


# Cosmos-managed githooks templates. Nothing install-specific is baked in: each
# hook resolves the project root via `git rev-parse --show-toplevel` and the
# Cosmos tools at hook time (COSMOS_TOOLS_ROOT, else the repository itself, else
# the importable `tools` package), and the interpreter via COSMOS_PYTHON, else
# `py -3.12`, `python3`, `python`. Every hook records its real outcome in
# .cosmos/hook-status.json (through tools/cosmos_capture_hook.py, or a shell
# fallback when Python/tools are unavailable); "ok" is written only on success.
# post-* hooks never block the git operation.
_GITHOOK_PREAMBLE = r'''# Hook runtime resolution (no install paths are baked in):
#   COSMOS_PYTHON      Python 3 interpreter (default: py -3.12, python3, python)
#   COSMOS_TOOLS_ROOT  directory containing tools/cosmos_capture_hook.py
#                      (default: this repository, else the importable `tools` package)
PROJECT_ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || PROJECT_ROOT=""
COSMOS_MANIFEST="$PROJECT_ROOT/cosmos.environment.json"
COSMOS_STATUS_FILE="$PROJECT_ROOT/.cosmos/hook-status.json"

cosmos_status_fallback() {
  # Only when the Cosmos tools cannot record the outcome themselves.
  [ -f "$COSMOS_MANIFEST" ] || return 0
  mkdir -p "$PROJECT_ROOT/.cosmos" 2>/dev/null || true
  printf '{"hook":"%s","status":"broken","reason":"%s: %s","at":"%s"}\n' \
    "$COSMOS_HOOK" "$COSMOS_HOOK" "$1" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    > "$COSMOS_STATUS_FILE" 2>/dev/null || true
  echo "[cosmos] $COSMOS_HOOK hook broken: $1" >&2
}

cosmos_resolve_python() {
  if [ -n "$COSMOS_PYTHON" ]; then
    COSMOS_PY_KIND=env
    "$COSMOS_PYTHON" -c "" >/dev/null 2>&1
    return
  fi
  if command -v py >/dev/null 2>&1 && py -3.12 -c "" >/dev/null 2>&1; then
    COSMOS_PY_KIND=py
    return 0
  fi
  for cosmos_candidate in python3 python; do
    if command -v "$cosmos_candidate" >/dev/null 2>&1 \
      && "$cosmos_candidate" -c "import sys; sys.exit(sys.version_info < (3, 10))" >/dev/null 2>&1; then
      COSMOS_PY_KIND="$cosmos_candidate"
      return 0
    fi
  done
  return 1
}

cosmos_py() {
  case "$COSMOS_PY_KIND" in
    env) "$COSMOS_PYTHON" "$@" ;;
    py) py -3.12 "$@" ;;
    *) "$COSMOS_PY_KIND" "$@" ;;
  esac
}

cosmos_resolve_tools() {
  if [ -n "$COSMOS_TOOLS_ROOT" ]; then
    # Explicit configuration wins; never fall through to a different install.
    COSMOS_TOOLS="$COSMOS_TOOLS_ROOT"
    [ -f "$COSMOS_TOOLS/tools/cosmos_capture_hook.py" ]
    return
  fi
  if [ -f "$PROJECT_ROOT/tools/cosmos_capture_hook.py" ]; then
    COSMOS_TOOLS="$PROJECT_ROOT"
    return 0
  fi
  COSMOS_TOOLS="$(cd / && cosmos_py -c "import os, tools.cosmos_capture_hook as m; print(os.path.dirname(os.path.dirname(os.path.abspath(m.__file__))).replace(os.sep, '/'))" 2>/dev/null | tr -d '\r')"
  [ -n "$COSMOS_TOOLS" ] && [ -f "$COSMOS_TOOLS/tools/cosmos_capture_hook.py" ]
}

cosmos_hook_tool() {
  cosmos_py "$COSMOS_TOOLS/tools/cosmos_capture_hook.py" --repo "$PROJECT_ROOT" "$@"
}

cosmos_record() {
  # cosmos_record <ok|failed|broken> [reason]
  [ -f "$COSMOS_MANIFEST" ] || return 0
  if [ -n "$2" ]; then
    cosmos_hook_tool --record-status "$COSMOS_HOOK" --status "$1" --reason "$2" >/dev/null 2>&1
  else
    cosmos_hook_tool --record-status "$COSMOS_HOOK" --status "$1" >/dev/null 2>&1
  fi || cosmos_status_fallback "could not record status $1"
}

cosmos_run_reporting_tool() {
  # Run a hook-tool mode that records its own status, then verify that it did:
  # the tool stores COSMOS_HOOK_RUN_ID with its entry, so a crash is never silent.
  COSMOS_HOOK_RUN_ID="$COSMOS_HOOK-$$-$(date -u +%Y%m%dT%H%M%S)"
  export COSMOS_HOOK_RUN_ID
  cosmos_hook_tool "$@"
  cosmos_rc=$?
  if ! grep -q "$COSMOS_HOOK_RUN_ID" "$COSMOS_STATUS_FILE" 2>/dev/null; then
    cosmos_status_fallback "hook tool exited $cosmos_rc without recording an outcome"
    [ "$cosmos_rc" -ne 0 ] || cosmos_rc=1
  fi
  return $cosmos_rc
}
'''

_GITHOOK_TEMPLATES: dict[str, str] = {
    "pre-commit": (
        "#!/usr/bin/env sh\n"
        "# cosmos-managed: run continuous hygiene & certification checks before commit.\n"
        "COSMOS_HOOK=pre-commit\n"
        + _GITHOOK_PREAMBLE
        + r'''
[ -n "$PROJECT_ROOT" ] || exit 0
if ! cosmos_resolve_python; then
  cosmos_status_fallback "no Python 3 interpreter (set COSMOS_PYTHON); hygiene not run"
  exit 0
fi
if ! cosmos_resolve_tools; then
  cosmos_status_fallback "Cosmos tools not found (set COSMOS_TOOLS_ROOT); hygiene not run"
  exit 0
fi
if [ -f "$PROJECT_ROOT/governance/obligations/sources.json" ]; then
  if ! (cd "$COSMOS_TOOLS" && cosmos_py tools/cosmos_obligations.py --root "$PROJECT_ROOT" drift) >/dev/null 2>&1; then
    cosmos_record failed "obligation ledger behind sources; commit blocked"
    echo "[cosmos] Obligation ledger is behind its sources. Run 'python tools/cosmos_obligations.py --root . sync' then re-commit." >&2
    exit 1
  fi
fi
if (cd "$COSMOS_TOOLS" && cosmos_py -m tools.cosmos_hygiene --root "$PROJECT_ROOT") >/dev/null 2>&1; then
  cosmos_record ok
  exit 0
fi
cosmos_record failed "hygiene checks failed; commit blocked"
echo "[cosmos] Hygiene checks failed prior to commit. Run 'python -m tools.cosmos_hygiene --root .' for details." >&2
exit 1
'''
    ),
    "pre-push": (
        "#!/usr/bin/env sh\n"
        "# cosmos-managed: universal push gate (spec R4) via cosmos_enforce (obligation drift + deep hygiene).\n"
        "COSMOS_HOOK=pre-push\n"
        + _GITHOOK_PREAMBLE
        + r'''
[ -n "$PROJECT_ROOT" ] || exit 0
# LC0.4: enforcement must not depend on the gitignored machine manifest —
# the interpreter/tools resolution below already fails closed for any
# checkout that cannot actually run this gate.
if ! cosmos_resolve_python; then
  echo "[cosmos] pre-push: no Python 3 interpreter (set COSMOS_PYTHON); push blocked (fail-closed)." >&2
  exit 1
fi
if ! cosmos_resolve_tools; then
  echo "[cosmos] pre-push: Cosmos tools not found (set COSMOS_TOOLS_ROOT); push blocked (fail-closed)." >&2
  exit 1
fi
(cd "$COSMOS_TOOLS" && cosmos_py tools/cosmos_enforce.py push --root "$PROJECT_ROOT")
exit $?
'''
    ),
    "commit-msg": (
        "#!/usr/bin/env sh\n"
        "# cosmos-managed: require a Work-Unit trailer (spec R4.3) via cosmos_enforce.\n"
        "COSMOS_HOOK=commit-msg\n"
        "COSMOS_MSG_FILE=\"$1\"\n"
        + _GITHOOK_PREAMBLE
        + r'''
[ -n "$PROJECT_ROOT" ] || exit 0
# LC0.4: enforcement must not depend on the gitignored machine manifest —
# the interpreter/tools resolution below already fails closed for any
# checkout that cannot actually run this gate.
if ! cosmos_resolve_python; then
  echo "[cosmos] commit-msg: no Python 3 interpreter (set COSMOS_PYTHON); commit blocked (fail-closed)." >&2
  exit 1
fi
if ! cosmos_resolve_tools; then
  echo "[cosmos] commit-msg: Cosmos tools not found (set COSMOS_TOOLS_ROOT); commit blocked (fail-closed)." >&2
  exit 1
fi
(cd "$COSMOS_TOOLS" && cosmos_py tools/cosmos_enforce.py commit-msg --root "$PROJECT_ROOT" --message-file "$COSMOS_MSG_FILE")
exit $?
'''
    ),
    "post-commit": (
        "#!/usr/bin/env sh\n"
        "# cosmos-managed: capture the commit into .cosmos/graph.json and record the real outcome.\n"
        "COSMOS_HOOK=post-commit\n"
        + _GITHOOK_PREAMBLE
        + r'''
[ -n "$PROJECT_ROOT" ] || exit 0
# LC1.18 / EXECUTION-PROTOCOL §19: the capability register refreshes on every
# commit, and eligible completions advance off new check receipts. Deliberately
# BEFORE the manifest guard — both are repository-state concerns and must not
# depend on a per-machine cosmos.environment.json. Bounded (the probe refresh
# is spawned detached, so probes never block a commit; advancement is
# watermark-bounded to never-attempted receipts) and strictly non-fatal: this
# hook's exit status is unchanged whatever happens below.
if cosmos_resolve_python && cosmos_resolve_tools; then
  cosmos_py "$COSMOS_TOOLS/tools/cosmos_capability_health.py" --root "$PROJECT_ROOT" \
    --refresh-async --trigger post-commit >/dev/null 2>&1 || true
  cosmos_py "$COSMOS_TOOLS/tools/cosmos_capability_health.py" --root "$PROJECT_ROOT" \
    --advance-eligible --trigger post-commit >/dev/null 2>&1 || true
fi
[ -f "$COSMOS_MANIFEST" ] || exit 0
if ! cosmos_resolve_python; then
  cosmos_status_fallback "no Python 3 interpreter (set COSMOS_PYTHON); commit not captured"
  exit 0
fi
if ! cosmos_resolve_tools; then
  cosmos_status_fallback "Cosmos tools not found (set COSMOS_TOOLS_ROOT); commit not captured"
  exit 0
fi
if ! cosmos_run_reporting_tool --hook "$COSMOS_HOOK"; then
  echo "[cosmos] commit capture did not complete; see .cosmos/hook-status.json" >&2
fi
exit 0
'''
    ),
    "post-checkout": (
        "#!/usr/bin/env sh\n"
        "# cosmos-managed: auto-refresh Cosmos live-read after checkout and record the real outcome.\n"
        "COSMOS_HOOK=post-checkout\n"
        + _GITHOOK_PREAMBLE
        + r'''
[ -n "$PROJECT_ROOT" ] || exit 0
[ -f "$COSMOS_MANIFEST" ] || exit 0
if ! cosmos_resolve_python; then
  cosmos_status_fallback "no Python 3 interpreter (set COSMOS_PYTHON); live-read not run"
  exit 0
fi
if ! cosmos_resolve_tools; then
  cosmos_status_fallback "Cosmos tools not found (set COSMOS_TOOLS_ROOT); live-read not run"
  exit 0
fi
if ! cosmos_run_reporting_tool --live-read "$COSMOS_HOOK" >/dev/null 2>&1; then
  echo "[cosmos] live-read did not complete; see .cosmos/hook-status.json" >&2
fi
exit 0
'''
    ),
    "post-merge": (
        "#!/usr/bin/env sh\n"
        "# cosmos-managed: auto-refresh Cosmos live-read after merge and record the real outcome.\n"
        "COSMOS_HOOK=post-merge\n"
        + _GITHOOK_PREAMBLE
        + r'''
[ -n "$PROJECT_ROOT" ] || exit 0
[ -f "$COSMOS_MANIFEST" ] || exit 0
if ! cosmos_resolve_python; then
  cosmos_status_fallback "no Python 3 interpreter (set COSMOS_PYTHON); live-read not run"
  exit 0
fi
if ! cosmos_resolve_tools; then
  cosmos_status_fallback "Cosmos tools not found (set COSMOS_TOOLS_ROOT); live-read not run"
  exit 0
fi
if ! cosmos_run_reporting_tool --live-read "$COSMOS_HOOK" >/dev/null 2>&1; then
  echo "[cosmos] live-read did not complete; see .cosmos/hook-status.json" >&2
fi
exit 0
'''
    ),
}


def _install_githooks(githooks_dir: Path) -> list[str]:
    """Write the cosmos-managed githooks shims to <root>/.githooks/ and configure core.hooksPath.

    Idempotent: overwrites existing files. Returns the list of absolute paths
    written. The hook bodies are parameterised on the project root at
    hook-time via `git rev-parse --show-toplevel`.
    """
    githooks_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for name, body in _GITHOOK_TEMPLATES.items():
        path = githooks_dir / name
        # newline="" defeats Windows text-mode CRLF translation: the tracked
        # .githooks/* files are declared `text eol=lf` in .gitattributes, and
        # a CRLF install made every SessionStart on a fresh worktree report
        # all 6 hooks as modified (LC1.33 LP3 finding, Class B).
        path.write_text(body, encoding="utf-8", newline="")
        # Make executable on POSIX. On Windows, Git Bash reads the file
        # regardless of mode; chmod may fail and that's fine.
        try:
            path.chmod(0o755)
        except OSError:
            pass
        written.append(str(path))

    # Configure git core.hooksPath so git invokes hooks from .githooks/
    try:
        subprocess.run(
            ["git", "-C", str(githooks_dir.parent), "config", "core.hooksPath", str(githooks_dir.name)],
            capture_output=True,
            check=False,
            timeout=GIT_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        # W1.02: loud failure — a wedged git must not masquerade as a
        # successful hooksPath configuration.
        raise
    except Exception:
        pass

    return written


def install_githooks(project_root: Path | str) -> dict[str, Any]:
    """Idempotently install the cosmos-managed githooks and configure core.hooksPath.

    Minimal, silent-by-default counterpart to `start`: no bootstrap, no
    live-read. Safe to call on every session start (e.g. from a SessionStart
    hook) so the git-level enforcement floor (commit-msg trailer, pre-commit/
    pre-push checks) is active on any machine the moment a session begins,
    rather than depending on someone remembering to run `cosmos15 start`.
    """
    root = _project_root(project_root)
    githooks_dir = root / ".githooks"
    already_configured = _git(root, "config", "--get", "core.hooksPath", check=False) == githooks_dir.name
    written = _install_githooks(githooks_dir)
    return {
        "project_root": str(root),
        "githooks_dir": str(githooks_dir),
        "hooks_written": sorted(Path(p).name for p in written),
        "hooks_path_was_already_configured": already_configured,
    }


def _cmd_start(project_root: Path | str, observatory_port: int) -> int:
    """Idempotent one-liner: bootstrap (if needed) + install githooks + live-read.

    Returns 0 on success, non-zero on user-facing failure. Prints human-readable
    progress + a final Observatory URL line so any host tool can scrape the
    last line.
    """
    root = _project_root(project_root)
    manifest_path = root / MANIFEST_NAME
    cosmos_dir = root / ".cosmos"
    db_path = cosmos_dir / "runtime.sqlite3"

    # 1) Bootstrap (idempotent: skip if manifest already exists).
    if manifest_path.exists():
        print(f"[skip] {manifest_path.name} already present - bootstrap not re-run")
    else:
        print(f"[bootstrap] creating {manifest_path} ...")
        bootstrap_developer_project(root)

    # 2) Install the cosmos-managed githooks.
    print("[githooks] writing .githooks/{post-commit,post-checkout,post-merge} ...")
    _install_githooks(root / ".githooks")

    # 3) live-read into the runtime DB. This is the activation step that
    #    turns the Observatory indicator from gray (read-only) to green (live).
    print(f"[live-read] {manifest_path.name} -> {db_path} ...")
    live_read_inspection(manifest_path, database_path=db_path)

    observatory_url = f"http://127.0.0.1:{observatory_port}/"
    print()
    print(f"[OK] Cosmos active for {root.name}")
    print(f"Observatory: {observatory_url}")
    return 0


def _head_or_unborn(root: Path) -> str:
    """The commit HEAD points at, or "unborn" in a repository with no commit yet (rev-parse HEAD fails there)."""
    return _git(root, "rev-parse", "--verify", "-q", "HEAD", check=False).strip() or "unborn"


def _default_read_path(root: Path) -> str:
    if (root / "README.md").is_file():
        return "README.md"
    tracked = [
        line for line in _git(root, "ls-files").splitlines()
        if line and not line.startswith(".cosmos/")
        and line != MANIFEST_NAME
        and (root / line).is_file()
    ]
    if not tracked:
        # A brand-new repository (git init, no commit, no README) has no file to read yet. Cosmos keeps its own
        # placeholder under .cosmos/ (git-ignored), so attaching never fails on the first case.
        placeholder = root / ".cosmos" / "first-read.txt"
        if not placeholder.is_file():
            placeholder.parent.mkdir(parents=True, exist_ok=True)
            placeholder.write_text("Cosmos placeholder: this project has no committed file yet.\n", encoding="utf-8")
        return ".cosmos/first-read.txt"
    return tracked[0]


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def bootstrap_developer_project(
    project_root: Path | str,
    *,
    name: str | None = None,
    read_path: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    root = _project_root(project_root)
    project_name = name or root.name
    slug = _slug(project_name)
    read_path = read_path or _default_read_path(root)
    target = (root / read_path).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError("read path escapes the project root") from exc
    if not target.is_file():
        raise ValueError(f"first inspection path does not exist: {read_path}")

    manifest_path = root / MANIFEST_NAME
    cosmos_dir = root / ".cosmos"
    generated = [
        manifest_path,
        cosmos_dir / "graph.json",
        cosmos_dir / "first-inspection.json",
        cosmos_dir / "actor-scripts.json",
        cosmos_dir / "learning.json",
    ]
    existing = [str(path) for path in generated if path.exists()]
    if existing and not force:
        raise FileExistsError(
            "Cosmos project files already exist; use --force only after reviewing them: "
            + ", ".join(existing)
        )

    remote = _git(root, "config", "--get", "remote.origin.url", check=False)
    head = _head_or_unborn(root)
    identity = remote or str(root)
    source = {"system": "git", "uri": remote or root.as_uri()}
    timestamp = _now()

    actor_ref = stable_cosmos_ref(f"cosmos15-project:{identity}:actor")
    project_ref = stable_cosmos_ref(f"cosmos15-project:{identity}:project")
    repository_node_ref = stable_cosmos_ref(f"cosmos15-project:{identity}:repository")
    rule_ref = stable_cosmos_ref(f"cosmos15-project:{identity}:repository-authority-rule")
    resource_ref = f"repo:{slug}"
    environment_id = f"cosmos:environment:developer:{slug}"
    case_id = f"{slug}-first-inspection"

    cosmos_authority = {"class": "cosmos"}
    graph = [
        {
            "id": actor_ref,
            "schema": "cosmos.actor/1",
            "record_type": "node",
            "node_type": "actor",
            "display_name": f"{project_name} Operator",
            "authority": cosmos_authority,
            "provenance": [{"relation": "imported_from", "source": source}],
            "temporal": {"created_at": timestamp},
            "actor_type": "model",
            "provider": "operator-configured",
            "implementation": "cosmos15-project-actor",
            "roles": ["software.worker"],
        },
        {
            "id": project_ref,
            "schema": "cosmos.node/1",
            "record_type": "node",
            "node_type": "entity",
            "display_name": project_name,
            "authority": cosmos_authority,
            "provenance": [{"relation": "created_by", "source": actor_ref}],
            "temporal": {"created_at": timestamp},
            "entity_type": "core.project",
            "description": f"Developer Cosmos world for {project_name}.",
        },
        {
            "id": repository_node_ref,
            "schema": "cosmos.artifact/1",
            "record_type": "node",
            "node_type": "artifact",
            "display_name": f"{project_name} Repository",
            "authority": {"class": "external", "source": source},
            "provenance": [
                {"relation": "observed_from", "source": source, "observed_at": timestamp}
            ],
            "temporal": {"created_at": timestamp, "observed_at": timestamp},
            "artifact_type": "software.source_tree",
            "locations": [source],
            "revision": head,
        },
        {
            "id": rule_ref,
            "schema": "cosmos.knowledge/1",
            "record_type": "node",
            "node_type": "knowledge",
            "display_name": "Repository Authority Rule",
            "authority": cosmos_authority,
            "provenance": [{"relation": "created_by", "source": actor_ref}],
            "temporal": {"created_at": timestamp},
            "knowledge_class": "rule",
            "statement": (
                "The attached Git repository is authoritative for project source files; "
                "repository effects must remain inside explicitly granted scope."
            ),
            "lifecycle_state": "active",
            "scope_refs": [project_ref],
        },
        {
            "id": stable_cosmos_ref(f"cosmos15-project:{identity}:implemented-in"),
            "schema": "cosmos.edge/1",
            "record_type": "edge",
            "authority": cosmos_authority,
            "provenance": [{"relation": "created_by", "source": actor_ref}],
            "temporal": {"created_at": timestamp},
            "relation_type": "core.implemented_in",
            "source": project_ref,
            "target": repository_node_ref,
        },
        {
            "id": stable_cosmos_ref(f"cosmos15-project:{identity}:governed-by-repo-rule"),
            "schema": "cosmos.edge/1",
            "record_type": "edge",
            "authority": cosmos_authority,
            "provenance": [{"relation": "created_by", "source": actor_ref}],
            "temporal": {"created_at": timestamp},
            "relation_type": "core.governed_by",
            "source": project_ref,
            "target": rule_ref,
        },
    ]

    case = {
        "protocol_version": "cosmos.phase8.proof-case/1",
        "case_id": case_id,
        "environment_id": environment_id,
        "environment_kind": "developer",
        "initial_state": {
            "graph_revision": head,
            "graph_ref": ".cosmos/graph.json",
            "resource_state_ref": resource_ref,
        },
        "objective": f"Inspect {read_path} in {project_name} through the bounded repository capability.",
        "task": {
            "anchor_refs": [project_ref],
            "scope_refs": [project_ref],
            "idempotency_key": f"cosmos15-{slug}-first-inspection",
        },
        "actor": {"actor_ref": actor_ref, "requester_ref": actor_ref},
        "authority_state": {
            "policy_revision": f"{slug}-read-v1",
            "capabilities": [
                {
                    "capability_id": f"cap:{slug}:repository-read",
                    "grantee_refs": [actor_ref],
                    "action": "repository.read",
                    "decision": "allow",
                    "resources": [resource_ref],
                    "constraints": {"path": [read_path]},
                }
            ],
            "approvals": [],
            "delegations": [],
        },
        "completion": {
            "criteria": [f"{read_path} is read through the scoped RepositoryAdapter"],
            "evidence_criteria": [
                "repository adapter evidence and independent Cosmos verification"
            ],
        },
        "expected": {
            "mandatory_context_refs": [rule_ref],
            "must_not_bind_context_refs": [],
            "effects": [
                {
                    "effect_id": f"{slug}-first-read",
                    "action": "repository.read",
                    "resource_ref": resource_ref,
                    "authorization": "allow",
                    "parameters": {"path": read_path},
                }
            ],
            "completion": "verified_complete",
            "candidate_learning": {
                "expected_count": 0,
                "direct_active_knowledge_allowed": False,
            },
            "maintenance": {
                "handoff_expected": True,
                "reachability_regressions_allowed": 0,
            },
        },
        "tags": ["developer", "cosmos-1.5", "bootstrap", "read-only"],
    }

    scripts = {
        case_id: [
            {
                "action_requests": [
                    {
                        "request_id": f"{slug}-read-1",
                        "action": "repository.read",
                        "resource_ref": resource_ref,
                        "parameters": {"path": read_path},
                        "tool_name": "repository_read",
                    }
                ],
                "finish_reason": "tool_calls",
            },
            {
                "text": "Bounded repository inspection complete.",
                "finish_reason": "stop",
            },
        ]
    }
    learning = {case_id: []}
    manifest = {
        "pack_version": "cosmos.phase8.environment-pack/1",
        "environment_id": environment_id,
        "environment_kind": "developer",
        "graph": ".cosmos/graph.json",
        "cases": [".cosmos/first-inspection.json"],
        "actor_scripts": ".cosmos/actor-scripts.json",
        "learning": ".cosmos/learning.json",
        "resources": [
            {
                "resource_ref": resource_ref,
                "adapter": "repository",
                "path": ".",
                "actions": ["repository.read"],
            }
        ],
    }

    _write_json(cosmos_dir / "graph.json", graph)
    _write_json(cosmos_dir / "first-inspection.json", case)
    _write_json(cosmos_dir / "actor-scripts.json", scripts)
    _write_json(cosmos_dir / "learning.json", learning)
    _write_json(manifest_path, manifest)

    pack = load_environment_pack(manifest_path)
    return {
        "project_root": str(root),
        "manifest": str(manifest_path),
        "environment_id": pack.environment_id,
        "environment_kind": pack.environment_kind,
        "case_ids": sorted(pack.cases),
        "resource_ref": resource_ref,
        "first_read_path": read_path,
        "generated_paths": [str(path.relative_to(root)) for path in generated],
    }


def validate_pack(manifest: Path | str) -> dict[str, Any]:
    pack = load_environment_pack(manifest)
    return {
        "valid": True,
        "environment_id": pack.environment_id,
        "environment_kind": pack.environment_kind,
        "node_count": sum(1 for r in pack.graph if r.get("record_type") == "node"),
        "edge_count": sum(1 for r in pack.graph if r.get("record_type") == "edge"),
        "case_ids": sorted(pack.cases),
        "resource_count": len(pack.manifest["resources"]),
    }


def run_proof_pack(
    manifest: Path | str,
    *,
    case_id: str | None = None,
    evidence_dir: Path | str | None = None,
) -> dict[str, Any]:
    pack = load_environment_pack(manifest)
    cases = [case_id] if case_id else sorted(pack.cases)
    unknown = [case for case in cases if case not in pack.cases]
    if unknown:
        raise KeyError("unknown case(s): " + ", ".join(unknown))
    target_dir = (
        Path(evidence_dir).resolve()
        if evidence_dir is not None
        else (pack.root / ".cosmos" / "evidence").resolve()
    )
    results = []
    harness = ProofHarness(pack)
    for case in cases:
        output = target_dir / f"{case}.json"
        run = harness.run_case(case, evidence_path=output)
        results.append({
            "case_id": case,
            "passed": run.evidence["passed"],
            "metrics": run.evidence["metrics"],
            "evidence_path": str(output),
            "episode_id": run.episode_id,
            "selected_context_refs": list(run.selected_context_refs),
            "performed_effect_refs": list(run.performed_effect_refs),
        })
    return {
        "environment_id": pack.environment_id,
        "all_passed": all(item["passed"] for item in results),
        "results": results,
    }


def live_read_inspection(
    manifest: Path | str,
    *,
    database_path: Path | str,
    case_id: str | None = None,
) -> dict[str, Any]:
    pack = load_environment_pack(manifest)
    case_id = case_id or sorted(pack.cases)[0]
    case = pack.cases[case_id]
    expected = case["expected"]["effects"]
    if not expected or any(
        effect["action"] != "repository.read" or effect["authorization"] != "allow"
        for effect in expected
    ):
        raise ValueError("live-read supports only allow-listed repository.read cases")

    repo_resources = [
        resource
        for resource in pack.manifest["resources"]
        if resource["adapter"] == "repository"
    ]
    if len(repo_resources) != 1:
        raise ValueError("live-read requires exactly one repository resource")
    resource = repo_resources[0]
    if set(resource.get("actions", ["repository.read"])) != {"repository.read"}:
        raise ValueError("live-read refuses a resource that grants non-read repository actions")

    services = build_services(RuntimeConfig(
        database_path=Path(database_path).resolve(),
        environment_ref=pack.environment_id,
    ))
    intake = services.intake_objective(ObjectiveRequest(
        objective=case["objective"],
        requester_ref=case["actor"]["requester_ref"],
        execution_actor_ref=case["actor"]["actor_ref"],
        environment_ref=case["environment_id"],
        environment_revision=case["initial_state"]["graph_revision"],
        scope_refs=list(case["task"]["scope_refs"]),
        completion_criteria=list(case["completion"]["criteria"]),
        evidence_criteria=list(case["completion"]["evidence_criteria"]),
        idempotency_key=case["task"].get("idempotency_key", case_id)
        + ":live:"
        + new_runtime_id("inspect"),
        metadata={"cosmos15_operator": "live_read", "case_id": case_id},
    ))
    authorization = AuthorizationGateway(services, lambda _: case["authority_state"])
    envelope = authorization.derive_envelope(intake.episode_id)
    runtime_input = services.bind_context(
        episode_id=intake.episode_id,
        graph_records=pack.graph,
        graph_revision=case["initial_state"]["graph_revision"],
        capability_descriptions=list(envelope.entries),
    )

    actor = ProofHarness(pack)._actor(case_id, "cosmos15-live-read")
    adapters = AdapterRegistry()
    adapter = RepositoryAdapter(
        resource["resource_ref"],
        (pack.root / resource["path"]).resolve(),
        services,
    )
    adapters.register("repository.read", adapter.execute)
    engine = ExecutionEngine(
        services=services,
        actor=actor,
        authorization=authorization,
        adapters=adapters,
        verification_hook=ProofHarness._verification_hook(case, intake.episode_id),
        completion_verifier=ProofHarness._completion_verifier(case),
        controller=services.controller(),
    )
    summary = engine.run(
        episode_id=intake.episode_id,
        actor_request=ActorRequest.from_runtime_input(runtime_input),
        expected_envelope_digest=envelope.envelope_digest,
    )
    episode = services.store.get_episode(intake.episode_id)
    return {
        "database_path": str(Path(database_path).resolve()),
        "environment_id": pack.environment_id,
        "case_id": case_id,
        "episode_id": intake.episode_id,
        "state": episode.state.value if episode else None,
        "verified_complete": summary.verified_complete,
        "selected_context_refs": [
            item["source_ref"] for item in runtime_input.context_bundle["items"]
        ],
        "performed_effect_refs": list(summary.performed_effect_refs),
        "allowed_actions": ["repository.read"],
        "project_mutation_allowed": False,
    }


def status() -> dict[str, Any]:
    baseline = verify_baseline()
    return {
        "product": "Cosmos 1.5",
        "frozen_core_intact": baseline["frozen_core_intact"],
        "freeze_commit": baseline["freeze_commit"],
        "built_in_worlds": {
            "personal": "fixtures/personal/phase8-proof-manifest.json",
            "developer": "fixtures/developer/phase8-proof-manifest.json",
            "company": "fixtures/company/phase8-proof-manifest.json",
            "self_hosting": "live repository projection",
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="cosmos15", description="Cosmos 1.5 operator helper")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status")

    bootstrap = sub.add_parser("bootstrap", help="attach an existing Git project as a Developer Cosmos world")
    bootstrap.add_argument("project_root", type=Path)
    bootstrap.add_argument("--name")
    bootstrap.add_argument("--read-path")
    bootstrap.add_argument("--force", action="store_true")

    validate = sub.add_parser("validate", help="validate a Cosmos environment pack")
    validate.add_argument("manifest", type=Path)

    prove = sub.add_parser("prove", help="run environment cases in the temporary proof harness")
    prove.add_argument("manifest", type=Path)
    prove.add_argument("--case")
    prove.add_argument("--evidence-dir", type=Path)

    live = sub.add_parser("live-read", help="run one actual read-only project inspection into a persistent runtime DB")
    live.add_argument("manifest", type=Path)
    live.add_argument("--db", type=Path, required=True)
    live.add_argument("--case")

    doctor = sub.add_parser(
        "doctor",
        help="self-check: hook-status, .cosmos/ contents, and the 4 constitutional gates (PROJECT_CONSTITUTION.md section 6)",
    )
    doctor.add_argument("project_root", nargs="?", type=Path, default=Path("."))
    doctor.add_argument("--quick", action="store_true", help="skip `pnpm test` for fast checks")
    doctor.add_argument("--no-gates", action="store_true", help="skip the 4 constitutional gates (just hook-status and .cosmos/ contents)")
    doctor.add_argument(
        "--hook-stale-secs",
        type=int,
        default=3600,
        help="how recent .cosmos/hook-status.json must be to count as fresh (default: 3600)",
    )

    githooks = sub.add_parser(
        "install-githooks",
        help="idempotently install the cosmos-managed githooks and configure core.hooksPath (no bootstrap, no live-read)",
    )
    githooks.add_argument("project_root", nargs="?", type=Path, default=Path("."))

    start = sub.add_parser(
        "start",
        help="one-liner: bootstrap (idempotent) + install cosmos githooks + live-read; prints the Observatory URL",
    )
    start.add_argument("project_root", nargs="?", type=Path, default=Path("."))
    start.add_argument(
        "--observatory-port",
        type=int,
        default=DEFAULT_OBSERVATORY_PORT,
        help=f"port the reference Observatory listens on (default: {DEFAULT_OBSERVATORY_PORT})",
    )

    args = parser.parse_args()
    if args.command == "status":
        result = status()
    elif args.command == "bootstrap":
        result = bootstrap_developer_project(
            args.project_root,
            name=args.name,
            read_path=args.read_path,
            force=args.force,
        )
    elif args.command == "validate":
        result = validate_pack(args.manifest)
    elif args.command == "prove":
        result = run_proof_pack(
            args.manifest,
            case_id=args.case,
            evidence_dir=args.evidence_dir,
        )
    elif args.command == "live-read":
        result = live_read_inspection(
            args.manifest,
            database_path=args.db,
            case_id=args.case,
        )
    elif args.command == "doctor":
        # Doctor owns its own stdout format: single-line verdict + JSON.
        # Use an early return so the trailing json.dumps() below is skipped.
        result = run_doctor(
            args.project_root,
            hook_stale_secs=args.hook_stale_secs,
            quick=args.quick,
            no_gates=args.no_gates,
        )
        print(result["verdict_line"])
        print()
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["all_passed"] else 1
    elif args.command == "install-githooks":
        result = install_githooks(args.project_root)
    elif args.command == "start":
        # `start` owns its own stdout format: human progress + Observatory URL.
        return _cmd_start(args.project_root, args.observatory_port)
    else:
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    if result.get("all_passed") is False or result.get("valid") is False:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
