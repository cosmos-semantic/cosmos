"""Cosmos cross-harness continuity flagship demo (PV-C4).

Packages the certified continuity mechanics (P4.05 cold replacement,
P7.01 matrix benchmark) as a repeatable, scripted demonstration:

    Claude Code  →  Cline  →  Codex
         ↓            ↓          ↓
    same World.  same Task.  same evidence.

Three harness sessions act on one durable Task. Between sessions the
process "dies": the in-memory chain cache is dropped and the successor
session resumes cold from durable state alone — exactly the I-10
cold-start recoverability guarantee. After every handoff the demo
verifies:

  WORLD   identity hash unchanged (the World survives the agent);
  TASK    every effect is scoped to the same durable Task;
  EVIDENCE the SHA-256 effect chain still verifies end to end.

The demo runs entirely inside a sandbox directory (its own graph.json and
effect log); it never touches canonical World state. Actors here are the
durable actor identities the certified harness profiles emit — this is a
demonstration of the continuity mechanics, not a live multi-vendor
integration test; the certification itself lives in
runtime/tests/test_continuation.py and the P7.01 matrix evidence.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tools import cosmos_studio_app
from tools.cosmos_delta import load_effect_log

DEMO_REPORT_SCHEMA = "cosmos.continuity-demo/1"
DEMO_TASK_REF = "cosmos:task:continuity-demo"

SESSIONS = [
    {"actor": "harness:claude-code", "effect": "terminal.exec",
     "parameter": {"command": "echo session-one"}},
    {"actor": "harness:cline", "effect": "workspace.patch",
     "parameter": {"path": "src/app.py"}},
    {"actor": "harness:codex", "effect": "terminal.exec",
     "parameter": {"command": "echo session-three"}},
]

_EMPTY_WORLD_DIGEST = hashlib.sha256(b"cosmos:empty-world").hexdigest()


def _world_hash(graph_path: Path) -> str:
    """Stable World identity hash over the demo graph bytes."""
    if graph_path.exists():
        return hashlib.sha256(graph_path.read_bytes()).hexdigest()
    return _EMPTY_WORLD_DIGEST


def run_continuity_demo(directory: Path | str | None = None) -> dict[str, Any]:
    """Run the cross-harness continuity demo inside a sandbox directory.

    Returns a cosmos.continuity-demo/1 report. Writes only inside the
    sandbox; canonical World state is untouched.
    """
    directory = Path(directory) if directory else Path(
        tempfile.mkdtemp(prefix="cosmos-continuity-demo-"))
    directory.mkdir(parents=True, exist_ok=True)
    graph_path = directory / "graph.json"
    graph_path.write_text(json.dumps({"nodes": [], "demo": True}),
                          encoding="utf-8")
    log_path = directory / "effect-log.jsonl"

    old_env = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
    os.environ["COSMOS_STUDIO_EFFECT_LOG"] = str(log_path)
    cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
    try:
        from tools.cosmos_studio_app import _now_iso
        appender = cosmos_studio_app._append_effect_event
        world_before = _world_hash(graph_path)
        sessions: list[dict[str, Any]] = []
        for index, session in enumerate(SESSIONS, start=1):
            if index > 1:
                # Cold handoff: the process died. The successor session
                # resumes from durable state alone (I-10).
                cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
            effect_id = f"cosmos:effect:demo-{index}"
            scope = {"action": session["effect"],
                     "task_ref": DEMO_TASK_REF,
                     **session["parameter"]}
            appender("submitted", effect_id, scope,
                     _now_iso(), session["actor"])
            appender("approved", effect_id, scope,
                     _now_iso(), "cosmos:user")
            appender("completed", effect_id, scope,
                     _now_iso(), "cosmos:studio")
            world_after = _world_hash(graph_path)
            chain = cosmos_studio_app.verify_effect_log()
            sessions.append({
                "session": index,
                "actor": session["actor"],
                "effect_id": effect_id,
                "world_identity": ("unchanged"
                                   if world_before == world_after else "CHANGED"),
                "evidence_chain": ("valid" if chain["valid"]
                                   else f"INVALID at sequence "
                                        f"{chain['broken_at_sequence']}"),
                "cold_reload": index > 1,
            })
        events = load_effect_log(log_path)
        task_refs = {e.get("scope", {}).get("task_ref") for e in events}
        chain = cosmos_studio_app.verify_effect_log()
        world_identity = ("unchanged" if all(
            s["world_identity"] == "unchanged" for s in sessions) else "CHANGED")
        task_preserved = task_refs == {DEMO_TASK_REF}
        report = {
            "schema": DEMO_REPORT_SCHEMA,
            "generated_at": datetime.now(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"),
            "demo_task_ref": DEMO_TASK_REF,
            "sessions": sessions,
            "world_identity": world_identity,
            "task_preserved": task_preserved,
            "evidence_events": len(events),
            "evidence_chain_valid": chain["valid"],
            "verdict": ("PASS" if (world_identity == "unchanged"
                                   and task_preserved
                                   and chain["valid"]) else "FAIL"),
        }
    finally:
        if old_env is None:
            os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
        else:
            os.environ["COSMOS_STUDIO_EFFECT_LOG"] = old_env
        cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
    return report


def render_demo_report(report: dict[str, Any]) -> str:
    """Render the demo transcript shown to operators and prospects."""
    lines = ["COSMOS CONTINUITY DEMO — cross-harness handoff",
             "  kill the agent. switch the harness. keep the World.",
             ""]
    for session in report["sessions"]:
        marker = "  (cold process replacement)" if session["cold_reload"] else ""
        lines.append(
            f"  session {session['session']}: {session['actor']:<22} "
            f"WORLD: {session['world_identity']:<9} "
            f"EVIDENCE CHAIN: {session['evidence_chain']}{marker}")
    lines += [
        "",
        f"  TASK: {report['demo_task_ref']} — "
        f"{'preserved across all sessions' if report['task_preserved'] else 'NOT preserved'}",
        f"  EVIDENCE: {report['evidence_events']} chained events, "
        f"chain {'valid' if report['evidence_chain_valid'] else 'INVALID'}",
        f"  WORLD IDENTITY: {report['world_identity']}",
        f"  VERDICT: {report['verdict']}",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Cosmos cross-harness continuity flagship demo (PV-C4)")
    parser.add_argument("--directory", type=Path, default=None,
                        help="sandbox directory (default: a fresh temp dir)")
    args = parser.parse_args()
    report = run_continuity_demo(args.directory)
    print(render_demo_report(report))
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())

