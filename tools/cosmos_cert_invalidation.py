"""LC1.14 — certification invalidation: stale detection, invalidation, reopen.

Part of the Live Certification Kernel remediation (DEC-2026-0927-01,
work-unit LC1.14). This module answers one question, fail-closed and
read-only: *does the bound state a certification was issued against still
match the state that can be observed now?*

Division of labour with the neighbouring kernel modules:

- ``tools/cosmos_live_attestation`` (LC1.12) proves *authenticity*: a
  signed attestation was produced by the Cosmos signing authority and its
  signature/digest/trust-anchor verify.
- ``tools/cosmos_obligations`` (LC1.13) gates *certification time*: a
  ``certify()`` call must present a valid, fresh, congruent attestation.
- **this module** proves *ongoing state congruence*: between (or without)
  certification calls it enumerates every dependency an attestation binds,
  re-observes each one against the caller's repository and host, reports
  precisely what drifted, and decides whether the attestation is stale and
  whether the obligation must be durably reopened.

It never writes to the repository tree or governance state (only read-only
git/file probes; never ``governance/obligations/ledger.jsonl``), never signs
anything, and never certifies — reopening the obligation durably is the
K3-owned ledger job; this module only produces the deterministic,
evidence-quoted decision. Its ONE side effect is commissioned (LC1.33 G3):
a scan that produced reopen decisions automatically dispatches the
decision-lineage impact projection, appending a best-effort firing record
to ``.cosmos/triggers/decision-lineage-invalidation-impact.jsonl``
(gitignored runtime state; never raises into the caller).
The optional ``apply`` path of :func:`scan_and_reopen` (CLI ``--apply``)
delegates that durable ``REOPENED`` write **only** through a public reopen
API on ``tools.cosmos_obligations`` — live since the K3 remediation merge
(``2df8fa7``; the completed handoff is documented in §5 as
``K3_REOPEN_HANDOFF``); this module never opens the ledger itself.

Fail-closed doctrine (LC1.14): a dependency that is declared but cannot be
read, resolved or observed counts as changed, with a reason naming it. The
only fields that can pass without an explicit observation are fields the
attestation itself does not declare — a binding that was never made cannot
drift.

Subject vs carrier (LC1.14 correction — the self-invalidating certification
loop): the attestation's bound ``commit``/``tree`` is the **subject** — the
final substantive capability/activation state being certified, and those
fields never move. A later commit whose changes are confined to admissible
non-material certification metadata is a **carrier** commit (the durable
receipts, the obligation ledger and the signed attestations themselves —
tracked files that MUST be committed for certification evidence to exist).
Commit state is stale only when: (1) the subject is not reachable from
observed HEAD (rewritten/unreachable history → ``commit-unreachable``);
(2) the subject is reachable but some path changed between subject and
HEAD falls outside ``CARRIER_ADMISSIBLE_PATHS`` → ``commit-changed``,
naming the offending material paths; or (3) subject == HEAD → clean. A
carrier-only advance does not invalidate — otherwise every certification
would invalidate itself the moment its own metadata carrier landed.
**Everything else, including ``docs/**``, is material by policy:**
documentation-only commits are deliberately NOT admissible (extend the
admissible set only by a governance decision — Class C, never silently).
All re-hash checks (activation paths, dependencies, live evidence, host,
probe, freshness) still run on every evaluation as belt-and-braces, so a
carrier commit that sneaks a bound-file change is caught twice.

Public API (stable contract for the LC1.13 integration):

    certification_dependency_identity(root, obligation_id, attestation=None, receipt=None)
        -> dict
        Enumerate the bound dependency identity (commit SHA, tree SHA,
        activation/configuration fingerprint + bound paths, host/harness
        identity+version, dependency fingerprints, probe identity/version,
        live-evidence binding, freshness/TTL inputs, optional receipt
        target). Reads
        ``governance/obligations/attestations/<obligation_id>.json`` when
        ``attestation`` is not supplied. Raises ``InvalidationError`` when
        the evidence is missing, unreadable or structurally malformed —
        the exception carries ``code`` and ``dependency`` for fail-closed
        reporting.

    is_stale(root, obligation_id, attestation=None, receipt=None, *, observed=None, now=None)
        -> (stale: bool, reasons: list[str])
        Compare declared identity against current observed state. Never
        raises; any unreadable/unresolvable dependency yields
        ``stale=True`` with a reason naming it.

    reopen_decision(root, obligation_id, attestation=None, receipt=None, *, observed=None, now=None)
        -> {"reopen": bool, "reason": str}
        Deterministic, evidence-quoted reopening decision built from the
        invalidation report. ``reopen=True`` only ever carries a reason of
        the form ``dependency '<name>': <evidence>`` — reopening without a
        named changed/failed dependency is impossible by construction.

    validate_bound_state(root, obligation_id, attestation=None, receipt=None, *, observed=None, now=None)
        -> list[dict]  # keys: code, dependency, expected, observed, reason
        The fail-closed validator: every reason is machine-readable and
        names the failed dependency; an empty list means (and only means)
        that the bound state is congruent with the observations supplied.
        Never raises past the caller.

    observe_host() -> dict[str, str]
        The current host/harness identity observation (same contract the
        attestation kernel uses when signing).

    scan_and_reopen(root, *, observed=None, now=None, apply=False,
                    budget_seconds=None, max_attestations=None) -> dict
        **The production entry point (LC1.14, O2/F4).** Read-only scan of
        ``governance/obligations/attestations/*.json`` plus each cited
        receipt; computes ``reopen_decision`` for every binding; returns
        ``{scanned, clean, reopen: [{obligation_id, reasons}], errors,
        ledger, apply}``. Never raises.

    bounded_scan_job(root, *, observed=None, now=None, apply=False,
                     budget_seconds=30.0, max_attestations=64) -> dict
        Bounded background wrapper (fail-closed, non-fatal, never blocks a
        session). Its docstring carries the **trigger wiring contract** for
        the integration lane (C2 post-commit/health-refresh trigger +
        K3 pre-``certify()`` gate).

    main(argv) -> int
        CLI: ``python tools/cosmos_cert_invalidation.py scan --root .
        [--observed FILE] [--apply] [--json]`` — read-only report by
        default (live observations via ``--observed``; without them,
        declared probe/host bindings fail closed); exit ``0`` clean,
        ``1`` reopen decisions pending, ``2`` errors (fail-closed).

``observed`` (optional dict) injects live observations the caller has but
this module cannot derive on its own:

    {
      "head": "<40-hex>",                 # observed repository HEAD
      "host": {"identity", "platform", "harness", "harness_version"},
      "probe": {"identity", "version"},   # from the current live probe run
      "dependencies": {"<name>": "<sha256:...>"},  # pathless dependency probes
    }

Omitting an observation for a declared dependency is fail-closed (stale),
never silently skipped.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import importlib
import inspect
import json
import os
import platform
import re
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

IDENTITY_SCHEMA = "cosmos.cert-dependency-identity/1"
ATTESTATIONS_RELATIVE = Path("governance") / "obligations" / "attestations"
CLOCK_SKEW_SECONDS = 300
_GIT_TIMEOUT_SECONDS = 60

_HEX40 = re.compile(r"^[0-9a-fA-F]{40}$")
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")

# Dependency kinds this module can invalidate, in evaluation order.
DEPENDENCY_KINDS = (
    "attestation",
    "repository",
    "observation",
    "obligation",
    "receipt",
    "freshness",
    "commit",
    "tree",
    "activation",
    "host",
    "dependency",
    "probe",
    "evidence",
)

# Subject vs carrier (LC1.14 correction): paths whose change by a LATER
# commit does not invalidate a certification, because they are
# non-material certification metadata — the evidence artifacts that must
# be tracked and committed for a certification to exist at all. Prefix
# match for directory families (trailing "/"), exact match for files.
# Fail-closed and governance-extensible: ANY other path — including
# ``docs/**`` — is material by policy and invalidates (extend this set
# only through an approved governance decision, never silently).
CARRIER_ADMISSIBLE_PATHS = (
    "governance/obligations/receipts/",   # durable receipt copies
    "governance/obligations/ledger.jsonl",  # certification events
    "governance/obligations/attestations/",  # signed attestations
)

__all__ = [
    "IDENTITY_SCHEMA",
    "ATTESTATIONS_RELATIVE",
    "DEPENDENCY_KINDS",
    "CARRIER_ADMISSIBLE_PATHS",
    "SCAN_SCHEMA",
    "DURABLE_RECEIPTS_RELATIVE",
    "K3_REOPEN_HANDOFF",
    "InvalidationError",
    "certification_dependency_identity",
    "is_stale",
    "reopen_decision",
    "validate_bound_state",
    "observe_host",
    "scan_and_reopen",
    "bounded_scan_job",
    "main",
]


class InvalidationError(Exception):
    """Structural failure while enumerating dependency identity (fail-closed).

    Carries the machine-readable ``code`` and the ``dependency`` name so a
    caller can turn it into a precise invalidation reason without parsing
    the message.
    """

    def __init__(self, reason: str, *, code: str = "attestation-malformed", dependency: str = "attestation"):
        super().__init__(reason)
        self.reason = reason
        self.code = code
        self.dependency = dependency


# ---------------------------------------------------------------------------
# Small shared primitives (stdlib only; no kernel imports)
# ---------------------------------------------------------------------------


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _parse_iso(value: Any) -> float | None:
    """Epoch seconds for a timezone-qualified ISO-8601 string, else None."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.timestamp()


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _unsafe_rel_path(value: Any) -> bool:
    """True when *value* is not a repository-relative POSIX path inside the root."""
    if not isinstance(value, str) or not value.strip():
        return True
    posix = value.strip().replace("\\", "/")
    if posix.startswith("/") or _WINDOWS_DRIVE.match(posix):
        return True
    return any(segment == ".." for segment in posix.split("/"))


def _safe_join(root: Path, rel: str) -> Path | None:
    """Resolve *rel* under *root*, refusing traversal and symlink escapes."""
    if _unsafe_rel_path(rel):
        return None
    try:
        root_resolved = root.resolve()
        candidate = (root_resolved / rel.strip().replace("\\", "/")).resolve()
    except OSError:
        return None
    if not candidate.is_relative_to(root_resolved):
        return None
    return candidate


def _file_digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            hasher.update(chunk)
    return "sha256:" + hasher.hexdigest()


def _git(root: Path, *args: str) -> tuple[int, str, str]:
    """Run a read-only git command without raising: (returncode, stdout, stderr)."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as exc:  # git missing / timeout
        return 127, "", f"{type(exc).__name__}: {exc}"
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def observe_host() -> dict[str, str]:
    """Current host/harness identity observation.

    Mirrors the host contract the attestation kernel writes at signing time
    (non-reversible identity over node|user, ``sys.platform``, and the
    harness environment), so declared-vs-observed comparison is
    like-for-like on an unchanged host.
    """
    try:
        node = platform.node() or ""
    except Exception:  # noqa: BLE001 - fail closed at the comparison layer
        node = ""
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = ""
    identity = "host-" + hashlib.sha256(f"{node}|{user}".encode("utf-8")).hexdigest()[:16]
    return {
        "identity": identity,
        "platform": f"{sys.platform}",
        "harness": os.environ.get("COSMOS_HARNESS", "unknown"),
        "harness_version": os.environ.get("COSMOS_HARNESS_VERSION", "unknown"),
    }


def _reason(code: str, dependency: str, expected: Any, observed: Any, detail: str) -> dict[str, str]:
    """One machine-readable invalidation reason.

    ``reason`` always leads with ``dependency '<name>':`` so a reopening
    decision can never open without naming the failed dependency.
    """
    return {
        "code": code,
        "dependency": dependency,
        "expected": "" if expected is None else str(expected),
        "observed": "" if observed is None else str(observed),
        "reason": f"dependency '{dependency}': {detail}",
    }


# ---------------------------------------------------------------------------
# 1. Certification dependency identity (enumeration)
# ---------------------------------------------------------------------------


def _attestation_path(root: Path, obligation_id: str) -> Path:
    if not _nonempty_str(obligation_id):
        raise InvalidationError(
            "obligation id must be a non-empty string", code="attestation-missing", dependency="attestation"
        )
    oid = obligation_id.strip()
    if _unsafe_rel_path(oid) or oid.endswith(".json"):
        raise InvalidationError(
            f"obligation id {oid!r} is not a safe attestation filename stem",
            code="attestation-missing", dependency="attestation",
        )
    return root / ATTESTATIONS_RELATIVE / f"{oid}.json"


def _load_attestation(root: Path, obligation_id: str) -> dict[str, Any]:
    """Read the one governed attestation location, fail-closed (read-only)."""
    path = _attestation_path(root, obligation_id)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        rel = path.as_posix()
        raise InvalidationError(
            f"live attestation missing (expected {rel})", code="attestation-missing", dependency="attestation"
        ) from None
    except (OSError, json.JSONDecodeError) as exc:
        raise InvalidationError(
            f"live attestation unreadable ({type(exc).__name__}: {exc})",
            code="attestation-unreadable", dependency="attestation",
        ) from None
    if not isinstance(raw, dict):
        raise InvalidationError(
            "live attestation is not a JSON object", code="attestation-unreadable", dependency="attestation"
        )
    return raw


def _malformed(dependency: str, detail: str) -> InvalidationError:
    return InvalidationError(detail, code="attestation-malformed", dependency=dependency)


def _require_str(container: dict, key: str, dependency: str, what: str) -> str:
    value = container.get(key)
    if not _nonempty_str(value):
        raise _malformed(dependency, f"attestation has no {what}")
    return value.strip()


def _require_digest(container: dict, key: str, dependency: str, what: str) -> str:
    value = container.get(key)
    if not isinstance(value, str) or not _DIGEST.match(value):
        raise _malformed(dependency, f"{what} is missing or not a sha256:<hex> digest")
    return value


def _require_hex40(value: Any, dependency: str, what: str) -> str:
    if not isinstance(value, str) or not _HEX40.match(value):
        raise _malformed(dependency, f"{what} is missing or not a 40-hex SHA")
    return value.strip().lower()


def certification_dependency_identity(
    root: Path | str,
    obligation_id: str,
    attestation: dict[str, Any] | None = None,
    receipt: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Enumerate every dependency a certification/attestation binds.

    Returns an identity mapping with schema ``cosmos.cert-dependency-identity/1``:

    - ``commit_sha`` / ``tree_sha`` — the bound artifact identity;
    - ``activation`` — configuration fingerprint plus each bound path and
      its content digest;
    - ``host`` — declared host/harness identity and version;
    - ``dependencies`` — declared dependency fingerprints (path-bound or
      observed-only);
    - ``probe`` — probe identity/version;
    - ``evidence`` — the live-probe evidence file and its digest;
    - ``freshness`` — ``produced_at``, ``ttl_seconds``, ``expires_at``;
    - ``receipt`` — the receipt target commit/tree, when receipt evidence
      was supplied.

    Raises ``InvalidationError`` (fail-closed) when the evidence is
    missing, unreadable or structurally malformed; the exception names the
    failed ``dependency`` and a machine-readable ``code``.
    """
    try:
        root_path = Path(root)
    except TypeError:
        raise InvalidationError(
            "repository root is not a usable path", code="root-unusable", dependency="repository"
        ) from None
    if attestation is None:
        attestation = _load_attestation(root_path, obligation_id)
    if not isinstance(attestation, dict):
        raise _malformed("attestation", "attestation payload is not a JSON object")

    requested = obligation_id.strip() if _nonempty_str(obligation_id) else ""
    att_obligation = _require_str(attestation, "obligation_id", "attestation", "obligation_id")

    commit_sha = attestation.get("commit_sha", attestation.get("commit"))
    tree_sha = attestation.get("tree_sha", attestation.get("tree"))
    commit = _require_hex40(commit_sha, "commit", "commit_sha")
    tree = _require_hex40(tree_sha, "tree", "tree_sha")

    capability = attestation.get("capability_id")
    if capability is not None and not _nonempty_str(capability):
        raise _malformed("attestation", "capability_id is present but not a non-empty string")
    capability_id = capability.strip() if _nonempty_str(capability) else None

    # Activation / configuration fingerprint + bound paths.
    activation = attestation.get("activation")
    if not isinstance(activation, dict):
        raise _malformed("activation", "activation must be an object with a fingerprint and bound_paths")
    fingerprint = _require_digest(activation, "fingerprint", "activation", "activation.fingerprint")
    bound_paths = activation.get("bound_paths")
    if not isinstance(bound_paths, list) or not bound_paths:
        raise _malformed("activation", "activation.bound_paths must be a non-empty list")
    bound_entries: list[dict[str, str]] = []
    for entry in bound_paths:
        if not isinstance(entry, dict):
            raise _malformed("activation", "activation.bound_paths entries must be objects")
        path = _require_str(entry, "path", "activation", "activation.bound_paths entry path")
        digest = _require_digest(entry, "sha256", "activation", f"activation.bound_paths entry {path!r} sha256")
        bound_entries.append({"path": path.replace("\\", "/"), "sha256": digest})

    # Host / harness identity + version.
    host = attestation.get("host")
    if not isinstance(host, dict):
        raise _malformed("host", "host must be an object with identity and platform")
    declared_host: dict[str, Any] = {}
    for key in ("identity", "platform", "harness", "harness_version"):
        if host.get(key) is not None:
            declared_host[key] = host[key]
    _require_str(host, "identity", "host", "host.identity")
    _require_str(host, "platform", "host", "host.platform")

    # Probe identity / version.
    probe = attestation.get("probe")
    if not isinstance(probe, dict):
        raise _malformed("probe", "probe must be an object with identity and version")
    _require_str(probe, "identity", "probe", "probe.identity")
    _require_str(probe, "version", "probe", "probe.version")
    declared_probe = dict(probe)

    # Dependency fingerprints.
    deps = attestation.get("dependencies")
    if not isinstance(deps, list):
        raise _malformed("dependency", "dependencies must be a list")
    declared_deps: list[dict[str, str]] = []
    for dep in deps:
        if not isinstance(dep, dict):
            raise _malformed("dependency", "dependencies entries must be objects")
        name = _require_str(dep, "name", "dependency", "dependencies entry name")
        digest = _require_digest(dep, "sha256", "dependency", f"dependency {name!r} sha256")
        entry: dict[str, str] = {"name": name, "sha256": digest}
        dep_path = dep.get("path")
        if dep_path is not None:
            if not _nonempty_str(dep_path):
                raise _malformed("dependency", f"dependency {name!r} path is present but not a non-empty string")
            entry["path"] = dep_path.strip().replace("\\", "/")
        declared_deps.append(entry)

    # Live-probe evidence binding.
    result = attestation.get("observed_live_result")
    if not isinstance(result, dict):
        raise _malformed("evidence", "observed_live_result must be an object with evidence and evidence_sha256")
    evidence_path = _require_str(result, "evidence", "evidence", "observed_live_result.evidence")
    evidence_digest = _require_digest(
        result, "evidence_sha256", "evidence", "observed_live_result.evidence_sha256"
    )

    # Freshness / TTL inputs.
    produced = _parse_iso(attestation.get("produced_at"))
    if produced is None:
        raise _malformed("freshness", "produced_at is missing or not a timezone-qualified ISO-8601 timestamp")
    ttl = attestation.get("ttl_seconds")
    if isinstance(ttl, bool) or not isinstance(ttl, int) or ttl <= 0:
        raise _malformed("freshness", "ttl_seconds is missing or not a positive integer")
    expires = produced + ttl

    # Optional receipt evidence (target commit/tree) cross-binding.
    receipt_binding: dict[str, str | None] | None = None
    if receipt is not None:
        if not isinstance(receipt, dict):
            raise InvalidationError(
                "receipt evidence is not a JSON object", code="receipt-malformed", dependency="receipt"
            )
        target = receipt.get("target")
        scope = target if isinstance(target, dict) else receipt

        def _receipt_value(key: str) -> Any:
            if isinstance(target, dict) and target.get(key) is not None:
                return target.get(key)
            return receipt.get(key)

        binding: dict[str, str | None] = {"commit": None, "tree": None}
        for key in ("commit", "tree"):
            value = _receipt_value(key)
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            if not isinstance(value, str) or not _HEX40.match(value.strip()):
                raise InvalidationError(
                    f"receipt {key} is not a 40-hex SHA", code="receipt-malformed", dependency="receipt"
                )
            binding[key] = value.strip().lower()
        receipt_binding = binding

    return {
        "schema": IDENTITY_SCHEMA,
        "obligation_id": requested,
        "attestation_obligation_id": att_obligation,
        "capability_id": capability_id,
        "commit_sha": commit,
        "tree_sha": tree,
        "activation": {"fingerprint": fingerprint, "bound_paths": bound_entries},
        "host": declared_host,
        "probe": declared_probe,
        "dependencies": declared_deps,
        "evidence": {"path": evidence_path.replace("\\", "/"), "sha256": evidence_digest},
        "freshness": {
            "produced_at": str(attestation.get("produced_at")).strip(),
            "ttl_seconds": ttl,
            "expires_at": _iso(expires),
        },
        "receipt": receipt_binding,
    }


# ---------------------------------------------------------------------------
# 2–3. Stale detection / invalidation (observed state comparison)
# ---------------------------------------------------------------------------


def _validate_observed(observed: Any) -> tuple[dict[str, Any], dict[str, str] | None]:
    """Normalize the observation override; returns (observed, unusable_reason)."""
    if observed is None:
        return {}, None
    if not isinstance(observed, dict):
        return {}, _reason(
            "observation-unusable", "observation", "dict of live observations", type(observed).__name__,
            "observation override is not an object (fail-closed)",
        )
    for key in ("host", "probe", "dependencies"):
        value = observed.get(key)
        if value is not None and not isinstance(value, dict):
            return {}, _reason(
                "observation-unusable", "observation", f"{{'{key}': object}}", type(value).__name__,
                f"observation override {key!r} is not an object (fail-closed)",
            )
    head = observed.get("head")
    if head is not None and (not isinstance(head, str) or not _HEX40.match(head.strip())):
        return {}, _reason(
            "observation-unusable", "observation", "40-hex observed HEAD", repr(head),
            "observation override 'head' is not a 40-hex SHA (fail-closed)",
        )
    now = observed.get("now")
    if now is not None and (isinstance(now, bool) or not isinstance(now, (int, float))):
        return {}, _reason(
            "observation-unusable", "observation", "epoch seconds", repr(now),
            "observation override 'now' is not a number (fail-closed)",
        )
    return observed, None


def _observed_head(root: Path, obs: dict[str, Any]) -> tuple[str | None, dict[str, str] | None]:
    head = obs.get("head")
    if isinstance(head, str) and _HEX40.match(head.strip()):
        return head.strip().lower(), None
    rc, out, err = _git(root, "rev-parse", "--verify", "HEAD^{commit}")
    if rc != 0 or not out or not _HEX40.match(out):
        detail = err or out or "no output"
        return None, _reason(
            "head-unresolvable", "commit", "a resolvable repository HEAD", detail[:200],
            f"repository HEAD could not be resolved ({detail[:200]}); fail-closed",
        )
    return out.lower(), None


def _is_carrier_path(rel: str) -> bool:
    """True only for a path inside the admissible certification-carrier set.

    Fail-closed by construction: a path is non-material (carrier) only when
    it matches ``CARRIER_ADMISSIBLE_PATHS`` — prefix match for directory
    families, exact match for single files. Anything else, including
    ``docs/**``, is material by policy and therefore invalidating.
    """
    posix = str(rel).strip().replace("\\", "/")
    if not posix:
        return False
    for allowed in CARRIER_ADMISSIBLE_PATHS:
        if allowed.endswith("/"):
            if posix.startswith(allowed):
                return True
        elif posix == allowed:
            return True
    return False


def _evaluate(
    root: Path,
    identity: dict[str, Any],
    obs: dict[str, Any],
    now: float,
) -> list[dict[str, str]]:
    reasons: list[dict[str, str]] = []
    requested = identity["obligation_id"]

    # (a) The evidence must bind the obligation we were asked about.
    if identity["attestation_obligation_id"] != requested:
        reasons.append(_reason(
            "obligation-mismatch", "obligation", requested, identity["attestation_obligation_id"],
            f"attestation evidence binds obligation {identity['attestation_obligation_id']!r}, "
            f"expected {requested!r}",
        ))

    # (b) Receipt evidence, when supplied, must agree with the attestation.
    receipt = identity.get("receipt")
    if isinstance(receipt, dict):
        if receipt.get("commit") and receipt["commit"] != identity["commit_sha"]:
            reasons.append(_reason(
                "receipt-commit-mismatch", "receipt", identity["commit_sha"], receipt["commit"],
                f"receipt binds commit {receipt['commit'][:12]} but the attestation binds "
                f"commit {identity['commit_sha'][:12]}",
            ))
        if receipt.get("tree") and receipt["tree"] != identity["tree_sha"]:
            reasons.append(_reason(
                "receipt-tree-mismatch", "receipt", identity["tree_sha"], receipt["tree"],
                f"receipt binds tree {receipt['tree'][:12]} but the attestation binds "
                f"tree {identity['tree_sha'][:12]}",
            ))

    # (c) Freshness / TTL.
    produced = _parse_iso(identity["freshness"]["produced_at"])
    if produced is None:  # structurally impossible (identity validates it) — fail closed anyway
        reasons.append(_reason(
            "freshness-expired", "freshness", "a parseable produced_at", identity["freshness"]["produced_at"],
            "attestation produced_at could not be parsed; fail-closed",
        ))
        produced = 0.0
    ttl = identity["freshness"]["ttl_seconds"]
    if produced > now + CLOCK_SKEW_SECONDS:
        reasons.append(_reason(
            "freshness-backdated", "freshness", f"produced_at <= {_iso(now)} (+{CLOCK_SKEW_SECONDS}s skew)",
            identity["freshness"]["produced_at"],
            f"attestation produced_at {identity['freshness']['produced_at']} is in the future "
            f"(backdated attestation or clock skew); fail-closed",
        ))
    elif now > produced + ttl:
        reasons.append(_reason(
            "freshness-expired", "freshness", f"valid until {identity['freshness']['expires_at']}",
            f"now {_iso(now)}",
            f"attestation expired at {identity['freshness']['expires_at']} "
            f"(produced {identity['freshness']['produced_at']}, ttl {ttl}s); fail-closed",
        ))

    # (d) Bound artifact: commit SHA.
    head, head_reason = _observed_head(root, obs)
    if head_reason is not None:
        reasons.append(head_reason)
    declared_commit = identity["commit_sha"]
    rc, _, err = _git(root, "rev-parse", "--verify", f"{declared_commit}^{{commit}}")
    if rc != 0:
        reasons.append(_reason(
            "commit-unresolvable", "commit", declared_commit, err[:200] or "not found",
            f"bound commit {declared_commit[:12]} does not resolve in this repository "
            f"({err[:200]}); fail-closed",
        ))
    elif head is not None and head != declared_commit:
        rc_anc, _, err_anc = _git(root, "merge-base", "--is-ancestor", declared_commit, head)
        if rc_anc == 0:
            # Subject reachable from HEAD: a later commit invalidates ONLY
            # when it changed material paths (see CARRIER_ADMISSIBLE_PATHS).
            # A carrier-only advance — committing the durable receipts,
            # ledger and attestations themselves — must not make every
            # certification invalidate its own metadata (self-invalidating
            # loop). The audit is fail-closed: if the changed-path diff
            # cannot be computed, a carrier-only advance cannot be proven.
            rc_diff, diff_out, diff_err = _git(
                root, "diff", "--name-only", "--no-renames", declared_commit, head
            )
            if rc_diff != 0:
                reasons.append(_reason(
                    "commit-changed", "commit", declared_commit, head,
                    f"bound artifact changed: attestation binds commit {declared_commit[:12]} "
                    f"but the repository is at commit {head[:12]}; the subject..HEAD "
                    f"changed-path audit failed ({(diff_err or 'no output')[:200]}) so a "
                    f"carrier-only advance cannot be proven; fail-closed",
                ))
            else:
                changed = [line.strip() for line in diff_out.splitlines() if line.strip()]
                material = [path for path in changed if not _is_carrier_path(path)]
                if material:
                    listed = ", ".join(material[:10])
                    if len(material) > 10:
                        listed += f", ... (+{len(material) - 10} more)"
                    reasons.append(_reason(
                        "commit-changed", "commit", declared_commit, head,
                        f"bound artifact changed: attestation binds commit {declared_commit[:12]} "
                        f"but the repository is at commit {head[:12]}; material changes "
                        f"outside the admissible certification-carrier set: {listed}",
                    ))
                # else: every subject..HEAD change is admissible carrier
                # metadata (receipts/ledger/attestations) -> not stale;
                # re-hash checks below still run as belt-and-braces.
        elif rc_anc == 1:
            reasons.append(_reason(
                "commit-unreachable", "commit", declared_commit, head,
                f"bound artifact changed: attestation binds commit {declared_commit[:12]} "
                f"which is not reachable from observed HEAD {head[:12]} (history rewritten or "
                f"branch/state switch)",
            ))
        else:
            reasons.append(_reason(
                "commit-unreachable", "commit", declared_commit, head,
                f"ancestry of bound commit {declared_commit[:12]} could not be established "
                f"({err_anc[:200]}); fail-closed",
            ))

    # (e) Bound artifact: tree SHA of the bound commit.
    rc, actual_tree, err = _git(root, "rev-parse", f"{declared_commit}^{{tree}}")
    if rc != 0 or not actual_tree or not _HEX40.match(actual_tree):
        reasons.append(_reason(
            "tree-unresolvable", "tree", identity["tree_sha"], (err or actual_tree or "no output")[:200],
            f"tree of bound commit {declared_commit[:12]} could not be resolved "
            f"({(err or actual_tree or 'no output')[:200]}); fail-closed",
        ))
    elif actual_tree.lower() != identity["tree_sha"]:
        reasons.append(_reason(
            "tree-mismatch", "tree", identity["tree_sha"], actual_tree.lower(),
            f"bound tree changed: attestation binds tree {identity['tree_sha'][:12]} but commit "
            f"{declared_commit[:12]} resolves to tree {actual_tree.lower()[:12]}",
        ))

    # (f) Activation/configuration fingerprint: each bound path re-hashed live.
    for entry in sorted(identity["activation"]["bound_paths"], key=lambda e: e["path"]):
        rel = entry["path"]
        target = _safe_join(root, rel)
        if target is None:
            reasons.append(_reason(
                "activation-path-unsafe", "activation", "a repository-relative path", rel,
                f"bound activation path {rel!r} is absolute or escapes the repository; fail-closed",
            ))
            continue
        if not target.is_file():
            reasons.append(_reason(
                "activation-path-missing", "activation", entry["sha256"], "missing",
                f"bound activation path {rel!r} is missing since signing; fail-closed",
            ))
            continue
        try:
            actual = _file_digest(target)
        except OSError as exc:
            reasons.append(_reason(
                "activation-path-unreadable", "activation", entry["sha256"], f"{type(exc).__name__}: {exc}",
                f"bound activation path {rel!r} is unreadable ({type(exc).__name__}); fail-closed",
            ))
            continue
        if actual != entry["sha256"]:
            reasons.append(_reason(
                "activation-path-changed", "activation", entry["sha256"], actual,
                f"configuration fingerprint changed: bound path {rel!r} declared {entry['sha256']} "
                f"but now hashes to {actual}",
            ))

    # (g) Host / harness identity and version.
    obs_host = dict(observe_host())
    obs_host.update(obs.get("host") or {})
    declared_host = identity["host"]
    for field, code in (
        ("identity", "host-identity-changed"),
        ("platform", "host-platform-changed"),
        ("harness", "host-harness-changed"),
        ("harness_version", "host-version-changed"),
    ):
        if field not in declared_host:
            continue
        observed_value = obs_host.get(field)
        if observed_value is None or str(observed_value) != str(declared_host[field]):
            if observed_value is None:
                detail = (
                    f"host.{field} was bound at signing but no observation is available; fail-closed"
                )
            else:
                detail = (
                    f"host version changed: attestation binds host.{field}="
                    f"{declared_host[field]!r} but observed {field}={observed_value!r}"
                    if field in ("harness_version", "harness")
                    else f"host changed: attestation binds host.{field}={declared_host[field]!r} "
                    f"but observed {field}={observed_value!r}"
                )
            reasons.append(_reason(
                code, "host", declared_host[field], observed_value, detail,
            ))

    # (h) Dependency fingerprints (path-bound, or observed by the caller).
    obs_deps = obs.get("dependencies") or {}
    for dep in identity["dependencies"]:
        name = dep["name"]
        dep_path = dep.get("path")
        if dep_path:
            target = _safe_join(root, dep_path)
            if target is None:
                reasons.append(_reason(
                    "dependency-path-unsafe", "dependency", "a repository-relative path", dep_path,
                    f"dependency {name!r} path {dep_path!r} is absolute or escapes the repository; fail-closed",
                ))
                continue
            if not target.is_file():
                reasons.append(_reason(
                    "dependency-missing", "dependency", dep["sha256"], "missing",
                    f"dependency {name!r} path {dep_path!r} is missing since signing; fail-closed",
                ))
                continue
            try:
                actual = _file_digest(target)
            except OSError as exc:
                reasons.append(_reason(
                    "dependency-unreadable", "dependency", dep["sha256"], f"{type(exc).__name__}: {exc}",
                    f"dependency {name!r} path {dep_path!r} is unreadable ({type(exc).__name__}); fail-closed",
                ))
                continue
            if actual != dep["sha256"]:
                reasons.append(_reason(
                    "dependency-changed", "dependency", dep["sha256"], actual,
                    f"dependency fingerprint changed: {name!r} ({dep_path!r}) declared "
                    f"{dep['sha256']} but now hashes to {actual}",
                ))
            continue
        observed_value = obs_deps.get(name)
        if observed_value is None:
            reasons.append(_reason(
                "dependency-unverifiable", "dependency", dep["sha256"], "not observed",
                f"dependency {name!r} declares fingerprint {dep['sha256']} but has no repository "
                f"path and no live observation was supplied "
                f"(pass observed={{'dependencies': {{{name!r}: ...}}}}); fail-closed",
            ))
        elif str(observed_value) != dep["sha256"]:
            reasons.append(_reason(
                "dependency-changed", "dependency", dep["sha256"], observed_value,
                f"dependency fingerprint changed: {name!r} declared {dep['sha256']} but the "
                f"observed fingerprint is {observed_value}",
            ))

    # (i) Probe identity / version.
    declared_probe = identity["probe"]
    obs_probe = obs.get("probe")
    if not isinstance(obs_probe, dict) or not _nonempty_str(obs_probe.get("identity")) \
            or not _nonempty_str(obs_probe.get("version")):
        reasons.append(_reason(
            "probe-unverifiable", "probe",
            f"{declared_probe['identity']}@{declared_probe['version']}", "not observed",
            f"probe {declared_probe['identity']!r} version {declared_probe['version']!r} was bound "
            f"at signing but no live probe observation was supplied "
            f"(pass observed={{'probe': {{...}}}}); fail-closed",
        ))
    else:
        if str(obs_probe["identity"]) != str(declared_probe["identity"]):
            reasons.append(_reason(
                "probe-identity-changed", "probe", declared_probe["identity"], obs_probe["identity"],
                f"probe identity changed: attestation binds probe "
                f"{declared_probe['identity']!r} but the observed probe is "
                f"{str(obs_probe['identity'])!r}",
            ))
        if str(obs_probe["version"]) != str(declared_probe["version"]):
            reasons.append(_reason(
                "probe-version-changed", "probe", declared_probe["version"], obs_probe["version"],
                f"probe version changed: attestation binds probe version "
                f"{declared_probe['version']!r} but the observed probe version is "
                f"{str(obs_probe['version'])!r}",
            ))

    # (j) Live-probe evidence binding.
    evidence = identity["evidence"]
    target = _safe_join(root, evidence["path"])
    if target is None:
        reasons.append(_reason(
            "evidence-path-unsafe", "evidence", "a repository-relative path", evidence["path"],
            f"live evidence path {evidence['path']!r} is absolute or escapes the repository; fail-closed",
        ))
    elif not target.is_file():
        reasons.append(_reason(
            "evidence-missing", "evidence", evidence["sha256"], "missing",
            f"live evidence file {evidence['path']!r} is missing since signing; fail-closed",
        ))
    else:
        try:
            actual = _file_digest(target)
        except OSError as exc:
            reasons.append(_reason(
                "evidence-unreadable", "evidence", evidence["sha256"], f"{type(exc).__name__}: {exc}",
                f"live evidence file {evidence['path']!r} is unreadable ({type(exc).__name__}); fail-closed",
            ))
        else:
            if actual != evidence["sha256"]:
                reasons.append(_reason(
                    "evidence-changed", "evidence", evidence["sha256"], actual,
                    f"live evidence changed: {evidence['path']!r} declared {evidence['sha256']} "
                    f"but now hashes to {actual}",
                ))

    return reasons


def validate_bound_state(
    root: Path | str,
    obligation_id: str,
    attestation: dict[str, Any] | None = None,
    receipt: dict[str, Any] | None = None,
    *,
    observed: dict[str, Any] | None = None,
    now: float | None = None,
) -> list[dict[str, str]]:
    """LC1.14 fail-closed validator: every reason machine-readable, no raising.

    Each reason carries ``code`` (stable machine code), ``dependency`` (the
    bound dependency that failed), ``expected``/``observed`` (the evidence
    being compared) and ``reason`` (human-readable, always prefixed
    ``dependency '<name>':``). An empty list means — and only means — that
    the declared bound state is congruent with the observations supplied.
    Never raises past the caller: internal failures surface as a
    ``fail-closed-error`` reason.
    """
    try:
        obs, unusable = _validate_observed(observed)
        if unusable is not None:
            return [unusable]
        obs_now = obs.get("now")
        if now is None:
            moment = float(obs_now) if obs_now is not None else time.time()
        elif isinstance(now, bool) or not isinstance(now, (int, float)):
            return [_reason(
                "observation-unusable", "observation", "epoch seconds", repr(now),
                "now must be a number of epoch seconds (fail-closed)",
            )]
        else:
            moment = float(now)
        identity = certification_dependency_identity(root, obligation_id, attestation, receipt)
        return _evaluate(Path(root), identity, obs, moment)
    except InvalidationError as exc:
        return [_reason(exc.code, exc.dependency, "", "", exc.reason)]
    except Exception as exc:  # noqa: BLE001 - the validator must never raise
        return [_reason(
            "fail-closed-error", "attestation", "", "",
            f"bound-state validation failed closed ({type(exc).__name__}: {exc})",
        )]


def is_stale(
    root: Path | str,
    obligation_id: str,
    attestation: dict[str, Any] | None = None,
    receipt: dict[str, Any] | None = None,
    *,
    observed: dict[str, Any] | None = None,
    now: float | None = None,
) -> tuple[bool, list[str]]:
    """Stale-attestation detection: (stale, reasons). Never raises.

    Fail-closed by construction: any dependency that is declared but
    unreadable, unresolvable or unobserved yields ``stale=True`` with a
    reason naming it. Only a complete, congruent observation of every
    declared binding yields ``stale=False``.
    """
    try:
        reasons = validate_bound_state(
            root, obligation_id, attestation, receipt, observed=observed, now=now
        )
        return bool(reasons), [entry["reason"] for entry in reasons]
    except Exception as exc:  # noqa: BLE001 - stale is the safe answer
        return True, [f"dependency 'attestation': staleness check failed closed ({type(exc).__name__}: {exc})"]


# ---------------------------------------------------------------------------
# 4. Reopening decision
# ---------------------------------------------------------------------------


def reopen_decision(
    root: Path | str,
    obligation_id: str,
    attestation: dict[str, Any] | None = None,
    receipt: dict[str, Any] | None = None,
    *,
    observed: dict[str, Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Deterministic, evidence-quoted reopening decision (LC1.14 gate).

    Consumes the invalidation report of :func:`validate_bound_state` (which
    covers stale detection and artifact/config/host/dependency
    invalidation):

    - ``{"reopen": True, "reason": "dependency '<name>': <evidence quoting
      declared and observed values>"}`` — exactly when at least one bound
      dependency changed, failed or could not be observed. Reopening
      without a named changed/failed dependency is impossible: every
      reason string is constructed with the ``dependency '<name>'`` prefix.
    - ``{"reopen": False, "reason": "no changed or failed dependency: ..."}`
      — only when every declared binding was observed and congruent.

    Deterministic: same inputs (declared evidence + observations + ``now``)
    always produce the same decision. Never raises.
    """
    try:
        reasons = validate_bound_state(
            root, obligation_id, attestation, receipt, observed=observed, now=now
        )
    except Exception as exc:  # noqa: BLE001 - fail closed into a reopen
        return {
            "reopen": True,
            "reason": f"dependency 'attestation': validation failed closed ({type(exc).__name__}: {exc})",
        }
    if reasons:
        first = reasons[0]
        reason = first["reason"]
        if not reason.startswith("dependency '"):
            reason = f"dependency '{first['dependency']}': {first['reason']}"
        return {"reopen": True, "reason": reason}
    oid = obligation_id.strip() if _nonempty_str(obligation_id) else str(obligation_id)
    try:
        identity = certification_dependency_identity(root, obligation_id, attestation, receipt)
        subject = f"subject commit {identity['commit_sha'][:12]} (tree {identity['tree_sha'][:12]})"
    except Exception:  # noqa: BLE001 - validate_bound_state just proved the evidence readable
        subject = "subject commit"
    return {
        "reopen": False,
        "reason": (
            f"no changed or failed dependency: {subject}, the certified artifact for "
            f"{oid}, is congruent with the observed state (receipt, freshness, commit, "
            f"tree, activation, host, dependencies, probe, evidence all re-checked)"
        ),
    }


# ---------------------------------------------------------------------------
# 5. Production entry point: repository scan, durable-reopen delegation, CLI
# ---------------------------------------------------------------------------

DURABLE_RECEIPTS_RELATIVE = Path("governance") / "obligations" / "receipts"
SOURCE_RECEIPTS_RELATIVE = Path(".cosmos") / "receipts" / "checks"
SCAN_SCHEMA = "cosmos.cert-invalidation-scan/1"

# Receipt citations an attestation may carry. certify() (LC1.13) binds the
# receipt at certification time; whatever the attestation cites is cross-bound
# here (receipt commit/tree vs attestation commit/tree) during the scan.
RECEIPT_CITATION_FIELDS = ("receipt", "receipt_ref", "receipt_id")

# Public names probed for the K3-owned durable reopen API on
# tools.cosmos_obligations. Each candidate must be callable and bind the
# contract (root, obligation_id, reason) — see _resolve_reopen_api. This
# module never defines, wraps or fakes that write: it only discovers it.
REOPEN_API_NAMES = ("reopen", "reopen_obligation")

# The K3/coordinator handoff (O2/F4: reopen_decision had no production
# caller; the durable REOPENED event was only ever written source-side
# inside plan_sync()/sync(), never from an invalidation decision).
# STATUS: COMPLETE — the handoff landed with the K3 remediation merge
# (2df8fa7) and is live on launch; this constant records what is now true
# and remains the detail echoed by an apply that finds no usable API path.
K3_REOPEN_HANDOFF = (
    "K3/coordinator handoff (LC1.14 -> LC1.13): COMPLETE — tools/cosmos_obligations.py "
    "(K3-owned) exposes the public reopen(root, obligation_id, reason) that appends "
    '{"event": "REOPENED", "ts": ..., "obligation_id": obligation_id, "reason": reason} '
    "through its own append machinery (_append_events); the API is live on launch "
    "(merge 2df8fa7). scan_and_reopen(..., apply=True) and `scan --apply` write durably "
    "through api(root, obligation_id, reason) with zero changes to this module — "
    "resolution is a guarded name+signature probe; no direct ledger access is or will "
    "be added here."
)


def _bind_reopen_signature(function: Any) -> bool:
    """True when *function* accepts the documented (root, obligation_id, reason) contract."""
    try:
        inspect.signature(function).bind(Path("."), "OBL-PROBE", "dependency 'x': probe")
    except (TypeError, ValueError):  # un-signatureable or wrong shape
        return False
    return True


def _resolve_reopen_api() -> tuple[Any, str]:
    """Discover the K3-owned durable reopen API (read-only; never raises).

    Probe order: ``tools.cosmos_obligations`` (package import), then
    ``cosmos_obligations`` (script-mode sibling import), each for the public
    names in ``REOPEN_API_NAMES`` whose signature binds
    ``(root, obligation_id, reason)``.

    Returns ``(callable, note)`` when found and ``(None, note)`` otherwise:
    ``note`` names the resolved API (``tools.cosmos_obligations.reopen``,
    live on launch since merge ``2df8fa7``) or, when no reopen path is
    available, points at ``K3_REOPEN_HANDOFF``. Both script-mode and
    package-mode imports are guarded: an import failure degrades to "no
    API", never to a crash or to a direct ledger write.
    """
    import_failure_note = "tools.cosmos_obligations unavailable (no reopen path probed)"
    api_missing_note: str | None = None
    for module_name in ("tools.cosmos_obligations", "cosmos_obligations"):
        try:
            module = importlib.import_module(module_name)
        except Exception as exc:  # noqa: BLE001 - guarded discovery: degrade to "no API"
            import_failure_note = (
                f"{module_name} could not be imported ({type(exc).__name__}: {exc}); "
                "no reopen path probed"
            )
            continue
        for name in REOPEN_API_NAMES:
            function = getattr(module, name, None)
            if callable(function) and _bind_reopen_signature(function):
                return function, f"{module_name}.{name}"
        api_missing_note = (
            f"{module_name} exposes no public reopen API "
            f"({', '.join(REOPEN_API_NAMES)} accepting (root, obligation_id, reason))"
        )
    return None, api_missing_note or import_failure_note


def _resolve_cited_receipt(
    root: Path, attestation: dict[str, Any]
) -> tuple[dict[str, Any] | None, str | None]:
    """Load the receipt an attestation cites: (receipt, error). Never raises.

    Resolution: an inline ``receipt`` object is used as-is; a ``receipt_ref``
    / ``receipt_id`` string resolves to ``governance/obligations/receipts/
    <id>.json`` (the durable copy certify() writes), ``.cosmos/receipts/
    checks/<id>.json`` (the source receipt), or an explicit repository-relative
    ``*.json`` path. ``(None, None)`` means the attestation cites no receipt;
    ``(None, error)`` means a cited receipt exists but could not be read —
    fail-closed for the caller (the scan turns it into an error entry *and* a
    reopen reason; a declared-but-unreadable binding may never be skipped).
    """
    present = [field for field in RECEIPT_CITATION_FIELDS if attestation.get(field) is not None]
    if not present:
        return None, None
    inline = attestation.get("receipt")
    if isinstance(inline, dict):
        return inline, None
    ref: str | None = None
    for field in ("receipt_ref", "receipt_id"):
        value = attestation.get(field)
        if _nonempty_str(value):
            ref = value.strip()
            break
    if ref is None:
        return None, (
            "receipt citation is present but neither an object nor a non-empty reference "
            f"(fields seen: {', '.join(present)})"
        )
    posix = ref.replace("\\", "/")
    candidates: list[Path] = []
    if "/" in posix or posix.lower().endswith(".json"):
        joined = _safe_join(root, posix)
        if joined is None:
            return None, f"cited receipt reference {ref!r} is not a safe repository-relative path"
        candidates.append(joined)
    stem = Path(posix).stem
    if stem:
        candidates.append(root / DURABLE_RECEIPTS_RELATIVE / f"{stem}.json")
        candidates.append(root / SOURCE_RECEIPTS_RELATIVE / f"{stem}.json")
    tried: list[str] = []
    for candidate in candidates:
        try:
            rel = candidate.relative_to(root).as_posix() if candidate.is_relative_to(root) else str(candidate)
        except (ValueError, OSError):
            rel = str(candidate)
        tried.append(rel)
        try:
            raw = json.loads(candidate.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            return None, f"cited receipt {ref!r} unreadable ({type(exc).__name__}: {exc})"
        if not isinstance(raw, dict):
            return None, f"cited receipt {ref!r} is not a JSON object"
        return raw, None
    return None, f"cited receipt {ref!r} not found (looked at: {', '.join(tried)})"


def _api_result_summary(result: Any) -> Any:
    """JSON-safe summary of a K3 reopen-API result (report stays serializable)."""
    if isinstance(result, dict):
        return {
            str(key): value if isinstance(value, (str, int, float, bool)) or value is None else str(value)
            for key, value in result.items()
        }
    if result is None or isinstance(result, (str, int, float, bool)):
        return result
    return str(result)


def _fire_invalidation_impact(root: Path, reopen: list[dict[str, Any]]) -> None:
    """LC1.33 G3 handoff ("Decision lineage & invalidation impact"): dispatch the
    decision-lineage impact projection automatically for every invalidation the
    scan produced.

    The real write site is ``tools/cosmos_lineage.py::impact_of_invalidation``
    (line ~109), which appends one ``effect:invalidation-impact`` firing record
    through ``record_trigger`` →
    ``.cosmos/triggers/decision-lineage-invalidation-impact.jsonl``. This
    caller is the commissioned production path — ``bounded_scan_job``
    (post-commit/health-refresh), the CLI and the pre-``certify`` consultation
    all flow through ``scan_and_reopen`` — so invalidation → impact is
    automatic, never tests-only or manually initiated. The claim ref handed to
    the projection is the reopened obligation id (the invalidated entity this
    module knows). Best-effort: any effect-side failure is swallowed so the
    scan's fail-closed report is never perturbed, and governance state
    (ledger/attestations/receipts) is never touched by this path.
    """
    try:
        lineage = importlib.import_module("tools.cosmos_lineage")
    except Exception:  # noqa: BLE001 - effect dispatch is best-effort by contract
        return
    for entry in reopen:
        try:
            lineage.impact_of_invalidation(entry.get("obligation_id") or "", root=root)
        except Exception:  # noqa: BLE001 - one projection must not stop the scan
            continue


def scan_and_reopen(
    root: Path | str,
    *,
    observed: dict[str, Any] | None = None,
    now: float | None = None,
    apply: bool = False,
    budget_seconds: float | None = None,
    max_attestations: int | None = None,
) -> dict[str, Any]:
    """LC1.14 production entry point: read-only scan + reopen decisions.

    Scans every ``governance/obligations/attestations/*.json`` under *root*
    (sorted by name — deterministic), resolves each cited receipt, and
    computes :func:`reopen_decision` (plus the full :func:`validate_bound_state`
    reasons) against the supplied ``observed``/``now``. Returns::

        {
          "schema":  "cosmos.cert-invalidation-scan/1",
          "root":    "<as given>",
          "scanned": <attestations examined>,
          "clean":   <congruent, no decision, no input error>,
          "reopen":  [{"obligation_id": <stem>, "reasons": ["dependency '...'"]}],
          "errors":  [{"obligation_id": <stem|None>, "stage": ..., "error": ...}],
          "ledger":  {"api": <name|None>, "available": <bool>, "note": ...},
          "apply":   {"requested": <bool>, "applied": [...], "detail": ...},
        }

    Fail-closed, never raises, never writes to the repository tree or
    governance state:

    * an unreadable/corrupt attestation file is an ``errors`` entry **and** a
      fail-closed reopen decision (``dependency 'attestation': ...``) for its
      stem — corrupt evidence may not be silently skipped;
    * a cited receipt that cannot be read is an ``errors`` entry (stage
      ``receipt``) **and** a forced ``dependency 'receipt': ...`` reopen
      reason;
    * unscannable remainder (budget/cap) is an ``errors`` entry (stage
      ``budget``) — what was not examined counts as unproven;
    * without an ``observed`` probe/host observation, declared bindings fail
      closed exactly as :func:`validate_bound_state` documents;
    * a scan that produced reopen decisions dispatches the decision-lineage
      impact projection (:func:`_fire_invalidation_impact`) — one
      best-effort ``effect:invalidation-impact`` firing record per decision
      under ``.cosmos/triggers/`` (gitignored runtime state, LC1.33 G3);
      effect-side failures are swallowed, never raised.

    ``apply=True`` (CLI ``--apply``) performs the durable reopen **only**
    through the K3-owned API discovered by :func:`_resolve_reopen_api`
    (called as ``api(root, obligation_id, reason)``); when that API does not
    exist the decisions are reported, never written, and an ``errors`` entry
    (stage ``apply``) says so when there was something to apply. This module
    never opens ``governance/obligations/ledger.jsonl`` — see
    ``K3_REOPEN_HANDOFF``.

    ``budget_seconds`` / ``max_attestations`` bound the work for background
    callers (``bounded_scan_job``): the unscanned remainder is reported
    fail-closed, never silently dropped. With ``apply=False`` (default) the
    scan writes nothing but that commissioned firing record.
    """
    errors: list[dict[str, Any]] = []
    reopen: list[dict[str, Any]] = []
    applied: list[dict[str, Any]] = []

    try:
        root_path: Path | None = Path(root)
    except TypeError:
        root_path = None

    api, api_note = _resolve_reopen_api()

    files: list[Path] = []
    deadline: float | None = None
    if budget_seconds is not None:
        try:
            deadline = time.monotonic() + max(0.0, float(budget_seconds))
        except (TypeError, ValueError):
            deadline = time.monotonic()  # unusable budget: fail closed to zero budget

    if root_path is None:
        errors.append({"obligation_id": None, "stage": "root", "error": "repository root is not a usable path"})
    elif not root_path.is_dir():
        errors.append({
            "obligation_id": None, "stage": "root",
            "error": f"repository root {str(root_path)!r} is not a directory (nothing can be scanned)",
        })
    else:
        attestations_dir = root_path / ATTESTATIONS_RELATIVE
        try:
            entries = [path for path in attestations_dir.iterdir() if path.name.lower().endswith(".json")]
        except FileNotFoundError:
            entries = []  # no attestations yet: scanned=0 is the honest empty state
        except OSError as exc:
            entries = []
            errors.append({
                "obligation_id": None, "stage": "attestations",
                "error": f"attestation directory unreadable ({type(exc).__name__}: {exc})",
            })
        files = sorted(entries, key=lambda path: path.name)
        if max_attestations is not None:
            try:
                cap = max(0, int(max_attestations))
            except (TypeError, ValueError):
                cap = 0
            if len(files) > cap:
                skipped = files[cap:]
                files = files[:cap]
                names = ", ".join(path.name for path in skipped[:10])
                if len(skipped) > 10:
                    names += f", ... ({len(skipped) - 10} more)"
                errors.append({
                    "obligation_id": None, "stage": "budget",
                    "error": (
                        f"{len(skipped)} attestation(s) beyond max_attestations={cap} left "
                        f"unscanned (fail-closed): {names}"
                    ),
                })

    scanned = 0
    clean = 0
    for index, path in enumerate(files):
        if deadline is not None and time.monotonic() >= deadline:
            remaining = files[index:]
            errors.append({
                "obligation_id": None, "stage": "budget",
                "error": (
                    f"scan budget ({budget_seconds}s) exhausted after {scanned} attestation(s); "
                    f"{len(remaining)} left unscanned (fail-closed): "
                    + ", ".join(p.name for p in remaining[:10])
                ),
            })
            break
        scanned += 1
        oid = path.stem
        file_had_error = False

        # -- read the attestation (unreadable -> error + fail-closed reopen)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            errors.append({
                "obligation_id": oid, "stage": "attestation",
                "error": f"attestation unreadable ({type(exc).__name__}: {exc})",
            })
            file_had_error = True
            decision = reopen_decision(root_path, oid)  # re-reads fail-closed; never raises
            if decision["reopen"]:
                reopen.append({"obligation_id": oid, "reasons": [decision["reason"]]})
            continue
        if not isinstance(raw, dict):
            errors.append({
                "obligation_id": oid, "stage": "attestation",
                "error": "attestation is not a JSON object",
            })
            file_had_error = True
            decision = reopen_decision(root_path, oid, raw)  # structural failure, fail-closed
            if decision["reopen"]:
                reopen.append({"obligation_id": oid, "reasons": [decision["reason"]]})
            continue

        # -- resolve the cited receipt (unreadable -> error + forced reopen reason)
        receipt, receipt_error = _resolve_cited_receipt(root_path, raw)
        if receipt_error is not None:
            errors.append({"obligation_id": oid, "stage": "receipt", "error": receipt_error})
            file_had_error = True

        reasons = [
            entry["reason"]
            for entry in validate_bound_state(root_path, oid, raw, receipt, observed=observed, now=now)
        ]
        decision = reopen_decision(root_path, oid, raw, receipt, observed=observed, now=now)

        if decision["reopen"] or receipt_error is not None:
            all_reasons = list(reasons)
            forced = f"dependency 'receipt': {receipt_error}" if receipt_error is not None else None
            if forced is not None and forced not in all_reasons:
                all_reasons.append(forced)
            if not all_reasons:
                all_reasons = [decision["reason"]]
            reopen.append({"obligation_id": oid, "reasons": all_reasons})
        elif not file_had_error:
            clean += 1

    # -- optional durable application, only through the K3-owned reopen API
    apply_detail = "read-only scan (no apply requested; no ledger access)"
    if apply:
        if api is None:
            apply_detail = K3_REOPEN_HANDOFF
            if reopen:
                errors.append({
                    "obligation_id": None, "stage": "apply",
                    "error": (
                        "apply requested but tools/cosmos_obligations exposes no public "
                        "reopen API; decisions reported, not applied "
                        "(K3 handoff documented in tools/cosmos_cert_invalidation.py)"
                    ),
                })
            else:
                apply_detail = "apply requested; no reopen decisions pending (nothing to write)"
        else:
            for entry in reopen:
                reason = entry["reasons"][0] if entry["reasons"] else "invalidated bound state"
                try:
                    result = api(root_path, entry["obligation_id"], reason)
                except Exception as exc:  # noqa: BLE001 - one failing reopen must not stop the scan
                    errors.append({
                        "obligation_id": entry["obligation_id"], "stage": "apply",
                        "error": f"durable reopen failed ({type(exc).__name__}: {exc})",
                    })
                    continue
                applied.append({
                    "obligation_id": entry["obligation_id"], "reason": reason,
                    "result": _api_result_summary(result),
                })
            apply_detail = f"applied {len(applied)}/{len(reopen)} reopen decision(s) through {api_note}"

    # LC1.33 G3: a scan that produced reopen decisions is a real invalidation
    # event — automatically dispatch the decision-lineage impact projection
    # (best-effort; fires the effect:invalidation-impact trigger record).
    if root_path is not None and reopen:
        _fire_invalidation_impact(root_path, reopen)

    return {
        "schema": SCAN_SCHEMA,
        "root": str(root_path) if root_path is not None else str(root),
        "scanned": scanned,
        "clean": clean,
        "reopen": reopen,
        "errors": errors,
        "ledger": {"api": api_note if api is not None else None, "available": api is not None, "note": api_note},
        "apply": {"requested": bool(apply), "applied": applied, "detail": apply_detail},
    }


def bounded_scan_job(
    root: Path | str,
    *,
    observed: dict[str, Any] | None = None,
    now: float | None = None,
    apply: bool = False,
    budget_seconds: float = 30.0,
    max_attestations: int = 64,
) -> dict[str, Any]:
    """Bounded background invocation of :func:`scan_and_reopen` (never raises).

    **Trigger wiring contract (LC1.14 automatic triggers — the two production
    call points the integration lane connects):**

    1. **Post-commit / health-refresh (C2's trigger path).** After a commit
       lands or a capability-health refresh runs, C2's trigger schedules this
       wrapper as a *bounded background job* (its own thread or detached
       process — never on the session's critical path). It is fail-closed
       (anything not scanned is reported as a ``budget`` error, never
       silently skipped), non-fatal (an internal failure returns
       ``{"ok": False, "error": ...}`` instead of raising) and bounded by
       ``budget_seconds`` + ``max_attestations``, so it can never block or
       slow a session. Callers pass the live observations they already hold
       (``observed={"probe": ..., "host": ...}`` from the health refresh);
       without them, declared probe/host bindings fail closed by design.
       Durable application happens only with ``apply=True`` **and** an
       existing K3 reopen API (see ``K3_REOPEN_HANDOFF``); otherwise the
       report queues the decisions for the K3/coordinator call.

    2. **Pre-``certify()`` (K3's side, assigned to K3 as F4).** Before
       granting any certification, K3 gates on this module: either the cheap
       single-obligation ``reopen_decision(root, obligation_id, ...)``
       (already public), or ``scan_and_reopen(root, ...)`` for the whole
       repository, and treats a pending reopen as a denial input. That call
       lives inside ``tools/cosmos_obligations`` (K3-owned, F4) — this module
       never imports certify()'s path and never blocks it in-process; the
       contract is simply that ``certify()`` consults the decision above.

    **Automatic invalidation → impact dispatch (LC1.33 G3 handoff, "Decision
    lineage & invalidation impact").** Every scan through either call point
    that produces reopen decisions dispatches
    ``tools/cosmos_lineage.py::impact_of_invalidation`` itself — the
    commissioned secondary dispatch source — appending one best-effort
    ``effect:invalidation-impact`` firing record per decision to
    ``.cosmos/triggers/decision-lineage-invalidation-impact.jsonl``. The
    record is gitignored runtime state, is never part of this return value,
    and can never raise into the caller.

    Returns ``{"ok": bool, "report": dict | None, "error": str | None,
    "elapsed_seconds": float}``; never raises.
    """
    started = time.monotonic()
    try:
        report = scan_and_reopen(
            root, observed=observed, now=now, apply=apply,
            budget_seconds=budget_seconds, max_attestations=max_attestations,
        )
    except Exception as exc:  # noqa: BLE001 - fail-closed: report, never propagate
        return {
            "ok": False, "report": None,
            "error": f"invalidation scan failed closed ({type(exc).__name__}: {exc})",
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
    return {
        "ok": True, "report": report, "error": None,
        "elapsed_seconds": round(time.monotonic() - started, 3),
    }


# ---------------------------------------------------------------------------
# 6. CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """CLI entry: ``python tools/cosmos_cert_invalidation.py scan --root . [--apply] [--json]``.

    Read-only report by default; ``--observed FILE`` supplies the live
    observations (JSON) the trigger lanes pass in-process — without them,
    declared probe/host bindings fail closed by design. ``--apply``
    delegates the durable reopen to the K3-owned API only (never the
    ledger, never this module). Exit codes: ``0`` clean, ``1`` reopen
    decisions pending, ``2`` input/apply errors (fail-closed: errors take
    precedence over pending reopens).
    """
    parser = argparse.ArgumentParser(
        prog="cosmos_cert_invalidation",
        description=(
            "LC1.14 certification invalidation: read-only scan of live attestations "
            "(+ cited receipts) reporting fail-closed reopen decisions."
        ),
        epilog=(
            "exit codes: 0 = clean, 1 = reopen decisions pending, 2 = errors (fail-closed). "
            "This tool never writes to the repository or governance state: --apply goes "
            "only through the K3-owned reopen API on tools/cosmos_obligations when that "
            "API exists (K3_REOPEN_HANDOFF documents the handoff); the ledger is never "
            "opened here. The one side effect is the commissioned best-effort "
            ".cosmos/triggers/ firing record written when reopen decisions are produced "
            "(LC1.33 G3)."
        ),
    )
    subparsers = parser.add_subparsers(dest="command")
    subparsers.required = True
    scan_parser = subparsers.add_parser(
        "scan", help="scan attestations read-only and report reopen decisions"
    )
    scan_parser.add_argument("--root", default=".", help="repository root to scan (default: .)")
    scan_parser.add_argument(
        "--observed", metavar="PATH", default=None,
        help="JSON file with the live observations to compare against "
             "({'probe': {...}, 'host': {...}, 'head': '<40-hex>'}; without it, declared "
             "probe/host bindings fail closed exactly as the module documents",
    )
    scan_parser.add_argument(
        "--apply", action="store_true",
        help="durably apply the reported reopen decisions through the K3-owned reopen API "
             "only; refused (reported, not written) when that API does not exist",
    )
    scan_parser.add_argument(
        "--json", action="store_true", dest="as_json", help="print the full structured report as JSON"
    )
    args = parser.parse_args(argv)

    observed: dict[str, Any] | None = None
    if args.observed is not None:
        try:
            observed = json.loads(Path(args.observed).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            print(f"ERROR: --observed file unreadable ({type(exc).__name__}: {exc})", file=sys.stderr)
            return 2
        if not isinstance(observed, dict):
            print("ERROR: --observed file must contain a JSON object", file=sys.stderr)
            return 2

    report = scan_and_reopen(args.root, observed=observed, apply=args.apply)

    if args.as_json:
        print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False))
    else:
        lines = [
            f"Certification invalidation scan ({report['schema']}) root={report['root']}",
            f"  scanned: {report['scanned']}  clean: {report['clean']}  "
            f"reopen: {len(report['reopen'])}  errors: {len(report['errors'])}",
            f"  durable reopen API: {report['ledger']['note']}",
        ]
        for entry in report["reopen"]:
            lines.append(f"  REOPEN {entry['obligation_id']}: {entry['reasons'][0]}")
            for extra in entry["reasons"][1:]:
                lines.append(f"          {extra}")
        for error in report["errors"]:
            lines.append(f"  ERROR [{error['stage']}] {error['obligation_id'] or '-'}: {error['error']}")
        if report["apply"]["requested"]:
            lines.append(
                f"  apply: requested, {len(report['apply']['applied'])} applied — "
                f"{report['apply']['detail']}"
            )
        print("\n".join(lines))

    if report["errors"]:
        return 2
    if report["reopen"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
