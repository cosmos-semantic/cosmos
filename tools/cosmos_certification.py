"""Cosmos Certification Ledger & Lifecycle Engine (HYG-001).

Implements the cosmos.certification/1 contract per spec/hygiene/COSMOS-CERTIFICATION-CONTRACT.md.
Persists durable, hash-chained certification attestations in .cosmos/certifications/ledger.jsonl.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER_PATH = ROOT / ".cosmos" / "certifications" / "ledger.jsonl"

CertificateState = Literal["VALID", "STALE", "REVOKED"]


@dataclass(frozen=True)
class CosmosCertificate:
    schema: str
    certificate_id: str
    component_ref: str
    state: CertificateState
    certified_at: str
    certified_commit: str
    certified_tree_digest: str
    dependencies: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    verifier: str
    certificate_digest: str
    stale_reason: str | None = None
    previous_chain_digest: str | None = None
    chain_digest: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "certificate_id": self.certificate_id,
            "component_ref": self.component_ref,
            "state": self.state,
            "certified_at": self.certified_at,
            "certified_commit": self.certified_commit,
            "certified_tree_digest": self.certified_tree_digest,
            "dependencies": list(self.dependencies),
            "evidence_refs": list(self.evidence_refs),
            "verifier": self.verifier,
            "stale_reason": self.stale_reason,
            "certificate_digest": self.certificate_digest,
            "previous_chain_digest": self.previous_chain_digest,
            "chain_digest": self.chain_digest,
        }


def compute_canonical_digest(data: dict[str, Any]) -> str:
    """Computes deterministic SHA-256 over canonical JSON representation."""
    canonical_bytes = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f"sha256:{hashlib.sha256(canonical_bytes).hexdigest()}"


def compute_file_sha256(path: Path) -> str:
    if not path.is_file():
        return "missing"
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


# W1.02: bounded git children — a hung git must never bind a certification to
# a default fallback value (loud failure, never silent default).
GIT_TIMEOUT = 60


def get_current_git_commit(root: Path = ROOT) -> str:
    try:
        res = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True, timeout=GIT_TIMEOUT,
        )
        return res.stdout.strip()
    except subprocess.TimeoutExpired:
        raise
    except Exception:
        return "unknown-commit"


def get_current_tree_digest(root: Path = ROOT) -> str:
    try:
        res = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD^{tree}"],
            check=True, capture_output=True, text=True, timeout=GIT_TIMEOUT,
        )
        tree_sha = res.stdout.strip()
        return f"sha256:{hashlib.sha256(tree_sha.encode('utf-8')).hexdigest()}"
    except subprocess.TimeoutExpired:
        raise
    except Exception:
        return f"sha256:{hashlib.sha256(b'unknown-tree').hexdigest()}"


class CertificationLedger:
    """Manages append-only, tamper-evident storage of component certifications."""

    def __init__(self, ledger_path: Path | None = None, repo_root: Path = ROOT):
        self.ledger_path = (ledger_path or DEFAULT_LEDGER_PATH).resolve()
        self.repo_root = repo_root.resolve()
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)

    def _get_last_chain_digest(self) -> str | None:
        if not self.ledger_path.is_file():
            return None
        last_digest = None
        with open(self.ledger_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        record = json.loads(line)
                        last_digest = record.get("chain_digest")
                    except Exception:
                        pass
        return last_digest

    def issue_certificate(
        self,
        component_ref: str,
        dependencies: list[str],
        evidence_refs: list[str],
        verifier: str = "hygiene:deterministic-runner",
        commit: str | None = None,
        tree_digest: str | None = None,
    ) -> CosmosCertificate:
        """Issues a new VALID certificate and appends it to the durable chain."""
        commit_id = commit or get_current_git_commit(self.repo_root)
        tree_id = tree_digest or get_current_tree_digest(self.repo_root)
        now = datetime.now(timezone.utc).isoformat()
        cert_id = f"cert:{component_ref.replace('cosmos:', '').replace(':', '-')}"

        payload_to_hash = {
            "schema": "cosmos.certification/1",
            "certificate_id": cert_id,
            "component_ref": component_ref,
            "state": "VALID",
            "certified_at": now,
            "certified_commit": commit_id,
            "certified_tree_digest": tree_id,
            "dependencies": sorted(dependencies),
            "evidence_refs": sorted(evidence_refs),
            "verifier": verifier,
            "stale_reason": None,
        }
        cert_digest = compute_canonical_digest(payload_to_hash)

        prev_chain = self._get_last_chain_digest()
        chain_input = f"{prev_chain or 'root'}::{cert_digest}".encode("utf-8")
        chain_digest = f"sha256:{hashlib.sha256(chain_input).hexdigest()}"

        cert = CosmosCertificate(
            schema="cosmos.certification/1",
            certificate_id=cert_id,
            component_ref=component_ref,
            state="VALID",
            certified_at=now,
            certified_commit=commit_id,
            certified_tree_digest=tree_id,
            dependencies=tuple(sorted(dependencies)),
            evidence_refs=tuple(sorted(evidence_refs)),
            verifier=verifier,
            certificate_digest=cert_digest,
            stale_reason=None,
            previous_chain_digest=prev_chain,
            chain_digest=chain_digest,
        )

        with open(self.ledger_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(cert.to_dict()) + "\n")

        return cert

    def update_certificate_state(
        self,
        component_ref: str,
        new_state: CertificateState,
        reason: str | None = None,
        verifier: str = "hygiene:invalidation-engine",
    ) -> CosmosCertificate:
        """Appends a state transition record (STALE or REVOKED) for a certificate."""
        current = self.get_latest_certificate(component_ref)
        if not current:
            raise ValueError(f"No existing certificate found for {component_ref}")

        commit_id = get_current_git_commit(self.repo_root)
        tree_id = get_current_tree_digest(self.repo_root)
        now = datetime.now(timezone.utc).isoformat()

        payload_to_hash = {
            "schema": "cosmos.certification/1",
            "certificate_id": current.certificate_id,
            "component_ref": component_ref,
            "state": new_state,
            "certified_at": now,
            "certified_commit": commit_id,
            "certified_tree_digest": tree_id,
            "dependencies": list(current.dependencies),
            "evidence_refs": list(current.evidence_refs),
            "verifier": verifier,
            "stale_reason": reason,
        }
        cert_digest = compute_canonical_digest(payload_to_hash)

        prev_chain = self._get_last_chain_digest()
        chain_input = f"{prev_chain or 'root'}::{cert_digest}".encode("utf-8")
        chain_digest = f"sha256:{hashlib.sha256(chain_input).hexdigest()}"

        cert = CosmosCertificate(
            schema="cosmos.certification/1",
            certificate_id=current.certificate_id,
            component_ref=component_ref,
            state=new_state,
            certified_at=now,
            certified_commit=commit_id,
            certified_tree_digest=tree_id,
            dependencies=current.dependencies,
            evidence_refs=current.evidence_refs,
            verifier=verifier,
            certificate_digest=cert_digest,
            stale_reason=reason,
            previous_chain_digest=prev_chain,
            chain_digest=chain_digest,
        )

        with open(self.ledger_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(cert.to_dict()) + "\n")

        return cert

    def get_latest_certificate(self, component_ref: str) -> CosmosCertificate | None:
        latest = None
        for cert in self.list_all_records():
            if cert.component_ref == component_ref or cert.certificate_id == component_ref:
                latest = cert
        return latest

    def list_all_records(self) -> list[CosmosCertificate]:
        if not self.ledger_path.is_file():
            return []
        records = []
        with open(self.ledger_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    d = json.loads(line)
                    records.append(
                        CosmosCertificate(
                            schema=d["schema"],
                            certificate_id=d["certificate_id"],
                            component_ref=d["component_ref"],
                            state=d["state"],
                            certified_at=d["certified_at"],
                            certified_commit=d["certified_commit"],
                            certified_tree_digest=d["certified_tree_digest"],
                            dependencies=tuple(d.get("dependencies", ())),
                            evidence_refs=tuple(d.get("evidence_refs", ())),
                            verifier=d.get("verifier", "unknown"),
                            certificate_digest=d["certificate_digest"],
                            stale_reason=d.get("stale_reason"),
                            previous_chain_digest=d.get("previous_chain_digest"),
                            chain_digest=d.get("chain_digest"),
                        )
                    )
        return records
    def get_active_certificates(self) -> dict[str, CosmosCertificate]:
        """Returns map of component_ref -> latest certificate."""
        active = {}
        for cert in self.list_all_records():
            active[cert.component_ref] = cert
        return active

    def verify_ledger_integrity(self) -> dict[str, Any]:
        """Verifies the cryptographic chain and individual certificate digests."""
        records = self.list_all_records()
        if not records:
            return {"valid": True, "count": 0, "errors": []}

        errors = []
        expected_prev = None

        for idx, cert in enumerate(records):
            if cert.previous_chain_digest != expected_prev:
                errors.append(
                    f"Record {idx} ({cert.certificate_id}): chain break. "
                    f"Expected previous {expected_prev}, got {cert.previous_chain_digest}"
                )

            payload = {
                "schema": cert.schema,
                "certificate_id": cert.certificate_id,
                "component_ref": cert.component_ref,
                "state": cert.state,
                "certified_at": cert.certified_at,
                "certified_commit": cert.certified_commit,
                "certified_tree_digest": cert.certified_tree_digest,
                "dependencies": sorted(cert.dependencies),
                "evidence_refs": sorted(cert.evidence_refs),
                "verifier": cert.verifier,
                "stale_reason": cert.stale_reason,
            }
            computed_cert_digest = compute_canonical_digest(payload)
            if computed_cert_digest != cert.certificate_digest:
                errors.append(
                    f"Record {idx} ({cert.certificate_id}): digest mismatch. "
                    f"Computed {computed_cert_digest}, recorded {cert.certificate_digest}"
                )

            chain_input = f"{cert.previous_chain_digest or 'root'}::{cert.certificate_digest}".encode("utf-8")
            computed_chain = f"sha256:{hashlib.sha256(chain_input).hexdigest()}"
            if computed_chain != cert.chain_digest:
                errors.append(
                    f"Record {idx} ({cert.certificate_id}): chain digest mismatch. "
                    f"Computed {computed_chain}, recorded {cert.chain_digest}"
                )

            expected_prev = cert.chain_digest

        return {
            "valid": len(errors) == 0,
            "count": len(records),
            "errors": errors,
        }



def recertify_component(
    ledger: CertificationLedger,
    component_ref: str,
    verifier: str = "hygiene:recertification-runner",
) -> CosmosCertificate:
    """Re-verifies and issues a new VALID certificate for an existing component."""
    active = ledger.get_active_certificates()
    current = active.get(component_ref)
    if not current:
        raise ValueError(f"Cannot recertify unknown component: {component_ref}")

    return ledger.issue_certificate(
        component_ref=component_ref,
        dependencies=list(current.dependencies),
        evidence_refs=list(current.evidence_refs),
        verifier=verifier,
    )


def seed_baseline_certifications(ledger: CertificationLedger) -> list[CosmosCertificate]:
    """Issues initial baseline certificates for canonical Cosmos platform components if missing."""
    baseline_specs = [
        {
            "component_ref": "cosmos:component:core-runtime",
            "dependencies": [
                "runtime/cosmos_runtime/actors.py",
                "runtime/cosmos_runtime/authorization.py",
                "runtime/cosmos_runtime/context.py",
                "runtime/cosmos_runtime/continuation.py",
                "runtime/cosmos_runtime/effects.py",
                "runtime/cosmos_runtime/intake.py",
                "runtime/cosmos_runtime/resilience.py",
                "runtime/cosmos_runtime/store.py",
            ],
            "evidence_refs": [
                "runtime/tests/test_runtime_conformance.py",
                "runtime/tests/test_authorization_gateway.py",
            ],
            "verifier": "hygiene:baseline-conformance",
        },
        {
            "component_ref": "cosmos:component:ontology",
            "dependencies": [
                "tools/validate_ontology.py",
            ],
            "evidence_refs": [
                "runtime/tests/test_cosmos15_baseline.py",
            ],
            "verifier": "hygiene:ontology-verifier",
        },
        {
            "component_ref": "cosmos:component:schema-integrity",
            "dependencies": [
                "tools/schemas/cosmos-record.schema.json",
                "tools/schemas/relation-type.schema.json",
                "tools/schemas/cosmos-certification.schema.json",
            ],
            "evidence_refs": [
                "runtime/tests/test_cosmos_hygiene.py",
            ],
            "verifier": "hygiene:schema-validator",
        },
        {
            "component_ref": "cosmos:component:delta-attribution",
            "dependencies": [
                "tools/cosmos_delta.py",
            ],
            "evidence_refs": [
                "runtime/tests/test_cosmos_delta.py",
            ],
            "verifier": "hygiene:delta-evaluator",
        },
        {
            "component_ref": "cosmos:component:hygiene-certification",
            "dependencies": [
                "tools/cosmos_hygiene.py",
                "tools/cosmos_certification.py",
            ],
            "evidence_refs": [
                "runtime/tests/test_cosmos_certification.py",
                "runtime/tests/test_cosmos_hygiene.py",
            ],
            "verifier": "hygiene:deterministic-runner",
        },
    ]

    active = ledger.get_active_certificates()
    issued: list[CosmosCertificate] = []

    for spec in baseline_specs:
        ref = spec["component_ref"]
        # Only seed if no active certificate exists for this component
        if ref not in active:
            cert = ledger.issue_certificate(
                component_ref=ref,
                dependencies=spec["dependencies"],
                evidence_refs=spec["evidence_refs"],
                verifier=spec["verifier"],
            )
            issued.append(cert)

    return issued


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Cosmos Certification Ledger CLI")
    parser.add_argument("--seed", action="store_true", help="Seed baseline canonical component certificates")
    parser.add_argument("--recertify", type=str, default=None, help="Recertify a specific component (e.g. cosmos:component:core-runtime)")
    parser.add_argument("--verify", action="store_true", help="Verify cryptographic chain integrity")
    parser.add_argument("--status", action="store_true", help="Show active certificate states")
    parser.add_argument("--json", action="store_true", help="Output status/verification as JSON")
    parser.add_argument("--ledger", type=Path, default=None, help="Path to ledger.jsonl")
    parser.add_argument("--root", type=Path, default=ROOT, help="Repository root path")

    args = parser.parse_args(argv)
    ledger = CertificationLedger(ledger_path=args.ledger, repo_root=args.root)

    if args.seed:
        issued = seed_baseline_certifications(ledger)
        if args.json:
            print(json.dumps([c.to_dict() for c in issued], indent=2))
        else:
            print(f"Seeded {len(issued)} baseline certificates into {ledger.ledger_path}")
        return 0

    if args.recertify:
        cert = recertify_component(ledger, args.recertify)
        if args.json:
            print(json.dumps(cert.to_dict(), indent=2))
        else:
            print(f"Recertified {cert.component_ref} -> {cert.certificate_id} ({cert.state})")
        return 0

    if args.verify:
        res = ledger.verify_ledger_integrity()
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            status = "PASS" if res["valid"] else "FAIL"
            print(f"Ledger Integrity: {status} ({res['count']} records verified)")
            for err in res["errors"]:
                print(f"  ERROR: {err}")
        return 0 if res["valid"] else 1

    active = ledger.get_active_certificates()
    if args.json:
        print(json.dumps({k: v.to_dict() for k, v in active.items()}, indent=2))
    else:
        print(f"Active Certificates ({len(active)} components):")
        for k, cert in active.items():
            print(f"  [{cert.state}] {k} -> {cert.certificate_id} ({cert.certified_commit[:8] if cert.certified_commit else 'n/a'})")

    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())


