"""LC1.30 - cloud coding environments adapter family (``cloud-coding``).

Six cloud/remote coding environments from ``catalogs/adapters.json``:
cursor-server, github-codespaces, gitpod, replit-agent, swe-bench, openhands.

Seam contract (the coordinator integrates this module with the central
adapter file; this module never edits it):

    FAMILY -> str
    ADAPTERS -> the six catalog ids (a subset of the 57, never a replacement)
    detect(adapter_id, root)    -> {"status": installed|absent|unknown, "method", "evidence"}
    activate(adapter_id, root)  -> {"action": installed|repaired|noop, "native_paths", "safe"}
    bind(adapter_id, root)      -> {"bound": bool, "binding": {...}}
    probe(adapter_id, root)     -> {"consumed": bool|None, "surface", "evidence"}
    lifecycle(adapter_id, root, event) -> dict  (restart|upgrade|rebind|host_installed|host_removed)
    health(adapter_id, root)    -> {"regression": bool, "detail": str}

Operating model: DETECT -> INSTALL/REPAIR -> LIVE PROBE -> CONTINUOUS RECHECK.

Honesty rules baked into this module (LC1.30 / DEC-2026-0927-01):

* Only a *detected* environment activates. Absent and unknown detections are
  never written to ("no unconditional doorway writes"): these hosts are
  remote/container/cloud, so their config surfaces present in the repo (or
  their live environment indicators) are the detection authority.
* ``unknown`` can NEVER become supported: an indeterminate inspection fails
  closed - activation refuses, health reports a regression, probe reports
  ``consumed: None``.
* File existence is not consumption. The LIVE PROBE reports ``consumed: True``
  only when the host is observably live in this process AND the doorway file
  it reads is healthy AND a fresh host-attributed consumption receipt exists.
  Receipts are v2-strict: they must name the ``consumer`` that performed the
  load and bind ``doorway_sha256`` to the exact bytes consumed - a doorway
  edited after consumption invalidates the receipt. Otherwise the probe
  reports ``consumed: None`` (cannot prove) or ``False`` (live host, doorway
  missing). No probe ever simulates a cloud host, and no probe performs
  network I/O; an unreachable host fails closed to ``None``. This module
  never writes receipts itself (it is receipt-READ-ONLY), so a probe can
  never self-attest consumption.
* Activation is idempotent, never destructive: a foreign or unreadable file
  at the native target path is refused with a reason, not overwritten, and
  ``health`` flags the conflict until an operator repairs it.
* This module never certifies: no certification call of any kind, and no
  write to the obligation ledger. Health is a regression probe, not a
  certificate.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
from tools import cosmos_proc as subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

FAMILY = "cloud-coding"
ADAPTERS: list[str] = [
    "cursor-server",
    "github-codespaces",
    "gitpod",
    "replit-agent",
    "swe-bench",
    "openhands",
]

WORK_UNIT = "LC1.30"
PLAN_PATH = "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md"
LIFECYCLE_EVENTS: tuple[str, ...] = (
    "restart",
    "upgrade",
    "rebind",
    "host_installed",
    "host_removed",
)

RECEIPT_DIR = Path(".cosmos") / "adapter-receipts"
RECEIPT_TTL_SECONDS = 24 * 60 * 60
RECEIPT_CLOCK_SKEW_SECONDS = 60

# Keys the central renderer writes for JSON-style targets (cursor-server).
# Foreign keys at the target path mean user data - activation refuses.
JSON_ALLOWED_KEYS = {"version", "environment_id", "environment_kind", "docs", "brief"}
JSON_REQUIRED_KEYS = {"environment_id"}


# ---------------------------------------------------------------------------
# Detection specifications
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DetectionSpec:
    """Declarative, deterministic detection inputs for one cloud host.

    Every field names a *real* surface: live environment indicators, repo
    config files/dirs the host itself reads, home-directory markers the host
    installs, or machine-installed packages/binaries. Nothing here is
    aspirational: a tier either matches concrete evidence on disk/in the
    environment or it does not.
    """

    env_vars: tuple[str, ...] = ()          # exact env var names (value must be truthy)
    env_prefixes: tuple[str, ...] = ()      # env var name prefixes (value must be truthy)
    config_files: tuple[str, ...] = ()      # repo-relative files the host reads (never our target)
    config_dirs: tuple[str, ...] = ()       # repo-relative dirs whose own content counts
    home_markers: tuple[str, ...] = ()      # paths relative to the user home directory
    python_modules: tuple[str, ...] = ()    # importable packages on this machine
    binaries: tuple[str, ...] = ()          # console entry points on PATH
    exclude_targets: tuple[str, ...] = field(default=())  # filled from the central adapter registry


SPECS: dict[str, DetectionSpec] = {
    "cursor-server": DetectionSpec(
        env_prefixes=("CURSOR_",),
        config_dirs=(".cursor",),
        home_markers=(".cursor-server",),
        binaries=("cursor-agent",),
    ),
    "github-codespaces": DetectionSpec(
        env_vars=("CODESPACES",),
        env_prefixes=("CODESPACES_",),
        config_files=(".devcontainer/devcontainer.json", ".devcontainer.json"),
        config_dirs=(".devcontainer",),
    ),
    "gitpod": DetectionSpec(
        env_prefixes=("GITPOD_",),
        config_files=(".gitpod.yml", ".gitpod.Dockerfile"),
    ),
    "replit-agent": DetectionSpec(
        env_vars=("REPL_ID", "REPL_SLUG"),
        env_prefixes=("REPLIT_",),
        config_files=(".replit", "replit.nix"),
        config_dirs=(".replit",),
    ),
    "swe-bench": DetectionSpec(
        env_prefixes=("SWE_BENCH", "SWEBENCH"),
        python_modules=("swebench",),
        binaries=("swebench",),
    ),
    "openhands": DetectionSpec(
        env_prefixes=("OPENHANDS",),
        config_dirs=(".openhands",),
        home_markers=(".openhands",),
        python_modules=("openhands",),
        binaries=("openhands",),
    ),
}

ENV_TIER_ORDER: tuple[str, ...] = ("env", "config", "home", "machine")

_FALSY_ENV_VALUES = {"", "0", "false", "no", "off"}


def _require(adapter_id: str) -> None:
    if adapter_id not in ADAPTERS:
        raise KeyError(
            f"adapter {adapter_id!r} is not a member of the {FAMILY!r} family; "
            f"members: {', '.join(ADAPTERS)}"
        )


def _central():
    """Lazy import so a future central-to-family import cannot cycle."""
    from tools import cosmos_project_adapters as central

    return central


def _target_rel(adapter_id: str) -> str:
    return _central().get_adapter(adapter_id).target


def _home_dir() -> Path:
    """Isolated so fixtures can redirect the home-tier inspection."""
    return Path.home()


def _truthy_env(value: str) -> bool:
    return str(value).strip().lower() not in _FALSY_ENV_VALUES


def _env_indicators(adapter_id: str, environ: "os._Environ[str]") -> list[str]:
    spec = SPECS[adapter_id]
    matched: list[str] = []
    for key in sorted(environ):
        if not _truthy_env(environ[key]):
            continue
        if key in spec.env_vars or any(key.startswith(p) for p in spec.env_prefixes):
            matched.append(f"env:{key}")
    return matched


def _config_indicators(adapter_id: str, root: Path) -> list[str]:
    spec = SPECS[adapter_id]
    target = Path(_target_rel(adapter_id))
    matched: list[str] = []
    for rel in spec.config_files:
        path = root / rel
        if path.is_file():
            matched.append(f"config:{rel}")
    for rel in spec.config_dirs:
        directory = root / rel
        if not directory.is_dir():
            continue
        # The doorway this family writes must never count as detection
        # evidence for its own host (self-fulfilling detection).
        foreign = sorted(
            entry.name
            for entry in directory.iterdir()
            if Path(rel) / entry.name != target
        )
        if foreign:
            matched.append(f"config:{rel}/")
    return matched


def _home_indicators(adapter_id: str, home: Path) -> list[str]:
    spec = SPECS[adapter_id]
    return [f"home:~/{marker}" for marker in spec.home_markers if (home / marker).exists()]


def _machine_indicators(adapter_id: str) -> list[str]:
    spec = SPECS[adapter_id]
    matched: list[str] = []
    for module in spec.python_modules:
        # find_spec raising (broken install metadata) propagates: the
        # inspection genuinely failed, so detection must fail closed.
        if importlib.util.find_spec(module) is not None:
            matched.append(f"python:{module}")
    for binary in spec.binaries:
        if shutil.which(binary):
            matched.append(f"binary:{binary}")
    return matched


# ---------------------------------------------------------------------------
# DETECT
# ---------------------------------------------------------------------------


def detect(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Deterministic installed/absent/unknown for one cloud host.

    Positive evidence in any tier wins. ``unknown`` is reported only when a
    tier inspection genuinely failed AND no tier produced positive evidence -
    and unknown can never be treated as supported downstream.
    """
    _require(adapter_id)
    root = Path(root)
    evidence: dict[str, Any] = {
        "root": str(root),
        "tiers": {},
        "errors": [],
    }
    tiers: list[tuple[str, Callable[[], list[str]]]] = [
        ("env", lambda: _env_indicators(adapter_id, os.environ)),
        ("config", lambda: _config_indicators(adapter_id, root)),
        ("home", lambda: _home_indicators(adapter_id, _home_dir())),
        ("machine", lambda: _machine_indicators(adapter_id)),
    ]
    first_error: str | None = None
    for name, check in tiers:
        try:
            hits = check()
        except Exception as exc:  # noqa: BLE001 - fail closed, never crash a seam call
            evidence["tiers"][name] = None
            evidence["errors"].append(f"{name}: {type(exc).__name__}: {exc}")
            if first_error is None:
                first_error = name
            continue
        evidence["tiers"][name] = hits

    positive = [name for name, _ in tiers if evidence["tiers"].get(name)]
    if positive:
        winner = positive[0]
        status = "installed"
        method = evidence["tiers"][winner][0]
    elif first_error is not None:
        status = "unknown"
        method = f"error:{first_error}"
    else:
        status = "absent"
        method = "none"
    evidence["positive_tiers"] = positive
    return {"status": status, "method": method, "evidence": evidence}


# ---------------------------------------------------------------------------
# Doorway state inspection (read-only)
# ---------------------------------------------------------------------------


def _snapshot(root: Path, adapter_id: str) -> dict[str, Any]:
    """Whether the native doorway file exists and is a healthy Cosmos block."""
    adapter = _central().get_adapter(adapter_id)
    target = root / adapter.target
    if not target.exists():
        return {"exists": False, "healthy": False, "reason": "missing", "path": adapter.target}
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        return {"exists": True, "healthy": False, "reason": f"unreadable: {exc}", "path": adapter.target}
    if adapter.style == "json":
        try:
            data = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return {"exists": True, "healthy": False, "reason": "unparsable json", "path": adapter.target}
        if not isinstance(data, dict):
            return {"exists": True, "healthy": False, "reason": "json is not an object", "path": adapter.target}
        if not JSON_REQUIRED_KEYS.issubset(data):
            return {"exists": True, "healthy": False, "reason": "foreign json (no cosmos keys)", "path": adapter.target}
        foreign = sorted(set(data) - JSON_ALLOWED_KEYS)
        if foreign:
            return {"exists": True, "healthy": False, "reason": f"foreign keys: {', '.join(foreign)}", "path": adapter.target}
        return {"exists": True, "healthy": True, "reason": "ok", "path": adapter.target}
    start, end = adapter.start_marker, adapter.end_marker
    has_start, has_end = start in text, end in text
    if has_start and has_end and text.index(start) < text.index(end):
        return {"exists": True, "healthy": True, "reason": "ok", "path": adapter.target}
    if has_start != has_end:
        return {"exists": True, "healthy": False, "reason": "incomplete block (one marker)", "path": adapter.target}
    return {"exists": True, "healthy": False, "reason": "missing cosmos block", "path": adapter.target}


def _world_bound(root: Path) -> bool:
    from tools.cosmos_door_common import MANIFEST_NAME

    return (root / MANIFEST_NAME).is_file()


# ---------------------------------------------------------------------------
# INSTALL/REPAIR
# ---------------------------------------------------------------------------


def _unbound_shape(adapter_id: str, root: Path) -> dict[str, Any]:
    detection = detect(adapter_id, root)
    return {
        "action": "noop",
        "native_paths": [],
        "safe": True,
        "reason": (
            "Cosmos world unbound at root (no cosmos.environment.json); "
            "activation refused - no unconditional doorway writes"
        ),
        "target": _target_rel(adapter_id),
        "world_bound": False,
        "detection": detection,
    }


def _refused_shape(adapter_id: str, root: Path, reason: str) -> dict[str, Any]:
    detection = detect(adapter_id, root)
    return {
        "action": "noop",
        "native_paths": [],
        "safe": True,
        "reason": reason,
        "target": _target_rel(adapter_id),
        "world_bound": True,
        "detection": detection,
    }


def _project_canonical(
    canonical: dict[str, Any], adapter_id: str, root: Path
) -> dict[str, Any]:
    """Project the canonical engine result to the legacy cloud-coding shapes
    (absent / refused / BR-3 D13 / success), reproducing every legacy reason
    string exactly."""
    det = canonical["detection"]
    target_rel = _target_rel(adapter_id)
    code = canonical["reason_code"]
    if code == "host_not_detected":
        return {
            "action": "noop",
            "native_paths": [],
            "safe": True,
            "reason": (
                f"environment not detected ({det['status']}); only detected "
                "environments activate - no doorway write"
            ),
            "target": target_rel,
            "detection": det,
        }
    if code in ("read_surface_not_established", "refused"):
        return {
            "action": "noop",
            "native_paths": [],
            "safe": True,
            "reason": canonical["reason"],
            "target": target_rel,
            "world_bound": True,
            "detection": det,
        }
    # success (installed / repaired / noop)
    result = {
        "action": canonical["action"],
        "native_paths": canonical["native_paths"],
        "safe": canonical["safe"],
        "target": target_rel,
        "world_bound": True,
        "detection": det,
    }
    if canonical["reason"]:
        result["reason"] = canonical["reason"]
    return result


def activate(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """P0-02 forwarding wrapper over the canonical activation engine.

    Delegates to ``tools.cosmos_project_adapters.activate_adapter`` (the single
    authoritative production entrypoint) and projects its canonical result to
    the legacy ``{action, native_paths, safe, target, world_bound, detection,
    reason}`` shapes — reproducing every legacy reason string for parity.

    * absent/unknown -> legacy ``environment not detected (...)`` noop.
    * installed BR-3 (openhands, swe-bench) -> canonical zero-write
      ``NOT_ESTABLISHED`` noop (EXPLICIT_P0_02_AUTHORIZED_DELTA / R6 D.13).
    * unbound world / central refusal -> legacy ``unbound`` / ``refused`` noop.
    * installed BR-1/BR-2 -> doorway written through the central BR primitives,
      classified installed/repaired/noop exactly as before.
    """
    _require(adapter_id)
    root = Path(root)
    try:
        canonical = _central().activate_adapter(adapter_id, root)
    except FileNotFoundError as exc:
        if not _world_bound(root):
            return _unbound_shape(adapter_id, root)
        return _refused_shape(
            adapter_id,
            root,
            "activation refused without destructive overwrite: "
            f"FileNotFoundError: {exc}",
        )
    except ValueError as exc:
        if not _world_bound(root):
            return _unbound_shape(adapter_id, root)
        return _refused_shape(
            adapter_id,
            root,
            "activation refused without destructive overwrite: "
            f"ValueError: {exc}",
        )
    return _project_canonical(canonical, adapter_id, root)


# ---------------------------------------------------------------------------
# BIND
# ---------------------------------------------------------------------------


def _git(root: Path, *args: str) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except Exception:  # noqa: BLE001 - a missing/slow git is not a binding failure
        return None
    return proc.stdout.strip() if proc.returncode == 0 else None


def _safe(name: str, fn: Callable[[], Any]) -> dict[str, Any]:
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 - binding degrades visibly, never disappears
        return {"available": False, "error": f"{type(exc).__name__}: {exc}"}


def _obligation_summary(root: Path) -> dict[str, Any]:
    from tools import cosmos_obligations as obl

    summary = obl.status(root)  # read-only: plan_sync plans, only sync() appends
    return {
        "available": True,
        "total": summary.get("total"),
        "by_state": summary.get("by_state"),
        "auto_sync": "not-run (read-only binding)",
    }


def bind(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Project the World/repo/HEAD/plan/wave/work-unit onto one adapter.

    Read-only: no obligation sync, no ledger writes, no doorway writes. A
    root without a Cosmos manifest binds as ``bound: False`` with the binding
    fields still present (honest nulls, never fabricated values).
    """
    _require(adapter_id)
    root = Path(root)

    from tools.cosmos_session_start import decision_facts, world_facts

    world = _safe("world", lambda: world_facts(root))
    head = _git(root, "rev-parse", "HEAD")
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")

    wave: Any = None
    try:
        from tools import cosmos_obligations as obl

        wave = obl.active_wave(root)
    except Exception as exc:  # noqa: BLE001 - no obligation spine in this root is fine
        wave = None
        wave_error = f"{type(exc).__name__}: {exc}"
    else:
        wave_error = None

    obligations = _safe("obligations", lambda: _obligation_summary(root))
    decisions = _safe("decisions", lambda: decision_facts(root))
    health_result = health(adapter_id, root)
    detection = detect(adapter_id, root)
    now = datetime.now(timezone.utc)

    binding: dict[str, Any] = {
        "adapter": adapter_id,
        "family": FAMILY,
        "work_unit": WORK_UNIT,
        "world": world,
        "repo": {
            "root": str(root),
            "branch": branch,
            "git_present": (root / ".git").exists(),
        },
        "head": head,
        "plan": {
            "path": PLAN_PATH,
            "exists": (root / PLAN_PATH).is_file(),
            "work_unit": WORK_UNIT,
        },
        "wave": wave,
        "obligations": obligations,
        "decisions": decisions,
        "health": health_result,
        "detection": detection,
        "freshness": {
            "computed_at": now.isoformat().replace("+00:00", "Z"),
            "world_stale": world.get("stale") if isinstance(world, dict) else None,
            "head": head,
        },
    }
    if wave_error is not None:
        binding["wave_error"] = wave_error
    bound = bool(isinstance(world, dict) and world.get("bound"))
    return {"bound": bound, "binding": binding}


# ---------------------------------------------------------------------------
# LIVE PROBE
# ---------------------------------------------------------------------------


def _catalog_mechanism(adapter_id: str) -> str:
    try:
        path = Path(__file__).resolve().parents[2] / "catalogs" / "adapters.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        entry = data.get("adapters", {}).get(adapter_id) or {}
        return str(entry.get("auto_load_mechanism") or "host auto-load")
    except Exception:  # noqa: BLE001 - catalog unavailability must not break a probe
        return "host auto-load"


def _parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _read_receipt(root: Path, adapter_id: str, target_rel: str) -> dict[str, Any]:
    """Validate a host-attributed consumption receipt (fail-closed)."""
    path = root / RECEIPT_DIR / f"{adapter_id}.json"
    if not path.is_file():
        return {"valid": False, "reason": "no host receipt"}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"valid": False, "reason": f"unreadable receipt: {type(exc).__name__}: {exc}"}
    if not isinstance(data, dict):
        return {"valid": False, "reason": "receipt is not a json object"}
    if data.get("adapter") != adapter_id:
        return {"valid": False, "reason": "receipt adapter mismatch"}
    if data.get("surface") != target_rel:
        return {"valid": False, "reason": "receipt surface mismatch"}
    receipt_root = data.get("root")
    if not isinstance(receipt_root, str) or receipt_root == "":
        return {"valid": False, "reason": "receipt has no root"}
    try:
        if Path(receipt_root).resolve() != root.resolve():
            return {"valid": False, "reason": "receipt root mismatch"}
    except OSError:
        return {"valid": False, "reason": "receipt root unresolvable"}
    if data.get("source") not in {"host", "harness"}:
        return {"valid": False, "reason": "receipt source is not host-attributed"}
    if not isinstance(data.get("host"), str) or not data.get("host"):
        return {"valid": False, "reason": "receipt has no host identity"}
    consumed_at = _parse_timestamp(data.get("consumed_at"))
    if consumed_at is None:
        return {"valid": False, "reason": "receipt timestamp missing or unparsable"}
    now = datetime.now(timezone.utc)
    age = (now - consumed_at).total_seconds()
    if age < -RECEIPT_CLOCK_SKEW_SECONDS:
        return {"valid": False, "reason": "receipt timestamp is in the future"}
    if age > RECEIPT_TTL_SECONDS:
        return {"valid": False, "reason": "receipt stale (outside ttl)"}
    consumer = data.get("consumer")
    if not isinstance(consumer, str) or not consumer.strip():
        return {"valid": False, "reason": "receipt has no consumer identity", "data": data}
    bound = data.get("doorway_sha256")
    if not isinstance(bound, str) or not bound.strip():
        return {"valid": False, "reason": "receipt lacks doorway_sha256 binding", "data": data}
    try:
        actual = hashlib.sha256((root / target_rel).read_bytes()).hexdigest()
    except OSError as exc:
        return {"valid": False, "reason": f"doorway unreadable for sha check: {exc}", "data": data}
    if bound.strip().lower() != actual:
        return {
            "valid": False,
            "reason": "doorway changed since consumption (sha256 mismatch)",
            "data": data,
        }
    return {
        "valid": True,
        "reason": "fresh consumer-bound host receipt",
        "age_seconds": round(age, 3),
        "consumer": consumer,
        "doorway_sha256": actual,
        "data": data,
    }


def probe(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Real consumption only; never simulated; never networked.

    ``consumed: True`` requires a live host in this process + a healthy
    doorway + a fresh host-attributed receipt. A configured-but-not-running
    host, or presence without a receipt, reports ``None`` (honestly
    undetermined). A live host whose doorway is missing reports ``False``.
    """
    _require(adapter_id)
    root = Path(root)
    target_rel = _target_rel(adapter_id)
    surface = f"{target_rel} ({_catalog_mechanism(adapter_id)})"
    detection = detect(adapter_id, root)
    live_indicators = _env_indicators(adapter_id, os.environ)
    live = bool(live_indicators)
    doorway = _snapshot(root, adapter_id)

    if detection["status"] != "installed":
        return {
            "consumed": None,
            "surface": surface,
            "evidence": {
                "root": str(root),
                "reason": f"host not reachable: detection status is {detection['status']}",
                "detection": detection,
                "live": live,
            },
        }

    if not live:
        return {
            "consumed": None,
            "surface": surface,
            "evidence": {
                "root": str(root),
                "reason": (
                    "host configured but not running in this process - a doorway "
                    "file existing is presence, not consumption"
                ),
                "detection": detection,
                "live": False,
                "doorway": doorway,
            },
        }

    if not (doorway["exists"] and doorway["healthy"]):
        return {
            "consumed": False,
            "surface": surface,
            "evidence": {
                "root": str(root),
                "reason": f"host is live but the doorway is not consumable: {doorway['reason']}",
                "detection": detection,
                "live": True,
                "live_indicators": live_indicators,
                "doorway": doorway,
            },
        }

    receipt = _read_receipt(root, adapter_id, target_rel)
    if receipt.get("valid"):
        return {
            "consumed": True,
            "surface": surface,
            "evidence": {
                "root": str(root),
                "reason": "live host, healthy doorway, fresh host receipt",
                "detection": detection,
                "live": True,
                "live_indicators": live_indicators,
                "doorway": doorway,
                "receipt": receipt,
            },
        }
    return {
        "consumed": None,
        "surface": surface,
        "evidence": {
            "root": str(root),
            "reason": (
                "live host and healthy doorway, but no valid host receipt - "
                "cannot prove consumption without simulating it"
            ),
            "detection": detection,
            "live": True,
            "live_indicators": live_indicators,
            "doorway": doorway,
            "receipt": receipt,
        },
    }


# ---------------------------------------------------------------------------
# LIFECYCLE
# ---------------------------------------------------------------------------


def lifecycle(adapter_id: str, root: Path | str, event: str) -> dict[str, Any]:
    """Handle host lifecycle transitions. Never writes for ``host_removed``."""
    _require(adapter_id)
    root = Path(root)
    base = {"adapter": adapter_id, "family": FAMILY, "event": event}
    if event not in LIFECYCLE_EVENTS:
        return {**base, "ok": False, "error": "unknown lifecycle event"}

    detection = detect(adapter_id, root)

    if event == "host_installed":
        if detection["status"] != "installed":
            return {
                **base,
                "ok": True,
                "detection": detection,
                "action": "noop",
                "reason": "no host installation observed; nothing to activate",
            }
        activation = activate(adapter_id, root)
        bound = bind(adapter_id, root)
        return {**base, "ok": True, "detection": detection, "activation": activation, "binding": bound["binding"], "bound": bound["bound"]}

    if event == "host_removed":
        # A removed cloud host is never written to, and its doorway is left
        # in place: removal may be transient, and deleting user-visible files
        # is an operator decision (recovery semantics).
        return {
            **base,
            "ok": True,
            "detection": detection,
            "action": "no_write",
            "doorway": "left in place (host may return; deletion is an operator decision)",
            "probe": probe(adapter_id, root),
        }

    if event == "restart":
        return {
            **base,
            "ok": True,
            "detection": detection,
            "probe": probe(adapter_id, root),
            "health": health(adapter_id, root),
        }

    if event == "upgrade":
        activation = activate(adapter_id, root)
        bound = bind(adapter_id, root)
        return {**base, "ok": True, "detection": detection, "activation": activation, "binding": bound["binding"], "bound": bound["bound"]}

    # event == "rebind"
    bound = bind(adapter_id, root)
    return {**base, "ok": True, "detection": detection, "binding": bound["binding"], "bound": bound["bound"]}


# ---------------------------------------------------------------------------
# CONTINUOUS RECHECK (permanent regression probe)
# ---------------------------------------------------------------------------


def health(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Permanent per-member regression probe.

    ``regression: True`` means the member cannot currently be trusted:
    an indeterminate detection (fail closed), or a detected+bound host whose
    doorway is missing or unhealthy. A deterministic ``absent`` host is a
    supported, tested state - not a regression.
    """
    _require(adapter_id)
    root = Path(root)
    detection = detect(adapter_id, root)
    prefix = f"{adapter_id}: "

    if detection["status"] == "unknown":
        return {
            "adapter": adapter_id,
            "family": FAMILY,
            "regression": True,
            "detail": (
                prefix + f"detection indeterminate ({detection['method']}) - the member "
                "cannot be confirmed working; fail-closed as a regression"
            ),
        }

    if detection["status"] == "absent":
        return {
            "adapter": adapter_id,
            "family": FAMILY,
            "regression": False,
            "detail": (
                prefix + f"host absent from this machine ({detection['method']}) - supported, "
                "tested target; no activation required and nothing written"
            ),
        }

    # Installed.
    if not _world_bound(root):
        return {
            "adapter": adapter_id,
            "family": FAMILY,
            "regression": False,
            "detail": prefix + "host installed but Cosmos world unbound at root - activation pending (no doorway expected)",
        }

    doorway = _snapshot(root, adapter_id)
    if not doorway["exists"]:
        return {
            "adapter": adapter_id,
            "family": FAMILY,
            "regression": True,
            "detail": prefix + f"detected host but doorway {doorway['path']} is missing - activation required",
        }
    if not doorway["healthy"]:
        return {
            "adapter": adapter_id,
            "family": FAMILY,
            "regression": True,
            "detail": prefix + f"doorway {doorway['path']} unhealthy: {doorway['reason']}",
        }

    probe_result = probe(adapter_id, root)
    return {
        "adapter": adapter_id,
        "family": FAMILY,
        "regression": False,
        "detail": (
            prefix + f"doorway healthy ({doorway['path']}); detection {detection['method']}; "
            f"probe consumed={probe_result['consumed']}"
        ),
        "probe": probe_result["consumed"],
    }
