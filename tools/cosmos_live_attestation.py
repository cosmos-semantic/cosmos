"""LC1.12 — kernel-owned live attestation authority (signer/verifier).

Live Certification Kernel component (DEC-2026-0927-01, R4 amendment, LC1.12).
This module is the *only* place where a Cosmos live attestation is created,
signed and verified.  The certification path (LC1.13, ``certify()``/
``auto_certify()`` in ``tools/cosmos_obligations.py``) consumes exactly:

    verify_attestation(root, attestation: dict) -> tuple[bool, str]
    load_trust_anchor(root) -> dict
    freshness_ok(attestation, now: float | None = None) -> bool

Creation/signing APIs (design owned by LC1.12):

    create_attestation(root, *, capability_id, obligation_id, work_unit,
                       integration_entry_point, probe, observed_live_result,
                       ...) -> dict          # honest builder + signer
    sign_attestation(attestation, *, key_dir=None) -> dict   # low-level signer
    init_trust_anchor(root, *, key_dir=None, force=False) -> dict
    ensure_signing_key(key_dir=None) -> Ed25519PrivateKey

What an attestation binds (all fields mandatory unless noted):

    capability_id                 commissioned capability identity
    obligation_id / work_unit     e.g. OBL-LAUNCH-LC1.12 / LC1.12
    commit_sha, tree_sha          exact 40-hex commit SHA and its exact tree
    integration_entry_point       where the capability is wired into the product;
                                  verification resolves it against the repository
                                  (LC1.15 F1): a file-form entry point must exist
                                  at HEAD, define its symbol, and be part of the
                                  activation binding; a hook/config-wiring token
                                  must be referenced by an activation-bound file
                                  that is committed at HEAD — an implemented but
                                  never-wired entry point can never verify
    activation                    {fingerprint, bound_paths[{path, sha256}]} —
                                  configuration/activation files, re-hashed live
                                  at verification time (stale config => deny)
    level                         evidence rung of the single levels-of-done
                                  ladder (K1 ``normalize_level``); emitted by
                                  ``create_attestation`` (explicit
                                  ``level``/``evidence_level`` input, otherwise
                                  the honest default ``verified`` — never a free
                                  OPERATIONAL), validated when present; K3
                                  enforces the capability's floor
    probe                         {identity, version} live-probe identity/version;
                                  verification resolves the identity against real
                                  registered probe sources (LC1.15 F3): the K1
                                  completion contract's declared probe, the
                                  trust anchor's committed ``registered_probes``,
                                  or a committed probe declaration at HEAD —
                                  unresolvable/unknown identities deny
    observed_live_result          {status, summary, observed_at, evidence,
                                  evidence_sha256} — evidence file re-hashed live,
                                  then required to be a machine-readable probe
                                  result attributed to THIS probe with a PASS
                                  verdict (file existence alone can never satisfy
                                  observed_live_result)
    host                          {identity, platform[, harness, harness_version]}
    dependencies                  [{name, sha256[, path, version]}] — path-bound
                                  dependency fingerprints re-hashed live; a
                                  pathless entry cannot be re-hashed, so the
                                  signer must (and does, fail-closed) mark it
                                  ``unverifiable_at_verify: true`` (LC1.15 D6) —
                                  unmarked pathless fingerprints deny verification,
                                  and K4 re-observes them against live state
    auto_trigger                  {required: bool, proof|null} — when required,
                                  proof {trigger, observed_at, evidence} is
                                  mandatory or verification denies
    produced_at, ttl_seconds      freshness/TTL inputs
    attestation_digest            sha256 over the canonical unsigned body
    attestation_id                latt-<digest[:20]>
    signature                     {algorithm: ed25519, key_id, value} over the
                                  canonical body + digest + id

Trust model / INVARIANT (LC1.12 gate):

* The private Ed25519 key lives **outside the tracked tree**, at
  ``~/.cosmos/keys/live-attestation/`` (override: ``COSMOS_LIVE_ATTESTATION_KEY_DIR``),
  created 0700/0600.  Only the public key is registered in
  ``governance/attestation/live-attestation-anchor.json``.
* Secret-scan clean by construction: the anchor carries the public key as a
  PEM ``BEGIN PUBLIC KEY`` block, signatures and digests are hex/``sha256:``
  prefixed, and no committed value is a single high-entropy token — the
  repository scanner (``enterprise/secrets/src/secret-scanner.ts``: known
  secret patterns, forbidden field names, >4.6 bits/char entropy rule) stays
  green, and no ``PRIVATE KEY`` material ever enters the tree.
* Verification is fail-closed end to end: forged signature, tampered payload,
  wrong commit, wrong tree, stale configuration, stale dependency, expired TTL,
  missing fields, missing auto-trigger proof, inactive/hand-edited trust anchor —
  every one returns ``(False, <precise reason>)``.  ``verify_attestation`` never
  raises past the caller; unexpected exceptions become a denial.
* Writing JSON by hand cannot manufacture a valid live PASS: the digest is
  self-checkable but the signature is not forgeable without the machine-local
  key, and the anchor that registers the public key must be the committed,
  unmodified file at HEAD.
* The bound commit must exist in the repository and be reachable from HEAD;
  the bound tree must be exactly the tree of that commit.  Bound configuration,
  dependency and evidence files are re-hashed from the live working tree at
  verification time, so later changes invalidate the attestation (LC1.14).

Residual (documented) limits: the signing key is readable by any process
running as the same OS user — attestations are tamper-evident and
producer-independent, not hostile-root-resistant; the trust anchor is
governance-owned (changing it must remain a governed, reviewed change).

Conventions reused from the existing kernel: canonical-JSON + sha256 sealing
from ``tools/cosmos_check_runner.py`` (``seal_receipt``/``verify_receipt``),
Ed25519 via ``cryptography`` as in ``tools/sign_release_archive.py`` (QUAL-004),
O_EXCL/0600 key materialisation from ``tools/cosmos_context_authority.py``
(``ensure_signing_key``), and machine-local ``~/.cosmos/...`` state directories
as in ``tools/cosmos_guard.py`` / ``tools/cosmos_repo_finder.py``.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from tools import cosmos_proc as subprocess
import sys
import time
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

__all__ = [
    "SCHEMA",
    "ANCHOR_SCHEMA",
    "ANCHOR_RELATIVE",
    "REQUIRED_FIELDS",
    "DEFAULT_TTL_SECONDS",
    "MIN_TTL_SECONDS",
    "MAX_TTL_SECONDS",
    "CLOCK_SKEW_SECONDS",
    "AttestationError",
    "canonical_json",
    "digest_value",
    "file_sha256",
    "ensure_signing_key",
    "init_trust_anchor",
    "load_trust_anchor",
    "sign_attestation",
    "create_attestation",
    "freshness_ok",
    "verify_attestation",
]

SCHEMA = "cosmos.live-attestation/1"
ANCHOR_SCHEMA = "cosmos.trust-anchor/live-attestation/1"
ANCHOR_RELATIVE = Path("governance") / "attestation" / "live-attestation-anchor.json"

DEFAULT_TTL_SECONDS = 3600
MIN_TTL_SECONDS = 60
MAX_TTL_SECONDS = 86400
CLOCK_SKEW_SECONDS = 300

KEY_DIR_ENV = "COSMOS_LIVE_ATTESTATION_KEY_DIR"
KEY_DIR_DEFAULT = Path.home() / ".cosmos" / "keys" / "live-attestation"
KEY_FILENAME = "live-attestation-ed25519.pem"

SIGNATURE_ALGORITHM = "ed25519"
LIVE_PASS_STATUSES = ("PASS",)

# LC1.15 O1 — the evidence level ``create_attestation`` emits when the producer
# does not declare one.  The honest default for a serialized observation with
# evidence bindings is K1's VERIFIED rung ("evidence demonstrates expected
# behaviour"); OPERATIONAL ("active and usable in the running system") is a
# claim only the producer can make explicitly (``level=``/``evidence_level=``).
# Never default to OPERATIONAL: a free highest-relevant-rung default would be a
# self-grant.  K3 enforces each capability's floor against this field.
DEFAULT_EVIDENCE_LEVEL = "verified"

# Repository file suffixes that mark an integration entry point as file-form.
_CODE_SUFFIXES = (".py", ".sh", ".bash", ".zsh", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".rb", ".go", ".rs")
_ID_SEGMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Top-level keys that declare which probe produced a committed JSON result.
_DECLARATION_KEYS = ("probe", "probe_identity")
# Signed attestations must never register their own probe (no self-registration).
_ATTESTATION_PREFIX = "governance/obligations/attestations/"

_REQUIRED = (
    "schema",
    "capability_id",
    "obligation_id",
    "work_unit",
    "commit_sha",
    "tree_sha",
    "integration_entry_point",
    "activation",
    "probe",
    "observed_live_result",
    "host",
    "dependencies",
    "auto_trigger",
    "produced_at",
    "ttl_seconds",
)
REQUIRED_FIELDS: tuple[str, ...] = _REQUIRED + ("attestation_id", "attestation_digest", "signature")
_ENVELOPE_FIELDS = frozenset({"signature", "attestation_digest", "attestation_id"})

_HEX40 = re.compile(r"^[0-9a-fA-F]{40}$")
_HEX128 = re.compile(r"^[0-9a-f]{128}$")
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_KEY_ID = re.compile(r"^ed25519:[0-9a-f]{64}$")
_ATTESTATION_ID = re.compile(r"^latt-[0-9a-f]{20}$")
_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")


class AttestationError(Exception):
    """Creation-side failure (fail-closed: no half-built attestation is returned)."""


# ---------------------------------------------------------------------------
# Canonical encoding helpers (same convention as cosmos_check_runner.seal_receipt)
# ---------------------------------------------------------------------------

def canonical_json(data: Any) -> bytes:
    """Deterministic JSON encoding used for digests and signatures."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def digest_value(data: Any) -> str:
    """``sha256:<hex>`` over the canonical encoding of *data*."""
    return "sha256:" + hashlib.sha256(canonical_json(data)).hexdigest()


def file_sha256(path: Path) -> str:
    """``sha256:<hex>`` of a file's bytes."""
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            hasher.update(chunk)
    return "sha256:" + hasher.hexdigest()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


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


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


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
    root_resolved = root.resolve()
    candidate = (root_resolved / rel.strip().replace("\\", "/")).resolve()
    if not candidate.is_relative_to(root_resolved):
        return None
    return candidate


def _git(root: Path, *args: str) -> tuple[int, str, str]:
    """Run git without raising: returns (returncode, stdout, stderr)."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:  # git missing / timeout
        return 127, "", f"{type(exc).__name__}: {exc}"
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


# ---------------------------------------------------------------------------
# Machine-local signing authority (private key material never enters the tree)
# ---------------------------------------------------------------------------

def resolve_key_dir(key_dir: Path | str | None = None) -> Path:
    """Directory holding the private key: explicit arg > env > ~/.cosmos/keys/..."""
    if key_dir is not None:
        return Path(key_dir)
    env = os.environ.get(KEY_DIR_ENV, "").strip()
    if env:
        return Path(env)
    return Path(KEY_DIR_DEFAULT)


def _crypto():
    try:
        from cryptography.hazmat.primitives import serialization  # noqa: PLC0415
        from cryptography.hazmat.primitives.asymmetric import ed25519  # noqa: PLC0415
    except ImportError as exc:  # fail-closed: no cryptography => no verification
        raise AttestationError(
            "the 'cryptography' package is required for live attestation "
            "(install the 'security' extra); refusing to operate without it"
        ) from exc
    return ed25519, serialization


def ensure_signing_key(key_dir: Path | str | None = None):
    """Load (creating once, 0600, if absent) the machine-local Ed25519 private key.

    Follows ``cosmos_context_authority.ensure_signing_key``: O_EXCL creation so
    concurrent signers agree on one key, but the material lives *outside* the
    tracked tree so the repository secret scan stays clean.
    """
    ed25519, serialization = _crypto()
    directory = resolve_key_dir(key_dir)
    try:
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
    except OSError:
        pass
    path = directory / KEY_FILENAME
    if not path.exists():
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        except FileExistsError:
            pass  # another process created it first; load below
        else:
            private_key = ed25519.Ed25519PrivateKey.generate()
            pem = private_key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.PKCS8,
                encryption_algorithm=serialization.NoEncryption(),
            )
            with os.fdopen(fd, "wb") as handle:
                handle.write(pem)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    try:
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    except Exception as exc:  # unreadable/corrupt key => refuse to sign
        raise AttestationError(f"live-attestation signing key at {path} is unreadable: {exc}") from exc
    if not isinstance(key, ed25519.Ed25519PrivateKey):
        raise AttestationError(f"live-attestation signing key at {path} is not an Ed25519 private key")
    return key


def _public_key_info(private_key) -> dict[str, str]:
    """Public registration material.

    Encoded as a PEM SubjectPublicKeyInfo (``BEGIN PUBLIC KEY``): it is the
    conventional encoding for a registered verification key, contains no
    private material, and is automatically safe under the repository's secret
    scanner (``enterprise/secrets/src/secret-scanner.ts``) because the
    multi-line value never matches its single-token entropy rule.
    ``key_id`` is derived from the SHA-256 of the DER SPKI so it is stable
    regardless of textual encoding.
    """
    ed25519, serialization = _crypto()
    public_key = private_key.public_key()
    spki = public_key.public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    pem = public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return {
        "algorithm": SIGNATURE_ALGORITHM,
        "key_id": _key_id_from_spki(spki),
        "public_key": pem,
    }


def _key_id_from_spki(spki: bytes) -> str:
    return f"{SIGNATURE_ALGORITHM}:" + hashlib.sha256(spki).hexdigest()


def _core(attestation: dict) -> dict[str, Any]:
    return {k: v for k, v in attestation.items() if k not in _ENVELOPE_FIELDS}


# ---------------------------------------------------------------------------
# Trust anchor (public verification material only)
# ---------------------------------------------------------------------------

def init_trust_anchor(root: Path | str, *, key_dir: Path | str | None = None, force: bool = False) -> dict:
    """Create (or return the existing active) trust anchor for *root*.

    Writes PUBLIC key material only to ``governance/attestation/
    live-attestation-anchor.json``; the private key stays in the key directory.
    Refuses to silently replace an active anchor unless ``force`` (rotation).
    """
    root = Path(root)
    path = root / ANCHOR_RELATIVE
    existing = load_trust_anchor(root)
    if existing.get("activated") and not force:
        return existing
    private_key = ensure_signing_key(key_dir)
    info = _public_key_info(private_key)
    created = _utc_now_iso()
    anchor = {
        "schema": ANCHOR_SCHEMA,
        "anchor_id": "anchor-" + info["key_id"].split(":", 1)[1][:16],
        "status": "active",
        "activated": True,
        "created_at": created,
        "authority": "Cosmos Live Certification Kernel (LC1.12, DEC-2026-0927-01)",
        "key_storage": "~/.cosmos/keys/live-attestation/ (private key never tracked)",
        "keys": [
            {
                "key_id": info["key_id"],
                "algorithm": info["algorithm"],
                "public_key": info["public_key"],
                "created_at": created,
                "status": "active",
                "scope": SCHEMA,
            }
        ],
        # Committed probe registry (LC1.15 F3): probe identities (optionally
        # version-pinned) the kernel may verify evidence against, curated as a
        # governance change to this committed file.  Entries are added here at
        # anchor creation (normally empty — registration is deliberate) and may
        # be extended by a reviewed edit; ``verify_attestation`` also accepts a
        # probe declared by the K1 completion contract or by any committed
        # probe declaration at HEAD (probe-attributed JSON outside the
        # attestation store), so a fresh repository registers its own probe by
        # committing its first probe result.
        "registered_probes": [],
        "policy": {
            "min_ttl_seconds": MIN_TTL_SECONDS,
            "max_ttl_seconds": MAX_TTL_SECONDS,
            "clock_skew_seconds": CLOCK_SKEW_SECONDS,
            "require_committed_anchor": True,
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(anchor, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    return anchor


def load_trust_anchor(root: Path | str) -> dict[str, Any]:
    """Kernel trust anchor (public verification material). Never raises.

    Missing/malformed anchors come back as an explicitly inactive structure so
    callers fail closed without handling exceptions.
    """
    anchor_path = Path(root) / ANCHOR_RELATIVE
    fallback = {
        "schema": ANCHOR_SCHEMA,
        "status": "missing",
        "activated": False,
        "keys": [],
        "registered_probes": [],
        "anchor_path": ANCHOR_RELATIVE.as_posix(),
    }
    if not anchor_path.is_file():
        return fallback
    try:
        data = json.loads(anchor_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return {**fallback, "status": "invalid"}
    if not isinstance(data, dict):
        return {**fallback, "status": "invalid"}
    if data.get("schema") != ANCHOR_SCHEMA:
        return {**fallback, "status": "invalid-schema"}
    keys = data.get("keys")
    keys = keys if isinstance(keys, list) else []
    active_keys = [
        k for k in keys
        if isinstance(k, dict)
        and k.get("status") == "active"
        and k.get("algorithm") == SIGNATURE_ALGORITHM
        and _nonempty_str(k.get("key_id"))
        and _nonempty_str(k.get("public_key"))
    ]
    data["keys"] = keys
    # Committed probe registry, normalized fail-closed: anything malformed is
    # dropped (an unusable entry can only ever reduce what verifies).
    registered = data.get("registered_probes")
    data["registered_probes"] = [
        dict(entry)
        for entry in registered
        if isinstance(entry, dict) and _nonempty_str(entry.get("identity"))
    ] if isinstance(registered, list) else []
    data["activated"] = bool(data.get("status") == "active" and active_keys)
    return data


def _anchor_trust_reason(root: Path) -> str | None:
    """The anchor must be the committed, unmodified file at HEAD. Deny otherwise."""
    rc, top, err = _git(root, "rev-parse", "--show-toplevel")
    if rc != 0 or not top:
        return f"repository identity unavailable (git rev-parse --show-toplevel failed: {err})"
    toplevel = Path(top)
    anchor_abs = (root / ANCHOR_RELATIVE).resolve()
    try:
        rel = anchor_abs.relative_to(toplevel.resolve()).as_posix()
    except ValueError:
        return "trust anchor is outside the git work tree"
    rc, blob, _ = _git(toplevel, "rev-parse", f"HEAD:{rel}")
    if rc != 0 or not blob:
        return "trust anchor is not committed at HEAD (hand-edited or new anchor cannot authenticate)"
    rc, _, err = _git(toplevel, "diff", "--quiet", "HEAD", "--", rel)
    if rc == 0:
        return None
    if rc == 1:
        return "trust anchor differs from HEAD (modified but not committed)"
    return f"trust anchor cleanliness could not be established (git diff failed: {err})"


# ---------------------------------------------------------------------------
# Signing
# ---------------------------------------------------------------------------

def sign_attestation(attestation: dict[str, Any], *, key_dir: Path | str | None = None) -> dict[str, Any]:
    """Low-level signer: envelope any body dict with digest, id and Ed25519 signature.

    Creation-side (may raise ``AttestationError``); verification-side callers
    never reach here.  Strips any previous envelope, seals the canonical body,
    and signs ``{body, attestation_id, attestation_digest}``.
    """
    if not isinstance(attestation, dict) or not attestation:
        raise AttestationError("attestation payload must be a non-empty JSON object")
    core = _core(attestation)
    digest = digest_value(core)
    attestation_id = "latt-" + digest[len("sha256:"):len("sha256:") + 20]
    signed = canonical_json({**core, "attestation_id": attestation_id, "attestation_digest": digest})
    private_key = ensure_signing_key(key_dir)
    info = _public_key_info(private_key)
    # Hex, not base64: a 128-hex token has at most 4.0 bits/char of entropy,
    # so a committed signed attestation can never trip the repository secret
    # scanner's high-entropy rule (>4.6 bits/char).  See module docstring.
    signature = private_key.sign(signed).hex()
    return {
        **core,
        "attestation_id": attestation_id,
        "attestation_digest": digest,
        "signature": {
            "algorithm": SIGNATURE_ALGORITHM,
            "key_id": info["key_id"],
            "value": signature,
        },
    }


def _fingerprint(entries: Sequence[dict[str, Any]]) -> str:
    """Activation fingerprint over path+hash entries (order-independent)."""
    return digest_value(sorted((dict(e) for e in entries), key=lambda e: str(e.get("path", ""))))


def _hash_bound_paths(root: Path, rel_paths: Sequence[str]) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    for rel in rel_paths:
        target = _safe_join(root, rel)
        if target is None:
            raise AttestationError(f"bound path {rel!r} is absolute, traversing, or outside the repository")
        if not target.is_file():
            raise AttestationError(f"bound path {rel!r} does not exist as a file in the repository")
        entries.append({"path": PurePosixPath(rel.strip().replace("\\", "/")).as_posix(), "sha256": file_sha256(target)})
    return entries


def _default_host() -> dict[str, str]:
    """Stable, non-reversible host identity (hostname/user are not written to git)."""
    seed = f"{_safe_node()}|{_safe_user()}"
    identity = "host-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]
    return {
        "identity": identity,
        "platform": f"{sys.platform}",
        "harness": os.environ.get("COSMOS_HARNESS", "unknown"),
        "harness_version": os.environ.get("COSMOS_HARNESS_VERSION", "unknown"),
    }


def _safe_node() -> str:
    try:
        import platform  # noqa: PLC0415
        return platform.node() or ""
    except Exception:
        return ""


def _safe_user() -> str:
    try:
        import getpass  # noqa: PLC0415
        return getpass.getuser()
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# The single levels-of-done ladder (K1) — evidence-level normalization
# ---------------------------------------------------------------------------

def _lod():
    """``tools.cosmos_levels_of_done`` (K1), honoring sys.modules stubs; None if unavailable."""
    module = sys.modules.get("tools.cosmos_levels_of_done")
    if module is not None:
        return module
    try:
        import tools.cosmos_levels_of_done as lod  # noqa: PLC0415
        return lod
    except Exception:  # pragma: no cover - the kernel ships K1 alongside
        return None


def _normalize_evidence_level(value: str | None) -> str:
    """One rung of the K1 ladder for the attestation's ``level`` field.

    ``None`` (producer declared nothing) resolves to
    :data:`DEFAULT_EVIDENCE_LEVEL` — the honest floor the builder itself
    substantiates, never OPERATIONAL.  An explicit value must spell a rung of
    the single ladder or signing refuses (fail-closed).
    """
    if value is None:
        return DEFAULT_EVIDENCE_LEVEL
    lod = _lod()
    if lod is None:
        raise AttestationError(
            "cannot validate the evidence level without the levels-of-done ladder "
            "(tools.cosmos_levels_of_done unavailable); fail-closed"
        )
    if not _nonempty_str(value):
        raise AttestationError("level must be a non-empty string when supplied")
    normalized = lod.normalize_level(value)
    if normalized is None:
        raise AttestationError(
            f"level {value!r} is not a rung of the single levels-of-done ladder "
            f"(expected one of {list(lod.LADDER)}); fail-closed"
        )
    return normalized


def create_attestation(
    root: Path | str,
    *,
    capability_id: str,
    obligation_id: str,
    work_unit: str,
    integration_entry_point: str,
    probe: dict[str, Any],
    observed_live_result: dict[str, Any],
    bound_paths: Sequence[str] = (),
    dependency_paths: Sequence[str] = (),
    dependencies: Sequence[dict[str, Any]] = (),
    level: str | None = None,
    evidence_level: str | None = None,
    auto_trigger_required: bool = False,
    auto_trigger_proof: dict[str, Any] | None = None,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    host: dict[str, Any] | None = None,
    commit: str | None = None,
    tree: str | None = None,
    produced_at: str | None = None,
    key_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Build and sign an honest live attestation bound to the live repository state.

    Fails closed (``AttestationError``) whenever a required binding cannot be
    computed: no HEAD commit, missing evidence file, unresolvable bound path,
    out-of-policy TTL, auto-trigger required without proof, an unknown
    evidence-level rung, contradictory ``level``/``evidence_level`` input, a
    pathless dependency marked verifiable, or a supplied ``tree`` that is not
    the tree of ``commit``.

    ``level`` (alias ``evidence_level``) is the evidence rung claimed for this
    observation (LC1.15 O1): normalized through K1's ``normalize_level`` and
    always emitted, defaulting honestly to :data:`DEFAULT_EVIDENCE_LEVEL` —
    **not** OPERATIONAL.  The producer must declare ``level="operational"``
    when (and only when) it genuinely observed the capability active on the
    running system; K3 then enforces the capability's floor against it.

    Verification-side checks (entry point on the live path, registered probe,
    probe-attributed evidence) deliberately live in :func:`verify_attestation`,
    not here: the signer refuses to *build* an unverifiable binding, but a
    well-formed claim about a not-yet-wired or unprobed capability must be
    signed so that verification can deny it with a precise reason rather than
    the builder hiding the claim.
    """
    root = Path(root)
    for name, value in (
        ("capability_id", capability_id),
        ("obligation_id", obligation_id),
        ("work_unit", work_unit),
        ("integration_entry_point", integration_entry_point),
    ):
        if not _nonempty_str(value):
            raise AttestationError(f"{name} must be a non-empty string")
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or not (MIN_TTL_SECONDS <= ttl_seconds <= MAX_TTL_SECONDS):
        raise AttestationError(f"ttl_seconds must be an integer in [{MIN_TTL_SECONDS}, {MAX_TTL_SECONDS}]")
    if not isinstance(probe, dict) or not _nonempty_str(probe.get("identity")) or not _nonempty_str(probe.get("version")):
        raise AttestationError("probe must be an object with non-empty identity and version")

    # Evidence level (LC1.15 O1): accept either spelling, normalize through
    # the single K1 ladder, and default honestly — never to OPERATIONAL.
    if level is not None and evidence_level is not None:
        lod = _lod()
        left = lod.normalize_level(level) if lod is not None else None
        right = lod.normalize_level(evidence_level) if lod is not None else None
        if left is None or right is None:
            raise AttestationError(
                f"level {level!r} and evidence_level {evidence_level!r} must both spell a rung "
                "of the single levels-of-done ladder"
            )
        if left != right:
            raise AttestationError(
                f"level {level!r} and evidence_level {evidence_level!r} disagree ({left!r} vs "
                f"{right!r}); one ladder, one rung"
            )
        normalized_level = left
    else:
        normalized_level = _normalize_evidence_level(level if level is not None else evidence_level)

    result = dict(observed_live_result) if isinstance(observed_live_result, dict) else {}
    if not isinstance(observed_live_result, dict):
        raise AttestationError("observed_live_result must be an object")
    if not _nonempty_str(result.get("status")):
        raise AttestationError("observed_live_result.status must be a non-empty string")
    if not _nonempty_str(result.get("summary")):
        raise AttestationError("observed_live_result.summary must be a non-empty string")
    result.setdefault("observed_at", _utc_now_iso())
    if _parse_iso(result.get("observed_at")) is None:
        raise AttestationError("observed_live_result.observed_at must be a timezone-qualified ISO-8601 timestamp")
    evidence_rel = result.get("evidence")
    if not _nonempty_str(evidence_rel):
        raise AttestationError("observed_live_result.evidence must name the probe evidence file (repository-relative)")
    target = _safe_join(root, evidence_rel)
    if target is None or not target.is_file():
        raise AttestationError(f"live evidence file {evidence_rel!r} is missing or outside the repository")
    result["evidence"] = PurePosixPath(str(evidence_rel).strip().replace("\\", "/")).as_posix()
    result["evidence_sha256"] = file_sha256(target)

    required = bool(auto_trigger_required)
    proof = dict(auto_trigger_proof) if isinstance(auto_trigger_proof, dict) else None
    if required and proof is None:
        raise AttestationError("auto_trigger_required=True but no auto_trigger_proof was supplied (fail-closed)")
    if proof is not None:
        if not _nonempty_str(proof.get("trigger")) or not _nonempty_str(proof.get("evidence")):
            raise AttestationError("auto_trigger_proof must include non-empty trigger and evidence")
        proof.setdefault("observed_at", _utc_now_iso())
        if _parse_iso(proof.get("observed_at")) is None:
            raise AttestationError("auto_trigger_proof.observed_at must be a timezone-qualified ISO-8601 timestamp")

    rc, head, err = _git(root, "rev-parse", "--verify", "HEAD^{commit}")
    if rc != 0 or not head:
        raise AttestationError(f"repository HEAD has no commit to bind (git rev-parse failed: {err})")
    if commit is None:
        commit_sha = head.lower()
    else:
        if not isinstance(commit, str) or not _HEX40.match(commit.strip()):
            raise AttestationError("commit must be a 40-hex SHA")
        commit_sha = commit.strip().lower()
        rc, _, err = _git(root, "rev-parse", "--verify", f"{commit_sha}^{{commit}}")
        if rc != 0:
            raise AttestationError(f"commit {commit_sha} does not exist in this repository: {err}")
    rc, actual_tree, err = _git(root, "rev-parse", f"{commit_sha}^{{tree}}")
    if rc != 0 or not actual_tree:
        raise AttestationError(f"could not resolve the tree of commit {commit_sha}: {err}")
    if tree is None:
        tree_sha = actual_tree.lower()
    else:
        if not isinstance(tree, str) or not _HEX40.match(tree.strip()):
            raise AttestationError("tree must be a 40-hex SHA")
        tree_sha = tree.strip().lower()
        if tree_sha != actual_tree.lower():
            raise AttestationError(
                f"tree {tree_sha} is not the tree of commit {commit_sha} (which is {actual_tree})"
            )

    resolved_paths: list[str] = []
    for rel in bound_paths:
        posix = str(rel).strip().replace("\\", "/")
        if posix not in resolved_paths:
            resolved_paths.append(posix)
    entry_point = str(integration_entry_point).split(":", 1)[0].strip()
    ep_candidates: list[str] = []
    if "/" in entry_point or "\\" in entry_point or entry_point.endswith(".py"):
        ep_candidates.append(entry_point.replace("\\", "/"))
    elif _looks_dotted_module(entry_point):
        # ``tools.cosmos_obligations:certify`` -> ``tools/cosmos_obligations.py``
        ep_candidates.append(entry_point.replace(".", "/") + ".py")
    for ep_posix in ep_candidates:
        if ep_posix not in resolved_paths and not _unsafe_rel_path(ep_posix):
            ep_target = _safe_join(root, ep_posix)
            if ep_target is not None and ep_target.is_file():
                resolved_paths.append(ep_posix)
    if not resolved_paths:
        raise AttestationError(
            "no activation-bound paths: pass bound_paths=[...] (the integration entry "
            "point did not resolve to a repository file, so activation cannot be fingerprinted)"
        )
    bound_entries = _hash_bound_paths(root, resolved_paths)

    dep_entries: list[dict[str, Any]] = []
    for rel in dependency_paths:
        posix = str(rel).strip().replace("\\", "/")
        dep_target = _safe_join(root, posix)
        if dep_target is None or not dep_target.is_file():
            raise AttestationError(f"dependency path {rel!r} is missing or outside the repository")
        dep_entries.append({"name": dep_target.name, "path": posix, "sha256": file_sha256(dep_target)})
    for dep in dependencies:
        if not isinstance(dep, dict) or not _nonempty_str(dep.get("name")):
            raise AttestationError("each dependency entry must be an object with a non-empty name")
        entry = dict(dep)
        dep_path = entry.get("path")
        if _nonempty_str(dep_path):
            dep_target = _safe_join(root, dep_path)
            if dep_target is None or not dep_target.is_file():
                raise AttestationError(f"dependency {entry['name']!r} path {dep_path!r} is missing or outside the repository")
            entry["path"] = PurePosixPath(str(dep_path).strip().replace("\\", "/")).as_posix()
            computed = file_sha256(dep_target)
            if "sha256" in entry and entry["sha256"] != computed:
                raise AttestationError(
                    f"dependency {entry['name']!r} declares sha256 {entry['sha256']} but {entry['path']} hashes to {computed}"
                )
            entry["sha256"] = computed
            if entry.get("unverifiable_at_verify") is True:
                raise AttestationError(
                    f"dependency {entry['name']!r} declares a path (re-hashable at verification) "
                    "but is marked unverifiable_at_verify; drop the marker or the path"
                )
        elif _nonempty_str(entry.get("sha256")) and _DIGEST.match(str(entry["sha256"])):
            # LC1.15 D6: a pathless fingerprint cannot be re-hashed at
            # verification, so the signer must say so explicitly — the marker
            # rides the signed body and is visible down the verification chain
            # (K4 re-observes it against live state at certification).
            entry["unverifiable_at_verify"] = True
        else:
            raise AttestationError(f"dependency {entry['name']!r} needs a path (for a live fingerprint) or a sha256 digest")
        dep_entries.append(entry)

    merged_host = _default_host()
    if host is not None:
        if not isinstance(host, dict):
            raise AttestationError("host must be an object")
        merged_host.update({k: v for k, v in host.items() if v is not None})
    if not _nonempty_str(merged_host.get("identity")) or not _nonempty_str(merged_host.get("platform")):
        raise AttestationError("host must resolve to non-empty identity and platform")

    body = {
        "schema": SCHEMA,
        "capability_id": capability_id.strip(),
        "obligation_id": obligation_id.strip(),
        "work_unit": work_unit.strip(),
        "commit_sha": commit_sha,
        "tree_sha": tree_sha,
        "integration_entry_point": integration_entry_point.strip(),
        "activation": {"fingerprint": _fingerprint(bound_entries), "bound_paths": bound_entries},
        "probe": dict(probe),
        "observed_live_result": result,
        "level": normalized_level,
        "host": merged_host,
        "dependencies": dep_entries,
        "auto_trigger": {"required": required, "proof": proof},
        "produced_at": produced_at if produced_at is not None else _utc_now_iso(),
        "ttl_seconds": ttl_seconds,
    }
    if _parse_iso(body["produced_at"]) is None:
        raise AttestationError("produced_at must be a timezone-qualified ISO-8601 timestamp")
    return sign_attestation(body, key_dir=key_dir)


# ---------------------------------------------------------------------------
# Freshness / TTL
# ---------------------------------------------------------------------------

def _freshness_reason(attestation: dict[str, Any], now: float | None = None) -> str | None:
    if not isinstance(attestation, dict):
        return "attestation payload is not a JSON object"
    produced = _parse_iso(attestation.get("produced_at"))
    if produced is None:
        return "produced_at is missing or not a timezone-qualified ISO-8601 timestamp"
    ttl = attestation.get("ttl_seconds")
    if isinstance(ttl, bool) or not isinstance(ttl, int):
        return "ttl_seconds is missing or not an integer"
    if ttl < MIN_TTL_SECONDS or ttl > MAX_TTL_SECONDS:
        return f"ttl_seconds {ttl} is outside the kernel policy range [{MIN_TTL_SECONDS}, {MAX_TTL_SECONDS}]"
    moment = time.time() if now is None else float(now)
    if produced > moment + CLOCK_SKEW_SECONDS:
        return "produced_at is in the future (backdated attestation or clock skew)"
    expires = produced + ttl
    if moment > expires:
        return f"attestation expired at {datetime.fromtimestamp(expires, timezone.utc).isoformat()} (ttl {ttl}s)"
    return None


def freshness_ok(attestation: dict[str, Any], now: float | None = None) -> bool:
    """TTL/freshness check: True only for a well-formed, unexpired attestation."""
    try:
        return _freshness_reason(attestation, now) is None
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Verification (fail-closed; never raises past the caller)
# ---------------------------------------------------------------------------

def _structure_reason(a: dict[str, Any]) -> str | None:
    """Static shape/type validation with a precise reason (None when well-formed)."""
    if not _nonempty_str(a.get("capability_id")):
        return "invalid field capability_id: must be a non-empty string"
    if not _nonempty_str(a.get("obligation_id")):
        return "invalid field obligation_id: must be a non-empty string"
    if not _nonempty_str(a.get("work_unit")):
        return "invalid field work_unit: must be a non-empty string"
    if not _nonempty_str(a.get("integration_entry_point")):
        return "invalid field integration_entry_point: must be a non-empty string"
    for field in ("commit_sha", "tree_sha"):
        value = a.get(field)
        if not isinstance(value, str) or not _HEX40.match(value):
            return f"invalid field {field}: not a 40-hex SHA"
    ttl = a.get("ttl_seconds")
    if isinstance(ttl, bool) or not isinstance(ttl, int) or ttl <= 0:
        return "invalid field ttl_seconds: must be a positive integer"
    if _parse_iso(a.get("produced_at")) is None:
        return "invalid field produced_at: must be a timezone-qualified ISO-8601 timestamp"

    activation = a.get("activation")
    if not isinstance(activation, dict):
        return "invalid field activation: must be an object"
    fingerprint = activation.get("fingerprint")
    if not isinstance(fingerprint, str) or not _DIGEST.match(fingerprint):
        return "invalid field activation.fingerprint: must be a sha256:<hex> digest"
    bound = activation.get("bound_paths")
    if not isinstance(bound, list) or not bound:
        return "invalid field activation.bound_paths: must be a non-empty list"
    for entry in bound:
        if not isinstance(entry, dict) or not _nonempty_str(entry.get("path")):
            return "invalid field activation.bound_paths[]: each entry needs a path"
        if _unsafe_rel_path(entry["path"]):
            return f"invalid field activation.bound_paths: unsafe path {entry['path']!r} (absolute or outside the repository)"
        if not isinstance(entry.get("sha256"), str) or not _DIGEST.match(entry["sha256"]):
            return f"invalid field activation.bound_paths: entry {entry['path']!r} needs a sha256:<hex> digest"

    probe = a.get("probe")
    if not isinstance(probe, dict):
        return "invalid field probe: must be an object"
    for field in ("identity", "version"):
        if not _nonempty_str(probe.get(field)):
            return f"invalid field probe.{field}: must be a non-empty string"

    # Evidence level (LC1.15 O1): optional here — K3 enforces each
    # capability's floor — but when present it must spell a real rung.
    for field in ("level", "evidence_level"):
        value = a.get(field)
        if value is None:
            continue
        if not _nonempty_str(value):
            return f"invalid field {field}: must be a non-empty string when present"
        lod = _lod()
        if lod is None or lod.normalize_level(value) is None:
            return (
                f"invalid field {field}: {value!r} is not a rung of the single levels-of-done "
                "ladder (fail-closed)"
            )

    result = a.get("observed_live_result")
    if not isinstance(result, dict):
        return "invalid field observed_live_result: must be an object"
    if not _nonempty_str(result.get("status")):
        return "invalid field observed_live_result.status: must be a non-empty string"
    if not _nonempty_str(result.get("summary")):
        return "invalid field observed_live_result.summary: must be a non-empty string"
    if _parse_iso(result.get("observed_at")) is None:
        return "invalid field observed_live_result.observed_at: must be a timezone-qualified ISO-8601 timestamp"
    evidence = result.get("evidence")
    if not _nonempty_str(evidence) or _unsafe_rel_path(evidence):
        return "invalid field observed_live_result.evidence: must be a safe repository-relative path"
    if not isinstance(result.get("evidence_sha256"), str) or not _DIGEST.match(result["evidence_sha256"]):
        return "invalid field observed_live_result.evidence_sha256: must be a sha256:<hex> digest"

    host = a.get("host")
    if not isinstance(host, dict):
        return "invalid field host: must be an object"
    for field in ("identity", "platform"):
        if not _nonempty_str(host.get(field)):
            return f"invalid field host.{field}: must be a non-empty string"
    for field in ("harness", "harness_version"):
        if field in host and host[field] is not None and not isinstance(host[field], str):
            return f"invalid field host.{field}: must be a string when present"

    deps = a.get("dependencies")
    if not isinstance(deps, list):
        return "invalid field dependencies: must be a list"
    for dep in deps:
        if not isinstance(dep, dict) or not _nonempty_str(dep.get("name")):
            return "invalid field dependencies[]: each entry must be an object with a non-empty name"
        if not isinstance(dep.get("sha256"), str) or not _DIGEST.match(dep["sha256"]):
            return f"invalid field dependencies[]: entry {dep.get('name')!r} needs a sha256:<hex> fingerprint"
        if "path" in dep and dep["path"] is not None:
            if _unsafe_rel_path(dep["path"]):
                return f"invalid field dependencies[]: unsafe path for entry {dep['name']!r}"
            if dep.get("unverifiable_at_verify") is True:
                return (
                    f"invalid field dependencies[]: entry {dep['name']!r} declares a path (re-hashable "
                    "at verification) yet is marked unverifiable_at_verify (contradictory)"
                )
        elif dep.get("unverifiable_at_verify") is not True:
            # LC1.15 D6: fail-closed over a fingerprint nothing can re-hash.
            return (
                f"invalid field dependencies[]: pathless entry {dep['name']!r} is not marked "
                "unverifiable_at_verify (a fingerprint with no path cannot be re-hashed at "
                "verification; the signer must say so explicitly)"
            )

    auto = a.get("auto_trigger")
    if not isinstance(auto, dict):
        return "invalid field auto_trigger: must be an object"
    if not isinstance(auto.get("required"), bool):
        return "invalid field auto_trigger.required: must be true or false"
    proof = auto.get("proof")
    if proof is not None:
        if not isinstance(proof, dict):
            return "invalid field auto_trigger.proof: must be an object or null"
        for field in ("trigger", "evidence"):
            if not _nonempty_str(proof.get(field)):
                return f"invalid field auto_trigger.proof.{field}: must be a non-empty string"
        if _parse_iso(proof.get("observed_at")) is None:
            return "invalid field auto_trigger.proof.observed_at: must be a timezone-qualified ISO-8601 timestamp"

    digest = a.get("attestation_digest")
    if not isinstance(digest, str) or not _DIGEST.match(digest):
        return "invalid field attestation_digest: must be a sha256:<hex> digest"
    attestation_id = a.get("attestation_id")
    if not isinstance(attestation_id, str) or not _ATTESTATION_ID.match(attestation_id):
        return "invalid field attestation_id: must be latt-<20 hex>"

    signature = a.get("signature")
    if not isinstance(signature, dict):
        return "invalid field signature: must be an object"
    if signature.get("algorithm") != SIGNATURE_ALGORITHM:
        return f"invalid field signature.algorithm: only {SIGNATURE_ALGORITHM!r} is accepted"
    if not isinstance(signature.get("key_id"), str) or not _KEY_ID.match(signature["key_id"]):
        return "invalid field signature.key_id: must be ed25519:<64 hex>"
    value = signature.get("value")
    if not isinstance(value, str) or not _HEX128.match(value):
        return "invalid field signature.value: must be the 128-hex encoding of a 64-byte ed25519 signature"
    return None


def _signature_valid(anchor: dict, signature: dict, signed: bytes) -> tuple[bool, str]:
    ed25519, serialization = _crypto()
    key_id = signature["key_id"]
    registered = next(
        (k for k in anchor.get("keys", []) if isinstance(k, dict) and k.get("key_id") == key_id and k.get("status") == "active"),
        None,
    )
    if registered is None:
        return False, f"signature key not registered in the trust anchor (key_id={key_id})"
    try:
        public_key = serialization.load_pem_public_key(registered["public_key"].encode("ascii"))
        if not isinstance(public_key, ed25519.Ed25519PublicKey):
            return False, "trust anchor key is not an Ed25519 public key"
        spki = public_key.public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    except Exception:
        return False, "trust anchor contains unreadable public key material"
    if _key_id_from_spki(spki) != key_id:
        return False, "trust anchor key_id does not match its registered public key (anchor tampered)"
    try:
        public_key.verify(bytes.fromhex(signature["value"]), signed)
    except Exception:
        return False, "signature verification failed (forged, tampered, or signed by an unregistered key)"
    return True, ""


def _repo_binding_reason(root: Path, attestation: dict[str, Any]) -> str | None:
    commit_sha = attestation["commit_sha"].lower()
    tree_sha = attestation["tree_sha"].lower()
    rc, _, err = _git(root, "rev-parse", "--verify", f"{commit_sha}^{{commit}}")
    if rc != 0:
        return f"commit SHA {commit_sha[:12]} is not a commit in this repository ({err})"
    rc, head, err = _git(root, "rev-parse", "--verify", "HEAD^{commit}")
    if rc != 0 or not head:
        return f"repository HEAD has no commit to compare against ({err})"
    rc, _, err = _git(root, "merge-base", "--is-ancestor", commit_sha, head)
    if rc != 0:
        if rc == 1:
            return f"commit SHA {commit_sha[:12]} is not reachable from HEAD (attestation binds a different branch or state)"
        return f"commit ancestry could not be established ({err})"
    rc, actual_tree, err = _git(root, "rev-parse", f"{commit_sha}^{{tree}}")
    if rc != 0 or not actual_tree:
        return f"tree of commit {commit_sha[:12]} could not be resolved ({err})"
    if tree_sha != actual_tree.lower():
        return (
            f"tree SHA {tree_sha[:12]} does not match commit {commit_sha[:12]} "
            f"(actual tree {actual_tree[:12]})"
        )
    return None


def _activation_reason(root: Path, attestation: dict[str, Any]) -> str | None:
    activation = attestation["activation"]
    entries = activation["bound_paths"]
    if activation["fingerprint"] != _fingerprint(entries):
        return "activation fingerprint does not match its bound paths (tampered activation block)"
    for entry in entries:
        target = _safe_join(root, entry["path"])
        if target is None or not target.is_file():
            return f"stale activation/configuration: bound path {entry['path']} is missing"
        actual = file_sha256(target)
        if actual != entry["sha256"]:
            return (
                f"stale activation/configuration: {entry['path']} changed since signing "
                f"(expected {entry['sha256']}, observed {actual})"
            )
    return None


def _dependencies_reason(root: Path, attestation: dict[str, Any]) -> str | None:
    for dep in attestation["dependencies"]:
        rel = dep.get("path")
        if not _nonempty_str(rel):
            continue  # no path => nothing live to re-check; fingerprint still signed
        target = _safe_join(root, rel)
        if target is None or not target.is_file():
            return f"stale dependency fingerprint: {dep['name']} path {rel} is missing"
        actual = file_sha256(target)
        if actual != dep["sha256"]:
            return (
                f"stale dependency fingerprint: {dep['name']} ({rel}) changed since signing "
                f"(expected {dep['sha256']}, observed {actual})"
            )
    return None


def _evidence_reason(root: Path, attestation: dict[str, Any]) -> str | None:
    result = attestation["observed_live_result"]
    target = _safe_join(root, result["evidence"])
    if target is None or not target.is_file():
        return f"live evidence missing: {result['evidence']}"
    actual = file_sha256(target)
    if actual != result["evidence_sha256"]:
        return f"live evidence stale: {result['evidence']} changed since signing (expected {result['evidence_sha256']}, observed {actual})"
    return None


def _auto_trigger_reason(attestation: dict[str, Any], now: float | None = None) -> str | None:
    auto = attestation["auto_trigger"]
    proof = auto.get("proof")
    if auto["required"] and not isinstance(proof, dict):
        return "auto-trigger is required but no proof occurred (auto_trigger.proof is null)"
    if isinstance(proof, dict):
        probe_time = _parse_iso(proof.get("observed_at"))
        if probe_time is not None:
            moment = time.time() if now is None else float(now)
            if probe_time > moment + CLOCK_SKEW_SECONDS:
                return "auto-trigger proof observed_at is in the future (backdated proof)"
    return None


# ---------------------------------------------------------------------------
# Live-path verification of the integration entry point (LC1.15 F1:
# implemented-but-unwired must never verify)
# ---------------------------------------------------------------------------

def _looks_pathish(path: str) -> bool:
    """True when *path* names a repository file rather than a wiring token."""
    return "/" in path or "\\" in path or path.endswith(_CODE_SUFFIXES)


def _looks_dotted_module(path: str) -> bool:
    """True for a dotted Python-module form (``tools.cosmos_obligations``)."""
    if "." not in path or path.startswith(".") or path.endswith("."):
        return False
    return all(_ID_SEGMENT.match(part) for part in path.split("."))


def _split_entry_point(entry: str) -> tuple[str, str | None]:
    """``<file-or-module>:<symbol>`` -> ``(file-or-module, symbol)``.

    Anything else (hook names, wiring tokens, console-script ids) comes back
    whole with ``symbol=None`` and is resolved as wiring, not as a file.
    """
    normalized = entry.strip().replace("\\", "/")
    if ":" in normalized:
        left, _, right = normalized.partition(":")
        left, right = left.strip(), right.strip()
        if right and ":" not in right and "/" not in right and (
            _looks_pathish(left) or _looks_dotted_module(left)
        ):
            return left, right
    return normalized, None


def _head_file_kind(root: Path, rel: str) -> str:
    """``"file"`` / ``"dir"`` / ``"missing"`` for *rel* committed at HEAD.

    Fail-closed: any git failure resolves to ``"missing"`` (the caller can
    only ever reach "exists at HEAD" through a positive blob answer).
    """
    rc, out, _ = _git(root, "ls-tree", "HEAD", "--", rel)
    if rc != 0 or not out:
        return "missing"
    mode = out.split(None, 1)[0]
    return "dir" if mode == "040000" else "file"


def _entry_point_reason(root: Path, attestation: dict[str, Any]) -> str | None:
    """The declared integration entry point must be provably on the live path.

    Resolution (LC1.15 F1, fail-closed, all against HEAD — the live state):

    * **file form** (``path.py[:symbol]``): the file must be committed at
      HEAD, define ``symbol`` when one is claimed, and be part of the
      activation binding — an unrelated ``bound_paths`` set cannot launder a
      controller that was never wired in;
    * **module form** (``pkg.mod:fn``): resolved to ``pkg/mod.py`` as above;
    * **wiring form** (hook name, config token): an activation-bound file
      *committed at HEAD* must reference the token (or be the hook itself) —
      the binding then also re-hashes that wiring live.
    """
    report = str(attestation["integration_entry_point"]).strip()
    bound = {
        str(entry.get("path", "")).replace("\\", "/")
        for entry in attestation["activation"]["bound_paths"]
        if isinstance(entry, dict)
    }
    file_part, symbol = _split_entry_point(report)

    resolved: str | None = None
    path_named = False
    if _looks_pathish(file_part):
        path_named = True
        if _unsafe_rel_path(file_part):
            return f"integration entry point {report!r} is absolute, traversing, or outside the repository"
        if _head_file_kind(root, file_part) == "file":
            resolved = file_part
    elif _looks_dotted_module(file_part):
        candidate = file_part.replace(".", "/") + ".py"
        if not _unsafe_rel_path(candidate) and _head_file_kind(root, candidate) == "file":
            resolved = candidate

    if resolved is not None:
        if symbol:
            rc, content, _ = _git(root, "show", f"HEAD:{resolved}")
            if rc != 0 or not re.search(rf"(?<![\w-]){re.escape(symbol)}(?![\w-])", content):
                return (
                    f"integration entry point {report!r}: file {resolved!r} at HEAD does not "
                    f"define symbol {symbol!r} (not wired onto the live path)"
                )
        if resolved not in bound:
            return (
                f"integration entry point {report!r} is not part of the activation binding "
                "(unwired: the entry-point file is never re-hashed on the live path)"
            )
        return None

    if path_named:
        return (
            f"integration entry point {report!r}: no file {file_part!r} at HEAD "
            "(claimed live path does not exist in the repository)"
        )

    # Hook/config-wiring form: a committed, activation-bound file at HEAD must
    # reference the token (or literally be it, e.g. .githooks/post-commit).
    for rel in sorted(bound):
        if not rel or _unsafe_rel_path(rel):
            continue  # unsafe bindings are already denied by structure/activation
        rc, content, _ = _git(root, "show", f"HEAD:{rel}")
        if rc != 0:
            continue  # an uncommitted bound file cannot be committed wiring
        if file_part in content or PurePosixPath(rel).name == file_part:
            return None
    return (
        f"integration entry point {report!r} is not on the live path: no activation-bound "
        "file at HEAD references it (hook/config wiring not committed)"
    )


# ---------------------------------------------------------------------------
# Registered probe identity + probe-attributed evidence (LC1.15 F3: a probe
# that only proves a rendered file exists must never verify)
# ---------------------------------------------------------------------------

def _probe_declarations(root: Path, identity: str) -> list[dict[str, str]]:
    """Committed probe declarations at HEAD that name *identity*.

    A probe declaration is a committed JSON file (outside the attestation
    store, so a signed attestation can never register its own probe) whose
    top-level ``probe``/``probe_identity`` field names this identity, optionally
    pinning a version.  ``git grep`` failure yields no declarations
    (fail-closed: unresolvable means unregistered).
    """
    rc, out, _ = _git(root, "grep", "-F", "-l", "-e", identity, "HEAD", "--", "*.json")
    if rc not in (0, 1):  # git error: nothing could be established
        return []
    declarations: list[dict[str, str]] = []
    for line in out.splitlines():
        rel = line.strip()
        if rel.startswith("HEAD:"):
            rel = rel[len("HEAD:"):]
        if not rel or rel.startswith(_ATTESTATION_PREFIX):
            continue
        rc2, blob, _ = _git(root, "show", f"HEAD:{rel}")
        if rc2 != 0:
            continue
        try:
            data = json.loads(blob)
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        for key in _DECLARATION_KEYS:
            decl = data.get(key)
            if isinstance(decl, str):
                if decl.strip() == identity:
                    declarations.append({"identity": identity, "source": rel})
            elif isinstance(decl, dict) and _nonempty_str(decl.get("identity")) and decl["identity"].strip() == identity:
                entry: dict[str, str] = {"identity": identity, "source": rel}
                if _nonempty_str(decl.get("version")):
                    entry["version"] = decl["version"].strip()
                declarations.append(entry)
    return declarations


def _probe_reason(root: Path, attestation: dict[str, Any], anchor: dict[str, Any]) -> str | None:
    """Resolve the declared probe against real sources and attribute the evidence.

    Registration sources (LC1.15 F3, all committed at HEAD): the K1 completion
    contract's declared probe for the capability, the trust anchor's committed
    ``registered_probes`` registry, and committed probe declarations anywhere
    in the repository.  An identity resolvable by none of them is unknown and
    denies.  Any source that pins a version must match.  Then the evidence file
    itself must be a machine-readable probe result attributed to THIS probe
    with a PASS verdict — file existence alone can never satisfy
    ``observed_live_result``.
    """
    probe = attestation["probe"]
    identity = str(probe["identity"]).strip()
    version = str(probe["version"]).strip()
    sources: list[tuple[str | None, str]] = []  # (pinned version or None, description)

    # (1) K1 completion contract's declared probe for this capability (when present).
    lod = _lod()
    if lod is not None:
        try:
            contract = lod.completion_requirements(attestation["capability_id"])
        except Exception:
            contract = None
        if isinstance(contract, dict):
            for key in ("probe", "live_probe", "expected_probe"):
                decl = contract.get(key)
                if decl is None:
                    continue
                if isinstance(decl, str) and decl.strip():
                    if decl.strip() != identity:
                        return (
                            f"probe {identity!r} does not match the probe declared by the completion "
                            f"contract for capability {attestation['capability_id']!r} ({decl.strip()!r})"
                        )
                    sources.append((None, "the completion contract"))
                elif isinstance(decl, dict) and _nonempty_str(decl.get("identity")):
                    if decl["identity"].strip() != identity:
                        return (
                            f"probe {identity!r} does not match the probe declared by the completion "
                            f"contract for capability {attestation['capability_id']!r} "
                            f"({decl['identity'].strip()!r})"
                        )
                    pin = decl.get("version")
                    sources.append((pin.strip() if _nonempty_str(pin) else None, "the completion contract"))

    # (2) the committed probe registry in the trust anchor.
    registered = anchor.get("registered_probes")
    for entry in registered if isinstance(registered, list) else []:
        if isinstance(entry, dict) and _nonempty_str(entry.get("identity")) and entry["identity"].strip() == identity:
            pin = entry.get("version")
            sources.append((pin.strip() if _nonempty_str(pin) else None, "the trust anchor's registered_probes"))

    # (3) committed probe declarations at HEAD.
    for decl in _probe_declarations(root, identity):
        sources.append((decl.get("version"), f"committed probe declaration {decl['source']}"))

    if not sources:
        return (
            f"probe identity {identity!r} is not a registered probe (unresolvable: not declared by the "
            "completion contract, the trust anchor's registered_probes, or any committed probe "
            "declaration at HEAD); fail-closed"
        )
    for pin, where in sources:
        if pin is not None and pin != version:
            return (
                f"probe {identity!r} version {version!r} does not match the version pinned by "
                f"{where} ({pin!r})"
            )

    # Evidence attribution: existence + sha256 can never suffice.
    rel = str(attestation["observed_live_result"]["evidence"])
    target = _safe_join(root, rel)
    if target is None or not target.is_file():
        return f"live evidence missing: {rel}"
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        data = None
    if not isinstance(data, dict):
        return (
            f"live evidence {rel} is not a machine-readable probe result (a probe-attributed JSON "
            "result is required; file existence alone cannot satisfy observed_live_result)"
        )
    decl = data.get("probe")
    if decl is None:
        decl = data.get("probe_identity")
    found_id: str | None = None
    found_version: str | None = None
    if isinstance(decl, str):
        found_id = decl.strip()
    elif isinstance(decl, dict) and _nonempty_str(decl.get("identity")):
        found_id = decl["identity"].strip()
        if _nonempty_str(decl.get("version")):
            found_version = decl["version"].strip()
    if found_id != identity:
        return (
            f"live evidence {rel} is not attributed to probe {identity!r} (evidence declares probe "
            f"{found_id!r}); file existence alone cannot satisfy observed_live_result"
        )
    if found_version is not None and found_version != version:
        return (
            f"live evidence {rel} attributes probe {identity!r} version {found_version!r}, "
            f"not the attested {version!r}"
        )
    verdict = data.get("status")
    if verdict is None:
        verdict = data.get("result")
    if verdict is None:
        return (
            f"live evidence {rel} carries no probe verdict (status/result); file existence alone "
            "cannot satisfy observed_live_result"
        )
    if str(verdict).strip().upper() != "PASS":
        return f"live evidence {rel} reports verdict {verdict!r} for probe {identity!r} (not PASS)"
    return None


def verify_attestation(root: Path | str, attestation: dict[str, Any]) -> tuple[bool, str]:
    """Verify a live attestation against the kernel trust anchor and live state.

    Returns ``(True, reason)`` only when every binding holds: schema, required
    fields, shape, digest, id, committed trust anchor, Ed25519 signature,
    freshness/TTL, exact commit/tree reachable from HEAD, live configuration
    fingerprint, an integration entry point that exists at HEAD and is on the
    live path (activation-bound file or committed wiring reference), live
    dependency fingerprints (pathless entries must be marked
    ``unverifiable_at_verify``), live probe evidence attributed to a
    registered probe identity with a PASS verdict, auto-trigger proof, an
    observed PASS result, and — when present — an evidence level that spells a
    rung of the single levels-of-done ladder.

    Fail-closed by construction: any failure — including unexpected internal
    errors — returns ``(False, <reason>)`` and never raises past the caller.
    Callers must treat ``False`` as CERTIFICATION DENIED, never as an error to
    work around.
    """
    try:
        return _verify(root, attestation)
    except Exception as exc:  # noqa: BLE001 - the kernel must deny, never crash
        return False, f"live attestation verification error ({type(exc).__name__}: {exc})"


def _verify(root: Path | str, attestation: dict[str, Any]) -> tuple[bool, str]:
    root = Path(root)
    if not isinstance(attestation, dict):
        return False, "attestation payload is not a JSON object"
    if attestation.get("schema") != SCHEMA:
        return False, f"unexpected schema: {attestation.get('schema')!r} (expected {SCHEMA!r})"
    for field in _REQUIRED:
        if field not in attestation:
            return False, f"missing required field: {field}"
    for field in ("attestation_id", "attestation_digest", "signature"):
        if field not in attestation:
            return False, f"missing required field: {field}"

    structure = _structure_reason(attestation)
    if structure is not None:
        return False, structure

    core = _core(attestation)
    expected_digest = digest_value(core)
    if attestation["attestation_digest"] != expected_digest:
        return False, "attestation digest mismatch (tampered or forged payload)"
    expected_id = "latt-" + expected_digest[len("sha256:"):len("sha256:") + 20]
    if attestation["attestation_id"] != expected_id:
        return False, "attestation id mismatch (tampered or forged payload)"

    anchor = load_trust_anchor(root)
    if not anchor.get("activated"):
        return False, f"trust anchor is not active (status={anchor.get('status')!r})"
    anchor_reason = _anchor_trust_reason(root)
    if anchor_reason is not None:
        return False, anchor_reason

    signed = canonical_json({**core, "attestation_id": attestation["attestation_id"],
                             "attestation_digest": attestation["attestation_digest"]})
    signature_ok, signature_reason = _signature_valid(anchor, attestation["signature"], signed)
    if not signature_ok:
        return False, signature_reason

    fresh_reason = _freshness_reason(attestation)
    if fresh_reason is not None:
        return False, f"attestation is not fresh: {fresh_reason}"
    policy = anchor.get("policy") if isinstance(anchor.get("policy"), dict) else {}
    ttl = attestation["ttl_seconds"]
    min_ttl = policy.get("min_ttl_seconds")
    max_ttl = policy.get("max_ttl_seconds")
    if isinstance(min_ttl, int) and ttl < min_ttl:
        return False, f"ttl_seconds {ttl} below trust anchor policy minimum {min_ttl}"
    if isinstance(max_ttl, int) and ttl > max_ttl:
        return False, f"ttl_seconds {ttl} above trust anchor policy maximum {max_ttl}"

    repo_reason = _repo_binding_reason(root, attestation)
    if repo_reason is not None:
        return False, repo_reason
    activation_reason = _activation_reason(root, attestation)
    if activation_reason is not None:
        return False, activation_reason
    entry_reason = _entry_point_reason(root, attestation)
    if entry_reason is not None:
        return False, entry_reason
    dependency_reason = _dependencies_reason(root, attestation)
    if dependency_reason is not None:
        return False, dependency_reason
    evidence_reason = _evidence_reason(root, attestation)
    if evidence_reason is not None:
        return False, evidence_reason
    probe_reason = _probe_reason(root, attestation, anchor)
    if probe_reason is not None:
        return False, probe_reason
    auto_reason = _auto_trigger_reason(attestation)
    if auto_reason is not None:
        return False, auto_reason

    status = attestation["observed_live_result"]["status"]
    if status not in LIVE_PASS_STATUSES:
        return False, f"observed live result is not PASS (status={status!r})"

    return True, (
        f"live attestation verified: capability={attestation['capability_id']} "
        f"obligation={attestation['obligation_id']} "
        f"commit={attestation['commit_sha'][:12]} tree={attestation['tree_sha'][:12]}"
    )
