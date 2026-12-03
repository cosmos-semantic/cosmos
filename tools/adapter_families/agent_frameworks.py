"""LC1.31 — adapter activation family: autonomous-agent frameworks (5).

Family ``agent-frameworks`` covers the catalog adapters ``autogpt``,
``crewai``, ``langgraph``, ``metagpt`` and ``chatdev`` (exactly the five
members assigned to work-unit LC1.31 of the Launch-Convergence plan's R4
"Live Means Live" amendment). This module is the per-family half of the
seam; the central adapter registry stays in
``tools/cosmos_project_adapters.py`` (coordinator-owned) and is *consumed*
here, never edited.

Delivery model (R4, LC1.25 contract as applied to LC1.31)::

    DETECT -> INSTALL/REPAIR -> LIVE PROBE -> CONTINUOUS RECHECK

Non-negotiables implemented here
---------------------------------
* **Only detected environments activate.**  ``detect`` is deterministic
  (``installed`` / ``absent`` / ``unknown``) and root-scoped; ``unknown``
  (for example a package that is only *declared* in a lockfile) never
  becomes "supported" and never activates.
* **Package-ecosystem detection, never binary-only.**  These hosts are
  Python/package ecosystems, so detection inspects ``*.dist-info`` in the
  project's site-packages, the ambient interpreter's distribution
  metadata, documented project config files (``langgraph.json``,
  ``autogpt/`` …) and dependency declarations (requirements/pyproject/
  lockfiles).  None of the five is detected by a PATH binary.
* **No circular detection.**  The files this module writes (the doorway
  target such as ``.crewai/agent-context.md`` and the registration record
  under ``.cosmos/integrations/``) are deliberately *not* detection
  markers, so activation can never make an absent host look installed.
* **Idempotent, non-destructive activation.**  The doorway block is
  written through the central adapter renderer (marker-bounded, preserves
  user content, refuses to clobber an incomplete block); the MCP
  registration record is a safe merge that preserves unknown keys; a
  second run is a byte-identical ``noop``.
* **Live probe is a real consumption proof, not a rendered file.**
  ``probe`` imports the *host's own* documented MCP client entry point in
  a clean subprocess and makes it load the Cosmos MCP stdio endpoint;
  ``consumed=True`` requires the host loader to actually list Cosmos
  tools from the running server.  Where the host is absent, ``probe``
  reports ``consumed=None`` honestly.  Where the host is installed but no
  documented in-process consumption entry point exists (autogpt, metagpt,
  chatdev — see ``MemberSpec.no_loader_reason``), ``probe`` reports
  ``consumed=False`` with an explicit ``honest_gap`` rather than
  claiming liveness it cannot demonstrate.
* **No self-certification.**  This module never invokes the certification
  helpers and never writes to the governance obligation ledger; it only
  produces evidence for the independent verifier.

Documented host surfaces (primary sources, consulted 2026-09-27)
-----------------------------------------------------------------
* CrewAI MCP: ``crewai_tools.MCPServerAdapter`` used as a context manager
  over ``mcp.StdioServerParameters(command=..., args=..., env=...)`` that
  yields tools with ``.name``; also ``crewai.mcp.MCPServerStdio`` configs.
  https://docs.crewai.com/en/mcp/overview
* LangGraph MCP: ``langchain_mcp_adapters.client.MultiServerMCPClient``
  with a stdio ``connections`` dict and ``await client.get_tools()``.
  https://reference.langchain.com/python/langchain-mcp-adapters/client/MultiServerMCPClient
  https://docs.langchain.com/oss/python/langchain/mcp
* LangGraph project config: ``langgraph.json`` (keys ``dependencies``,
  ``graphs``, ``env``, …) —
  https://docs.langchain.com/oss/python/langgraph/application-structure
  There is no documented MCP/integration key in ``langgraph.json``, so
  this family deliberately does *not* write undocumented keys into it.
* MetaGPT config: ``~/.metagpt/config2.yaml`` > ``config/config2.yaml``,
  CLI ``metagpt --init-config`` — no documented MCP/integration key.
  https://docs.deepwisdom.ai/v0.8/en/guide/get_started/configuration.html
* AutoGPT: its documented MCP surface is the *platform* block
  ``blocks/mcp/`` (server-side), not a project-local config or
  in-process client:
  https://github.com/Significant-Gravitas/AutoGPT docs/integrations/block-integrations/mcp
* ChatDev: no documented project-level config file or in-process MCP
  client entry point was located in the sources consulted; recorded as an
  honest skip (same discipline as the Antigravity skip in
  ``tools/cosmos_mcp_registration.py``) instead of a guessed config.
"""
from __future__ import annotations

import importlib.metadata as _importlib_metadata
import json
import os
import re
from tools import cosmos_proc as subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.cosmos_project_adapters import activate_adapter, get_adapter

# --- seam constants (consumed by the coordinator's central adapter file) ---

FAMILY = "agent-frameworks"
ADAPTERS: list[str] = ["autogpt", "crewai", "langgraph", "metagpt", "chatdev"]

WORK_UNIT = "LC1.31"
PLAN_DOCUMENT = "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md"
INTEGRATION_SCHEMA = "cosmos.adapter-integration/1"
MANIFEST_NAME = "cosmos.environment.json"
# Registration record location.  Under ``.cosmos/`` so it never collides
# with user configuration; it is the machine-readable record the live
# probe consumes to learn *how* to ask the host to load the endpoint.
REGISTRATION_DIR = ".cosmos/integrations/agent-frameworks"
MCP_SERVER_SCRIPT = _REPO_ROOT / "tools" / "cosmos_mcp_server.py"

LIFECYCLE_EVENTS = ("restart", "upgrade", "rebind", "host_installed", "host_removed")

# The focused test suite scans this module's source for forbidden
# certification/ledger symbols; keep this file free of them.


# ---------------------------------------------------------------------------
# Member specification
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class McpLoader:
    """A *documented* in-process MCP-client entry point of the host.

    ``shape`` selects the call program executed in the probe subprocess:

    ``crewai_adapter``
        ``with <module>.<cls>(StdioServerParameters(command=..., args=...),
        connect_timeout=...) as tools:`` — yields objects with ``.name``
        (docs.crewai.com/en/mcp/overview, "Available tools" example).
    ``async_get_tools``
        ``await <module>.<cls>({"cosmos": {"command":..., "args":...,
        "transport": "stdio"}}).get_tools()`` — documented
        ``MultiServerMCPClient`` usage.

    ``dist_name`` is the installable distribution that owns the loader; the
    probe records its installed version in the consumption receipt so a
    real package can be told apart from a fixture.
    """

    shape: str
    module: str
    cls: str
    doc_source: str
    params_module: str | None = None
    params_class: str | None = None
    dist_name: str | None = None


@dataclass(frozen=True)
class MemberSpec:
    """Everything the family needs to know about one adapter member."""

    adapter_id: str
    label: str
    # Distribution names accepted by site-packages / importlib.metadata
    # (matched after case- and separator-normalisation).
    dist_names: tuple[str, ...]
    # Importable package directories expected inside site-packages.
    module_names: tuple[str, ...]
    # Names that count as *declared* (requirements / pyproject / lockfiles).
    declaration_names: tuple[str, ...]
    # Documented project-local config markers.  Never a file this module
    # writes (no circular detection).  Directories end with "/".
    config_markers: tuple[str, ...]
    mcp_loader: McpLoader | None
    no_loader_reason: str | None = None
    probe_surface: str = ""


_CREWAI_DOC = "https://docs.crewai.com/en/mcp/overview"
_LANGGRAPH_CLIENT_DOC = (
    "https://reference.langchain.com/python/langchain-mcp-adapters/client/"
    "MultiServerMCPClient"
)

MEMBERS: dict[str, MemberSpec] = {
    "autogpt": MemberSpec(
        adapter_id="autogpt",
        label="AutoGPT",
        dist_names=("auto-gpt", "autogpt"),
        module_names=("autogpt",),
        declaration_names=("auto-gpt", "autogpt"),
        config_markers=("autogpt/",),
        mcp_loader=None,
        no_loader_reason=(
            "AutoGPT's documented MCP surface is the platform's MCPToolBlock "
            "(blocks/mcp, server-side). No project-local config file or "
            "in-process MCP client entry point for a local AutoGPT host was "
            "located, so consumption cannot be honestly observed; reported as "
            "not-live (consumed=False), never as assumed-live."
        ),
        probe_surface="autogpt: no documented in-process consumption entry",
    ),
    "crewai": MemberSpec(
        adapter_id="crewai",
        label="CrewAI",
        dist_names=("crewai",),
        module_names=("crewai",),
        declaration_names=("crewai",),
        config_markers=(),  # no documented project-local CrewAI config file
        mcp_loader=McpLoader(
            shape="crewai_adapter",
            module="crewai_tools",
            cls="MCPServerAdapter",
            params_module="mcp",
            params_class="StdioServerParameters",
            doc_source=_CREWAI_DOC,
            dist_name="crewai-tools",
        ),
        probe_surface=(
            "crewai_tools.MCPServerAdapter loading the Cosmos MCP stdio "
            "endpoint in-process"
        ),
    ),
    "langgraph": MemberSpec(
        adapter_id="langgraph",
        label="LangGraph",
        dist_names=("langgraph", "langgraph-cli"),
        module_names=("langgraph",),
        declaration_names=("langgraph", "langgraph-cli"),
        config_markers=("langgraph.json",),
        mcp_loader=McpLoader(
            shape="async_get_tools",
            module="langchain_mcp_adapters.client",
            cls="MultiServerMCPClient",
            doc_source=_LANGGRAPH_CLIENT_DOC,
            dist_name="langchain-mcp-adapters",
        ),
        probe_surface=(
            "langchain_mcp_adapters.MultiServerMCPClient loading the Cosmos "
            "MCP stdio endpoint in-process"
        ),
    ),
    "metagpt": MemberSpec(
        adapter_id="metagpt",
        label="MetaGPT",
        dist_names=("metagpt",),
        module_names=("metagpt",),
        declaration_names=("metagpt",),
        config_markers=("metagpt/",),
        mcp_loader=None,
        no_loader_reason=(
            "MetaGPT's documented configuration (config/config2.yaml and "
            "~/.metagpt/config2.yaml) exposes no documented MCP or external "
            "tool-integration key, and no documented in-process MCP client "
            "entry point was located; consumption cannot be honestly "
            "observed, so an installed host is reported not-live rather than "
            "assumed-live."
        ),
        probe_surface="metagpt: no documented in-process consumption entry",
    ),
    "chatdev": MemberSpec(
        adapter_id="chatdev",
        label="ChatDev",
        dist_names=("chatdev",),
        module_names=("chatdev",),
        declaration_names=("chatdev",),
        config_markers=("chatdev/", "ChatDev/"),
        mcp_loader=None,
        no_loader_reason=(
            "ChatDev exposes no documented project-level configuration file "
            "and no documented in-process MCP client entry point in the "
            "sources consulted; consumption cannot be honestly observed, so "
            "an installed host is reported not-live rather than assumed-live."
        ),
        probe_surface="chatdev: no documented in-process consumption entry",
    ),
}

assert tuple(MEMBERS) == tuple(ADAPTERS), "MEMBERS must cover exactly the family"


def _get_spec(adapter_id: str) -> MemberSpec:
    if adapter_id not in MEMBERS:
        raise KeyError(
            f"unknown {FAMILY} adapter {adapter_id!r}; available: "
            + ", ".join(sorted(MEMBERS))
        )
    return MEMBERS[adapter_id]


# ---------------------------------------------------------------------------
# Detection — deterministic, root-scoped, package-ecosystem only
# ---------------------------------------------------------------------------


def _norm(name: str) -> str:
    """Normalise a distribution name (PEP 503-ish) for comparison."""
    return re.sub(r"[-_.]+", "-", name.strip().lower())


def _ambient_distributions(names: tuple[str, ...] | list[str]) -> dict[str, str]:
    """Distribution versions visible to *this* interpreter.

    Kept as a module-level function on purpose: tests patch it to pin the
    ambient environment so detection assertions stay deterministic on any
    machine.
    """
    found: dict[str, str] = {}
    for name in sorted({_norm(n) for n in names}):
        try:
            found[name] = _importlib_metadata.version(name)
        except _importlib_metadata.PackageNotFoundError:
            continue
        except Exception as exc:  # noqa: BLE001 - degrade to "not found"
            found[name] = f"<error {type(exc).__name__}>"
    return found


def _site_packages_dirs(root: Path) -> tuple[list[Path], list[str]]:
    """Project-local site-packages directories (venvs and plain layouts)."""
    candidates: list[Path] = [root / "site-packages"]
    errors: list[str] = []
    try:
        for child in sorted(root.iterdir()):
            if not child.is_dir():
                continue
            candidates.append(child / "site-packages")       # venv/lib-less
            candidates.append(child / "Lib" / "site-packages")  # Windows venv
            try:
                candidates.extend(sorted(child.glob("lib/python*/site-packages")))
            except OSError as exc:
                errors.append(f"{child}: {type(exc).__name__}: {exc}")
    except OSError as exc:
        errors.append(f"{root}: {type(exc).__name__}: {exc}")
    seen: set[Path] = set()
    ordered: list[Path] = []
    for path in candidates:
        resolved = path
        if resolved in seen:
            continue
        seen.add(resolved)
        if path.is_dir():
            ordered.append(path)
    return ordered, errors


def _scan_site_packages(sp: Path, spec: MemberSpec) -> tuple[list[dict[str, Any]], str | None]:
    """Return signals and the matched distribution version, if any.

    Reads ``METADATA`` only for dist-info directories whose *name* — which
    distributions derive from their metadata Name — already matches: a real
    project venv can hold hundreds of distributions and reading each
    METADATA through a junction is orders of magnitude slower than a string
    compare.  Stops at the first match (detect needs one strong signal;
    the result stays deterministic).
    """
    signals: list[dict[str, Any]] = []
    version: str | None = None
    wanted_dist = {_norm(n) for n in spec.dist_names}
    wanted_modules = set(spec.module_names)
    entries = sorted(sp.iterdir())  # OSError propagates to detect()'s guard

    for entry in entries:
        if not (entry.is_dir() and entry.name.endswith(".dist-info")):
            continue
        stem = entry.name[: -len(".dist-info")]
        parsed = stem.rsplit("-", 1)[0]
        if _norm(parsed) not in wanted_dist:
            continue
        meta_name = None
        meta_version = None
        metadata = entry / "METADATA"
        try:
            if metadata.is_file():
                for line in metadata.read_text(encoding="utf-8", errors="replace").splitlines():
                    if line.startswith("Name:"):
                        meta_name = line.split(":", 1)[1].strip()
                    elif line.startswith("Version:"):
                        meta_version = line.split(":", 1)[1].strip()
                    if meta_name and meta_version:
                        break
        except OSError:
            pass
        dist_name = meta_name or parsed
        if meta_name and _norm(meta_name) not in wanted_dist:
            continue  # dirname resembled a match but the metadata disagrees
        signals.append({
            "method": "site-packages",
            "source": str(entry),
            "distribution": dist_name,
            "version": meta_version,
        })
        return signals, meta_version

    for entry in entries:
        if entry.is_dir() and entry.name in wanted_modules:
            signals.append({
                "method": "site-packages",
                "source": str(entry),
                "module": entry.name,
            })
            return signals, version
    return signals, version


def _declaration_files(root: Path) -> list[Path]:
    files: list[Path] = []
    try:
        files.extend(sorted(root.glob("requirements*.txt")))
    except OSError:
        pass
    for name in ("pyproject.toml", "poetry.lock", "uv.lock", "Pipfile.lock", "setup.cfg"):
        candidate = root / name
        if candidate.is_file():
            files.append(candidate)
    return files


def _scan_declarations(root: Path, spec: MemberSpec) -> tuple[list[dict[str, Any]], list[str]]:
    signals: list[dict[str, Any]] = []
    errors: list[str] = []
    patterns = [
        (decl, re.compile(r"(?<![a-z0-9])" + re.escape(decl).replace(r"\-", "[-_.]") + r"(?![a-z0-9])", re.I))
        for decl in spec.declaration_names
    ]
    for path in _declaration_files(root):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            errors.append(f"{path.name}: {type(exc).__name__}: {exc}")
            continue
        for decl, pattern in patterns:
            if pattern.search(text):
                signals.append({
                    "method": "lockfile",
                    "source": str(path),
                    "declared": decl,
                })
    return signals, errors


def detect(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Authoritative install state of ``adapter_id``'s host under ``root``.

    Returns ``{"status": "installed"|"absent"|"unknown", "method": str,
    "evidence": dict}``.  Deterministic for a given filesystem state:
    signals are collected in a fixed order (site-packages, ambient
    distribution metadata, project config, dependency declarations) and
    sorted before being returned.

    Status rules:

    * any strong signal (site-packages / importlib.metadata /
      project-config)          -> ``installed``
    * only dependency declarations -> ``unknown`` (declared, not verified;
      ``unknown`` never activates and never becomes "supported")
    * scan errors, nothing else -> ``unknown``
    * clean scan, no signals    -> ``absent``
    """
    spec = _get_spec(adapter_id)
    root = Path(root)
    signals: list[dict[str, Any]] = []
    errors: list[str] = []
    host_version: str | None = None

    sp_dirs, sp_errors = _site_packages_dirs(root)
    errors.extend(sp_errors)
    for sp in sp_dirs:
        try:
            sp_signals, sp_version = _scan_site_packages(sp, spec)
        except OSError as exc:
            errors.append(f"{sp}: {type(exc).__name__}: {exc}")
            continue
        signals.extend(sp_signals)
        host_version = host_version or sp_version

    ambient = _ambient_distributions(spec.dist_names)
    for name, version in sorted(ambient.items()):
        errored = version.startswith("<error ")
        signals.append({
            "method": "importlib.metadata-error" if errored else "importlib.metadata",
            "source": "ambient-interpreter",
            "distribution": name,
            "version": None if errored else version,
            "error": version if errored else None,
        })
        if not errored:
            host_version = host_version or version

    for rel in spec.config_markers:
        path = root / rel
        try:
            exists = path.is_dir() if rel.endswith("/") else path.is_file()
        except OSError as exc:
            errors.append(f"{rel}: {type(exc).__name__}: {exc}")
            continue
        if exists:
            signals.append({
                "method": "project-config",
                "source": str(path),
                "marker": rel,
            })

    decl_signals, decl_errors = _scan_declarations(root, spec)
    signals.extend(decl_signals)
    errors.extend(decl_errors)

    strong = {"site-packages", "importlib.metadata", "project-config"}
    strong_signals = [s for s in signals if s["method"] in strong]
    if strong_signals:
        status = "installed"
        method = strong_signals[0]["method"]
        reason = f"detected via {method}"
    elif decl_signals:
        status = "unknown"
        method = "lockfile"
        reason = (
            "declared in dependency files but no package metadata, module or "
            "project config was found; declared != installed, so this state "
            "never becomes supported"
        )
    elif errors:
        status = "unknown"
        method = "scan-error"
        reason = "detection scan incomplete: " + "; ".join(errors[:3])
    else:
        status = "absent"
        method = "none"
        reason = "clean scan of site-packages, interpreter metadata, project config and declarations found nothing"

    return {
        "status": status,
        "method": method,
        "evidence": {
            "adapter_id": adapter_id,
            "family": FAMILY,
            "root": str(root),
            "signals": signals,
            "errors": errors,
            "scanned": {
                "site_packages": [str(p) for p in sp_dirs],
                "config_markers": list(spec.config_markers),
                "declaration_files": [str(p) for p in _declaration_files(root)],
                "ambient_distributions": ambient,
            },
            "host_version": host_version,
            "reason": reason,
        },
    }


# ---------------------------------------------------------------------------
# Registration record + doorway (activation artifacts)
# ---------------------------------------------------------------------------


def registration_path(adapter_id: str, root: Path | str) -> Path:
    return Path(root) / REGISTRATION_DIR / f"{adapter_id}.json"


def _build_registration(adapter_id: str, root: Path, detection: dict[str, Any],
                        environment_id: str | None) -> dict[str, Any]:
    spec = _get_spec(adapter_id)
    adapter = get_adapter(adapter_id)
    payload: dict[str, Any] = {
        "schema": INTEGRATION_SCHEMA,
        "family": FAMILY,
        "adapter_id": adapter_id,
        "work_unit": WORK_UNIT,
        "environment_id": environment_id,
        "host": {
            "detection_method": detection["method"],
            "host_version": detection["evidence"].get("host_version"),
        },
        "doorway": {
            "target": adapter.target,
            "start_marker": adapter.start_marker,
            "end_marker": adapter.end_marker,
            # auto_load claim comes from catalogs/adapters.json; the probe
            # does NOT treat "file rendered" as consumption proof.
            "auto_load_claim": f"catalogs/adapters.json:{adapter_id}",
        },
        "mcp": {
            "transport": "stdio",
            "command": sys.executable,
            "args": [str(MCP_SERVER_SCRIPT)],
            "graph_env": str(root / ".cosmos" / "graph.json"),
        },
    }
    if spec.mcp_loader is not None:
        payload["mcp"]["loader"] = {
            "shape": spec.mcp_loader.shape,
            "module": spec.mcp_loader.module,
            "class": spec.mcp_loader.cls,
            "params_module": spec.mcp_loader.params_module,
            "params_class": spec.mcp_loader.params_class,
            "dist_name": spec.mcp_loader.dist_name,
            "doc_source": spec.mcp_loader.doc_source,
        }
        payload["mcp"]["skip_reason"] = None
    else:
        payload["mcp"]["loader"] = None
        payload["mcp"]["skip_reason"] = spec.no_loader_reason
    return payload


_BRIEF_HEADING = "\n## Cosmos session brief (read-only worldview)"


def _extract_block(text: str, start_marker: str, end_marker: str) -> str | None:
    """Return the marker-bounded block, or None when markers are absent/invalid."""
    if start_marker not in text:
        return None
    start = text.index(start_marker)
    end = text.find(end_marker, start)
    if end == -1:
        return None
    return text[start: end + len(end_marker)]


def _stabilize_block(block: str | None) -> str | None:
    """Drop the volatile session-brief section from a doorway block.

    The brief embeds a render timestamp and live graph counters, so two
    consecutive renders of an *unchanged* doorway differ byte-wise.  For
    idempotency decisions the family compares structural content with the
    brief section removed; raw-byte drift is still reported as
    ``content_refreshed`` in the activation evidence (honest, not hidden).
    """
    if block is None:
        return None
    index = block.find(_BRIEF_HEADING)
    if index != -1:
        block = block[:index]
    return block.strip()


def _remove_managed_block(path: Path, start_marker: str, end_marker: str) -> bool:
    """Remove a marker-bounded block; delete the file if nothing remains.

    Returns True when the file changed.  Refuses (raises ValueError) when
    the block is incomplete — the operator repairs that by hand, exactly
    like the central doorway writer's safety check.
    """
    if not path.is_file():
        return False
    current = path.read_text(encoding="utf-8")
    has_start = start_marker in current
    has_end = end_marker in current
    if has_start != has_end:
        raise ValueError(f"{path.name} contains an incomplete Cosmos adapter block")
    if not has_start:
        return False
    start = current.index(start_marker)
    end = current.index(end_marker, start) + len(end_marker)
    prefix = current[:start].strip()
    suffix = current[end:].strip()
    remainder = "\n\n".join(part for part in (prefix, suffix) if part)
    if remainder:
        path.write_text(remainder + "\n", encoding="utf-8")
    else:
        path.unlink()
    return True


def _project_canonical(canonical: dict[str, Any]) -> dict[str, Any]:
    """Project the canonical engine result to the legacy agent-frameworks shape.

    * ``host_not_detected`` (absent/unknown) reproduces the exact legacy
      absent result — same keys, same reason string — so detection parity is
      byte-for-byte preserved.
    * ``read_surface_not_established`` is the D13 delta (BR-3 research
      disposition): a zero-write noop with the full evidence shape and no
      doorway/registration artifacts.
    """
    det = canonical["detection"]
    short = {"status": det["status"], "method": det["method"]}
    if canonical["reason_code"] == "host_not_detected":
        return {
            "action": "noop",
            "native_paths": [],
            "safe": True,
            "reason": (
                f"host {det['status']} ({det['method']}); only "
                "detected environments activate"
            ),
            "detection": short,
        }
    # D13 — EXPLICIT_P0_02_AUTHORIZED_DELTA (R6 D.1/D.2 BR-3 research
    # disposition): no doorway write, no registration record, no world load.
    return {
        "action": "noop",
        "native_paths": [],
        "safe": True,
        "artifacts": {},
        "content_refreshed": False,
        "replaced_corrupt_registration": False,
        "environment_id": None,
        "host_version": det.get("evidence", {}).get("host_version"),
        "reason": canonical["reason"],
        "detection": short,
    }


def activate(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """P0-02 forwarding wrapper over the canonical activation engine.

    Delegates to ``tools.cosmos_project_adapters.activate_adapter`` (the single
    authoritative production activation entrypoint) and projects its canonical
    result to the legacy ``{action, native_paths, safe, ...}`` shape.

    All five members are BR-3 ``research-disposition`` (R6 D.1: *agent-
    framework-spec* has **no documented read surface**).  The engine therefore
    returns a zero-write ``NOT_ESTABLISHED`` noop for a detected host — no
    doorway, no registration record (a write with no consumer is the exact
    defect R6 D.1 retires) — and the exact legacy ``host not detected`` noop
    otherwise.  Delta: ``EXPLICIT_P0_02_AUTHORIZED_DELTA`` / R6 D.13.
    """
    _get_spec(adapter_id)  # validates the member id (KeyError otherwise)
    return _project_canonical(activate_adapter(adapter_id, root))


def uninstall(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Recovery step: remove *our* integration, never the host itself."""
    _get_spec(adapter_id)
    root = Path(root)
    adapter = get_adapter(adapter_id)
    target = root / adapter.target
    reg_path = registration_path(adapter_id, root)
    removed: list[str] = []
    refused: list[str] = []
    safe = True

    if target.is_file():
        try:
            if _remove_managed_block(target, adapter.start_marker, adapter.end_marker):
                removed.append(str(target))
        except ValueError as exc:
            refused.append(str(exc))
            safe = False
    if reg_path.is_file():
        try:
            reg_path.unlink()
            removed.append(str(reg_path))
        except OSError as exc:
            refused.append(f"{reg_path}: {type(exc).__name__}: {exc}")
            safe = False

    action = "uninstalled" if removed else "noop"
    return {
        "action": action,
        "removed_paths": removed,
        "refused": refused,
        "safe": safe,
        "reason": (
            "Cosmos integration removed; the host package itself is never "
            "touched by this family"
        ),
    }


# ---------------------------------------------------------------------------
# Binding
# ---------------------------------------------------------------------------


def bind(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """World/repo/HEAD/plan/wave/work-unit binding for this adapter member.

    ``bound`` is True only when the World resolves *and* this member's
    integration is actually present: a binding without activation is
    dormant, not bound.
    """
    _get_spec(adapter_id)  # validates the member id (KeyError otherwise)
    root = Path(root)

    facts: dict[str, Any]
    try:
        from tools.cosmos_binding import binding as _cosmos_binding

        facts = _cosmos_binding(root)
    except Exception as exc:  # noqa: BLE001 - binding must degrade, never raise
        facts = {"bound": False, "error": f"{type(exc).__name__}: {exc}"}

    target = root / get_adapter(adapter_id).target
    doorway_ok = target.is_file()
    if doorway_ok:
        try:
            text = target.read_text(encoding="utf-8")
            doorway_ok = get_adapter(adapter_id).start_marker in text and get_adapter(adapter_id).end_marker in text
        except OSError:
            doorway_ok = False
    reg_ok = registration_path(adapter_id, root).is_file()
    world_bound = bool(facts.get("bound"))

    wave: str | None = None
    wave_error: str | None = None
    try:
        from tools.cosmos_obligations import active_wave as _active_wave

        wave = _active_wave(root)
    except Exception as exc:  # noqa: BLE001 - world without obligation sources is normal
        wave_error = f"{type(exc).__name__}: {exc}"

    plan_path = root / PLAN_DOCUMENT
    if not plan_path.is_file():
        plan_path = _REPO_ROOT / PLAN_DOCUMENT

    binding_payload = {
        "world": {
            "environment": facts.get("environment"),
            "bound": world_bound,
            "project_root": facts.get("project_root"),
        },
        "repo": {
            "root": str(root),
            "working_tree": facts.get("working_tree"),
        },
        "head": facts.get("head"),
        "plan": {
            "document": PLAN_DOCUMENT,
            "exists": plan_path.is_file(),
        },
        "wave": wave,
        "wave_error": wave_error,
        "work_unit": WORK_UNIT,
        "family": FAMILY,
        "adapter_id": adapter_id,
        "obligations": facts.get("obligations"),
        "decisions": facts.get("decisions"),
        "health": health(adapter_id, root),
        "freshness": {
            "world_stale": facts.get("world_stale"),
            "current_task": facts.get("current_task"),
            "current_task_source": facts.get("current_task_source"),
        },
        "integration": {
            "doorway_present": doorway_ok,
            "registration_present": reg_ok,
            "detection": {
                "status": detect(adapter_id, root)["status"],
            },
        },
        "binding_error": facts.get("error"),
    }
    bound = world_bound and doorway_ok and reg_ok
    return {"bound": bound, "binding": binding_payload}


# ---------------------------------------------------------------------------
# Live probe
# ---------------------------------------------------------------------------

_PROBE_PROGRAM = r'''
import asyncio, importlib, json, os, sys
PREFIX = "__COSMOS_A7_PROBE__"

cfg = json.loads(sys.argv[1])
report = {"loader": {"module": cfg["module"], "class": cfg["class"], "shape": cfg["shape"]}}
report["python"] = {"executable": sys.executable, "version": sys.version.split()[0]}

def emit(report):
    payload = json.dumps(report, sort_keys=True)
    if len(sys.argv) > 2:
        # Primary channel: a file.  stdout/stderr may be inherited by
        # grandchildren a framework loader spawns, so a pipe there could
        # never reach EOF; a file cannot hang.
        try:
            with open(sys.argv[2], "w", encoding="utf-8") as handle:
                handle.write(payload)
        except Exception:
            pass
    try:
        sys.stdout.write(PREFIX + payload + "\n")
        sys.stdout.flush()
    except Exception:
        pass

try:
    mod = importlib.import_module(cfg["module"])
except BaseException as exc:
    report["error"] = "import_failed: %s: %s" % (type(exc).__name__, exc)
    emit(report)
    raise SystemExit(0)
report["loader"]["file"] = getattr(mod, "__file__", None)
if cfg.get("dist"):
    try:
        import importlib.metadata as _md
        report["loader"]["dist_version"] = _md.version(cfg["dist"])
    except Exception:
        report["loader"]["dist_version"] = None
try:
    cls = getattr(mod, cfg["class"])
except AttributeError:
    report["error"] = "class_missing: %s.%s" % (cfg["module"], cfg["class"])
    emit(report)
    raise SystemExit(0)
try:
    if cfg["shape"] == "crewai_adapter":
        pmod = importlib.import_module(cfg["params_module"])
        pcls = getattr(pmod, cfg["params_class"])
        params = pcls(command=cfg["command"], args=list(cfg["args"]), env=dict(os.environ))
        try:
            ctx = cls(params, connect_timeout=int(cfg["timeout"]))
        except TypeError:
            ctx = cls(params)
        with ctx as tools:
            names = [getattr(t, "name", None) or str(t) for t in tools]
    elif cfg["shape"] == "async_get_tools":
        connections = {"cosmos": {"command": cfg["command"], "args": list(cfg["args"]),
                                  "transport": "stdio"}}
        client = cls(connections)
        try:
            tools = asyncio.run(client.get_tools())
        except TypeError:
            tools = asyncio.run(client.get_tools(server_name="cosmos"))
        names = [getattr(t, "name", None) or str(t) for t in tools]
    else:
        raise ValueError("unknown probe shape: %r" % cfg["shape"])
    report["tool_names"] = sorted(str(n) for n in names)
    report["cosmos_tools"] = sorted(n for n in report["tool_names"] if n.startswith("cosmos"))
except BaseException as exc:
    report["error"] = "load_failed: %s: %s" % (type(exc).__name__, exc)
emit(report)
'''

def _venv_python(site_packages_dirs: list[Path]) -> tuple[str | None, Path | None]:
    """Interpreter of the venv that owns ``site_packages_dirs``, if any.

    A framework host is often a project venv; the documented loader must
    run under *that* interpreter (a foreign-base venv carries
    ABI-specific wheels the ambient interpreter cannot load).  Returns
    ``(executable, venv_root)`` or ``(None, None)`` when the site-packages
    is not inside a venv (ambient host).
    """
    for sp in site_packages_dirs:
        for ancestor in list(sp.parents)[:4]:
            if not (ancestor / "pyvenv.cfg").is_file():
                continue
            for candidate in (
                ancestor / "Scripts" / "python.exe",
                ancestor / "bin" / "python3",
                ancestor / "bin" / "python",
            ):
                if candidate.is_file():
                    return str(candidate), ancestor
    return None, None


def _kill_process_tree(process: "subprocess.Popen[bytes]") -> None:
    """Best-effort kill of the probe *and* its descendants.

    A framework loader spawns the Cosmos MCP server as a child; leaving it
    behind after a timeout would leak a live process per failed probe.
    """
    if os.name == "nt":
        try:
            subprocess.kill_tree(process.pid)  # in-process Win32 (tools/cosmos_proc), no taskkill process
            return
        except Exception:
            pass
        try:
            process.kill()
        except Exception:
            pass
        return
    import signal

    try:
        os.killpg(process.pid, signal.SIGKILL)  # start_new_session made pid the group leader
    except Exception:
        try:
            process.kill()
        except Exception:
            pass


_PROBE_PREFIX = "__COSMOS_A7_PROBE__"
_PROBE_TIMEOUT_SECONDS = 120  # real framework packages can import slowly on first load


def _doorway_state(adapter_id: str, root: Path) -> dict[str, Any]:
    adapter = get_adapter(adapter_id)
    target = root / adapter.target
    state: dict[str, Any] = {"path": str(target), "present": target.is_file(), "complete_block": False}
    if target.is_file():
        try:
            text = target.read_text(encoding="utf-8")
        except OSError as exc:
            state["error"] = f"{type(exc).__name__}: {exc}"
            return state
        has_start = adapter.start_marker in text
        has_end = adapter.end_marker in text
        state["complete_block"] = has_start and has_end
        state["incomplete_block"] = has_start != has_end
    return state


def probe(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """LIVE PROBE: does the framework process actually consume Cosmos?

    Returns ``{"consumed": bool | None, "surface": str, "evidence": dict}``.

    * host ``absent``/``unknown`` -> ``consumed=None`` (consumption is
      undefined; never dressed up as True or False).
    * host installed, integration missing -> ``consumed=False``
      (``not_activated``) — an installed but dormant integration is not live.
    * host installed, no documented in-process consumption entry point ->
      ``consumed=False`` with ``honest_gap=True`` and the skip reason.
    * host installed with a documented loader -> the loader runs in a
      clean subprocess and must list ``cosmos_*`` tools from the *running*
      Cosmos MCP server (real handshake) before ``consumed=True``.
    """
    spec = _get_spec(adapter_id)
    root = Path(root)
    detection = detect(adapter_id, root)
    surface = spec.probe_surface

    if detection["status"] != "installed":
        return {
            "consumed": None,
            "surface": surface,
            "evidence": {
                "reason": (
                    f"host {detection['status']} ({detection['method']}); "
                    "consumption is undefined without a host — reported as None"
                ),
                "status": detection["status"],
                "detection_method": detection["method"],
                "signals": detection["evidence"].get("signals", []),
            },
        }

    doorway = _doorway_state(adapter_id, root)
    reg_path = registration_path(adapter_id, root)
    base_evidence: dict[str, Any] = {
        "detection": {
            "status": detection["status"],
            "method": detection["method"],
            "host_version": detection["evidence"].get("host_version"),
            "signals": detection["evidence"].get("signals", []),
        },
        "doorway": doorway,
        "registration": str(reg_path),
    }

    if not reg_path.is_file():
        return {
            "consumed": False,
            "surface": surface,
            "evidence": {**base_evidence, "reason": "not_activated: registration record missing; run activate()"},
        }
    try:
        registration = json.loads(reg_path.read_text(encoding="utf-8"))
        if not isinstance(registration, dict):
            raise ValueError("registration is not a JSON object")
    except (ValueError, OSError) as exc:
        return {
            "consumed": False,
            "surface": surface,
            "evidence": {**base_evidence, "reason": f"registration_corrupt: {type(exc).__name__}: {exc}"},
        }

    mcp_cfg = registration.get("mcp") or {}
    server_command = mcp_cfg.get("command")
    server_args = mcp_cfg.get("args") or []
    if not server_command or not MCP_SERVER_SCRIPT.is_file():
        return {
            "consumed": False,
            "surface": surface,
            "evidence": {**base_evidence, "reason": "registration has no usable MCP server entry or the server script is missing"},
        }

    if spec.mcp_loader is None:
        return {
            "consumed": False,
            "surface": surface,
            "evidence": {
                **base_evidence,
                "reason": spec.no_loader_reason,
                "honest_gap": True,
                "documented_loader": None,
            },
        }

    # Import surface for the probe subprocess:
    # * ambient host (no venv) → every project-local site-packages detect
    #   observed (the loader package such as langchain-mcp-adapters is a
    #   *dependency* of the host and carries its own dist-info), plus the
    #   project root;
    # * venv host → only the project root on PYTHONPATH.  The venv's own
    #   site-packages is native to its interpreter, and putting it on
    #   PYTHONPATH would leak ABI-specific wheels into every child process
    #   the loader spawns — including the Cosmos MCP server, which runs
    #   under the ambient interpreter (a foreign-base venv would poison it).
    scanned_sp = [
        Path(p)
        for p in (detection["evidence"].get("scanned") or {}).get("site_packages", [])
    ]
    executable, venv_root = _venv_python(scanned_sp)
    if executable is None:
        executable = sys.executable
        _candidate_paths: list[Path | str] = list(scanned_sp)
        for signal in detection["evidence"].get("signals", []):
            if signal.get("method") == "site-packages":
                # signal.source is a *.dist-info dir or a package dir;
                # its parent is the site-packages root.
                _candidate_paths.append(Path(signal["source"]).parent)
    else:
        _candidate_paths = []
    python_paths: list[str] = []
    for candidate in _candidate_paths + [root]:
        text = str(candidate)
        if text and text not in python_paths:
            python_paths.append(text)

    cfg = {
        "shape": spec.mcp_loader.shape,
        "module": spec.mcp_loader.module,
        "class": spec.mcp_loader.cls,
        "params_module": spec.mcp_loader.params_module,
        "params_class": spec.mcp_loader.params_class,
        "dist": spec.mcp_loader.dist_name,
        "command": server_command,
        "args": server_args,
        "timeout": _PROBE_TIMEOUT_SECONDS,
    }
    env = os.environ.copy()
    existing_pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = os.pathsep.join(
        python_paths + ([existing_pythonpath] if existing_pythonpath else [])
    )
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    graph = root / ".cosmos" / "graph.json"
    if graph.is_file():
        env["COSMOS_GRAPH"] = str(graph)

    report: dict[str, Any] | None = None
    stderr_tail = ""
    timed_out = False
    exit_code: int | None = None
    try:
        # Report travels through files, never through inherited pipes: a
        # framework loader spawns the MCP server as a grandchild, and a
        # grandchild holding stdout would keep a pipe open forever.
        with tempfile.TemporaryDirectory(prefix="cosmos-a7-probe-") as tmpdir:
            report_path = Path(tmpdir) / "report.json"
            stderr_path = Path(tmpdir) / "stderr.txt"
            command = [executable, "-c", _PROBE_PROGRAM, json.dumps(cfg), str(report_path)]
            with open(stderr_path, "wb") as stderr_handle:
                process = subprocess.Popen(
                    command,
                    cwd=str(root),
                    env=env,
                    stdin=subprocess.DEVNULL,   # never block on an interactive prompt
                    stdout=subprocess.DEVNULL,
                    stderr=stderr_handle,
                    start_new_session=(os.name != "nt"),
                )
                try:
                    process.wait(timeout=_PROBE_TIMEOUT_SECONDS)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    _kill_process_tree(process)
                    try:
                        process.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        pass
            exit_code = process.returncode
            if report_path.is_file():
                try:
                    parsed = json.loads(report_path.read_text(encoding="utf-8"))
                    if isinstance(parsed, dict):
                        report = parsed
                except (ValueError, OSError):
                    report = None
            try:
                stderr_tail = stderr_path.read_text(
                    encoding="utf-8", errors="replace"
                )[-800:]
            except OSError:
                stderr_tail = ""
    except OSError as exc:
        return {
            "consumed": False,
            "surface": surface,
            "evidence": {**base_evidence, "reason": f"probe_failed_to_start: {type(exc).__name__}: {exc}"},
        }

    if timed_out:
        return {
            "consumed": False,
            "surface": surface,
            "evidence": {
                **base_evidence,
                "reason": f"probe_timeout after {_PROBE_TIMEOUT_SECONDS}s",
                "exit_code": exit_code,
                "stderr_tail": stderr_tail,
            },
        }

    if report is None:
        return {
            "consumed": False,
            "surface": surface,
            "evidence": {
                **base_evidence,
                "reason": "probe produced no structured report",
                "exit_code": exit_code,
                "stderr_tail": stderr_tail,
            },
        }

    evidence = {
        **base_evidence,
        "report": report,
        "loader": {
            "module": spec.mcp_loader.module,
            "class": spec.mcp_loader.cls,
            "shape": spec.mcp_loader.shape,
            "dist_name": spec.mcp_loader.dist_name,
            "doc_source": spec.mcp_loader.doc_source,
        },
        "server": {"command": server_command, "args": server_args},
        "python_path": python_paths,
        "executable": executable,
        "venv_root": str(venv_root) if venv_root else None,
        "exit_code": exit_code,
        "stderr_tail": stderr_tail,
    }

    if report.get("error"):
        evidence["reason"] = (
            "host present but the documented loader did not load the Cosmos "
            f"endpoint: {report['error']}"
        )
        return {"consumed": False, "surface": surface, "evidence": evidence}
    cosmos_tools = report.get("cosmos_tools") or []
    if not cosmos_tools:
        evidence["reason"] = (
            "loader ran but listed no cosmos_* tools from the Cosmos MCP "
            "endpoint — integration is dormant, not live"
        )
        return {"consumed": False, "surface": surface, "evidence": evidence}

    evidence["reason"] = (
        f"host loader {spec.mcp_loader.module}.{spec.mcp_loader.cls} listed "
        f"{len(cosmos_tools)} cosmos_* tools from the live Cosmos MCP endpoint"
    )
    return {"consumed": True, "surface": surface, "evidence": evidence}


# ---------------------------------------------------------------------------
# Lifecycle + continuous recheck
# ---------------------------------------------------------------------------


def lifecycle(adapter_id: str, root: Path | str, event: str) -> dict[str, Any]:
    """Reactor for host lifecycle events (``restart``, ``upgrade``,
    ``rebind``, ``host_installed``, ``host_removed``).

    Always returns a dict echoing the event; never raises for environment
    conditions (only for an unknown event name, which is a programming
    error).
    """
    _get_spec(adapter_id)  # validates the member id (KeyError otherwise)
    if event not in LIFECYCLE_EVENTS:
        raise ValueError(
            f"unknown lifecycle event {event!r}; expected one of {list(LIFECYCLE_EVENTS)}"
        )
    root = Path(root)
    detection = detect(adapter_id, root)
    out: dict[str, Any] = {
        "event": event,
        "adapter_id": adapter_id,
        "family": FAMILY,
        "work_unit": WORK_UNIT,
        "detection": {"status": detection["status"], "method": detection["method"],
                      "host_version": detection["evidence"].get("host_version")},
    }

    if event == "host_installed":
        if detection["status"] != "installed":
            out.update({"result": "noop", "reason": f"host {detection['status']} after install event"})
        else:
            activation = activate(adapter_id, root)
            out.update({"result": "activated" if activation["action"] != "noop" else "noop",
                        "activation": activation})
        return out

    if event == "host_removed":
        if detection["status"] == "absent":
            removal = uninstall(adapter_id, root)
            out.update({"result": "uninstalled" if removal["action"] == "uninstalled" else "noop",
                        "removal": removal})
        else:
            out.update({"result": "noop",
                        "reason": f"host still {detection['status']}; nothing to remove"})
        return out

    if event == "restart":
        # The host process restarted: recheck that our integration is
        # still intact and the host still exists.
        health_state = health(adapter_id, root)
        out.update({"result": "verified" if not health_state["regression"] else "degraded",
                    "health": health_state})
        return out

    if event == "upgrade":
        reg_path = registration_path(adapter_id, root)
        previous: str | None = None
        if reg_path.is_file():
            try:
                previous = (json.loads(reg_path.read_text(encoding="utf-8"))
                            .get("host", {}) or {}).get("host_version")
            except (ValueError, OSError):
                previous = None
        current = detection["evidence"].get("host_version")
        out.update({"previous_version": previous, "current_version": current})
        if detection["status"] != "installed":
            out.update({"result": "noop", "reason": f"host {detection['status']} after upgrade event"})
        elif previous != current:
            activation = activate(adapter_id, root)
            out.update({"result": "upgraded", "activation": activation})
        else:
            out.update({"result": "unchanged",
                        "reason": "host version unchanged; registration already current"})
        return out

    # event == "rebind": refresh the projection against the current World.
    if not (root / MANIFEST_NAME).is_file():
        out.update({"result": "noop", "reason": "no Cosmos world at root; cannot rebind"})
        return out
    activation = activate(adapter_id, root)
    binding_state = bind(adapter_id, root)
    out.update({
        "result": "rebound" if binding_state["bound"] else "noop",
        "activation": activation,
        "binding": {"bound": binding_state["bound"]},
        "reason": (
            "projection refreshed against the current World"
            if binding_state["bound"] else
            "rebind did not produce a bound integration"
        ),
    })
    return out


def health(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """CONTINUOUS RECHECK: permanent per-member regression probe.

    ``regression=True`` means a *detected* host is missing part of its
    Cosmos integration (or the world it projects) — i.e. the capability
    silently stopped being live.  An undetected host cannot regress and
    reports ``False`` with the detection state in the detail.
    """
    spec = _get_spec(adapter_id)
    root = Path(root)
    detection = detect(adapter_id, root)
    if detection["status"] != "installed":
        return {
            "regression": False,
            "detail": (
                f"{spec.label}: host {detection['status']} ({detection['method']}); "
                "no live integration to regress"
            ),
        }

    issues: list[str] = []
    if not (root / MANIFEST_NAME).is_file():
        issues.append("Cosmos world manifest missing (doorway cannot project the World)")
    doorway = _doorway_state(adapter_id, root)
    if not doorway["present"]:
        issues.append(f"doorway missing: {doorway['path']}")
    elif doorway.get("incomplete_block"):
        issues.append(f"doorway has an incomplete Cosmos block: {doorway['path']}")
    elif not doorway.get("complete_block"):
        issues.append(f"doorway lacks Cosmos markers: {doorway['path']}")

    reg_path = registration_path(adapter_id, root)
    if not reg_path.is_file():
        issues.append(f"registration record missing: {reg_path}")
    else:
        try:
            registration = json.loads(reg_path.read_text(encoding="utf-8"))
            if not isinstance(registration, dict) or registration.get("schema") != INTEGRATION_SCHEMA:
                issues.append(f"registration record wrong schema: {reg_path}")
            elif not ((registration.get("mcp") or {}).get("command")
                      and MCP_SERVER_SCRIPT.is_file()):
                issues.append("registration MCP entry or server script unusable")
        except (ValueError, OSError) as exc:
            issues.append(f"registration record unreadable: {type(exc).__name__}: {exc}")

    if issues:
        return {
            "regression": True,
            "detail": f"{spec.label}: LIVE INTEGRATION REGRESSED — " + "; ".join(issues),
        }
    return {
        "regression": False,
        "detail": (
            f"{spec.label}: integration intact for detected host "
            f"({detection['method']}, version "
            f"{detection['evidence'].get('host_version') or 'unknown'})"
        ),
    }


__all__ = [
    "FAMILY",
    "ADAPTERS",
    "MEMBERS",
    "MemberSpec",
    "McpLoader",
    "WORK_UNIT",
    "detect",
    "activate",
    "uninstall",
    "bind",
    "probe",
    "lifecycle",
    "health",
    "registration_path",
]
