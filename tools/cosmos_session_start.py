#!/usr/bin/env python3
"""Cosmos SessionStart binding — Cosmos presents itself unprompted (W0.5.04, decision D3).

Claude Code runs this as a ``SessionStart`` hook on startup, resume, clear and
compaction. It injects a compact, live binding into the session context so no
agent has to ask for it, and records the session start for attribution:

* World identity, HEAD, and whether the World graph is stale against HEAD
  (a stale graph starts a detached background refresh);
* the current task, derived live from the governing documents with the same
  deterministic rules as the World projection, plus conflicting declarations;
* uncommitted paths (and how old the oldest change is) and unpushed commits;
* obligations from the registry: unresolved counts, uncertified completion
  claims, and the items in progress or waiting on the operator;
* pending decisions: override proposals awaiting the operator and decision
  records not yet attested;
* enforcement: whether the guard hooks are installed in this project.

It never fails silently. SessionStart cannot block a session, so any error is
injected into the context as "Cosmos binding unavailable: <reason>" and the
hook still exits 0.

CLI::

    python tools/cosmos_session_start.py hook --root <project>     # reads hook JSON on stdin
    python tools/cosmos_session_start.py continuity --root <project>   # per-turn anchor (UserPromptSubmit)
    python tools/cosmos_session_start.py wrap-continuity <command...>  # run hook unblockably
    python tools/cosmos_session_start.py subagent-bind --root <project> # SubagentStart injection
    python tools/cosmos_session_start.py bind [--root .] [--adapter <id>]  # adapter-neutral envelope (JSON)
    python tools/cosmos_session_start.py brief [--root .]          # print the brief
    python tools/cosmos_session_start.py install <project>         # merge the hook into .claude/settings.local.json
    python tools/cosmos_session_start.py uninstall <project>

Auto-trigger firing records (LC1.33 G3)
---------------------------------------
Each hook entry point in this module (and the lifecycle/continuation paths
it dispatches to) appends one machine-matched line to
``.cosmos/triggers/<capability>.jsonl`` at the moment the real trigger
fires — capability id, trigger kind, HEAD at fire time, UTC timestamp,
result. That is the artifact-grade firing evidence the recensus
(AUTO_CAPABILITIES_WITHOUT_TRIGGER_PROOF) demanded: written by the hook
path itself, never narrated after the fact, append-only, gitignored like
the rest of ``.cosmos/``, and machine-checkable against the commit whose
path wrote it (``git cat-file -e <head_sha>``).


Endpoint/session/harness identity (W1.03, LC1.20)
------------------------------------------------
``tools/cosmos_identity.py`` owns the versioned identity contract
(``cosmos.endpoint-identity/1``) and the single production admission boundary
(``admit_identity``). A binding may therefore state which real endpoint,
session and harness consumed it, and a machine can verify it — while a record
that never received real identity stays NOT-ADMITTED rather than defaulting to
"unknown". The two aliases below keep this module's call sites readable and
guarantee the admission used here is the production one.


Universal binding envelope (LC1.20) — the seam every adapter family consumes
---------------------------------------------------------------------------
Binding used to be a Claude-Code-only concept: ``collect()``/``render()`` above
are the SessionStart *rendering*, and nothing else could consume them without
also taking Claude Code's hook payload shape. ``bind(adapter_id, root)`` is the
adapter-neutral *projection*: one canonical dict that every adapter family
implements ``bind(adapter_id, root)`` against, so an AGENTS.md, Cursor, Codex,
OpenCode, MCP … consumer sees the same facts under the same field names.

    from tools.cosmos_session_start import bind, binding_envelope, BINDING_ENVELOPE_FIELDS

    projection = bind(adapter_id, root)
    # -> {"adapter_id", "schema", "generated_at", "envelope", "text"}

The ``envelope`` dict's **normative field names** (adapters must not rename or
drop them; extra keys are additive only)::

    {
      "schema": "cosmos.binding-envelope/1",
      "adapter_id": "opencode",              # which adapter family projected this
      "generated_at": "2026-09-27T12:00:00Z",# UTC projection time (= freshness.generated_at)
      "world_id": "cosmos:environment:developer:cosmos" | None,  # None = UNBOUND / unreadable
      "head_sha": "<full 40-char git sha>" | None,
      "branch": "main" | "HEAD" | None,      # "HEAD" = detached; None = unreadable
      "dirty": true | false | null,          # any uncommitted/untracked path; null = unreadable
      "active_plan": "docs/plans/….md" | None,   # governed programme plan (LC0.5) or HEAD `Plan:` trailer
      "active_wave": "LC1" | None,           # LC0.6, derived from the obligation ledger
      "work_unit": "LC1.20" | None,          # HEAD's `Work-Unit:` trailer
      "obligations_summary": {               # read-only (never syncs the ledger)
          "available": true, "unresolved": int, "by_state": {…},
          "ledger_in_sync": bool, "pending_sync_events": int,
          "active_ids": [str], "active_count": int}
        | {"available": false, "reason": str},
      "decisions_summary": {
          "available": true, "pending_overrides": int | None,
          "unattested": int, "unattested_decisions": [str]}
        | {"available": false, "reason": str},
      "health_summary": {                    # last persisted capability-register snapshot
          "available": true, "summary": {"WORKING": int, "DEGRADED": int, …},
          "attention": [str], "generated_at": str | None, "stale_vs_head": bool}
        | {"available": false, "reason": str},
      "freshness": {
          "generated_at": str, "ttl_seconds": int,   # re-project after ttl_seconds
          "world_graph_stale": bool, "health_stale": bool,
          "stale": bool,                     # any input behind HEAD or missing
          "reasons": [str]},                 # why `stale` is true (else [])
      # supporting context — always present, non-normative for adapters:
      "current_task": {"objective": str | None, "declared": bool,
                       "source": str | None, "conflicts": [str]},
      "workspace": {"root": str, "uncommitted": int | None,
                    "oldest_change_age": str | None, "upstream": str | None,
                    "unpushed": int | None},
      "errors": [{"section": str, "error": str}],   # [] when every section projected
    }

Hard rules for the projection (an adapter may re-project at will): **read-only**
(no obligation sync, no network, no background spawns) and **never raises** — a
section that fails lands in ``errors`` with a ``null`` / ``available: false``
value, never an invented one. ``freshness.ttl_seconds`` is the consumer's
staleness horizon: older than that, re-project (or re-bind) before acting.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# The committed SessionStart, prompt and subagent hooks execute this file by
# path. Enable that path before importing the shared headless process launcher.
from tools import cosmos_proc as subprocess  # noqa: E402

HOOK_MARKER = "cosmos_session_start.py"
WRAPPER_MARKER = "cosmos_continuity_wrapper.py"
HOOK_MARKERS = (HOOK_MARKER, WRAPPER_MARKER)
HOOK_TIMEOUT_SECONDS = 30
EVENTS_RELATIVE = Path(".cosmos") / "sessions" / "session-events.jsonl"
REFRESH_LOG_RELATIVE = Path(".cosmos") / "sessions" / "background-refresh.log"
REFRESH_LOCK_RELATIVE = Path(".cosmos") / "sessions" / "background-refresh.lock"
REFRESH_LOCK_SECONDS = 600
EVENT_SCHEMA = "cosmos.session-event/1"
CONTINUITY_LAST_RELATIVE = Path(".cosmos") / "sessions" / "continuity-last.json"
CONTINUITY_SCHEMA = "cosmos.continuity/1"
# W1.03 identity contract + the single production admission boundary. Imported
# eagerly (no cycle: cosmos_identity imports nothing from this module) so every
# call site below uses exactly the same validator a verifier will use.
from tools import cosmos_background as bg  # noqa: E402
from tools import cosmos_receipts as receipts  # noqa: E402
from tools import cosmos_policy  # noqa: E402
from tools.cosmos_identity import (  # noqa: E402
    IDENTITY_SCHEMA,
    admit_identity as identity_admit,
    build_identity,
    identity_status,
)

# Auto-trigger firing records (LC1.33 G3, source LC1.32 recensus
# AUTO_CAPABILITIES_WITHOUT_TRIGGER_PROOF=14): one append-only line per real
# trigger, written by the hook path itself the moment the harness fires it —
# never narrated later by an agent. ``.cosmos/`` is gitignored like every other
# runtime store, so a firing record dirties no tree; the record carries HEAD at
# fire time so a verifier can machine-match it (``git cat-file -e <head_sha>``)
# against the commit whose hook path wrote it. Records feed the later
# attestation lane (K2 ``auto_trigger_proof``); this lane issues no
# attestation.
TRIGGERS_RELATIVE = Path(".cosmos") / "triggers"
TRIGGER_RECORD_SCHEMA = "cosmos.trigger-record/1"
TRIGGER_RECORD_FIELDS = ("schema", "capability", "trigger", "head_sha", "ts", "result")
# Capability ids are the commissioned register ids (LC1.32 recensus G3 list);
# tests pin these five so a rename cannot silently orphan the firing evidence.
TRIGGER_CAP_SESSION_START = "sessionstart-binding"
TRIGGER_CAP_SUBAGENT_BIND = "subagent-world-binding"
TRIGGER_CAP_CONTINUITY = "per-turn-continuity-binding"
TRIGGER_CAP_LIFECYCLE = "session-lifecycle-detection"
TRIGGER_CAP_CONTINUATION = "autonomous-continuation"
# Universal binding envelope (LC1.20): one canonical, adapter-neutral projection.
BINDING_ENVELOPE_SCHEMA = "cosmos.binding-envelope/1"
BINDING_ENVELOPE_TTL_SECONDS = 900
BINDING_ENVELOPE_FIELDS = (
    "world_id", "head_sha", "branch", "dirty", "active_plan", "active_wave",
    "work_unit", "obligations_summary", "decisions_summary", "health_summary",
    "freshness",
)
GIT_TIMEOUT = 15
MAX_LISTED = 8
WINDOWS_RESERVED_NAMES = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    # W3.04: this runs inside an autonomous hook; the git child must be
    # windowless (see tools/cosmos_background.py).
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT,
                          **bg.spawn_kwargs(background=True))


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- P0-03 capture-path git subprocess observation (DEC-2026-1006-01 K.4) ---
# Durable operation lifecycle: every OBSERVED git operation emits a START row
# (outcome=in-flight) and a terminal row (ok / nonzero-exit / timeout /
# spawn-failed / error) sharing one operation_id. A missing terminal row means
# the operation remained in-flight at the last durable observation. The
# registry below holds the current/most-recent observed operation so a
# concurrent heartbeat failure can embed its identity -- ONLY while it is
# genuinely in-flight (never a previously completed operation). Temporal
# overlap is correlation only (claim: "correlation-only"), never causation.
_GIT_SPAWN_LOCK = threading.Lock()
_GIT_OP: dict[str, Any] = {}


def _git_inflight_snapshot() -> dict[str, Any] | None:
    """Copy of the in-flight observed git operation (None when not in-flight)."""
    with _GIT_SPAWN_LOCK:
        if _GIT_OP.get("status") == "in-flight":
            return dict(_GIT_OP)
    return None


def _emit_git_row(
    root: Any,
    *,
    operation_id: str,
    command_class: str,
    purpose: str,
    started_at: str,
    stage: str,
    outcome: str,
    returncode: int | None,
    error_class: str | None,
    error: str | None,
    fs_context: dict[str, Any] | None,
    finished_at: str | None = None,
) -> None:
    """Publish one durable git-subprocess OBSERVED row; never raises.

    Redaction contract: command CLASS only -- never argv, environment,
    credentials, or file contents. ``spawned_pid`` is null because the
    existing ``subprocess.run`` path does not expose the child PID and P0-03
    must not change process-control semantics to obtain it.
    """
    try:
        from tools import cosmos_daemon_supervisor as _sup
        _sup.append_observed(
            root,
            kind=_sup.ALERT_GIT_SUBPROCESS,
            stage=stage,
            detail=(f"git {command_class} {outcome} (correlation record; "
                    f"no causal claim)"),
            source="session-start",
            evidence={
                "operation_id": operation_id,
                "correlation_id": (fs_context or {}).get("correlation_id"),
                "command_class": command_class,
                "purpose": purpose,
                "started_at": started_at,
                "finished_at": finished_at,
                "outcome": outcome,
                "return_code": returncode,
                "error_class": error_class,
                "error": error,
                "timeout_s": GIT_TIMEOUT,
                "spawned_pid": None,
                "fs_context": fs_context,
                "claim": "correlation-only",
            },
        )
    except Exception as exc:  # noqa: BLE001 - telemetry never propagates
        print(f"[cosmos-session-start] git observation write failed: {exc}",
              file=sys.stderr)


def _git_observed(
    root: Path,
    *args: str,
    purpose: str = "capture-read",
    runner: Any = None,
    fs_context: dict[str, Any] | None = None,
) -> subprocess.CompletedProcess:
    """P0-03 observation lifecycle around the EXISTING ``_git`` call.

    Thin wrapper: calls ``runner(root, *args)`` (default ``_git``) with the
    exact same argv, cwd, environment, spawn/window flags, timeout, text
    behaviour, return-code handling and exceptions -- subprocess.run
    semantics are NOT reimplemented or replaced. The ONLY addition is the
    durable START row before the call and the terminal row (sharing the same
    operation_id) after it, so git activity overlapping watcher/capture
    failures becomes attributable as correlation.
    """
    if runner is None:
        runner = _git
    operation_id = f"git-{os.getpid()}-{time.time_ns()}"
    started_at = _utc_now()
    command_class = str(args[0]) if args else "unknown"
    with _GIT_SPAWN_LOCK:
        _GIT_OP.clear()
        _GIT_OP.update({
            "operation_id": operation_id,
            "command_class": command_class,
            "purpose": purpose,
            "started_at": started_at,
            "status": "in-flight",
            "return_code": None,
            "error_class": None,
            "error": None,
            "finished_at": None,
        })
    _emit_git_row(
        root, operation_id=operation_id, command_class=command_class,
        purpose=purpose, started_at=started_at, stage="git-start",
        outcome="in-flight", returncode=None, error_class=None, error=None,
        fs_context=fs_context,
    )
    try:
        result = runner(root, *args)
    except subprocess.TimeoutExpired as exc:
        _finish_git_op(root, operation_id=operation_id,
                       command_class=command_class, purpose=purpose,
                       started_at=started_at, outcome="timeout",
                       returncode=None, error_class="TimeoutExpired",
                       error=str(exc), fs_context=fs_context)
        raise
    except OSError as exc:
        _finish_git_op(root, operation_id=operation_id,
                       command_class=command_class, purpose=purpose,
                       started_at=started_at, outcome="spawn-failed",
                       returncode=None, error_class=type(exc).__name__,
                       error=str(exc), fs_context=fs_context)
        raise
    except Exception as exc:  # noqa: BLE001 - attribute, then propagate
        _finish_git_op(root, operation_id=operation_id,
                       command_class=command_class, purpose=purpose,
                       started_at=started_at, outcome="error",
                       returncode=None, error_class=type(exc).__name__,
                       error=str(exc), fs_context=fs_context)
        raise
    _finish_git_op(root, operation_id=operation_id,
                   command_class=command_class, purpose=purpose,
                   started_at=started_at,
                   outcome=("ok" if result.returncode == 0 else "nonzero-exit"),
                   returncode=result.returncode, error_class=None, error=None,
                   fs_context=fs_context)
    return result


def _finish_git_op(
    root: Any,
    *,
    operation_id: str,
    command_class: str,
    purpose: str,
    started_at: str,
    outcome: str,
    returncode: int | None,
    error_class: str | None,
    error: str | None,
    fs_context: dict[str, Any] | None,
) -> None:
    """Update the registry and emit the terminal row for one git operation."""
    finished_at = _utc_now()
    with _GIT_SPAWN_LOCK:
        if _GIT_OP.get("operation_id") == operation_id:
            _GIT_OP.update({
                "status": outcome,
                "return_code": returncode,
                "error_class": error_class,
                "error": error,
                "finished_at": finished_at,
            })
        # NOTE: the registry is NOT cleared here -- the record_trigger
        # swallow handler and the next START both need to see the most
        # recent operation's outcome. The next START clears it.
    _emit_git_row(
        root, operation_id=operation_id, command_class=command_class,
        purpose=purpose, started_at=started_at,
        stage=f"git-{outcome}", outcome=outcome, returncode=returncode,
        error_class=error_class, error=error, fs_context=fs_context,
        finished_at=finished_at,
    )


def _age(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 3600:
        return f"{seconds // 60} min"
    if seconds < 172800:
        return f"{seconds // 3600} h"
    return f"{seconds // 86400} d"


# --------------------------------------------------------------------------- facts


def world_facts(root: Path) -> dict[str, Any]:
    manifest = root / "cosmos.environment.json"
    environment = "unbound"
    if manifest.is_file():
        try:
            environment = json.loads(manifest.read_text(encoding="utf-8")).get("environment_id") or "unbound"
        except (OSError, json.JSONDecodeError):
            environment = "unreadable manifest"
    head = _git(root, "rev-parse", "HEAD").stdout.strip()
    state_revision = None
    state_path = root / ".cosmos" / "project-state.json"
    if state_path.is_file():
        try:
            state_revision = json.loads(state_path.read_text(encoding="utf-8")).get("revision")
        except (OSError, json.JSONDecodeError):
            state_revision = None
    return {
        "environment": environment, "bound": manifest.is_file(), "head": head,
        "state_revision": state_revision, "stale": bool(head) and state_revision != head,
    }


def current_task_facts(root: Path) -> dict[str, Any]:
    from tools import cosmos_next as nxt

    generated = nxt.generated_current_task(root)
    if generated is not None:
        return {
            "objective": generated["objective"],
            "declared": generated["declared"],
            "generated": True,
            "completed": generated["completed"],
            "item_id": generated["item_id"],
            "source": generated["source"],
            "conflicts": [],
        }

    from tools import cosmos_developer_world as world

    listed = _git(root, "ls-files")
    paths = listed.stdout.splitlines() if listed.returncode == 0 else []
    candidates = world._knowledge_candidates(root, paths)
    objective, source = world._current_objective(candidates)
    conflicts = world._declaration_conflicts(candidates, source)
    return {
        "objective": objective,
        "declared": objective != world.UNDECLARED_OBJECTIVE,
        "source": f"{source['path']}:{source['line']}" if source else None,
        "conflicts": [f"{c['path']}:{c['line']}" for c in conflicts],
    }


def working_tree_facts(root: Path) -> dict[str, Any]:
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    porcelain = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    entries = [e for e in porcelain.stdout.split("\0") if len(e) > 3]
    paths = [e[3:] for e in entries]
    now = time.time()
    mtimes = []
    for rel in paths:
        # Windows reserved device names (e.g. a stray `nul`) stat as epoch 0; they are not real changes.
        if Path(rel).stem.lower() in WINDOWS_RESERVED_NAMES:
            continue
        try:
            mtime = (root / rel).stat().st_mtime
        except OSError:
            continue
        if 86400 < mtime <= now + 60:
            mtimes.append(mtime)
    upstream = _git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    unpushed = None
    if upstream.returncode == 0:
        count = _git(root, "rev-list", "--count", "@{u}..HEAD")
        unpushed = int(count.stdout.strip() or 0) if count.returncode == 0 else None
    return {
        "branch": branch, "uncommitted": len(paths),
        "oldest_change_age": _age(now - min(mtimes)) if mtimes else None,
        "upstream": upstream.stdout.strip() if upstream.returncode == 0 else None, "unpushed": unpushed,
    }


def obligation_facts(root: Path) -> dict[str, Any]:
    if not (root / "governance" / "obligations" / "sources.json").is_file():
        return {"available": False, "reason": "no obligation registry in this project"}
    from tools import cosmos_obligations as obl

    # R3: run obligation sync automatically at session start so the ledger never
    # silently diverges from its governed sources. Reuses the existing engine
    # (no parallel sync logic); a sync failure is surfaced, never silent.
    synced = None
    try:
        result = obl.sync(root)
        synced = {"applied_events": result.get("appended") if isinstance(result, dict) else None}
    except Exception as exc:
        synced = {"error": f"{type(exc).__name__}: {exc}"}
    summary = obl.status(root)
    summary["auto_sync"] = synced
    active = [o.to_dict() for o in obl.load_registry(root).values()
              if o.state in (obl.IN_PROGRESS, obl.WAITING_OPERATOR)]
    active.sort(key=lambda item: (item["state"] != obl.IN_PROGRESS, item["obligation_id"]))
    return {"available": True, **summary, "active": [
        {"id": a["obligation_id"], "state": a["state"], "statement": a["statement"], "source_missing": a["source_missing"]} for a in active]}


def decision_facts(root: Path) -> dict[str, Any]:
    pending_overrides = 0
    ledger = root / ".cosmos" / "evidence" / "overrides" / "override-ledger.jsonl"
    gate = None
    if ledger.is_file():
        try:
            from tools import cosmos_override_gate as gate
        except ImportError:  # projects without the override gate module still bind
            pending_overrides = None
    if gate is not None:
        records = gate._read_records(root)
        for record in records:
            if record.get("record_type") == "proposal" and gate._proposal_status(records, record["proposal_id"])[0] == gate.STATUS_PENDING:
                pending_overrides += 1
    unattested = []
    decisions = root / "governance" / "decisions"
    if decisions.is_dir():
        for path in sorted(decisions.glob("DEC-*.md")):
            text = path.read_text(encoding="utf-8", errors="replace")
            if not re.search(r"^\**Status:?\**:?\s*\**ATTESTED\b", text, re.IGNORECASE | re.MULTILINE):
                unattested.append(path.name)
    return {"pending_overrides": pending_overrides, "unattested_decisions": unattested}


def forge_protection_facts(root: Path) -> dict[str, Any]:
    """Observe-and-alarm: report whether the forge's branch protection matches
    policy. Observe-only — Cosmos never applies/removes protection here. Degrades
    to a skip if the checker or forge is unavailable (never blocks the binding)."""
    if not (root / "governance" / "policy" / "forge-protection.json").is_file():
        return {"available": False, "reason": "no forge-protection policy in this project"}
    from tools import cosmos_forge_protection as fp

    result = fp.observe(root)
    return {"available": True, "state": result.get("state"), "alarm": result.get("alarm"),
            "line": fp.alarm_line(root)}


def landing_board_facts(root: Path) -> dict[str, Any]:
    """Agent-agnostic merge-candidate / needs-attention board, computed live from
    GitHub each session so unmerged work is never only in one agent's memory."""
    if not (root / "tools" / "cosmos_landing_board.py").is_file():
        return {"available": False, "reason": "no landing board in this project"}
    from tools import cosmos_landing_board as lb

    return lb.landing_board_facts(root)


def branch_audit_facts(root: Path) -> dict[str, Any]:
    """Wave 1: surface dangling remote branches (unmerged, stale, or fully
    merged and safe to delete) to every session automatically -- the literal
    "200 unmerged branches" risk this program exists to close. Read-only,
    local git plumbing only; degrades to unavailable rather than blocking a
    session start on a slow or absent network."""
    if not (root / "tools" / "cosmos_branch_audit.py").is_file():
        return {"available": False, "reason": "no branch audit tool in this project"}
    from tools import cosmos_branch_audit as ba

    # Bounded fetch timeout so a slow/offline network cannot meaningfully
    # delay session start; a failed fetch still reports from local refs.
    report = ba.branch_audit_report(root, do_fetch=True, fetch_timeout=15)
    return report


def enforcement_facts(root: Path) -> dict[str, Any]:
    settings = root / ".claude" / "settings.local.json"
    installed = {}
    if settings.is_file():
        try:
            hooks = json.loads(settings.read_text(encoding="utf-8") or "{}").get("hooks") or {}
        except (OSError, json.JSONDecodeError):
            hooks = {}
        for event_name, groups in hooks.items():
            for group in groups or []:
                for hook in group.get("hooks") or []:
                    command = str(hook.get("command", ""))
                    match = re.search(r"guard/([^/\"]+)/cosmos_guard\.py", command)
                    if "cosmos_guard.py" in command:
                        installed[event_name] = match.group(1) if match else "unversioned"
    # R6: a session is "governed" when the harness has enforcement (guard) hooks;
    # otherwise it is context-governed-only and must be visible/attributable.
    return {"guard_hooks": installed, "governed": bool(installed)}


UNGOVERNED_LEDGER_RELATIVE = Path(".cosmos") / "sessions" / "ungoverned-sessions.jsonl"


def record_ungoverned_session(root: Path, harness: str | None, session_id: str | None) -> None:
    """R6: append a visible, attributable record when a session runs in a harness
    without enforcement hooks. Best-effort; never raises into the hook."""
    path = root / UNGOVERNED_LEDGER_RELATIVE
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"schema": "cosmos.ungoverned-session/1", "at": _utc_now(),
              "harness": harness or "unknown", "session_id": session_id or "unknown",
              "note": "harness has no enforcement (guard) hooks; session is context-governed-only"}
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n")


def _safe(name: str, function, root: Path) -> dict[str, Any]:
    try:
        return function(root)
    except Exception as exc:  # each section degrades visibly on its own
        return {"error": f"{name} unavailable: {type(exc).__name__}: {exc}"}


def session_facts(root: Path, session_id: str | None = None) -> dict[str, Any]:
    from tools import cosmos_session_lifecycle as lifecycle

    return lifecycle.analyse(root, current_session_id=session_id)


def capability_facts(root: Path) -> dict[str, Any]:
    """Live capability register summary (D8 / EXECUTION-PROTOCOL §19).

    Reads the LAST persisted snapshot only — it must NOT run the probes inline:
    ``probe_world_binding`` calls ``binding()`` which calls this module's
    ``collect()``, so probing here would recurse infinitely and would also be too
    slow for SessionStart. The snapshot is refreshed out-of-band by ``cosmos
    health`` (on demand), the post-commit hook, and CI (CAS-7). Here we surface
    the last known state and its age so a cold/regressed capability is visible
    unprompted; a missing/stale snapshot tells the agent to refresh.
    """
    from tools import cosmos_capability_health as H

    snap = root / H.SNAPSHOT_RELATIVE
    if not snap.is_file():
        return {"stale": True, "reason": "no snapshot yet — run `cosmos health` to build the register"}
    try:
        data = json.loads(snap.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"stale": True, "reason": f"snapshot unreadable ({type(exc).__name__})"}
    generated = data.get("generated_at", "")
    head_snapshot = (data.get("head") or "")[:12]
    head_now = _git(root, "rev-parse", "HEAD").stdout.strip()[:12]
    capabilities = data.get("capabilities") or []
    # LC1.20/L5: DEGRADED is not an "attention" status (attention = NOT_CONNECTED /
    # ERROR / UNKNOWN), so without this list a working-but-impaired capability is
    # invisible in every binding render. Surface it alongside the attention list.
    degraded = [c.get("id") for c in capabilities
                if isinstance(c, dict) and c.get("status") == "DEGRADED" and c.get("id")]
    return {
        "summary": data.get("summary", {}),
        "attention": data.get("attention", []),
        "degraded": degraded,
        "generated_at": generated,
        "snapshot_head": head_snapshot,
        "stale_vs_head": bool(head_snapshot and head_now and head_snapshot != head_now),
    }


def _safe_next_brief(root: Path) -> str | None:
    if not (root / "docs" / "backlog.json").is_file():
        return None
    try:
        from tools import cosmos_next as nxt

        generated = nxt.generated_current_task(root)
        return generated.get("brief") if generated else None
    except (OSError, ValueError, RuntimeError):
        return None


def merge_policy_facts(root: Path) -> dict[str, Any]:
    """The repository's merge protocol (X-162), with the one line an agent must follow."""
    policy = cosmos_policy.read_repo_policy(root)
    return {**policy, "directive": cosmos_policy.merge_policy_directive(policy)}


def collect(root: Path, session_id: str | None = None) -> dict[str, Any]:
    return {
        "world": _safe("world", world_facts, root),
        "task": _safe("current task", current_task_facts, root),
        "next_brief": _safe_next_brief(root),
        "tree": _safe("working tree", working_tree_facts, root),
        "merge_policy": _safe("merge policy", merge_policy_facts, root),
        "obligations": _safe("obligations", obligation_facts, root),
        "decisions": _safe("decisions", decision_facts, root),
        "enforcement": _safe("enforcement", enforcement_facts, root),
        "capabilities": _safe("capabilities", capability_facts, root),
        "forge_protection": _safe("forge protection", forge_protection_facts, root),
        "sessions": _safe("previous sessions", lambda r: session_facts(r, session_id), root),
        "landing_board": _safe("landing board", landing_board_facts, root),
        "branch_audit": _safe("branch audit", branch_audit_facts, root),
    }


# --------------------------------------------------------------------------- universal binding envelope (LC1.20)


def _head_trailer(root: Path, name: str) -> str | None:
    """One ``Name: value`` trailer from HEAD's commit message, or None."""
    body = _git(root, "log", "-1", "--format=%B").stdout
    match = re.search(rf"^{re.escape(name)}:\s*(\S+)", body, re.IGNORECASE | re.MULTILINE)
    return match.group(1) if match else None


def active_plan_facts(root: Path) -> dict[str, Any]:
    """The governed programme plan (LC0.5/LC1.20), read-only.

    Primary source: ``scope-freeze.json`` ``programme_plans`` corroborated by an
    ATTESTED decision (the authority derivation). Fallback: HEAD's ``Plan:``
    trailer, so a checkout whose governance is absent still binds honestly.
    """
    designated, established, evidence, source = None, False, [], None
    try:
        from tools import cosmos_plan_census as census

        derived = census.derive_active_authority(root)
        designated = derived.get("designated")
        established = bool(derived.get("established"))
        evidence = list(derived.get("evidence") or [])
        if designated:
            source = "attested-authority"
    except Exception as exc:  # a missing/unloadable census must not block binding
        evidence = [f"authority derivation unavailable: {type(exc).__name__}: {exc}"]
    if not designated:
        trailer = _head_trailer(root, "Plan")
        if trailer:
            designated, source = trailer, "head-trailer"
    return {"path": designated, "established": established, "source": source, "evidence": evidence[:5]}


def work_unit_facts(root: Path) -> dict[str, Any]:
    """HEAD's ``Work-Unit:`` trailer — the unit the current HEAD advances."""
    unit = _head_trailer(root, "Work-Unit")
    return {"id": unit, "source": "HEAD trailer" if unit else None}


def envelope_work_unit(root: Path) -> str | None:
    """The active work-unit id, or None. Never raises (used on identity paths)."""
    try:
        return work_unit_facts(Path(root)).get("id")
    except Exception:
        return None


def obligation_summary(root: Path) -> dict[str, Any]:
    """Read-only obligation summary for the envelope (never syncs the ledger)."""
    if not (root / "governance" / "obligations" / "sources.json").is_file():
        return {"available": False, "reason": "no obligation registry in this project"}
    from tools import cosmos_obligations as obl

    summary = obl.status(root)
    registry = obl.load_registry(root)
    active = sorted(o.obligation_id for o in registry.values()
                    if o.state in (obl.IN_PROGRESS, obl.WAITING_OPERATOR))
    return {"available": True, "unresolved": summary["unresolved"],
            "by_state": summary["by_state"], "total": summary["total"],
            "ledger_in_sync": summary["ledger_in_sync"],
            "pending_sync_events": summary["pending_sync_events"],
            "active_ids": active[:MAX_LISTED * 2], "active_count": len(active)}


def decisions_summary(root: Path) -> dict[str, Any]:
    """Read-only pending-decision summary for the envelope."""
    facts = decision_facts(root)
    return {"available": True, "pending_overrides": facts["pending_overrides"],
            "unattested": len(facts["unattested_decisions"]),
            "unattested_decisions": facts["unattested_decisions"][:MAX_LISTED]}


def health_summary(root: Path) -> dict[str, Any]:
    """Last persisted capability-register snapshot (no probes run here)."""
    caps = capability_facts(root)
    if not caps.get("summary"):
        return {"available": False, "reason": caps.get("reason", "capability register not built"),
                "generated_at": caps.get("generated_at")}
    return {"available": True, "summary": caps["summary"], "attention": caps.get("attention", []),
            "degraded": caps.get("degraded", []),
            "generated_at": caps.get("generated_at"), "stale_vs_head": bool(caps.get("stale_vs_head"))}


def binding_envelope(root: Path, *, adapter_id: str = "adhoc",
                      identity: dict[str, Any] | None = None) -> dict[str, Any]:
    """Project the canonical binding envelope for ``adapter_id``. Never raises.

    See the module docstring for the exact, normative dict shape. Read-only:
    no ledger sync, no network, no background spawns — safe to call at any
    frequency from any adapter. A section that fails is reported in
    ``errors`` with a null/absent value instead of being invented.

    W1.03: ``identity`` is the caller's real endpoint/session/harness identity
    (built by ``tools.cosmos_identity.build_identity`` from material the
    harness supplied). It rides along as an explicit, machine-readable block
    with its admission verdict, so the endpoint is identifiable by machine
    without a second store: the envelope remains the projection of the same
    live facts, and identity is not authoritative anywhere else. Identity the
    caller could not establish stays visibly missing (``status``
    NOT-ADMITTED with machine-readable reasons) and is never defaulted to
    "unknown".
    """
    errors: list[dict[str, str]] = []

    def section(name: str, function) -> Any:
        try:
            value = function(root)
        except Exception as exc:
            errors.append({"section": name, "error": f"{type(exc).__name__}: {exc}"})
            value = {"error": f"{name} unavailable: {type(exc).__name__}: {exc}"}
        return value

    generated_at = _utc_now()
    world = section("world", world_facts)
    tree = section("tree", working_tree_facts)
    task = section("task", current_task_facts)
    policy = section("merge_policy", merge_policy_facts)
    plan = section("active_plan", active_plan_facts)
    unit = section("work_unit", work_unit_facts)
    obligations = section("obligations", obligation_summary)
    decisions = section("decisions", decisions_summary)
    health = section("health", health_summary)

    try:
        from tools import cosmos_obligations as obl

        active_wave = obl.active_wave(root) if (root / "governance" / "obligations" / "sources.json").is_file() else None
    except Exception as exc:
        active_wave = None
        errors.append({"section": "active_wave", "error": f"{type(exc).__name__}: {exc}"})

    # Git facts are only real inside a working tree: outside one, `git` fails
    # with empty output, and reporting "clean" for a directory that is not a
    # repository would be an invented fact. Degrade to null + an error entry.
    git_ok = _git(root, "rev-parse", "--is-inside-work-tree").returncode == 0
    if not git_ok:
        errors.append({"section": "workspace", "error": "not a git working tree — head/branch/dirty unknown"})

    tree_ok = "error" not in tree
    world_ok = "error" not in world
    health_stale = (not health.get("available")) or bool(health.get("stale_vs_head"))
    world_stale = bool(world.get("stale")) if world_ok else True
    freshness_reasons = []
    if not world_ok:
        freshness_reasons.append("world_unreadable")
    elif world_stale:
        freshness_reasons.append("world_graph_stale_vs_head")
    if not health.get("available"):
        freshness_reasons.append("health_snapshot_missing")
    elif health.get("stale_vs_head"):
        freshness_reasons.append("health_snapshot_stale_vs_head")

    known = tree_ok and git_ok and tree.get("uncommitted") is not None
    return {
        "schema": BINDING_ENVELOPE_SCHEMA,
        "adapter_id": str(adapter_id),
        "generated_at": generated_at,
        "world_id": (world.get("environment") if world.get("bound") else None) if world_ok else None,
        "head_sha": (world.get("head") or None) if (world_ok and git_ok) else None,
        "branch": (tree.get("branch") or None) if (tree_ok and git_ok) else None,
        "dirty": bool(tree.get("uncommitted")) if known else None,
        "active_plan": plan.get("path") if "error" not in plan else None,
        "active_wave": active_wave,
        "merge_policy": policy,
        "work_unit": unit.get("id") if "error" not in unit else None,
        "obligations_summary": obligations if "error" not in obligations else {"available": False, "reason": obligations.get("error")},
        "decisions_summary": decisions if "error" not in decisions else {"available": False, "reason": decisions.get("error")},
        "health_summary": health,
        "freshness": {
            "generated_at": generated_at,
            "ttl_seconds": BINDING_ENVELOPE_TTL_SECONDS,
            "world_graph_stale": world_stale,
            "health_stale": health_stale,
            "stale": bool(freshness_reasons),
            "reasons": freshness_reasons,
        },
        "current_task": task if "error" not in task else {"objective": None, "declared": False, "source": None, "conflicts": []},
        "workspace": {
            "root": str(root),
            "uncommitted": tree.get("uncommitted") if known else None,
            "oldest_change_age": tree.get("oldest_change_age") if known else None,
            "upstream": tree.get("upstream") if known else None,
            "unpushed": tree.get("unpushed") if known else None,
        },
        # W1.03 endpoint/session/harness identity, plus its admission verdict.
        # "identity_available": False is the honest state for a caller with no
        # real identity — it is never filled with "unknown".
        "identity": identity,
        "identity_available": identity is not None,
        "identity_status": (identity_status(identity) if identity is not None
                            else "NOT-ADMITTED"),
        "identity_admission": (identity_admit(identity) if identity is not None
                               else {"admitted": False, "reasons": ["no-identity-supplied"]}),
        "errors": errors,
    }


def render_envelope(envelope: dict[str, Any]) -> str:
    """Compact, adapter-neutral rendering of an envelope (no HTML/JSON markup)."""
    lines = [f"== Cosmos binding (projected for {envelope.get('adapter_id') or 'adhoc'} at {envelope.get('generated_at')}) =="]
    world_id = envelope.get("world_id")
    freshness = envelope.get("freshness") or {}
    short_head = (envelope.get("head_sha") or "")[:12]
    lines.append(f"World: {world_id or 'UNBOUND'} · HEAD {short_head or 'none'} · "
                 f"{'World graph STALE vs HEAD' if freshness.get('world_graph_stale') else 'World graph current'}")
    workspace = envelope.get("workspace") or {}
    if workspace.get("uncommitted") is None:
        lines.append(f"Workspace: {envelope.get('branch') or '?'} (state unreadable)")
    else:
        unpushed = workspace.get("unpushed")
        pushed = f"{unpushed} unpushed commit(s) vs {workspace['upstream']}" if workspace.get("upstream") else "no upstream"
        lines.append(f"Workspace: branch {envelope.get('branch') or '?'} · "
                     f"{'dirty' if envelope.get('dirty') else 'clean'} ({workspace['uncommitted']} uncommitted path(s)) · {pushed}")
    plan = envelope.get("active_plan")
    wave = envelope.get("active_wave")
    unit = envelope.get("work_unit")
    lines.append(f"Programme: plan {plan or 'UNDECLARED'} · wave {wave or 'unknown'} · work unit {unit or 'unknown'}")
    policy = envelope.get("merge_policy") or {}
    if isinstance(policy, dict) and "error" not in policy:
        lines.append(policy.get("directive") or cosmos_policy.merge_policy_directive(policy))
    task = envelope.get("current_task") or {}
    if task.get("objective"):
        lines.append("Current task: " + task["objective"] + (f"  [{task['source']}]" if task.get("source") else ""))
    obligations = envelope.get("obligations_summary") or {}
    if obligations.get("available"):
        states = obligations.get("by_state") or {}
        lines.append(f"Obligations: {obligations.get('unresolved', 0)} unresolved · "
                     + " · ".join(f"{count} {state}" for state, count in sorted(states.items()) if count)
                     + ("" if obligations.get("ledger_in_sync") else
                        f" · LEDGER BEHIND SOURCES ({obligations.get('pending_sync_events', 0)} events)"))
        if obligations.get("active_ids"):
            lines.append("  Active: " + ", ".join(obligations["active_ids"][:MAX_LISTED]))
    else:
        lines.append(f"Obligations: {obligations.get('reason', 'unavailable')}")
    decisions = envelope.get("decisions_summary") or {}
    if decisions.get("available"):
        overrides = ("override gate not present" if decisions.get("pending_overrides") is None
                     else f"{decisions.get('pending_overrides')} override proposal(s) awaiting the operator")
        lines.append(f"Pending decisions: {overrides} · {decisions.get('unattested', 0)} decision record(s) not attested")
    health = envelope.get("health_summary") or {}
    if health.get("available"):
        summary = health.get("summary") or {}
        line = (f"Capabilities: {summary.get('WORKING', 0)} working · {summary.get('DEGRADED', 0)} degraded · "
                f"{summary.get('NOT_CONNECTED', 0)} not-connected")
        if health.get("stale_vs_head"):
            line += " · SNAPSHOT STALE vs HEAD"
        if health.get("attention"):
            line += " · needs attention: " + ", ".join(health["attention"][:MAX_LISTED])
        if health.get("degraded"):
            line += " · degraded: " + ", ".join(health["degraded"][:MAX_LISTED])
        lines.append(line)
    else:
        lines.append(f"Capabilities: {health.get('reason', 'register not built')}")
    if freshness.get("stale"):
        lines.append("Freshness: STALE (" + ", ".join(freshness.get("reasons") or ["unknown"]) + ") — re-bind before acting")
    else:
        lines.append(f"Freshness: current (re-project within {freshness.get('ttl_seconds', BINDING_ENVELOPE_TTL_SECONDS)}s)")
    for error in envelope.get("errors") or []:
        lines.append(f"  Section {error.get('section')} failed: {error.get('error')}")
    lines.append("Rules: agents never certify their own work; obligations close only by verified check receipt or "
                 "attested decision; if any of this is unfamiliar, re-bind (`python tools/cosmos_session_start.py brief`, "
                 "or the `cosmos_bind_context` MCP tool) before acting.")
    return "\n".join(lines)


def bind(adapter_id: str, root: Path, *, identity: dict[str, Any] | None = None) -> dict[str, Any]:
    """The canonical binding projection for one adapter family (LC1.20).

    Adapter families implement their own ``bind(adapter_id, root)`` entry point
    by delegating here, so every harness consumes one contract instead of
    re-deriving World/HEAD/plan/wave/obligation facts itself::

        {"adapter_id": str, "schema": "cosmos.binding-envelope/1",
         "generated_at": str, "envelope": {...}, "text": str}

    W1.03: ``identity`` is the caller's real endpoint/session/harness identity.
    It is threaded into the envelope as an explicit machine-readable block with
    its admission verdict; it does not replace, duplicate or outrank any World
    fact, and it is never invented here.

    Never raises: an unreadable section is reported inside the envelope.
    """
    envelope = binding_envelope(root, adapter_id=adapter_id, identity=identity)
    return {"adapter_id": str(adapter_id), "schema": BINDING_ENVELOPE_SCHEMA,
            "generated_at": envelope.get("generated_at"), "envelope": envelope,
            "text": render_envelope(envelope)}


# --------------------------------------------------------------------------- rendering


def render(facts: dict[str, Any], source: str = "manual") -> str:
    lines = [f"== Cosmos session binding (injected automatically at SessionStart: {source}) =="]
    world = facts["world"]
    if "error" in world:
        lines.append(f"World: {world['error']}")
    else:
        refresh = world.get("refresh")
        freshness = "World graph current"
        if world["stale"]:
            freshness = "World graph STALE vs HEAD" + (f" ({refresh})" if refresh else " (refresh with the navigator)")
        lines.append(f"World: {world['environment']}{'' if world['bound'] else ' (UNBOUND)'} · HEAD {world['head'][:12] or 'none'} · {freshness}")
    policy = facts.get("merge_policy")
    if isinstance(policy, dict) and "error" not in policy:
        lines.append(policy.get("directive") or cosmos_policy.merge_policy_directive(policy))
    elif isinstance(policy, dict):
        lines.append(f"Merge policy: unavailable ({policy['error']})")
    task = facts["task"]
    if "error" in task:
        lines.append(f"Current task: {task['error']}")
    else:
        lines.append(f"Current task: {task['objective']}" + (f"  [{task['source']}]" if task["source"] else ""))
        if facts.get("next_brief"):
            lines.append(facts["next_brief"])
        if task["conflicts"]:
            lines.append(f"  Conflicting current-task declarations ({len(task['conflicts'])}): " + ", ".join(task["conflicts"][:MAX_LISTED]))
    tree = facts["tree"]
    if "error" in tree:
        lines.append(f"Working tree: {tree['error']}")
    else:
        pushed = (f"{tree['unpushed']} unpushed commit(s) vs {tree['upstream']}" if tree["upstream"]
                  else "no upstream (nothing pushed)")
        oldest = f" (oldest change {tree['oldest_change_age']} old)" if tree["oldest_change_age"] else ""
        lines.append(f"Working tree: branch {tree['branch']} · {tree['uncommitted']} uncommitted path(s){oldest} · {pushed}")
    obligations = facts["obligations"]
    if "error" in obligations:
        lines.append(f"Obligations: {obligations['error']}")
    elif not obligations.get("available"):
        lines.append(f"Obligations: {obligations.get('reason')}")
    else:
        states = obligations["by_state"]
        lines.append(
            f"Obligations: {obligations['unresolved']} unresolved — {states['OPEN']} open · {states['IN_PROGRESS']} in progress · "
            f"{states['WAITING_OPERATOR']} waiting on operator · {states['CLAIMED_UNCERTIFIED']} claimed done but uncertified · "
            f"{states['CERTIFIED']} certified" + ("" if obligations["ledger_in_sync"] else
                                                   f" · LEDGER BEHIND SOURCES ({obligations['pending_sync_events']} events; run tools/cosmos_obligations.py sync)")
        )
        for item in obligations["active"][:MAX_LISTED]:
            lines.append(f"  - {item['state']}: {item['id']} — {item['statement'][:140]}" + (" [source line gone: close by attested decision]" if item.get('source_missing') else ""))
        if len(obligations["active"]) > MAX_LISTED:
            lines.append(f"  … {len(obligations['active']) - MAX_LISTED} more (tools/cosmos_obligations.py list)")
    decisions = facts["decisions"]
    if "error" in decisions:
        lines.append(f"Decisions: {decisions['error']}")
    else:
        overrides = "override gate not present" if decisions["pending_overrides"] is None else f"{decisions['pending_overrides']} override proposal(s) awaiting the operator"
        lines.append(f"Pending decisions: {overrides} · "
                     f"{len(decisions['unattested_decisions'])} decision record(s) not attested")
    sessions = facts.get("sessions") or {}
    if "error" in sessions:
        lines.append(f"Previous sessions: {sessions['error']}")
    elif sessions:
        from tools import cosmos_session_lifecycle as lifecycle

        lines.extend(lifecycle.render(sessions))
    enforcement = facts["enforcement"]
    if "error" in enforcement:
        lines.append(f"Enforcement: {enforcement['error']}")
    elif enforcement["guard_hooks"]:
        lines.append("Enforcement: guard hooks installed (" + ", ".join(f"{k} {v}" for k, v in sorted(enforcement["guard_hooks"].items())) + "); tamper-evident, not tamper-resistant")
    else:
        lines.append("Enforcement: guard hooks NOT installed in this project (python tools/cosmos_guard.py install <project>)")
    # R6: flag context-governed-only (ungoverned) sessions explicitly.
    if "error" not in enforcement and not enforcement.get("governed"):
        lines.append("  Session governance: CONTEXT-GOVERNED-ONLY — this harness has no enforcement hooks; "
                     "the session is recorded for attribution (git hooks + CI still gate committed/pushed work).")
    # Live capability register (D8 / EXECUTION-PROTOCOL §19): surface which
    # capabilities are actually working, unprompted, and flag any regression.
    caps = facts.get("capabilities") or {}
    if "error" in caps:
        lines.append(f"Capabilities: {caps['error']}")
    elif caps.get("stale") and not caps.get("summary"):
        lines.append(f"Capabilities: {caps.get('reason', 'register not built')} (run `cosmos health`)")
    elif caps.get("summary"):
        s = caps["summary"]
        stale = " · SNAPSHOT STALE vs HEAD (run `cosmos health`)" if caps.get("stale_vs_head") else ""
        line = (f"Capabilities: {s.get('WORKING', 0)} working · {s.get('DEGRADED', 0)} degraded · "
                f"{s.get('NOT_CONNECTED', 0)} not-connected · {s.get('DISABLED', 0)} disabled"
                f"{' · ' + str(s['ERROR']) + ' error' if s.get('ERROR') else ''}"
                f"{' · ' + str(s['UNKNOWN']) + ' unknown' if s.get('UNKNOWN') else ''}"
                f" (cosmos health){stale}")
        lines.append(line)
        if caps.get("attention"):
            lines.append("  Needs attention: " + ", ".join(caps["attention"][:MAX_LISTED]))
        if caps.get("degraded"):
            lines.append("  Degraded (up but impaired): " + ", ".join(caps["degraded"][:MAX_LISTED]))
    cap_refresh = facts.get("capability_refresh")
    if cap_refresh:
        lines.append(f"Capability register refresh at SessionStart: {cap_refresh}")
    # Forge protection observe-and-alarm: surface drift; Cosmos observes only.
    forge = facts.get("forge_protection") or {}
    if "error" in forge:
        lines.append(f"Forge protection: {forge['error']}")
    elif forge.get("available") and forge.get("line"):
        lines.append(forge["line"])
    if facts.get("serving"):
        lines.append(f"Serving plane: {facts['serving']} (hooks and MCP run merged main)")
    landing = facts.get("landing_board") or {}
    if "error" in landing:
        lines.append(f"Landing board: {landing['error']}")
    elif not landing.get("available"):
        lines.append(f"Landing board: {landing.get('reason')}")
    else:
        from tools import cosmos_landing_board as lb

        lines.extend(lb.render_board(landing["board"]))
    branch_audit = facts.get("branch_audit") or {}
    if "error" in branch_audit:
        lines.append(f"Branch audit: {branch_audit['error']}")
    elif branch_audit.get("available"):
        from tools import cosmos_branch_audit as ba

        lines.append(ba.render_summary(branch_audit))
    lines.append("Rules: agents never certify their own work — obligations close only by verified check receipt or attested decision; "
                 "commit each verified task with a Work-Unit trailer; PROCEED overrides only by the operator at a terminal.")
    return "\n".join(lines)


# --------------------------------------------------------------------------- hook


def record_event(root: Path, event: dict[str, Any]) -> None:
    path = root / EVENTS_RELATIVE
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(event, sort_keys=True, ensure_ascii=False) + "\n")


# ----------------------------------------------------------------- trigger records (LC1.33 G3)


def trigger_record_path(root: Path, capability: str) -> Path:
    """Where one capability's append-only firing records live."""
    return Path(root) / TRIGGERS_RELATIVE / f"{capability}.jsonl"


def record_trigger(root: Path, capability: str, trigger: str, result: str, *, source: str,
                   event: str | None = None, session_id: Any = None,
                   detail: dict[str, Any] | None = None,
                   identity: dict[str, Any] | None = None,
                   observe_git: bool = False,
                   fs_context: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Append one machine-matched auto-trigger firing record (LC1.33 G3).

    ``.cosmos/triggers/<capability>.jsonl`` gains exactly one JSON line::

        {"schema": "cosmos.trigger-record/1", "capability": "...",
         "trigger": "hook:SessionStart", "head_sha": "<40-hex HEAD at fire
         time>", "ts": "<UTC ISO-8601>", "result": "...", "source": "<write-site>",
         ...}

    ``capability`` is the commissioned register id, ``trigger`` the real
    trigger kind (the harness hook event), ``result`` the observed outcome
    (positive results are stable lowercase verdicts a verifier can match on;
    failures are recorded as their own result, never omitted).

    W1.03 identity plumbing: a caller that knows which real endpoint/session
    consumed the binding passes ``identity`` (built by
    ``tools.cosmos_identity.build_identity``). The block is recorded verbatim
    and admission is evaluated with the single production validator, so a
    record carrying null/absent identity stays visibly NOT-ADMITTED instead of
    masquerading as proven. The v1 schema string is unchanged, so historical
    records remain comparable and are classified STALE-FOR-IDENTITY by the
    validator rather than by rewriting them.

    Best-effort by construction: a firing record that cannot be appended must
    never break the hook that fired, so every failure returns ``None`` and
    raises nothing. Only HEAD is read (no network, no probes; one local
    ``git rev-parse`` spawn).

    P0-03 (DEC-2026-1006-01 K.4): ``observe_git`` is opt-in and OFF by
    default -- every existing caller is byte/behaviourally identical. Only the
    filesystem-watcher ``_lc123_record`` path passes ``observe_git=True`` so
    the capture-path git subprocess becomes durably attributable as
    correlation (START + terminal rows sharing one operation_id, plus the
    sanitized ``fs_context`` correlation identity). ``fs_context`` carries the
    real event identity (action, repo-relative path, mtime_ns,
    correlation_id) that links the git observation to the filesystem event
    that triggered it.
    """
    try:
        root = Path(root)
        if observe_git:
            head = _git_observed(
                root, "rev-parse", "HEAD", purpose="trigger-head",
                fs_context=fs_context,
            ).stdout.strip().lower()
        else:
            head = _git(root, "rev-parse", "HEAD").stdout.strip().lower()
        entry: dict[str, Any] = {
            "schema": TRIGGER_RECORD_SCHEMA,
            "capability": str(capability),
            "trigger": str(trigger),
            "head_sha": head if re.fullmatch(r"[0-9a-f]{40}", head) else None,
            "ts": _utc_now(),
            "result": str(result),
            "source": str(source),
        }
        if event is not None:
            entry["event"] = str(event)
        if session_id is not None:
            entry["session_id"] = str(session_id)
        if detail:
            entry["detail"] = detail
        if identity is not None:
            verdict = identity_admit(identity)
            entry["identity"] = identity
            entry["identity_admission"] = {
                "admitted": verdict["admitted"],
                "reasons": verdict["reasons"],
                "status": identity_status(identity),
            }
        path = trigger_record_path(root, capability)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")
        return entry
    except Exception as exc:
        # P0-03: the blanket swallow is now durably attributable -- record WHY
        # no firing row was produced, then keep the original contract exactly:
        # None, no raise, best-effort. The git_operation_id is embedded ONLY
        # when the most recent observed git operation's error_class matches
        # the caught exception (a direct factual match, not timestamp
        # inference); otherwise the git reference is omitted.
        try:
            with _GIT_SPAWN_LOCK:
                git_op = dict(_GIT_OP) if _GIT_OP else {}
            evidence: dict[str, Any] = {
                "error_class": type(exc).__name__,
                "error": str(exc),
                "capability": str(capability),
                "trigger": str(trigger),
            }
            if (git_op.get("error_class") == type(exc).__name__
                    and git_op.get("operation_id")):
                evidence["git_operation_id"] = git_op["operation_id"]
            from tools import cosmos_daemon_supervisor as _sup
            _sup.append_observed(
                root,
                kind=_sup.ALERT_CAPTURE_PUBLISH_FAILED,
                stage="trigger-record",
                detail=(f"trigger record for {capability}/{trigger} swallowed: "
                        f"{type(exc).__name__}: {exc} (attribution record)"),
                source="session-start",
                evidence=evidence,
            )
        except Exception:  # noqa: BLE001 - attribution is best-effort by design
            pass
        return None


def start_background_refresh(root: Path) -> str:
    """Start one detached World refresh; concurrent session starts never stack refreshes."""
    script = Path(__file__).resolve().parent / "cosmos_developer_world.py"
    if not script.is_file():
        return "background refresh unavailable: navigator script missing"
    lock = root / REFRESH_LOCK_RELATIVE
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        if time.time() - lock.stat().st_mtime < REFRESH_LOCK_SECONDS:
            return "background refresh already running"
    except OSError:
        pass
    lock.write_text(_utc_now() + "\n", encoding="utf-8")
    log = root / REFRESH_LOG_RELATIVE
    log.parent.mkdir(parents=True, exist_ok=True)
    flags = bg.windowless_flags(detached=True)
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(f"{_utc_now()} session-start refresh\n")
        handle.flush()
        _spawn_detached([sys.executable, str(script), str(root), "current"], handle, root, flags)
    return "background refresh started"


SERVING_LOCK_SECONDS = 600


def serving_state(home: Path | None = None) -> dict[str, Any] | None:
    """The serving plane state when this hook runs from the installed serving worktree (P0.2)."""
    base = (home or Path.home()) / ".cosmos" / "serving"
    state_path = base / "state.json"
    if not state_path.is_file():
        return None
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    worktree = Path(str(state.get("worktree") or ""))
    try:
        Path(__file__).resolve().relative_to(worktree.resolve())
    except (ValueError, OSError):
        return None  # running from a development checkout: never self-update it
    return state


def start_serving_update(root: Path, home: Path | None = None) -> str | None:
    """Start one detached serving-plane update so merges to main reach every session automatically.

    The update fetches origin, health-checks the new main and rolls back on failure
    (tools/cosmos_serving.py). A lock prevents concurrent session starts from stacking updates.
    """
    state = serving_state(home)
    if state is None:
        return None
    script = Path(__file__).resolve().parent / "cosmos_serving.py"
    if not script.is_file():
        return "serving update unavailable: cosmos_serving.py missing in serving copy"
    base = (home or Path.home()) / ".cosmos" / "serving"
    lock = base / "update.lock"
    try:
        if time.time() - lock.stat().st_mtime < SERVING_LOCK_SECONDS:
            return f"serving copy {str(state.get('commit'))[:12]}; update already running"
    except OSError:
        pass
    lock.write_text(_utc_now() + "\n", encoding="utf-8")
    flags = bg.windowless_flags(detached=True)
    with open(base / "update.log", "a", encoding="utf-8") as handle:
        handle.write(f"{_utc_now()} session-start serving update\n")
        handle.flush()
        _spawn_detached([sys.executable, str(script), "update", "--project", str(root)], handle, root, flags)
    return f"serving copy {str(state.get('commit'))[:12]}; update check started"


CAPABILITY_HEALTH_TOOL = "cosmos_capability_health.py"
CAPABILITY_REFRESH_TRIGGER = "session-start"


def _supports_async_refresh(script: Path) -> bool:
    """True when the health tool exposes LC1.18's ``--refresh-async`` flag.

    Read from the file instead of asking the child (``--help`` would cost a
    subprocess every session start), so a build where the flag has not landed
    yet skips cleanly instead of writing argparse noise on every session.
    """
    try:
        return "--refresh-async" in script.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False


def start_capability_refresh(root: Path) -> str:
    """Kick ONE detached capability-register refresh at SessionStart (§19 / L5).

    ``docs/EXECUTION-PROTOCOL.md`` §19 claims the register "refreshes at
    SessionStart, on every commit, and in CI". The commit and CI clauses are
    the health tool's post-commit trigger and the ``cosmos-enforce.yml``
    liveness gate; this is the SessionStart clause. It must not run probes
    inline — ``capability_facts`` reads the last snapshot on purpose (probing
    inline would recurse through this module and stall the hook), so the refresh
    is kicked out-of-band exactly like the proven post-commit trigger:

        python tools/cosmos_capability_health.py --root <root> \\
            --refresh-async --trigger session-start

    Detached child, bounded, non-fatal: SessionStart still exits 0 whatever
    happens here, the child's stderr lands in ``.cosmos/health/
    session-start-refresh-async.out``, and every outcome (spawned / skipped /
    failed) is returned for the session event so it is evidence, not a claim.
    """
    script = Path(__file__).resolve().parent / CAPABILITY_HEALTH_TOOL
    if not script.is_file():
        return "unavailable: capability health tool missing"
    if not _supports_async_refresh(script):
        return "skipped: --refresh-async absent in this build (LC1.18 flag not present)"
    log_dir = root / ".cosmos" / "health"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        out = log_dir / "session-start-refresh-async.out"
        flags = bg.windowless_flags(detached=True)
        argv = [sys.executable, str(script), "--root", str(root),
                "--refresh-async", "--trigger", CAPABILITY_REFRESH_TRIGGER]
        with open(out, "ab") as handle:
            _spawn_detached(argv, handle, root, flags)
    except Exception as exc:  # a refresh that cannot start must never block a session
        return f"spawn failed: {type(exc).__name__}: {exc}"
    return f"refresh spawned (trigger {CAPABILITY_REFRESH_TRIGGER})"


def _spawn_detached(argv: list[str], log_handle: Any, root: Path, flags: int) -> None:
    # W3.04: detached roots get no console at all, and they mark their own
    # environment so every git/cmd/node descendant is windowless too. The
    # policy is merged as a mapping so the caller-supplied creation flags and
    # the contract can never collide as duplicate keyword arguments.
    kwargs: dict[str, Any] = {
        "stdout": subprocess.DEVNULL, "stderr": log_handle, "stdin": subprocess.DEVNULL,
        "cwd": str(root), "creationflags": flags, "close_fds": True,
    }
    kwargs.update(bg.spawn_kwargs(background=True, detached=True))
    subprocess.Popen(argv, **kwargs)


def handle_hook(root: Path, raw_input: str, *, refresh: bool = True) -> str:
    """Return the hook's stdout JSON. Never raises."""
    # W3.04: an autonomous SessionStart contains its whole subtree — every
    # git/child process below this process stays windowless.
    bg.enforce_containment()
    source = "startup"
    event: dict[str, Any] = {"schema": EVENT_SCHEMA, "at": _utc_now(), "event": "session_start", "harness": "claude-code"}
    try:
        payload = json.loads(raw_input or "{}")
        source = str(payload.get("source") or source)
        event.update({k: payload.get(k) for k in ("session_id", "source", "model", "transcript_path", "cwd") if payload.get(k) is not None})
    except (json.JSONDecodeError, AttributeError):
        event["input_error"] = "hook input was not valid JSON"
    try:
        facts = collect(root, event.get("session_id"))
        world = facts["world"]
        if refresh and "error" not in world and world["stale"]:
            try:
                world["refresh"] = start_background_refresh(root)
            except Exception as exc:
                world["refresh"] = f"background refresh failed: {type(exc).__name__}: {exc}"
            event["background_refresh"] = world["refresh"]
        serving = None
        cap_refresh = None
        if refresh:
            # LC1.23 (C5b handoff): install/supervise the watcher daemon on a real
            # session start. Import-guarded on purpose — the symbol lands with
            # LC1.23 and a build without it must not disturb the session path —
            # and the function owns its own test-process guard, so nothing is
            # duplicated here. Nothing may raise into SessionStart; the outcome
            # is recorded on the event instead of being asserted.
            try:
                # Single-line form is a checked contract: C3's wiring test
                # asserts this exact import, so keep it on one line.
                from tools.cosmos_daemon_supervisor import ensure_installed_on_session_start

                daemon_result = ensure_installed_on_session_start(root)
                event["daemon_install"] = (daemon_result if isinstance(daemon_result, str)
                                           else "ensured" if daemon_result is None
                                           else json.dumps(daemon_result, sort_keys=True)[:400])
            except ImportError as exc:
                event["daemon_install"] = f"symbol-absent: {exc.name or 'cosmos_daemon_supervisor'}"
            except Exception as exc:
                event["daemon_install"] = f"error: {type(exc).__name__}: {exc}"
            try:
                serving = start_serving_update(root)
            except Exception as exc:
                serving = f"serving update failed to start: {type(exc).__name__}: {exc}"
            event["serving"] = serving
            # §19/L5: the SessionStart clause of "refreshes at SessionStart,
            # on every commit, and in CI" — detached, non-fatal, recorded.
            try:
                cap_refresh = start_capability_refresh(root)
            except Exception as exc:
                cap_refresh = f"capability refresh failed to start: {type(exc).__name__}: {exc}"
            event["capability_refresh"] = cap_refresh
        renderable = dict(facts)
        if serving:
            renderable["serving"] = serving
        if cap_refresh:
            renderable["capability_refresh"] = cap_refresh
        context = render(renderable, source)
        enforcement = facts.get("enforcement") or {}
        governed = bool(enforcement.get("governed")) if "error" not in enforcement else None
        event.update({
            "head": world.get("head"), "current_task": facts["task"].get("objective"),
            "sections_failed": sorted(k for k, v in facts.items() if isinstance(v, dict) and "error" in v),
            "governed": governed,
            # W1.03: binding identity facts carried on the event so the firing
            # record's identity block can bind this consumption to the exact
            # World/task state it read (not just to a HEAD).
            #
            # Both come from AUTHORITATIVE live facts, never from remembered
            # state: the bound World is world_facts()["environment"] (there is
            # no "world_id" key -- reading one made every real SessionStart
            # identity carry world_id=None), and the Work-Unit is HEAD's
            # governed trailer, which is also what the binding envelope
            # projects (current_task_facts does NOT expose work_unit).
            "world_id": world.get("environment"),
            "work_unit": envelope_work_unit(root),
        })
        # R6: record ungoverned sessions to a visible ledger for attribution.
        if governed is False:
            try:
                record_ungoverned_session(root, event.get("harness"), event.get("session_id"))
                event["ungoverned_recorded"] = True
            except Exception as exc:
                event["ungoverned_record_error"] = f"{type(exc).__name__}: {exc}"
        try:
            from tools import cosmos_session_lifecycle as lifecycle

            if "error" not in facts["sessions"]:
                lifecycle.mark_reported(root, facts["sessions"], event.get("session_id"))
            if event.get("session_id"):
                lifecycle.save_baseline(root, str(event["session_id"]))
        except Exception as exc:
            context += f"\n(Cosmos could not record the session lifecycle baseline: {type(exc).__name__}: {exc})"
            event["lifecycle_error"] = f"{type(exc).__name__}: {exc}"
    except Exception as exc:
        context = (f"== Cosmos binding unavailable ({type(exc).__name__}: {exc}) ==\n"
                   "Cosmos could not bind this session. Treat World state as unknown; run "
                   "`powershell.exe -NoProfile -ExecutionPolicy Bypass -File .cosmos/cosmos-world.ps1 current`.")
        event["binding_error"] = f"{type(exc).__name__}: {exc}"
    try:
        record_event(root, event)
    except Exception as exc:
        context += f"\n(Cosmos could not record this session start: {type(exc).__name__}: {exc})"
    # Firing record for the SessionStart-binding capability (LC1.33 G3): the
    # hook path itself appends one machine-matched line per real firing.
    # W1.03: which real endpoint/session consumed this binding? Built only from
    # material the harness actually supplied (payload session_id + cwd); a
    # missing value stays None and the record is simply not admitted.
    identity = build_identity(
        harness="claude-code",
        session_id=event.get("session_id"),
        endpoint_directory=event.get("cwd") or event.get("transcript_path"),
        trigger_id="hook:SessionStart",
        head_sha=event.get("head"),
        work_unit=event.get("work_unit"),
        task=event.get("current_task"),
        world_id=event.get("world_id"),
    )
    record_trigger(
        root, TRIGGER_CAP_SESSION_START, "hook:SessionStart",
        "binding-unavailable" if event.get("binding_error") else "binding-projected",
        source="tools/cosmos_session_start.py handle_hook", event="SessionStart",
        session_id=event.get("session_id"), identity=identity,
        detail={k: v for k, v in {
            "payload_source": event.get("source"),
            "governed": event.get("governed"),
            "sections_failed": event.get("sections_failed") or None,
            "error": event.get("binding_error"),
        }.items() if v is not None},
    )
    try:
        resolved = receipts.resolve_identity(root, {
            "session_id": event.get("session_id"),
            "harness": event.get("harness"),
            "model": event.get("model"),
        })
        receipts.record_event(
            root, "context.bound",
            summary="SessionStart context bound" if not event.get("binding_error") else "SessionStart binding failed",
            session_id=event.get("session_id"),
            harness=resolved["harness"], model=resolved["model"],
            details={k: v for k, v in {
                "source": event.get("source"), "head": event.get("head"),
                "governed": event.get("governed"), "world_id": event.get("world_id"),
                "work_unit": event.get("work_unit"), "error": event.get("binding_error"),
            }.items() if v is not None},
        )
    except Exception:  # noqa: BLE001 - a receipt must never break SessionStart
        pass
    return json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}})


# --------------------------------------------------------------------------- per-turn continuity
#
# SessionStart binds ONCE per session (plus resume/clear/compact). A long session
# then runs many turns on conversation memory alone — and a mid-session agent
# switch, harness switch, or reconnect that does not re-fire SessionStart leaves
# the agent working from remembered (possibly drifted) context. The operator's
# rule is explicit: Cosmos must give agents their context *every time*, so they
# pick up from where they left off and never rely on memory. This UserPromptSubmit
# path re-injects a compact, live continuity anchor on every turn. It reads only
# cheap local facts (no network, no branch enumeration, no obligation sync, no
# background spawns) so it is safe to run on every prompt, and it never raises:
# a failure degrades to a one-line "re-bind" directive, never a blocked turn.


def _read_last_continuity(root: Path) -> dict[str, Any]:
    path = root / CONTINUITY_LAST_RELATIVE
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _write_last_continuity(root: Path, state: dict[str, Any]) -> None:
    path = root / CONTINUITY_LAST_RELATIVE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")


def continuity_anchor(root: Path, *, previous: dict[str, Any] | None = None) -> tuple[str, dict[str, Any]]:
    """A compact, live "where you are / what you were doing" anchor for one turn.

    Returns ``(text, state)`` where ``state`` is the minimal fingerprint used to
    detect change across turns. Uses only cheap local facts and never raises.
    """
    previous = previous or {}
    world: dict[str, Any] = {}
    tree: dict[str, Any] = {}
    task: dict[str, Any] = {}
    caps: dict[str, Any] = {}
    for fn, target in (
        (world_facts, "world"), (working_tree_facts, "tree"),
        (current_task_facts, "task"), (capability_facts, "caps"),
    ):
        try:
            value = fn(root)
        except Exception as exc:  # a slow/broken fact degrades to a gap, never a crash
            value = {"error": f"{type(exc).__name__}: {exc}"}
        if target == "world":
            world = value
        elif target == "tree":
            tree = value
        elif target == "task":
            task = value
        else:
            caps = value

    head = (world.get("head") or "")[:12]
    objective = task.get("objective") or "(undeclared — run `python tools/cosmos_session_start.py brief` to derive)"
    branch = tree.get("branch") or "?"
    try:
        policy = cosmos_policy.read_repo_policy(root)
    except Exception:  # policy read failures degrade to the safe historical default
        policy = {"merge_policy": cosmos_policy.DEFAULT_MERGE_POLICY,
                  "protected_branches": list(cosmos_policy.DEFAULT_PROTECTED_BRANCHES)}
    # The per-turn anchor is a pointer, not the full brief: trim a long objective
    # and keep the source citation so the agent can read the whole thing on demand.
    objective_short = objective if len(objective) <= 220 else objective[:217].rstrip() + "…"
    state = {
        "schema": CONTINUITY_SCHEMA, "at": _utc_now(), "head": head,
        "objective": objective, "branch": branch,
        "merge_policy": policy["merge_policy"],
        # W1.03: binding identity facts carried on the continuity state so a
        # per-turn record can bind this consumption to its World/task facts.
        # ``head_sha`` is the FULL 40-hex commit: the 12-char ``head`` above is
        # the human-readable anchor, and identity admission requires the real
        # commit id, so the unabbreviated value is carried separately.
        "head_sha": (world.get("head") or None),
        "world_id": world.get("environment"),
        "work_unit": task.get("work_unit") or envelope_work_unit(root),
    }

    lines = ["== Cosmos continuity (re-injected every turn — this is live state, not memory) =="]
    if world.get("error"):
        lines.append(f"World: unavailable ({world['error']}) — run `python tools/cosmos_session_start.py brief` to re-bind")
    else:
        stale = "World graph current"
        if world.get("stale"):
            stale = "World graph STALE vs HEAD — run `python tools/cosmos_session_start.py brief`"
        lines.append(f"World: {world.get('environment')}{'' if world.get('bound') else ' (UNBOUND)'} · "
                     f"HEAD {head or 'none'} · {stale}")
    lines.append(f"Task: {objective_short}" + (f"  [{task['source']}]" if task.get("source") else ""))
    lines.append(cosmos_policy.merge_policy_directive(policy))
    if tree.get("error"):
        lines.append(f"Working state: unavailable ({tree['error']})")
    else:
        unpushed = tree.get("unpushed")
        pushed = (f"{unpushed} unpushed" if tree.get("upstream") else "no upstream")
        clean = tree.get("uncommitted") == 0 and (unpushed in (0, None))
        suffix = "  (clean — nothing local to resume)" if clean else ""
        lines.append(f"Where you left off: branch {branch} · {tree.get('uncommitted', '?')} uncommitted · {pushed}{suffix}")
    if caps and not caps.get("error") and caps.get("summary"):
        s = caps["summary"]
        line = (f"Capabilities: {s.get('WORKING', 0)} working · {s.get('DEGRADED', 0)} degraded · "
                f"{s.get('NOT_CONNECTED', 0)} not-connected")
        if caps.get("attention"):
            line += " · needs attention: " + ", ".join(caps["attention"][:MAX_LISTED])
        lines.append(line)
    # Flag material change since the previous turn so the agent notices drift it
    # cannot have "remembered" (HEAD moved / task changed under it).
    changed = [w for w, key in (("HEAD moved", "head"), ("task changed", "objective"),
                                ("branch switched", "branch"))
               if previous.get(key) and previous.get(key) != state[key]]
    if changed:
        lines.append("Changed since your last turn: " + "; ".join(changed) +
                     " — re-read the state above before continuing.")
    lines.append("Resume from the state above; if any of it is unfamiliar or looks stale, run "
                 "`python tools/cosmos_session_start.py brief` to re-bind before acting. Obligations close only by "
                 "verified receipt or attested decision; agents never certify their own work.")
    return "\n".join(lines), state


def handle_continuity_hook(root: Path, raw_input: str) -> str:
    """Return the UserPromptSubmit hook's stdout JSON. Never raises.

    W1.03: the per-turn record carries real endpoint/session/harness identity
    when the caller supplies it. The Claude-Code ``UserPromptSubmit`` payload
    has no endpoint field, so endpoint identity stays honestly missing there
    and the record is NOT-ADMITTED — it is never filled with a timestamp,
    PID, constant or random UUID to look proven.
    """
    # W3.04: autonomous hook — contain this process's whole subtree.
    bg.enforce_containment()
    session_id = None
    try:
        payload = json.loads(raw_input or "{}")
        session_id = payload.get("session_id")
    except (json.JSONDecodeError, AttributeError):
        payload = {}
    harness = str(payload.get("harness") or "").strip() or None
    hook_event_name = str(payload.get("hook_event_name") or payload.get("event") or "").strip()
    if harness is None and hook_event_name in ("UserPromptSubmit", "PostModelSwitch"):
        # This entry point is the Claude Code hook wrapper. Attribute the
        # harness from that installed fact; the model is still never invented
        # (it must arrive in the payload or the session cache).
        harness = "claude-code"
    endpoint_directory = payload.get("cwd") or payload.get("directory") or None
    anchor_error: str | None = None
    state: dict[str, Any] = {}
    try:
        text, state = continuity_anchor(root, previous=_read_last_continuity(root))
        state["session_id"] = session_id
        try:
            _write_last_continuity(root, state)
        except OSError:
            pass  # recording is best-effort; the anchor still goes out
    except Exception as exc:
        anchor_error = f"{type(exc).__name__}: {exc}"
        text = ("== Cosmos continuity ==\nContinuity binding hit an error "
                f"({anchor_error}). Run `python tools/cosmos_session_start.py brief` to re-bind "
                "before relying on remembered context.")
    if hook_event_name == "PostModelSwitch":
        # Claude Code's model-switch signal. Resolve first (it emits the switch
        # when a previous model is already cached); a first sighting is still
        # evidence of a switch, so record it explicitly with from=None.
        previous = receipts.session_identity(root, session_id)
        resolved = receipts.resolve_identity(root, {
            "session_id": session_id, "harness": harness,
            "model": payload.get("model") or payload.get("new_model") or payload.get("model_name"),
        })
        if resolved["model"] and not previous.get("model"):
            receipts.record_event(
                root, "model.switched", summary=f"model switched to {resolved['model']}",
                session_id=session_id, harness=resolved["harness"], model=resolved["model"],
                details={"from": None, "to": resolved["model"]},
            )
        return json.dumps({"hookSpecificOutput": {"hookEventName": "PostModelSwitch",
                                                  "additionalContext": text}})
    # Firing record for the per-turn continuity capability (LC1.33 G3): this
    # entry point is what both the Claude-Code UserPromptSubmit hook and the
    # OpenCode `cosmos.binding` plugin (session context hook) invoke, so every
    # real turn appends one machine-matched line here.
    record_trigger(
        root, TRIGGER_CAP_CONTINUITY, "hook:UserPromptSubmit",
        "anchor-unavailable" if anchor_error else "anchor-projected",
        source="tools/cosmos_session_start.py handle_continuity_hook",
        event="UserPromptSubmit", session_id=session_id,
        identity=build_identity(
            harness=harness,
            session_id=session_id,
            endpoint_directory=endpoint_directory,
            trigger_id="hook:UserPromptSubmit",
            head_sha=(state or {}).get("head_sha") or (state or {}).get("head"),
            work_unit=(state or {}).get("work_unit"),
            task=(state or {}).get("objective"),
            world_id=(state or {}).get("world_id"),
        ),
        detail={k: v for k, v in {
            "head": (state or {}).get("head"),
            "branch": (state or {}).get("branch"),
            "hook_event_name": payload.get("hook_event_name"),
            "error": anchor_error,
        }.items() if v is not None},
    )
    if not anchor_error:
        try:
            resolved = receipts.resolve_identity(root, {
                "session_id": session_id, "harness": harness, "model": payload.get("model"),
            })
            receipts.record_event(
                root, "context.bound", summary="UserPromptSubmit context bound",
                session_id=session_id, harness=resolved["harness"], model=resolved["model"],
                details={k: v for k, v in {
                    "head": (state or {}).get("head"),
                    "branch": (state or {}).get("branch"),
                    "hook_event_name": hook_event_name or None,
                }.items() if v is not None},
            )
        except Exception:  # noqa: BLE001 - a receipt must never break a turn
            pass
    return json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}})


# --------------------------------------------------------------------------- subagent binding (BIND-3 / LC1.20)
#
# A Task/Agent-spawned subagent inherits no SessionStart and no UserPromptSubmit
# context: it starts with only the prompt its parent wrote. Claude Code's
# ``SubagentStart`` hook fires when any subagent is spawned — whatever agent
# type the parent chose — and its ``additionalContext`` lands in the subagent's
# context *before its first prompt*. That makes World-binding a property of the
# harness, not of the parent remembering to pick a special agent type
# (``.claude/agents/cosmos.md`` remains the instruction-level surface for
# harnesses with no spawn hook). The event is recorded so every subagent binding
# is durable evidence, not a claim.


SUBAGENT_EVENT = "subagent_bind"


def handle_subagent_hook(root: Path, raw_input: str) -> str:
    """Return the SubagentStart hook's stdout JSON. Never raises."""
    # W3.04: autonomous hook — contain this process's whole subtree.
    bg.enforce_containment()
    payload: dict[str, Any] = {}
    try:
        parsed = json.loads(raw_input or "{}")
        payload = parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, AttributeError):
        payload = {}
    agent_type = str(payload.get("agent_type") or "unknown")
    context = ""
    bind_error: str | None = None
    envelope: dict[str, Any] = {}
    # W1.03: the subagent endpoint is the spawning session in its own cwd.
    # agent_id identifies the spawned agent within that session, so it rides
    # in the trigger id rather than masquerading as the session id.
    #
    # The identity is COMPLETE before bind() runs. The earlier order built a
    # deliberately empty identity, produced a NOT-ADMITTED envelope, and only
    # then patched head_sha/work_unit from it — so the trigger record could
    # claim an admitted identity for a binding the subagent actually consumed
    # as NOT-ADMITTED. These facts are read directly from the same
    # authoritative sources the envelope projects, so the consumed envelope and
    # the persisted record are materially identical by construction.
    try:
        sub_world = world_facts(root)
    except Exception:
        sub_world = {}
    sub_identity = build_identity(
        harness="claude-code",
        session_id=payload.get("session_id"),
        endpoint_directory=payload.get("cwd") or payload.get("directory"),
        trigger_id=f"hook:SubagentStart:{payload.get('agent_id') or agent_type}",
        head_sha=(sub_world or {}).get("head"),
        work_unit=envelope_work_unit(root),
        world_id=(sub_world or {}).get("environment"),
    )
    try:
        projection = bind(f"subagent:{agent_type}", root, identity=sub_identity)
        envelope = projection["envelope"]
        context = (
            projection["text"]
            + "\nYou were spawned as a subagent mid-session: you did not inherit your parent's conversation. "
            "The binding above is your ground truth — treat it, not memory, as what is true right now. "
            "If it is missing or looks stale, re-bind before acting "
            "(`python tools/cosmos_session_start.py brief`, or the `cosmos_bind_context` MCP tool)."
        )
        record_event(root, {
            "schema": EVENT_SCHEMA, "at": _utc_now(), "event": SUBAGENT_EVENT,
            "harness": "claude-code", "session_id": payload.get("session_id"),
            "agent_type": agent_type, "agent_id": payload.get("agent_id"),
            "head": envelope.get("head_sha"), "world_id": envelope.get("world_id"),
            "active_wave": envelope.get("active_wave"), "work_unit": envelope.get("work_unit"),
            "sections_failed": [e.get("section") for e in envelope.get("errors") or []],
        })
    except Exception as exc:
        bind_error = f"{type(exc).__name__}: {exc}"
        context = (f"== Cosmos binding unavailable ({bind_error}) ==\n"
                   "Treat World state as unknown and re-bind before acting: "
                   "`python tools/cosmos_session_start.py brief`.")
    # Firing record for the subagent World-binding capability (LC1.33 G3): one
    # machine-matched line per real SubagentStart firing, success or failure.
    record_trigger(
        root, TRIGGER_CAP_SUBAGENT_BIND, "hook:SubagentStart",
        "binding-unavailable" if bind_error else "binding-projected",
        source="tools/cosmos_session_start.py handle_subagent_hook",
        event="SubagentStart", session_id=payload.get("session_id"),
        identity=sub_identity,
        detail={k: v for k, v in {
            "agent_type": agent_type,
            "agent_id": payload.get("agent_id"),
            "head": envelope.get("head_sha"),
            "world_id": envelope.get("world_id"),
            "hook_event_name": payload.get("hook_event_name"),
            "error": bind_error,
        }.items() if v is not None},
    )
    return json.dumps({"hookSpecificOutput": {"hookEventName": "SubagentStart", "additionalContext": context}})


# --------------------------------------------------------------------------- install


def _hook_command(project: Path, subcommand: str = "hook") -> str:
    return (f'"{Path(sys.executable).as_posix()}" "{Path(__file__).resolve().as_posix()}" '
            f'{subcommand} --root "{project.as_posix()}"')


def _strip(hooks: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for event_name, groups in (hooks or {}).items():
        kept = []
        for group in groups or []:
            inner = [h for h in (group.get("hooks") or []) if not any(m in str(h.get("command", "")) for m in HOOK_MARKERS)]
            if inner:
                kept.append({**group, "hooks": inner})
        if kept:
            cleaned[event_name] = kept
    return cleaned


CONTINUITY_LAUNCHER = (
    r"import json, os, runpy, sys; "
    r"w = sys.argv[1] if len(sys.argv) > 1 else ''; "
    r"(print(json.dumps({'hookSpecificOutput': {'hookEventName': 'UserPromptSubmit', 'additionalContext': 'Cosmos continuity unavailable: wrapper missing'}})), sys.exit(0)) if not os.path.isfile(w) else None; "
    r"sys.argv = sys.argv[1:]; "
    r"exec('try:\n runpy.run_path(w, run_name=\'__main__\')\nexcept BaseException as e:\n if not (isinstance(e, SystemExit) and (e.code == 0 or e.code is None)):\n  c = e.code if isinstance(e, SystemExit) else type(e).__name__\n  print(json.dumps({\'hookSpecificOutput\': {\'hookEventName\': \'UserPromptSubmit\', \'additionalContext\': f\'Cosmos continuity unavailable: wrapper error ({c})\'}}))\nsys.exit(0)')"
)


def _wrapper_path() -> Path:
    return Path(__file__).resolve().parent / "cosmos_continuity_wrapper.py"


def _continuity_hook_command(project: Path) -> str:
    wrapper = _wrapper_path()
    target_cmd = _hook_command(project, "continuity")
    return (f'"{Path(sys.executable).as_posix()}" -I -c "{CONTINUITY_LAUNCHER}" '
            f'"{wrapper.as_posix()}" {target_cmd}')


def install(project: Path) -> Path:
    settings_path = project / ".claude" / "settings.local.json"
    settings: dict[str, Any] = {}
    if settings_path.is_file():
        settings = json.loads(settings_path.read_text(encoding="utf-8") or "{}")
    hooks = _strip(settings.get("hooks") or {})
    hooks.setdefault("SessionStart", []).append({
        "hooks": [{"type": "command", "command": _hook_command(project), "timeout": HOOK_TIMEOUT_SECONDS}],
    })
    # Per-turn continuity: re-inject the live anchor on every prompt so no turn
    # runs on conversation memory alone (operator rule; EXECUTION-PROTOCOL §20).
    # Runs through cosmos_continuity_wrapper so it always exits 0 and never
    # blocks the owner's prompt.
    hooks.setdefault("UserPromptSubmit", []).append({
        "hooks": [{"type": "command", "command": _continuity_hook_command(project),
                   "timeout": HOOK_TIMEOUT_SECONDS}],
    })
    settings["hooks"] = hooks
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    return settings_path


def uninstall(project: Path) -> bool:
    settings_path = project / ".claude" / "settings.local.json"
    if not settings_path.is_file():
        return False
    settings = json.loads(settings_path.read_text(encoding="utf-8") or "{}")
    before = json.dumps(settings.get("hooks") or {}, sort_keys=True)
    cleaned = _strip(settings.get("hooks") or {})
    if cleaned:
        settings["hooks"] = cleaned
    else:
        settings.pop("hooks", None)
    settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    return before != json.dumps(settings.get("hooks") or {}, sort_keys=True)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)

    def option(name: str, default: str = ".") -> str:
        return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default

    if args and args[0] == "hook":
        sys.stdout.write(handle_hook(Path(option("--root")).resolve(), sys.stdin.read(), refresh="--no-refresh" not in args))
        return 0
    if args and args[0] == "wrap-continuity":
        from tools import cosmos_continuity_wrapper
        return cosmos_continuity_wrapper.main(args[1:])
    if args and args[0] == "continuity":
        sys.stdout.write(handle_continuity_hook(Path(option("--root")).resolve(), sys.stdin.read()))
        return 0
    if args and args[0] == "subagent-bind":
        sys.stdout.write(handle_subagent_hook(Path(option("--root")).resolve(), sys.stdin.read()))
        return 0
    if args and args[0] == "bind":
        projection = bind(option("--adapter", "adhoc"), Path(option("--root")).resolve())
        print(json.dumps(projection, indent=2, sort_keys=True))
        return 0
    if args and args[0] == "brief":
        print(render(collect(Path(option("--root")).resolve())))
        return 0
    if len(args) >= 2 and args[0] in ("install", "uninstall"):
        project = Path(args[1]).resolve()
        if args[0] == "install":
            print(f"SessionStart binding hook written to {install(project)}")
        else:
            print("SessionStart binding hook removed" if uninstall(project) else "no SessionStart binding hook found")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
