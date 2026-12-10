"""Keep the bundle Cosmos just gave an agent (F-011), so a person can see it later.

Extracted unchanged from the retired ``cosmos observe`` command (X-170). The
MCP server still records the last bind with ``record_last_bind`` after every
``cosmos_bind``: the record (``.cosmos/last-bind.json`` plus a
``context.bound`` receipt) is durable evidence of what an agent was given,
even though the static HTML page that used to display it is gone.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LAST_BIND_RELATIVE = ".cosmos/last-bind.json"
MAX_ITEMS_KEPT = 40
MAX_TEXT = 600


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _clip(value: Any, limit: int = MAX_TEXT) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[: limit - 1] + "…"
    return value


def record_last_bind(root: Path | str, task: str, terms: list[str] | None, payload: dict[str, Any],
                     harness: str | None = None) -> bool:
    """Keep the bundle Cosmos just gave an agent, so a person can see it later. Never raises: a failure to record must
    never fail a bind. Returns whether it was written."""
    try:
        path = Path(root) / LAST_BIND_RELATIVE
        if not (Path(root) / ".cosmos").is_dir():
            return False
        items = []
        for item in (payload.get("items") or [])[:MAX_ITEMS_KEPT]:
            items.append({key: _clip(item.get(key)) for key in
                          ("kind", "statement", "source", "why", "mandatory", "project_wide", "rank", "score")
                          if key in item})
        record = {"schema": "cosmos.last-bind/1", "recorded_at": _now(), "harness": harness,
                  "task": _clip(task, 1000), "terms": list(terms or [])[:30], "status": payload.get("status"),
                  "head": payload.get("head"), "world": payload.get("world"), "items": items,
                  "excluded": payload.get("excluded") or {"count": 0, "reasons": {}},
                  "index": payload.get("index"), "timings": payload.get("timings"),
                  "text": _clip(payload.get("text"), 4000)}
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + f".{os.getpid()}.tmp")
        temp.write_text(json.dumps(record, indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, path)
        try:
            from tools import cosmos_receipts as receipts

            identity = receipts.resolve_identity(root, {"harness": harness})
            receipts.record_event(
                root, "context.bound",
                summary=f"cosmos_bind context bound: {_clip(task, 120)}",
                harness=identity["harness"], model=identity["model"],
                details={"status": payload.get("status"), "head": payload.get("head"),
                         "items": len(items),
                         }
            )
        except Exception:  # noqa: BLE001 - a receipt must never break a bind
            pass
        return True
    except Exception:  # noqa: BLE001 - recording is best effort and must not break a bind
        return False
