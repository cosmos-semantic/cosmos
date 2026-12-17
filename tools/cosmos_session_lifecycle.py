#!/usr/bin/env python3
"""Cosmos session lifecycle — unfinished work never disappears silently (W0.5.08, decisions D9/D23).

Two distinct behaviors run through this module, and they must not be confused:

* **The ``Stop`` path BLOCKS** (live since W0.5.17c / P2.1, not detection-only):
  after recording the heartbeat it hands the payload to
  :func:`tools.cosmos_continuation.stop_hook_output`, and in ``block`` mode —
  the shipped ``governance/policy/decision-autonomy.json`` sets
  ``continuation.mode: "block"`` — a stop while the next task is known returns
  ``{"decision": "block", "reason": ...}`` and sends the agent back to work
  (EXECUTION-PROTOCOL §18). The ``detect`` mode of that policy is what merely
  records; this checkout runs ``block``.
* **Detection and preservation** (record-only, no decision control): everything
  is recorded and surfaced at the next SessionStart:

* ``Stop`` (every agent turn end) appends a cheap heartbeat: HEAD, uncommitted
  paths, unpushed commits.
* ``SessionEnd`` appends an end snapshot: the same facts, the obligations that
  sources newly claim done without certification since the session started,
  and — when the working tree has uncommitted changes — a checkpoint commit
  preserved at ``refs/cosmos/checkpoints/<session>`` (built through a temporary
  index; the operator's index, branch and working tree are untouched; never
  pushed). Claude Code exposes no blocking decision on SessionEnd, so this
  side can only record and preserve — it does not stay "detect-only" by choice.
* ``SessionStart`` (``tools/cosmos_session_start.py``) saves the session's
  baseline of claimed obligations and reports:

  - sessions that started but never ended cleanly (no ``SessionEnd``, quiet
    for longer than ``UNCLEAN_AFTER_SECONDS``) with their last known state;
  - other sessions active recently (parallel agents);
  - sessions that ended cleanly but left uncommitted work or uncertified
    completion claims.

  Each finding is reported once and then marked reported in the event log.

Honest limits: a killed terminal produces no ``SessionEnd`` (that is exactly
what "unclean" detects); a session that never had hooks installed is invisible.

CLI::

    python tools/cosmos_session_lifecycle.py hook Stop --root <project>
    python tools/cosmos_session_lifecycle.py hook SessionEnd --root <project>
    python tools/cosmos_session_lifecycle.py report [--root .]
    python tools/cosmos_session_lifecycle.py install <project> | uninstall <project>
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import cosmos_session_start as session_start  # noqa: E402

HOOK_MARKER = "cosmos_session_lifecycle.py"
STOP_TIMEOUT_SECONDS = 15
END_TIMEOUT_SECONDS = 60
STATE_RELATIVE = Path(".cosmos") / "sessions" / "state"
CHECKPOINT_REF_PREFIX = "refs/cosmos/checkpoints/"
UNCLEAN_AFTER_SECONDS = 30 * 60
REPORT_WINDOW_SECONDS = 7 * 86400
MAX_REPORTED = 5
# No dots: git ref names reject ".." and path segments must not start with ".".
SESSION_ID_RE = re.compile(r"[^A-Za-z0-9_-]")


def _parse_ts(value: Any) -> float | None:
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def _safe_session(session_id: str) -> str:
    return SESSION_ID_RE.sub("_", session_id)[:128] or "unknown"


def read_events(root: Path) -> list[dict[str, Any]]:
    path = root / session_start.EVENTS_RELATIVE
    if not path.is_file():
        return []
    events = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue  # a torn line from a concurrent append must not hide every other session
        if isinstance(event, dict):
            events.append(event)
    return events


# --------------------------------------------------------------------------- obligations baseline


def live_claimed_uncertified(root: Path) -> list[str]:
    """Obligations whose current sources all say done, minus certified/cancelled closures."""
    if not (root / "governance" / "obligations" / "sources.json").is_file():
        return []
    from tools import cosmos_obligations as obl

    registry = obl.load_registry(root)
    citations, _missing = obl.extract_all(root)
    states: dict[str, set[str]] = {}
    for citation in citations:
        states.setdefault(citation.obligation_id, set()).add(citation.state)
    claimed = []
    for oid, found in states.items():
        closure = registry[oid].closure if oid in registry else None
        if closure:
            continue
        if obl.CITE_DONE in found and found <= {obl.CITE_DONE, obl.CITE_DECLARED}:
            claimed.append(oid)
    return sorted(claimed)


def save_baseline(root: Path, session_id: str) -> None:
    path = root / STATE_RELATIVE / f"{_safe_session(session_id)}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():  # resume/compact keep the original baseline
        return
    path.write_text(json.dumps({"session_id": session_id, "at": session_start._utc_now(),
                                "claimed_uncertified": live_claimed_uncertified(root)}), encoding="utf-8")


def newly_claimed(root: Path, session_id: str) -> list[str] | None:
    path = root / STATE_RELATIVE / f"{_safe_session(session_id)}.json"
    if not path.is_file():
        return None  # no baseline: the session started before hooks were installed
    baseline = set(json.loads(path.read_text(encoding="utf-8")).get("claimed_uncertified") or [])
    return sorted(set(live_claimed_uncertified(root)) - baseline)


# --------------------------------------------------------------------------- hooks


def _payload(raw: str) -> tuple[dict[str, Any], str | None]:
    try:
        data = json.loads(raw or "{}")
        return (data if isinstance(data, dict) else {}), None
    except json.JSONDecodeError:
        return {}, "hook input was not valid JSON"


def _tree_event(root: Path) -> dict[str, Any]:
    facts = session_start.working_tree_facts(root)
    head = session_start._git(root, "rev-parse", "HEAD").stdout.strip()
    return {"head": head, "branch": facts["branch"], "uncommitted": facts["uncommitted"],
            "unpushed": facts["unpushed"], "upstream": facts["upstream"]}


def checkpoint(root: Path, session_id: str) -> dict[str, Any] | None:
    from tools.cosmos_check_runner import snapshot_target

    snapshot = snapshot_target(root)
    if not snapshot.includes_uncommitted:
        return None
    ref = CHECKPOINT_REF_PREFIX + _safe_session(session_id)
    updated = session_start._git(root, "update-ref", "-m", f"cosmos session checkpoint {session_id}", ref, snapshot.commit)
    if updated.returncode != 0:
        return {"error": f"update-ref failed: {updated.stderr.strip()}"}
    return {"ref": ref, "commit": snapshot.commit, "excluded_paths": list(snapshot.excluded_paths)}


def handle_hook(root: Path, event_name: str, raw_input: str) -> str:
    """Record a Stop or SessionEnd event and return the hook's stdout. Never raises.

    Stop may return a continuation block (tools/cosmos_continuation.py, P2.1).
    """
    payload, input_error = _payload(raw_input)
    session_id = str(payload.get("session_id") or "unknown")
    event: dict[str, Any] = {"schema": session_start.EVENT_SCHEMA, "at": session_start._utc_now(),
                             "harness": "claude-code", "session_id": session_id}
    if input_error:
        event["input_error"] = input_error
    try:
        if event_name == "Stop":
            event.update({"event": "turn_end", "stop_hook_active": bool(payload.get("stop_hook_active"))})
            event.update(_tree_event(root))
        elif event_name == "SessionEnd":
            event.update({"event": "session_end", "reason": payload.get("reason")})
            event.update(_tree_event(root))
            try:
                event["newly_claimed_uncertified"] = newly_claimed(root, session_id)
            except Exception as exc:
                event["newly_claimed_error"] = f"{type(exc).__name__}: {exc}"
            if event["uncommitted"]:
                try:
                    event["checkpoint"] = checkpoint(root, session_id)
                except Exception as exc:
                    event["checkpoint"] = {"error": f"{type(exc).__name__}: {exc}"}
        else:
            event.update({"event": "lifecycle_error", "error": f"unsupported hook event {event_name!r}"})
    except Exception as exc:
        event.update({"event": event.get("event", "lifecycle_error"), "error": f"{type(exc).__name__}: {exc}"})
    try:
        session_start.record_event(root, event)
    except Exception:
        pass  # a heartbeat that cannot be appended must not fail the hook (the Stop decision is returned next)
    # Firing record for the session-lifecycle-detection capability (LC1.33 G3):
    # the lifecycle path appends one machine-matched line per real Stop or
    # SessionEnd the harness fires, success or failure.
    session_start.record_trigger(
        root, session_start.TRIGGER_CAP_LIFECYCLE, f"hook:{event_name}",
        "lifecycle-error" if event.get("error") else {"Stop": "heartbeat-recorded",
                                                      "SessionEnd": "session-end-recorded"}.get(event_name, "lifecycle-error"),
        source="tools/cosmos_session_lifecycle.py handle_hook", event=event_name,
        session_id=session_id,
        detail={k: v for k, v in {
            "head": event.get("head"),
            "uncommitted": event.get("uncommitted"),
            "checkpoint_ref": (event.get("checkpoint") or {}).get("ref") if isinstance(event.get("checkpoint"), dict) else None,
            "error": event.get("error"),
        }.items() if v is not None},
    )
    if event_name != "Stop":
        return ""
    try:  # P2.1: refuse the stop while the next task is known (EXECUTION-PROTOCOL §18)
        from tools import cosmos_continuation

        return cosmos_continuation.stop_hook_output(root, payload)
    except Exception:
        return ""


# --------------------------------------------------------------------------- reporting


def analyse(root: Path, current_session_id: str | None = None, now: float | None = None) -> dict[str, Any]:
    """Classify recent sessions from the event log (pure read)."""
    now = now if now is not None else datetime.now(timezone.utc).timestamp()
    events = read_events(root)
    reported = set()
    sessions: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        if event.get("event") == "lifecycle_reported":
            reported.update(event.get("keys") or [])
            continue
        sid = event.get("session_id")
        if not sid or sid == "unknown" or event.get("event") not in ("session_start", "turn_end", "session_end"):
            continue
        sessions.setdefault(str(sid), []).append(event)

    unclean, active, dirty_ends = [], [], []
    for sid, session_events in sessions.items():
        if sid == current_session_id:
            continue
        last = session_events[-1]
        last_at = _parse_ts(last.get("at"))
        if last_at is None or now - last_at > REPORT_WINDOW_SECONDS:
            continue
        with_tree = next((e for e in reversed(session_events) if "uncommitted" in e), {})
        started = next((e for e in session_events if e.get("event") == "session_start"), {})
        summary = {
            "session_id": sid, "last_event": last.get("event"), "last_at": last.get("at"),
            "idle": session_start._age(now - last_at), "model": started.get("model"),
            "head": with_tree.get("head"), "uncommitted": with_tree.get("uncommitted"), "unpushed": with_tree.get("unpushed"),
        }
        if last.get("event") == "session_end":
            claims = last.get("newly_claimed_uncertified") or []
            if (last.get("uncommitted") or claims) and f"end:{sid}:{last.get('at')}" not in reported:
                summary.update({"key": f"end:{sid}:{last.get('at')}", "checkpoint": (last.get("checkpoint") or {}).get("ref"),
                                "newly_claimed_uncertified": claims, "reason": last.get("reason")})
                dirty_ends.append(summary)
        elif now - last_at < UNCLEAN_AFTER_SECONDS:
            active.append(summary)
        elif f"unclean:{sid}:{last.get('at')}" not in reported:
            summary["key"] = f"unclean:{sid}:{last.get('at')}"
            unclean.append(summary)
    order = lambda item: item["last_at"] or ""  # noqa: E731
    return {"unclean": sorted(unclean, key=order, reverse=True), "active": sorted(active, key=order, reverse=True),
            "dirty_ends": sorted(dirty_ends, key=order, reverse=True)}


def render(report: dict[str, Any]) -> list[str]:
    lines = []

    def state(item: dict[str, Any]) -> str:
        parts = []
        if item.get("uncommitted") is not None:
            parts.append(f"{item['uncommitted']} uncommitted path(s)")
        if item.get("unpushed"):
            parts.append(f"{item['unpushed']} unpushed commit(s)")
        if item.get("head"):
            parts.append(f"HEAD {item['head'][:12]}")
        return ", ".join(parts) or "no tree state recorded"

    if report["unclean"]:
        lines.append(f"Previous sessions that ended UNCLEANLY (no SessionEnd; killed, crashed or limit-stopped): {len(report['unclean'])}")
        for item in report["unclean"][:MAX_REPORTED]:
            lines.append(f"  - {item['session_id']} — last {item['last_event']} {item['idle']} ago; {state(item)}")
    for item in report["dirty_ends"][:MAX_REPORTED]:
        extra = []
        if item.get("checkpoint"):
            extra.append(f"work preserved at {item['checkpoint']}")
        if item.get("newly_claimed_uncertified"):
            extra.append(f"{len(item['newly_claimed_uncertified'])} completion claim(s) without certification: "
                         + ", ".join(item["newly_claimed_uncertified"][:5]))
        lines.append(f"Previous session {item['session_id']} ended ({item.get('reason') or 'unknown reason'}) leaving {state(item)}"
                     + ("; " + "; ".join(extra) if extra else ""))
    if report["active"]:
        lines.append(f"Other sessions active in the last {UNCLEAN_AFTER_SECONDS // 60} min (parallel agents on this checkout): "
                     + ", ".join(f"{a['session_id']} ({a['idle']} ago)" for a in report["active"][:MAX_REPORTED]))
    return lines


def mark_reported(root: Path, report: dict[str, Any], session_id: str | None) -> None:
    keys = [item["key"] for item in report["unclean"][:MAX_REPORTED] + report["dirty_ends"][:MAX_REPORTED]]
    if keys:
        session_start.record_event(root, {"schema": session_start.EVENT_SCHEMA, "at": session_start._utc_now(),
                                          "event": "lifecycle_reported", "session_id": session_id, "keys": keys})


# --------------------------------------------------------------------------- install


def install(project: Path) -> Path:
    settings_path = project / ".claude" / "settings.local.json"
    settings: dict[str, Any] = json.loads(settings_path.read_text(encoding="utf-8") or "{}") if settings_path.is_file() else {}
    hooks = _strip(settings.get("hooks") or {})
    python = Path(sys.executable).as_posix()
    script = Path(__file__).resolve().as_posix()
    for event_name, timeout in (("Stop", STOP_TIMEOUT_SECONDS), ("SessionEnd", END_TIMEOUT_SECONDS)):
        hooks.setdefault(event_name, []).append({"hooks": [{
            "type": "command", "command": f'"{python}" "{script}" hook {event_name} --root "{project.as_posix()}"', "timeout": timeout}]})
    settings["hooks"] = hooks
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    return settings_path


def _strip(hooks: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for event_name, groups in (hooks or {}).items():
        kept = []
        for group in groups or []:
            inner = [h for h in (group.get("hooks") or []) if HOOK_MARKER not in str(h.get("command", ""))]
            if inner:
                kept.append({**group, "hooks": inner})
        if kept:
            cleaned[event_name] = kept
    return cleaned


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
    root = Path(args[args.index("--root") + 1]).resolve() if "--root" in args and args.index("--root") + 1 < len(args) else Path(".").resolve()
    if len(args) >= 2 and args[0] == "hook":
        output = handle_hook(root, args[1], sys.stdin.read())
        if output:
            sys.stdout.write(output)
        return 0
    if args and args[0] == "report":
        print("\n".join(render(analyse(root))) or "No unclean, dirty or parallel sessions in the report window.")
        return 0
    if len(args) >= 2 and args[0] in ("install", "uninstall"):
        project = Path(args[1]).resolve()
        if args[0] == "install":
            print(f"Stop and SessionEnd lifecycle hooks written to {install(project)}")
        else:
            print("lifecycle hooks removed" if uninstall(project) else "no lifecycle hooks found")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
