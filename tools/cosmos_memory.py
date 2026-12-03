"""Durable project memory (M4): what an agent decided or learned, kept in THIS project's world.

Storage is ``cosmos-memory.jsonl`` at the project root: append-only, one JSON object per line,
human-readable, and committed with the project. It is deliberately not under ``.cosmos/``,
which is gitignored: memory must travel with the repository. Nothing in the projection writes
this file, so a refresh can never overwrite it.

Each line is either a new item or a supersession (an item whose ``supersedes`` names an earlier
item). The effective state is derived on read: an item another item supersedes is superseded,
and superseded items are never bound again (they stay visible through cosmos_query).

The world view merges active items as knowledge nodes at read time (``memory_records``); the
stored graph file is never changed.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from tools import cosmos_proc as subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MEMORY_FILE = "cosmos-memory.jsonl"
KINDS = ("decision", "rule", "fact", "lesson")
MAX_STATEMENT = 1000
MAX_ABOUT = 20
_KNOWLEDGE_CLASS = {"decision": "decision", "rule": "rule", "fact": "claim", "lesson": "claim"}


def memory_path(root: Path | str) -> Path:
    return Path(root) / MEMORY_FILE


def _normal(text: str) -> str:
    return re.sub(r"\s+", " ", str(text).strip().rstrip(".")).lower()


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _head(root: Path) -> str | None:
    try:
        completed = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True,
                                   text=True, timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip() if completed.returncode == 0 else None


def _norm_path(path: str) -> str:
    return str(path).replace("\\", "/").strip().strip("/").lower()


def _overlaps(a: list[str], b: list[str]) -> bool:
    """Two 'about' sets overlap when a path in one is the same as, or inside, a path in the other."""
    for x in a:
        for y in b:
            if x == y or x.startswith(y + "/") or y.startswith(x + "/"):
                return True
    return False


MIN_SHARED_TOPIC_WORDS = 2
MIN_TOPIC_OVERLAP = 0.4


def topic_overlap(a: str, b: str) -> tuple[int, float]:
    """(shared content words, share of the shorter statement's words) between two statements, after the binder's
    stemming. Two decisions that talk about the same thing share several content words; two that merely sit in the same
    folder do not (F-012: the old test compared the files they were about, which flagged unrelated decisions)."""
    from tools.cosmos_bind import tokens
    ta, tb = set(tokens(a)), set(tokens(b))
    if not ta or not tb:
        return 0, 0.0
    shared = len(ta & tb)
    return shared, shared / min(len(ta), len(tb))


def same_topic(a: str, b: str) -> bool:
    shared, share = topic_overlap(a, b)
    return shared >= MIN_SHARED_TOPIC_WORDS and share >= MIN_TOPIC_OVERLAP


def load(root: Path | str) -> tuple[list[dict[str, Any]], int]:
    """(records in file order with their line numbers, malformed line count)."""
    path = memory_path(root)
    if not path.is_file():
        return [], 0
    records: list[dict[str, Any]] = []
    malformed = 0
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            malformed += 1
            continue
        if isinstance(record, dict) and record.get("id"):
            record["_line"] = number
            records.append(record)
        else:
            malformed += 1
    return records, malformed


def effective(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """id -> item, with ``state`` ("active" or "superseded") and ``superseded_by`` derived."""
    items = {r["id"]: dict(r) for r in records if r.get("op", "add") == "add"}
    for item in items.values():
        item["state"] = "active"
        item["superseded_by"] = None
    for record in records:
        if not record.get("supersedes"):
            continue
        old = items.get(record["supersedes"])
        if old is not None:
            old["state"] = "superseded"
            old["superseded_by"] = record["id"]
    for record in records:  # a retraction is final: the item is never bound again (only visible to queries)
        if record.get("op") == "retract" and record.get("target") in items:
            item = items[record["target"]]
            item["state"] = "retracted"
            item["retracted_reason"] = record.get("reason")
            item["retracted_by"] = record.get("id")
    return items


def retract(root: Path | str, target: str, *, reason: str, provenance: dict[str, Any] | None = None) -> dict[str, Any]:
    """Retract a remembered item, with a reason. The item stays in the file (append-only), its state is "retracted", it is
    never bound again, and queries still show it as retracted."""
    root = Path(root).resolve()
    reason = " ".join(str(reason or "").split())
    if not reason:
        return {"status": "rejected", "error": "a retraction needs a reason"}
    records, _malformed = load(root)
    items = effective(records)
    item = items.get(target)
    if item is None:
        return {"status": "rejected", "error": f"{target!r} is not a remembered item in this project"}
    if item["state"] == "retracted":
        return {"status": "existing", "ref": target, "message": "already retracted; nothing was stored"}
    ident = "mem:retract-" + hashlib.sha256(f"{target}|{reason}".encode("utf-8")).hexdigest()[:16]
    _append(root, {"id": ident, "op": "retract", "kind": item["kind"], "target": target, "reason": reason,
                   "statement": item["statement"], "created_at": _now(), "head": _head(root),
                   "provenance": {"harness": str((provenance or {}).get("harness") or "unknown"),
                                  "session": (provenance or {}).get("session")}})
    return {"status": "retracted", "ref": target, "retraction": ident, "reason": reason, "kind": item["kind"],
            "file": MEMORY_FILE}


def remember(root: Path | str, statement: str, *, kind: str = "decision", about: list[str] | None = None,
             supersedes: str | None = None, provenance: dict[str, Any] | None = None) -> dict[str, Any]:
    root = Path(root).resolve()
    statement = " ".join(str(statement or "").split())
    if not statement:
        return {"status": "rejected", "error": "statement must be a non-empty sentence"}
    if len(statement) > MAX_STATEMENT:
        return {"status": "rejected", "error": f"statement is longer than {MAX_STATEMENT} characters"}
    if kind not in KINDS:
        return {"status": "rejected", "error": f"kind must be one of {', '.join(KINDS)}"}
    about_paths = [_norm_path(a) for a in (about or []) if str(a).strip()]
    if len(about_paths) > MAX_ABOUT:
        return {"status": "rejected", "error": f"at most {MAX_ABOUT} 'about' entries"}

    records, _malformed = load(root)
    items = effective(records)
    norm = _normal(statement)
    for item in items.values():
        if item.get("kind") == kind and _normal(item.get("statement", "")) == norm and item["state"] == "active":
            if supersedes is not None and supersedes != item["id"]:
                # The replacement is already remembered: record that it supersedes the older item.
                old = items.get(supersedes)
                if old is None:
                    return {"status": "rejected", "error": f"supersedes {supersedes!r} is not a remembered item in this project"}
                if old["state"] != "active":
                    return {"status": "rejected", "error": f"{supersedes!r} is already superseded by {old['superseded_by']}"}
                _append(root, {"id": item["id"], "op": "supersede", "kind": kind, "statement": item["statement"],
                               "supersedes": supersedes, "created_at": _now(), "head": _head(root),
                               "provenance": {"harness": str((provenance or {}).get("harness") or "unknown"),
                                              "session": (provenance or {}).get("session")}})
                return {"status": "superseded", "ref": item["id"], "supersedes": supersedes, "kind": kind,
                        "statement": item["statement"], "file": MEMORY_FILE}
            return {"status": "existing", "ref": item["id"], "kind": kind, "statement": item["statement"],
                    "message": "the same statement is already remembered; nothing was stored"}

    if supersedes is not None:
        old = items.get(supersedes)
        if old is None:
            return {"status": "rejected", "error": f"supersedes {supersedes!r} is not a remembered item in this project"}
        if old["state"] != "active":
            return {"status": "rejected", "error": f"{supersedes!r} is already superseded by {old['superseded_by']}"}

    conflicts: list[dict[str, Any]] = []
    if kind in ("decision", "rule") and supersedes is None:
        # F-012: statement-based. A possible conflict is an active item of the same kind that talks about the same thing
        # (shared content words), not merely one that is about the same files.
        for item in items.values():
            if item["state"] != "active" or item.get("kind") != kind:
                continue
            if same_topic(statement, item.get("statement", "")):
                conflicts.append({"ref": item["id"], "statement": item["statement"], "about": item.get("about") or []})

    ident = "mem:" + hashlib.sha256(f"{kind}|{norm}|{_now()}".encode("utf-8")).hexdigest()[:16]
    provenance = dict(provenance or {})
    record = {
        "id": ident,
        "op": "add",
        "kind": kind,
        "statement": statement,
        "about": about_paths,
        "supersedes": supersedes,
        "created_at": _now(),
        "head": _head(root),
        "provenance": {
            "harness": str(provenance.get("harness") or "unknown"),
            "session": provenance.get("session"),
        },
    }
    _append(root, record)
    result = {"status": "stored", "ref": ident, "kind": kind, "statement": statement, "about": about_paths,
              "supersedes": supersedes, "conflicts": conflicts, "created_at": record["created_at"],
              "head": record["head"], "file": MEMORY_FILE}
    if conflicts:
        names = "; ".join(f"{c['ref']} ({c['statement']})" for c in conflicts)
        result["warning"] = (f"possible conflict: an active item that says something about the same thing exists: {names}. "
                             "If this replaces it, call again with supersedes set to that ref.")
    return result


def _append(root: Path | str, record: dict[str, Any]) -> None:
    with memory_path(root).open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def memory_records(root: Path | str) -> list[dict[str, Any]]:
    """Active remembered items as world knowledge nodes, plus superseded ones (state-tagged)."""
    records, _malformed = load(root)
    items = effective(records)
    nodes: list[dict[str, Any]] = []
    for item in items.values():
        created = str(item.get("created_at") or "")
        nodes.append({
            "id": item["id"],
            "record_type": "node",
            "node_type": "knowledge",
            "schema": "cosmos.knowledge/1",
            "display_name": f"Remembered {item['kind']} — {MEMORY_FILE}:{item['_line']}",
            "authority": {"class": "cosmos"},
            "knowledge_class": _KNOWLEDGE_CLASS.get(item["kind"], "claim"),
            "statement": item["statement"],
            "lifecycle_state": item["state"],
            "scope_refs": [],
            "extensions": {"cosmos_developer_projection": {
                "kind": "knowledge",
                "managed": False,
                "remembered": created[:10] or None,
                "source_path": MEMORY_FILE,
                "source_line": item["_line"],
                "signal_label": item["kind"],
                "about": list(item.get("about") or []),
                "provenance": item.get("provenance"),
                "superseded_by": item.get("superseded_by"),
                "retracted_reason": item.get("retracted_reason"),
            }},
        })
    return nodes
