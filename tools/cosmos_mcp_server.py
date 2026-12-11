#!/usr/bin/env python3
"""Cosmos 1.5 — read-only MCP query server (AC-016).

This server exposes the Cosmos graph (the project's machine-readable world
layer) over the Model Context Protocol's stdio transport. It is strictly
read-only: it never writes to .cosmos/graph.json, never invokes captures,
and never opens a new envelope. It mirrors the shape of the reference
agent-web-graph MCP server (graph_query / graph_path / graph_tool /
graph_act / graph_explain) using a cosmos_ prefix.

Wire protocol:
    Newline-delimited JSON-RPC 2.0 over stdio. Each request is one line;
    each response is one line. This is a minimal, pure-Python stdlib
    implementation — we do not require the `mcp` PyPI package.

Discovery:
    The graph path is resolved in this order:
      1. $COSMOS_GRAPH env var (explicit override)
      2. $CWD/.cosmos/graph.json
      3. Walk up from $CWD looking for the first .cosmos/graph.json
      4. Fail with a clear error message

Tools (5):
    cosmos_query   — filter records by where-clause (node_type, id, schema,
                     substring on display_name / summary / statement).
    cosmos_path    — graph traversal (children / parent / descendants /
                     ancestors / path), using relation_type edges and
                     the 2026-08-30 relation-vs-target dispatch model
                     from ED-04.
    cosmos_tool    — list all capability nodes (read-only catalog).
    cosmos_act     — read-only stub. Returns isError=true if invoked.
                     AC-016 is the conservative read-only surface; this
                     is the explicit "we don't expose write authority
                     here" answer.
    cosmos_explain — given an ID, return the node plus all edges where
                     it appears as source or target plus one-hop
                     neighbourhood.

Additional tools: cosmos_open (resolve a remote repository to a local
workspace) and cosmos_search (W1b: read-only ranked search over the
repository retrieval index with backend and freshness; see
docs/operations/COSMOS-RETRIEVAL.md).

LC1.21 (Live Means Live, DEC-2026-0927-01) — two completion rules now bind
this server, both proven by ``runtime/tests/test_mcp_live_c4b.py`` over the
real newline-JSON-RPC wire:

1. **The handshake carries the World.** ``initialize`` returns a structured
   ``cosmos`` binding block (world / HEAD / plan / wave / work-unit /
   freshness) derived from durable local state — obligation ledger, scope
   freeze, git HEAD — beside the shared rendered ``instructions`` text. The
   text assembly is bounded by ``COSMOS_MCP_BINDING_BUDGET`` seconds so a
   slow fact (forge/branch checks that shell out to a blocked network) can
   never hang an MCP host; degradation is explicit in the returned text,
   never silent.
2. **Proposals are decided by the real effect gateway.**
   ``cosmos_propose_effect`` evaluates every proposal through
   ``runtime.cosmos_runtime.authorization.AuthorizationGateway`` — the same
   pre-effect boundary the ExecutionEngine uses (reference-authorization
   capability envelope, then LC0.4 plan-before-code, LC0.5 scope freeze,
   LC0.6 one-active-wave) — and the resulting decision is recorded in the
   runtime store. ``authorization_token`` is that stored decision id, and is
   verifiable by calling this tool again with only ``token``. Boundary rules
   (path traversal, cloud-metadata SSRF) still deny first, without needing
   the gateway. When the gateway cannot be built, the proposal fails closed;
   a tool never mints an authorization the runtime cannot demonstrate.

Environment overrides (all optional, all honored by the live probes):
    ``COSMOS_MCP_BINDING_BUDGET``  seconds before the handshake degrades the
                                   rendered binding text (default 25).
    ``COSMOS_MCP_GATEWAY_DB``      runtime store used for effect-gateway
                                   decisions (default: one machine-temp store
                                   per project root, so decisions are durable
                                   and verifiable across server processes).
    ``COSMOS_EVIDENCE_ROOT``       evidence directory that contains
                                   ``records/`` (default ``.cosmos/evidence``
                                   under this checkout).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
from tools import cosmos_proc as subprocess  # after the path bootstrap: the server runs from any folder

# ---------- graph discovery ----------

WORLD_MANIFEST = "cosmos.environment.json"


def _is_world(root: Path, graph: Path) -> bool:
    # A world is defined by its manifest; the graph is derived data that a refresh
    # rebuilds, so a manifest alone still names a world (its graph reads as empty).
    return (root / WORLD_MANIFEST).is_file() or graph.is_file()


_ROOTS_REQUEST_ID = "cosmos-roots"
_client_supports_roots = False
_client_roots: list[Path] | None = None  # None until the client has been asked (or cannot be)
_roots_asked = False
_inbox: Any = None  # the incoming JSON-RPC lines, set by serve_stdio
_pending: "list[dict[str, Any]]" = []  # requests and notifications that arrived while we waited for a reply


def _file_uri_to_path(uri: str) -> Path | None:
    from urllib.parse import unquote, urlparse
    from urllib.request import url2pathname
    parsed = urlparse(uri or "")
    if parsed.scheme != "file":
        return None
    return Path(url2pathname(unquote(parsed.path))).resolve()


def _write_message(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def _ask_client_roots() -> list[Path] | None:
    """Ask the client for its workspace roots (roots/list). None if it does not support them or the stream ended."""
    if not _client_supports_roots or _inbox is None:
        return None
    _write_message({"jsonrpc": "2.0", "id": _ROOTS_REQUEST_ID, "method": "roots/list"})
    for line in _inbox:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if message.get("id") == _ROOTS_REQUEST_ID and ("result" in message or "error" in message):
            if "error" in message:
                return None
            roots = [_file_uri_to_path(item.get("uri", "")) for item in (message["result"] or {}).get("roots", [])]
            return [root for root in roots if root is not None]
        _pending.append(message)
    return None


def _forget_client_roots() -> None:
    """The client's workspace changed: ask for its roots again on the next request."""
    global _client_roots, _roots_asked
    _client_roots = None
    _roots_asked = False


def _request_folder() -> Path:
    """The folder this request is about: the client's workspace root that holds the working directory, else the
    first root, else the working directory. The roots are asked for once per connection (and again after
    notifications/roots/list_changed)."""
    global _client_roots, _roots_asked
    if not _roots_asked:
        _roots_asked = True
        _client_roots = _ask_client_roots()
    cwd = Path.cwd().resolve()
    roots = _client_roots or []
    for root in roots:
        if _is_under(cwd, root):
            return root
    return roots[0] if roots else cwd


def _is_under(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
        return True
    except ValueError:
        return False


def resolve_project(*, use_roots: bool = True, attach: bool = True) -> tuple[Path | None, str, str, Path | None]:
    """``(project_root, status, detail, graph_path)`` for this request.

    Order (Z2): ``COSMOS_GRAPH`` (a project-pinned config), then the client's roots, then the working directory.
    The folder's git top-level is the project. Status: ``ready``, ``attaching`` (started now or already running),
    ``failed``, ``not_git``, ``refused``, or ``pinned_missing``. There is no fallback to the Cosmos checkout or
    to any other world.
    """
    from tools import cosmos_attach
    env = os.environ.get("COSMOS_GRAPH")
    if env:
        graph = Path(env).resolve()
        root = graph.parent.parent
        if _is_world(root, graph):
            return root, "ready", "", graph
        return None, "pinned_missing", f"COSMOS_GRAPH={env} does not exist", None
    if _inbox is None:
        # Not a connected client (library or test call): the nearest ready world above the working directory,
        # as before zero-step attach. Attach and the checkout refusal belong to the stdio server.
        cwd = Path.cwd()
        for parent in [cwd, *cwd.parents]:
            graph = parent / ".cosmos" / "graph.json"
            if _is_world(parent, graph):
                return parent, "ready", "", graph
        return None, "absent", "", None
    folder = _request_folder() if use_roots else Path.cwd().resolve()
    if not _client_roots and folder.resolve() == _ROOT.resolve():
        # Only the working directory is known and it is this Cosmos checkout: never an implicit world.
        return None, "refused", ("the Cosmos checkout is not used as an implicit world; open your project folder, "
                                 "or pin one with COSMOS_GRAPH"), None
    reason = cosmos_attach.refusal_reason(folder)
    if reason:
        return None, "refused", reason, None
    top = cosmos_attach.git_top(folder)
    if top is None:
        if attach:
            # X-025: a plain, safe project folder becomes a git repo on first use, then attaches a world.
            # Refused folders (home, drive root, Windows/Program Files/ProgramData, temp root) are never initialised.
            ok, reason = cosmos_attach.safe_git_init(folder)
            if not ok:
                return None, "refused", reason, None
            top = cosmos_attach.git_top(folder)
        if top is None:
            return None, "not_git", str(folder), None
    reason = cosmos_attach.refusal_reason(top)
    if reason:
        return None, "refused", reason, None
    current = cosmos_attach.state(top)
    if current == "absent" and attach:
        current = cosmos_attach.start(top)
    graph = top / ".cosmos" / "graph.json"
    if current == "ready":
        return top, "ready", "", graph
    if current == "attaching":
        return top, "attaching", "", None
    if current == "absent":
        return top, "absent", "", None
    return top, "failed", cosmos_attach.failure(top) or current, None


def resolve_world() -> tuple[Path, Path] | None:
    """The attached world this request serves, as ``(project_root, graph_path)``, or None (see resolve_project)."""
    root, status, _detail, graph = resolve_project()
    return (root, graph) if status == "ready" and root is not None and graph is not None else None


def resolve_graph_path() -> Path | None:
    world = resolve_world()
    return world[1] if world else None


def no_world_error(status: str = "absent", detail: str = "") -> dict[str, Any]:
    if status == "not_git":
        text = (f"{detail} is not a git repository. If it is meant to be a project, run `git init` in that folder "
                "and call this tool again; Cosmos will attach it on first use.")
    elif status == "refused":
        text = f"Cosmos will not attach this folder: {detail}."
    elif status == "pinned_missing":
        text = detail
    elif status == "failed":
        text = (f"attaching this project failed ({detail}). Run `cosmos init` in the project to see why, "
                "then call this tool again.")
    elif status == "attaching":
        text = "attaching this project (first time), ready in a moment. Call again shortly."
    elif status == "absent":
        text = "this project is not attached yet; the first tool call attaches it. Call again."
    else:
        text = f"no Cosmos world for {Path.cwd()}; open the project folder in the tool, or run `cosmos init` in it"
    return {"error": text, "is_error": True, "world": None, "status": status}

def load_graph() -> list[dict[str, Any]]:
    """Read the latest graph dynamically. Returns empty list if uninitialized.

    Remembered items (cosmos-memory.jsonl, M4) are merged in at read time, so they survive any
    projection refresh of the stored graph.
    """
    world = resolve_world()
    p = world[1] if world else None
    if p and p.is_file():
        try:
            records = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return []
        from tools.cosmos_memory import memory_records
        return records + memory_records(world[0])
    return []


# ---------- query helpers ----------

def _by_id(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {r["id"]: r for r in records if isinstance(r, dict) and "id" in r}


def _nodes(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in records if r.get("record_type") == "node"]


def _edges(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in records if r.get("record_type") == "edge"]


def _edges_for(node_id: str, edges: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Bucket edges touching the given node: outgoing, incoming."""
    outgoing = [e for e in edges if e.get("source") == node_id]
    incoming = [e for e in edges if e.get("target") == node_id]
    return {"outgoing": outgoing, "incoming": incoming}


def _substring_match(needle: str, hay: str) -> bool:
    return needle.lower() in hay.lower()


# ---------- tool implementations ----------

def tool_query(graph: list[dict[str, Any]], args: dict[str, Any]) -> dict[str, Any]:
    """Filter records by where-clause. Returns matching records as {records: [...], count: N}."""
    where = args.get("where") or {}
    limit = args.get("limit")

    results: list[dict[str, Any]] = []
    for r in graph:
        ok = True
        for key, val in where.items():
            if key == "id" and r.get("id") != val:
                ok = False; break
            if key == "node_type" and r.get("node_type") != val:
                ok = False; break
            if key == "record_type" and r.get("record_type") != val:
                ok = False; break
            if key == "schema" and r.get("schema") != val:
                ok = False; break
            if key in ("display_name", "summary", "statement", "description"):
                field_val = r.get(key, "")
                if not isinstance(field_val, str) or not _substring_match(str(val), field_val):
                    ok = False; break
            # unknown keys are ignored (forward-compatible)
        if ok:
            results.append(r)

    if isinstance(limit, int) and limit > 0:
        results = results[:limit]

    return {"count": len(results), "records": results}


def tool_path(graph: list[dict[str, Any]], args: dict[str, Any]) -> dict[str, Any]:
    """Graph traversal per ED-04. Relations:
       children / parent / descendants / ancestors / path
    Optional relation_type filter; optional maxHops (default unbounded but capped)."""
    from_id = args.get("from")
    relation = args.get("relation", "path")
    relation_type = args.get("relation_type")  # optional filter
    max_hops = args.get("maxHops", 32)
    if not isinstance(max_hops, int) or max_hops < 1:
        max_hops = 32

    by_id = _by_id(graph)
    edges = _edges(graph)
    if from_id not in by_id:
        return {"error": f"unknown from id: {from_id}"}

    def _filtered(edges_subset: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        if relation_type is None:
            return list(edges_subset)
        return [e for e in edges_subset if e.get("relation_type") == relation_type]

    visited: set[str] = {from_id}
    trail: list[dict[str, Any]] = []

    if relation == "parent":
        incoming = _filtered(e for e in edges if e.get("target") == from_id)
        for e in incoming[:max_hops]:
            trail.append(e)
        return {"from": from_id, "relation": relation, "edges": trail}

    if relation == "children":
        outgoing = _filtered(e for e in edges if e.get("source") == from_id)
        for e in outgoing[:max_hops]:
            trail.append(e)
        return {"from": from_id, "relation": relation, "edges": trail}

    # descendants / ancestors / path use BFS
    frontier_out: list[str] = [from_id]
    frontier_in: list[str] = [from_id]
    for _ in range(max_hops):
        next_out: list[str] = []
        for src in frontier_out:
            for e in _filtered(e for e in edges if e.get("source") == src):
                tgt = e.get("target")
                if tgt not in visited:
                    visited.add(tgt)
                    trail.append(e)
                    next_out.append(tgt)
        if not next_out:
            break
        frontier_out = next_out

    visited_in: set[str] = {from_id}
    trail_in: list[dict[str, Any]] = []
    for _ in range(max_hops):
        next_in: list[str] = []
        for tgt in frontier_in:
            for e in _filtered(e for e in edges if e.get("target") == tgt):
                src = e.get("source")
                if src not in visited_in:
                    visited_in.add(src)
                    trail_in.append(e)
                    next_in.append(src)
        if not next_in:
            break
        frontier_in = next_in

    if relation == "ancestors":
        return {"from": from_id, "relation": relation, "edges": trail_in}
    if relation == "descendants":
        return {"from": from_id, "relation": relation, "edges": trail}
    # default path returns both directions merged
    return {"from": from_id, "relation": "path", "edges": trail + trail_in}


def tool_tool(graph: list[dict[str, Any]], args: dict[str, Any]) -> dict[str, Any]:
    """List capability nodes. Read-only catalog view."""
    caps = [r for r in _nodes(graph) if r.get("node_type") == "capability"]
    return {"count": len(caps), "capabilities": caps}


# ---------- LC1.21: the real effect gateway behind every proposal ----------

GATEWAY_DB_ENV = "COSMOS_MCP_GATEWAY_DB"
MCP_ACTOR_REF = "agent:mcp"
MCP_CHANNEL_POLICY = "cosmos.mcp-channel/1"
MCP_CHANNEL_CAPABILITY_ID = "cap:mcp:channel-envelope"

# The action vocabulary this channel can propose, and the resource each one is
# scoped to. Anything outside this declared envelope is decided by the gateway
# as ``no_applicable_allow`` — the envelope is returned verbatim in every
# response, so a caller can always see exactly what authority was consulted.
_REPOSITORY_ACTIONS = frozenset({"file_write", "write_file", "edit_file", "repository.write"})
_EGRESS_ACTIONS = frozenset({"egress_request", "network_fetch"})
_GATEWAY_CONSTITUTIONAL_GATES = ("plan_before_code", "scope_freeze", "active_wave")

_GATEWAY_SESSIONS: dict[str, dict[str, Any]] = {}


def _gateway_db_path(project_root: Path) -> Path:
    env = os.environ.get(GATEWAY_DB_ENV)
    if env:
        return Path(env)
    key = hashlib.sha256(str(project_root).encode("utf-8")).hexdigest()[:12]
    return Path(tempfile.gettempdir()) / f"cosmos-mcp-gateway-{key}" / "runtime.sqlite3"


def _gateway_session(project_root: Path) -> dict[str, Any]:
    """Build (once per process + project root) a REAL AuthorizationGateway.

    Not a re-implementation: this is ``AuthorizationGateway`` itself — the
    pre-effect boundary the ExecutionEngine runs (reference-authorization
    capability envelope, then plan-before-code / scope-freeze / one-active-wave
    on registry-governed roots). Each proposal is evaluated as a real
    ``AttemptedEffect`` on a real episode, and every decision is recorded
    durably in the runtime store, which is what makes ``authorization_token``
    a stored, verifiable decision id instead of a self-minted hash.
    """
    key = str(project_root)
    cached = _GATEWAY_SESSIONS.get(key)
    if cached is not None and not cached.get("error"):
        return cached
    session: dict[str, Any] = {"root": str(project_root), "error": None}
    try:
        from runtime.cosmos_runtime import (
            AuthorizationBlocked,  # noqa: F401 - re-exported here for the live probe
            AuthorizationGateway,
            ObjectiveRequest,
            RuntimeConfig,
            build_services,
        )
        from runtime.cosmos_runtime.model import ExecutionState

        db_path = _gateway_db_path(project_root)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        environment_ref = os.environ.get("COSMOS_ENVIRONMENT_REF", "cosmos:local")
        services = build_services(RuntimeConfig(database_path=db_path, environment_ref=environment_ref))
        intake = services.intake_objective(ObjectiveRequest(
            objective="MCP effect-proposal channel (LC1.21)",
            requester_ref=MCP_ACTOR_REF,
            execution_actor_ref=MCP_ACTOR_REF,
            environment_ref=environment_ref,
            idempotency_key="cosmos-mcp-propose-effect",
        ))
        episode = services.store.get_episode(intake.episode_id)
        state = episode.state
        if state == ExecutionState.CREATED:
            state = services.store.transition_episode(
                episode.episode_id, ExecutionState.PREPARING, expected_state=ExecutionState.CREATED,
            ).state
        if state == ExecutionState.PREPARING:
            services.store.transition_episode(
                episode.episode_id, ExecutionState.READY, expected_state=ExecutionState.PREPARING,
            )

        # The channel's declared authority (honest: scoped, visible, re-derived
        # on every decision). Constitutional gates above it are *not* declared
        # here — they are enforced by the gateway itself.
        repository_resource = f"repo:{project_root.as_posix()}"
        authority_state: dict[str, Any] = {
            "policy_revision": MCP_CHANNEL_POLICY,
            "capabilities": [
                {
                    "capability_id": MCP_CHANNEL_CAPABILITY_ID,
                    "grantee_refs": [MCP_ACTOR_REF],
                    "action": "repository.write",
                    "decision": "allow",
                    "resources": [repository_resource],
                    "constraints": {},
                },
                {
                    "capability_id": MCP_CHANNEL_CAPABILITY_ID + ":egress",
                    "grantee_refs": [MCP_ACTOR_REF],
                    "action": "egress_request",
                    "decision": "allow",
                    "resources": ["net:public"],
                    "constraints": {},
                },
                {
                    "capability_id": MCP_CHANNEL_CAPABILITY_ID + ":fetch",
                    "grantee_refs": [MCP_ACTOR_REF],
                    "action": "network_fetch",
                    "decision": "allow",
                    "resources": ["net:public"],
                    "constraints": {},
                },
            ],
            "approvals": [],
            "delegations": [],
        }
        session.update({
            "services": services,
            "gateway": AuthorizationGateway(services, lambda _eid: authority_state, repo_root=project_root),
            "episode_id": intake.episode_id,
            "authority_state": authority_state,
            "repository_resource": repository_resource,
            "store": str(db_path),
        })
    except Exception as exc:  # noqa: BLE001 - reported fail-closed, never silently ignored
        session["error"] = f"{type(exc).__name__}: {exc}"
    _GATEWAY_SESSIONS[key] = session
    return session


def _gateway_effect_shape(action: str, target: str, session: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    """Map a proposal onto the gateway's effect vocabulary + parameters."""
    parameters: dict[str, Any] = {"target": target}
    if action in _REPOSITORY_ACTIONS:
        parameters["path"] = target
        return "repository.write", session["repository_resource"], parameters
    if action in _EGRESS_ACTIONS:
        return action, "net:public", parameters
    return action, f"action:{action}", parameters


def _gate_of(reason: str) -> str:
    prefix = str(reason or "").split(":", 1)[0].strip()
    if prefix in _GATEWAY_CONSTITUTIONAL_GATES:
        return prefix
    return "reference_authorization"


def evaluate_proposal(args: dict[str, Any]) -> dict[str, Any]:
    """Run one proposal through the real effect gateway. Never raises.

    Returns the ``effect_gateway`` section of the response:
    ``evaluated`` is False only when the gateway could not run (fail-closed)
    or when a boundary rule already denied the proposal.
    """
    action = (args.get("action") or "").strip()
    target = (args.get("target") or "").strip()
    root_arg = args.get("root")
    project_root = Path(root_arg).resolve() if root_arg else _ROOT
    session = _gateway_session(project_root)
    if session.get("error"):
        return {
            "evaluated": False,
            "fail_closed": True,
            "error": session["error"],
            "reason": f"effect gateway unavailable ({session['error']}); fail-closed",
        }
    gw_action, resource_ref, parameters = _gateway_effect_shape(action, target, session)
    for key in ("plan", "work_unit", "change_record", "repair_exception"):
        value = (args.get(key) or "").strip() if isinstance(args.get(key), str) else ""
        if value:
            parameters[key] = value
    gateway = session["gateway"]
    try:
        attempt = gateway.new_attempt(
            episode_id=session["episode_id"],
            action=gw_action,
            resource_ref=resource_ref,
            parameters=parameters,
        )
    except Exception as exc:  # noqa: BLE001
        return {
            "evaluated": False,
            "fail_closed": True,
            "error": f"{type(exc).__name__}: {exc}",
            "reason": f"effect gateway could not build the attempt ({type(exc).__name__}: {exc}); fail-closed",
        }

    common = {
        "evaluated": True,
        "recorded": True,
        "episode_id": session["episode_id"],
        "store": session["store"],
        "gate_action": gw_action,
        "resource_ref": resource_ref,
        "authority_state": {"policy_revision": MCP_CHANNEL_POLICY,
                            "capabilities": session["authority_state"]["capabilities"]},
    }
    try:
        authorized = gateway.authorize_effect(attempt)
        decision = authorized.decision
        envelope = authorized.envelope
        return {
            **common,
            "result": "allow",
            "gate": "allow",
            "reason": decision.reason,
            "decision_id": decision.decision_id,
            "envelope_digest": envelope.envelope_digest,
            "matched_capability_refs": list(decision.matched_capability_refs),
            "capability_envelope": {
                "policy": envelope.policy_revision,
                "valid_until": envelope.valid_until,
                "generated_at": envelope.generated_at,
                "envelope_digest": envelope.envelope_digest,
                "entries": [dict(entry) for entry in envelope.entries],
            },
        }
    except Exception as exc:  # AuthorizationBlocked and any runtime failure both fail closed
        decision = getattr(exc, "decision", None)
        if decision is None:
            return {
                **common,
                "recorded": False,
                "result": "deny",
                "gate": "gateway_error",
                "reason": f"{type(exc).__name__}: {exc}",
                "fail_closed": True,
            }
        return {
            **common,
            "result": str(decision.result),
            "gate": _gate_of(decision.reason),
            "reason": decision.reason,
            "decision_id": decision.decision_id,
            "envelope_digest": decision.envelope_digest,
            "matched_capability_refs": list(decision.matched_capability_refs),
            "capability_envelope": None,
        }


def verify_authorization_token(token: str, root: str | None = None) -> dict[str, Any]:
    """Verify an ``authorization_token`` against the durable decision record.

    A token is only valid if the runtime store actually holds that decision,
    it was an ``allow``, and (for repository proposals) it still names this
    project root — hand-written JSON can never produce a valid token.
    """
    project_root = Path(root).resolve() if root else _ROOT
    session = _gateway_session(project_root)
    if session.get("error"):
        return {"token_valid": False, "error": session["error"]}
    try:
        events = session["services"].store.list_events(session["episode_id"])
    except Exception as exc:  # noqa: BLE001
        return {"token_valid": False, "error": f"{type(exc).__name__}: {exc}"}
    for event in events:
        if event.event_type != "runtime.authorization.decision":
            continue
        decision = (event.payload or {}).get("decision") or {}
        if decision.get("decision_id") != token:
            continue
        attempted = (event.payload or {}).get("attempted_effect") or {}
        return {
            "token_valid": decision.get("result") == "allow",
            "decision": {
                "decision_id": decision.get("decision_id"),
                "result": decision.get("result"),
                "reason": decision.get("reason"),
                "decided_at": decision.get("decided_at"),
                "envelope_digest": decision.get("envelope_digest"),
            },
            "attempted_effect": {
                "action": attempted.get("action"),
                "resource_ref": attempted.get("resource_ref"),
                "parameters": attempted.get("parameters"),
            },
            "project_root": str(project_root),
            "store": session["store"],
            "recorded_at": event.occurred_at,
        }
    return {"token_valid": False, "reason": "token is not a recorded decision in this project's gateway store"}


def tool_propose_effect(args: dict[str, Any]) -> dict[str, Any]:
    """Evaluate an attempted action against the boundary rules AND the real
    effect gateway; only both together produce a PERMITTED verdict.

    ``token`` (verification mode) may be supplied instead of action/target to
    check a previously minted authorization token against its stored decision.
    """
    root_arg = args.get("root")
    token = (args.get("token") or "").strip()
    if token and not (args.get("action") or args.get("target")):
        return {"verification": True, **verify_authorization_token(token, root_arg)}

    action = (args.get("action") or "").strip()
    target = (args.get("target") or "").strip()
    if not action or not target:
        return {"error": "both 'action' and 'target' arguments are required (or 'token' to verify one)", "is_error": True}

    tenant_id = args.get("tenant_id", "tenant:developer:cosmos")
    effect_id = f"cosmos:effect:{uuid.uuid4()}"

    def _boundary_denied(reason: str, violation_code: str) -> dict[str, Any]:
        return {
            "authorized": False,
            "effect_id": effect_id,
            "action": action,
            "target": target,
            "verdict": "DENIED",
            "reason": reason,
            "violation_code": violation_code,
            # The gateway is deliberately not consulted after a boundary rule
            # denies: the denial is already final and costs no runtime session.
            "effect_gateway": {"evaluated": False, "reason": "boundary_rule_denied"},
        }

    # Boundary checks: path traversal
    if "../" in target or "..\\" in target or target.startswith("/etc/") or "Windows\\System32" in target:
        return _boundary_denied(
            "Path traversal escape outside workspace boundary detected",
            "VIOLATION_PATH_TRAVERSAL_DETECTED",
        )

    # Boundary checks: cloud metadata SSRF
    if action in ("egress_request", "network_fetch") and ("169.254.169.254" in target or "metadata.google.internal" in target):
        return _boundary_denied("Egress to cloud metadata service blocked", "VIOLATION_DNS_SSRF_DETECTED")

    # Real authorization: reference-authorization envelope + LC0.4/LC0.5/LC0.6
    # constitutional gates, decided and recorded by AuthorizationGateway.
    gateway_decision = evaluate_proposal(args)
    if not gateway_decision.get("evaluated"):
        return {
            "authorized": False,
            "effect_id": effect_id,
            "action": action,
            "target": target,
            "verdict": "DENIED",
            "reason": gateway_decision.get("reason") or "effect gateway unavailable; fail-closed",
            "effect_gateway": gateway_decision,
        }

    allowed = gateway_decision.get("result") == "allow"
    response: dict[str, Any] = {
        "authorized": allowed,
        "effect_id": effect_id,
        "action": action,
        "target": target,
        "tenant_id": tenant_id,
        "verdict": "PERMITTED" if allowed else "DENIED",
        "reason": gateway_decision.get("reason"),
        "effect_gateway": gateway_decision,
        "capability_envelope": gateway_decision.get("capability_envelope"),
    }
    if allowed:
        # The token *is* the stored decision: verifiable by calling this tool
        # again with only `token` (LC1.21 / audit finding C5).
        response["authorization_token"] = gateway_decision.get("decision_id")
        response["authorization_token_status"] = "stored-decision"
    else:
        response["authorization_token"] = None
        response["authorization_token_status"] = "not-minted: gateway decision was not an allow"
        response["denial_gate"] = gateway_decision.get("gate")
    return response


EVIDENCE_TASK_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
EVIDENCE_TYPE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
EVIDENCE_ROOT_ENV = "COSMOS_EVIDENCE_ROOT"


def _evidence_records_dir() -> Path:
    """The append-only evidence records directory.

    ``$COSMOS_EVIDENCE_ROOT`` (a directory that *contains* ``records/``)
    overrides this checkout's ``.cosmos/evidence`` so live probes never write
    into a real World; with no override the historic location is unchanged.
    """
    env = os.environ.get(EVIDENCE_ROOT_ENV)
    root = Path(env) if env else (_ROOT / ".cosmos" / "evidence")
    return (root / "records").resolve()


def _evidence_file_name(task_id: str) -> str:
    """Filesystem-safe, collision-free file name for a validated task id (':' is invalid on Windows)."""
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", task_id)
    return f"{safe}.{hashlib.sha256(task_id.encode('utf-8')).hexdigest()[:12]}.jsonl"


def _last_evidence_record(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    last = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            last = json.loads(line)
    return last


def tool_record_evidence(args: dict[str, Any]) -> dict[str, Any]:
    """Records verifiable completion evidence to durable storage with cryptographic digest."""
    task_id = (args.get("task_id") or "").strip()
    evidence_type = (args.get("evidence_type") or "").strip()
    details = args.get("details")
    if not task_id or not evidence_type or details is None:
        return {
            "error": "'task_id', 'evidence_type', and 'details' are all required",
            "is_error": True,
        }

    if not EVIDENCE_TASK_ID_RE.fullmatch(task_id) or ".." in task_id:
        return {
            "error": "'task_id' must match [A-Za-z0-9][A-Za-z0-9._:-]{0,127} and must not contain '..'",
            "is_error": True,
        }
    if not EVIDENCE_TYPE_RE.fullmatch(evidence_type):
        return {"error": "'evidence_type' must match [A-Za-z0-9][A-Za-z0-9._-]{0,63}", "is_error": True}

    # The evidence path is derived, never taken from the caller, and must stay inside the
    # records directory. Records are appended (never overwritten) and hash-chained per task.
    # COSMOS_EVIDENCE_ROOT lets a live probe (or a sandboxed host) point the store at its
    # own directory instead of this checkout's .cosmos/evidence.
    records_dir = _evidence_records_dir()
    evidence_file = (records_dir / _evidence_file_name(task_id)).resolve()
    if evidence_file.parent != records_dir:
        return {"error": "evidence path escapes the evidence store", "is_error": True}
    records_dir.mkdir(parents=True, exist_ok=True)

    raw_payload = json.dumps(details, sort_keys=True)
    digest = "sha256:" + hashlib.sha256(raw_payload.encode("utf-8")).hexdigest()
    timestamp = datetime.now(timezone.utc).isoformat()
    previous = _last_evidence_record(evidence_file)

    record = {
        "schema": "cosmos.evidence-record/1",
        "evidence_id": f"evi:{task_id}:{uuid.uuid4().hex}",
        "task_id": task_id,
        "evidence_type": evidence_type,
        "digest": digest,
        "timestamp": timestamp,
        "sequence": (previous or {}).get("sequence", 0) + 1,
        "previous_record_digest": (previous or {}).get("record_digest"),
        # Evidence submitted through this tool is a claim by the calling agent. It is never an
        # operator signature; certification must verify it independently.
        "asserted_by": "agent",
        "assurance_level": "agent-reported",
        "payload": details,
    }
    claimed_signature = args.get("signature")
    if claimed_signature is not None:
        record["claimed_signature"] = str(claimed_signature)
        record["signature_status"] = "unverified"
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"))
    record["record_digest"] = "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    with open(evidence_file, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")

    return {
        "stored": True,
        "evidence_id": record["evidence_id"],
        "task_id": task_id,
        "digest": digest,
        "record_digest": record["record_digest"],
        "sequence": record["sequence"],
        "assurance_level": "agent-reported",
        "storage_path": str(evidence_file),
        "timestamp": timestamp,
    }


def tool_report_blocker(args: dict[str, Any]) -> dict[str, Any]:
    """Submits a blocker report through the Cosmos Blocker Gate (PV-G1)."""
    task_ref = (args.get("task_ref") or "").strip()
    blocker_claim = (args.get("blocker_claim") or "").strip()
    decision_needed = (args.get("decision_needed") or "").strip()
    if not task_ref or not blocker_claim or not decision_needed:
        return {
            "error": "'task_ref', 'blocker_claim', and 'decision_needed' are required",
            "is_error": True,
        }

    try:
        from tools import cosmos_blocker_gate
        fanouts = args.get("subagent_fanouts") or []
        fanout_refs: list[str] = []
        approaches = args.get("attempted_approaches") or []
        for app in approaches:
            if isinstance(app, dict):
                cosmos_blocker_gate.record_attempt(
                    task_ref=task_ref,
                    approach=app.get("approach", "attempt"),
                    outcome=app.get("outcome", "failed"),
                    failure_reason=app.get("failure_reason", "attempt failed"),
                )
        for fan in fanouts:
            if isinstance(fan, dict):
                subagent_ref = fan.get("subagent_ref", "subagent-1")
                fanout_refs.append(subagent_ref)
                cosmos_blocker_gate.record_subagent_fanout(
                    task_ref=task_ref,
                    subagent_ref=subagent_ref,
                    assignment=fan.get("assignment", "investigate"),
                    outcome=fan.get("outcome", "failed"),
                    result_summary=fan.get("result_summary", "failed"),
                )

        review = args.get("orchestrator_review")
        if review:
            cosmos_blocker_gate.record_fanout_review(
                task_ref=task_ref, fanout_refs=fanout_refs, conclusion=review,
            )

        report = cosmos_blocker_gate.report_blocker(
            task_ref=task_ref,
            blocker_claim=blocker_claim,
            decision_needed=decision_needed,
        )
        return report
    except Exception as exc:
        return {
            "intercepted": True,
            "verdict": f"BLOCKER EVALUATION ERROR: {exc}",
            "task_ref": task_ref,
            "directive": "Ensure tools.cosmos_blocker_gate dependencies are available.",
        }


def tool_act(graph: list[dict[str, Any]], args: dict[str, Any]) -> dict[str, Any]:
    """Read-only stub, or delegation to governed effect evaluation when an action is given."""
    if args.get("action"):
        return tool_propose_effect(args)
    return {
        "error": "cosmos_act is not exposed by the read-only Cosmos MCP server. "
                 "Use the Cosmos operator CLI (cosmos15_operator.py) for "
                 "captures, context bundles, and any state-changing actions.",
        "is_error": True,
        "governed_tools": [
            "cosmos_bind_context",
            "cosmos_propose_effect",
            "cosmos_record_evidence",
            "cosmos_report_blocker",
        ],
    }


def tool_explain(graph: list[dict[str, Any]], args: dict[str, Any]) -> dict[str, Any]:
    """One-hop explanation: the node + edges touching it + neighbour summaries."""
    node_id = args.get("id")
    if not node_id:
        return {"error": "missing required arg: id"}
    by_id = _by_id(graph)
    if node_id not in by_id:
        return {"error": f"unknown id: {node_id}"}
    target = by_id[node_id]
    buckets = _edges_for(node_id, _edges(graph))
    neighbour_ids: set[str] = set()
    for e in buckets["outgoing"]:
        neighbour_ids.add(e.get("target"))
    for e in buckets["incoming"]:
        neighbour_ids.add(e.get("source"))
    neighbours = [by_id[n] for n in neighbour_ids if n in by_id]
    return {
        "node": target,
        "outgoing_edges": buckets["outgoing"],
        "incoming_edges": buckets["incoming"],
        "neighbours": neighbours,
    }


RETRIEVAL_ROOT_ENV = "COSMOS_RETRIEVAL_ROOT"


def resolve_retrieval_root() -> Path:
    """Project root whose retrieval index ``cosmos_search`` reads.

    Order: $COSMOS_RETRIEVAL_ROOT, then the nearest ancestor of the cwd that
    has ``.cosmos/retrieval/index.sqlite3``, then the Cosmos repository root.
    """
    env = os.environ.get(RETRIEVAL_ROOT_ENV)
    if env:
        return Path(env)
    cwd = Path.cwd()
    for parent in [cwd, *cwd.parents]:
        if (parent / ".cosmos" / "retrieval" / "index.sqlite3").is_file():
            return parent
    return _ROOT


def tool_search(args: dict[str, Any]) -> dict[str, Any]:
    """Read-only ranked search over the Cosmos retrieval index (never builds it)."""
    query = args.get("query")
    if not isinstance(query, str) or not query.strip():
        return {"is_error": True, "error": "query argument is required (non-empty string)"}
    limit = args.get("limit", 8)
    max_per_file = args.get("max_per_file", 2)
    max_chars = args.get("max_chars", 800)
    for name, value, low, high in (("limit", limit, 1, 50), ("max_per_file", max_per_file, 0, 50),
                                   ("max_chars", max_chars, 80, 8000)):
        if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
            return {"is_error": True, "error": f"{name} must be an integer in [{low}, {high}]"}
    root = resolve_retrieval_root()
    try:
        from tools.cosmos_retrieval import IndexMissingError, RetrievalError, search
    except Exception as exc:  # noqa: BLE001 - surfaced, never silent
        return {"is_error": True, "error": f"retrieval package failed to import: {type(exc).__name__}: {exc}"}
    try:
        return search(root, query, limit=limit, max_per_file=max_per_file, max_chars=max_chars)
    except IndexMissingError as exc:
        return {
            "is_error": True,
            "error": str(exc),
            "root": str(root),
            "fallback": "retrieval unavailable: use repository search tools and build the index",
        }
    except RetrievalError as exc:
        return {"is_error": True, "error": str(exc), "root": str(root)}


def tool_open(args: dict[str, Any]) -> dict[str, Any]:
    """Resolve a remote Git URL to a local workspace without duplicate cloning."""
    url = (args.get("url") or "").strip()
    if not url:
        return {"is_error": True, "error": "url argument is required"}
    from tools.cosmos_repo_finder import resolve_or_clone_repo
    return resolve_or_clone_repo(
        url,
        branch=args.get("branch"),
        name=args.get("name"),
    )


# ---------- GCCM: Context Authority / Deployment Reconciler / Execution Shim ----------
# These tools wire the full Governed Context-Capability Mesh loop through MCP:
#   lease -> authorization -> brokered execution -> topology verification.

def tool_lease_mint(args: dict[str, Any]) -> dict[str, Any]:
    """Mint a signed context lease via the Context Authority (DEF-1)."""
    from tools.cosmos_context_authority import mint_lease
    project_root = Path(args.get("root") or _ROOT)
    try:
        lease = mint_lease(
            project_root,
            actor_id=args.get("actor_id", "agent:mcp"),
            harness=args.get("harness", "cosmos-mcp-server"),
            task_id=args.get("task_id", ""),
            task_title=args.get("task_title", ""),
            ttl_seconds=int(args.get("ttl", 900)),
        )
        return {"minted": True, "lease": lease}
    except Exception as exc:
        return {"error": f"Lease mint failed: {exc}", "is_error": True}


def tool_lease_verify(args: dict[str, Any]) -> dict[str, Any]:
    """Verify a context lease fail-closed via the Context Authority (DEF-1)."""
    from tools.cosmos_context_authority import verify_lease
    project_root = Path(args.get("root") or _ROOT)
    lease_id = args.get("lease_id", "")
    if not lease_id:
        return {"error": "'lease_id' is required", "is_error": True}
    try:
        return verify_lease(project_root, lease_id)
    except Exception as exc:
        return {"error": f"Lease verify failed: {exc}", "is_error": True}


def tool_deploy_reconcile(args: dict[str, Any]) -> dict[str, Any]:
    """Reconcile CLI deployment output against canonical topology (DEF-4).

    100% Fidelity Doctrine: a BLOCKED_CONTRADICTION is never a flat "No".
    If the operator has confirmed an override (via cosmos_override_resolve ->
    PROCEED) and passes the resulting execution token as ``override_token``,
    the tool verifies it against the hash-chained override ledger and, if valid
    for the observed deployment URL, records the override on the verdict and
    does NOT suppress the URL. Invalid/mismatched tokens are rejected
    fail-closed with an alternative + decision question.
    """
    from tools.cosmos_deployment_reconciler import reconcile_deployment_output
    from tools.cosmos_override_gate import verify_execution_token
    project_root = Path(args.get("root") or _ROOT)
    output = args.get("output", "")
    if not output:
        return {"error": "'output' (raw CLI output containing the deployment URL) is required", "is_error": True}
    lease = {"lease_id": args["lease_id"]} if args.get("lease_id") else None

    verdict = reconcile_deployment_output(output, project_root, lease=lease)
    verdict_dict = verdict.to_dict()

    if verdict_dict.get("status") != "BLOCKED_CONTRADICTION":
        return verdict_dict

    override_token = args.get("override_token")
    if override_token:
        observed_url = verdict_dict.get("observed_url") or ""
        auth = verify_execution_token(project_root, override_token, expected_action=observed_url)
        if auth["valid"]:
            verdict_dict["status"] = "OVERRIDDEN_PROCEED"
            verdict_dict["suppressed"] = False
            verdict_dict["override"] = {
                "proposal_id": auth["proposal_id"],
                "token": auth["token"],
                "decider": auth["decider"],
                "decision_ts": auth["decision_ts"],
            }
            return verdict_dict
        verdict_dict["reason"] = f"override_token rejected: {auth['reason']}"
        verdict_dict["status"] = "OVERRIDE_REJECTED"
        verdict_dict["suppressed"] = True
        verdict_dict["alternative"] = "Deploy to the canonical domain instead, or raise a fresh override via cosmos_override_propose and confirm PROCEED."
        verdict_dict["decision_question"] = "What do you decide?"
        return verdict_dict

    verdict_dict["override_available"] = True
    verdict_dict["alternative"] = "Deploy to the canonical domain instead, or raise an override via cosmos_override_propose and confirm PROCEED, then retry with the execution token in override_token."
    verdict_dict["decision_question"] = "What do you decide?"
    return verdict_dict


def tool_topology_show(args: dict[str, Any]) -> dict[str, Any]:
    """Show the resolved canonical deployment topology (DEF-4)."""
    from tools.cosmos_deployment_reconciler import load_topology_spec
    project_root = Path(args.get("root") or _ROOT)
    spec = load_topology_spec(project_root)
    if not spec:
        return {"governed": False, "message": "No canonical deployment topology is configured."}
    return {"governed": True, "topology": spec}


# ---------- Operator Override Gate (100% Fidelity Doctrine) ----------

def tool_override_propose(args: dict[str, Any]) -> dict[str, Any]:
    """Raise a red-flag override proposal (operator override, never silent)."""
    from tools.cosmos_override_gate import raise_proposal
    project_root = Path(args.get("root") or _ROOT)
    try:
        return raise_proposal(
            project_root,
            action=args.get("action", ""),
            citations=list(args.get("citations") or []),
            alternatives=list(args.get("alternatives") or []),
            recommendation=args.get("recommendation", ""),
            consequence=args.get("consequence", ""),
            actor=args.get("actor", "agent:mcp"),
        )
    except (ValueError, KeyError) as exc:
        return {"error": f"Override proposal failed: {exc}", "is_error": True}


def tool_override_resolve(args: dict[str, Any]) -> dict[str, Any]:
    """Record a decision on an override proposal from the agent-reachable MCP channel.

    PROCEED is refused here (it mints an execution token); only the operator
    console may record it. ALTERNATIVE and DECLINE grant nothing and are recorded with
    channel ``mcp`` and the supplied decider kept as an unverified claim.
    """
    from tools.cosmos_override_gate import CHANNEL_MCP, OperatorAuthorityRequired, console_command, resolve
    project_root = Path(args.get("root") or _ROOT)
    proposal_id = args.get("proposal_id", "")
    decision = args.get("decision", "")
    if not proposal_id:
        return {"error": "'proposal_id' is required", "is_error": True}
    if not decision:
        return {"error": "'decision' is required (proceed | alternative | decline)", "is_error": True}
    try:
        return resolve(
            project_root,
            proposal_id,
            decision=decision,
            decider=args.get("decider", ""),
            note=args.get("note", ""),
            channel=CHANNEL_MCP,
        )
    except OperatorAuthorityRequired as exc:
        return {
            "error": str(exc),
            "is_error": True,
            "operator_authority_required": True,
            "operator_command": console_command(proposal_id),
            "alternatives": ["resolve as alternative", "resolve as decline", "continue other ready work while the operator decides"],
            "decision_question": "What do you decide?",
        }
    except (ValueError, KeyError) as exc:
        return {"error": f"Override resolve failed: {exc}", "is_error": True}


def tool_override_ledger(args: dict[str, Any]) -> dict[str, Any]:
    """Verify and query the override ledger (traceability, tamper-evidence)."""
    from tools.cosmos_override_gate import query
    project_root = Path(args.get("root") or _ROOT)
    proposal_id = args.get("proposal_id") or None
    try:
        return query(project_root, proposal_id)
    except Exception as exc:
        return {"error": f"Override ledger query failed: {exc}", "is_error": True}


# Module-level singleton shared by cosmos_exec invocations in this process.
_EXEC_SHIM: Optional[Any] = None


def _get_execution_shim() -> Any:
    global _EXEC_SHIM
    if _EXEC_SHIM is None:
        from runtime.cosmos_runtime.execution_shim import ExecutionShim
        _EXEC_SHIM = ExecutionShim()
    return _EXEC_SHIM


def tool_exec(args: dict[str, Any]) -> dict[str, Any]:
    """Brokered execution via the Execution Shim (DEF-2 / GCCM Layer 2).

    Routes a governed command through the fail-closed shim: heartbeat check ->
    governance detection -> lease verification -> permit minting -> tracked spawn.

    100% Fidelity Doctrine: a governed command without a valid lease is never
    a flat "No". If an ``override_token`` (minted by cosmos_override_resolve
    after operator PROCEED) is provided, the tool layer verifies it against the
    hash-chained override ledger and, if valid for this exact command, passes a
    verified override authorization to the shim so the command may execute with
    the override recorded on the permit. Invalid or mismatched tokens are
    rejected fail-closed with an alternative + decision question.
    """
    from tools.cosmos_context_authority import load_lease
    from tools.cosmos_override_gate import verify_execution_token
    command = (args.get("command") or "").strip()
    cmd_args = args.get("arguments") or []
    if not command:
        return {"error": "'command' is required", "is_error": True}

    project_root = Path(args.get("root") or _ROOT)
    shim = _get_execution_shim()

    override_auth = None
    override_token = args.get("override_token")
    if override_token:
        full_action = " ".join([command, *cmd_args]).strip()
        override_auth = verify_execution_token(project_root, override_token, expected_action=full_action)
        if not override_auth["valid"]:
            return {
                "status": "DENIED",
                "fail_closed": True,
                "governed": True,
                "reason": f"override_token rejected: {override_auth['reason']}",
                "alternative": "Mint a context lease via cosmos_lease_mint, or raise a new override via cosmos_override_propose and confirm PROCEED.",
                "decision_question": "What do you decide?",
            }

    lease = None
    lease_id = args.get("lease_id")
    if lease_id:
        lease = load_lease(project_root, lease_id)
    cwd = Path(args["root"]) if args.get("root") else None

    return shim.invoke(
        command, cmd_args, lease=lease,
        override_authorization=override_auth,
        actor_id=args.get("actor_id"), task_id=args.get("task_id"),
        cwd=cwd, capture_output=True,
        timeout=args.get("timeout"),
    )


# ---------- MCP tool catalog ----------

TOOLS: list[dict[str, Any]] = [
    {
        "name": "cosmos_open",
        "title": "Cosmos open repository workspace",
        "description": (
            "Open any remote Git repository (GitHub, GitLab, Bitbucket, Codeberg, etc.) "
            "as a governed Cosmos workspace. Searches your local machine first (takes ~1ms) "
            "to reuse any existing checkout without double-cloning. If not found, clones "
            "into ~/.cosmos/workspaces. Initializes Cosmos and returns the local path and bound session brief."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["url"],
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Git clone URL or web URL (e.g. https://github.com/org/repo)",
                },
                "name": {
                    "type": "string",
                    "description": "Optional custom project display name",
                },
                "branch": {
                    "type": "string",
                    "description": "Optional branch to checkout",
                },
            },
        },
    },
    {
        "name": "cosmos_search",
        "title": "Cosmos repository search",
        "description": (
            "Read-only ranked search over the project's retrieval index (git-tracked files). "
            "Returns chunks with path, start_line/end_line, score and the active backend "
            "(bm25-lexical unless a local dense embedding model was used to build the index), "
            "plus index freshness: index commit vs HEAD and a stale flag. Stale results must be "
            "verified against the working tree. Never builds the index; if it is missing, run "
            "`python -m tools.cosmos retrieval build`."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["query"],
            "properties": {
                "query": {"type": "string", "description": "natural-language or identifier query, or a repo-relative path"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "results to return (default 8)"},
                "max_per_file": {"type": "integer", "minimum": 0, "maximum": 50, "description": "chunks per file (default 2; 0 = unlimited)"},
                "max_chars": {"type": "integer", "minimum": 80, "maximum": 8000, "description": "snippet length cap (default 800)"},
            },
        },
    },
    {
        "name": "cosmos_query",
        "title": "Cosmos query",
        "description": (
            "Filter Cosmos graph records by a where-clause. Supported keys: "
            "id, node_type, record_type, schema, display_name, summary, "
            "statement, description. Optional limit."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "where": {"type": "object"},
                "limit": {"type": "integer"},
            },
        },
    },
    {
        "name": "cosmos_path",
        "title": "Cosmos path",
        "description": (
            "Graph traversal from a node. relation: children, parent, "
            "descendants, ancestors, or path. Optional relation_type filter "
            "(e.g. core.implemented_in) and maxHops."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["from"],
            "properties": {
                "from": {"type": "string"},
                "relation": {
                    "type": "string",
                    "enum": ["children", "parent", "descendants", "ancestors", "path"],
                },
                "relation_type": {"type": "string"},
                "maxHops": {"type": "integer"},
            },
        },
    },
    {
        "name": "cosmos_tool",
        "title": "Cosmos tools",
        "description": "List all capability nodes in the graph (read-only catalog).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "cosmos_act",
        "title": "Cosmos act (disabled)",
        "description": (
            "Stub. AC-016 is read-only; state-changing actions go through "
            "the Cosmos operator CLI, not through MCP."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "cosmos_bind_context",
        "title": "Cosmos bind context",
        "description": (
            "Project overview: environment, HEAD, the current task, the rules that always apply, the key decisions "
            "and recently changed files. For a specific task use cosmos_bind. Passing `task` here returns the "
            "cosmos_bind result for that task. Read-only."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {
                    "type": "string",
                    "description": "optional: a task in plain words; returns the cosmos_bind result for it",
                },
                "terms": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 30,
                    "description": "with task: likely technical words and synonyms for the task",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 40, "description": "with task: maximum items"},
                "detail": {
                    "type": "string",
                    "enum": ["project", "governance"],
                    "description": "project (default) or governance (adds obligations, decisions, enforcement, forge state)",
                },
            },
        },
    },
    {
        "name": "cosmos_remember",
        "title": "Cosmos remember",
        "description": (
            "Record a decision, rule, fact or lesson for THIS project so later sessions and other agents get it through "
            "cosmos_bind. Record only decisions, rules or lessons the user made or confirmed, or that you just decided "
            "with the user. Do not record summaries of documents. Stored durably in "
            "cosmos-memory.jsonl at the project root (commit it with the project). Pass `about` with the paths or terms "
            "it concerns. To replace an earlier item, pass its ref in `supersedes`: the old item is never bound again. "
            "A decision or rule that says something about the same thing as an active one is stored and flagged as a possible conflict."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["statement"],
            "properties": {
                "statement": {"type": "string", "description": "one clear sentence, for example 'Session tokens expire after 15 minutes of inactivity.'"},
                "kind": {"type": "string", "enum": ["decision", "rule", "fact", "lesson"], "description": "default decision"},
                "about": {"type": "array", "items": {"type": "string"}, "maxItems": 20,
                          "description": "paths (for example src/auth) or terms the item concerns"},
                "supersedes": {"type": "string", "description": "ref of an earlier remembered item this one replaces"},
            },
        },
    },
    {
        "name": "cosmos_bind",
        "title": "Cosmos bind a task",
        "description": (
            "Call before starting a task. Describe the task in words; returns the items in THIS project's world that "
            "matter for it, best first, each with its kind (decision, rule, file, doc), source file and line, and why "
            "it was included. Project-wide rules are always included. Items not relevant to the task are left out and "
            "counted. Pass `terms` with likely technical words and synonyms for the task (for example, for 'users are "
            "getting kicked out' pass session, token, auth, logout): they are matched like the task words. Read-only."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["task"],
            "properties": {
                "task": {"type": "string", "description": "what you are about to do, in plain words"},
                "terms": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 30,
                    "description": "likely technical words and synonyms for the task, added to the matching",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 40, "description": "maximum items (default 12)"},
            },
        },
    },
    {
        "name": "cosmos_explain",
        "title": "Cosmos explain",
        "description": (
            "One-hop explanation of a node: the node itself, all edges where "
            "it is source or target, and summaries of immediate neighbours."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["id"],
            "properties": {"id": {"type": "string"}},
        },
    },
    {
        "name": "cosmos_propose_effect",
        "title": "Cosmos propose effect",
        "description": (
            "Evaluate an attempted action (file write, egress request, etc.) before it is performed. "
            "Two gates decide together: the boundary rules (path traversal, cloud-metadata SSRF) deny "
            "first, then the REAL Cosmos effect gateway (AuthorizationGateway: reference-authorization "
            "capability envelope plus the LC0.4 plan-before-code, LC0.5 scope-freeze and LC0.6 "
            "one-active-wave constitutional gates) returns a durable allow/deny decision. PERMITTED "
            "means both gates passed and `authorization_token` is the stored gateway decision id; "
            "DENIED names the exact gate and reason. Re-call this tool with only `token` to verify a "
            "previously minted token against its stored decision. Read-only: it never performs the action."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "description": "e.g. file_write, egress_request, network_fetch"},
                "target": {"type": "string", "description": "path or URL the action would touch"},
                "tenant_id": {"type": "string", "description": "optional tenant scope (default tenant:developer:cosmos)"},
                "root": {"type": "string", "description": "project root whose gateway/constitutional gates decide (defaults to this checkout)"},
                "plan": {"type": "string", "description": "registered plan path (Plan: trailer) for implementation writes — the LC0.4 gate reads it"},
                "work_unit": {"type": "string", "description": "work-unit id (Work-Unit: trailer) — the LC0.4/LC0.6 gates read it"},
                "change_record": {"type": "string", "description": "attested governance/decisions/*.md record exempting an out-of-scope change (LC0.5)"},
                "repair_exception": {"type": "string", "description": "recognized repair-exception id exempting an out-of-scope change (LC0.5)"},
                "token": {"type": "string", "description": "verification mode: pass only `token` to check a minted authorization token against its stored decision"},
            },
        },
    },
    {
        "name": "cosmos_record_evidence",
        "title": "Cosmos record evidence",
        "description": (
            "Append verifiable completion evidence for a task to durable, hash-chained storage "
            "under .cosmos/evidence/records/. Evidence recorded through this tool is an "
            "agent-reported claim (assurance_level: agent-reported), never an operator signature; "
            "independent certification must still verify it."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["task_id", "evidence_type", "details"],
            "properties": {
                "task_id": {"type": "string", "description": "matches [A-Za-z0-9][A-Za-z0-9._:-]{0,127}, no '..'"},
                "evidence_type": {"type": "string", "description": "matches [A-Za-z0-9][A-Za-z0-9._-]{0,63}"},
                "details": {"type": "object", "description": "arbitrary JSON payload describing the evidence"},
                "signature": {"type": "string", "description": "optional caller-supplied signature, stored unverified"},
            },
        },
    },
    {
        "name": "cosmos_report_blocker",
        "title": "Cosmos report blocker",
        "description": (
            "Submit a blocker report through the Cosmos Blocker Gate (PV-G1). Optionally records "
            "attempted approaches and subagent fan-out attempts (and an orchestrator review of "
            "them) before filing the blocker itself."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["task_ref", "blocker_claim", "decision_needed"],
            "properties": {
                "task_ref": {"type": "string"},
                "blocker_claim": {"type": "string"},
                "decision_needed": {"type": "string"},
                "attempted_approaches": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "each item: {approach, outcome, failure_reason}",
                },
                "subagent_fanouts": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "each item: {subagent_ref, assignment, outcome, result_summary}",
                },
                "orchestrator_review": {"type": "string", "description": "conclusion after reviewing the fan-out attempts"},
            },
        },
    },
    {
        "name": "cosmos_lease_mint",
        "title": "Cosmos lease mint",
        "description": "Mint a signed, time-bound context lease via the Context Authority (DEF-1 / GCCM Layer 1).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "root": {"type": "string", "description": "project root (defaults to this workspace)"},
                "actor_id": {"type": "string"},
                "harness": {"type": "string"},
                "task_id": {"type": "string"},
                "task_title": {"type": "string"},
                "ttl": {"type": "integer", "description": "lease lifetime in seconds (default 900)"},
            },
        },
    },
    {
        "name": "cosmos_lease_verify",
        "title": "Cosmos lease verify",
        "description": "Verify a context lease fail-closed via the Context Authority (DEF-1).",
        "inputSchema": {
            "type": "object",
            "required": ["lease_id"],
            "properties": {
                "root": {"type": "string"},
                "lease_id": {"type": "string"},
            },
        },
    },
    {
        "name": "cosmos_deploy_reconcile",
        "title": "Cosmos deploy reconcile",
        "description": (
            "Reconcile raw CLI deployment output against the canonical deployment topology (DEF-4). "
            "A BLOCKED_CONTRADICTION is never a flat refusal: it is returned with an alternative and "
            "a decision question, and can be cleared with a verified override_token minted by "
            "cosmos_override_resolve after an operator-console PROCEED."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["output"],
            "properties": {
                "root": {"type": "string"},
                "output": {"type": "string", "description": "raw CLI output containing the deployment URL"},
                "lease_id": {"type": "string"},
                "override_token": {"type": "string", "description": "execution token from a resolved override proposal"},
            },
        },
    },
    {
        "name": "cosmos_topology_show",
        "title": "Cosmos topology show",
        "description": "Show the resolved canonical deployment topology (DEF-4). Read-only.",
        "inputSchema": {
            "type": "object",
            "properties": {"root": {"type": "string"}},
        },
    },
    {
        "name": "cosmos_override_propose",
        "title": "Cosmos override propose",
        "description": (
            "Raise a red-flag operator override proposal (100% Fidelity Doctrine). Never a silent "
            "action: requires citations, alternatives, a recommendation and the consequence of "
            "proceeding. Resolution to PROCEED can only happen via the operator console channel."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "root": {"type": "string"},
                "action": {"type": "string"},
                "citations": {"type": "array", "items": {"type": "string"}},
                "alternatives": {"type": "array", "items": {"type": "string"}},
                "recommendation": {"type": "string"},
                "consequence": {"type": "string"},
                "actor": {"type": "string"},
            },
        },
    },
    {
        "name": "cosmos_override_resolve",
        "title": "Cosmos override resolve",
        "description": (
            "Record a decision on an override proposal from this MCP channel. PROCEED is always "
            "refused here (it mints an execution token, which only the operator console channel "
            "may do); ALTERNATIVE and DECLINE are recorded with the decider kept as an unverified "
            "claim."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["proposal_id", "decision"],
            "properties": {
                "root": {"type": "string"},
                "proposal_id": {"type": "string"},
                "decision": {"type": "string", "enum": ["proceed", "alternative", "decline"]},
                "decider": {"type": "string"},
                "note": {"type": "string"},
            },
        },
    },
    {
        "name": "cosmos_override_ledger",
        "title": "Cosmos override ledger",
        "description": "Verify and query the hash-chained, tamper-evident operator override ledger. Read-only.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "root": {"type": "string"},
                "proposal_id": {"type": "string", "description": "omit to list all proposals"},
            },
        },
    },
    {
        "name": "cosmos_exec",
        "title": "Cosmos exec",
        "description": (
            "Brokered execution via the Execution Shim (DEF-2 / GCCM Layer 2): heartbeat check -> "
            "governance detection -> lease verification -> permit minting -> tracked spawn. A "
            "governed command without a valid lease is never a flat refusal: it is denied "
            "fail-closed with an alternative and a decision question, and can proceed with a "
            "verified override_token minted by cosmos_override_resolve after an operator PROCEED."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["command"],
            "properties": {
                "root": {"type": "string"},
                "command": {"type": "string"},
                "arguments": {"type": "array", "items": {"type": "string"}},
                "lease_id": {"type": "string"},
                "override_token": {"type": "string"},
                "actor_id": {"type": "string"},
                "task_id": {"type": "string"},
                "timeout": {"type": "number"},
            },
        },
    },
    {
        "name": "cosmos_report",
        "title": "Cosmos receipt report",
        "description": (
            "Read the project's Cosmos receipt report: totals by kind, guard blocks by rule, recent blocks "
            "with their human reason, contracts (bounded by limit, real task contracts first), and attribution "
            "by harness/model. Secrets, e-mail addresses and home paths are scrubbed. Read-only: writes nothing."
        ),
        "annotations": {"readOnlyHint": True},
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_root": {"type": "string", "description": "project to report on (defaults to this workspace)"},
                "since": {"type": "string", "description": "24h, 7d, 30d, all, or an ISO timestamp/date (default all)"},
                "harness": {"type": "string", "description": "only receipts attributed to this harness"},
                "model": {"type": "string", "description": "only receipts attributed to this model"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50,
                          "description": "contracts and recent blocks to show (default 10, max 50)"},
            },
        },
    },
    {
        "name": "cosmos_receipts",
        "title": "Cosmos receipts",
        "description": (
            "List raw Cosmos receipts, newest first, optionally filtered by kind, harness, model or time. "
            "Secrets, e-mail addresses and home paths are scrubbed. Bounded to 50 rows. Read-only: writes nothing."
        ),
        "annotations": {"readOnlyHint": True},
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_root": {"type": "string", "description": "project to read (defaults to this workspace)"},
                "kind": {"type": "string", "description": "one receipt kind, e.g. guard.blocked or context.bound"},
                "since": {"type": "string", "description": "24h, 7d, 30d, all, or an ISO timestamp/date (default all)"},
                "harness": {"type": "string", "description": "only receipts attributed to this harness"},
                "model": {"type": "string", "description": "only receipts attributed to this model"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50,
                          "description": "maximum rows (default 20, max 50)"},
            },
        },
    },
    {
        "name": "cosmos_guard_events",
        "title": "Cosmos Guard events",
        "description": (
            "List Guard block or detect events, newest first, each with the human Guard reason and a one-line "
            "command preview capped at 120 characters. Filter by rule id. Secrets, e-mail addresses and home "
            "paths are scrubbed. Read-only: writes nothing."
        ),
        "annotations": {"readOnlyHint": True},
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_root": {"type": "string", "description": "project to read (defaults to this workspace)"},
                "decision": {"type": "string", "enum": ["blocked", "detected", "all"],
                             "description": "default blocked"},
                "rule_id": {"type": "string", "description": "only events that name this rule"},
                "since": {"type": "string", "description": "24h, 7d, 30d, all, or an ISO timestamp/date (default all)"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50,
                          "description": "maximum events (default 20, max 50)"},
            },
        },
    },
    {
        "name": "cosmos_model_stats",
        "title": "Cosmos model stats",
        "description": (
            "Per harness/model scorecard: events, context binds, guard detects and blocks, block rate, "
            "verification pass/fail counts and rate, top five blocked rules, and a coverage note that separates "
            "attributed history from pre-attribution receipts. Read-only: writes nothing."
        ),
        "annotations": {"readOnlyHint": True},
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_root": {"type": "string", "description": "project to read (defaults to this workspace)"},
                "since": {"type": "string", "description": "24h, 7d, 30d, all, or an ISO timestamp/date (default all)"},
                "include_unattributed": {"type": "boolean",
                                         "description": "include the fully unattributed row (default true)"},
            },
        },
    },
]


def _attaching_payload(root: Path, args: dict[str, Any]) -> dict[str, Any]:
    """What a bind answers while the project's world is still being attached: the remembered items that
    match the task (they live in cosmos-memory.jsonl, not in the projection) and a plain status."""
    from tools.cosmos_memory import memory_records
    words = set(re.findall(r"[a-z0-9]{3,}", str(args.get("task") or "").lower()))
    items = []
    for record in memory_records(root):
        if record.get("lifecycle_state") != "active":
            continue
        if words and not (words & set(re.findall(r"[a-z0-9]{3,}", str(record.get("statement", "")).lower()))):
            continue
        items.append({"kind": record.get("knowledge_class") or "decision", "statement": record.get("statement"),
                      "source": "cosmos-memory.jsonl", "why": "remembered in this project"})
    text = ("attaching this project (first time), ready in a moment. "
            + ("Remembered items that match the task are listed. " if items else "Nothing remembered matches yet. ")
            + "Call cosmos_bind again shortly for the full bundle.")
    return {"status": "attaching", "bound": False, "project_root": str(root), "text": text,
            "items": items, "excluded": {"count": 0, "reasons": {}}}


TELEMETRY_TOOL_NAMES = ("cosmos_report", "cosmos_receipts", "cosmos_guard_events", "cosmos_model_stats")


def _telemetry_limit(value: Any, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    if number <= 0:
        return default
    return min(number, 50)


def tool_telemetry(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Read-only telemetry for any project root.

    An explicit ``project_root`` is answered without resolving or attaching a
    world, so a telemetry call never writes a file. Without one, the server's
    current project is used.
    """
    from tools import cosmos_receipts as receipts

    root_value = args.get("project_root")
    if root_value:
        root = Path(str(root_value)).expanduser()
    else:
        resolved, _status, _detail, _graph = resolve_project()
        if resolved is None:
            return {"error": "no project found; pass project_root", "is_error": True}
        root = resolved
    if not root.is_dir():
        return {"error": f"project_root is not a directory: {root}", "is_error": True}
    since = args.get("since") or "all"
    try:
        if name == "cosmos_report":
            report = receipts.build_report(
                root, since=since, harness=args.get("harness"), model=args.get("model"),
                limit=_telemetry_limit(args.get("limit"), 10),
            )
            report["tool"] = name
            return report
        if name == "cosmos_receipts":
            kind = args.get("kind")
            if kind is not None and kind not in receipts.KINDS:
                return {"error": f"unknown kind {kind!r}; use one of {', '.join(receipts.KINDS)}",
                        "is_error": True}
            loaded = receipts.load_receipts(root, since=since, kind=kind,
                                            harness=args.get("harness"), model=args.get("model"))
            rows = list(reversed(loaded["receipts"]))
            total = len(rows)
            rows = rows[:_telemetry_limit(args.get("limit"), 20)]
            return receipts.redact({
                "schema": receipts.RECEIPTS_SCHEMA,
                "receipts": rows,
                "total": total,
                "returned": len(rows),
                "truncated": len(rows) < total,
                "skipped": loaded["skipped"],
                "sources": loaded["sources"],
            })
        if name == "cosmos_guard_events":
            return receipts.build_guard_events(
                root, decision=args.get("decision") or "blocked", rule_id=args.get("rule_id"),
                since=since, limit=_telemetry_limit(args.get("limit"), 20),
            )
        if name == "cosmos_model_stats":
            include = args.get("include_unattributed", True)
            if not isinstance(include, bool):
                include = True
            return receipts.build_model_stats(root, since=since, include_unattributed=include)
    except ValueError as error:
        return {"error": str(error), "is_error": True}
    return {"error": f"unknown tool: {name}", "is_error": True}


def dispatch(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Run one tool for this request. The per-project environment (evidence and retrieval roots) is set for the
    call and restored afterwards, so one request never leaves another project's roots behind."""
    keys = (EVIDENCE_ROOT_ENV, RETRIEVAL_ROOT_ENV)
    saved = {key: os.environ.get(key) for key in keys}
    try:
        return _dispatch_request(name, args)
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _dispatch_request(name: str, args: dict[str, Any]) -> dict[str, Any]:
    try:  # unattended safety: while the owner has run `cosmos pause`, the Cosmos tools say so (Codex has no tool hook)
        from tools import cosmos_safety
        paused = cosmos_safety.pause_state()
    except Exception:  # noqa: BLE001 - a broken safety check never stops the tools
        paused = {"paused": False}
    if paused["paused"] and name in ("cosmos_bind", "cosmos_bind_context", "cosmos_remember"):
        return {"status": "paused", "paused": True, "items": [],
                "text": ("Cosmos is paused by the owner" + (f" ({paused['reason']})" if paused.get("reason") else "")
                         + ". Do not run commands or edit files: stop, tell the owner what you were about to do, and wait. "
                           "The owner runs `cosmos resume` to continue.")}
    if name in TELEMETRY_TOOL_NAMES:
        return tool_telemetry(name, args or {})
    if name == "cosmos_search" and _inbox is None and os.environ.get(RETRIEVAL_ROOT_ENV):
        # cosmos_search reads the index that COSMOS_RETRIEVAL_ROOT names. An explicit pin answers for that root, whatever
        # the working directory is; the attach gate is for the project tools, not for this read-only search.
        return tool_search(args or {})
    project_root, status, detail, _graph = resolve_project()
    if name == "cosmos_remember":
        # The memory file does not depend on the projection: a remembered item is kept while attaching or
        # after a failed attach, and it is bound once the world is ready.
        if project_root is None or status not in ("ready", "attaching", "failed"):
            return no_world_error(status, detail)
    elif status != "ready":
        if (status == "attaching" and project_root is not None and name in ("cosmos_bind", "cosmos_bind_context")
                and (args or {}).get("detail") != "governance"):
            return _attaching_payload(project_root, args or {})
        return no_world_error(status, detail)
    if project_root is not None and status == "ready" and _inbox is not None:
        # A client is connected over stdio: the evidence and retrieval roots follow the project this request is
        # about. Direct calls (tests, library use) keep their own environment.
        os.environ[EVIDENCE_ROOT_ENV] = str(project_root / ".cosmos" / "evidence")
        os.environ["COSMOS_RETRIEVAL_ROOT"] = str(project_root)
    # Tools that take a ``root`` argument default to this world, never to the
    # Cosmos checkout that happens to contain this server.
    args = {"root": str(project_root), **(args or {})}

    if name == "cosmos_open":
        return tool_open(args)
    if name == "cosmos_search":
        return tool_search(args)
    if name == "cosmos_remember":
        from tools.cosmos_memory import remember
        statement = args.get("statement")
        if not isinstance(statement, str):
            return {"error": "cosmos_remember needs a 'statement' string", "is_error": True}
        about = args.get("about", [])
        if not isinstance(about, list) or not all(isinstance(a, str) for a in about):
            return {"error": "'about' must be a list of strings (paths or terms)", "is_error": True}
        supersedes = args.get("supersedes")
        if supersedes is not None and not isinstance(supersedes, str):
            return {"error": "'supersedes' must be a memory ref string", "is_error": True}
        provenance = {"harness": CLIENT_INFO.get("name") or "unknown",
                      "session": os.environ.get("CLAUDE_SESSION_ID") or None}
        result = remember(project_root, statement, kind=args.get("kind", "decision"), about=about,
                          supersedes=supersedes, provenance=provenance)
        if result.get("status") == "rejected":
            result["is_error"] = True
        return result
    if name == "cosmos_bind":
        from tools.cosmos_bind import DEFAULT_LIMIT, bind
        task = args.get("task")
        if not isinstance(task, str) or not task.strip():
            return {"error": "cosmos_bind needs a non-empty 'task' string", "is_error": True}
        limit = args.get("limit", DEFAULT_LIMIT)
        if not isinstance(limit, int):
            return {"error": "'limit' must be an integer", "is_error": True}
        terms = args.get("terms", [])
        if not isinstance(terms, list) or not all(isinstance(t, str) for t in terms):
            return {"error": "'terms' must be a list of strings", "is_error": True}
        result = bind(project_root, task, limit=limit, terms=terms)
        if isinstance(result, dict) and result.get("status") == "success":
            from tools.cosmos_bind_record import record_last_bind  # F-011: durable record of what the agent was given
            record_last_bind(project_root, task, terms, result, harness=CLIENT_INFO.get("name") or None)
        return result
    if name == "cosmos_bind_context":
        # With a task, this is the same answer as cosmos_bind for that task (a model that asks for the
        # overview while meaning a task still gets the right items).
        if "task" in args:
            bind_args = {"task": args.get("task"), "terms": args.get("terms", [])}
            if "limit" in args:
                bind_args["limit"] = args["limit"]
            return dispatch("cosmos_bind", bind_args)
        from tools.cosmos_bind import project_summary, project_text
        detail = args.get("detail", "project")
        if detail == "governance":
            from tools.cosmos_binding import binding
            payload = binding(root=project_root)
            # LC1.21: the structured block rides alongside the rendered facts. Governance only.
            try:
                payload["world_binding"] = world_binding_block(project_root)
            except Exception as exc:  # noqa: BLE001 - visible, never silent
                payload["world_binding"] = {"bound": False, "error": f"{type(exc).__name__}: {exc}"}
            payload["detail"] = "governance"
            return payload
        if detail != "project":
            return {"error": f"unknown detail '{detail}'; use project or governance", "is_error": True}
        payload = project_summary(project_root)
        payload["text"] = project_text(project_root)
        payload["detail"] = "project"
        return payload

    # Governed-effect tools operate on durable stores of their own (evidence
    # log, blocker gate, boundary rules) and do not need a project graph, so
    # they are never gated behind graph availability.
    if name == "cosmos_propose_effect":
        return tool_propose_effect(args)
    if name == "cosmos_record_evidence":
        return tool_record_evidence(args)
    if name == "cosmos_report_blocker":
        return tool_report_blocker(args)

    # GCCM layer tools (context authority, deployment reconciler, operator
    # override gate, execution shim) likewise operate independently of the
    # project graph.
    if name == "cosmos_lease_mint":
        return tool_lease_mint(args)
    if name == "cosmos_lease_verify":
        return tool_lease_verify(args)
    if name == "cosmos_deploy_reconcile":
        return tool_deploy_reconcile(args)
    if name == "cosmos_topology_show":
        return tool_topology_show(args)
    if name == "cosmos_override_propose":
        return tool_override_propose(args)
    if name == "cosmos_override_resolve":
        return tool_override_resolve(args)
    if name == "cosmos_override_ledger":
        return tool_override_ledger(args)
    if name == "cosmos_exec":
        return tool_exec(args)

    # cosmos_act delegates to the graph-independent tool_propose_effect when
    # an action is given, so it must not be gated behind graph availability
    # in that case (only its read-only stub reply needs a graph at all).
    if name == "cosmos_act" and args.get("action"):
        return tool_propose_effect(args)

    graph = load_graph()
    if not graph and name in ("cosmos_query", "cosmos_path", "cosmos_tool", "cosmos_explain", "cosmos_act"):
        return {
            "error": "No Cosmos graph found. Open a workspace with cosmos_open or run from inside a Cosmos project.",
            "is_error": True,
        }
    if name == "cosmos_query":  return tool_query(graph, args)
    if name == "cosmos_path":   return tool_path(graph, args)
    if name == "cosmos_tool":   return tool_tool(graph, args)
    if name == "cosmos_act":    return tool_act(graph, args)
    if name == "cosmos_explain":return tool_explain(graph, args)
    return {"error": f"unknown tool: {name}", "is_error": True}


# ---------- LC1.21: structured World binding + bounded handshake text ----------

BINDING_TEXT_BUDGET_ENV = "COSMOS_MCP_BINDING_BUDGET"
DEFAULT_BINDING_TEXT_BUDGET_SECONDS = 25.0

WORK_UNIT_TRAILER_RE = re.compile(r"^Work-Unit:\s*(\S+)", re.IGNORECASE | re.MULTILINE)


def binding_text_budget_seconds() -> float:
    raw = os.environ.get(BINDING_TEXT_BUDGET_ENV, "")
    try:
        value = float(raw) if raw else DEFAULT_BINDING_TEXT_BUDGET_SECONDS
    except ValueError:
        return DEFAULT_BINDING_TEXT_BUDGET_SECONDS
    return max(0.0, value)


def _head_work_unit(project_root: Path) -> str | None:
    """The ``Work-Unit:`` trailer of HEAD — durable repo state, local git only."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(project_root), "log", "-1", "--format=%B"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
    except Exception:  # noqa: BLE001 - a missing git must degrade, never hang the handshake
        return None
    if proc.returncode != 0:
        return None
    match = WORK_UNIT_TRAILER_RE.search(proc.stdout or "")
    return match.group(1) if match else None


def world_binding_block(project_root: Path | None = None) -> dict[str, Any]:
    """Machine-readable Cosmos World binding: world / HEAD / plan / wave /
    work-unit / freshness.

    Derived from durable local state only (manifest, git, obligation ledger,
    scope-freeze policy) — never network, never prose — so it is always fast
    enough to ride the ``initialize`` handshake even when the rendered text
    degrades. Missing state is reported as ``None`` plus the source that was
    consulted, never invented.
    """
    collected_at = datetime.now(timezone.utc).isoformat()
    project = project_root or _binding_project_root()
    if project is None:
        return {
            "bound": False, "project_root": None, "collected_at": collected_at,
            "reason": "no Cosmos project found at or above the working directory",
        }
    block: dict[str, Any] = {
        "bound": False, "project_root": str(project), "collected_at": collected_at,
    }
    try:
        from tools.cosmos_session_start import world_facts

        world = world_facts(project)
        block.update({
            "bound": bool(world.get("bound")),
            "world": world.get("environment"),
            "head": world.get("head"),
            "freshness": {
                "world_stale": world.get("stale"),
                "state_revision": world.get("state_revision"),
                "collected_at": collected_at,
            },
        })
    except Exception as exc:  # noqa: BLE001 - visible degradation, never a hang
        block["world_error"] = f"{type(exc).__name__}: {exc}"
    try:
        from tools import cosmos_obligations as obl

        sources = list(obl.load_sources(project))
        registered_paths = {str(s.get("path")) for s in sources}
        wave = obl.active_wave(project)
        registry = obl.load_registry(project)
        in_progress_units = sorted({
            str(data.get("local_id"))
            for obligation in registry.values()
            for data in [obligation.to_dict()]
            if obligation.state == obl.IN_PROGRESS and data.get("local_id")
        })
        plan: str | None = None
        plan_source: str | None = None
        try:
            policy = json.loads(
                (project / "governance" / "policy" / "scope-freeze.json").read_text(encoding="utf-8")
            )
            declared = [str(p) for p in (policy.get("programme_plans") or [])]
            in_force = next((p for p in declared if p in registered_paths), None)
            if in_force:
                plan, plan_source = in_force, "governance/policy/scope-freeze.json programme_plans (plan in force)"
            elif declared:
                plan, plan_source = declared[0], "governance/policy/scope-freeze.json programme_plans (unregistered)"
        except Exception:  # noqa: BLE001 - no scope-freeze policy here: fall back to the registry
            plan = None
        if plan is None:
            launch_source = next(
                (str(s.get("path")) for s in sources if s.get("namespace") == "LAUNCH"), None
            )
            if launch_source:
                plan, plan_source = launch_source, "governance/obligations/sources.json (LAUNCH namespace)"
        head_unit = _head_work_unit(project)
        work_unit = in_progress_units[0] if len(in_progress_units) == 1 else head_unit
        block.update({
            "plan": plan,
            "plan_source": plan_source,
            "plan_registered": bool(plan and plan in registered_paths),
            "wave": wave,
            "work_unit": work_unit,
            "work_unit_sources": {
                "in_progress_obligations": in_progress_units,
                "head_commit_trailer": head_unit,
            },
        })
    except Exception as exc:  # noqa: BLE001
        block["obligation_error"] = f"{type(exc).__name__}: {exc}"
    return block


def _binding_project_root() -> Optional[Path]:
    try:
        from tools.cosmos_binding import find_project_root

        return find_project_root()
    except Exception:  # noqa: BLE001
        return None


def binding_text_with_budget(root: Path | None = None) -> tuple[str, dict[str, Any]]:
    """The shared SessionStart/MCP binding text, bounded to a handshake budget.

    The rendered text is produced by ``tools.cosmos_binding.instructions()`` —
    the *same* implementation Claude Code's SessionStart hook uses, so the two
    can never disagree. Fact collection shells out to forge/branch checks that
    can block for minutes behind a restricted network; an MCP host cannot
    consume that, so this call returns within
    ``COSMOS_MCP_BINDING_BUDGET`` seconds and says so explicitly when the text
    could not be assembled in time (degraded, never silent, never invented).
    """
    budget = binding_text_budget_seconds()
    try:
        from tools.cosmos_binding import instructions
    except Exception as exc:  # noqa: BLE001
        return (
            f"Cosmos binding unavailable ({type(exc).__name__}: {exc}); call cosmos_bind_context.",
            {"text_status": "unavailable", "budget_seconds": budget},
        )

    outcome: dict[str, Any] = {}
    started = time.monotonic()

    def _run() -> None:
        try:
            outcome["text"] = instructions(root, detail="project")
        except Exception as exc:  # noqa: BLE001 - surfaced in the handshake, never swallowed
            outcome["error"] = f"{type(exc).__name__}: {exc}"

    worker = threading.Thread(target=_run, name="cosmos-mcp-binding-text", daemon=True)
    worker.start()
    worker.join(timeout=budget)
    elapsed = round(time.monotonic() - started, 3)
    if "text" in outcome:
        return outcome["text"], {"text_status": "live", "elapsed_seconds": elapsed, "budget_seconds": budget}
    if "error" in outcome:
        return (
            f"Cosmos binding unavailable ({outcome['error']}); call cosmos_bind_context.",
            {"text_status": "error", "elapsed_seconds": elapsed, "budget_seconds": budget,
             "error": outcome["error"]},
        )
    return (
        f"Cosmos binding text did not assemble within the {budget}s MCP handshake budget "
        "(slow forge/branch fact collection); the structured world binding is attached to this "
        "initialize result as `cosmos`, and cosmos_bind_context returns the full binding. "
        "Call `python tools/cosmos.py brief` to re-bind.",
        {"text_status": "budget_exceeded", "elapsed_seconds": elapsed, "budget_seconds": budget},
    )


# ---------- JSON-RPC envelope ----------

# The MCP client's self-description from `initialize` (its name is the harness, for provenance).
CLIENT_INFO: dict[str, Any] = {}

from tools.cosmos import _package_version

SERVER_INFO = {
    "name": "cosmos-mcp-server",
    "version": _package_version(),
}

# Sent ahead of the binding in the initialize instructions, so every harness (Claude Code, Codex CLI,
# OpenCode, ...) gets the same working rules without any change to the project's committed files.
# The core rule comes first: weaker models act on the first sentence they read.
USAGE_GUIDANCE = (
    "At the start of every task call cosmos_bind(task, terms). When you make or learn a decision, call "
    "cosmos_remember. Cosmos keeps this project's decisions and rules between sessions and tools; follow the "
    "items cosmos_bind returns. If a remembered item is replaced, call cosmos_remember with supersedes set to its ref."
)

# The tools a default server exposes. A weaker model choosing among 25 tools, several with near-identical
# names and most of them governance tools that are paused, picks the wrong one; these nine are the
# working surface: five memory/search/bind tools plus four read-only telemetry tools. Everything else
# stays registered (and callable) only with COSMOS_MCP_GOVERNANCE=1.
CORE_TOOL_NAMES = ("cosmos_bind", "cosmos_remember", "cosmos_bind_context", "cosmos_search", "cosmos_query",
                   "cosmos_report", "cosmos_receipts", "cosmos_guard_events", "cosmos_model_stats")


def governance_enabled() -> bool:
    return os.environ.get("COSMOS_MCP_GOVERNANCE", "").strip().lower() in ("1", "true", "yes", "on")


def exposed_tools() -> list[dict[str, Any]]:
    """The tools this server lists and will call: the core five, or every tool with COSMOS_MCP_GOVERNANCE=1."""
    if governance_enabled():
        return TOOLS
    return [tool for tool in TOOLS if tool["name"] in CORE_TOOL_NAMES]

def handle_request(req: dict[str, Any]) -> dict[str, Any] | None:
    """Return a JSON-RPC 2.0 response dict, or None for notifications."""
    rid = req.get("id")
    method = req.get("method")
    params = req.get("params") or {}

    # JSON-RPC 2.0: notification = no id present. Do not respond.
    if "id" not in req:
        return None

    if method == "initialize":
        CLIENT_INFO.clear()
        CLIENT_INFO.update(params.get("clientInfo") or {})
        # P0.3: every MCP client receives the live World binding at connection time.
        # LC1.21: the binding is *consumable* — a structured world/HEAD/plan/wave/
        # work-unit/freshness block rides the handshake itself, and the rendered
        # text is bounded so a slow fact can never hang the host.
        global _client_supports_roots, _roots_asked, _client_roots
        _client_supports_roots = (params.get("capabilities") or {}).get("roots") is not None
        # The handshake never resolves roots or starts an attach: it only reports a world that is already there.
        # A project without a world yet is attached by its first tool call (zero-step attach).
        project_root, status, _detail, _graph = resolve_project(use_roots=False, attach=False)
        if status != "ready" or project_root is None:
            binding_text = USAGE_GUIDANCE
            text_meta = {"text_status": "no_attached_world_yet"}
            block = {"bound": False, "project_root": None,
                     "reason": "no attached world yet; the first tool call attaches this project"}
        else:
            # The structured block first: it imports the binding modules on this thread, so the
            # background text thread started below cannot race it into a partial import.
            # Project-first: world and HEAD only. Governance is not part of the handshake.
            try:
                from tools.cosmos_bind import project_summary
                block = project_summary(project_root)
            except Exception as exc:  # noqa: BLE001 - the block must degrade, never break the handshake
                block = {"bound": False, "project_root": str(project_root), "error": f"{type(exc).__name__}: {exc}"}
            binding_text, text_meta = binding_text_with_budget(project_root)
        block["text_status"] = text_meta.get("text_status")
        block["text_elapsed_seconds"] = text_meta.get("elapsed_seconds")
        return {
            "jsonrpc": "2.0", "id": rid,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": SERVER_INFO,
                "capabilities": {"tools": {"listChanged": False}},
                "instructions": binding_text if binding_text.startswith(USAGE_GUIDANCE) else USAGE_GUIDANCE + "\n\n" + binding_text,
                "cosmos": block,
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}

    if method == "notifications/roots/list_changed":
        _forget_client_roots()
        return None

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": exposed_tools()}}

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if name not in {tool["name"] for tool in exposed_tools()}:
            result = {"is_error": True, "error": f"tool {name!r} is not enabled on this server; "
                                                 "set COSMOS_MCP_GOVERNANCE=1 to enable the governance tools"}
        else:
            result = dispatch(name, arguments)
        # MCP convention: result is a content array; we keep the JSON-RPC
        # result compact and let the caller parse it.
        return {
            "jsonrpc": "2.0", "id": rid,
            "result": {
                "content": [{"type": "text", "text": json.dumps(result, indent=2)}],
                "isError": bool(result.get("is_error")) if isinstance(result, dict) else False,
            },
        }

    return {
        "jsonrpc": "2.0", "id": rid,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def claim_stdin_for_rpc() -> Any:
    """Move the JSON-RPC request stream off fd 0 and point fd 0 at the null device.

    Child processes (git, hooks, probes) inherit fd 0. A child that reads it would
    consume protocol lines meant for this server, and a request would then never be
    answered. The server reads requests from a duplicate of the pipe instead.
    """
    rpc_fd = os.dup(0)
    null_fd = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null_fd, 0)
    os.close(null_fd)
    return os.fdopen(rpc_fd, "r", encoding="utf-8")


def serve_stdio(stream: Any = None) -> None:
    """Read newline-delimited JSON-RPC requests, write responses to stdout.

    Messages that arrive while the server waits for the client's reply to roots/list are queued and served
    next, in order, so no request is lost while a tool call asks the client for its workspace.
    """
    global _inbox
    _inbox = iter(stream if stream is not None else sys.stdin)
    while True:
        if _pending:
            req = _pending.pop(0)
        else:
            try:
                line = next(_inbox)
            except StopIteration:
                break
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError as e:
                _write_message({"jsonrpc": "2.0", "id": None,
                                "error": {"code": -32700, "message": f"Parse error: {e}"}})
                continue
        try:
            resp = handle_request(req)
        except Exception as exc:  # noqa: BLE001 - one bad request must not end the session for the client
            request_id = req.get("id") if isinstance(req, dict) else None
            if request_id is None:
                sys.stderr.write(f"cosmos-mcp-server: {type(exc).__name__}: {exc}\n")
                continue
            resp = {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32603, "message": f"{type(exc).__name__}: {exc}"}}
        if resp is None:
            continue
        _write_message(resp)


def main() -> int:
    if any(arg in ("-h", "--help") for arg in sys.argv[1:]):
        print(__doc__.strip())
        return 0
    # The world is resolved per request (the client's roots, then the working directory), so startup only
    # tells the operator what this process will serve first.
    root, status, detail, _graph = resolve_project(use_roots=False, attach=False)
    if status != "ready":
        sys.stderr.write(f"cosmos-mcp-server: {no_world_error(status, detail)['error']}\n")
    serve_stdio(claim_stdin_for_rpc())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
