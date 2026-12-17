"""Durable tamper-evident effect log (PV-B2).

Extracted from the retired Studio host (``tools/cosmos_studio_app.py``, removed
by X-170) so the CLI, the MCP server and the guardrails keep the same
hash-chained JSONL ledger, the same default path (``.cosmos/studio/effect-log.jsonl``)
and the same ``COSMOS_STUDIO_EFFECT_LOG`` override for every existing World.

The default path belongs to the *active* World, not to the package checkout:
an attached project keeps its ledger under its own ``.cosmos/studio`` folder,
which is the path ``cosmos delta`` and the hypothesis/lineage readers use.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# The package checkout, used by tests to locate the repository. Ledger paths are
# never derived from it: they belong to the active World (see _active_project_root).
REPO_ROOT = Path(__file__).resolve().parent.parent

_EFFECT_LOG_GENESIS = "0" * 64
_EFFECT_LOG_CHAIN_STATE: dict[str, Any] = {
    "loaded": False,
    "path": None,
    "sequence": 0,
    "previous_chain_digest": _EFFECT_LOG_GENESIS,
}


def _now_iso() -> str:
    """Return the current UTC time in ISO-8601 for durable event stamps."""
    return datetime.now(timezone.utc).isoformat()


def _active_project_root() -> Path:
    """The World a write belongs to.

    ``COSMOS_PROJECT_ROOT`` names the invoking project explicitly; otherwise the
    nearest folder above the working folder that holds a ``.git`` entry (a
    worktree has a ``.git`` file); otherwise the working folder itself. The
    package checkout's location is never used: an attached World keeps its
    ledger inside its own ``.cosmos/studio`` folder.
    """
    raw = os.environ.get("COSMOS_PROJECT_ROOT")
    if raw:
        return Path(raw).resolve()
    here = Path.cwd().resolve()
    for folder in (here, *here.parents):
        if (folder / ".git").exists():
            return folder
    return here


def _effect_log_path(log_path: str | Path | None = None) -> Path:
    """Resolve the durable effect-log path.

    An explicit ``log_path`` wins (the caller already resolved the World), then
    ``COSMOS_STUDIO_EFFECT_LOG`` (the test/demo override), then the default under
    the active World's ``.cosmos/studio``.
    """
    if log_path:
        return Path(log_path)
    override = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
    if override:
        return Path(override)
    return _active_project_root() / ".cosmos" / "studio" / "effect-log.jsonl"


def _canonical_effect_payload(event: dict[str, Any]) -> str:
    """Canonical JSON of the chain-covered event fields (chain fields excluded)."""
    payload = {
        key: event[key]
        for key in ("event_id", "effect_id", "action", "scope", "timestamp", "actor")
        if key in event
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _load_effect_log_chain(log_path: str | Path | None = None) -> None:
    """Initialize chain state from the durable log (restart recovery)."""
    state = _EFFECT_LOG_CHAIN_STATE
    path = _effect_log_path(log_path)
    if state["loaded"] and state.get("path") == str(path):
        return
    state["loaded"] = False
    state["sequence"] = 0
    state["previous_chain_digest"] = _EFFECT_LOG_GENESIS
    if path.exists():
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                record = json.loads(line)
                state["sequence"] = int(record.get("sequence", state["sequence"] + 1))
                digest = record.get("chain_digest")
                if digest:
                    state["previous_chain_digest"] = digest
    state["path"] = str(path)
    state["loaded"] = True


def _append_effect_event(action: str, effect_id: str, scope: dict[str, Any],
                         timestamp: str, actor: str,
                         log_path: str | Path | None = None) -> dict[str, Any]:
    """Append one chain-covered event to the durable effect log."""
    _load_effect_log_chain(log_path)
    state = _EFFECT_LOG_CHAIN_STATE
    event: dict[str, Any] = {
        "event_id": str(uuid.uuid4()),
        "effect_id": effect_id,
        "action": action,
        "scope": scope,
        "timestamp": timestamp,
        "actor": actor,
    }
    sequence = state["sequence"] + 1
    previous_chain_digest = state["previous_chain_digest"]
    event_digest = hashlib.sha256(
        _canonical_effect_payload(event).encode("utf-8")
    ).hexdigest()
    chain_digest = hashlib.sha256(
        (previous_chain_digest + event_digest).encode("utf-8")
    ).hexdigest()
    record = {
        **event,
        "sequence": sequence,
        "event_digest": event_digest,
        "previous_chain_digest": previous_chain_digest,
        "chain_digest": chain_digest,
    }
    path = _effect_log_path(log_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True, separators=(",", ":"),
                                ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    state["sequence"] = sequence
    state["previous_chain_digest"] = chain_digest
    return record


def list_effect_log(log_path: str | Path | None = None) -> list[dict[str, Any]]:
    """Return the durable effect log, oldest first (restart-persistent)."""
    path = _effect_log_path(log_path)
    if not path.exists():
        return []
    events: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                events.append(json.loads(line))
    return events


def verify_effect_log(log_path: str | Path | None = None) -> dict[str, Any]:
    """Recompute the hash chain over the durable effect log.

    Returns {"valid": bool, "entries": int, "broken_at_sequence": int|None}.
    Detects any modification of a recorded event payload, any break in the
    previous_chain_digest linkage, and any chain_digest forgery.
    """
    path = _effect_log_path(log_path)
    if not path.exists():
        return {"valid": True, "entries": 0, "broken_at_sequence": None}
    previous_chain_digest = _EFFECT_LOG_GENESIS
    count = 0
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            count += 1
            expected_event_digest = hashlib.sha256(
                _canonical_effect_payload(record).encode("utf-8")
            ).hexdigest()
            expected_chain_digest = hashlib.sha256(
                (previous_chain_digest + expected_event_digest).encode("utf-8")
            ).hexdigest()
            if (record.get("event_digest") != expected_event_digest
                    or record.get("previous_chain_digest") != previous_chain_digest
                    or record.get("chain_digest") != expected_chain_digest):
                return {
                    "valid": False,
                    "entries": count,
                    "broken_at_sequence": record.get("sequence"),
                }
            previous_chain_digest = record["chain_digest"]
    return {"valid": True, "entries": count, "broken_at_sequence": None}
