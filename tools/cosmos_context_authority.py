#!/usr/bin/env python3
"""Cosmos Context Authority — Phase DEF-1 (GCCM Layer 1).

Context Attestation Engine & Merkle Graph Compiler implementing the
Governed Context-Capability Mesh (GCCM) Layer 1: Signed Context Leases.

Core invariant (docs/verification/COSMOS-CONTEXT-INTEGRITY-GOVERNANCE-INVESTIGATION.md §20):

    Governed Knowledge Confers Governed Capability.

An actor possesses only those capabilities for which it holds a current,
verified, signature-valid Context Lease whose Merkle root matches the live
workspace. When authoritative context is missing, stale, expired, forged,
or contradicted, governed capabilities (Tier 1-4) are revoked fail-closed.
Tier 0 passive read remains exempt (audit-logged).

CLI:
    python tools/cosmos_context_authority.py mint   --actor A --harness H --task-id T --task-title "..." [--ttl 900] [--governed ...]
    python tools/cosmos_context_authority.py verify --lease-id L
    python tools/cosmos_context_authority.py delta  --lease-id L
    python tools/cosmos_context_authority.py status --lease-id L

State:
    Leases persist under .cosmos/context-leases/ ; signing key at
    .cosmos/context-authority.key (auto-generated, never committed).
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import secrets
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
LEASE_SCHEMA = "cosmos.context-lease/1"
VERDICT_SCHEMA = "cosmos.context-verdict/1"
DEFAULT_TTL_SECONDS = 900  # 15 minutes per investigation spec §14 example
LEASES_DIR = ".cosmos/context-leases"
KEY_FILE = ".cosmos/context-authority.key"

LEAF_DOMAIN = "cosmos-context-leaf/1"
NODE_DOMAIN = "cosmos-context-node/1"
ROOT_DOMAIN = "cosmos-context-root/1"
HMAC_DOMAIN = "cosmos-context-lease-hmac/1"

# Canonical governed document set (the cold-start read order backbone).
# All are architecture-level docs: any edit invalidates globally (§7 event 2).
DEFAULT_GOVERNED_DOCUMENTS = (
    "AGENTS.md",
    "cosmos.environment.json",
    ".cosmos/CURRENT.md",
    "docs/ROADMAP.md",
    "docs/ARCHITECTURE.md",
    "docs/PRINCIPLES.md",
    "docs/EXECUTION-PROTOCOL.md",
    "docs/TERMINOLOGY.md",
)

# Capability tiers per investigation spec §6. Tier 0 is the read-only
# exemption; Tiers 1-4 are governed and revoked fail-closed on any verdict
# other than VALID.
TIER_0_READ = "tier_0_read"
TIER_1_WRITE = "tier_1_write"
TIER_2_SHELL = "tier_2_shell"
TIER_3_NETWORK = "tier_3_network"
TIER_4_PRODUCTION = "tier_4_production_deploy"
GOVERNED_TIERS = (TIER_1_WRITE, TIER_2_SHELL, TIER_3_NETWORK, TIER_4_PRODUCTION)
ALL_TIERS = (TIER_0_READ,) + GOVERNED_TIERS

# Verdicts
VALID = "VALID"
EXPIRED = "EXPIRED"
DRIFTED = "DRIFTED"
INVALID = "INVALID"
FORGED = "FORGED"
MISSING = "MISSING"


def canonical_json(payload: Any) -> str:
    """Deterministic JSON serialization used for hashing and signing."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: str | bytes) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return "sha256:" + hashlib.sha256(data).hexdigest()


def file_digest(path: Path) -> str:
    """Digest a file's bytes; a missing file digests as a stable sentinel."""
    try:
        return sha256_hex(path.read_bytes())
    except OSError:
        return sha256_hex(b"\x00cosmos-missing-file")


# --------------------------------------------------------------------------
# Merkle graph compiler
# --------------------------------------------------------------------------

def leaf_hash(path: str, digest: str) -> str:
    return sha256_hex(f"{LEAF_DOMAIN}|{path}|{digest}")


def merkle_parent(left: str, right: str) -> str:
    return sha256_hex(f"{NODE_DOMAIN}|{left}|{right}")


def compile_merkle_tree(entries: dict[str, str]) -> dict[str, Any]:
    """Compile a path->file-digest mapping into a deterministic Merkle tree.

    Leaves are ordered by path. Odd node counts promote a duplicated last
    hash (standard padding) so the root is always well-defined.
    """
    paths = sorted(entries)
    if not paths:
        root = sha256_hex(f"{ROOT_DOMAIN}|empty")
        return {"root": root, "leaves": {}, "levels": [[root]]}
    leaves = {path: leaf_hash(path, entries[path]) for path in paths}
    level = [leaves[path] for path in paths]
    levels = [list(level)]
    while len(level) > 1:
        if len(level) % 2 == 1:
            level = level + [level[-1]]
        level = [merkle_parent(level[i], level[i + 1]) for i in range(0, len(level), 2)]
        levels.append(level)
    root = sha256_hex(f"{ROOT_DOMAIN}|{level[0]}")
    return {"root": root, "leaves": leaves, "levels": levels}


def compile_workspace_tree(project_root: Path, governed: list[str] | tuple[str, ...]) -> dict[str, Any]:
    """Digest the governed document set on disk and compile the Merkle tree."""
    entries: dict[str, str] = {}
    for rel in governed:
        entries[rel.replace("\\", "/")] = file_digest(project_root / rel)
    tree = compile_merkle_tree(entries)
    tree["documents"] = {rel: entries[rel] for rel in sorted(entries)}
    return tree


def context_delta(current: dict[str, Any], leased: dict[str, Any]) -> dict[str, Any]:
    """Compute the context delta between two compiled trees (token-efficient:
    only digests and paths are compared, never document bodies)."""
    current_docs = current.get("documents", {})
    leased_docs = leased.get("documents", {})
    changed = sorted(
        path
        for path in set(current_docs) & set(leased_docs)
        if current_docs[path] != leased_docs[path]
    )
    added = sorted(set(current_docs) - set(leased_docs))
    removed = sorted(set(leased_docs) - set(current_docs))
    return {
        "schema": "cosmos.context-delta/1",
        "drifted": bool(changed or added or removed),
        "changed": [
            {"path": p, "leased_digest": leased_docs[p], "current_digest": current_docs[p]}
            for p in changed
        ],
        "added": [{"path": p, "current_digest": current_docs[p]} for p in added],
        "removed": [{"path": p, "leased_digest": leased_docs[p]} for p in removed],
    }


# --------------------------------------------------------------------------
# Signing key management
# --------------------------------------------------------------------------

def ensure_signing_key(project_root: Path) -> bytes:
    """Return the project's random HMAC signing key, creating it exactly once.

    W1a.08 (audit finding C3): the key used to be ``sha256(domain | project path)``,
    so anyone who knew the path could forge a lease. It is now 32 random bytes in
    ``.cosmos/context-authority.key`` (gitignored), created with O_EXCL so concurrent
    minters agree on one key. Leases signed with the old derived key verify as FORGED.
    Honest limit: an agent running as the same OS user can read this file, so leases
    are tamper-evident, not tamper-resistant, until the W2 service holds the key.
    """
    key_path = project_root / KEY_FILE
    key_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "wb") as handle:
            handle.write(secrets.token_bytes(32))
    for _ in range(50):
        key = key_path.read_bytes()
        if len(key) == 32:
            return key
        time.sleep(0.01)  # another process is still writing the key
    raise ValueError(f"context authority key at {key_path} is malformed; refusing to sign (fail-closed)")


def lease_signature(key: bytes, payload: dict[str, Any]) -> str:
    message = canonical_json(payload).encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


# --------------------------------------------------------------------------
# Lease lifecycle
# --------------------------------------------------------------------------

def leases_dir(project_root: Path) -> Path:
    return project_root / LEASES_DIR


def next_generation(project_root: Path) -> int:
    """Monotonic generation counter over the persisted lease store."""
    directory = leases_dir(project_root)
    highest = 0
    if directory.is_dir():
        for lease_file in directory.glob("lease-*.json"):
            try:
                record = json.loads(lease_file.read_text(encoding="utf-8"))
                highest = max(highest, int(record.get("lease", {}).get("generation", 0)))
            except (OSError, ValueError, AttributeError):
                continue
    return highest + 1


def mint_lease(
    project_root: Path,
    actor_id: str,
    harness: str,
    task_id: str,
    task_title: str,
    governed: list[str] | tuple[str, ...] | None = None,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    capability_overrides: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Mint a signed Context Lease binding the current Merkle root to the
    active task. Fail-closed: raises if the governed set hashes to nothing."""
    governed = list(governed or DEFAULT_GOVERNED_DOCUMENTS)
    tree = compile_workspace_tree(project_root, governed)
    if not tree["documents"]:
        raise ValueError("Governed document set is empty; refusing to mint (fail-closed)")

    now = time.time()
    generation = next_generation(project_root)
    capabilities: dict[str, str] = {
        TIER_0_READ: "GRANTED (audit-logged exemption)",
        TIER_1_WRITE: "GRANTED",
        TIER_2_SHELL: "GRANTED",
        TIER_3_NETWORK: "GRANTED",
        TIER_4_PRODUCTION: "DENIED (Reason: Four-Eyes human approval signature missing)",
    }
    if capability_overrides:
        for tier, status in capability_overrides.items():
            if tier not in ALL_TIERS:
                raise ValueError(f"Unknown capability tier: {tier}")
            capabilities[tier] = status

    lease_id = f"lease:cl-{uuid.uuid4().hex[:8]}"
    issued_at = datetime.now(timezone.utc)
    lease = {
        "schema": LEASE_SCHEMA,
        "lease_id": lease_id,
        "generation": generation,
        "actor_id": actor_id,
        "harness": harness,
        "active_task": {"task_id": task_id, "title": task_title},
        "context_integrity": {
            "merkle_root": tree["root"],
            "governed_documents": sorted(tree["documents"]),
            "document_digests": {p: tree["documents"][p] for p in sorted(tree["documents"])},
        },
        "capabilities": capabilities,
        "issued_at": issued_at.isoformat(),
        "expires_at": datetime.fromtimestamp(now + ttl_seconds, timezone.utc).isoformat(),
        "ttl_seconds": ttl_seconds,
    }
    key = ensure_signing_key(project_root)
    lease["signature"] = lease_signature(key, lease)

    directory = leases_dir(project_root)
    directory.mkdir(parents=True, exist_ok=True)
    safe_name = lease_id.replace(":", "-").replace("lease-cl-", "lease-")
    (directory / f"{safe_name}.json").write_text(
        json.dumps({"lease": lease}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return lease


def load_lease(project_root: Path, lease_id: str) -> dict[str, Any] | None:
    directory = leases_dir(project_root)
    if not directory.is_dir():
        return None
    safe_name = lease_id.replace(":", "-").replace("lease-cl-", "lease-")
    lease_file = directory / f"{safe_name}.json"
    if not lease_file.is_file():
        return None
    try:
        return json.loads(lease_file.read_text(encoding="utf-8"))["lease"]
    except (OSError, ValueError, KeyError):
        return None


def verify_lease(
    project_root: Path,
    lease_id: str,
    governed: list[str] | tuple[str, ...] | None = None,
    now: float | None = None,
    active_task_id: str | None = None,
) -> dict[str, Any]:
    """Fail-closed verification. Governed capabilities are GRANTED only when
    the verdict is VALID; every other path revokes Tier 1-4."""
    lease = load_lease(project_root, lease_id)
    if lease is None:
        return _verdict(MISSING, lease_id, "Lease not found in store; capabilities revoked fail-closed.", revoked=True)

    lease_copy = {k: v for k, v in lease.items() if k != "signature"}
    key = ensure_signing_key(project_root)
    expected = lease_signature(key, lease_copy)
    provided = lease.get("signature", "")
    if not hmac.compare_digest(expected, provided):
        return _verdict(FORGED, lease_id, "Lease HMAC signature mismatch; capabilities revoked fail-closed.", revoked=True, lease=lease)

    now = now if now is not None else time.time()
    try:
        expires = datetime.fromisoformat(lease["expires_at"]).timestamp()
    except (KeyError, ValueError):
        return _verdict(FORGED, lease_id, "Lease expiry unparseable; capabilities revoked fail-closed.", revoked=True, lease=lease)
    if now >= expires:
        return _verdict(EXPIRED, lease_id, "Context lease TTL elapsed; re-mint required.", revoked=True, lease=lease)

    bound_task = lease.get("active_task", {}).get("task_id")
    if active_task_id is not None and active_task_id != bound_task:
        return _verdict(
            INVALID, lease_id,
            f"Task binding mismatch: lease bound to '{bound_task}', actor claims '{active_task_id}'.",
            revoked=True, lease=lease,
        )

    governed_docs = list(
        governed
        or lease.get("context_integrity", {}).get("governed_documents")
        or DEFAULT_GOVERNED_DOCUMENTS
    )
    current_tree = compile_workspace_tree(project_root, governed_docs)
    leased_tree = {
        "root": lease.get("context_integrity", {}).get("merkle_root"),
        "documents": lease.get("context_integrity", {}).get("document_digests", {}),
    }
    delta = context_delta(current_tree, leased_tree)
    if current_tree["root"] != leased_tree["root"]:
        return _verdict(
            DRIFTED, lease_id,
            "Workspace Merkle root mismatch: governed context changed since delivery; "
            "rehydrate via incremental delta then re-mint.",
            revoked=True, lease=lease, delta=delta,
        )

    return _verdict(
        VALID, lease_id,
        "Lease signature, freshness, task binding, and Merkle root all verified.",
        revoked=False, lease=lease, delta=delta,
    )


def _verdict(
    status: str,
    lease_id: str,
    message: str,
    revoked: bool,
    lease: dict[str, Any] | None = None,
    delta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    capabilities = {
        TIER_0_READ: "GRANTED (audit-logged exemption)",
        **{tier: "REVOKED (fail-closed)" for tier in GOVERNED_TIERS},
    }
    if status == VALID and lease:
        capabilities = dict(lease.get("capabilities", capabilities))
    record = {
        "schema": VERDICT_SCHEMA,
        "lease_id": lease_id,
        "status": status,
        "message": message,
        "governed_capabilities_revoked": revoked,
        "capabilities": capabilities,
    }
    if lease:
        record["generation"] = lease.get("generation")
        record["actor_id"] = lease.get("actor_id")
        record["harness"] = lease.get("harness")
        record["active_task"] = lease.get("active_task")
        record["merkle_root"] = lease.get("context_integrity", {}).get("merkle_root")
        record["issued_at"] = lease.get("issued_at")
        record["expires_at"] = lease.get("expires_at")
    if delta is not None:
        record["delta"] = delta
    return record


def human_status(verdict: dict[str, Any]) -> str:
    """Render the §14 human-readable context integrity status report."""
    status = verdict.get("status", MISSING)
    lines = [
        "=" * 80,
        "COSMOS CONTEXT INTEGRITY STATUS REPORT".center(80),
        "=" * 80,
        f"Lease ID:      {verdict.get('lease_id', 'n/a')}",
        f"Overall State: {status}",
        f"Revoked:       {'YES (fail-closed)' if verdict.get('governed_capabilities_revoked') else 'no'}",
    ]
    if verdict.get("active_task"):
        task = verdict["active_task"]
        lines.append(f"Active Task:   {task.get('task_id')} (\"{task.get('title')}\")")
    if verdict.get("merkle_root"):
        lines.append(f"Merkle Root:   {verdict['merkle_root'][:38]}...")
    lines.append("")
    lines.append(f"Message:       {verdict.get('message', '')}")
    delta = verdict.get("delta")
    if delta and delta.get("drifted"):
        lines.append("")
        lines.append("CONTEXT DELTA:")
        for entry in delta.get("changed", []):
            lines.append(f"  [~] {entry['path']}")
        for entry in delta.get("added", []):
            lines.append(f"  [+] {entry['path']}")
        for entry in delta.get("removed", []):
            lines.append(f"  [-] {entry['path']}")
    lines.append("")
    lines.append("CAPABILITY ENVELOPE:")
    for tier, state in verdict.get("capabilities", {}).items():
        marker = "✓" if "GRANT" in str(state) else "x"
        lines.append(f"  [{marker}] {tier}: {state}")
    lines.append("=" * 80)
    return "\n".join(lines)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cosmos Context Authority (GCCM Layer 1)")
    parser.add_argument("--root", default=".", help="Project root (default: cwd)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_mint = sub.add_parser("mint", help="Mint a signed context lease")
    p_mint.add_argument("--actor", required=True)
    p_mint.add_argument("--harness", required=True)
    p_mint.add_argument("--task-id", required=True)
    p_mint.add_argument("--task-title", required=True)
    p_mint.add_argument("--ttl", type=int, default=DEFAULT_TTL_SECONDS)
    p_mint.add_argument("--governed", nargs="*", default=None)
    p_mint.add_argument("--deny-tier", action="append", default=[], choices=list(GOVERNED_TIERS))

    p_verify = sub.add_parser("verify", help="Verify a lease fail-closed")
    p_verify.add_argument("--lease-id", required=True)
    p_verify.add_argument("--governed", nargs="*", default=None)
    p_verify.add_argument("--active-task-id", default=None)

    p_delta = sub.add_parser("delta", help="Show context delta for a lease")
    p_delta.add_argument("--lease-id", required=True)
    p_delta.add_argument("--governed", nargs="*", default=None)

    p_status = sub.add_parser("status", help="Human-readable status report")
    p_status.add_argument("--lease-id", required=True)
    p_status.add_argument("--governed", nargs="*", default=None)
    p_status.add_argument("--active-task-id", default=None)

    args = parser.parse_args(argv)
    project_root = Path(args.root).resolve()

    if args.command == "mint":
        overrides = {tier: "DENIED (operator override at mint)" for tier in args.deny_tier}
        lease = mint_lease(
            project_root, args.actor, args.harness, args.task_id, args.task_title,
            governed=args.governed, ttl_seconds=args.ttl, capability_overrides=overrides,
        )
        print(json.dumps({"minted": True, "lease": lease}, indent=2))
        return 0

    if args.command == "verify":
        verdict = verify_lease(project_root, args.lease_id, governed=args.governed, active_task_id=args.active_task_id)
        print(json.dumps(verdict, indent=2))
        return 0 if verdict["status"] == VALID else 1

    if args.command == "delta":
        lease = load_lease(project_root, args.lease_id)
        if lease is None:
            print(json.dumps({"schema": "cosmos.context-delta/1", "error": "lease not found"}))
            return 1
        governed_docs = list(args.governed or lease["context_integrity"]["governed_documents"])
        current_tree = compile_workspace_tree(project_root, governed_docs)
        leased_tree = {
            "root": lease["context_integrity"]["merkle_root"],
            "documents": lease["context_integrity"]["document_digests"],
        }
        print(json.dumps(context_delta(current_tree, leased_tree), indent=2))
        return 0

    if args.command == "status":
        verdict = verify_lease(project_root, args.lease_id, governed=args.governed, active_task_id=args.active_task_id)
        print(human_status(verdict))
        return 0 if verdict["status"] == VALID else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
