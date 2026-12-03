#!/usr/bin/env python3
"""Continuation enforcement — agents do not stop while the next task is known (P2.1, EXECUTION-PROTOCOL §18).

Claude Code runs the lifecycle ``Stop`` hook whenever the agent finishes a turn.
This module decides whether that stop is allowed. The agent is sent back to
work — ``{"decision": "block", "reason": ...}`` — when all of these hold:

* a current task is declared in the World (``tools/cosmos_session_start``);
* no decision recorded by ``tools/cosmos_decisions.py`` requires the operator
  and blocks all remaining work (``OPERATOR_REQUIRED`` + ``STOP``); parked
  operator decisions do not stop work — the agent continues other tasks;
* the operator has not paused work: no pause set from an interactive terminal
  and the operator's latest prompt is not an explicit stop/pause instruction;
* the agent is still making progress: consecutive continuation blocks with no
  change in HEAD, uncommitted paths or the tracker are treated as a stall, the
  stop is allowed and the stall is recorded.

When the agent's last message asks the operator a question and no recorded
decision requires the operator, the block reason cites §18 instead: decide
LOW/MEDIUM risk choices yourself, record the decision, and continue.

The mode lives in ``governance/policy/decision-autonomy.json``
(``continuation.mode``: ``block`` or ``detect``). Every evaluation is appended
to ``.cosmos/sessions/continuation.jsonl``. Claude Code additionally caps
consecutive Stop-hook blocks, so enforcement can never loop forever.

CLI::

    python tools/cosmos_continuation.py pause  [--root .] [--reason "..."]   # interactive terminal only
    python tools/cosmos_continuation.py resume [--root .]
    python tools/cosmos_continuation.py status [--root .]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

LOG_RELATIVE = Path(".cosmos") / "sessions" / "continuation.jsonl"
STATE_RELATIVE = Path(".cosmos") / "sessions" / "continuation"
PAUSE_RELATIVE = Path(".cosmos") / "sessions" / "pause.json"
MAX_STALLED_BLOCKS = 2
STOP_PROMPT_RE = re.compile(
    r"^\s*(stop|pause|halt|hold( on| off)?|wait|don'?t continue|do not continue|stop working|pause work|that'?s all|end( the)? session)\b[\s.!]*",
    re.IGNORECASE)
QUESTION_CUE_RE = re.compile(r"\b(you|your|should i|shall i|do you|would you|which (one|option)|what do you)\b", re.IGNORECASE)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe(session_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", session_id)[:128] or "unknown"


def policy_mode(root: Path) -> str:
    try:
        policy = json.loads((root / "governance" / "policy" / "decision-autonomy.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "detect"
    mode = str((policy.get("continuation") or {}).get("mode") or "detect")
    return mode if mode in ("block", "detect") else "detect"


# --------------------------------------------------------------------------- transcript


def _text_blocks(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def last_messages(transcript_path: str | None, tail_bytes: int = 2_000_000) -> dict[str, str | None]:
    """Last assistant text and last operator prompt (typed prompt or mid-turn queued message)."""
    result: dict[str, str | None] = {"assistant": None, "operator": None}
    if not transcript_path:
        return result
    path = Path(transcript_path)
    if not path.is_file():
        return result
    with open(path, "rb") as handle:
        size = path.stat().st_size
        handle.seek(max(0, size - tail_bytes))
        lines = handle.read().decode("utf-8", errors="replace").splitlines()
    for line in lines:
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(entry, dict):
            continue
        kind = entry.get("type")
        if kind == "assistant":
            text = _text_blocks((entry.get("message") or {}).get("content"))
            if text.strip():
                result["assistant"] = text
        elif kind == "user" and not entry.get("toolUseResult"):
            content = (entry.get("message") or {}).get("content")
            if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
                continue
            text = _text_blocks(content)
            if text.strip() and not text.lstrip().startswith("<"):
                result["operator"] = text
        elif kind == "queue-operation" and entry.get("operation") == "enqueue" and isinstance(entry.get("content"), str):
            result["operator"] = entry["content"]
    return result


def asks_operator(text: str | None) -> bool:
    if not text:
        return False
    paragraphs = [p.strip() for p in text.strip().split("\n\n") if p.strip()]
    if not paragraphs:
        return False
    final = paragraphs[-1]
    return final.rstrip("*_ `").endswith("?") and bool(QUESTION_CUE_RE.search(final))


# --------------------------------------------------------------------------- state


def pause(root: Path, reason: str, *, interactive: bool) -> dict[str, Any]:
    if not interactive:
        raise PermissionError("work can only be paused by the operator from an interactive terminal")
    record = {"paused_at": _utc_now(), "reason": reason, "channel": "operator-console"}
    path = root / PAUSE_RELATIVE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return record


def resume(root: Path) -> bool:
    path = root / PAUSE_RELATIVE
    if path.is_file():
        path.unlink()
        return True
    return False


def _progress_fingerprint(root: Path) -> dict[str, Any]:
    from tools import cosmos_session_start as session

    head =session._git(root, "rev-parse", "HEAD").stdout.strip()
    tracker = root / "docs" / "plans" / "2026-09-16-ASSURANCE-KERNEL-TRACKER.md"
    digest = hashlib.sha256(tracker.read_bytes()).hexdigest() if tracker.is_file() else None
    backlog_hasher = hashlib.sha256()
    has_backlog = False
    for rel in (("docs", "backlog.json"), ("docs", "handover.json")):
        candidate = root.joinpath(*rel)
        if candidate.is_file():
            has_backlog = True
            backlog_hasher.update(candidate.name.encode("utf-8") + b"\0" + candidate.read_bytes() + b"\0")
    backlog_digest = backlog_hasher.hexdigest() if has_backlog else None
    status = session._git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all").stdout
    # Cosmos runtime state (this hook's own log and state included) is not work progress.
    entries = sorted(e for e in status.split("\0") if len(e) > 3 and not e[3:].replace("\\", "/").startswith(".cosmos/"))
    return {"head": head, "work_entries": len(entries), "status_digest": hashlib.sha256("\0".join(entries).encode("utf-8")).hexdigest(),
            "tracker_digest": digest, "backlog_digest": backlog_digest}


def _load_state(root: Path, session_id: str) -> dict[str, Any]:
    path = root / STATE_RELATIVE / f"{_safe(session_id)}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_state(root: Path, session_id: str, state: dict[str, Any]) -> None:
    path = root / STATE_RELATIVE / f"{_safe(session_id)}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")


def _record(root: Path, entry: dict[str, Any]) -> None:
    path = root / LOG_RELATIVE
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps({"schema": "cosmos.continuation/1", "at": _utc_now(), **entry}, sort_keys=True) + "\n")


# --------------------------------------------------------------------------- decision


def evaluate(root: Path, payload: dict[str, Any]) -> dict[str, Any]:
    """Return {"allow": bool, "reason": str, ...}. Never raises."""
    session_id = str(payload.get("session_id") or "unknown")
    try:
        mode = policy_mode(root)
        if (root / PAUSE_RELATIVE).is_file():
            return {"allow": True, "reason": "operator paused work from the console", "mode": mode}
        messages = last_messages(payload.get("transcript_path"))
        if messages["operator"] and STOP_PROMPT_RE.match(messages["operator"]):
            return {"allow": True, "reason": "operator's latest prompt asks to stop or pause", "mode": mode}

        try:
            from tools import cosmos_decisions as decisions

            blocking = [p for p in decisions.pending(root) if p.get("handling") == "STOP"]
            parked = [p for p in decisions.pending(root) if p.get("handling") != "STOP"]
        except Exception:
            blocking, parked = [], []
        if blocking:
            return {"allow": True, "reason": f"decision {blocking[-1]['decision_id']} blocks all remaining work until the operator decides",
                    "mode": mode}

        from tools import cosmos_session_start as session

        task = session.current_task_facts(root)
        if not task.get("declared"):
            return {"allow": True, "reason": "no current task is declared in the World", "mode": mode}

        fingerprint = _progress_fingerprint(root)
        state = _load_state(root, session_id)
        stalled = state.get("stalled_blocks", 0) + 1 if (payload.get("stop_hook_active") and state.get("fingerprint") == fingerprint) else 0
        if stalled >= MAX_STALLED_BLOCKS:
            _save_state(root, session_id, {"fingerprint": fingerprint, "stalled_blocks": 0})
            return {"allow": True, "reason": f"stalled: {stalled} continuation blocks without progress (no change in HEAD, "
                                             "working tree or tracker); stop allowed and recorded", "mode": mode, "stalled": True}
        _save_state(root, session_id, {"fingerprint": fingerprint, "stalled_blocks": stalled})

        parked_note = (f" {len(parked)} decision(s) are parked for the operator; do not wait on them — continue other work."
                       if parked else "")
        if asks_operator(messages["assistant"]):
            reason = ("Do not stop to ask the operator. No recorded decision requires the operator (EXECUTION-PROTOCOL §18): "
                      "choose the option that makes Cosmos stronger and aligns closest to its documentation, record it with "
                      "`python tools/cosmos_decisions.py decide <envelope.json>`, and continue. Ask only if that returns "
                      f"OPERATOR_REQUIRED. Current task: {task['objective']}.{parked_note}")
        elif task.get("generated"):
            reason = (f"Do not stop: the next task is known and nothing blocking awaits the operator (EXECUTION-PROTOCOL §18). "
                      f"Continue with the current task: {task['objective']} [{task.get('source')}]. "
                      f"When the milestone is ready, push the branch and open or update its gate PR "
                      f"(never edit backlog status or handover duties by hand), then continue with the next backlog item.{parked_note}")
        else:
            reason = (f"Do not stop: the next task is known and nothing blocking awaits the operator (EXECUTION-PROTOCOL §18). "
                      f"Continue with the current task: {task['objective']} [{task.get('source')}]. When it is done, update the "
                      f"tracker and continue with the next one.{parked_note}")
        return {"allow": False, "reason": reason, "mode": mode, "task": task["objective"]}
    except Exception as exc:  # enforcement failure must never trap the agent
        return {"allow": True, "reason": f"continuation check failed ({type(exc).__name__}: {exc}); stop allowed", "error": True}


def stop_hook_output(root: Path, payload: dict[str, Any]) -> str:
    """Stdout for the Stop hook: a block decision in block mode, nothing otherwise."""
    verdict = evaluate(root, payload)
    enforce = not verdict["allow"] and verdict.get("mode") == "block"
    try:
        _record(root, {"session_id": payload.get("session_id"), "stop_hook_active": bool(payload.get("stop_hook_active")),
                       "allowed": verdict["allow"], "enforced": enforce, **{k: v for k, v in verdict.items() if k != "allow"}})
    except Exception:
        pass
    # Firing record for the autonomous-continuation capability (LC1.33 G3):
    # every real Stop the harness fires runs this evaluation, so the record
    # proves the controller fired — blocked or allowed — not merely that the
    # module exists. Appended best-effort; never disturbs the decision.
    try:
        from tools import cosmos_session_start as session

        session.record_trigger(
            root, session.TRIGGER_CAP_CONTINUATION, "hook:Stop",
            "stop-blocked" if enforce else "stop-allowed",
            source="tools/cosmos_continuation.py stop_hook_output", event="Stop",
            session_id=payload.get("session_id"),
            detail={k: v for k, v in {
                "mode": verdict.get("mode"),
                "allowed": verdict["allow"],
                "enforced": enforce,
                "stalled": verdict.get("stalled"),
                "reason": verdict.get("reason"),
                "error": verdict.get("error"),
            }.items() if v is not None},
        )
    except Exception:
        pass
    return json.dumps({"decision": "block", "reason": verdict["reason"]}) if enforce else ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cosmos continuation enforcement (P2.1)")
    parser.add_argument("--root", default=".")
    sub = parser.add_subparsers(dest="command", required=True)
    p_pause = sub.add_parser("pause")
    p_pause.add_argument("--reason", default="operator pause")
    sub.add_parser("resume")
    sub.add_parser("status")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        if args.command == "pause":
            interactive = bool(sys.stdin and sys.stdin.isatty() and sys.stdout and sys.stdout.isatty())
            print(json.dumps(pause(root, args.reason, interactive=interactive), indent=2))
        elif args.command == "resume":
            print("resumed" if resume(root) else "work was not paused")
        else:
            print(json.dumps({"mode": policy_mode(root), "paused": (root / PAUSE_RELATIVE).is_file()}, indent=2))
        return 0
    except PermissionError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
