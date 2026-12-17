#!/usr/bin/env python3
import json
import sys
from pathlib import Path

try:
    from jsonschema import Draft202012Validator, FormatChecker
except ImportError:
    print("jsonschema is required: python -m pip install jsonschema", file=sys.stderr)
    raise

ROOT = Path(__file__).resolve().parents[1]
_SCHEMA_PATH = ROOT / "schemas" / "cosmos-record.schema.json"
if not _SCHEMA_PATH.exists():
    _SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "cosmos-record.schema.json"
SCHEMA = json.loads(_SCHEMA_PATH.read_text())
FIXTURES = [
    ROOT / "fixtures" / "personal" / "graph.json",
    ROOT / "fixtures" / "developer" / "graph.json",
    ROOT / "fixtures" / "company" / "graph.json",
]

NODE_TYPES = {"entity","actor","artifact","knowledge","task","capability","context_bundle","session","event"}

def all_cosmos_refs(value):
    if isinstance(value, str) and value.startswith("cosmos:"):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from all_cosmos_refs(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key == "id":
                continue
            yield from all_cosmos_refs(item)

def fail(errors, fixture, message):
    errors.append(f"{fixture}: {message}")

def validate_graph(path, *, schema_scope=None):
    """Validate a Cosmos graph.

    ``path`` may be either:
      - a ``Path`` / ``str`` pointing at a JSON file containing a list of records, or
      - an in-memory list of records (for unit-style validation without a fixture).

    ``schema_scope``: optional iterable of indices into the record list restricting
    which records get JSON-Schema structural validation (the expensive
    ``Draft202012Validator.iter_errors`` pass). Every other check below — duplicate
    ids, unresolved internal references, edge source/target shape, context_bundle
    authority — always covers the *full* record set regardless of ``schema_scope``,
    because those are cheap (pure Python, no jsonschema) and cannot be soundly
    scoped: a new record can reference, or be referenced by, any existing one.
    ``schema_scope=None`` (the default) validates every record's schema, i.e.
    today's behavior; every existing caller that does not pass it is unaffected.
    A caller only passes a scope when it can prove the excluded records are
    byte-identical to ones already validated by a prior call (see
    ``cosmos_developer_world.refresh_project_world`` and
    ``cosmos_capture_hook._new_validation_errors``), since an unchanged record
    cannot have newly become schema-invalid.

    Returns a list of human-readable error strings (empty == valid). Never raises.
    """
    if isinstance(path, (list, tuple)):
        data = list(path)
        label = "<in-memory graph>"
    else:
        p = Path(path)
        data = json.loads(p.read_text())
        label = str(p)
    errors = []
    if not isinstance(data, list) or not data:
        return [f"{label}: graph must be a non-empty JSON array"]

    validator = Draft202012Validator(SCHEMA, format_checker=FormatChecker())
    indices = range(len(data)) if schema_scope is None else schema_scope
    for i in indices:
        record = data[i]
        for err in sorted(validator.iter_errors(record), key=lambda e: list(e.path)):
            loc = ".".join(map(str, err.path))
            fail(errors, label, f"record[{i}] schema error at {loc or '<root>'}: {err.message}")

    ids = [r.get("id") for r in data if isinstance(r, dict)]
    if len(ids) != len(set(ids)):
        fail(errors, label, "duplicate Cosmos IDs")

    by_id = {r["id"]: r for r in data if isinstance(r, dict) and "id" in r}
    for record in data:
        for ref in all_cosmos_refs(record):
            if ref not in by_id:
                fail(errors, label, f"unresolved internal reference {ref} from {record.get('id')}")

        if record.get("record_type") == "edge":
            src = by_id.get(record.get("source"))
            tgt = by_id.get(record.get("target"))
            if not src or src.get("record_type") != "node":
                fail(errors, label, f"edge {record.get('id')} source is not a Node")
            if not tgt or tgt.get("record_type") != "node":
                fail(errors, label, f"edge {record.get('id')} target is not a Node")
            if record.get("relation_type") == "core.contradicts" and record.get("source","") >= record.get("target",""):
                fail(errors, label, f"symmetric edge {record.get('id')} is not canonical-order")

        if record.get("node_type") == "context_bundle":
            if record.get("authority",{}).get("class") != "derived":
                fail(errors, label, f"context bundle {record.get('id')} is not derived")

    return errors

def main():
    errors = []
    for fixture in FIXTURES:
        errors.extend(validate_graph(fixture))
    if errors:
        print("\n".join(errors), file=sys.stderr)
        print(f"FAIL: {len(errors)} ontology validation error(s)", file=sys.stderr)
        return 1
    print(f"PASS: {len(FIXTURES)} fixtures validate against Cosmos record schema and cross-record integrity checks")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
