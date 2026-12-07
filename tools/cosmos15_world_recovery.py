"""Create, verify, restore, and drill non-destructive Cosmos World snapshots."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from runtime.cosmos_runtime import ObjectiveRequest, RuntimeConfig, build_services


SCHEMA = "cosmos.world-backup/1"
WORLD_FILES = (
    "cosmos.environment.json",
    ".cosmos/actor-scripts.json",
    ".cosmos/first-inspection.json",
    ".cosmos/graph.json",
    ".cosmos/learning.json",
    ".cosmos/runtime.sqlite3",
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sqlite_backup(source: Path, target: Path) -> None:
    src = sqlite3.connect(source)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def _sqlite_profile(path: Path) -> dict[str, object]:
    connection = sqlite3.connect(path)
    try:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        foreign_key_violations = len(connection.execute("PRAGMA foreign_key_check").fetchall())
        definitions = connection.execute(
            "SELECT type, name, COALESCE(sql, '') FROM sqlite_master "
            "WHERE type IN ('table', 'index', 'trigger', 'view') ORDER BY type, name"
        ).fetchall()
        ddl = json.dumps(definitions, separators=(",", ":"), ensure_ascii=False)
        tables: dict[str, object] = {}
        for _kind, name, _sql in definitions:
            if _kind != "table" or name.startswith("sqlite_"):
                continue
            quoted = '"' + name.replace('"', '""') + '"'
            rows = connection.execute(f"SELECT * FROM {quoted} ORDER BY rowid").fetchall()
            encoded = json.dumps(rows, separators=(",", ":"), ensure_ascii=False, default=str)
            tables[name] = {"rows": len(rows), "sha256": hashlib.sha256(encoded.encode("utf-8")).hexdigest()}
        return {
            "integrity_check": integrity,
            "foreign_key_violations": foreign_key_violations,
            "schema_ddl_sha256": hashlib.sha256(ddl.encode("utf-8")).hexdigest(),
            "tables": tables,
        }
    finally:
        connection.close()


def _json_profile(path: Path) -> dict[str, object]:
    document = json.loads(path.read_text(encoding="utf-8"))
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    records = document if isinstance(document, list) else document.get("records", document.get("nodes", []))
    return {
        "schema": document.get("schema") if isinstance(document, dict) else None,
        "record_count": len(records) if isinstance(records, list) else None,
        "canonical_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    }


def backup(root: Path, output: Path) -> dict[str, object]:
    root = root.resolve()
    output = output.resolve()
    if output.exists():
        raise FileExistsError(f"refusing to overwrite backup: {output}")
    selected = [relative for relative in WORLD_FILES if (root / relative).is_file()]
    if ".cosmos/graph.json" not in selected or ".cosmos/runtime.sqlite3" not in selected:
        raise FileNotFoundError("World must contain .cosmos/graph.json and .cosmos/runtime.sqlite3")

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="cosmos-world-backup-") as tmp:
        staging = Path(tmp)
        records: list[dict[str, object]] = []
        for relative in selected:
            source = root / relative
            staged = staging / relative
            staged.parent.mkdir(parents=True, exist_ok=True)
            if relative.endswith("runtime.sqlite3"):
                _sqlite_backup(source, staged)
            else:
                shutil.copy2(source, staged)
            records.append({"path": relative, "sha256": _sha256(staged), "size": staged.stat().st_size})
        environment = root / "cosmos.environment.json"
        environment_doc = json.loads(environment.read_text(encoding="utf-8")) if environment.is_file() else {}
        manifest = {
            "schema": SCHEMA,
            "source_release": "cosmos-v1.5.0",
            "source_root_name": root.name,
            "environment_id": environment_doc.get("environment_id", environment_doc.get("id")),
            "environment_pack_version": environment_doc.get("pack_version", environment_doc.get("schema")),
            "graph_profile": _json_profile(staging / ".cosmos" / "graph.json"),
            "sqlite_profile": _sqlite_profile(staging / ".cosmos" / "runtime.sqlite3"),
            "files": records,
        }
        (staging / "backup-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(staging / "backup-manifest.json", "backup-manifest.json")
            for record in records:
                archive.write(staging / str(record["path"]), str(record["path"]))
    return verify(output)


def _safe_member(name: str) -> bool:
    path = PurePosixPath(name)
    return not path.is_absolute() and ".." not in path.parts and "" not in path.parts


def verify(bundle: Path) -> dict[str, object]:
    bundle = bundle.resolve()
    errors: list[str] = []
    with zipfile.ZipFile(bundle) as archive:
        names = set(archive.namelist())
        if "backup-manifest.json" not in names:
            raise ValueError("backup-manifest.json is missing")
        if any(not _safe_member(name) for name in names):
            raise ValueError("bundle contains an unsafe path")
        manifest = json.loads(archive.read("backup-manifest.json"))
        if manifest.get("schema") != SCHEMA:
            errors.append(f"unexpected schema: {manifest.get('schema')}")
        for record in manifest.get("files", []):
            name = record["path"]
            if name not in names:
                errors.append(f"missing file: {name}")
                continue
            payload = archive.read(name)
            actual = hashlib.sha256(payload).hexdigest()
            if actual != record["sha256"]:
                errors.append(f"digest mismatch: {name}")
            if len(payload) != record["size"]:
                errors.append(f"size mismatch: {name}")
        with tempfile.TemporaryDirectory(prefix="cosmos-world-verify-") as tmp:
            graph_path = Path(tmp) / "graph.json"
            db_path = Path(tmp) / "runtime.sqlite3"
            graph_path.write_bytes(archive.read(".cosmos/graph.json"))
            db_path.write_bytes(archive.read(".cosmos/runtime.sqlite3"))
            if _json_profile(graph_path) != manifest.get("graph_profile"):
                errors.append("graph semantic profile mismatch")
            if _sqlite_profile(db_path) != manifest.get("sqlite_profile"):
                errors.append("SQLite semantic profile mismatch")
    return {"passed": not errors, "bundle": str(bundle), "file_count": len(manifest.get("files", [])), "errors": errors}


def restore(bundle: Path, target: Path) -> dict[str, object]:
    checked = verify(bundle)
    if not checked["passed"]:
        raise ValueError(f"bundle verification failed: {checked['errors']}")
    target = target.resolve()
    if target.exists():
        raise FileExistsError(f"restore target must not exist: {target}")
    target.mkdir(parents=True)
    try:
        with zipfile.ZipFile(bundle) as archive:
            manifest = json.loads(archive.read("backup-manifest.json"))
            for record in manifest["files"]:
                relative = PurePosixPath(record["path"])
                destination = target.joinpath(*relative.parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(record["path"]) as source, destination.open("xb") as output:
                    shutil.copyfileobj(source, output)
        restored = {record["path"]: _sha256(target.joinpath(*PurePosixPath(record["path"]).parts)) for record in manifest["files"]}
        expected = {record["path"]: record["sha256"] for record in manifest["files"]}
        if restored != expected:
            raise ValueError("restored file digests do not match the backup manifest")
        db = target / ".cosmos" / "runtime.sqlite3"
        sqlite_profile = _sqlite_profile(db)
        graph_profile = _json_profile(target / ".cosmos" / "graph.json")
        if sqlite_profile["integrity_check"] != "ok" or sqlite_profile["foreign_key_violations"] != 0:
            raise ValueError(f"restored SQLite checks failed: {sqlite_profile}")
        if sqlite_profile != manifest["sqlite_profile"] or graph_profile != manifest["graph_profile"]:
            raise ValueError("restored semantic profiles do not match the pre-migration World")
        return {
            "passed": True,
            "target": str(target),
            "file_count": len(restored),
            "sqlite_integrity": sqlite_profile["integrity_check"],
            "foreign_key_violations": sqlite_profile["foreign_key_violations"],
            "schema_ddl_sha256": sqlite_profile["schema_ddl_sha256"],
            "graph_canonical_sha256": graph_profile["canonical_sha256"],
        }
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise


def drill() -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="cosmos15-rollback-drill-") as tmp:
        base = Path(tmp)
        live = base / "live-world"
        (live / ".cosmos").mkdir(parents=True)
        repository_root = Path(__file__).resolve().parents[1]
        shutil.copy2(repository_root / "fixtures" / "developer" / "phase8-proof-manifest.json", live / "cosmos.environment.json")
        shutil.copy2(repository_root / "fixtures" / "developer" / "phase8-proof-graph.json", live / ".cosmos" / "graph.json")
        shutil.copy2(repository_root / "fixtures" / "developer" / "phase8-proof-actor-scripts.json", live / ".cosmos" / "actor-scripts.json")
        shutil.copy2(repository_root / "fixtures" / "developer" / "phase8-proof-learning.json", live / ".cosmos" / "learning.json")
        (live / ".cosmos" / "first-inspection.json").write_text("{}\n", encoding="utf-8")

        database = live / ".cosmos" / "runtime.sqlite3"
        services = build_services(RuntimeConfig(database_path=database, environment_ref="cosmos:phase8:developer"))
        intake = services.intake_objective(ObjectiveRequest(
            objective="Prove Cosmos 1.5 World backup and copy-based recovery.",
            requester_ref="cosmos:01990000-0001-7000-8000-000000000001",
            environment_ref="cosmos:phase8:developer",
            environment_revision="cosmos-v1.5.0",
            scope_refs=["repo:atlas-api"],
            execution_actor_ref="cosmos:01990000-0002-7000-8000-000000000009",
            modality_hints=["text"],
            tool_hints=["repository"],
            completion_criteria=["backup is verified"],
            evidence_criteria=["restored digests match"],
            idempotency_key="cosmos15-rollback-drill",
        ))

        original_graph = _sha256(live / ".cosmos" / "graph.json")
        bundle = base / "pre-migration.zip"
        backup_result = backup(live, bundle)
        (live / ".cosmos" / "graph.json").write_text(json.dumps({"schema": "cosmos.graph/2", "records": [{"mutated": True}]}) + "\n", encoding="utf-8")
        mutated_graph = _sha256(live / ".cosmos" / "graph.json")
        recovered = base / "recovered-world"
        restore_result = restore(bundle, recovered)
        recovered_graph = _sha256(recovered / ".cosmos" / "graph.json")
        passed = backup_result["passed"] and restore_result["passed"] and original_graph == recovered_graph and mutated_graph != recovered_graph
        return {
            "passed": passed,
            "backup_verified": backup_result["passed"],
            "restore_verified": restore_result["passed"],
            "restored_matches_pre_migration": original_graph == recovered_graph,
            "live_mutation_was_not_overwritten": mutated_graph != recovered_graph,
            "sqlite_integrity": restore_result["sqlite_integrity"],
            "foreign_key_violations": restore_result["foreign_key_violations"],
            "schema_ddl_sha256": restore_result["schema_ddl_sha256"],
            "graph_canonical_sha256": restore_result["graph_canonical_sha256"],
            "representative_task_ref": intake.task.task_ref,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    backup_parser = subparsers.add_parser("backup")
    backup_parser.add_argument("--root", type=Path, required=True)
    backup_parser.add_argument("--output", type=Path, required=True)
    verify_parser = subparsers.add_parser("verify")
    verify_parser.add_argument("--bundle", type=Path, required=True)
    restore_parser = subparsers.add_parser("restore")
    restore_parser.add_argument("--bundle", type=Path, required=True)
    restore_parser.add_argument("--target", type=Path, required=True)
    subparsers.add_parser("drill")
    args = parser.parse_args()

    if args.command == "backup":
        result = backup(args.root, args.output)
    elif args.command == "verify":
        result = verify(args.bundle)
    elif args.command == "restore":
        result = restore(args.bundle, args.target)
    else:
        result = drill()
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
