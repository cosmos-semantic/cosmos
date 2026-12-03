"""LC1.29 adapter family: JetBrains/Eclipse (``jetbrains-eclipse``).

Family contract — ``docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md``,
R4 amendment, LC1.29 (per-member contract of LC1.25, DEC-2026-0927-01):

    DETECT -> INSTALL/REPAIR -> LIVE PROBE -> CONTINUOUS RECHECK

Seam (the coordinator integrates this module into the central adapter file;
this module never edits central/catalog files)::

    FAMILY = "jetbrains-eclipse"
    ADAPTERS = [jetbrains-ai, cody-jetbrains, codeium-jetbrains,
                tabnine, continue-jetbrains, eclipse-ai]
    detect(adapter_id, root)   -> {"status": installed|absent|unknown,
                                   "method": str, "evidence": dict}
    activate(adapter_id, root) -> {"action": installed|repaired|noop,
                                   "native_paths": [...], "safe": bool}
    bind(adapter_id, root)     -> {"bound": bool, "binding": {...}}
    probe(adapter_id, root)    -> {"consumed": bool|None, "surface": str,
                                   "evidence": dict}
    lifecycle(adapter_id, root, event) -> dict
        # event in restart|upgrade|rebind|host_installed|host_removed
    health(adapter_id, root)   -> {"regression": bool, "detail": str}

Honesty rules encoded here (Live Means Live, DEC-2026-0927-01)
--------------------------------------------------------------
* IDE plugin hosts are **not** binary-only: detection scans the host's own
  plugin/config surfaces — JetBrains config directories
  (``%APPDATA%\\JetBrains\\*``, ``~/.config/JetBrains/*``, macOS
  ``~/Library/Application Support/JetBrains/*``), install/plugin directories
  (Toolbox, ``%ProgramFiles%\\JetBrains``), ``disabled_plugins.txt``, Eclipse
  install roots (``ECLIPSE_HOME``, ``~/eclipse``) with
  ``bundles.info``/``plugins/*.jar``, and workspace ``.metadata/.plugins``.
* Detection is deterministic ``installed``/``absent``/``unknown``. Positive
  plugin-surface evidence wins; a clean scan of existing host roots is
  ``absent``; an *unreadable* authoritative surface yields ``unknown`` — and
  ``unknown`` never becomes supported (no activation, no binding, no
  consumption claim; ``health`` flags it).
* Only **detected** environments activate. Activation is a safe, idempotent,
  managed merge into the plugin's project configuration surface (the catalog
  target the plugin auto-loads) with marker-bounded blocks: user content
  outside the markers, foreign JSON keys, and unparseable files are never
  destroyed. ``uninstall()`` reverses exactly our own contribution.
* The LIVE PROBE only claims ``consumed=True`` from **host-owned** evidence
  (the host recording a reference to our binding file). With a host present
  but no reachable consumption surface, the probe honestly returns
  ``consumed=None`` with an explicit ``evidence_gap`` — file existence is
  never presented as consumption proof. Absent host = proven
  ``consumed=False`` (no consumer can exist).
* Binding carries world/repo/HEAD/plan/wave/work-unit/obligations/decisions/
  health/freshness from **read-only** durable sources (this module never
  writes ``governance/obligations/ledger.jsonl``; it never calls obligation
  ``sync()``). Host or contract change (HEAD move, plan/wave change, contract
  bump, world change) shows up as stable-field drift, which invalidates
  ``bind()``/``health()`` until ``lifecycle(..., "rebind")`` refreshes it.

Detection marker caveats (honest gaps, tested as documented behavior)
---------------------------------------------------------------------
Marker substrings are case-insensitive and chosen from known plugin ids
(e.g. JetBrains AI Assistant = ``com.intellij.ml.llm``, confirmed against
JetBrains YouTrack). Where a vendor's exact id could not be confirmed
offline (Continue/Eclipse AI marketplace ids), the marker set is the
vendor-name substring; if a real install uses a different id the result is
``absent`` with the tried markers listed in evidence — never a fabricated
``installed``.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from tools import cosmos_proc as subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_repo_root = Path(__file__).resolve().parents[2]
if str(_repo_root) not in sys.path:
    sys.path.insert(0, str(_repo_root))

# ---------------------------------------------------------------------------
# Family seam constants
# ---------------------------------------------------------------------------

FAMILY = "jetbrains-eclipse"
ADAPTERS = [
    "jetbrains-ai",
    "cody-jetbrains",
    "codeium-jetbrains",
    "tabnine",
    "continue-jetbrains",
    "eclipse-ai",
]

#: Binding/activation contract version. Bumping it is a contract change:
#: every existing artifact then reads as stale (``bind`` False, ``health``
#: regression) until rebind — host/contract change invalidates stale state.
CONTRACT = "lc1.29/1"
WORK_UNIT = "LC1.29"
WORK_OBLIGATION = "OBL-LAUNCH-LC1.29"
#: Durable plan of record for this work unit, used only when the obligation
#: registry is unavailable to derive the citation path from.
FALLBACK_PLAN = "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md"

LIFECYCLE_EVENTS = ("restart", "upgrade", "rebind", "host_installed", "host_removed")

#: Payload keys compared for in-sync/staleness. Everything else in the
#: artifact payload (obligations/decisions/health/freshness) is an honestly
#: timestamped volatile snapshot, not a liveness claim.
STABLE_KEYS = ("contract", "family", "adapter", "work_unit", "world", "repo", "head", "plan", "wave")

_BINDING_FENCE = "```cosmos-binding"

#: dim1 (researched) — LC1.32/G4 recensus evidence gathered 2026-09-28 from
#: the JetBrains Marketplace public API (``/api/searchPlugins``,
#: ``/api/plugins/<id>``), vendor documentation pages, and full recursive
#: scans of the downloaded vendor artifacts (sha256 recorded per artifact).
#: Verdict semantics — ``confirmed``: the exact catalog target path occurs
#: in the vendor artifact; ``refuted``: a complete artifact scan (every
#: entry, incl. nested jars) contains no such path; ``unverified``: no
#: vendor artifact could be obtained to scan. Verdicts are about the
#: catalog's ``auto_load_mechanism`` claim, not about vendor quality.
DIM1_RESEARCH: dict[str, dict[str, Any]] = {
    "jetbrains-ai": {
        "id_confirmed": True,
        "marketplace": {"id": 22282, "xml_id": "com.intellij.ml.llm",
                        "name": "JetBrains AI Assistant",
                        "source": "JetBrains Marketplace API, search=AI Assistant (2026-09-28)"},
        "artifact": {"file": "ml-llm-262.10968.135.zip", "version": "262.10968.135",
                     "update_id": 1181626, "bytes": 93366235,
                     "sha256": "3088ead41095782e2eb471ef2904e8c4f3341820f4d99c8e4f91bddf19aa390c",
                     "scan": "all 93 entries (380.8 MiB uncompressed), incl. every nested jar"},
        "mechanism": {
            "target": ".jetbrains/ai-instructions.md",
            "verdict": "refuted",
            "evidence": [
                "no occurrence of 'ai-instructions' in any plugin entry; the only "
                "'instructions.md' string is the internal ACP resource "
                "'action-instructions.md' (ml-llm/.../intellij.ml.llm.agents.acp.jar!"
                "com/intellij/ml/llm/agents/acp/registry/AcpChatAgentKt.class)",
                "official help page www.jetbrains.com/help/idea/ai-assistant.html "
                "(HTTP 200, fetched 2026-09-28) contains no 'ai-instructions' mention",
            ],
            "residual_uncertainty": "a dynamically assembled path cannot be ruled out by "
                                    "string scan alone; no positive evidence exists either",
        },
    },
    "cody-jetbrains": {
        "id_confirmed": True,
        "marketplace": {"id": 9682, "xml_id": "com.sourcegraph.jetbrains",
                        "name": "Cody: AI Code Assistant",
                        "source": "JetBrains Marketplace API search=cody + Sourcegraph install doc link (2026-09-28)"},
        "artifact": {"file": "Sourcegraph-7.155.0.zip", "version": "7.155.0",
                     "update_id": 1080642, "bytes": 244928302,
                     "sha256": "8642ac7319fa5428ace910f93c6904333c7864339d8a483dfbe188219cd75aa0",
                     "scan": "all 68 entries (738.4 MiB uncompressed), incl. explicit pass "
                             "over the >110 MiB node runtimes"},
        "mechanism": {
            "target": ".cody/instructions.md",
            "verdict": "refuted",
            "evidence": [
                "agent bundle Sourcegraph/agent/index.js (23 MiB) contains "
                "'.cody/commands.json' and '.cody/ignore' literals but no "
                "'instructions.md' or 'cody/instructions' string",
                "Sourcegraph-7.155.0.jar classes referencing 'instructions' are the "
                "edit-prompt UI (InstructionsInputTextArea), not a workspace file",
                "sourcegraph.com/docs/cody/clients/install-jetbrains (HTTP 200) static "
                "HTML carries no instructions-path text (client-rendered docs)",
            ],
            "residual_uncertainty": "VS Code Cody historically documented this path; the "
                                    "JetBrains artifact shows no equivalent — scope difference "
                                    "cannot be confirmed from static HTML docs",
        },
    },
    "codeium-jetbrains": {
        "id_confirmed": True,
        "marketplace": {"id": 20540, "xml_id": "com.codeium.intellij",
                        "name": "Windsurf Plugin for Python, JS, Java, Go... (vendor: Codeium)",
                        "source": "JetBrains Marketplace API /api/plugins/20540 (2026-09-28); "
                                  "catalog docs page codeium.com/jetbrains_tutorial links id 20540"},
        "artifact": {"file": "codeium-2.12.27.zip", "version": "2.12.27",
                     "update_id": 1141895, "bytes": 58724747,
                     "sha256": "df8e97f079ab3d48167123b8b588699b0d9643795c3c612d67f0bd83789bc3a9",
                     "scan": "all 89 entries (max entry 24.6 MiB), incl. nested jars"},
        "mechanism": {
            "target": ".codeium/instructions.md",
            "verdict": "refuted",
            "evidence": [
                "no 'codeium/instructions', 'instructions.md' or workspace-instruction "
                "string in any entry; bare 'instruction' matches are native-library "
                "symbols (grpc/netty) only",
                "marketplace listing shows Codeium's consumer plugin rebranded to Windsurf; "
                "no instructions-file mechanism present in artifact",
            ],
            "residual_uncertainty": "instruction features may exist server-side after login; "
                                    "no local-file mechanism exists in the artifact",
        },
    },
    "tabnine": {
        "id_confirmed": True,
        "marketplace": {"id": 12798, "xml_id": "com.tabnine.TabNine",
                        "name": "(Legacy) Tabnine",
                        "source": "JetBrains Marketplace API search=tabnine (2026-09-28); "
                                  "listing states 'Tabnine does not onboard new users to this "
                                  "plugin'; Enterprise variant id 21531 com.tabnine.TabNine-Enterprise"},
        "artifact": {"file": "TabNine-1.285.0.zip", "version": "1.285.0",
                     "update_id": 926466, "bytes": 3670067,
                     "sha256": "89993d5a9f77c6b08969eb8ddfac3b35dc4c92e7666b0916ac1fb2e7f3d3f0e6",
                     "scan": "all 10 outer entries incl. all entries of nested Common-1.285.0.jar"},
        "mechanism": {
            "target": ".tabnine/instructions.md",
            "verdict": "refuted",
            "evidence": [
                "the only 'instructions' strings are the inline-render class "
                "com/tabnineCommon/inline/render/RenderingInstructions (unrelated)",
                "no '.tabnine/instructions.md' or workspace-instruction string anywhere "
                "in the plugin",
            ],
            "residual_uncertainty": "team instructions may be delivered via Tabnine's cloud "
                                    "config after authentication; no workspace-file mechanism "
                                    "exists in the artifact",
        },
    },
    "continue-jetbrains": {
        "id_confirmed": True,
        "marketplace": {"id": 22707, "xml_id": "com.github.continuedev.continueintellijextension",
                        "name": "Continue",
                        "source": "JetBrains Marketplace API /api/plugins/22707 "
                                  "(vendor continue-dev, verified) (2026-09-28)"},
        "artifact": {"file": "continue-intellij-extension-1.0.67.zip", "version": "1.0.67",
                     "update_id": 999438, "bytes": 373241392,
                     "sha256": "8409563c7d5b75fe1d89d9d484e21536ebb2aefb2091301beb65442e0b227489",
                     "scan": "extension jar fully scanned (positive-evidence scan; core "
                             "binaries are platform runtimes)"},
        "mechanism": {
            "target": ".continue/config.json",
            "verdict": "confirmed",
            "evidence": [
                "continue-intellij-extension-1.0.67.jar!com/github/continuedev/"
                "continueintellijextension/continue/ConfigJsonSchemaFileProvider.class "
                "matches both '/.continue/config.json' and '\\.continue\\config.json' "
                "with endsWith checks on VirtualFile",
                "continue/IntelliJIDE.class watches workspace files 'config.json' and "
                "'config.yaml'; plugin ships its own config_schema.json "
                "($defs.SerializedContinueConfig)",
            ],
            "residual_uncertainty": "artifact proves the host recognises the path; live "
                                    "load/consumption must come from a running host "
                                    "(live probe), and the plugin also supports config.yaml "
                                    "and a global ~/.continue home",
        },
    },
    "eclipse-ai": {
        "id_confirmed": False,
        "marketplace": None,
        "artifact": None,
        "mechanism": {
            "target": ".eclipse/ai-conventions.md",
            "verdict": "unverified",
            "evidence": [
                "catalog docs_url www.eclipse.org/ide/ai (HTTP 200, fetched 2026-09-28) "
                "resolves to the generic 'Developer Tools & IDE' page with no "
                "ai-conventions or instructions mention",
                "marketplace.eclipse.org search is client-rendered; no solution listing "
                "recoverable statically, no p2 bundle found matching the markers",
                "web search for '.eclipse/ai-conventions' returns no source evidence",
            ],
            "residual_uncertainty": "no vendor artifact exists to scan; GitHub code search "
                                    "is login-walled",
        },
    },
}


@dataclass(frozen=True)
class MemberSpec:
    adapter_id: str
    label: str
    target: str  # project-relative file the plugin auto-loads (catalog target)
    style: str  # "markdown" | "json"
    host: str  # "jetbrains" | "eclipse"
    markers: tuple[str, ...]  # case-insensitive substrings proving plugin presence
    supporting_homes: tuple[str, ...]  # vendor global homes; evidence only, never decisive


MEMBERS: dict[str, MemberSpec] = {
    "jetbrains-ai": MemberSpec(
        adapter_id="jetbrains-ai",
        label="JetBrains AI Assistant",
        target=".jetbrains/ai-instructions.md",
        style="markdown",
        host="jetbrains",
        # com.intellij.ml.llm is the AI Assistant plugin id (confirmed in
        # JetBrains YouTrack issue texts and the Marketplace API); the real
        # config dir installed from the marketplace is 'ml-llm' (observed on a
        # provisioned 2025.3 host, 2026-09-28), so both spellings match.
        markers=("com.intellij.ml.llm", "ml.llm", "ml-llm", "ai-assistant"),
        supporting_homes=(),
    ),
    "cody-jetbrains": MemberSpec(
        adapter_id="cody-jetbrains",
        label="Cody (JetBrains)",
        target=".cody/instructions.md",
        style="markdown",
        host="jetbrains",
        markers=("com.sourcegraph.cody", "sourcegraph", "cody"),
        supporting_homes=(),
    ),
    "codeium-jetbrains": MemberSpec(
        adapter_id="codeium-jetbrains",
        label="Codeium (JetBrains)",
        target=".codeium/instructions.md",
        style="markdown",
        host="jetbrains",
        markers=("com.codeium", "codeium"),
        supporting_homes=(".codeium",),
    ),
    "tabnine": MemberSpec(
        adapter_id="tabnine",
        label="Tabnine",
        target=".tabnine/instructions.md",
        style="markdown",
        host="jetbrains",
        markers=("com.tabnine", "tabnine"),
        supporting_homes=(".tabnine",),
    ),
    "continue-jetbrains": MemberSpec(
        adapter_id="continue-jetbrains",
        label="Continue (JetBrains)",
        target=".continue/config.json",
        style="json",
        host="jetbrains",
        # Marketplace id could not be confirmed offline; the vendor substring
        # is the deterministic probe (documented honest gap above).
        markers=("continue",),
        supporting_homes=(".continue",),
    ),
    "eclipse-ai": MemberSpec(
        adapter_id="eclipse-ai",
        label="Eclipse AI",
        target=".eclipse/ai-conventions.md",
        style="markdown",
        host="eclipse",
        # Exact marketplace bundle id unconfirmed offline (honest gap):
        # if a real install ships another id, detect() returns absent with
        # these markers listed rather than a fabricated installed.
        markers=("org.eclipse.ai", "eclipse.ai", "eclipseai", "ai.conventions"),
        supporting_homes=(),
    ),
}


def _member(adapter_id: str) -> MemberSpec:
    if adapter_id not in MEMBERS:
        raise KeyError(
            f"unknown adapter {adapter_id!r} in family {FAMILY!r}; available: "
            + ", ".join(sorted(MEMBERS))
        )
    return MEMBERS[adapter_id]


def _marker_namespace(spec: MemberSpec) -> str:
    return spec.adapter_id.replace("-", "").upper()


def _start_marker(spec: MemberSpec) -> str:
    return f"<!-- COSMOS-{_marker_namespace(spec)}-DOOR:START -->"


def _end_marker(spec: MemberSpec) -> str:
    return f"<!-- COSMOS-{_marker_namespace(spec)}-DOOR:END -->"


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Host root discovery (env-derived so tests are hermetic and real-machine
# detection stays a pure read of the machine)
# ---------------------------------------------------------------------------


def _env_dir(*keys: str) -> Path | None:
    for key in keys:
        value = os.environ.get(key)
        if value:
            path = Path(value)
            if path.is_dir():
                return path
    return None


def _dedup(paths: list[Path]) -> list[Path]:
    seen: set[str] = set()
    out: list[Path] = []
    for path in paths:
        key = str(path).lower() if os.name == "nt" else str(path)
        if key not in seen:
            seen.add(key)
            out.append(path)
    return out


def jetbrains_roots() -> list[Path]:
    """Candidate JetBrains host roots (config + install), env-derived."""
    roots: list[Path] = []
    roaming = _env_dir("APPDATA")
    local = _env_dir("LOCALAPPDATA")
    home = _env_dir("HOME", "USERPROFILE")
    program_files = _env_dir("PROGRAMFILES", "ProgramFiles")
    if roaming:
        roots.append(roaming / "JetBrains")
    if local:
        roots.append(local / "JetBrains")  # Toolbox apps + product data
    if program_files:
        roots.append(program_files / "JetBrains")
    if home:
        roots.append(home / ".config" / "JetBrains")  # Linux
        roots.append(home / ".local" / "share" / "JetBrains")
        roots.append(home / "Library" / "Application Support" / "JetBrains")
        roots.append(home / "Applications")  # user-level macOS app bundles
    return _dedup(roots)


def eclipse_roots() -> list[Path]:
    """Candidate Eclipse host roots (installs + p2 bundle pools), env-derived."""
    roots: list[Path] = []
    eclipse_home = os.environ.get("ECLIPSE_HOME")
    if eclipse_home:
        roots.append(Path(eclipse_home))
    home = _env_dir("HOME", "USERPROFILE")
    program_files = _env_dir("PROGRAMFILES", "ProgramFiles")
    if home:
        roots.append(home / "eclipse")
        # Multiple downloaded builds: ~/eclipse-*, shallow scan of children.
        try:
            for child in sorted(home.iterdir()):
                if child.is_dir() and child.name.lower().startswith("eclipse"):
                    roots.append(child)
        except OSError:
            pass
        roots.append(home / ".eclipse")  # p2 bundle pool / old-style config
    if program_files:
        roots.append(program_files / "eclipse")
        roots.append(program_files / "Eclipse Foundation")
    return _dedup(roots)


# ---------------------------------------------------------------------------
# Bounded scanning primitives
# ---------------------------------------------------------------------------

_JETBRAINS_SCAN_DEPTH = 7
_JETBRAINS_NODE_BUDGET = 600
_ECLIPSE_SCAN_DEPTH = 7
_ECLIPSE_NODE_BUDGET = 500
_TEXT_SUFFIXES = {".txt", ".log", ".json", ".xml", ".info", ".md", ".yml", ".yaml", ".config", ".properties"}
_PROBE_FILE_CAP = 400
_PROBE_FILE_MAX_BYTES = 512 * 1024
_MAX_MATCHES = 25
_MAX_REFS = 5


def _walk_bounded(root: Path, max_depth: int, node_budget: int, errors: list[dict[str, str]]):
    """Yield ``(dir_path, depth)`` breadth-first with a hard node budget.

    I/O errors on existing surfaces are recorded into ``errors`` (they make
    detection ``unknown`` when no positive evidence exists) rather than
    crashing the scan.
    """
    from collections import deque

    queue: deque[tuple[Path, int]] = deque([(root, 0)])
    visited = 0
    while queue and visited < node_budget:
        path, depth = queue.popleft()
        visited += 1
        yield path, depth
        if depth >= max_depth:
            continue
        try:
            with os.scandir(path) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            queue.append((Path(entry.path), depth + 1))
                    except OSError as exc:
                        errors.append({"path": entry.path, "error": f"{type(exc).__name__}: {exc}"})
        except OSError as exc:
            errors.append({"path": str(path), "error": f"{type(exc).__name__}: {exc}"})


def _marker_hit(text: str, markers: tuple[str, ...]) -> str | None:
    lowered = text.lower()
    for marker in markers:
        if marker.lower() in lowered:
            return marker
    return None


# ---------------------------------------------------------------------------
# detect
# ---------------------------------------------------------------------------


def _scan_jetbrains_root(root: Path, spec: MemberSpec, matches: list[dict[str, str]],
                         errors: list[dict[str, str]], scanned: list[dict[str, str]]) -> None:
    scanned.append({"kind": "jetbrains-root", "path": str(root)})
    for path, _depth in _walk_bounded(root, _JETBRAINS_SCAN_DEPTH, _JETBRAINS_NODE_BUDGET, errors):
        try:
            entries = list(os.scandir(path))
        except OSError as exc:  # recorded by the walker too; keep deterministic
            errors.append({"path": str(path), "error": f"{type(exc).__name__}: {exc}"})
            continue
        for entry in entries:
            name = entry.name
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                is_file = entry.is_file(follow_symlinks=False)
            except OSError as exc:
                errors.append({"path": entry.path, "error": f"{type(exc).__name__}: {exc}"})
                continue
            # 1) Plugin directories under a ``plugins`` dir.
            if is_dir and Path(entry.path).parent.name == "plugins":
                hit = _marker_hit(name, spec.markers)
                if hit:
                    matches.append({"surface": "plugin-dir", "path": entry.path, "matched": hit})
            # 2) Plugin jars/zips under a ``plugins`` dir (and their lib/ dirs).
            if is_file and Path(entry.path).parent.parent.name == "plugins" and \
                    Path(entry.path).suffix.lower() in {".jar", ".zip"}:
                hit = _marker_hit(name, spec.markers)
                if hit:
                    matches.append({"surface": "plugin-jar", "path": entry.path, "matched": hit})
            # 3) The IDE's disabled-plugin registry: one plugin id per line.
            if is_file and name.lower() == "disabled_plugins.txt":
                try:
                    text = Path(entry.path).read_text(encoding="utf-8", errors="strict")
                except (OSError, UnicodeDecodeError) as exc:
                    errors.append({"path": entry.path, "error": f"{type(exc).__name__}: {exc}"})
                    continue
                for line in text.splitlines():
                    hit = _marker_hit(line, spec.markers)
                    if hit:
                        matches.append({"surface": "disabled-plugins", "path": entry.path,
                                        "matched": hit, "detail": line.strip()[:200]})


def _scan_eclipse_root(root: Path, spec: MemberSpec, matches: list[dict[str, str]],
                       errors: list[dict[str, str]], scanned: list[dict[str, str]]) -> None:
    scanned.append({"kind": "eclipse-root", "path": str(root)})
    for path, _depth in _walk_bounded(root, _ECLIPSE_SCAN_DEPTH, _ECLIPSE_NODE_BUDGET, errors):
        # 1) Installed bundles: jars/child dirs directly under ``plugins/``.
        if path.name == "plugins":
            try:
                with os.scandir(path) as it:
                    for entry in it:
                        hit = _marker_hit(entry.name, spec.markers)
                        if hit:
                            matches.append({"surface": "eclipse-plugin", "path": entry.path, "matched": hit})
            except OSError as exc:
                errors.append({"path": str(path), "error": f"{type(exc).__name__}: {exc}"})
        # 2) The p2 simple-configurator registry: one bundle per line.
        for candidate in (path / "bundles.info",
                          path / "configuration" / "org.eclipse.equinox.p2.simple.configurator" / "bundles.info"):
            if candidate.is_file():
                try:
                    text = candidate.read_text(encoding="utf-8", errors="strict")
                except (OSError, UnicodeDecodeError) as exc:
                    errors.append({"path": str(candidate), "error": f"{type(exc).__name__}: {exc}"})
                    continue
                for line in text.splitlines():
                    hit = _marker_hit(line, spec.markers)
                    if hit:
                        matches.append({"surface": "bundles-info", "path": str(candidate),
                                        "matched": hit, "detail": line.strip()[:200]})


def _scan_eclipse_workspace(root: Path, spec: MemberSpec, matches: list[dict[str, str]],
                            errors: list[dict[str, str]], scanned: list[dict[str, str]]) -> None:
    """Project-root surface: an Eclipse *workspace* checkout carries
    ``.metadata/.plugins/<bundle>`` (worktree-hermetic detection surface)."""
    plugins = Path(root) / ".metadata" / ".plugins"
    if not plugins.is_dir():
        return
    scanned.append({"kind": "eclipse-workspace", "path": str(plugins)})
    try:
        with os.scandir(plugins) as it:
            for entry in it:
                hit = _marker_hit(entry.name, spec.markers)
                if hit:
                    matches.append({"surface": "workspace-plugin", "path": entry.path, "matched": hit})
    except OSError as exc:
        errors.append({"path": str(plugins), "error": f"{type(exc).__name__}: {exc}"})


def detect(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Deterministic installed/absent/unknown detection for one member.

    Read-only: enumerates env-derived host roots and plugin/config surfaces.
    Positive evidence wins; otherwise an unreadable authoritative surface is
    ``unknown`` (never supported); otherwise ``absent``.
    """
    spec = _member(adapter_id)
    root = Path(root)
    matches: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    scanned: list[dict[str, str]] = []

    if spec.host == "jetbrains":
        for candidate in jetbrains_roots():
            if candidate.is_dir():
                _scan_jetbrains_root(candidate, spec, matches, errors, scanned)
    else:
        for candidate in eclipse_roots():
            if candidate.is_dir():
                _scan_eclipse_root(candidate, spec, matches, errors, scanned)
        _scan_eclipse_workspace(root, spec, matches, errors, scanned)

    supporting: list[str] = []
    home = _env_dir("HOME", "USERPROFILE")
    if home is not None:
        for rel in spec.supporting_homes:
            if (home / rel).exists():
                supporting.append(str(home / rel))

    if matches:
        status, method = "installed", f"{spec.host}-plugin-surface-match"
    elif errors:
        status, method = "unknown", f"{spec.host}-authoritative-surface-unreadable"
    elif not scanned:
        status, method = "absent", "no-host-roots"
    else:
        status, method = "absent", f"{spec.host}-host-root-scan-clean"

    return {
        "status": status,
        "method": method,
        "evidence": {
            "host": spec.host,
            "markers": list(spec.markers),
            "scanned": scanned,
            "matches": matches[:_MAX_MATCHES],
            "match_count": len(matches),
            "errors": errors[:10],
            "supporting": supporting,
        },
    }


# ---------------------------------------------------------------------------
# World / binding facts (all read-only)
# ---------------------------------------------------------------------------


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=15)


def _world_facts(root: Path) -> dict[str, Any]:
    manifest = Path(root) / "cosmos.environment.json"
    facts: dict[str, Any] = {"environment_id": None, "bound": False, "state_revision": None,
                             "stale": False, "error": None}
    if not manifest.is_file():
        facts["error"] = "no cosmos.environment.json at project root"
        return facts
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        facts["environment_id"] = data.get("environment_id")
        facts["bound"] = bool(facts["environment_id"])
        if not facts["bound"]:
            facts["error"] = "manifest readable but environment_id missing"
    except (OSError, json.JSONDecodeError) as exc:
        facts["error"] = f"{type(exc).__name__}: {exc}"
    state_path = Path(root) / ".cosmos" / "project-state.json"
    if state_path.is_file():
        try:
            facts["state_revision"] = json.loads(state_path.read_text(encoding="utf-8")).get("revision")
        except (OSError, json.JSONDecodeError):
            facts["state_revision"] = None
    return facts


def _head_and_branch(root: Path) -> tuple[str | None, str | None]:
    try:
        head = _git(root, "rev-parse", "HEAD")
        branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    except (OSError, subprocess.SubprocessError):
        return None, None
    head_sha = head.stdout.strip() if head.returncode == 0 else None
    branch_name = branch.stdout.strip() if branch.returncode == 0 else None
    return (head_sha or None), (branch_name or None)


def _obligations_plan_wave(root: Path) -> tuple[dict[str, Any], str | None, str | None, list[str]]:
    """Read-only obligation summary, plan citation and active wave.

    Never calls ``sync()`` — this module must not touch the ledger.
    """
    notes: list[str] = []
    fallback_plan = FALLBACK_PLAN if (Path(root) / FALLBACK_PLAN).is_file() else None
    try:
        from tools import cosmos_obligations as obl

        registry = obl.load_registry(root)
        unresolved = 0
        active: list[str] = []
        for obligation in registry.values():
            if obligation.state in (obl.OPEN, obl.IN_PROGRESS, obl.WAITING_OPERATOR, obl.CLAIMED_UNCERTIFIED):
                unresolved += 1
            if obligation.state in (obl.IN_PROGRESS, obl.WAITING_OPERATOR):
                active.append(obligation.obligation_id)
        obligations = {"available": True, "total": len(registry), "unresolved": unresolved,
                       "active": sorted(active)[:20]}
        plan: str | None = None
        for obligation in registry.values():
            if obligation.namespace == "LAUNCH" and getattr(obligation, "local_id", None) == WORK_UNIT:
                citation_paths = sorted({key.rsplit("#", 1)[0] for key in obligation.citations})
                if citation_paths:
                    plan = citation_paths[0]
                break
        if plan is None:
            plan = fallback_plan
            if plan is None:
                notes.append("plan: no obligation citation and no master plan file at root")
        try:
            wave = obl.derive_waves(root).get("active_wave")
        except Exception as exc:  # noqa: BLE001 - honest degradation
            wave = None
            notes.append(f"wave: derivation failed ({type(exc).__name__}: {exc})")
        return obligations, plan, wave, notes
    except Exception as exc:  # noqa: BLE001 - no registry / integrity failure
        obligations = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
        plan = fallback_plan
        if plan is None:
            notes.append("plan: obligation registry unavailable and no master plan file at root")
        notes.append("wave: obligation registry unavailable")
        return obligations, plan, None, notes


def _decisions_facts(root: Path) -> dict[str, Any]:
    try:
        from tools.cosmos_session_start import decision_facts

        return {"available": True, **decision_facts(Path(root))}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}


def _capability_facts(root: Path) -> dict[str, Any]:
    try:
        from tools.cosmos_session_start import capability_facts

        return {"available": True, **capability_facts(Path(root))}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}


def _binding(adapter_id: str, root: Path) -> dict[str, Any]:
    spec = _member(adapter_id)
    world = _world_facts(root)
    head, branch = _head_and_branch(root)
    obligations, plan, wave, notes = _obligations_plan_wave(root)
    decisions = _decisions_facts(root)
    # Same semantics as cosmos_session_start.world_facts: a HEAD with no
    # matching project-state revision is a stale World snapshot.
    world_stale = bool(head) and world.get("state_revision") != head
    return {
        "adapter": spec.adapter_id,
        "family": FAMILY,
        "contract": CONTRACT,
        "work_unit": WORK_UNIT,
        "world": {
            "environment_id": world.get("environment_id"),
            "bound": bool(world.get("bound")),
            "stale": world_stale,
            "state_revision": world.get("state_revision"),
            "error": world.get("error"),
        },
        "repo": {"root": str(root), "branch": branch},
        "head": head,
        "plan": plan,
        "wave": wave,
        "obligations": obligations,
        "decisions": decisions,
        "health": {"world_stale": world_stale, "capabilities": _capability_facts(root)},
        "freshness": {"generated_at": _utc_now(), "world_stale": world_stale},
        "notes": notes,
    }


def _stable_view(binding: dict[str, Any]) -> dict[str, Any]:
    return {
        "contract": binding.get("contract"),
        "family": binding.get("family"),
        "adapter": binding.get("adapter"),
        "work_unit": binding.get("work_unit"),
        "world": (binding.get("world") or {}).get("environment_id"),
        "repo": (binding.get("repo") or {}).get("root"),
        "head": binding.get("head"),
        "plan": binding.get("plan"),
        "wave": binding.get("wave"),
    }


def _drift(artifact_payload: dict[str, Any] | None, binding: dict[str, Any]) -> list[str]:
    """Stable-field drift between an artifact's embedded binding and the
    current binding. Any drift = stale certification (host/contract change)."""
    if not artifact_payload:
        return ["missing-artifact"]
    current = _stable_view(binding)
    drifted: list[str] = []
    for key in STABLE_KEYS:
        if artifact_payload.get(key) != current.get(key):
            drifted.append(key)
    return drifted


# ---------------------------------------------------------------------------
# Artifact rendering / reading (the plugin's project config surface)
# ---------------------------------------------------------------------------


def _artifact_payload(spec: MemberSpec, binding: dict[str, Any]) -> dict[str, Any]:
    return {
        "contract": binding["contract"],
        "family": FAMILY,
        "adapter": spec.adapter_id,
        "work_unit": WORK_UNIT,
        "world": binding["world"]["environment_id"],
        "repo": binding["repo"]["root"],
        "head": binding["head"],
        "plan": binding["plan"],
        "wave": binding["wave"],
        # volatile, honestly timestamped snapshot (not a liveness claim):
        "obligations": binding["obligations"],
        "decisions": binding["decisions"],
        "health": binding["health"],
        "freshness": binding["freshness"]["generated_at"],
    }


def _render_block(spec: MemberSpec, payload: dict[str, Any]) -> str:
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    world = payload.get("world") or "(unbound)"
    head = (payload.get("head") or "none")[:12]
    summary = (
        f"- world: {world} · HEAD {head} · wave {payload.get('wave') or 'unknown'} "
        f"· plan {payload.get('plan') or 'unknown'}\n"
        f"- work-unit: {WORK_UNIT} · contract {payload.get('contract')} "
        f"· freshness {payload.get('freshness')}\n"
    )
    return (
        f"{_start_marker(spec)}\n"
        f"# Cosmos world doorway ({spec.adapter_id})\n"
        "\n"
        "The world is presented, not inferred: read the binding below as the\n"
        f"current Cosmos world for this checkout ({FAMILY}, {WORK_UNIT}).\n"
        "\n"
        f"{_BINDING_FENCE}\n"
        f"{blob}\n"
        "```\n"
        "\n"
        f"{summary}"
        f"{_end_marker(spec)}\n"
    )


_PAYLOAD_RE = re.compile(re.escape(_BINDING_FENCE) + r"\n(\{[^\n]*\})\n```", re.MULTILINE)


def _read_markdown_payload(text: str, spec: MemberSpec) -> tuple[dict[str, Any] | None, str]:
    """Return ``(payload, status)`` with status ok|corrupt|missing."""
    start = _start_marker_text(text, spec)
    end = _end_marker_text(text, spec)
    if start is None or end is None or end < start:
        return None, "missing"
    block = text[start:end]
    match = _PAYLOAD_RE.search(block)
    if not match:
        return None, "corrupt"
    try:
        payload = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None, "corrupt"
    if not isinstance(payload, dict):
        return None, "corrupt"
    return payload, "ok"


def _start_marker_text(text: str, spec: MemberSpec) -> int | None:
    index = text.find(_start_marker(spec))
    return index if index >= 0 else None


def _end_marker_text(text: str, spec: MemberSpec) -> int | None:
    index = text.find(_end_marker(spec))
    return index if index >= 0 else None


def _read_artifact(spec: MemberSpec, root: Path) -> tuple[dict[str, Any] | None, str, Path]:
    """Return ``(payload, status, target_path)``; status ok|corrupt|missing."""
    target = Path(root) / spec.target
    if not target.is_file():
        return None, "missing", target
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None, "corrupt", target
    if spec.style == "json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None, "corrupt", target
        if not isinstance(data, dict):
            return None, "corrupt", target
        payload = data.get("cosmos")
        if not isinstance(payload, dict):
            return None, "missing", target
        return payload, "ok", target
    payload, status = _read_markdown_payload(text, spec)
    return payload, status, target


# ---------------------------------------------------------------------------
# activate / uninstall
# ---------------------------------------------------------------------------


def _central() -> Any:
    from tools import cosmos_project_adapters as central

    return central


def _project_canonical(canonical: dict[str, Any]) -> dict[str, Any]:
    """Project the canonical engine result to the legacy five-key shape
    ``{action, native_paths, safe, reason, detected}`` — reproducing every
    legacy reason string for parity."""
    detected = canonical["detection"]["status"]
    if canonical["reason_code"] == "host_not_detected":
        return {
            "action": "noop",
            "native_paths": [],
            "safe": True,
            "reason": f"host_{detected}: only detected environments activate",
            "detected": detected,
        }
    return {
        "action": canonical["action"],
        "native_paths": canonical["native_paths"],
        "safe": canonical["safe"],
        "reason": canonical["reason"],
        "detected": detected,
    }


def activate(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """P0-02 forwarding wrapper over the canonical activation engine.

    Delegates to ``tools.cosmos_project_adapters.activate_adapter`` (the single
    authoritative activation entrypoint) and projects its canonical result to
    the legacy ``{action, native_paths, safe, reason, detected}`` shape —
    reproducing every legacy reason string for parity.

    The legacy body's decision/write control flow is retired: detection
    gating, the manifest-only world contract, and every write now run through
    the engine and the central BR-1/BR-2 primitives.  Unexpected engine
    errors propagate exactly as the legacy body propagated them.
    """
    _member(adapter_id)  # KeyError contract for unknown members (legacy parity)
    return _project_canonical(_central().activate_adapter(adapter_id, Path(root)))


def uninstall(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Recovery: remove exactly our own contribution, nothing else.

    Marker blocks are excised; the JSON ``cosmos`` key is removed only when
    it belongs to this family. A file that becomes empty is deleted; a file
    with user content survives untouched. Idempotent.
    """
    spec = _member(adapter_id)
    root = Path(root)
    target = root / spec.target
    if not target.is_file():
        return {"action": "noop", "safe": True, "paths": [], "reason": "nothing installed"}
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return {"action": "noop", "safe": True, "paths": [str(target)],
                "reason": f"unreadable ({type(exc).__name__}): left untouched"}
    if spec.style == "json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return {"action": "noop", "safe": True, "paths": [str(target)],
                    "reason": "unparseable config: left untouched"}
        if not isinstance(data, dict) or "cosmos" not in data:
            return {"action": "noop", "safe": True, "paths": [], "reason": "nothing installed"}
        cosmos = data.get("cosmos")
        if isinstance(cosmos, dict) and cosmos.get("family") != FAMILY:
            return {"action": "noop", "safe": True, "paths": [],
                    "reason": "foreign cosmos key: left untouched"}
        data.pop("cosmos", None)
        if data:
            target.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        else:
            target.unlink()
        return {"action": "removed", "safe": True, "paths": [str(target)],
                "reason": "cosmos key removed; foreign keys preserved"}
    start = _start_marker_text(text, spec)
    end = _end_marker_text(text, spec)
    if start is None or end is None or end < start:
        return {"action": "noop", "safe": True, "paths": [], "reason": "nothing installed"}
    end += len(_end_marker(spec))
    remainder = (text[:start] + text[end:]).strip()
    if not remainder:
        target.unlink()
    else:
        target.write_text(remainder + "\n", encoding="utf-8")
    return {"action": "removed", "safe": True, "paths": [str(target)],
            "reason": "managed block excised; user content preserved"}


# ---------------------------------------------------------------------------
# bind
# ---------------------------------------------------------------------------


def bind(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Compute the current binding and whether the host artifact carries it.

    ``bound`` is True only when: host detected == installed, world manifest
    present, activation artifact exists, and every stable field of the
    artifact matches the current binding (any drift = stale = not bound).
    """
    spec = _member(adapter_id)
    root = Path(root)
    detected = detect(adapter_id, root)
    binding = _binding(adapter_id, root)
    payload, status, target = _read_artifact(spec, root)

    reason: str | None = None
    if detected["status"] == "unknown":
        reason = "detection_unknown: unknown never becomes supported"
    elif detected["status"] == "absent":
        reason = "host_absent: only detected environments bind"
    elif not binding["world"]["bound"]:
        reason = "world_unbound: " + str(binding["world"].get("error") or "no manifest")
    elif status == "missing":
        reason = "not_activated: no binding artifact at " + str(target)
    elif status == "corrupt":
        reason = "artifact_corrupt: binding artifact unreadable at " + str(target)

    drift: list[str] = []
    bound = reason is None
    if bound:
        drift = _drift(payload, binding)
        if drift:
            bound = False
            reason = "stale_binding: drift in " + ", ".join(drift)

    binding["freshness"]["artifact_in_sync"] = bound
    binding["freshness"]["drift"] = drift
    return {
        "bound": bound,
        "binding": binding,
        "reason": reason,
        "stale": bool(drift),
        "drift": drift,
        "detected": detected["status"],
        "artifact": {"path": str(target), "status": status},
    }


# ---------------------------------------------------------------------------
# LIVE PROBE
# ---------------------------------------------------------------------------


def _probe_reference_files(spec: MemberSpec, detected: dict[str, Any], root: Path) -> list[Path]:
    """Bounded list of host-owned text files eligible for the reference scan.

    Surfaces: every detected host root (config dirs, installs, workspace
    metadata) plus each member's vendor home (``~/.continue``,
    ``~/.codeium``, ``~/.tabnine``) — those are host-owned locations where a
    real vendor core writes its own logs/state.
    """
    files: list[Path] = []
    seen: set[str] = set()
    entry_budget = 6000  # total filesystem entries examined across all roots

    def add(path: Path) -> None:
        key = str(path)
        if key not in seen:
            seen.add(key)
            files.append(path)

    for entry in detected["evidence"]["scanned"]:
        base = Path(entry["path"])
        if not base.is_dir():
            continue
        text_budget = _PROBE_FILE_CAP
        for dirpath, dirnames, filenames in os.walk(base):
            entry_budget -= len(dirnames) + len(filenames)
            if entry_budget <= 0:
                return files
            # Host logs/config first: caches and indexes are huge and rarely
            # carry binding references; idea.log and options/ do.
            dirnames.sort(key=lambda d: (0 if d.lower() in
                                         {"log", "logs", "options", "system", "config"}
                                         else 1, d))
            for name in filenames:
                if text_budget <= 0:
                    return files
                suffix = Path(name).suffix.lower()
                if suffix in _TEXT_SUFFIXES:
                    add(Path(dirpath) / name)
                    text_budget -= 1
    # Vendor homes: host-owned logs/state for members that keep one.
    home = _env_dir("HOME", "USERPROFILE")
    if home is not None:
        for rel in spec.supporting_homes:
            base = home / rel
            if base.is_dir():
                budget = 200
                for dirpath, _dirnames, filenames in os.walk(base):
                    for name in filenames:
                        if budget <= 0:
                            break
                        if Path(name).suffix.lower() in _TEXT_SUFFIXES or name.lower().endswith(".jsonl"):
                            add(Path(dirpath) / name)
                            budget -= 1
    # Host-owned surfaces inside the project (IDEA .idea / Eclipse .metadata)
    for rel in ((".idea",), (".metadata",)):
        base = Path(root).joinpath(*rel)
        if base.is_dir():
            budget = 80
            for dirpath, _dirnames, filenames in os.walk(base):
                for name in filenames:
                    if budget <= 0:
                        break
                    if Path(name).suffix.lower() in _TEXT_SUFFIXES:
                        add(Path(dirpath) / name)
                        budget -= 1
    return files


def _headless_cli(spec: MemberSpec, detected: dict[str, Any]) -> str | None:
    """Reachable headless/validation CLI for the host, if any (honestly
    absent for most IDE plugin hosts)."""
    if spec.host == "jetbrains":
        for name in ("idea", "idea64", "idea.bat"):
            found = shutil.which(name)
            if found:
                return found
        return None
    # Eclipse: a console launchers is what headless modes run through.
    for entry in detected["evidence"]["scanned"]:
        base = Path(entry["path"])
        for name in ("eclipse", "eclipse.exe"):
            candidate = base / name
            if candidate.is_file():
                return str(candidate)
        if shutil.which("eclipse"):
            return shutil.which("eclipse")
    return None


def probe(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Live consumption probe.

    * host absent    -> ``consumed=False`` (certain: no consumer exists)
    * host unknown   -> ``consumed=None`` + evidence gap
    * host installed -> host-owned reference scan. A hit is real consumption
      evidence (``consumed=True``); otherwise ``consumed=None`` with an
      explicit ``evidence_gap`` — file existence is never consumption proof.
    """
    spec = _member(adapter_id)
    root = Path(root)
    detected = detect(adapter_id, root)

    if detected["status"] == "absent":
        return {"consumed": False, "surface": "host-absent",
                "evidence": {"detection": detected,
                             "reason": "no host consumer exists; consumption is impossible"}}
    if detected["status"] == "unknown":
        return {"consumed": None, "surface": "detection-unknown",
                "evidence": {"detection": detected,
                             "evidence_gap": "host surface unreadable; no consumption probe reachable"}}

    needles = [spec.target, spec.target.replace("\\", "/")]
    target_path = str(root / spec.target)
    if target_path not in needles:
        needles.append(target_path)
    # Second, weaker tier: basename-only occurrences. The IDE's file indexer
    # logs basenames (e.g. "Scheduling indexing of ai-instructions.md"), which
    # proves the host handled the file but NOT that the adapter's auto-load
    # mechanism consumed it — recorded as evidence, never as consumed=True.
    basename = spec.target.rsplit("/", 1)[-1]
    basename_tier = basename not in {"config.json", "config.yaml"}  # too generic to be signal
    references: list[dict[str, Any]] = []
    indexed_references: list[dict[str, Any]] = []
    scanned_files = 0
    for path in _probe_reference_files(spec, detected, root):
        scanned_files += 1
        if path == Path(root) / spec.target:
            continue
        try:
            if path.stat().st_size > _PROBE_FILE_MAX_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            hit = next((n for n in needles if n in line), None)
            if hit is not None:
                references.append({"path": str(path), "line": lineno,
                                   "excerpt": line.strip()[:160], "matched": hit})
                break
            if basename_tier and basename.lower() in line.lower() and \
                    len(indexed_references) < _MAX_REFS:
                indexed_references.append({"path": str(path), "line": lineno,
                                           "excerpt": line.strip()[:160],
                                           "matched": basename})
        if len(references) >= _MAX_REFS:
            break

    cli = _headless_cli(spec, detected)
    evidence: dict[str, Any] = {
        "detection": detected,
        "host_reference_files_scanned": scanned_files,
        "headless_cli": cli,
    }
    if indexed_references:
        evidence["indexed_references"] = indexed_references
    if references:
        evidence["references"] = references
        return {"consumed": True, "surface": "host-reference", "evidence": evidence}
    if indexed_references:
        evidence["evidence_gap"] = (
            "host-owned records only show generic file indexing of the binding file "
            "(basename tier, recorded in indexed_references); indexing is not the "
            "adapter's auto-load mechanism consuming the binding, and no headless "
            "validation command proves consumption — returning None, never a fake True"
        )
    else:
        evidence["evidence_gap"] = (
            "host installed but no host-owned record references the binding file and no "
            "headless validation command is available to prove consumption; returning None "
            "rather than presenting file existence as consumption proof"
        )
    return {"consumed": None, "surface": "host-reference-scan", "evidence": evidence}


# ---------------------------------------------------------------------------
# lifecycle
# ---------------------------------------------------------------------------


def lifecycle(adapter_id: str, root: Path | str, event: str) -> dict[str, Any]:
    """Handle IDE lifecycle events: restart|upgrade|rebind|host_installed|host_removed.

    Host or contract change invalidates stale binding state; ``rebind`` and
    ``host_installed`` re-run the safe idempotent activation path.
    """
    if event not in LIFECYCLE_EVENTS:
        raise ValueError(f"unknown lifecycle event {event!r}; expected one of {LIFECYCLE_EVENTS}")
    spec = _member(adapter_id)
    root = Path(root)
    detected = detect(adapter_id, root)
    base = {"adapter_id": adapter_id, "family": FAMILY, "event": event,
            "detected": detected["status"]}

    if event == "host_removed":
        _payload, status, target = _read_artifact(spec, root)
        return {**base, "bound": False, "withdrawn": True, "residue": status != "missing",
                "recovery": {"available": True, "action": "uninstall",
                             "path": str(target), "how": f"uninstall({adapter_id!r}, root)"},
                "reason": "host not detected; binding withdrawn from claim, artifact left "
                          "untouched pending explicit recovery"}

    if event == "host_installed":
        if detected["status"] != "installed":
            return {**base, "activated": False, "bound": False,
                    "reason": f"host_{detected['status']}: nothing to install"}
        activation = activate(adapter_id, root)
        bound_state = bind(adapter_id, root)
        return {**base, "activated": activation["action"] != "noop",
                "action": activation["action"], "bound": bound_state["bound"],
                "reason": activation["reason"], "binding": bound_state["binding"]}

    if event == "rebind":
        activation = activate(adapter_id, root)
        bound_state = bind(adapter_id, root)
        return {**base, "action": activation["action"], "bound": bound_state["bound"],
                "stale": bound_state["stale"], "drift": bound_state["drift"],
                "reason": bound_state["reason"], "binding": bound_state["binding"]}

    # restart / upgrade: continuity checks against current live state
    bound_state = bind(adapter_id, root)
    result = {**base, "bound": bound_state["bound"], "stale": bound_state["stale"],
              "drift": bound_state["drift"], "reason": bound_state["reason"]}
    if event == "restart":
        result["resumed"] = bound_state["bound"]
        result["action"] = "none" if bound_state["bound"] else (
            "rebind" if detected["status"] == "installed" else "withdraw")
        return result
    # upgrade: host/contract change invalidates stale certification
    invalidated = not bound_state["bound"]
    result["invalidated"] = invalidated
    result["requires_rebind"] = invalidated and detected["status"] == "installed"
    if invalidated:
        result["reason"] = bound_state["reason"]
    return result


# ---------------------------------------------------------------------------
# health (permanent regression probe)
# ---------------------------------------------------------------------------


def health(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Permanent per-member regression probe.

    Regression True whenever the member is not honestly live-or-correctly-
    dormant per the LC1.29 contract: unknown detection, stale/corrupt/
    missing activation on a detected host, residue after host removal, or an
    unbound world under a detected host.
    """
    spec = _member(adapter_id)
    root = Path(root)
    detected = detect(adapter_id, root)
    _payload, status, target = _read_artifact(spec, root)

    if detected["status"] == "unknown":
        detail_bits = "; ".join(err.get("error", "") for err in detected["evidence"]["errors"][:2])
        return {"regression": True,
                "detail": f"detection unknown ({detail_bits}); liveness cannot be proven — "
                          "unknown never becomes supported"}
    if detected["status"] == "absent":
        if status == "missing":
            return {"regression": False,
                    "detail": "host absent; member remains a supported, tested target and is "
                              "correctly not activated"}
        return {"regression": True,
                "detail": f"host absent but activation residue remains at {target}; run "
                          f"uninstall({adapter_id!r}, root) to recover a clean state"}

    # host installed
    world = _world_facts(root)
    if not world["bound"]:
        if status == "missing":
            return {"regression": True,
                    "detail": "host installed but world_unbound ("
                              + str(world.get("error") or "no manifest")
                              + "); member is dormant — attach a Cosmos world and activate"}
        return {"regression": True,
                "detail": f"world_unbound but activation residue remains at {target}; "
                          "recover or rebind after attaching a world"}
    if status == "missing":
        return {"regression": True,
                "detail": f"host installed but never activated (no binding artifact at "
                          f"{target}) — implemented but dormant, not delivered"}
    if status == "corrupt":
        return {"regression": True,
                "detail": f"binding artifact corrupt at {target}; re-run activate to repair"}
    binding = _binding(adapter_id, root)
    drift = _drift(_payload, binding)
    if drift:
        return {"regression": True,
                "detail": "stale binding (drift in " + ", ".join(drift)
                          + "); host/contract change invalidated the artifact — "
                          "lifecycle(..., 'rebind') required"}
    return {"regression": False,
            "detail": "live: host detected, activation artifact in sync with the current "
                      "world/repo/HEAD/plan/wave binding (contract " + CONTRACT + ")"}
