"""Automatic context push (owner milestone, 2026-10-10): the task's Cosmos context reaches the model before it answers,
so the model does not have to choose to pull it.

* Claude Code: a UserPromptSubmit hook posts the prompt to the event daemon (tools/cosmos_watchdog.py), which answers
  with the context as ``additionalContext``.
* OpenCode: a global plugin (tools/cosmos_opencode_push.js, installed by ``cosmos setup``) calls the same daemon from
  its ``context`` hook, which runs before every model call. It re-binds only when the user's message changes.

Bounded, by design:
* the bundle is bind()'s matched items only, capped at ``push_chars`` characters; no match, no injection;
* binding runs in a worker thread. If it is not done within ``push_budget_s``, nothing is injected for that prompt,
  and the finished answer is kept for the next prompt with the same text;
* watchdog messages that are pending for the project (a checkpoint that no answer carried yet) are included.

Every injection is recorded (``push.log`` in the watchdog home, one JSON line each) with the time it took, so the
latency added per prompt is measured, not assumed.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any, Optional

HEADER = "Cosmos context for this task (pushed by Cosmos; use it where it applies):"
CACHE_TTL_S = 1800.0
_CACHE: dict[str, dict[str, Any]] = {}
_CACHE_LOCK = threading.Lock()


def _cache_key(root: Path, task: str) -> str:
    return hashlib.sha256(f"{root}\n{task}".encode("utf-8", "replace")).hexdigest()


def format_items(items: list[dict[str, Any]], cap: int) -> Optional[str]:
    """The bundle text: one line per matched item, stopped before ``cap`` characters. None when nothing matched."""
    lines: list[str] = []
    used = len(HEADER) + 1
    for item in items:
        statement = " ".join(str(item.get("statement") or "").split())
        if not statement:
            continue
        where = f" ({item['source']})" if item.get("source") else ""
        line = f"- [{item.get('kind') or 'item'}] {statement}{where}"
        if used + len(line) + 1 > cap:
            break
        lines.append(line)
        used += len(line) + 1
    if not lines:
        return None
    return "\n".join([HEADER, *lines])


def _bind_worker(entry: dict[str, Any], root: Path, task: str, limit: int, cap: int) -> None:
    started = time.perf_counter()
    try:
        from tools import cosmos_bind
        result = cosmos_bind.bind(root, task, limit=limit)
        entry["text"] = format_items(list(result.get("items") or []), cap)
        entry["status"] = result.get("status")
    except Exception as exc:  # binding never breaks the agent: nothing is injected
        entry["text"] = None
        entry["status"] = f"error: {type(exc).__name__}"
    entry["bind_s"] = round(time.perf_counter() - started, 3)
    entry["done"].set()


def bundle(root: Path, task: str, *, budget_s: float, cap: int, limit: int = 8) -> tuple[Optional[str], str]:
    """(text or None, how): how is "bound" (this prompt's binding finished in time), "cached" (an earlier prompt with
    the same text had bound it), "over_budget" (not finished in time: nothing injected now) or "no_task"."""
    if not task.strip():
        return None, "no_task"
    key = _cache_key(root, task)
    now = time.time()
    with _CACHE_LOCK:
        for stale in [k for k, v in _CACHE.items() if now - v["at"] > CACHE_TTL_S]:
            _CACHE.pop(stale, None)
        entry = _CACHE.get(key)
        existed = entry is not None
        if entry is None:
            entry = {"at": now, "done": threading.Event(), "text": None, "status": None, "bind_s": None}
            _CACHE[key] = entry
            threading.Thread(target=_bind_worker, args=(entry, root, task, limit, cap), daemon=True).start()
    if entry["done"].wait(max(0.0, budget_s)):
        return entry["text"], ("cached" if existed else "bound")
    return None, "over_budget"


def record(home: Path, row: dict[str, Any]) -> None:
    try:
        home.mkdir(parents=True, exist_ok=True)
        with (home / "push.log").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
    except OSError:
        pass  # the log is evidence, never a reason to fail a prompt


def injection(payload: dict[str, Any], harness: str, root: Optional[Path], *, now: Optional[float] = None,
              bundle_enabled: bool = True) -> Optional[str]:
    """The text to add to the model's context for this prompt: watchdog messages first, then the bundle.
    None when there is nothing to add. With ``bundle_enabled`` False (the watchdog-only install), only the watchdog
    messages are returned and no binding runs."""
    from tools import cosmos_watchdog as watchdog
    now = time.time() if now is None else now
    policy = watchdog.load_policy()
    started = time.perf_counter()
    watch: list[str] = []
    bundle_text: Optional[str] = None
    how = "no_project"
    if root is not None:
        # The UserPromptSubmit event is a checkpoint opportunity for this session (no tool was run).
        message = watchdog.handle_event({**payload, "hook_event_name": "UserPromptSubmit"}, harness, now=now)
        if message:
            watch.append(message)
        watch.extend(watchdog.take_pending(root))
        prompt = str(payload.get("prompt") or "").strip()
        if bundle_enabled:
            bundle_text, how = bundle(root, prompt, budget_s=float(policy["push_budget_s"]),
                                      cap=int(policy["push_chars"]))
        else:
            how = "watch_only"
    parts = [*watch, *([bundle_text] if bundle_text else [])]
    answer = "\n\n".join(parts) if parts else None
    record(watchdog.watchdog_home(), {
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "harness": harness,
        "session_id": payload.get("session_id"),
        "project": str(root) if root else None,
        "bundle": how,
        "bundle_chars": len(bundle_text or ""),
        "watchdog_messages": len(watch),
        "injected_chars": len(answer or ""),
        "ms": round((time.perf_counter() - started) * 1000, 1),
    })
    return answer
