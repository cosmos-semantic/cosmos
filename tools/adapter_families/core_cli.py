"""LC1.25 — Core/CLI adapter family activation (family ``core-cli``).

This module replaces the unconditional ``attach_all()`` semantics for the ten
core/CLI harness adapters with the customer installation model required by
DEC-2026-0927-01 / R4 amendment:

    DETECT -> INSTALL/REPAIR -> LIVE PROBE -> CONTINUOUS RECHECK

Seam (the coordinator integrates ``tools/cosmos_project_adapters.py`` against
this module; that file is never edited here):

    FAMILY  = "core-cli"
    ADAPTERS = [claude-code, agents-md, codex-cli, opencode, gemini-cli,
                gemini-styleguide, aider, goose, amp, devin]
    detect(adapter_id, root)     -> {"status": "installed|absent|unknown",
                                     "method": str, "evidence": dict}
    activate(adapter_id, root)   -> {"action": "installed|repaired|noop",
                                     "native_paths": [...], "safe": bool}
    bind(adapter_id, root)       -> {"bound": bool, "binding": {...}}
    probe(adapter_id, root)      -> {"consumed": bool|None, "surface": str,
                                     "evidence": dict}
    lifecycle(adapter_id, root, event) -> dict
        events: restart|upgrade|rebind|host_installed|host_removed
    health(adapter_id, root)     -> {"regression": bool, "detail": str}

Honesty rules encoded in this module (LC1.25 contract):

  * Only ``installed`` hosts activate.  ``absent`` never produces a doorway
    file; ``unknown`` can never be promoted to a supported/activated state.
  * Detection is deterministic per member.  App/extension/cloud members
    (gemini-styleguide, devin) are not binary-only: they enumerate real
    extension/credential/local-footprint surfaces.  When no surface can be
    enumerated at all the verdict is ``unknown``, never ``absent``.
  * A live probe proves real host consumption of the Cosmos integration.
    File existence is never presented as consumption.  When no real
    consumption surface exists the probe returns ``consumed: None`` with an
    explicit ``evidence["gap"]`` — never a fabricated result.
  * Activation is idempotent and non-destructive: existing user content is
    preserved, marker blocks are merged in place, config files are merged
    without dropping user keys, and half-written Cosmos markers are repaired
    instead of crashing.
  * ``health()`` is a permanent regression probe: host changes, contract
    (catalog target) changes, HEAD drift, doorway drift and binding staleness
    all invalidate a previously clean result.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from tools import cosmos_proc as subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

FAMILY = "core-cli"
ADAPTERS: list[str] = [
    "claude-code",
    "agents-md",
    "codex-cli",
    "opencode",
    "gemini-cli",
    "gemini-styleguide",
    "aider",
    "goose",
    "amp",
    "devin",
]

# Frozen LC1.25 contract.  health() compares ADAPTERS against this
# independent copy: comparing a list against itself can never detect drift.
ADAPTERS_CONTRACT: tuple[str, ...] = tuple(ADAPTERS)

WORK_UNIT = "LC1.25"
PLAN_REL = "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md"
STATE_REL = ".cosmos/adapter-state/core-cli.json"
BINDING_TTL_SECONDS = 1800
LIFECYCLE_EVENTS = ("restart", "upgrade", "rebind", "host_installed", "host_removed")

PROBE_TIMEOUTS = {
    "codex": 90,
    "aider": 300,
    "opencode": 180,
    "claude": 150,
    "gemini": 90,
}
DEFAULT_PROBE_TIMEOUT = 60


# ---------------------------------------------------------------------------
# Member registry
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MemberSpec:
    """Static, catalog-verified description of one family member."""

    adapter_id: str
    label: str
    native_path: str  # catalog target, relative to project root
    marker_namespace: str  # matches tools/cosmos_project_adapters markers
    kind: str  # "cli" | "extension" | "convention" | "cloud"
    detect: Callable[[Path], dict[str, Any]]
    probe: Callable[[Path, dict[str, Any]], dict[str, Any]]
    config_merge: Callable[[Path], tuple[dict[str, Any], Any]] | None = None
    config_revert: Callable[[Path], dict[str, Any]] | None = None

    @property
    def start_marker(self) -> str:
        return f"<!-- COSMOS-{self.marker_namespace.upper()}-DOOR:START -->"

    @property
    def end_marker(self) -> str:
        return f"<!-- COSMOS-{self.marker_namespace.upper()}-DOOR:END -->"

    @property
    def target(self) -> Path:
        return Path(self.native_path)


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fingerprint(payload: Any) -> str:
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _home() -> Path:
    raw = os.environ.get("USERPROFILE") or os.environ.get("HOME")
    if raw:
        return Path(raw)
    return Path.home()


def _which(name: str) -> str | None:
    return shutil.which(name)


def _run(args: list[str], *, cwd: Path | None = None, timeout: int = 30) -> dict[str, Any]:
    """Run a host command read-only.  Never raises."""
    argv = list(args)
    if os.name == "nt" and argv and str(argv[0]).lower().endswith((".cmd", ".bat")):
        argv = [os.environ.get("COMSPEC", "cmd.exe"), "/c", *argv]
    t0 = time.monotonic()
    base = {
        "command": list(args),
        "cwd": str(cwd) if cwd else None,
    }
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env=dict(os.environ),
        )
        base.update(
            rc=proc.returncode,
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
            elapsed=round(time.monotonic() - t0, 3),
            error=None,
        )
        return base
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        err = exc.stderr if isinstance(exc.stderr, str) else ""
        base.update(
            rc=None,
            stdout=out or "",
            stderr=err or "",
            elapsed=round(time.monotonic() - t0, 3),
            error=f"timeout after {timeout}s",
        )
        return base
    except OSError as exc:  # pragma: no cover - exotic host exec failures
        base.update(
            rc=None,
            stdout="",
            stderr="",
            elapsed=round(time.monotonic() - t0, 3),
            error=f"{type(exc).__name__}: {exc}",
        )
        return base


def _run_summary(res: dict[str, Any], *, keep_output: bool = False) -> dict[str, Any]:
    """Compact, evidence-safe summary of a host run (tail, not the world)."""
    summary: dict[str, Any] = {
        "rc": res.get("rc"),
        "error": res.get("error"),
        "elapsed": res.get("elapsed"),
        "command": res.get("command"),
    }
    if keep_output:
        out = (res.get("stdout") or "") + (res.get("stderr") or "")
        summary["output_tail"] = out[-800:]
        summary["output_bytes"] = len(res.get("stdout") or "")
    return summary


def _check(adapter_id: str) -> MemberSpec:
    if adapter_id not in MEMBERS:
        raise KeyError(
            f"unknown {FAMILY} adapter {adapter_id!r}; available: "
            + ", ".join(sorted(MEMBERS))
        )
    return MEMBERS[adapter_id]


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def _known_install_paths(names: list[str]) -> list[str]:
    home = _home()
    bases = [
        home / ".local" / "bin",
        home / "bin",
        home / ".npm-global" / "bin",
    ]
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            bases.append(Path(appdata) / "npm")
        local = os.environ.get("LOCALAPPDATA")
        if local:
            bases.append(Path(local) / "Programs")
    out: list[str] = []
    suffixes = [""] if os.name == "nt" else [""]
    if os.name == "nt":
        suffixes = [".cmd", ".exe", ".bat", ""]
    for base in bases:
        for name in names:
            for suffix in suffixes:
                out.append(str(base / f"{name}{suffix}"))
    return out


def _detect_binary(
    names: list[str],
    *,
    identity_re: str | None = None,
    method_label: str = "binary-on-path+version-identity",
) -> dict[str, Any]:
    """Deterministic installed/absent/unknown for a CLI host.

    ``installed`` requires a resolvable executable AND a healthy identity run
    (``--version``).  A resolvable executable whose identity cannot be proven
    is ``unknown`` — never ``installed``, never silently ``absent``.
    """
    checked: list[str] = []
    found: str | None = None
    for name in names:
        checked.append(name)
        hit = _which(name)
        if hit:
            found = hit
            break
    if not found:
        for candidate in _known_install_paths(names):
            if Path(candidate).is_file():
                found = candidate
                break
    if not found:
        return {
            "status": "absent",
            "method": "binary-on-path+known-install-dirs",
            "evidence": {"checked": checked, "found": None, "known_dirs_checked": True},
        }
    res = _run([found, "--version"], timeout=PROBE_TIMEOUTS.get("version", 30))
    ident_text = ((res.get("stdout") or "") + "\n" + (res.get("stderr") or "")).strip()
    if res.get("error") is not None or res.get("rc") != 0:
        return {
            "status": "unknown",
            "method": "binary-identity-unverified",
            "evidence": {
                "found": found,
                "version_run": _run_summary(res, keep_output=True),
            },
        }
    if identity_re and not re.search(identity_re, ident_text, re.IGNORECASE):
        return {
            "status": "unknown",
            "method": "binary-identity-mismatch",
            "evidence": {
                "found": found,
                "version_out": ident_text[:300],
                "expected_identity": identity_re,
            },
        }
    return {
        "status": "installed",
        "method": method_label,
        "evidence": {
            "found": found,
            "version": ident_text[:300],
            "fingerprint": _fingerprint(
                {"binary": Path(found).name.lower(), "version": ident_text[:300]}
            ),
        },
    }


def _detect_claude(root: Path) -> dict[str, Any]:
    return _detect_binary(["claude"])


def _detect_codex(root: Path) -> dict[str, Any]:
    return _detect_binary(["codex"])


def _detect_opencode(root: Path) -> dict[str, Any]:
    return _detect_binary(["opencode"])


def _detect_gemini_cli(root: Path) -> dict[str, Any]:
    return _detect_binary(["gemini", "gemini-cli"])


def _detect_aider(root: Path) -> dict[str, Any]:
    return _detect_binary(["aider"])


def _detect_goose(root: Path) -> dict[str, Any]:
    return _detect_binary(["goose"])


def _detect_amp(root: Path) -> dict[str, Any]:
    # `amp` is a collision-prone command name; identity must be proven.
    return _detect_binary(
        ["amp"],
        identity_re=r"\bamp\b|sourcegraph",
        method_label="binary-on-path+strict-version-identity",
    )


# AGENTS.md consumers with a checkable binary on PATH.  Binary-less consumers
# (Continue, Roo/Cline) are recorded as evidence but cannot be machine-checked
# here — an honest gap, not an assumed install.
_AGENTS_CONSUMERS_BINARY = ["codex", "opencode", "aider", "gemini", "cursor", "zed"]
_AGENTS_CONSUMERS_BINARYLESS = ["continue", "roo-cline", "cline"]


def _detect_agents_md(root: Path) -> dict[str, Any]:
    found = [name for name in _AGENTS_CONSUMERS_BINARY if _which(name)]
    known_paths: list[str] = []
    for candidate in _known_install_paths(_AGENTS_CONSUMERS_BINARY):
        p = Path(candidate)
        if p.is_file():
            known_paths.append(candidate)
    if not found and known_paths:
        found = [Path(p).stem for p in known_paths]
    if found:
        return {
            "status": "installed",
            "method": "documented-agents-md-consumer-on-machine",
            "evidence": {
                "consumers_found": sorted(set(found)),
                "binaryless_consumers_not_machine_checkable": list(
                    _AGENTS_CONSUMERS_BINARYLESS
                ),
                "fingerprint": _fingerprint({"consumers": sorted(set(found))}),
            },
        }
    return {
        "status": "absent",
        "method": "documented-agents-md-consumer-scan",
        "evidence": {
            "checked": list(_AGENTS_CONSUMERS_BINARY),
            "consumers_found": [],
            "binaryless_consumers_not_machine_checkable": list(
                _AGENTS_CONSUMERS_BINARYLESS
            ),
        },
    }


def _extension_roots() -> list[Path]:
    home = _home()
    roots = [
        home / ".vscode" / "extensions",
        home / ".vscode-insiders" / "extensions",
        home / ".vscode-server" / "extensions",
        home / ".cursor" / "extensions",
        home / ".windsurf" / "extensions",
        home / ".theia" / "extensions",
    ]
    appdata = os.environ.get("APPDATA")
    if appdata:
        roots.append(Path(appdata) / "JetBrains")
    return roots


def _scan_extension_dirs(substrings: tuple[str, ...]) -> tuple[list[str], int]:
    """Return (matches, roots_scanned) across known editor extension roots."""
    matches: list[str] = []
    scanned = 0
    for root in _extension_roots():
        if not root.is_dir():
            continue
        scanned += 1
        try:
            entries = sorted(p.name for p in root.iterdir())
        except OSError:
            continue
        for entry in entries:
            low = entry.lower()
            if any(sub in low for sub in substrings):
                matches.append(f"{root}:{entry}")
    # nested product dirs (JetBrains: JetBrains/<product>/plugins/<id>)
    jetbrains = os.environ.get("APPDATA")
    if jetbrains:
        base = Path(jetbrains) / "JetBrains"
        if base.is_dir():
            for product in sorted(base.glob("*")):
                plugins = product / "plugins"
                if plugins.is_dir():
                    scanned += 1
                    for entry in sorted(p.name for p in plugins.iterdir()):
                        low = entry.lower()
                        if any(sub in low for sub in substrings):
                            matches.append(f"{plugins}:{entry}")
    return matches, scanned


def _list_editor_extensions() -> tuple[list[str] | None, dict[str, Any]]:
    """Run the editor's own CLI to enumerate installed extensions."""
    for cli in ("code", "code-insiders", "cursor", "windsurf"):
        path = _which(cli)
        if not path:
            continue
        res = _run([path, "--list-extensions"], timeout=45)
        if res.get("rc") == 0:
            lines = [
                line.strip().lower()
                for line in (res.get("stdout") or "").splitlines()
                if line.strip()
            ]
            return lines, {"cli": cli, "path": path, "count": len(lines)}
        # a broken CLI is evidence the surface could not be enumerated
        return None, {"cli": cli, "path": path, "run": _run_summary(res)}
    return None, {"cli": None, "reason": "no editor CLI on PATH"}


_GEMINI_STYLE_SUBSTRINGS = ("gemini",)


def _detect_gemini_styleguide(root: Path) -> dict[str, Any]:
    """Gemini Code Assist is an editor extension — never binary-only."""
    evidence: dict[str, Any] = {}
    ext_ids, cli_info = _list_editor_extensions()
    evidence["editor_cli"] = cli_info
    matches: list[str] = []
    if ext_ids is not None:
        matches.extend(f"cli:{ext_id}" for ext_id in ext_ids if "gemini" in ext_id)
        evidence["cli_enumerated"] = True
    dir_matches, scanned = _scan_extension_dirs(_GEMINI_STYLE_SUBSTRINGS)
    matches.extend(dir_matches)
    evidence["extension_roots_scanned"] = scanned
    if matches:
        evidence["matches"] = sorted(set(matches))
        evidence["fingerprint"] = _fingerprint({"matches": sorted(set(matches))})
        return {
            "status": "installed",
            "method": "editor-extension-inventory",
            "evidence": evidence,
        }
    enumerated = (ext_ids is not None) or scanned > 0
    if enumerated:
        evidence["matches"] = []
        return {
            "status": "absent",
            "method": "editor-extension-inventory",
            "evidence": evidence,
        }
    evidence["reason"] = "no editor surface could be enumerated"
    return {"status": "unknown", "method": "editor-extension-inventory", "evidence": evidence}


def _detect_devin(root: Path) -> dict[str, Any]:
    """Devin is a cloud agent — detection enumerates every real local surface.

    Signals: editor extension, a local `devin` binary, Devin credentials in the
    environment, or a ``~/.devin`` workspace.  A negative verdict requires at
    least one successfully enumerated surface.
    """
    evidence: dict[str, Any] = {"kind": "cloud-agent"}
    signals: list[str] = []
    ext_ids, cli_info = _list_editor_extensions()
    evidence["editor_cli"] = cli_info
    surfaces_enumerated = 0
    if ext_ids is not None:
        surfaces_enumerated += 1
        hits = [ext_id for ext_id in ext_ids if "devin" in ext_id]
        if hits:
            signals.extend(f"editor-extension:{h}" for h in hits)
    dir_matches, scanned = _scan_extension_dirs(("devin",))
    surfaces_enumerated += scanned
    signals.extend(f"extension-dir:{m}" for m in dir_matches)
    binary = _which("devin")
    if binary:
        surfaces_enumerated += 1
        res = _run([binary, "--version"], timeout=30)
        ident = ((res.get("stdout") or "") + (res.get("stderr") or "")).strip()
        if res.get("rc") == 0 and not res.get("error"):
            signals.append(f"binary:{binary}")
            evidence["binary_version"] = ident[:300]
        else:
            evidence["binary_identity"] = _run_summary(res, keep_output=True)
    for var in ("DEVIN_API_KEY", "DEVIN_API_TOKEN"):
        if os.environ.get(var):
            signals.append(f"credential-env:{var}")
    devin_home = _home() / ".devin"
    if devin_home.exists():
        surfaces_enumerated += 1
        signals.append(f"workspace-dir:{devin_home}")
    evidence["signals"] = signals
    evidence["surfaces_enumerated"] = surfaces_enumerated
    if signals:
        evidence["fingerprint"] = _fingerprint({"signals": sorted(signals)})
        return {"status": "installed", "method": "local-footprint-scan", "evidence": evidence}
    if surfaces_enumerated > 0:
        return {"status": "absent", "method": "local-footprint-scan", "evidence": evidence}
    evidence["reason"] = "no local surface could be enumerated"
    return {"status": "unknown", "method": "local-footprint-scan", "evidence": evidence}


# ---------------------------------------------------------------------------
# Rendering / doorway writer
# ---------------------------------------------------------------------------


def _git(root: Path, *args: str, timeout: int = 15) -> dict[str, Any]:
    res = _run(["git", "-C", str(root), *args], timeout=timeout)
    return {
        "rc": res.get("rc"),
        "out": (res.get("stdout") or "").strip(),
        "err": (res.get("stderr") or "").strip(),
        "error": res.get("error"),
    }


def _binding(root: Path) -> dict[str, Any]:
    """Collect the binding projection: world/repo/HEAD/plan/wave/work-unit/
    obligations/decisions.  Every field is value-or-reason; nothing is
    fabricated when the durable source is missing."""
    binding: dict[str, Any] = {}

    manifest = root / "cosmos.environment.json"
    if manifest.is_file():
        try:
            from tools.cosmos_session_start import world_facts

            wf = world_facts(root)
            binding["world"] = {
                "environment": wf.get("environment"),
                "bound": bool(wf.get("bound")),
                "stale": wf.get("stale"),
                "head": wf.get("head"),
            }
        except Exception as exc:  # noqa: BLE001 - degrade visibly
            binding["world"] = {
                "environment": None,
                "bound": False,
                "reason": f"{type(exc).__name__}: {exc}",
            }
    else:
        binding["world"] = {
            "environment": None,
            "bound": False,
            "reason": "no cosmos.environment.json at root (project not attached to Cosmos)",
        }

    toplevel = _git(root, "rev-parse", "--show-toplevel")
    if toplevel["rc"] == 0 and toplevel["out"]:
        binding["repo"] = {"root": Path(toplevel["out"]).as_posix()}
        head = _git(root, "rev-parse", "HEAD")
        branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
        binding["head"] = (
            {"sha": head["out"]} if head["rc"] == 0 and head["out"] else
            {"sha": None, "reason": head["error"] or head["err"] or "unborn HEAD"}
        )
        binding["repo"]["branch"] = branch["out"] if branch["rc"] == 0 else None
    else:
        binding["repo"] = {
            "root": None,
            "reason": toplevel["error"] or toplevel["err"] or "not a git repository",
        }
        binding["head"] = {"sha": None, "reason": "no git repository"}

    plan_path = root / PLAN_REL
    if plan_path.is_file():
        binding["plan"] = {
            "path": PLAN_REL,
            "sha256": hashlib.sha256(plan_path.read_bytes()).hexdigest(),
        }
    else:
        binding["plan"] = {"path": None, "reason": f"{PLAN_REL} not present at root"}

    wave: dict[str, Any]
    try:
        from tools.cosmos_obligations import active_wave

        active = active_wave(root)
        wave = {"active": active, "source": "tools.cosmos_obligations.active_wave"}
        if active is None:
            wave["reason"] = "no derived active wave (no obligation sources at root)"
    except Exception as exc:  # noqa: BLE001
        wave = {"active": None, "reason": f"{type(exc).__name__}: {exc}"}
    binding["wave"] = wave

    binding["work_unit"] = {
        "id": WORK_UNIT,
        "family": FAMILY,
        "source": "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md R4 (LC1.25)",
    }

    if manifest.is_file():
        # Read-only obligation view: LC1.25 must never write
        # governance/obligations/ledger.jsonl, so we deliberately do NOT use
        # session_start.obligation_facts (which auto-syncs the ledger).
        try:
            if (root / "governance" / "obligations" / "sources.json").is_file():
                from tools import cosmos_obligations as _obl

                summary = _obl.status(root)
                binding["obligations"] = {
                    "available": True,
                    "unresolved": summary.get("unresolved"),
                    "by_state": summary.get("by_state"),
                    "ledger_in_sync": summary.get("ledger_in_sync"),
                    "pending_sync_events": summary.get("pending_sync_events"),
                    "mode": "read-only (no ledger sync)",
                }
            else:
                binding["obligations"] = {
                    "available": False,
                    "reason": "no obligation registry in this project",
                }
        except Exception as exc:  # noqa: BLE001
            binding["obligations"] = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
        try:
            from tools.cosmos_session_start import decision_facts

            binding["decisions"] = decision_facts(root)
        except Exception as exc:  # noqa: BLE001
            binding["decisions"] = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    else:
        binding["obligations"] = {
            "available": False,
            "reason": "no Cosmos world at root; obligations ledger not applicable",
        }
        binding["decisions"] = {
            "available": False,
            "reason": "no Cosmos world at root; decisions ledger not applicable",
        }
    return binding


def _fmt_fact(entry: dict[str, Any] | None, *keys: str) -> str:
    if not isinstance(entry, dict):
        return "unavailable"
    if entry.get("reason") and all(entry.get(k) in (None, False) for k in keys):
        return f"unavailable ({entry['reason']})"
    parts = []
    for key in keys:
        value = entry.get(key)
        if value not in (None, ""):
            parts.append(f"{key}={value}")
    return " · ".join(parts) if parts else "unavailable"


def _fallback_block(spec: MemberSpec, root: Path) -> str:
    """Deterministic doorway block for roots without a Cosmos manifest.

    Projects the durable binding facts (world/repo/HEAD/plan/wave/work-unit/
    obligations/decisions) with explicit reasons for anything missing.  No
    timestamps: idempotency depends on content equality; freshness lives in
    the state record.
    """
    facts = _binding(root)
    world = facts["world"]
    if world.get("bound"):
        world_line = f"This checkout is attached to Cosmos environment `{world.get('environment')}`."
    else:
        world_line = (
            "Cosmos world binding unavailable: "
            f"{world.get('reason') or 'unbound'}."
        )
    repo = facts["repo"]
    head = facts["head"]
    plan = facts["plan"]
    wave = facts["wave"]
    obligations = facts["obligations"]
    decisions = facts["decisions"]
    plan_line = (
        f"{plan['path']} (sha256 {plan['sha256'][:16]}…)"
        if plan.get("path")
        else f"unavailable ({plan.get('reason')})"
    )
    wave_line = (
        str(wave.get("active")) if wave.get("active") else
        f"unavailable ({wave.get('reason') or 'no derived wave'})"
    )
    if obligations.get("available"):
        obl_line = f"{obligations.get('unresolved')} unresolved"
    else:
        obl_line = f"unavailable ({obligations.get('reason') or 'n/a'})"
    if decisions.get("available"):
        dec_line = f"{decisions.get('count', 'available')}"
    else:
        dec_line = f"unavailable ({decisions.get('reason') or 'n/a'})"
    agents_note = ""
    if (root / "AGENTS.md").is_file():
        agents_note = (
            "\nRead and follow [AGENTS.md](AGENTS.md) — the canonical model-neutral "
            "entry point when present.\n"
        )
    return (
        f"{spec.start_marker}\n"
        f"# Cosmos world doorway ({spec.label})\n"
        "\n"
        f"{world_line}\n"
        "\n"
        f"- Repository: {repo.get('root') or f'unavailable ({repo.get('reason')})'}\n"
        f"- HEAD: {head.get('sha') or f'unavailable ({head.get('reason')})'}\n"
        f"- Plan: {plan_line}\n"
        f"- Active wave: {wave_line}\n"
        f"- Work unit: {WORK_UNIT} — adapter activation: Core/CLI harnesses ({FAMILY})\n"
        f"- Obligations: {obl_line}\n"
        f"- Decisions: {dec_line}\n"
        "\n"
        "The world is presented, not inferred: treat the facts above and the "
        "Cosmos files in this workspace as authoritative; do not reconstruct "
        "project state from prior chat history.\n"
        f"Continuously bound state is re-checked by the {FAMILY} adapter family "
        f"(`{STATE_REL}`); freshness TTL {BINDING_TTL_SECONDS}s.\n"
        f"{agents_note}"
        f"{spec.end_marker}\n"
    )


def _legacy_block(spec: MemberSpec, root: Path) -> str:
    """Byte-compatible block with tools/cosmos_project_adapters rendering."""
    from tools.cosmos_project_adapters import get_adapter, _render_block
    from tools.cosmos_session_brief import build_brief, render_markdown
    from tools.reference_environment_harness import load_environment_pack

    adapter = get_adapter(spec.adapter_id)
    pack = load_environment_pack(root / "cosmos.environment.json")
    try:
        brief_markdown = render_markdown(build_brief(pack))
    except Exception:  # noqa: BLE001 - brief is best-effort, same as attach
        brief_markdown = None
    return _render_block(
        adapter, pack.environment_id, str(pack.manifest["graph"]), brief_markdown
    )


def _render_block_for(spec: MemberSpec, root: Path) -> str:
    if (root / "cosmos.environment.json").is_file():
        return _legacy_block(spec, root)
    return _fallback_block(spec, root)


_TS_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?"
)


def _normalize_block(text: str) -> str:
    """Strip generated-at timestamps so idempotency/health comparisons do not
    flap on embed-time values the render legitimately regenerates."""
    return _TS_RE.sub("<TS>", text)


def _blocks_equivalent(left: str, right: str) -> bool:
    return _normalize_block(left.rstrip("\n")) == _normalize_block(right.rstrip("\n"))


def _extract_block(text: str, spec: MemberSpec) -> tuple[int, int] | None:
    start = text.find(spec.start_marker)
    end = text.find(spec.end_marker)
    if start == -1 or end == -1:
        return None
    end_stop = end + len(spec.end_marker)
    if end_stop < start:
        return None
    return start, end_stop


def _repair_half_markers(text: str, spec: MemberSpec) -> tuple[str, bool]:
    """Remove an orphaned Cosmos marker line (half-written block).

    Only whole lines that exactly equal one of OUR markers are removed;
    everything else is preserved.  Returns (repaired_text, repaired?).
    """
    has_start = spec.start_marker in text
    has_end = spec.end_marker in text
    if has_start == has_end:  # both present (intact) or both absent
        return text, False
    kept = [
        line
        for line in text.splitlines(keepends=True)
        if line.strip() not in {spec.start_marker, spec.end_marker}
    ]
    return "".join(kept), True


def _withdraw_block(path: Path, spec: MemberSpec, *, created_by_cosmos: bool) -> dict[str, Any]:
    """Remove the Cosmos block without touching user content."""
    if not path.exists():
        return {"withdrawn": False, "reason": "file not present"}
    current = path.read_text(encoding="utf-8")
    region = _extract_block(current, spec)
    if region is None:
        # orphan marker lines, if any, are ours to remove
        repaired, changed = _repair_half_markers(current, spec)
        if changed:
            if repaired.strip():
                path.write_text(repaired, encoding="utf-8")
                return {"withdrawn": True, "note": "orphan markers removed; user content kept"}
            path.unlink()
            return {"withdrawn": True, "note": "file removed (empty after orphan cleanup)"}
        return {"withdrawn": False, "reason": "no Cosmos block present"}
    start, end = region
    remainder = (current[:start] + current[end:]).strip()
    if not remainder:
        path.unlink()
        return {"withdrawn": True, "note": "file removed (only contained the Cosmos block)"}
    path.write_text(remainder + "\n", encoding="utf-8")
    return {"withdrawn": True, "note": "Cosmos block removed; user content kept"}


# ---------------------------------------------------------------------------
# Native config merges (safe, idempotent, non-destructive)
# ---------------------------------------------------------------------------


def _merge_opencode_config_plan(root: Path) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Pure read-only BR-2 merge plan for project ``opencode.json`` (P0-02).

    Returns ``(record, payload)``; ``payload`` is the structured key-merge
    fragment the central BR-2 primitive applies (None when nothing is
    written).  Existing user keys are preserved.  A file that is not strict
    JSON (JSONC comments, invalid syntax) is left byte-for-byte untouched and
    reported as a skipped merge - never rewritten destructively.
    """
    path = root / "opencode.json"
    target = "OPENCODE.md"
    if not path.is_file():
        return (
            {
                "ok": True,
                "changed": True,
                "path": "opencode.json",
                "detail": "created project config with instructions pointer",
                "created": True,
            },
            {"instructions": [target]},
        )
    raw = path.read_text(encoding="utf-8")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        return (
            {
                "ok": False,
                "changed": False,
                "path": "opencode.json",
                "detail": f"left untouched: not strict JSON ({exc}); JSONC comments cannot be preserved by a rewrite",
            },
            None,
        )
    if not isinstance(data, dict):
        return (
            {
                "ok": False,
                "changed": False,
                "path": "opencode.json",
                "detail": "left untouched: top-level config is not a JSON object",
            },
            None,
        )
    instructions = data.get("instructions")
    if instructions is None:
        return (
            {
                "ok": True,
                "changed": True,
                "path": "opencode.json",
                "detail": "merged OPENCODE.md into existing user config (all user keys preserved)",
            },
            {"instructions": [target]},
        )
    if isinstance(instructions, list):
        if target in instructions:
            return (
                {
                    "ok": True,
                    "changed": False,
                    "path": "opencode.json",
                    "detail": "instructions already reference OPENCODE.md",
                },
                None,
            )
        return (
            {
                "ok": True,
                "changed": True,
                "path": "opencode.json",
                "detail": "merged OPENCODE.md into existing user config (all user keys preserved)",
            },
            {"instructions": [*instructions, target]},
        )
    return (
        {
            "ok": False,
            "changed": False,
            "path": "opencode.json",
            "detail": "left untouched: existing `instructions` key is not a list",
        },
        None,
    )


def _revert_opencode_config(root: Path) -> dict[str, Any]:
    path = root / "opencode.json"
    if not path.is_file():
        return {"reverted": False, "reason": "config not present"}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        return {"reverted": False, "reason": f"not strict JSON; left untouched ({exc})"}
    if not isinstance(data, dict):
        return {"reverted": False, "reason": "top-level config is not an object"}
    instructions = data.get("instructions")
    if not isinstance(instructions, list) or "OPENCODE.md" not in instructions:
        return {"reverted": False, "reason": "no Cosmos instructions entry present"}
    remaining = [entry for entry in instructions if entry != "OPENCODE.md"]
    if remaining:
        data["instructions"] = remaining
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return {"reverted": True, "note": "entry removed; other entries kept"}
    data.pop("instructions", None)
    if data:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return {"reverted": True, "note": "empty instructions key removed; other user keys kept"}
    path.unlink()
    return {"reverted": True, "note": "config file removed (created by Cosmos, now empty)"}


def _merge_aider_conf_plan(root: Path) -> tuple[dict[str, Any], str | None]:
    """Pure read-only planned-text merge for ``.aider.conf.yml`` (P0-02).

    Returns ``(record, new_text)``; ``new_text`` is the exact merged content
    the central BR-2-family planned-text primitive applies (None when nothing
    is written).  Existing content is preserved: block-form lists get an
    appended item via a targeted line edit; anything the merge cannot do
    safely is left untouched and reported.
    """
    path = root / ".aider.conf.yml"
    entry = "CONVENTIONS.md"
    if not path.is_file():
        return (
            {
                "ok": True,
                "changed": True,
                "path": ".aider.conf.yml",
                "detail": "created with read: directive",
                "created": True,
            },
            f"read:\n  - {entry}\n",
        )
    raw = path.read_text(encoding="utf-8")
    try:
        import yaml
    except ImportError:  # pragma: no cover - PyYAML is present in this repo
        return (
            {
                "ok": False,
                "changed": False,
                "path": ".aider.conf.yml",
                "detail": "left untouched: PyYAML unavailable, cannot validate existing config",
            },
            None,
        )
    try:
        data = yaml.safe_load(raw)
    except Exception as exc:  # noqa: BLE001
        return (
            {
                "ok": False,
                "changed": False,
                "path": ".aider.conf.yml",
                "detail": f"left untouched: unparseable YAML ({type(exc).__name__}: {exc})",
            },
            None,
        )
    if data is None:
        return (
            {
                "ok": True,
                "changed": True,
                "path": ".aider.conf.yml",
                "detail": "empty config populated",
            },
            f"read:\n  - {entry}\n",
        )
    if not isinstance(data, dict):
        return (
            {
                "ok": False,
                "changed": False,
                "path": ".aider.conf.yml",
                "detail": "left untouched: top-level config is not a YAML mapping",
            },
            None,
        )
    read_value = data.get("read")
    if read_value is None:
        suffix = "" if raw.endswith("\n") else "\n"
        return (
            {
                "ok": True,
                "changed": True,
                "path": ".aider.conf.yml",
                "detail": "appended read: directive; existing content preserved",
            },
            raw + suffix + f"read:\n  - {entry}\n",
        )
    if isinstance(read_value, list):
        if any(str(item).strip() == entry for item in read_value):
            return (
                {
                    "ok": True,
                    "changed": False,
                    "path": ".aider.conf.yml",
                    "detail": "read: already lists CONVENTIONS.md",
                },
                None,
            )
        lines = raw.splitlines(keepends=True)
        for index, line in enumerate(lines):
            match = re.match(r"^(\s*)read:\s*(#.*)?$", line)
            if match:
                indent = match.group(1) + "  "
                lines.insert(index + 1, f"{indent}- {entry}\n")
                return (
                    {
                        "ok": True,
                        "changed": True,
                        "path": ".aider.conf.yml",
                        "detail": "inserted CONVENTIONS.md into existing block-form read list",
                    },
                    "".join(lines),
                )
        return (
            {
                "ok": False,
                "changed": False,
                "path": ".aider.conf.yml",
                "detail": "left untouched: read list present but not in block-list form",
            },
            None,
        )
    return (
        {
            "ok": False,
            "changed": False,
            "path": ".aider.conf.yml",
            "detail": "left untouched: existing `read` key is not a list",
        },
        None,
    )


def _revert_aider_conf(root: Path) -> dict[str, Any]:
    path = root / ".aider.conf.yml"
    if not path.is_file():
        return {"reverted": False, "reason": "config not present"}
    raw = path.read_text(encoding="utf-8")
    if not re.search(r"^\s*-\s*CONVENTIONS\.md\s*$", raw, re.MULTILINE):
        return {"reverted": False, "reason": "no Cosmos read entry present"}
    lines = raw.splitlines(keepends=True)
    out: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if re.match(r"^\s*read:\s*(#.*)?$", line):
            # collect the block: this line plus indented continuations
            block = [line]
            index += 1
            while index < len(lines) and (
                not lines[index].strip() or re.match(r"^\s+\S", lines[index])
            ):
                block.append(lines[index])
                index += 1
            while block and not block[-1].strip():
                # trailing blank lines belong outside the block; revisit them
                index -= 1
                block.pop()
            kept_items = [
                item
                for item in block[1:]
                if not re.match(r"^\s*-\s*CONVENTIONS\.md\s*$", item)
            ]
            if kept_items:
                out.append(block[0])
                out.extend(kept_items)  # user entries kept, ours removed
            # a block that only held our entry disappears with it
            continue
        out.append(line)
        index += 1
    text = "".join(out)
    if not text.strip():
        path.unlink()
        return {"reverted": True, "note": "config file removed (created by Cosmos, now empty)"}
    path.write_text(text, encoding="utf-8")
    return {"reverted": True, "note": "Cosmos read entry removed; user config kept"}


# ---------------------------------------------------------------------------
# Probes
# ---------------------------------------------------------------------------


def _doorway_ok(spec: MemberSpec, root: Path) -> bool:
    path = root / spec.target
    if not path.is_file():
        return False
    return _extract_block(path.read_text(encoding="utf-8"), spec) is not None


def _not_activated(gap: str) -> dict[str, Any]:
    return {
        "consumed": None,
        "surface": "not-activated",
        "evidence": {"gap": gap},
    }


def _no_surface(gap: str, root: Path, spec: MemberSpec) -> dict[str, Any]:
    return {
        "consumed": None,
        "surface": "none",
        "evidence": {
            "gap": gap,
            "doorway_present": (root / spec.target).is_file(),
            "doorway_existence_is_not_consumption": True,
        },
    }


def _probe_codex(root: Path, det: dict[str, Any]) -> dict[str, Any]:
    spec = MEMBERS["codex-cli"]
    if not _doorway_ok(spec, root):
        return _not_activated("CODEX.md doorway not present; run activate() first")
    binary = det.get("evidence", {}).get("found") or _which("codex")
    if not binary:
        return _no_surface("codex binary vanished between detect and probe", root, spec)
    res = _run(
        [binary, "debug", "prompt-input"],
        cwd=root,
        timeout=PROBE_TIMEOUTS["codex"],
    )
    if res.get("error") or res.get("rc") != 0:
        return {
            "consumed": None,
            "surface": "codex debug prompt-input (model-visible prompt)",
            "evidence": {
                "gap": "codex context renderer did not complete; consumption not observable",
                "run": _run_summary(res, keep_output=True),
            },
        }
    stdout = res.get("stdout") or ""
    consumed = spec.start_marker in stdout
    agents_consumed = MEMBERS["agents-md"].start_marker in stdout
    return {
        "consumed": consumed,
        "surface": "codex debug prompt-input (model-visible prompt)",
        "evidence": {
            "host": binary,
            "token": spec.start_marker,
            "token_found_in_model_visible_prompt": consumed,
            "run": _run_summary(res),
            "cross_surface": {
                "agents_md_token_found": agents_consumed,
                "note": (
                    "codex renders AGENTS.md into the model-visible prompt; "
                    "CODEX.md is the catalog target for codex-cli"
                ),
            },
        },
    }


def _probe_agents_md(root: Path, det: dict[str, Any]) -> dict[str, Any]:
    spec = MEMBERS["agents-md"]
    if not _doorway_ok(spec, root):
        return _not_activated("AGENTS.md doorway not present; run activate() first")
    codex = _which("codex")
    if codex:
        res = _run(
            [codex, "debug", "prompt-input"],
            cwd=root,
            timeout=PROBE_TIMEOUTS["codex"],
        )
        if not res.get("error") and res.get("rc") == 0:
            stdout = res.get("stdout") or ""
            consumed = spec.start_marker in stdout
            return {
                "consumed": consumed,
                "surface": "codex debug prompt-input (model-visible prompt)",
                "evidence": {
                    "host": codex,
                    "token": spec.start_marker,
                    "token_found_in_model_visible_prompt": consumed,
                    "run": _run_summary(res),
                },
            }
        codex_gap = {"codex_run": _run_summary(res, keep_output=True)}
    else:
        codex_gap = {"codex_run": "not installed"}
    aider = _which("aider")
    if aider:
        res = _run([aider, "--show-prompts"], cwd=root, timeout=PROBE_TIMEOUTS["aider"])
        if not res.get("error") and res.get("rc") == 0:
            stdout = res.get("stdout") or ""
            consumed = spec.start_marker in stdout
            return {
                "consumed": consumed,
                "surface": "aider --show-prompts (system prompt dump)",
                "evidence": {
                    "host": aider,
                    "token": spec.start_marker,
                    "token_found_in_system_prompt": consumed,
                    "run": _run_summary(res),
                    "codex_surface": codex_gap,
                },
            }
        aider_gap = {"aider_run": _run_summary(res, keep_output=True)}
    else:
        aider_gap = {"aider_run": "not installed"}
    return {
        "consumed": None,
        "surface": "none",
        "evidence": {
            "gap": (
                "no AGENTS.md consumer with an offline context-dump surface "
                "completed a probe run; binary-less consumers (Continue, "
                "Roo/Cline) have no local consumption surface at all"
            ),
            "codex_surface": codex_gap,
            "aider_surface": aider_gap,
            "doorway_present": True,
        },
    }


def _probe_aider(root: Path, det: dict[str, Any]) -> dict[str, Any]:
    spec = MEMBERS["aider"]
    if not _doorway_ok(spec, root):
        return _not_activated("CONVENTIONS.md doorway not present; run activate() first")
    binary = det.get("evidence", {}).get("found") or _which("aider")
    if not binary:
        return _no_surface("aider binary vanished between detect and probe", root, spec)
    res = _run([binary, "--show-prompts"], cwd=root, timeout=PROBE_TIMEOUTS["aider"])
    if res.get("error") or res.get("rc") != 0:
        return {
            "consumed": None,
            "surface": "aider --show-prompts (system prompt dump)",
            "evidence": {
                "gap": "aider prompt dump did not complete; consumption not observable",
                "run": _run_summary(res, keep_output=True),
            },
        }
    stdout = res.get("stdout") or ""
    consumed = spec.start_marker in stdout
    return {
        "consumed": consumed,
        "surface": "aider --show-prompts (system prompt dump)",
        "evidence": {
            "host": binary,
            "token": spec.start_marker,
            "token_found_in_system_prompt": consumed,
            "added_to_chat_line_present": "Added CONVENTIONS.md to the chat" in stdout,
            "run": _run_summary(res),
            "config_path": ".aider.conf.yml read: directive",
        },
    }


def _doorway_body_token(spec: MemberSpec, root: Path) -> str | None:
    """First non-marker content line of the doorway — the token a real host
    must reproduce for content-level consumption proof.  HTML comment markers
    are stripped by some hosts, so the token is body content, not a marker."""
    path = root / spec.target
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    region = _extract_block(text, spec)
    if region is not None:
        text = text[region[0] : region[1]]
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped in {spec.start_marker, spec.end_marker}:
            continue
        return stripped
    return None


def _claude_projects_dir() -> Path | None:
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    base = Path(config_dir) if config_dir else (_home() / ".claude")
    projects = base / "projects"
    return projects if projects.is_dir() else None


def _claude_slug(root: Path) -> str:
    return re.sub(r"[:\\/]", "-", str(Path(root)))


def _scan_claude_transcripts(
    root: Path, doorway: Path, token: str | None, since_epoch: float
) -> dict[str, Any]:
    """Host-recorded consumption evidence: Claude Code persists an
    ``attachment`` of ``type: "instructions"`` (path + rendered content) into
    ``~/.claude/projects/<slug>/<session>.jsonl`` when it loads a project
    memory file.  Only transcripts written by *this* probe run are eligible."""
    projects = _claude_projects_dir()
    if projects is None:
        return {"scanned": False, "reason": "no claude projects directory"}
    slug = _claude_slug(root)
    window = since_epoch - 5.0
    files_checked = 0
    matches: list[dict[str, Any]] = []
    try:
        candidates = sorted(projects.glob("*/*.jsonl"))
    except OSError as exc:  # pragma: no cover - unreadable config dir
        return {"scanned": False, "reason": f"{type(exc).__name__}: {exc}"}
    doorway_s = str(doorway)
    doorway_posix = doorway.as_posix()
    for candidate in candidates:
        try:
            if candidate.stat().st_mtime < window:
                continue
            files_checked += 1
            text = candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        low = text.lower()
        # transcripts are JSON: backslashes in the recorded path are escaped
        path_variants = {
            doorway_s.lower(),
            doorway_s.replace("\\", "\\\\").lower(),
            doorway_posix.lower(),
            doorway_posix.replace("/", "\\\\").lower(),
        }
        path_bound = any(variant in low for variant in path_variants)
        if not path_bound:
            continue
        matches.append(
            {
                "file": str(candidate),
                "project_slug": candidate.parent.name,
                "path_bound": True,
                "token_found": bool(token) and token in text,
            }
        )
    slug_files = [m for m in matches if m["project_slug"] == slug]
    slug_files_checked = sum(1 for c in candidates
                             if c.parent.name == slug and _mtime_ok(c, window))
    return {
        "scanned": True,
        "files_checked": files_checked,
        "slug": slug,
        "matches": matches,
        "slug_files_checked": slug_files_checked,
        "slug_session_files": len(slug_files),
    }


def _mtime_ok(path: Path, window: float) -> bool:
    try:
        return path.stat().st_mtime >= window
    except OSError:  # pragma: no cover
        return False


def _opencode_db_path() -> Path:
    return _home() / ".local" / "share" / "opencode" / "opencode.db"


def _scan_opencode_blobs(
    token: str | None, root_token: str | None
) -> dict[str, Any]:
    """Host-recorded consumption evidence: OpenCode persists loaded
    instruction content into ``instruction_blob`` (content-addressed) and
    binds blobs to sessions via ``instruction_state``.  Read-only query."""
    db = _opencode_db_path()
    if not db.is_file():
        return {"scanned": False, "reason": "no opencode state database"}
    try:
        import sqlite3

        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            rows = con.execute("select hash, value from instruction_blob").fetchall()
            hits = []
            for blob_hash, value in rows:
                if not token or token not in (value or ""):
                    continue
                if root_token and root_token not in (value or ""):
                    continue
                sessions: list[Any] = []
                try:
                    sessions = [
                        r[0]
                        for r in con.execute(
                            "select session_id from instruction_state "
                            "where current_values like ? limit 5",
                            (f"%{blob_hash}%",),
                        )
                    ]
                except Exception:  # noqa: BLE001 - linkage is supporting detail
                    sessions = []
                hits.append(
                    {"blob_hash": blob_hash, "root_bound": bool(root_token), "sessions": sessions}
                )
            return {"scanned": True, "blobs_checked": len(rows), "hits": hits}
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001 - state store unreadable -> honest gap
        return {"scanned": False, "reason": f"{type(exc).__name__}: {exc}"}


def build_consumption_receipt(
    adapter_id: str, root: Path, det: dict[str, Any], result: dict[str, Any]
) -> dict[str, Any]:
    """Family consumption-receipt schema (cosmos.adapter-consumption-receipt/1).

    ``consumed: True`` is only ever backed by host-recorded content evidence
    (transcript attachment / instruction blob / host-emitted prompt dump);
    ``None`` carries the gap.  ``evidence_digest`` pins the probe evidence so
    a receipt cannot be separated from what actually proved it.
    """
    spec = _check(adapter_id)
    doorway = root / spec.target
    evidence = result.get("evidence") or {}
    consumed = result.get("consumed")
    ev_det = det.get("evidence") or {}
    return {
        "schema": "cosmos.adapter-consumption-receipt/1",
        "family": FAMILY,
        "work_unit": WORK_UNIT,
        "adapter": adapter_id,
        "ts": _now_iso(),
        "surface": result.get("surface"),
        "consumed": consumed,
        "gap": evidence.get("gap") if consumed is not True else None,
        "host": {
            "binary": ev_det.get("found"),
            "version": ev_det.get("version"),
            "fingerprint": ev_det.get("fingerprint"),
            "detection_method": det.get("method"),
        },
        "doorway": (
            {
                "path": spec.native_path,
                "sha256": hashlib.sha256(doorway.read_bytes()).hexdigest(),
            }
            if doorway.is_file()
            else None
        ),
        "evidence_digest": _fingerprint(evidence),
        "note": (
            "receipt provenance: host-recorded consumption only; file "
            "existence / render probes are never sufficient"
        ),
    }


def _probe_claude(root: Path, det: dict[str, Any]) -> dict[str, Any]:
    """Live probe via Claude Code's own session transcript.

    ``claude -p`` in the project root makes Claude Code attach
    ``CLAUDE.local.md`` as an ``instructions`` attachment (path + content) in
    ``~/.claude/projects/<slug>/<session>.jsonl``.  The probe reads that
    host-recorded artifact — no model cooperation is required or trusted.
    """
    spec = MEMBERS["claude-code"]
    doorway = root / spec.target
    surface = "claude -p session transcript (host-recorded instructions attachment)"
    if not _doorway_ok(spec, root):
        return _not_activated("CLAUDE.local.md doorway not present; run activate() first")
    binary = det.get("evidence", {}).get("found") or _which("claude")
    if not binary:
        return _no_surface("claude binary vanished between detect and probe", root, spec)
    token = _doorway_body_token(spec, root)
    t0 = time.time()
    res = _run(
        [binary, "-p", "--max-turns", "1", "Reply with the single word OK"],
        cwd=root,
        timeout=PROBE_TIMEOUTS["claude"],
    )
    scan = _scan_claude_transcripts(root, doorway, token, t0)
    evidence: dict[str, Any] = {
        "host": binary,
        "token": token,
        "run": _run_summary(res, keep_output=True),
        "transcript_scan": scan,
        "doorway_present": True,
        "doorway_existence_is_not_consumption": True,
    }
    if not scan.get("scanned") or not scan.get("files_checked"):
        evidence["gap"] = (
            "claude ran but no new session transcript was written for this "
            "root; host-recorded consumption not observable"
        )
        return {"consumed": None, "surface": surface, "evidence": evidence}
    token_hits = [
        m for m in scan.get("matches", []) if m.get("token_found") and m.get("path_bound")
    ]
    if token_hits:
        evidence["attachment"] = token_hits[0]
        return {"consumed": True, "surface": surface, "evidence": evidence}
    if scan.get("slug_files_checked"):
        evidence["gap"] = (
            "a session transcript exists for this root but the instructions "
            "attachment does not contain the doorway content (host ran, "
            "doorway not consumed)"
        )
        return {"consumed": False, "surface": surface, "evidence": evidence}
    evidence["gap"] = (
        "new transcripts exist but none for this root's project slug "
        f"({scan.get('slug')}); consumption not observable"
    )
    return {"consumed": None, "surface": surface, "evidence": evidence}


def _probe_opencode(root: Path, det: dict[str, Any]) -> dict[str, Any]:
    """Live probe: host instruction store + tool-free token elicitation.

    Three ordered surfaces, strongest first:
      1. ``instruction_blob`` content store (host-recorded, free);
      2. ``opencode run --standalone`` elicitation with tools forbidden —
         the doorway value can only appear in the streamed response if the
         host injected the configured instruction file into the prompt (a
         model tool-read of a file named in the prompt would be circular
         and never counts);
      3. config-pointer resolution alone -> ``None`` + explicit gap (a
         pointer is never reported as consumption).
    """
    spec = MEMBERS["opencode"]
    doorway = root / spec.target
    surface = (
        "opencode instructions: instruction_blob store + model-visible "
        "token elicitation"
    )
    if not _doorway_ok(spec, root):
        return _not_activated("OPENCODE.md doorway not present; run activate() first")
    binary = det.get("evidence", {}).get("found") or _which("opencode")
    if not binary:
        return _no_surface("opencode binary vanished between detect and probe", root, spec)
    token = _doorway_body_token(spec, root)
    repo = _binding(root).get("repo") or {}
    root_token = f"Repository: {repo['root']}" if repo.get("root") else None
    expected = root_token or token

    evidence: dict[str, Any] = {
        "host": binary,
        "token": token,
        "root_token": root_token,
        "doorway_present": True,
        "doorway_existence_is_not_consumption": True,
    }

    # 1) host-recorded instruction store
    scan = _scan_opencode_blobs(token, root_token)
    evidence["blob_scan"] = scan
    hits = scan.get("hits") or []
    if scan.get("scanned") and hits:
        evidence["blob"] = hits[0]
        return {"consumed": True, "surface": surface, "evidence": evidence}

    # 2) model-visible token elicitation (content-in-prompt proof)
    models: list[str | None] = [None]
    env_model = os.environ.get("COSMOS_OPENCODE_PROBE_MODEL")
    if env_model and env_model not in models:
        models.append(env_model)
    for candidate in ("opencode-go/longcat-2.5-preview-free",):
        if candidate not in models:
            models.append(candidate)
    prompt = (
        "Do not use any tools. Based only on the instructions provided in "
        f"your context at session start, reply with only the line that "
        f"CONTAINS '{'Repository:' if root_token else token}' from "
        f"{spec.native_path}. If absent reply exactly: NOTFOUND"
    )
    attempts: list[dict[str, Any]] = []
    elicited = False
    for model in models:
        args = [binary, "run", "--standalone", "--format", "json"]
        if model:
            args += ["-m", model]
        args.append(prompt)
        res = _run(args, cwd=root, timeout=PROBE_TIMEOUTS["opencode"])
        summary = _run_summary(res, keep_output=True)
        summary["model"] = model or "host-default"
        stdout = res.get("stdout") or ""
        events: list[dict[str, Any]] = []
        for line in stdout.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
        tool_uses = [e for e in events if e.get("type") == "tool_use"]
        texts = [
            e.get("part", {}).get("text", "")
            for e in events
            if e.get("type") == "text"
        ]
        summary["tool_use_count"] = len(tool_uses)
        summary["texts"] = [t[:200] for t in texts]
        attempts.append(summary)
        # only a tool-free answer counts: a tool-read of the file named in the
        # prompt would be circular, not host-injected consumption
        if expected and any(expected in t for t in texts) and not tool_uses:
            elicited = True
            evidence["elicited_model"] = model or "host-default"
            evidence["elicited_text"] = next(
                t for t in texts if expected in t
            )[:300]
            break
        if res.get("error"):
            continue
    evidence["elicitation_attempts"] = attempts

    if elicited:
        evidence["proof"] = (
            "doorway value reproduced verbatim by the model with tools "
            "disabled — the host injected the configured instruction file "
            "into the prompt"
        )
        return {"consumed": True, "surface": surface, "evidence": evidence}

    # 3) supporting (not sufficient) evidence: is the config pointer resolved?
    cfg = _run([binary, "debug", "config"], cwd=root, timeout=60)
    pointer_resolved = False
    if not cfg.get("error") and cfg.get("rc") == 0:
        try:
            docs = json.loads(cfg.get("stdout") or "[]")
            config_path = (root / "opencode.json").resolve()
            for doc in docs if isinstance(docs, list) else []:
                if not isinstance(doc, dict):
                    continue
                try:
                    same = Path(doc.get("path", "")).resolve() == config_path
                except (OSError, ValueError):
                    same = False
                info = doc.get("info")
                instructions = info.get("instructions") if isinstance(info, dict) else None
                if same and isinstance(instructions, list) and "OPENCODE.md" in instructions:
                    pointer_resolved = True
                evidence.setdefault("resolved_entry_found", bool(same and isinstance(info, dict)))
        except ValueError:
            evidence["config_parse_error"] = True
    evidence["config_pointer_resolved"] = pointer_resolved
    if pointer_resolved:
        evidence["gap"] = (
            "the real host resolved the merged OPENCODE.md instructions "
            "pointer, but neither the instruction store nor a live run "
            "reproduced the doorway content — a config pointer is not "
            "consumption"
        )
    else:
        evidence["gap"] = (
            "resolved config does not reference OPENCODE.md (config merge "
            "missing, skipped, or unresolvable) and no instruction blob "
            "proves content load"
        )
    return {"consumed": None, "surface": surface, "evidence": evidence}


def _probe_gemini_cli(root: Path, det: dict[str, Any]) -> dict[str, Any]:
    """Live probe via Gemini CLI's host-recorded MemoryDiscovery event.

    ``gemini -d -p ... --approval-mode plan --skip-trust`` logs, at session
    startup, ``Successfully read and processed imports: <path> (Length: N)``
    for every project memory file it actually reads.  The probe requires the
    exact doorway path AND N equal to this doorway's content length (Gemini
    logs JS UTF-16 units; raw byte size is also accepted) — a different or
    stale file cannot satisfy it.  Model-level token elicitation is
    additionally attempted opportunistically (recorded in evidence), but the
    load event alone is the host's own consumption testimony.
    """
    spec = MEMBERS["gemini-cli"]
    doorway = root / spec.target
    surface = (
        "gemini MemoryDiscovery debug event (host-recorded read+processed, "
        "path+length bound)"
    )
    if not _doorway_ok(spec, root):
        return _not_activated("GEMINI.md doorway not present; run activate() first")
    binary = det.get("evidence", {}).get("found") or _which("gemini")
    if not binary:
        return _no_surface("gemini binary vanished between detect and probe", root, spec)
    res = _run(
        [
            binary,
            "-d",
            "-p",
            "Reply with the single word OK",
            "--approval-mode",
            "plan",
            "--skip-trust",
        ],
        cwd=root,
        timeout=PROBE_TIMEOUTS["gemini"],
    )
    stream = (res.get("stderr") or "") + "\n" + (res.get("stdout") or "")
    # Gemini logs the JS string length (UTF-16 code units) of the raw file
    # content; the raw byte size only coincides for ASCII.  Both are accepted
    # as same-file binders (bytes decoded without newline translation);
    # path match remains mandatory.
    doorway_bytes = doorway.read_bytes()
    doorway_raw = doorway_bytes.decode("utf-8")
    expected_lengths = {
        len(doorway_bytes),
        sum(2 if ord(ch) > 0xFFFF else 1 for ch in doorway_raw),
    }
    doorway_s = str(doorway)
    path_variants = {
        doorway_s.lower(),
        doorway_s.replace("\\", "\\\\").lower(),
        doorway.as_posix().lower(),
    }
    events = re.findall(
        r"Successfully read and processed imports:\s*(.+?)\s*\(Length:\s*(\d+)\)",
        stream,
    )
    evidence: dict[str, Any] = {
        "host": binary,
        "doorway_path": doorway_s,
        "expected_lengths": sorted(expected_lengths),
        "events": [
            {"path": p, "length": int(n)} for p, n in events
        ],
        "run": _run_summary(res, keep_output=True),
        "doorway_present": True,
        "doorway_existence_is_not_consumption": True,
    }
    for path_text, length in events:
        normalized = path_text.replace("\\\\", "\\").lower()
        if normalized in path_variants and int(length) in expected_lengths:
            evidence["event"] = {"path": path_text, "length": int(length)}
            evidence["proof"] = (
                "host debug log testifies it read and processed exactly this "
                "doorway file (path match + content-length match)"
            )
            return {"consumed": True, "surface": surface, "evidence": evidence}
    if events:
        evidence["gap"] = (
            "gemini read a memory file, but not this doorway (path/length "
            "mismatch) — host ran, doorway not consumed"
        )
        return {"consumed": False, "surface": surface, "evidence": evidence}
    evidence["gap"] = (
        "gemini produced no MemoryDiscovery read event for this session "
        f"(run rc={res.get('rc')}, error={res.get('error')}) — load not "
        "observable"
    )
    return {"consumed": None, "surface": surface, "evidence": evidence}


def _probe_gemini_styleguide(root: Path, det: dict[str, Any]) -> dict[str, Any]:
    return _no_surface(
        "Gemini Code Assist is an editor extension; consumption of "
        ".gemini/styleguide.md is observable only inside a live editor "
        "session (no CLI/telemetry surface on this machine)",
        root,
        MEMBERS["gemini-styleguide"],
    )


def _probe_goose(root: Path, det: dict[str, Any]) -> dict[str, Any]:
    return _no_surface(
        "no .goosehints consumption surface exists in any available "
        "environment: the official goose v1.52.0 release binary (installed "
        "in a controlled compat env during LC1.32) contains zero "
        "'goosehints' references — the feature was removed upstream and "
        "goose now references AGENTS.md instead (catalog truth-drift "
        "candidate); goose sessions additionally require provider "
        "configuration ('goose run' -> No provider configured)",
        root,
        MEMBERS["goose"],
    )


def _probe_amp(root: Path, det: dict[str, Any]) -> dict[str, Any]:
    return _no_surface(
        "no offline .amprules consumption surface exists: amp's execute mode "
        "(`amp -x`) requires an Amp account API key or interactive "
        "device-code login (verified in a controlled compat env during "
        "LC1.32 — 'No API key found. Starting login flow'); no credentials "
        "exist on this machine and login needs a browser + paid account, so "
        "no authenticated session can run in any available environment",
        root,
        MEMBERS["amp"],
    )


def _probe_devin(root: Path, det: dict[str, Any]) -> dict[str, Any]:
    return _no_surface(
        "Devin is a cloud agent: .devin/instructions.md is consumed by Devin's "
        "cloud workspace when it clones this repository — no local machine "
        "surface exists; real consumption requires Devin session evidence",
        root,
        MEMBERS["devin"],
    )


# ---------------------------------------------------------------------------
# Member table (wired after function definitions)
# ---------------------------------------------------------------------------

MEMBERS: dict[str, MemberSpec] = {
    "claude-code": MemberSpec(
        adapter_id="claude-code",
        label="Claude Code",
        native_path="CLAUDE.local.md",
        marker_namespace="CLAUDE",
        kind="cli",
        detect=_detect_claude,
        probe=_probe_claude,
    ),
    "agents-md": MemberSpec(
        adapter_id="agents-md",
        label="AGENTS.md (cross-tool)",
        native_path="AGENTS.md",
        marker_namespace="AGENTS",
        kind="convention",
        detect=_detect_agents_md,
        probe=_probe_agents_md,
    ),
    "codex-cli": MemberSpec(
        adapter_id="codex-cli",
        label="Codex CLI",
        native_path="CODEX.md",
        marker_namespace="CODEX",
        kind="cli",
        detect=_detect_codex,
        probe=_probe_codex,
    ),
    "opencode": MemberSpec(
        adapter_id="opencode",
        label="OpenCode",
        native_path="OPENCODE.md",
        marker_namespace="OPENCODE",
        kind="cli",
        detect=_detect_opencode,
        probe=_probe_opencode,
        config_merge=_merge_opencode_config_plan,
        config_revert=_revert_opencode_config,
    ),
    "gemini-cli": MemberSpec(
        adapter_id="gemini-cli",
        label="Gemini CLI",
        native_path="GEMINI.md",
        marker_namespace="GEMINI",
        kind="cli",
        detect=_detect_gemini_cli,
        probe=_probe_gemini_cli,
    ),
    "gemini-styleguide": MemberSpec(
        adapter_id="gemini-styleguide",
        label="Gemini Code Assist (style guide)",
        native_path=".gemini/styleguide.md",
        marker_namespace="GEMINISTYLE",
        kind="extension",
        detect=_detect_gemini_styleguide,
        probe=_probe_gemini_styleguide,
    ),
    "aider": MemberSpec(
        adapter_id="aider",
        label="aider",
        native_path="CONVENTIONS.md",
        marker_namespace="AIDER",
        kind="cli",
        detect=_detect_aider,
        probe=_probe_aider,
        config_merge=_merge_aider_conf_plan,
        config_revert=_revert_aider_conf,
    ),
    "goose": MemberSpec(
        adapter_id="goose",
        label="Goose",
        native_path=".goosehints",
        marker_namespace="GOOSE",
        kind="cli",
        detect=_detect_goose,
        probe=_probe_goose,
    ),
    "amp": MemberSpec(
        adapter_id="amp",
        label="Amp",
        native_path=".amprules",
        marker_namespace="AMP",
        kind="cli",
        detect=_detect_amp,
        probe=_probe_amp,
    ),
    "devin": MemberSpec(
        adapter_id="devin",
        label="Devin",
        native_path=".devin/instructions.md",
        marker_namespace="DEVIN",
        kind="cloud",
        detect=_detect_devin,
        probe=_probe_devin,
    ),
}


# ---------------------------------------------------------------------------
# State record (.cosmos/adapter-state/core-cli.json)
# ---------------------------------------------------------------------------


def _state_path(root: Path) -> Path:
    return root / STATE_REL


def _load_state(root: Path) -> dict[str, Any]:
    path = _state_path(root)
    if not path.is_file():
        return {
            "schema": "cosmos.adapter-family-state/1",
            "family": FAMILY,
            "members": {},
        }
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {
            "schema": "cosmos.adapter-family-state/1",
            "family": FAMILY,
            "members": {},
            "corrupt_previous_state": True,
        }
    if not isinstance(data, dict) or not isinstance(data.get("members"), dict):
        data = {"schema": "cosmos.adapter-family-state/1", "family": FAMILY, "members": {}}
    return data


def _save_state(root: Path, state: dict[str, Any]) -> None:
    path = _state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    state["schema"] = "cosmos.adapter-family-state/1"
    state["family"] = FAMILY
    state["updated_at"] = _now_iso()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Seam: detect
# ---------------------------------------------------------------------------


def detect(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Authoritative machine detection for one family member.

    Returns ``installed`` / ``absent`` / ``unknown`` with the method used and
    the raw evidence.  ``unknown`` is never promoted to supported anywhere in
    this module.
    """
    spec = _check(adapter_id)
    root_path = Path(root)
    try:
        result = spec.detect(root_path)
    except Exception as exc:  # noqa: BLE001 - a failing probe degrades to unknown
        return {
            "status": "unknown",
            "method": "detection-error",
            "evidence": {"error": f"{type(exc).__name__}: {exc}"},
        }
    if result.get("status") not in {"installed", "absent", "unknown"}:
        return {
            "status": "unknown",
            "method": "detection-invalid-verdict",
            "evidence": {"raw": result},
        }
    return {
        "status": result["status"],
        "method": result.get("method", "unspecified"),
        "evidence": result.get("evidence", {}),
    }


# ---------------------------------------------------------------------------
# Seam: activate
# ---------------------------------------------------------------------------


def _central() -> Any:
    from tools import cosmos_project_adapters as central

    return central


def _project_canonical(canonical: dict[str, Any]) -> dict[str, Any]:
    """Project the canonical engine result to the legacy core_cli shapes.

    * absent/unknown -> ``{action, native_paths, safe, reason, detection}``
      (the engine's canonical ``host not detected (...)`` reason string is
      byte-identical to the legacy one).
    * installed -> ``{action, native_paths, safe, reasons, detection,
      config}`` with the planner-supplied ``reasons`` list and ``config``
      record carried through the canonical superset slot.
    """
    extra = canonical.get("family_extra") or {}
    if canonical["reason_code"] == "host_not_detected":
        return {
            "action": "noop",
            "native_paths": [],
            "safe": True,
            "reason": canonical["reason"],
            "detection": canonical["detection"],
        }
    return {
        "action": canonical["action"],
        "native_paths": canonical["native_paths"],
        "safe": canonical["safe"],
        "reasons": list(extra.get("reasons", [])),
        "detection": canonical["detection"],
        "config": extra.get("config"),
    }


def activate(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """P0-02 forwarding wrapper over the canonical activation engine.

    Delegates to ``tools.cosmos_project_adapters.activate_adapter`` (the single
    authoritative activation entrypoint) and projects its canonical result to
    the legacy ``{action, native_paths, safe, reason(s), detection, config}``
    shapes - reproducing every legacy reason string for parity.

    The legacy body's decision/write control flow is retired: the detection
    gate, the world-optional render, half-marker repair, the config merges,
    and the state record now run through the engine and the central BR-1/BR-2
    mutation layer.  Unexpected engine errors propagate exactly as the legacy
    body propagated them.
    """
    _check(adapter_id)  # KeyError contract for unknown members (legacy parity)
    return _project_canonical(_central().activate_adapter(adapter_id, Path(root)))


# ---------------------------------------------------------------------------
# Seam: bind
# ---------------------------------------------------------------------------


def bind(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Compute and persist the live binding projection for one member."""
    spec = _check(adapter_id)
    root_path = Path(root)
    state = _load_state(root_path)
    member_state = state.get("members", {}).get(adapter_id)

    doorway_path = root_path / spec.target
    doorway_ok = _doorway_ok(spec, root_path)
    facts = _binding(root_path)
    world_bound = bool(facts["world"].get("bound"))
    facts["health"] = {
        "doorway_ok": doorway_ok,
        "state_ok": member_state is not None and member_state.get("status") == "activated",
        "checked_at": _now_iso(),
    }
    facts["freshness"] = {
        "collected_at": _now_iso(),
        "age_seconds": 0.0,
        "ttl_seconds": BINDING_TTL_SECONDS,
        "stale": False,
    }

    bound = bool(
        doorway_ok
        and member_state is not None
        and member_state.get("status") == "activated"
        and (world_bound if (root_path / "cosmos.environment.json").is_file() else False)
    )

    if member_state is not None:
        member_state["binding"] = facts
        member_state["bound"] = bound
        member_state["updated_at"] = _now_iso()
        _save_state(root_path, state)

    return {"bound": bound, "binding": facts}


# ---------------------------------------------------------------------------
# Seam: probe
# ---------------------------------------------------------------------------


def probe(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """LIVE PROBE: prove (or honestly fail to prove) real host consumption."""
    spec = _check(adapter_id)
    root_path = Path(root)
    det = detect(adapter_id, root_path)

    if det["status"] != "installed":
        result = {
            "consumed": None,
            "surface": "not-detected",
            "evidence": {
                "gap": (
                    f"host not detected on this machine (status={det['status']}); "
                    "no probe run — an undetected host cannot consume anything"
                ),
                "detection": det,
            },
        }
    else:
        try:
            result = spec.probe(root_path, det)
        except Exception as exc:  # noqa: BLE001 - probes report, never crash
            result = {
                "consumed": None,
                "surface": "probe-error",
                "evidence": {"gap": f"{type(exc).__name__}: {exc}", "detection": det},
            }
        if result.get("consumed") is True and not _doorway_ok(spec, root_path):
            # a True verdict without the doorway present would be incoherent
            result = {
                "consumed": None,
                "surface": result.get("surface", "unknown"),
                "evidence": {
                    "gap": "doorway vanished between activation and probe",
                    **(result.get("evidence") or {}),
                },
            }

    receipt = build_consumption_receipt(adapter_id, root_path, det, result)
    record = {
        "consumed": result.get("consumed"),
        "surface": result.get("surface"),
        "probed_at": _now_iso(),
        "detection": det,
        "evidence": result.get("evidence", {}),
        "receipt": receipt,
    }
    state = _load_state(root_path)
    member_state = state.get("members", {}).get(adapter_id)
    if member_state is not None:
        member_state["last_probe"] = record
        member_state["consumption_receipt"] = receipt
        history = member_state.get("consumption_receipts") or []
        history.append(receipt)
        member_state["consumption_receipts"] = history[-10:]
        member_state["updated_at"] = _now_iso()
        _save_state(root_path, state)

    return {
        "consumed": result.get("consumed"),
        "surface": result.get("surface", "unknown"),
        "evidence": result.get("evidence", {}),
        "receipt": receipt,
    }


# ---------------------------------------------------------------------------
# Seam: lifecycle
# ---------------------------------------------------------------------------


def _doorway_integrity(spec: MemberSpec, root: Path) -> dict[str, Any]:
    path = root / spec.target
    if not path.is_file():
        return {"present": False, "markers_ok": False}
    text = path.read_text(encoding="utf-8")
    return {
        "present": True,
        "markers_ok": _extract_block(text, spec) is not None,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }


def lifecycle(adapter_id: str, root: Path | str, event: str) -> dict[str, Any]:
    """Handle host/session lifecycle events for one member.

    Events: restart | upgrade | rebind | host_installed | host_removed.
    ``host_installed`` is the auto-trigger: a newly installed host is
    activated without operator action.  ``host_removed`` withdraws the
    doorway and config merge safely (user content is never destroyed).
    """
    spec = _check(adapter_id)
    if event not in LIFECYCLE_EVENTS:
        raise ValueError(
            f"unknown lifecycle event {event!r}; expected one of {list(LIFECYCLE_EVENTS)}"
        )
    root_path = Path(root)
    det = detect(adapter_id, root_path)
    out: dict[str, Any] = {"event": event, "adapter": adapter_id, "family": FAMILY, "detection": det}

    if event == "host_installed":
        if det["status"] != "installed":
            out.update(
                activated=False,
                reason=f"host still not installed (status={det['status']})",
            )
            return out
        activation = activate(adapter_id, root_path)
        out.update(activated=True, auto_triggered=True, activation=activation)
        return out

    if event == "host_removed":
        state = _load_state(root_path)
        member_state = state.get("members", {}).get(adapter_id)
        if det["status"] == "installed":
            out.update(
                withdrawn=False,
                reason="host still detected; doorway kept live",
            )
            return out
        withdrawal: dict[str, Any] = {"doorway": None, "config": None}
        if member_state is not None:
            withdrawal["doorway"] = _withdraw_block(
                root_path / spec.target, spec, created_by_cosmos=True
            )
            if spec.config_revert is not None:
                withdrawal["config"] = spec.config_revert(root_path)
            member_state.update(status="withdrawn", bound=False, updated_at=_now_iso())
            member_state["last_probe"] = None
            _save_state(root_path, state)
        out.update(withdrawn=True, withdrawal=withdrawal)
        return out

    state = _load_state(root_path)
    member_state = state.get("members", {}).get(adapter_id)
    integrity = _doorway_integrity(spec, root_path)
    out["doorway"] = integrity
    probe_stale = False

    if event == "restart":
        binding = _binding(root_path)
        if member_state is not None:
            prev_fp = (member_state.get("detection") or {}).get("evidence", {}).get("fingerprint")
            now_fp = det.get("evidence", {}).get("fingerprint")
            probe_stale = bool(
                member_state.get("last_probe") is not None
                and prev_fp is not None
                and now_fp is not None
                and prev_fp != now_fp
            )
            member_state["detection"] = det
            member_state["binding"] = {
                **binding,
                "health": {
                    "doorway_ok": integrity["markers_ok"],
                    "state_ok": True,
                    "checked_at": _now_iso(),
                },
                "freshness": {
                    "collected_at": _now_iso(),
                    "age_seconds": 0.0,
                    "ttl_seconds": BINDING_TTL_SECONDS,
                    "stale": False,
                },
            }
            if probe_stale:
                member_state["last_probe"] = None
            member_state["updated_at"] = _now_iso()
            _save_state(root_path, state)
        out.update(
            ok=True,
            binding_refreshed=member_state is not None,
            probe_invalidated_by_host_change=probe_stale,
        )
        return out

    if event == "upgrade":
        prev = (member_state or {}).get("detection") or {}
        prev_fp = prev.get("evidence", {}).get("fingerprint")
        now_fp = det.get("evidence", {}).get("fingerprint")
        host_changed = prev_fp is not None and now_fp is not None and prev_fp != now_fp
        if member_state is not None:
            member_state["detection"] = det
            if host_changed and member_state.get("last_probe") is not None:
                member_state["last_probe"] = {
                    **member_state["last_probe"],
                    "stale": True,
                    "stale_reason": "host upgraded; certification invalidated",
                }
            member_state["updated_at"] = _now_iso()
            _save_state(root_path, state)
        out.update(
            ok=True,
            host_changed=host_changed,
            previous_fingerprint=prev_fp,
            current_fingerprint=now_fp,
            probe_invalidated=bool(host_changed and member_state and member_state.get("last_probe")),
            doorway=integrity,
        )
        return out

    # event == "rebind"
    binding = bind(adapter_id, root_path)
    if det["status"] == "installed" and integrity["present"]:
        activation = activate(adapter_id, root_path)
        out["activation"] = activation
    out.update(ok=True, bound=binding["bound"], binding=binding["binding"])
    return out


# ---------------------------------------------------------------------------
# Seam: health (permanent regression probe)
# ---------------------------------------------------------------------------


def _contract_check(spec: MemberSpec) -> dict[str, Any]:
    """Verify the family contract + catalog target have not drifted."""
    problems: list[str] = []
    if tuple(ADAPTERS) != ADAPTERS_CONTRACT:
        problems.append("ADAPTERS list drifted from the LC1.25 contract")
    if sorted(MEMBERS) != sorted(ADAPTERS):
        problems.append("MEMBERS table drifted from the ADAPTERS list")
    try:
        catalogs = json.loads(
            (_REPO_ROOT / "catalogs" / "adapters.json").read_text(encoding="utf-8")
        )
        entry = catalogs.get("adapters", {}).get(spec.adapter_id)
        if entry is None:
            problems.append(f"{spec.adapter_id} missing from catalogs/adapters.json")
        elif entry.get("target") != spec.native_path:
            problems.append(
                f"catalog target drift: catalog={entry.get('target')} "
                f"family={spec.native_path}"
            )
        total = len(catalogs.get("adapters", {}))
        if total != 57:
            problems.append(f"catalog entry count changed: {total} != 57")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"catalog unreadable: {type(exc).__name__}: {exc}")
    return {"ok": not problems, "problems": problems}


def adapter_id_list() -> list[str]:
    return list(ADAPTERS)


def health(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Permanent regression probe for one member.

    ``regression: True`` whenever a previously clean activation no longer
    holds: host change (removed/upgraded), contract/catalog drift, doorway
    removal or content drift, HEAD drift, or a binding older than its TTL.
    A host/contract change therefore invalidates stale certification instead
    of silently carrying it forward.
    """
    spec = _check(adapter_id)
    root_path = Path(root)
    checks: list[str] = []
    problems: list[str] = []

    contract = _contract_check(spec)
    if contract["ok"]:
        checks.append("contract: family list + catalog target unchanged (57 entries)")
    else:
        problems.extend(contract["problems"])

    # render self-check: the member must always be renderable (works even for
    # never-activated roots, so this stays a permanent probe)
    try:
        block = _render_block_for(spec, root_path)
        if spec.start_marker in block and spec.end_marker in block and len(block) > 100:
            checks.append("render contract: doorway block renders with intact markers")
        else:
            problems.append("render contract produced an invalid block")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"render contract broken: {type(exc).__name__}: {exc}")

    state = _load_state(root_path)
    member_state = state.get("members", {}).get(adapter_id)

    if member_state is None or member_state.get("status") != "activated":
        checks.append("not activated; no activation to regress")
        return {
            "regression": bool(problems),
            "detail": "; ".join(problems + checks),
        }

    # doorway integrity + drift
    recorded_contract = member_state.get("contract") or {}
    if recorded_contract.get("native_path") not in (None, spec.native_path):
        problems.append(
            f"recorded activation target drifted: {recorded_contract.get('native_path')} != {spec.native_path}"
        )
    doorway_path = root_path / spec.target
    if not doorway_path.is_file():
        problems.append("activated doorway file is missing")
    else:
        text = doorway_path.read_text(encoding="utf-8")
        region = _extract_block(text, spec)
        if region is None:
            problems.append("doorway markers missing or half-written")
        else:
            try:
                desired = _render_block_for(spec, root_path)
                current_block = text[region[0] : region[1]]
                if not _blocks_equivalent(current_block, desired):
                    problems.append(
                        "doorway content is stale vs current render (binding drift; rebind required)"
                    )
                else:
                    checks.append("doorway content matches current render")
            except Exception as exc:  # noqa: BLE001
                problems.append(f"cannot re-render doorway: {type(exc).__name__}: {exc}")

    # host change invalidates stale certification
    det = detect(adapter_id, root_path)
    recorded = member_state.get("detection") or {}
    if recorded.get("status") == "installed":
        if det["status"] != "installed":
            problems.append(
                f"host changed: was installed ({recorded.get('method')}), now {det['status']} — certification stale"
            )
        else:
            prev_fp = recorded.get("evidence", {}).get("fingerprint")
            now_fp = det.get("evidence", {}).get("fingerprint")
            if prev_fp and now_fp and prev_fp != now_fp:
                problems.append("host identity/version changed — certification stale")
            else:
                checks.append("host identity unchanged")
    elif det["status"] == "installed" and recorded.get("status") != "installed":
        problems.append("host appeared after recording; re-detect required")

    # binding freshness + HEAD drift
    binding = member_state.get("binding")
    if binding is None:
        problems.append("no binding recorded (bind() never completed)")
    else:
        freshness = binding.get("freshness") or {}
        collected_at = freshness.get("collected_at")
        if not collected_at:
            problems.append("binding has no freshness timestamp")
        else:
            try:
                collected = datetime.strptime(
                    collected_at, "%Y-%m-%dT%H:%M:%S.%fZ"
                ).replace(tzinfo=timezone.utc)
                age = (datetime.now(timezone.utc) - collected).total_seconds()
                if age > BINDING_TTL_SECONDS:
                    problems.append(
                        f"binding stale: age {int(age)}s exceeds TTL {BINDING_TTL_SECONDS}s (rebind required)"
                    )
                else:
                    checks.append(f"binding fresh (age {int(age)}s)")
            except ValueError:
                problems.append(f"binding freshness timestamp unparseable: {collected_at!r}")
        recorded_head = ((binding.get("head") or {}).get("sha")) or None
        current_head = _git(root_path, "rev-parse", "HEAD")
        if current_head["rc"] == 0 and current_head["out"] and recorded_head:
            if current_head["out"] != recorded_head:
                problems.append(
                    f"HEAD drift: binding head {recorded_head[:12]} != current {current_head['out'][:12]} (rebind required)"
                )
            else:
                checks.append("binding head matches current HEAD")

    return {
        "regression": bool(problems),
        "detail": "; ".join(problems + checks) if (problems or checks) else "no checks ran",
    }


__all__ = [
    "FAMILY",
    "ADAPTERS",
    "WORK_UNIT",
    "MEMBERS",
    "detect",
    "activate",
    "bind",
    "probe",
    "lifecycle",
    "health",
]
