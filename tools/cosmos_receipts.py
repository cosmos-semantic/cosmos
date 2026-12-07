"""Unified receipt ledger for Cosmos (X-159, telemetry-first pivot).

One append-only ledger records what Cosmos actually did, attributed to the
task, contract, session, harness and model that caused it.  The ledger is the
source of truth for ``cosmos report`` and ``cosmos receipts``; legacy stores
(guard events, trigger records, session events, check receipts) are read
alongside it so the first report is useful on historical data.

Design rules:

* **Best effort, never load-bearing.** A receipt that cannot be written must
  never break the producer (guard, hook, packet, bind).  Every public writer
  returns ``None`` instead of raising.
* **No invented identity.** Harness and model come from explicit payload,
  real environment variables, or the session cache.  A missing value stays
  ``None`` and is reported as ``unattributed`` — never ``"unknown"`` and never
  a guessed model name.
* **Safe appends.** One JSON object per line, written under an exclusive
  file lock (``msvcrt`` on Windows, ``flock`` elsewhere) so concurrent hooks
  cannot interleave a line.
* **Secrets and home paths are redacted** before a record is stored and again
  when a legacy store is read, so the ledger and every report can be shared
  for diagnosis without leaking credentials, e-mail addresses or the
  operator's directory layout.

Record shape (``cosmos.receipt/1``)::

    {"schema", "event_id", "at", "kind", "task_id", "contract_id",
     "session_id", "harness", "model", "summary", "details"}
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from bisect import bisect_right
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA = "cosmos.receipt/1"
REPORT_SCHEMA = "cosmos.receipt-report/1"
RECEIPTS_SCHEMA = "cosmos.receipts/1"
MODEL_STATS_SCHEMA = "cosmos.model-stats/1"
GUARD_EVENTS_SCHEMA = "cosmos.guard-events/1"
STATE_SCHEMA = "cosmos.ledger-session-state/1"

LEDGER_RELATIVE = Path(".cosmos") / "ledger" / "events.jsonl"
STATE_RELATIVE = Path(".cosmos") / "ledger" / "session-state.json"

KINDS: tuple[str, ...] = (
    "contract.created",
    "contract.updated",
    "contract.verified",
    "guard.blocked",
    "guard.detected",
    "context.bound",
    "harness.switched",
    "model.switched",
)

# Legacy stores are ingested read-only.  Order matters: the native ledger is
# read first so it wins the dedupe against its own legacy mirror.
LEGACY_JSONL = (
    (".cosmos/guard/events.jsonl", "guard"),
    (".cosmos/triggers/per-turn-continuity-binding.jsonl", "trigger"),
    (".cosmos/triggers/sessionstart-binding.jsonl", "trigger"),
    (".cosmos/sessions/session-events.jsonl", "session"),
)
CHECK_GLOB = ".cosmos/receipts/checks/*.json"

_MAX_TEXT = 500
_HOME_VARIANTS: tuple[str, ...] | None = None

# X-163: one parsed, deduplicated, scrubbed index per World.  The key is a
# deterministic fingerprint of every source file (path, mtime_ns, size), so a
# new receipt, an edited line, a deleted store or a new check file invalidates
# the entry on the very next call.  A single lock means parallel API requests
# parse the ledger once and then all read the same immutable list.
_CACHE_LOCK = threading.RLock()
_RECEIPT_CACHE: dict[str, tuple[tuple[tuple[str, int, int], ...], dict[str, Any]]] = {}
_CACHE_MAX_ROOTS = 8
_ACTIVITY_BUCKETS = 14


# ---------------------------------------------------------------------------
# Time
# ---------------------------------------------------------------------------

def utc_now() -> str:
    return _iso(datetime.now(timezone.utc))


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_time(value: Any) -> datetime | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _normalize_at(value: Any) -> str:
    parsed = _parse_time(value)
    return _iso(parsed) if parsed else str(value or "").strip()


def parse_since(value: Any, now: datetime | None = None) -> datetime | None:
    """Resolve ``24h`` / ``7d`` / ``30d`` / ``all`` / ISO / UTC date to a UTC instant."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip()
    if text.lower() == "all":
        return None
    relative = re.fullmatch(r"(\d+)\s*([hdw])", text.lower())
    if relative:
        amount = int(relative.group(1))
        unit = relative.group(2)
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        delta = {"h": timedelta(hours=amount), "d": timedelta(days=amount),
                 "w": timedelta(weeks=amount)}[unit]
        return current.astimezone(timezone.utc) - delta
    parsed = _parse_time(text)
    if parsed is None:
        raise ValueError("since must be an ISO timestamp, a UTC date, '24h', '7d', '30d', or 'all'")
    return parsed


def _since_time(value: Any, now: datetime | None = None) -> datetime | None:
    return parse_since(value, now=now)


# ---------------------------------------------------------------------------
# Redaction
# ---------------------------------------------------------------------------

def _home_variants() -> tuple[str, ...]:
    global _HOME_VARIANTS
    if _HOME_VARIANTS is None:
        home = str(Path.home())
        variants = {home, home.replace("\\", "/"), home.replace("/", "\\")}
        _HOME_VARIANTS = tuple(sorted((v for v in variants if v), key=len, reverse=True))
    return _HOME_VARIANTS


# A variable name whose value is always a credential, e.g. GITHUB_TOKEN, API_KEY, AUTH.
_SECRET_NAME = re.compile(
    r"(?i)^[A-Z0-9_.-]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|APIKEY|ACCESS_KEY|PRIVATE_KEY|AUTH|KEY)$"
)
_SECRET_ASSIGNMENT = re.compile(
    r"""(?i)(?<![A-Z0-9_])(["']?)([A-Z0-9_.-]*?(?:TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|APIKEY|ACCESS_KEY|PRIVATE_KEY|AUTH|KEY))\1\s*[:=]\s*("[^"]*"|'[^']*'|[^\s,;}\)]+)"""
)
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_TOKEN_SHAPES = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
)
_EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_HOME_PATH = re.compile(
    r"(?i)(?:[A-Z]:[\\/]+Users[\\/]+[^\\/\s\"'<>|]+"
    r"|/[A-Z]/Users/[^/\s\"'<>|]+"
    r"|/Users/[^/\s\"'<>|]+"
    r"|/home/[^/\s\"'<>|]+)"
)


def _redact_text(text: str) -> str:
    for home in _home_variants():
        text = re.sub(re.escape(home), "~", text, flags=re.IGNORECASE)
    text = _SECRET_ASSIGNMENT.sub(lambda match: f"{match.group(2)}=[REDACTED]", text)
    text = _BEARER.sub("Bearer [REDACTED]", text)
    for pattern in _TOKEN_SHAPES:
        text = pattern.sub("[REDACTED]", text)
    text = _EMAIL.sub("[REDACTED_EMAIL]", text)
    text = _HOME_PATH.sub("~", text)
    return text


def redact(value: Any) -> Any:
    """Scrub secrets, e-mail addresses and home paths at every depth."""
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, tuple):
        return [redact(item) for item in value]
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            name = str(key)
            cleaned[name] = "[REDACTED]" if _SECRET_NAME.match(name) else redact(item)
        return cleaned
    return value


def compact(value: Any, limit: int = 120) -> str:
    """One line, single-spaced, capped at ``limit`` characters (0 = no cap)."""
    text = " ".join(str(value or "").split())
    if limit and limit > 0 and len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _clean_id(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text or text.lower() in {"unknown", "null", "none", "n/a", "undefined"}:
        return None
    return text[:200]


def _model_name(value: Any) -> str | None:
    """Normalize a model string or an OpenCode-style ``{id, providerID}`` object."""
    if isinstance(value, dict):
        model = _clean_id(value.get("id") or value.get("modelID") or value.get("model_id")
                          or value.get("name"))
        provider = value.get("providerID") or value.get("provider_id") or value.get("provider")
        if isinstance(provider, dict):
            provider = provider.get("id") or provider.get("name")
        provider = _clean_id(provider)
        if model and provider and not model.startswith(provider + "/"):
            return f"{provider}/{model}"[:200]
        return model
    return _clean_id(value)


@contextmanager
def _file_lock(handle: Any) -> Iterator[int]:
    """Exclusive lock on byte 0 of an open append handle.

    Byte 0 is a *stable* mutex. Locking the byte at EOF is not: the file grows
    between two writers, so they lock different offsets and both proceed.
    """
    locked = False
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            deadline = time.monotonic() + 5.0
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.01)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        locked = True
    except OSError:
        locked = False
    try:
        yield 0
    finally:
        if locked:
            try:
                if os.name == "nt":
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass


def _append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        with _file_lock(handle):
            handle.write(line)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass


def record_event(
    project_root: Path | str,
    kind: str,
    *,
    summary: str,
    task_id: Any = None,
    contract_id: Any = None,
    session_id: Any = None,
    harness: Any = None,
    model: Any = None,
    details: dict[str, Any] | None = None,
    at: Any = None,
    event_id: str | None = None,
) -> dict[str, Any] | None:
    """Append one receipt. Returns it, or ``None`` when it cannot be written."""
    try:
        if kind not in KINDS:
            return None
        record = {
            "schema": SCHEMA,
            "event_id": event_id or uuid.uuid4().hex,
            "at": _normalize_at(at) if at else utc_now(),
            "kind": str(kind),
            "task_id": _clean_id(task_id),
            "contract_id": _clean_id(contract_id),
            "session_id": _clean_id(session_id),
            "harness": _clean_id(harness),
            "model": _model_name(model),
            "summary": redact(str(summary or ""))[:_MAX_TEXT],
            "details": redact(details or {}),
        }
        _append_jsonl(Path(project_root) / LEDGER_RELATIVE, record)
        return record
    except Exception:  # noqa: BLE001 - recording must never break its producer
        return None


# ---------------------------------------------------------------------------
# Session identity
# ---------------------------------------------------------------------------

def _load_state(root: Path) -> dict[str, Any]:
    path = root / STATE_RELATIVE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("sessions"), dict):
            data.setdefault("schema", STATE_SCHEMA)
            return data
    except (OSError, ValueError):
        pass
    return {"schema": STATE_SCHEMA, "sessions": {}}


def _save_state(root: Path, state: dict[str, Any]) -> None:
    if not (root / ".cosmos").is_dir():
        return
    path = root / STATE_RELATIVE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + f".{os.getpid()}.tmp")
        temp.write_text(json.dumps(state, indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        pass


def _detect_harness_env() -> str | None:
    if os.environ.get("CLAUDECODE") or os.environ.get("CLAUDE_CODE_ENTRYPOINT"):
        return "claude-code"
    if os.environ.get("OPENCODE") or os.environ.get("OPENCODE_BIN"):
        return "opencode"
    return None


def session_identity(project_root: Path | str, session_id: Any = None) -> dict[str, Any]:
    """Return the last-seen identity for a session without changing anything."""
    root = Path(project_root)
    clean_session = _clean_id(session_id)
    key = clean_session or "__default__"
    cached = _load_state(root)["sessions"].get(key)
    cached = cached if isinstance(cached, dict) else {}
    return {"harness": _clean_id(cached.get("harness")), "model": _clean_id(cached.get("model")),
            "session_id": clean_session}


def resolve_identity(project_root: Path | str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Resolve the real harness/model for a session and cache it.

    Precedence: explicit payload, real environment, last-seen cache.  A
    non-null change against the cache emits ``harness.switched`` /
    ``model.switched`` once.  Nothing is ever fabricated.
    """
    root = Path(project_root)
    data = payload if isinstance(payload, dict) else {}
    session_id = _clean_id(data.get("session_id") or data.get("sessionID") or data.get("session"))
    state = _load_state(root)
    key = session_id or "__default__"
    cached = state["sessions"].get(key)
    cached = cached if isinstance(cached, dict) else {}

    harness = (_clean_id(data.get("harness")) or _clean_id(data.get("harness_id"))
               or _clean_id(os.environ.get("COSMOS_HARNESS")) or _detect_harness_env()
               or _clean_id(cached.get("harness")))
    model = (_model_name(data.get("model")) or _model_name(data.get("model_id"))
             or _clean_id(os.environ.get("COSMOS_MODEL"))
             or _model_name(os.environ.get("ANTHROPIC_MODEL"))
             or _model_name(os.environ.get("CLAUDE_MODEL"))
             or _model_name(os.environ.get("OPENCODE_MODEL"))
             or _clean_id(cached.get("model")))

    previous_harness = _clean_id(cached.get("harness"))
    previous_model = _clean_id(cached.get("model"))
    if harness and previous_harness and harness != previous_harness:
        record_event(root, "harness.switched", summary=f"harness switched {previous_harness} -> {harness}",
                     session_id=session_id, harness=harness, model=model,
                     details={"from": previous_harness, "to": harness})
    if model and previous_model and model != previous_model:
        record_event(root, "model.switched", summary=f"model switched {previous_model} -> {model}",
                     session_id=session_id, harness=harness, model=model,
                     details={"from": previous_model, "to": model})

    if harness or model or cached:
        state["sessions"][key] = {
            "harness": harness or previous_harness,
            "model": model or previous_model,
            "session_id": session_id,
            "project": redact(str(root)),
            "updated_at": utc_now(),
        }
        _save_state(root, state)
    return {"harness": harness, "model": model, "session_id": session_id}


# ---------------------------------------------------------------------------
# Legacy normalization
# ---------------------------------------------------------------------------

def summarize_guard(hook_event: Any, tool_name: Any, subject: Any) -> str:
    text = f"{hook_event or 'PreToolUse'} {tool_name or 'tool'}: {subject or ''}".strip()
    return text[:_MAX_TEXT]


def _base(kind: str, at: Any, summary: str, *, task_id: Any = None, contract_id: Any = None,
          session_id: Any = None, harness: Any = None, model: Any = None,
          details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "event_id": None,
        "at": _normalize_at(at),
        "kind": kind,
        "task_id": _clean_id(task_id),
        "contract_id": _clean_id(contract_id),
        "session_id": _clean_id(session_id),
        "harness": _clean_id(harness),
        "model": _model_name(model),
        "summary": redact(summary)[:_MAX_TEXT],
        "details": redact(details or {}),
    }


def _rules_from_findings(findings: Any) -> list[str]:
    rules: list[str] = []
    if not isinstance(findings, list):
        return rules
    for finding in findings:
        if not isinstance(finding, dict):
            continue
        rule = finding.get("rule_id") or finding.get("rule")
        if rule and str(rule) not in rules:
            rules.append(str(rule))
    return rules


def _guard_receipt(record: dict[str, Any]) -> dict[str, Any] | None:
    decision = str(record.get("decision") or "").lower()
    kind = {"deny": "guard.blocked", "detect": "guard.detected"}.get(decision)
    if not kind:
        return None
    hook = str(record.get("hook_event") or "PreToolUse")
    tool = str(record.get("tool_name") or "tool")
    subject = str(record.get("subject") or "")
    findings = record.get("findings") if isinstance(record.get("findings"), list) else []
    return _base(kind, record.get("at"), summarize_guard(hook, tool, subject),
                 session_id=record.get("session_id"),
                 details={"legacy": "guard", "hook_event": hook, "tool_name": tool,
                          "decision": decision, "rules": _rules_from_findings(findings),
                          "findings": findings})


def _trigger_receipt(record: dict[str, Any]) -> dict[str, Any] | None:
    result = str(record.get("result") or "")
    if result not in ("anchor-projected", "binding-projected"):
        return None
    identity = record.get("identity") if isinstance(record.get("identity"), dict) else {}
    trigger = str(record.get("trigger") or record.get("event") or "hook")
    event = str(record.get("event") or "")
    if "UserPrompt" in trigger or event == "UserPromptSubmit":
        summary = "UserPromptSubmit context bound"
    else:
        summary = "SessionStart context bound"
    task = identity.get("task")
    if isinstance(task, str) and len(task) > _MAX_TEXT:
        task = task[: _MAX_TEXT - 1] + "…"
    return _base("context.bound", record.get("ts"), summary,
                 session_id=record.get("session_id") or identity.get("session_id"),
                 harness=identity.get("harness"), model=identity.get("model"),
                 details={"legacy": "trigger", "capability": record.get("capability"),
                          "trigger": trigger, "result": result,
                          "head_sha": record.get("head_sha"), "world_id": identity.get("world_id"),
                          "task": task})


def _session_receipt(record: dict[str, Any]) -> dict[str, Any] | None:
    if str(record.get("event") or "") != "session_start":
        return None
    return _base("context.bound", record.get("at"), "SessionStart context bound",
                 session_id=record.get("session_id"), harness=record.get("harness"),
                 model=record.get("model"),
                 details={"legacy": "session-event", "head": record.get("head"),
                          "branch": record.get("branch"), "source": record.get("source")})


def _check_receipt(data: dict[str, Any]) -> dict[str, Any] | None:
    checks = data.get("checks") if isinstance(data.get("checks"), list) else []
    verdict = "UNKNOWN"
    if checks:
        verdict = "PASS"
        for check in checks:
            if not isinstance(check, dict):
                continue
            if check.get("required", True) and str(check.get("verdict") or "").upper() not in ("PASS", "SKIP"):
                verdict = "FAIL"
                break
    target = data.get("target") if isinstance(data.get("target"), dict) else {}
    commit = str(target.get("commit") or "")
    policy = data.get("policy") if isinstance(data.get("policy"), dict) else {}
    profile = str(policy.get("profile") or "unknown")
    contract_id = f"check:{profile}:{commit[:12]}" if commit else f"check:{profile}"
    summary = f"check-runner {profile} {verdict}"
    return _base("contract.verified", data.get("completed_at") or data.get("started_at"), summary,
                 contract_id=contract_id,
                 details={"legacy": "check-receipt", "profile": profile, "commit": commit,
                          "verdict": verdict,
                          "checks": [{"id": c.get("id"), "verdict": c.get("verdict")}
                                     for c in checks if isinstance(c, dict)]})


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def _read_jsonl(path: Path) -> tuple[list[dict[str, Any]], int]:
    rows: list[dict[str, Any]] = []
    skipped = 0
    if not path.is_file():
        return rows, skipped
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    data = json.loads(line)
                except (json.JSONDecodeError, ValueError):
                    skipped += 1
                    continue
                if isinstance(data, dict):
                    rows.append(data)
                else:
                    skipped += 1
    except OSError:
        skipped += 1
    return rows, skipped


def _fingerprint(record: dict[str, Any]) -> tuple[str, str, str]:
    return (str(record.get("kind") or ""), str(record.get("at") or ""),
            str(record.get("summary") or ""))


def _sort_key(record: dict[str, Any]) -> tuple[datetime, str]:
    parsed = _parse_time(record.get("at"))
    return (parsed or datetime.min.replace(tzinfo=timezone.utc), str(record.get("event_id") or ""))


def _coerce_native(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "event_id": _clean_id(record.get("event_id")),
        "at": _normalize_at(record.get("at")),
        "kind": str(record.get("kind") or ""),
        "task_id": _clean_id(record.get("task_id")),
        "contract_id": _clean_id(record.get("contract_id")),
        "session_id": _clean_id(record.get("session_id")),
        "harness": _clean_id(record.get("harness")),
        "model": _model_name(record.get("model")),
        "summary": redact(str(record.get("summary") or ""))[:_MAX_TEXT],
        "details": redact(record.get("details") if isinstance(record.get("details"), dict) else {}),
    }


def _source_groups(root: Path) -> list[dict[str, Any]]:
    """Every logical store the index reads, in precedence order."""
    ledger_path = root / LEDGER_RELATIVE
    groups: list[dict[str, Any]] = [{
        "path": LEDGER_RELATIVE.as_posix(),
        "kind": "ledger",
        "exists": ledger_path.is_file(),
        "files": [(LEDGER_RELATIVE.as_posix(), ledger_path)],
    }]
    for relative, legacy_kind in LEGACY_JSONL:
        path = root / relative
        groups.append({
            "path": relative,
            "kind": legacy_kind,
            "exists": path.is_file(),
            "files": [(relative, path)],
        })
    check_dir = root / ".cosmos" / "receipts" / "checks"
    check_prefix = CHECK_GLOB.rsplit("/*", 1)[0]
    check_files: list[tuple[str, Path]] = []
    if check_dir.is_dir():
        try:
            check_files = [
                (f"{check_prefix}/{entry.name}", entry)
                for entry in sorted(check_dir.glob("*.json"))
            ]
        except OSError:
            check_files = []
    groups.append({
        "path": CHECK_GLOB,
        "kind": "checks",
        "exists": check_dir.is_dir(),
        "files": check_files,
    })
    return groups


def _source_fingerprint(groups: list[dict[str, Any]]) -> tuple[tuple[str, int, int], ...]:
    """Deterministic (path, mtime_ns, size) tuple over every source file.

    A missing store is represented by ``-1`` so deleting a file or a check
    receipt changes the fingerprint as surely as editing one does.
    """
    entries: list[tuple[str, int, int]] = []
    for group in groups:
        if not group["files"]:
            entries.append((str(group["path"]), -1, -1))
            continue
        for relative, path in group["files"]:
            try:
                stat = path.stat()
            except OSError:
                entries.append((relative, -1, -1))
                continue
            entries.append((relative, int(stat.st_mtime_ns), int(stat.st_size)))
    return tuple(sorted(entries))


def clear_receipt_cache() -> None:
    """Drop the process-local receipt index (tests and long-lived hosts)."""
    with _CACHE_LOCK:
        _RECEIPT_CACHE.clear()


def _read_sources(groups: list[dict[str, Any]]) -> dict[str, Any]:
    """Parse, scrub and dedupe every source once, without applying filters."""
    rows_with_moments: list[tuple[str, dict[str, Any], datetime | None]] = []
    skipped_by: dict[str, int] = {}
    sources: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_fingerprints: set[tuple[str, str, str]] = set()

    def add(source: str, record: dict[str, Any] | None) -> bool:
        if not record or record.get("kind") not in KINDS:
            return False
        event_id = record.get("event_id")
        if event_id and event_id in seen_ids:
            return False
        fingerprint = _fingerprint(record)
        if fingerprint in seen_fingerprints:
            return False
        if event_id:
            seen_ids.add(str(event_id))
        seen_fingerprints.add(fingerprint)
        rows_with_moments.append((source, record, _parse_time(record.get("at"))))
        return True

    for group in groups:
        path_text = str(group["path"])
        kind = group["kind"]
        files = group["files"]
        skipped = 0
        if kind == "ledger":
            rows, skipped = _read_jsonl(files[0][1])
            bad_schema = 0
            for row in rows:
                if row.get("schema") != SCHEMA:
                    bad_schema += 1
                    continue
                add(path_text, _coerce_native(row))
            skipped += bad_schema
            sources.append({"path": path_text, "exists": bool(group["exists"]),
                            "records": len(rows), "skipped": skipped})
        elif kind in ("guard", "trigger", "session"):
            rows, skipped = _read_jsonl(files[0][1])
            for row in rows:
                if kind == "guard":
                    record = _guard_receipt(row)
                elif kind == "trigger":
                    record = _trigger_receipt(row)
                else:
                    record = _session_receipt(row)
                add(path_text, record)
            sources.append({"path": path_text, "exists": bool(group["exists"]),
                            "records": len(rows), "skipped": skipped})
        else:
            for _relative, check_file in files:
                try:
                    data = json.loads(check_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    skipped += 1
                    continue
                if not isinstance(data, dict):
                    skipped += 1
                    continue
                add(path_text, _check_receipt(data))
            sources.append({"path": path_text, "exists": bool(group["exists"]),
                            "records": len(files), "skipped": skipped})
        if skipped:
            skipped_by[path_text] = skipped

    epoch = datetime.min.replace(tzinfo=timezone.utc)
    rows_with_moments.sort(key=lambda item: (item[2] or epoch, str(item[1].get("event_id") or "")))
    return {
        "records": [(source, record) for source, record, _moment in rows_with_moments],
        "moments": [moment for _source, _record, moment in rows_with_moments],
        "skipped_by": dict(sorted(skipped_by.items())),
        "sources": sources,
    }


def _index_for(root: Path) -> dict[str, Any]:
    """The cached parsed index for one World, rebuilt when any source changes."""
    cache_root = str(root)
    with _CACHE_LOCK:
        groups = _source_groups(root)
        fingerprint = _source_fingerprint(groups)
        cached = _RECEIPT_CACHE.get(cache_root)
        if cached is not None and cached[0] == fingerprint:
            return cached[1]
        parsed = _read_sources(groups)
        _RECEIPT_CACHE[cache_root] = (fingerprint, parsed)
        while len(_RECEIPT_CACHE) > _CACHE_MAX_ROOTS:
            _RECEIPT_CACHE.pop(next(iter(_RECEIPT_CACHE)))
        return parsed


def _filter_index(parsed: dict[str, Any], *, since: Any, kind: str | None,
                  harness: str | None, model: str | None,
                  now: datetime | None) -> tuple[list[dict[str, Any]], list[datetime | None],
                                                  dict[str, int]]:
    """Apply the report filters to the cached index without re-parsing times.

    The cached records are already chronological, so filtering preserves order
    and no second sort is needed.
    """
    since_time = _since_time(since, now=now)
    receipts: list[dict[str, Any]] = []
    moments: list[datetime | None] = []
    source_counts: dict[str, int] = {}
    for (source, record), moment in zip(parsed["records"], parsed["moments"]):
        if kind and record.get("kind") != kind:
            continue
        if harness and (record.get("harness") or "").casefold() != harness.casefold():
            continue
        if model and (record.get("model") or "").casefold() != model.casefold():
            continue
        if since_time is not None and (moment is None or moment < since_time):
            continue
        receipts.append(record)
        moments.append(moment)
        source_counts[source] = source_counts.get(source, 0) + 1
    return receipts, moments, source_counts


def _load_indexed(project_root: Path | str, *, since: Any = None, kind: str | None = None,
                  harness: str | None = None, model: str | None = None,
                  now: datetime | None = None) -> tuple[dict[str, Any], list[datetime | None]]:
    """The public loaded payload plus the parsed time of every kept receipt."""
    root = Path(project_root)
    try:
        root = root.resolve()
    except OSError:
        root = root.absolute()
    parsed = _index_for(root)
    receipts, moments, source_counts = _filter_index(
        parsed, since=since, kind=kind, harness=harness, model=model, now=now)
    sources = [
        dict(entry, receipts=source_counts.get(str(entry["path"]), 0))
        for entry in parsed["sources"]
    ]
    skipped_by = parsed["skipped_by"]
    return {
        "schema": RECEIPTS_SCHEMA,
        "receipts": receipts,
        "skipped": {"total": sum(skipped_by.values()), "by_source": dict(skipped_by)},
        "sources": sources,
    }, moments


def load_receipts(project_root: Path | str, *, since: Any = None, kind: str | None = None,
                  harness: str | None = None, model: str | None = None,
                  now: datetime | None = None) -> dict[str, Any]:
    """Read the cached ledger index, filter it, and count skips.

    The parsed, deduplicated, scrubbed index is reused across calls until a
    source file's path, mtime or size changes.  Returns
    ``{"schema", "receipts", "skipped", "sources"}``.  Reading never creates
    ``.cosmos``.
    """
    loaded, _moments = _load_indexed(project_root, since=since, kind=kind,
                                     harness=harness, model=model, now=now)
    return loaded


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def _rules_from_receipt(record: dict[str, Any]) -> list[str]:
    details = record.get("details") if isinstance(record.get("details"), dict) else {}
    rules = details.get("rules")
    if isinstance(rules, list):
        return [str(rule) for rule in rules if rule]
    return _rules_from_findings(details.get("findings"))


def _reason_from_receipt(record: dict[str, Any]) -> str | None:
    """The human Guard reason for a block, from the first finding that has one."""
    details = record.get("details") if isinstance(record.get("details"), dict) else {}
    findings = details.get("findings")
    if isinstance(findings, list):
        for finding in findings:
            if isinstance(finding, dict) and finding.get("reason"):
                return str(finding["reason"])
    return None


def _block_view(record: dict[str, Any]) -> dict[str, Any]:
    reason = _reason_from_receipt(record)
    return {
        "at": record.get("at"),
        "reason": compact(reason, limit=0) if reason else None,
        "summary": compact(record.get("summary")),
        "rules": _rules_from_receipt(record),
        "session_id": record.get("session_id"),
        "harness": record.get("harness"),
        "model": record.get("model"),
        "task_id": record.get("task_id"),
        "contract_id": record.get("contract_id"),
    }


def _activity_series(receipts: list[dict[str, Any]], moments: list[datetime | None],
                     since_time: datetime | None, current: datetime,
                     earliest: datetime | None) -> list[dict[str, Any]]:
    """14 chronological buckets that tile the selected window exactly.

    The bucket width follows the window (clock labels for a day, date labels
    for longer windows) so every receipt in the filtered list lands in one
    bucket and the chart never disagrees with the cards above it.
    """
    end = current
    if since_time is not None:
        start = since_time
    elif earliest is not None:
        start = earliest
    else:
        start = end - timedelta(hours=24)
    if start >= end:
        start = end - timedelta(hours=1)
    width = (end - start) / _ACTIVITY_BUCKETS
    if width.total_seconds() <= 0:
        width = timedelta(seconds=1)
    if width <= timedelta(hours=3):
        label_format = "%H:%M"
    elif width < timedelta(days=2):
        label_format = "%b %d %H:%M"
    else:
        label_format = "%b %d"

    buckets: list[dict[str, Any]] = []
    cursor = start
    for _ in range(_ACTIVITY_BUCKETS):
        buckets.append({
            "label": cursor.strftime(label_format),
            "blocked": 0,
            "detected": 0,
            "context_bound": 0,
            "verified": 0,
            "total": 0,
        })
        cursor += width

    boundaries = [start + width * step for step in range(1, _ACTIVITY_BUCKETS)]

    for record, moment in zip(receipts, moments):
        if moment is None:
            continue
        index = bisect_right(boundaries, moment)
        if index >= _ACTIVITY_BUCKETS:
            index = _ACTIVITY_BUCKETS - 1
        bucket = buckets[index]
        bucket["total"] += 1
        kind = record.get("kind")
        if kind == "guard.blocked":
            bucket["blocked"] += 1
        elif kind == "guard.detected":
            bucket["detected"] += 1
        elif kind == "context.bound":
            bucket["context_bound"] += 1
        elif kind == "contract.verified":
            bucket["verified"] += 1
    return buckets


def build_report(project_root: Path | str, *, since: Any = None, harness: str | None = None,
                 model: str | None = None, limit: int = 10,
                 now: datetime | None = None) -> dict[str, Any]:
    """Aggregate receipts into the report shown by ``cosmos report``."""
    root = Path(project_root)
    loaded, moments = _load_indexed(root, since=since, harness=harness, model=model, now=now)
    receipts = loaded["receipts"]
    since_time = _since_time(since, now=now)
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)

    totals: dict[str, int] = {kind: 0 for kind in KINDS}
    blocked_by_rule: dict[str, int] = {}
    blocked: list[dict[str, Any]] = []
    contracts: dict[str, dict[str, Any]] = {}
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for record in receipts:
        kind = record["kind"]
        totals[kind] = totals.get(kind, 0) + 1
        if kind == "guard.blocked":
            blocked.append(record)
            for rule in _rules_from_receipt(record):
                blocked_by_rule[rule] = blocked_by_rule.get(rule, 0) + 1
        contract_id = record.get("contract_id")
        if contract_id:
            entry = contracts.get(contract_id)
            if entry is None:
                entry = contracts[contract_id] = {
                    "contract_id": contract_id, "task_id": record.get("task_id"),
                    "created": 0, "updated": 0, "verified": 0,
                    "last_at": None, "last_verdict": None,
                }
            if record.get("task_id"):
                entry["task_id"] = record.get("task_id")
            if kind == "contract.created":
                entry["created"] += 1
            elif kind == "contract.updated":
                entry["updated"] += 1
            elif kind == "contract.verified":
                entry["verified"] += 1
                details = record.get("details") if isinstance(record.get("details"), dict) else {}
                entry["last_verdict"] = details.get("verdict")
            # Receipts arrive oldest-first, so the last one seen is the latest.
            entry["last_at"] = record.get("at")
        key = (record.get("harness") or "unattributed", record.get("model") or "unattributed")
        group = grouped.get(key)
        if group is None:
            group = grouped[key] = {"harness": key[0], "model": key[1], "count": 0, "kinds": {}}
        group["count"] += 1
        group["kinds"][kind] = group["kinds"].get(kind, 0) + 1
    totals["total"] = len(receipts)

    selected = blocked[-limit:] if limit and limit > 0 else blocked
    recent_blocks = [_block_view(record) for record in reversed(selected)]

    contract_rows = sorted(
        contracts.values(),
        key=lambda row: (str(row.get("contract_id") or "").startswith("check:"),
                         -_sort_key({"at": row["last_at"], "event_id": ""})[0].timestamp()),
    )
    contracts_total = len(contract_rows)
    shown_contracts = contract_rows if not limit or limit <= 0 else contract_rows[:limit]
    contracts_omitted = contracts_total - len(shown_contracts)

    by_harness_model = sorted(grouped.values(), key=lambda row: (-row["count"], row["harness"], row["model"]))

    parsed = [value for value in moments if value is not None]
    earliest = min(parsed) if parsed else None
    latest = max(parsed) if parsed else None
    return redact({
        "schema": REPORT_SCHEMA,
        "project": str(root.resolve()),
        "generated_at": _iso(current),
        "filters": {"since": str(since) if since is not None else None,
                    "harness": harness, "model": model, "limit": limit},
        "time_window": {
            "since": _iso(since_time) if since_time else None,
            "until": _iso(current),
            "earliest": _iso(earliest) if earliest else None,
            "latest": _iso(latest) if latest else None,
        },
        "totals": totals,
        "blocked_by_rule": dict(sorted(blocked_by_rule.items())),
        "activity_series": _activity_series(receipts, moments, since_time, current, earliest),
        "recent_blocks": recent_blocks,
        "contracts": shown_contracts,
        "contracts_total": contracts_total,
        "contracts_omitted": contracts_omitted,
        "contracts_truncated": contracts_omitted > 0,
        "by_harness_model": by_harness_model,
        "skipped": loaded["skipped"],
        "sources": loaded["sources"],
    })


def _identity_label(harness: Any, model: Any) -> str:
    return f"{harness or 'unattributed'} / {model or 'unattributed'}"


def format_report_text(report: dict[str, Any]) -> str:
    window = report.get("time_window") or {}
    since = window.get("since") or "all time"
    until = window.get("until") or ""
    totals = report.get("totals") or {}
    skipped = (report.get("skipped") or {}).get("total", 0)
    lines = [
        f"Cosmos receipts - {report.get('project', '')}",
        f"Window: {since} .. {until} | {totals.get('total', 0)} receipts"
        + (f" | {skipped} unreadable line(s) skipped" if skipped else ""),
        "",
        "Totals",
    ]
    for kind in KINDS:
        lines.append(f"  {kind:<18} {totals.get(kind, 0):>6}")
    lines.append(f"  {'total':<18} {totals.get('total', 0):>6}")

    lines.extend(["", "Blocked by rule"])
    rules = report.get("blocked_by_rule") or {}
    if rules:
        for rule, count in rules.items():
            lines.append(f"  {rule:<18} {count:>6}")
    else:
        lines.append("  (none)")

    lines.extend(["", "Recent blocks"])
    blocks = report.get("recent_blocks") or []
    if blocks:
        for block in blocks:
            rule_text = ", ".join(block.get("rules") or []) or "unclassified"
            reason = block.get("reason") or "blocked"
            preview = block.get("summary") or ""
            lines.append(f"  {block.get('at')}  {rule_text:<14}  {reason}  -  {preview}"
                         f"  [{_identity_label(block.get('harness'), block.get('model'))}]")
    else:
        lines.append("  (none)")

    lines.extend(["", "Contracts"])
    contracts = report.get("contracts") or []
    if contracts:
        for contract in contracts:
            lines.append(
                f"  {contract.get('contract_id')}  task={contract.get('task_id') or '-'}"
                f"  created {contract.get('created', 0)} | updated {contract.get('updated', 0)}"
                f" | verified {contract.get('verified', 0)}"
                f"  last {contract.get('last_at') or '-'}"
                + (f" ({contract.get('last_verdict')})" if contract.get("last_verdict") else "")
            )
        omitted = report.get("contracts_omitted", 0) or 0
        if omitted:
            lines.append(f"  ... and {omitted} more (use --limit to expand)")
    else:
        lines.append("  (none)")

    lines.extend(["", "By harness / model"])
    groups = report.get("by_harness_model") or []
    if groups:
        for group in groups:
            lines.append(f"  {_identity_label(group.get('harness'), group.get('model')):<40} {group.get('count', 0):>6}")
    else:
        lines.append("  (none)")
    return "\n".join(lines) + "\n"


def format_report_markdown(report: dict[str, Any]) -> str:
    window = report.get("time_window") or {}
    totals = report.get("totals") or {}
    skipped = (report.get("skipped") or {}).get("total", 0)
    lines = [
        f"# Cosmos receipts - {report.get('project', '')}",
        "",
        f"Window: {window.get('since') or 'all time'} .. {window.get('until') or ''} · "
        f"**{totals.get('total', 0)} receipts**" + (f" · {skipped} unreadable line(s) skipped" if skipped else ""),
        "",
        "## Totals",
        "",
        "| Kind | Count |",
        "| --- | ---: |",
    ]
    for kind in KINDS:
        lines.append(f"| `{kind}` | {totals.get(kind, 0)} |")
    lines.append(f"| **total** | **{totals.get('total', 0)}** |")

    lines.extend(["", "## Blocked by rule", "", "| Rule | Blocks |", "| --- | ---: |"])
    rules = report.get("blocked_by_rule") or {}
    if rules:
        for rule, count in rules.items():
            lines.append(f"| `{rule}` | {count} |")
    else:
        lines.append("| _(none)_ | 0 |")

    lines.extend(["", "## Recent blocks", "",
                  "| At | Rule | Reason | Preview | Harness | Model |",
                  "| --- | --- | --- | --- | --- | --- |"])
    blocks = report.get("recent_blocks") or []
    if blocks:
        for block in blocks:
            rule_text = ", ".join(block.get("rules") or []) or "unclassified"
            reason = (block.get("reason") or "blocked").replace("|", "\\|")
            preview = (block.get("summary") or "").replace("|", "\\|")
            lines.append(f"| {block.get('at')} | `{rule_text}` | {reason} | {preview} | "
                         f"{block.get('harness') or 'unattributed'} | {block.get('model') or 'unattributed'} |")
    else:
        lines.append("| _(none)_ | - | - | - | - | - |")

    lines.extend(["", "## Contracts", "",
                  "| Contract | Task | Created | Updated | Verified | Last | Verdict |",
                  "| --- | --- | ---: | ---: | ---: | --- | --- |"])
    contracts = report.get("contracts") or []
    if contracts:
        for contract in contracts:
            lines.append(f"| `{contract.get('contract_id')}` | {contract.get('task_id') or '-'} | "
                         f"{contract.get('created', 0)} | {contract.get('updated', 0)} | "
                         f"{contract.get('verified', 0)} | {contract.get('last_at') or '-'} | "
                         f"{contract.get('last_verdict') or '-'} |")
        omitted = report.get("contracts_omitted", 0) or 0
        if omitted:
            lines.extend(["", f"_... and {omitted} more (use --limit to expand)_"])
    else:
        lines.append("| _(none)_ | - | 0 | 0 | 0 | - | - |")

    lines.extend(["", "## By harness / model", "", "| Harness | Model | Receipts |", "| --- | --- | ---: |"])
    groups = report.get("by_harness_model") or []
    if groups:
        for group in groups:
            lines.append(f"| {group.get('harness') or 'unattributed'} | "
                         f"{group.get('model') or 'unattributed'} | {group.get('count', 0)} |")
    else:
        lines.append("| _(none)_ | - | 0 |")
    return "\n".join(lines) + "\n"


def format_receipts_text(receipts: list[dict[str, Any]], *, skipped: dict[str, Any] | None = None) -> str:
    lines: list[str] = []
    for record in receipts:
        rules = _rules_from_receipt(record)
        suffix = f"  [{_identity_label(record.get('harness'), record.get('model'))}]"
        if record.get("session_id"):
            suffix += f"  session {str(record['session_id'])[:12]}"
        rule_text = f"  ({', '.join(rules)})" if rules else ""
        preview = compact(record.get("summary"))
        if record.get("kind") == "guard.blocked":
            reason = _reason_from_receipt(record)
            if reason:
                preview = f"{compact(reason, limit=0)} - {preview}"
        lines.append(f"{record.get('at')}  {record.get('kind'):<16}  {preview}{rule_text}{suffix}")
    total = (skipped or {}).get("total", 0)
    if total:
        lines.append(f"({total} unreadable line(s) skipped)")
    return ("\n".join(lines) + "\n") if lines else "No receipts match.\n"


def build_guard_events(project_root: Path | str, *, decision: str = "blocked",
                       rule_id: str | None = None, since: Any = None,
                       limit: int = 20) -> dict[str, Any]:
    """Guard block/detect events, newest first, with the human reason and a short preview."""
    if decision not in ("blocked", "detected", "all"):
        raise ValueError("decision must be 'blocked', 'detected' or 'all'")
    loaded = load_receipts(project_root, since=since)
    wanted = {"blocked": {"guard.blocked"}, "detected": {"guard.detected"},
              "all": {"guard.blocked", "guard.detected"}}[decision]
    events: list[dict[str, Any]] = []
    for record in loaded["receipts"]:
        if record.get("kind") not in wanted:
            continue
        rules = _rules_from_receipt(record)
        if rule_id and rule_id.casefold() not in {rule.casefold() for rule in rules}:
            continue
        reason = _reason_from_receipt(record)
        events.append({
            "at": record.get("at"),
            "decision": "blocked" if record.get("kind") == "guard.blocked" else "detected",
            "rules": rules,
            "reason": compact(reason, limit=0) if reason else None,
            "preview": compact(record.get("summary")),
            "harness": record.get("harness"),
            "model": record.get("model"),
            "session_id": record.get("session_id"),
            "task_id": record.get("task_id"),
            "contract_id": record.get("contract_id"),
        })
    events.reverse()  # load_receipts sorts oldest first
    total = len(events)
    bounded = events if not limit or limit <= 0 else events[:limit]
    return redact({
        "schema": GUARD_EVENTS_SCHEMA,
        "decision": decision,
        "rule_id": rule_id,
        "events": bounded,
        "total": total,
        "returned": len(bounded),
        "truncated": len(bounded) < total,
    })


def build_model_stats(project_root: Path | str, *, since: Any = None,
                      include_unattributed: bool = True,
                      now: datetime | None = None) -> dict[str, Any]:
    """Per harness/model scorecard from the receipt ledger.

    ``coverage_note`` always describes the whole window, even when the
    unattributed row is hidden, so a reader can see how much history predates
    attribution instead of mistaking a filtered view for full coverage.
    """
    loaded = load_receipts(project_root, since=since, now=now)
    receipts = loaded["receipts"]
    total = len(receipts)
    attributed = sum(1 for record in receipts if record.get("harness") or record.get("model"))
    pre_attribution = total - attributed

    def _percent(count: int) -> float:
        return round(100.0 * count / total, 1) if total else 0.0

    coverage_note = (
        f"attributed {_percent(attributed):.1f}% of {total} receipts; "
        f"{_percent(pre_attribution):.1f}% pre-attribution (unattributed)"
    )

    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for record in receipts:
        key = (record.get("harness") or "unattributed", record.get("model") or "unattributed")
        entry = grouped.setdefault(key, {
            "harness": key[0], "model": key[1], "events": 0, "context_binds": 0,
            "guard_detected": 0, "guard_blocked": 0,
            "verifications_passed": 0, "verifications_failed": 0, "rules": {},
        })
        entry["events"] += 1
        kind = record.get("kind")
        if kind == "context.bound":
            entry["context_binds"] += 1
        elif kind == "guard.detected":
            entry["guard_detected"] += 1
        elif kind == "guard.blocked":
            entry["guard_blocked"] += 1
            for rule in _rules_from_receipt(record):
                entry["rules"][rule] = entry["rules"].get(rule, 0) + 1
        elif kind == "contract.verified":
            details = record.get("details") if isinstance(record.get("details"), dict) else {}
            verdict = str(details.get("verdict") or "").upper()
            if verdict == "PASS":
                entry["verifications_passed"] += 1
            elif verdict == "FAIL":
                entry["verifications_failed"] += 1

    rows: list[dict[str, Any]] = []
    for (harness, model), entry in grouped.items():
        if not include_unattributed and harness == "unattributed" and model == "unattributed":
            continue
        guard_total = entry["guard_detected"] + entry["guard_blocked"]
        verification_total = entry["verifications_passed"] + entry["verifications_failed"]
        rows.append({
            "harness": harness,
            "model": model,
            "events": entry["events"],
            "context_binds": entry["context_binds"],
            "guard_detected": entry["guard_detected"],
            "guard_blocked": entry["guard_blocked"],
            "block_rate": round(entry["guard_blocked"] / guard_total, 4) if guard_total else 0.0,
            "verifications_passed": entry["verifications_passed"],
            "verifications_failed": entry["verifications_failed"],
            "verification_pass_rate": (
                round(entry["verifications_passed"] / verification_total, 4)
                if verification_total else 0.0
            ),
            "top_blocked_rules": [
                {"rule": rule, "count": count}
                for rule, count in sorted(entry["rules"].items(), key=lambda item: (-item[1], item[0]))[:5]
            ],
        })
    rows.sort(key=lambda row: (-row["events"], row["harness"], row["model"]))
    return redact({
        "schema": MODEL_STATS_SCHEMA,
        "generated_at": _iso(now or datetime.now(timezone.utc)),
        "since": str(since) if since is not None else None,
        "include_unattributed": bool(include_unattributed),
        "coverage_note": coverage_note,
        "rows": rows,
    })
