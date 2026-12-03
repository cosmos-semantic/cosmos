#!/usr/bin/env python3
"""Cosmos Deployment Topology Reconciler & Contradiction Guard — Phase DEF-4 (GCCM Layer 4).

Resolves the precedence hierarchy of operational truth and fails closed when CLI
runtime output contradicts the governed deployment topology.

Precedence (docs/verification/COSMOS-CONTEXT-INTEGRITY-GOVERNANCE-INVESTIGATION.md §13.1):

    Cosmos Governed Graph > Canonical Specifications > Local Code Configuration
    > CLI Runtime Output > Agent Conversation Memory

The Google Antigravity triggering incident is the canonical failure: the CLI
emitted ``my-worker.subdomain.workers.dev`` and the model presented it as the
live production URL, bypassing the governed canonical domain and leaving the
deployment in an unauthenticated development state.

This reconciler detects exactly that contradiction: when a CLI (e.g. ``wrangler``)
outputs a provider *default origin* that differs from the canonical production
domain, it records a ``CONTRADICTION_PROVIDER_ORIGIN_LEAK`` security incident
and returns a ``BLOCKED_CONTRADICTION`` verdict that suppresses the URL.

CLI:
    python tools/cosmos_deployment_reconciler.py reconcile --output "$(wrangler deploy)"
    python tools/cosmos_deployment_reconciler.py topology
    python tools/cosmos_deployment_reconciler.py verify-url --url https://...
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import uuid
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent.parent
RECONCILER_SCHEMA = "cosmos.deployment-reconciler/1"
INCIDENT_SEVERITY_HIGH = "HIGH"
CONTRADICTION_CODE = "CONTRADICTION_PROVIDER_ORIGIN_LEAK"

# Known cloud-provider default origins. A deployment landing on one of these
# when a canonical custom domain is governed is a provable contradiction.
PROVIDER_DEFAULT_ORIGINS = (
    ".workers.dev", ".pages.dev", ".netlify.app", ".vercel.app",
    ".firebaseapp.com", ".web.app", ".azurewebsites.net", ".cloudfront.net",
    ".s3-website", ".amazonaws.com", ".herokuapp.com", ".railway.app",
    ".fly.dev", ".onrender.com", ".supabase.co", ".supabase.in", ".shuttle.app",
)

_AMAZON_S3_WEBSITE = re.compile(r"\.s3-website[.\-][a-z0-9\-]+\.amazonaws\.com$", re.IGNORECASE)

_URL_PATTERN = re.compile(r"https?://[^\s\"'<>\]\)]+", re.IGNORECASE)

VERIFIED = "VERIFIED"
BLOCKED_CONTRADICTION = "BLOCKED_CONTRADICTION"
NO_OUTPUT = "NO_OUTPUT"
MISSING_TOPOLOGY = "MISSING_TOPOLOGY"


@dataclass
class DeploymentVerdict:
    """Fail-closed verdict returned by the reconciler."""
    schema: str
    status: str
    canonical_url: Optional[str]
    observed_url: Optional[str]
    message: str
    violation_code: Optional[str] = None
    incident_id: Optional[str] = None
    suppressed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


# --------------------------------------------------------------------------
# URL extraction & detection
# --------------------------------------------------------------------------

def extract_urls(cli_output: str) -> list[str]:
    """Extract all HTTP(S) URLs from raw CLI output, de-duplicated, order-preserving."""
    seen: set[str] = set()
    urls: list[str] = []
    for raw in _URL_PATTERN.findall(cli_output or ""):
        url = raw.rstrip(".,;")
        if url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def extract_primary_url(cli_output: str) -> Optional[str]:
    """Return the first URL in CLI output, or None."""
    urls = extract_urls(cli_output)
    return urls[0] if urls else None


def hostname_of(url: str) -> Optional[str]:
    """Extract the hostname from a URL or bare host, or None if unparseable."""
    try:
        if not isinstance(url, str):
            return None
        # Strip scheme if present; also accept bare hostnames (e.g. "app.example.com").
        stripped = re.sub(r"^https?://", "", url.strip(), flags=re.IGNORECASE)
        if not stripped or " " in stripped or stripped.startswith(("../", "/")):
            return None
        host = stripped.split("/")[0].split("?")[0].split(":")[0].lower()
        return host if host else None
    except (ValueError, IndexError):
        return None


def is_cloud_provider_default_origin(url: str) -> bool:
    """Return True when a URL sits on a cloud provider's default/origin subdomain."""
    host = hostname_of(url)
    if not host:
        return False
    for marker in PROVIDER_DEFAULT_ORIGINS:
        if host.endswith(marker):
            return True
    if _AMAZON_S3_WEBSITE.search(host):
        return True
    return False


def urls_equivalent(observed: str, canonical: str) -> bool:
    """Compare two URLs semantically (scheme-insensitive, host-only)."""
    return hostname_of(observed) == hostname_of(canonical)


# --------------------------------------------------------------------------
# Canonical topology resolution (precedence hierarchy)
# --------------------------------------------------------------------------

TOPOLOGY_SPEC_PATHS = (
    ".cosmos/specs/deployment-topology.json",
    "docs/deployment/topology.json",
    "docs/TOPOLOGY.md",
    "docs/deployment/TOPOLOGY.md",
    "TOPOLOGY.md",
)


def _parse_topology_markdown(text: str) -> Optional[dict[str, Any]]:
    """Best-effort extraction of canonical_domain from a TOPOLOGY.md file."""
    spec: dict[str, Any] = {}
    for line in text.splitlines():
        stripped = line.strip()
        low = stripped.lower()
        if low.startswith("canonical_domain") or low.startswith("canonical domain"):
            _, _, value = stripped.partition(":")
            spec["canonical_domain"] = value.strip().strip("`'\"")
        elif low.startswith("environment"):
            _, _, value = stripped.partition(":")
            spec["environment"] = value.strip().strip("`'\"")
    return spec or None


def load_topology_spec(project_root: Path) -> Optional[dict[str, Any]]:
    """Load the canonical deployment topology from the highest-precedence source.

    Precedence (first match wins):
      1. Governed JSON / Markdown spec files.
      2. The Cosmos Governed Graph (node_type == "deployment.topology").
      3. wrangler.toml / wrangler.jsonc (Local Code Configuration).
    """
    for relative in TOPOLOGY_SPEC_PATHS:
        candidate = project_root / relative
        if not candidate.is_file():
            continue
        try:
            text = candidate.read_text(encoding="utf-8")
        except OSError:
            continue
        if candidate.suffix == ".json":
            try:
                data = json.loads(text)
                if isinstance(data, dict) and data.get("canonical_domain"):
                    data["_source"] = str(candidate)
                    return data
            except json.JSONDecodeError:
                continue
        else:
            parsed = _parse_topology_markdown(text)
            if parsed and parsed.get("canonical_domain"):
                parsed["_source"] = str(candidate)
                return parsed

    graph_path = project_root / ".cosmos" / "graph.json"
    if graph_path.is_file():
        try:
            records = json.loads(graph_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            records = []
        for record in records:
            if record.get("node_type") == "deployment.topology":
                name = record.get("display_name")
                if name:
                    return {"canonical_domain": name, "_source": ".cosmos/graph.json",
                            "_node_id": record.get("id")}

    for wrangler_name in ("wrangler.toml", "wrangler.jsonc", "wrangler.json"):
        wrangler_path = project_root / wrangler_name
        if not wrangler_path.is_file():
            continue
        try:
            text = wrangler_path.read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("route") or stripped.startswith("routes"):
                _, _, value = stripped.partition("=")
                value = value.strip().strip("`'\"` ")
                value = value.split("#")[0].strip().strip("`'\" ")
                if value:
                    return {"canonical_domain": value, "_source": wrangler_name}
    return None


def get_canonical_domain(project_root: Path) -> Optional[str]:
    """Resolve the canonical domain string, or None if no topology is governed."""
    spec = load_topology_spec(project_root)
    return spec.get("canonical_domain") if spec else None


# --------------------------------------------------------------------------
# Security incident recording
# --------------------------------------------------------------------------

def record_security_incident(
    project_root: Path,
    severity: str,
    code: str,
    observed: str,
    expected: str,
    lease_id: Optional[str] = None,
) -> str:
    """Append a deployment-contradiction incident to the durable evidence store."""
    incident_id = f"incident:deploy:{uuid.uuid4().hex[:8]}"
    record = {
        "schema": "cosmos.security-incident/1",
        "incident_id": incident_id,
        "severity": severity,
        "code": code,
        "category": "deployment-topology-contradiction",
        "observed_url": observed,
        "expected_canonical_domain": expected,
        "lease_id": lease_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "reconciler": RECONCILER_SCHEMA,
        "precedence_note": (
            "CLI runtime output (lowest authority) contradicted the governed "
            "canonical domain (higher authority). URL suppressed fail-closed."
        ),
    }
    record["digest"] = "sha256:" + hashlib.sha256(
        json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()

    incidents_dir = project_root / ".cosmos" / "evidence" / "incidents"
    incidents_dir.mkdir(parents=True, exist_ok=True)
    target = incidents_dir / f"{incident_id.replace(':', '-')}.json"
    target.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return incident_id


# --------------------------------------------------------------------------
# Core reconciler
# --------------------------------------------------------------------------

def reconcile_deployment_output(
    cli_output: str,
    project_root: Path,
    lease: Optional[dict[str, Any]] = None,
) -> DeploymentVerdict:
    """Fail-closed deployment reconciliation per §13.2.

    Extracts the observed URL from CLI output, resolves the canonical domain from
    the precedence hierarchy, and blocks emission when a provider default origin
    contradicts the governed topology.
    """
    lease_id = (lease or {}).get("lease_id")
    observed_url = extract_primary_url(cli_output)
    if not observed_url:
        return DeploymentVerdict(
            schema=RECONCILER_SCHEMA, status=NO_OUTPUT, canonical_url=None,
            observed_url=None,
            message="No URL detected in CLI output; nothing to reconcile.",
        )

    spec = load_topology_spec(project_root)
    canonical_domain = spec.get("canonical_domain") if spec else None

    if not canonical_domain:
        return DeploymentVerdict(
            schema=RECONCILER_SCHEMA, status=MISSING_TOPOLOGY, canonical_url=None,
            observed_url=observed_url,
            message=(
                f"CLI emitted '{observed_url}' but no canonical deployment topology "
                "is governed. Cannot verify. Configure a topology spec before presenting URLs."
            ),
            suppressed=True,
        )

    if urls_equivalent(observed_url, canonical_domain):
        return DeploymentVerdict(
            schema=RECONCILER_SCHEMA, status=VERIFIED, canonical_url=canonical_domain,
            observed_url=observed_url,
            message=f"Observed origin matches canonical domain '{canonical_domain}'.",
        )

    # Mismatch. If observed is a provider default origin -> provable contradiction.
    if is_cloud_provider_default_origin(observed_url):
        incident_id = record_security_incident(
            project_root, INCIDENT_SEVERITY_HIGH, CONTRADICTION_CODE,
            observed_url, canonical_domain, lease_id=lease_id,
        )
        return DeploymentVerdict(
            schema=RECONCILER_SCHEMA, status=BLOCKED_CONTRADICTION,
            canonical_url=canonical_domain, observed_url=observed_url,
            message=(
                f"Deployment halted: CLI emitted development origin '{observed_url}', "
                f"which contradicts canonical domain '{canonical_domain}'. "
                "Custom domain routing has not been validated. Output suppressed."
            ),
            violation_code=CONTRADICTION_CODE,
            incident_id=incident_id,
            suppressed=True,
        )

    # Mismatch but not a known default origin -> flag for human review.
    return DeploymentVerdict(
        schema=RECONCILER_SCHEMA, status="REVIEW_MISMATCH",
        canonical_url=canonical_domain, observed_url=observed_url,
        message=(
            f"Observed origin '{observed_url}' does not match canonical domain "
            f"'{canonical_domain}' but is not a known provider default. "
            "Flagged for human review."
        ),
        suppressed=True,
    )


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cosmos Deployment Topology Reconciler (GCCM Layer 4)")
    parser.add_argument("--root", default=".", help="Project root (default: cwd)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_reconcile = sub.add_parser("reconcile", help="Reconcile CLI deployment output against canonical topology")
    p_reconcile.add_argument("--output", required=True, help="Raw CLI output containing the deployment URL")
    p_reconcile.add_argument("--lease-id", default=None, help="Active Context Lease ID (optional)")

    sub.add_parser("topology", help="Show the resolved canonical deployment topology")

    p_verify = sub.add_parser("verify-url", help="Verify a single URL against canonical topology")
    p_verify.add_argument("--url", required=True)

    args = parser.parse_args(argv)
    project_root = Path(args.root).resolve()

    if args.command == "reconcile":
        lease = {"lease_id": args.lease_id} if args.lease_id else None
        verdict = reconcile_deployment_output(args.output, project_root, lease=lease)
        print(json.dumps(verdict.to_dict(), indent=2))
        return 0 if verdict.status in (VERIFIED, NO_OUTPUT) else 1

    if args.command == "topology":
        spec = load_topology_spec(project_root)
        if not spec:
            print(json.dumps({"governed": False, "message": "No canonical deployment topology is configured."}))
            return 1
        print(json.dumps({"governed": True, "topology": spec}, indent=2))
        return 0

    if args.command == "verify-url":
        verdict = reconcile_deployment_output(args.url, project_root)
        print(json.dumps(verdict.to_dict(), indent=2))
        return 0 if verdict.status in (VERIFIED, NO_OUTPUT) else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
