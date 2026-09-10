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
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

# ---------- graph discovery ----------

def resolve_graph_path() -> Path | None:
    """Locate .cosmos/graph.json, falling back to Cosmos repo root if cwd has none."""
    env = os.environ.get("COSMOS_GRAPH")
    if env:
        p = Path(env)
        if p.is_file():
            return p

    cwd = Path.cwd()
    for parent in [cwd, *cwd.parents]:
        candidate = parent / ".cosmos" / "graph.json"
        if candidate.is_file():
            return candidate

    # Fallback to the Cosmos repository root containing this server script
    repo_candidate = _ROOT / ".cosmos" / "graph.json"
    if repo_candidate.is_file():
        return repo_candidate

    return None


def load_graph() -> list[dict[str, Any]]:
    """Read the latest graph dynamically. Returns empty list if uninitialized."""
    p = resolve_graph_path()
    if p and p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return []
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


def tool_act(graph: list[dict[str, Any]], args: dict[str, Any]) -> dict[str, Any]:
    """Read-only stub. AC-016 deliberately does not expose write authority.
    Returning an explicit error is the conservative answer — callers should
    know that capability invocation lives in the operator CLI, not here."""
    return {
        "error": "cosmos_act is not exposed by the read-only Cosmos MCP server. "
                 "Use the Cosmos operator CLI (cosmos15_operator.py) for "
                 "captures, context bundles, and any state-changing actions.",
        "is_error": True,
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
]


def dispatch(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "cosmos_open":
        return tool_open(args)
    graph = load_graph()
    if not graph and name in ("cosmos_query", "cosmos_path", "cosmos_tool", "cosmos_explain"):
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


# ---------- JSON-RPC envelope ----------

SERVER_INFO = {
    "name": "cosmos-mcp-server",
    "version": "1.5.0",
}

def handle_request(req: dict[str, Any]) -> dict[str, Any] | None:
    """Return a JSON-RPC 2.0 response dict, or None for notifications."""
    rid = req.get("id")
    method = req.get("method")
    params = req.get("params") or {}

    # JSON-RPC 2.0: notification = no id present. Do not respond.
    if "id" not in req:
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0", "id": rid,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": SERVER_INFO,
                "capabilities": {"tools": {"listChanged": False}},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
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


def serve_stdio() -> None:
    """Read newline-delimited JSON-RPC from stdin, write to stdout."""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as e:
            sys.stdout.write(json.dumps({
                "jsonrpc": "2.0", "id": None,
                "error": {"code": -32700, "message": f"Parse error: {e}"},
            }) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_request(req)
        if resp is None:
            continue
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()


def main() -> int:
    serve_stdio()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
