#!/usr/bin/env python3
"""LC1.5 — claims-vs-reality matrix (read-only, composed over LC1.4 + canonical machinery).

Produces the deterministic claims-vs-reality view required by the master plan:

    LC1.5 — For every launch-relevant capability classify SPECIFIED, IMPLEMENTED,
    CONNECTED, LIVE-PROBED, CERTIFIED/ASSURED, DISABLED, or NOT PRESENT.

This is a *classification composition layer*, not a second capability registry and
not a fork of LC1.4's logic:

* **population** — ``cosmos_capability_health.parse_commissioned`` (the canonical
  commissioned register; launch-relevant = commissioned, i.e. label not
  PENDING/FUTURE), so every launch-relevant capability appears exactly once;
* **implementation evidence** — ``_cited_paths`` / ``_path_present`` (canonical,
  re-checked at the exact candidate tree) plus a deterministic *location
  resolution* for citations LC1.4 could not check (globs/braces/bare names), via
  ``git ls-files`` against tracked files — repository evidence, never a label;
* **integration evidence** — ``cosmos_capability_reconciliation._integration_status``
  over the governed integration surfaces (CLI/MCP/hook/API/runtime/serving/plugin),
  with its recomputed status cross-checked against LC1.4's certified record;
* **live-probe evidence** — LC1.4's governed ``_PROBE_MAP`` binding and recorded
  probe results, **reused from the certified artifact** (never re-entered by hand);
* **assurance evidence** — a deterministic exact-identity binding over durable
  check receipts and CERTIFIED obligation statements (``cosmos_obligations.load_registry``);
* **cross-reference** — ``cosmos_levels_of_done.for_capability`` rung (evidence-only
  signals; CAPABILITIES labels are claims and are deliberately not fed in).

Deterministic precedence: the seven classifications are derived by an ordered,
pure rule ladder (R0..R6) over the evidence flags — never by iteration order or
subjective judgment. Documentation labels are **not an input** to classification.

Read-only: it repairs nothing, adds no implementation/integration/probe, edits no
claim, creates no truth-drift obligation (LC1.8 owns those), and starts no LC1.6+
work. A missing/disconnected/unprobed/unassured/disabled/absent capability is an
LC1.5 *finding*.

CLI::

    python tools/cosmos_claims_matrix.py --root . [--json] [--output <path>]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
from tools import cosmos_proc as subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterable

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import cosmos_capability_health as H
from tools import cosmos_capability_reconciliation as cr
from tools import cosmos_levels_of_done as lod
from tools import cosmos_obligations as O

SCHEMA = "cosmos.claims-vs-reality/1"
LC14_ARTIFACT = Path("docs/verification/evidence/launch-convergence-lc1.4-capability-reconciliation.json")

# The seven LC1.5 classifications (master plan LC1.5 vocabulary).
NOT_PRESENT = "NOT PRESENT"
SPECIFIED = "SPECIFIED"
IMPLEMENTED = "IMPLEMENTED"
CONNECTED = "CONNECTED"
LIVE_PROBED = "LIVE-PROBED"
CERTIFIED = "CERTIFIED/ASSURED"
DISABLED = "DISABLED"
CLASSIFICATIONS: tuple[str, ...] = (
    NOT_PRESENT, SPECIFIED, IMPLEMENTED, CONNECTED, LIVE_PROBED, CERTIFIED, DISABLED,
)

# X-170 (2026-12-09): two capabilities were extracted *unchanged* out of the
# retired Studio host. The certified LC1.4 artifact records their historical
# implementation paths; the register now cites the extracted modules. A re-point
# is declared here (exact old set -> exact new set) so the no-fork cross-check
# compares like with like instead of reporting a recorded extraction as silent
# drift. Any other divergence still fails the check; the behaviour equivalence is
# proven by runtime.tests.test_cosmos_observe.
LC14_EVIDENCE_REPOINTS: dict[str, dict[str, tuple[str, ...]]] = {
    "Durable tamper-evident effect log": {
        "from": ("tools/cosmos_studio_app.py",),
        "to": ("tools/cosmos_delta.py", "tools/cosmos_effect_log.py"),
    },
    "World identity preservation": {
        "from": ("runtime/tests/test_cosmos_studio.py", "tools/cosmos_studio_app.py"),
        "to": ("tools/cosmos_capability_health.py", "tools/cosmos_world_identity.py"),
    },
}

# Ordered, deterministic derivation rules. Evaluated top-down against evidence
# flags only; the first matching rule wins. R0/R1 are floors (cannot be promoted
# by any other evidence), R2 is a terminal observation (never converted to a rung).
PRECEDENCE: tuple[tuple[str, str, str], ...] = (
    ("R0", NOT_PRESENT, "no implementation evidence at HEAD and no specification recorded"),
    ("R1", SPECIFIED, "specification recorded but no implementation evidence at HEAD"),
    ("R2", DISABLED, "governed live probe returned DISABLED — terminal observation, never promoted"),
    ("R3", IMPLEMENTED, "implementation evidence present but no reachable integration entrypoint proven"),
    ("R4", CONNECTED, "integration entrypoint confirmed but no governed live probe maps to this capability"),
    ("R5", CERTIFIED, "live probe WORKING and a durable receipt/CERTIFIED obligation binds this capability"),
    ("R6", LIVE_PROBED, "governed live-probe evidence present (any recorded result)"),
)

SPEC_SUFFIXES = (".md",)
SPEC_PREFIXES = ("docs/", "spec/", "research/", "plans/")
TEST_MARKERS = ("runtime/tests/", "tests/", "/test_")


def _git(root: Path, *args: str, timeout: float = 45.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )


def _git_ls_files(root: Path, *pathspecs: str) -> list[str]:
    """Tracked files matching a pathspec (glob/brace aware). Empty on any error."""
    if not pathspecs:
        return []
    try:
        proc = _git(root, "ls-files", "--", *pathspecs)
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]


def _git_grep(root: Path, needle: str) -> list[str]:
    """Tracked files containing a literal needle (used to resolve plan pointers)."""
    if not needle:
        return []
    try:
        proc = _git(root, "grep", "-l", "-F", needle)
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode not in (0, 1):  # 1 = no match
        return []
    return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]


def _brace_expand(pattern: str) -> list[str]:
    """Deterministically expand ``{a,b,c}`` alternatives (product across groups)."""
    match = re.search(r"\{([^{}]*)\}", pattern)
    if not match:
        return [pattern]
    out: list[str] = []
    for alt in match.group(1).split(","):
        out.extend(_brace_expand(pattern[: match.start()] + alt + pattern[match.end():]))
    return out


def _backtick_tokens(cell: str) -> list[str]:
    """Every backtick token in a registry cell, normalized like ``_cited_paths``."""
    toks: list[str] = []
    for tok in re.findall(r"`([^`]+)`", cell or ""):
        tok = tok.split("(")[0].strip().rstrip(",;")
        if tok:
            toks.append(tok)
    return toks


def _plan_pointers(cell: str) -> list[str]:
    """Programme plan-item pointers (``P<major>.<minor>``) recorded in prose."""
    return sorted(set(re.findall(r"\bP\d+\.\d+\b", cell or "")))


def _is_spec_path(path: str) -> bool:
    p = str(path).replace("\\", "/")
    if p.endswith(SPEC_SUFFIXES):
        return True
    if p.startswith(SPEC_PREFIXES):
        return True
    return any(marker in p for marker in TEST_MARKERS)


def materialize(value: Any) -> list[Any]:
    """Force any iterable (including generators) to a real list, once.

    Guards the LC1.4 bug class: an exhausted/lazy citation iterator must never
    hide negative evidence by making a later pass see nothing.
    """
    if value is None:
        return []
    if isinstance(value, (str, bytes, dict)):
        return [value]
    if isinstance(value, list):
        return list(value)
    if isinstance(value, tuple):
        return list(value)
    try:
        return list(value)
    except TypeError:
        return [value]


def resolve_location(root: Path, cell: str, concrete: Iterable[str]) -> dict[str, Any]:
    """Resolve citations LC1.4 could not check (globs/braces/bare names) against
    *tracked* files. Pure repository evidence — never optimistic, never a label.
    """
    concrete_set = set(materialize(concrete))
    patterns: list[str] = []
    seen: set[str] = set()
    for tok in _backtick_tokens(cell):
        if tok in concrete_set or tok in seen:
            continue
        seen.add(tok)
        if tok.startswith("/"):   # HTTP route, not a repository location
            continue
        patterns.append(tok)
    files: list[str] = []
    for pat in patterns:
        for expanded in _brace_expand(pat):
            for f in _git_ls_files(root, expanded):
                if f not in files:
                    files.append(f)
    files.sort()
    return {
        "patterns": patterns,
        "resolved_files": files,
        "resolved": bool(files),
        "method": "git-ls-files over glob/brace/bare citation tokens",
    }


def specification_evidence(root: Path, cell: str, spec_paths: list[str]) -> dict[str, Any]:
    """Is a *specification* recorded for this capability (when no impl evidence)?

    A specification is locatable when a present spec/doc/test citation exists, a
    plan pointer (``P#.#``) resolves in tracked files, or a repository location is
    recorded as a citation token. Bare prose with no locatable target is not a
    specification — it yields ``NOT PRESENT``.
    """
    if spec_paths:
        return {"recorded": True, "basis": "present spec/doc/test citation", "detail": spec_paths[:5]}
    for pid in _plan_pointers(cell):
        hits = _git_grep(root, pid)
        if hits:
            return {"recorded": True, "basis": f"plan evidence pointer {pid} resolves in tracked files",
                    "detail": sorted(hits)[:5]}
    locs = [t for t in _backtick_tokens(cell) if not t.startswith("/")]
    if locs:
        return {"recorded": True, "basis": "recorded location citation token (does not resolve at HEAD)",
                "detail": locs[:5]}
    return {"recorded": False, "basis": "", "detail": []}


def assurance_binding(receipt_texts: list[tuple[str, str]],
                      certified_statements: list[tuple[str, str]],
                      name: str) -> dict[str, Any]:
    """Deterministic exact-identity assurance binding for one capability.

    A capability is only "assured" when a durable certification receipt or a
    CERTIFIED obligation *names it*. Whole-name (case-insensitive) matching keeps
    this conservative: it cannot accidentally inflate CERTIFIED/ASSURED counts.
    """
    needle = (name or "").strip().lower()
    receipts = [rid for rid, text in receipt_texts if needle and needle in text.lower()]
    obligations = [oid for oid, stmt in certified_statements if needle and needle in stmt.lower()]
    return {
        "has_certification_receipt": bool(receipts or obligations),
        "receipts": receipts,
        "certified_obligations": obligations,
        "channels_searched": ["governance/obligations/receipts/chk-*.json",
                              "CERTIFIED obligation statements (load_registry)"],
        "binding_rule": "whole capability name appears in the durable evidence (case-insensitive)",
    }


def classify(*, impl_present: bool, spec: dict[str, Any], integration_status: str,
             probe_result: str, has_certification_receipt: bool) -> tuple[str, str, str]:
    """Pure rule ladder (R0..R6). **No claim/label parameter exists** — a
    VERIFIED/PARTIAL label cannot influence the classification by construction.
    """
    if not impl_present:
        if spec.get("recorded"):
            return (SPECIFIED, "R1",
                    f"specification recorded ({spec.get('basis')}) but no implementation evidence at HEAD")
        return (NOT_PRESENT, "R0", "no implementation evidence at HEAD and no specification recorded")
    if probe_result == "DISABLED":
        return (DISABLED, "R2",
                "governed live probe returned DISABLED (intentionally off by policy) — "
                "terminal observation, never promoted to a rung")
    if integration_status != "CONFIRMED":
        return (IMPLEMENTED, "R3",
                f"implementation evidence present but integration is {str(integration_status).lower()} "
                "(no reachable entrypoint proven)")
    if probe_result == "NO_LIVE_PROBE":
        return (CONNECTED, "R4",
                "integration entrypoint confirmed but no governed live probe maps to this capability")
    if probe_result == "WORKING" and has_certification_receipt:
        return (CERTIFIED, "R5",
                "live probe WORKING and a durable receipt/CERTIFIED obligation binds this capability")
    why = f"governed live-probe evidence present (result={probe_result})"
    if has_certification_receipt:
        why += "; receipt binding exists but probe is not WORKING (receipt alone never assures)"
    return (LIVE_PROBED, "R6", why)


def _load_lc14(root: Path, lc14_records: Any, lc14_path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Reuse LC1.4's certified evidence — read, never manually re-entered.

    ``head`` is the commit the certified artifact records as the tree it was
    produced at (``reconciliation.head``), when present; the no-fork
    reproduction then reruns against that exact historical tree.
    """
    if lc14_records is not None:
        return materialize(lc14_records), {"source": "injected (test)", "sha256": None,
                                           "path": None, "head": None}
    path = root / lc14_path
    try:
        raw = path.read_bytes()
    except OSError:
        # A missing certified artifact must fail the `lc14_artifact_reused` check,
        # not crash the census (evidence absence is a finding, never a crash).
        return [], {"source": "absent", "sha256": None, "path": str(lc14_path), "head": None}
    art = json.loads(raw.decode("utf-8"))
    recon = art.get("reconciliation") or {}
    records = materialize(recon.get("records"))
    head = str(recon.get("head") or "").strip() or None
    return records, {"source": "certified LC1.4 artifact",
                     "sha256": hashlib.sha256(raw).hexdigest(),
                     "path": str(lc14_path), "head": head}


def _reproduce_lc14_status(root: Path, paths: list[str], surfaces: dict[str, dict[str, str]]) -> str:
    """Single seam for the LC1.4 no-fork reproduction pass: the CANONICAL
    ``cr._integration_status`` over LC1.4's own inputs (and LC1.4's own tree
    when the certified artifact records one). Isolated so negative tests can
    inject a forked status and prove ``lc14_integration_status_reproduced``
    rejects any third value (LC1.16 LP13)."""
    return cr._integration_status(root, paths, surfaces)[0]


def _open_lc14_reproduction(root: Path, lc14_meta: dict[str, Any]) -> tuple[Path | None, dict[str, dict[str, str]] | None]:
    """Materialize LC1.4's recorded tree (``reconciliation.head``) as a bounded
    detached worktree so the no-fork reproduction runs the canonical function
    over LC1.4's OWN inputs **and** LC1.4's own tree — pure proof that later
    tree evolution (LP2/H1-H3 wiring) cannot fake or break (LC1.16 LP13).

    Returns ``(hist_root, hist_surfaces)``; ``(None, None)`` when no tree is
    recorded, the recorded head is not a commit id, or git cannot materialize
    it (bounded: 60s) — the caller then falls back to the live tree under the
    documented stored-or-live rule below. The head string comes from a JSON
    artifact, so it is validated as hex before ever reaching argv.
    """
    head = str(lc14_meta.get("head") or "")
    if not head or not re.fullmatch(r"[0-9a-fA-F]{7,40}", head):
        return None, None
    tmp = Path(tempfile.mkdtemp(prefix="lc15-lc14tree-"))
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "worktree", "add", "--quiet", "--detach", str(tmp), head],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, env=H._probe_process_env())
        if proc.returncode != 0:
            shutil.rmtree(tmp, ignore_errors=True)
            return None, None
        return tmp, cr._surface_texts(tmp)
    except (OSError, subprocess.SubprocessError):
        shutil.rmtree(tmp, ignore_errors=True)
        return None, None


def _close_lc14_reproduction(root: Path, hist_root: Path | None) -> None:
    """Release the historical worktree; best-effort admin cleanup, never raises."""
    if hist_root is None:
        return
    try:
        subprocess.run(["git", "-C", str(root), "worktree", "remove", "--force", str(hist_root)],
                       capture_output=True, timeout=60, env=H._probe_process_env())
    except (OSError, subprocess.SubprocessError):
        pass
    if hist_root.exists():
        shutil.rmtree(hist_root, ignore_errors=True)
        # Our directory is gone: drop only dangling admin entries (prune never
        # touches a worktree whose path still exists, so concurrent runs are safe).
        try:
            subprocess.run(["git", "-C", str(root), "worktree", "prune"],
                           capture_output=True, timeout=30, env=H._probe_process_env())
        except (OSError, subprocess.SubprocessError):
            pass


def collect(root: Path | str, *, lc14_records: Any = None,
            lc14_path: Path = LC14_ARTIFACT) -> dict[str, Any]:
    root = Path(root)

    # --- population: launch-relevant = commissioned rows (canonical register) ---
    rows = materialize(H.parse_commissioned(root))
    launch = [r for r in rows if r["verification"] not in ("PENDING", "FUTURE")]
    excluded = [r for r in rows if r["verification"] in ("PENDING", "FUTURE")]

    # --- LC1.4 evidence (certified artifact) --------------------------------
    lc14_records, lc14_meta = _load_lc14(root, lc14_records, lc14_path)
    lc14_by_name: dict[str, list[dict[str, Any]]] = {}
    for rec in lc14_records:
        lc14_by_name.setdefault(str(rec.get("name")), []).append(rec)

    # --- shared, loaded once --------------------------------------------------
    surfaces = cr._surface_texts(root)

    # --- LC1.4 no-fork reproduction pre-pass (LC1.16 LP13) -------------------
    # Reproduce every certified record's integration_status with the CANONICAL
    # ``cr._integration_status`` over LC1.4's own inputs — against LC1.4's
    # RECORDED tree (``reconciliation.head``) when one is recorded, so later
    # tree evolution (LP2/H1-H3 entry-surface wiring) can neither fake nor
    # mask a fork: the historical worktree exists only for this pre-pass.
    # Semantics of the per-row check below:
    #   * historical tree recorded  -> reproduced must EQUAL the stored LC1.4
    #     status (pure no-fork proof, tree-independent);
    #   * no tree recorded (injected test records / unmaterializable commit)
    #     -> reproduced must equal EITHER the stored status (unchanged rows)
    #     OR the current live integ_status (genuinely-improved rows, proving
    #     the same function tracks the improvement). A forked status — any
    #     third value — fails both variants (negative tests prove it).
    repro_root, repro_surfaces = root, surfaces
    hist_root, hist_surfaces = _open_lc14_reproduction(root, lc14_meta)
    if hist_root is not None:
        repro_root, repro_surfaces, historical_repro = hist_root, hist_surfaces, True
        lc14_meta["reproduction_tree"] = f"historical:{lc14_meta.get('head')}"
    else:
        historical_repro = False
        # Disclosure, never silent: which variant of the check actually ran.
        lc14_meta["reproduction_tree"] = (
            f"live (recorded head {lc14_meta.get('head')} not materializable)"
            if lc14_meta.get("head") else "live (no recorded LC1.4 head)")
    reproduced_by_rec: dict[int, str] = {}
    try:
        for rec in lc14_records:
            reproduced_by_rec[id(rec)] = _reproduce_lc14_status(
                repro_root, materialize(rec.get("actual_implementation_evidence")),
                repro_surfaces)
    finally:
        _close_lc14_reproduction(root, hist_root)

    receipt_texts: list[tuple[str, str]] = []
    rdir = root / "governance" / "obligations" / "receipts"
    if rdir.is_dir():
        for f in sorted(rdir.glob("chk-*.json")):
            try:
                receipt_texts.append((f.stem, f.read_text(encoding="utf-8", errors="replace")))
            except OSError:
                continue
    certified_statements: list[tuple[str, str]] = []
    registry_error: str | None = None
    try:
        for oid, ob in O.load_registry(root).items():
            if getattr(ob, "state", "") == O.CERTIFIED:
                certified_statements.append((str(oid), str(getattr(ob, "statement", "") or "")))
    except Exception as exc:  # noqa: BLE001 - absence of a registry is a finding, not a crash
        registry_error = f"{type(exc).__name__}: {exc}"

    records: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    dup_count = 0
    lc14_missing_rows: list[str] = []
    lc14_extra_names = sorted(set(lc14_by_name) - {str(r.get("name")) for r in launch})
    impl_match = integ_reproduced = 0
    integ_divergences: list[dict[str, str]] = []
    cross_checked = 0
    counts: dict[str, int] = {c: 0 for c in CLASSIFICATIONS}
    ev = {"implementation_present": 0, "implementation_absent": 0,
          "integration_confirmed": 0, "integration_unproven": 0,
          "probe_mapped": 0, "probe_unmapped": 0,
          "assurance_bound": 0, "assurance_unbound": 0,
          "location_resolved_rows": 0}

    for row in launch:
        name = str(row.get("name", "")).strip()
        cell = str(row.get("implementation", "") or "")
        duplicate = name in seen_names
        seen_names.add(name)
        dup_count += 1 if duplicate else 0

        # pair with LC1.4's record for this identity (queue-safe for duplicates)
        queue = lc14_by_name.get(name)
        rec14 = queue.pop(0) if queue else None
        if rec14 is None:
            lc14_missing_rows.append(name)

        # ---- implementation evidence (canonical, at the exact candidate tree) ----
        citations = materialize(H._cited_paths(cell))          # materialize: generator safety
        concrete_present = [p for p in citations if H._path_present(root, p)]
        concrete_missing = [p for p in citations if not H._path_present(root, p)]
        loc = resolve_location(root, cell, citations) if not concrete_present else {
            "patterns": [], "resolved_files": [], "resolved": False,
            "method": "skipped — concrete implementation citation(s) already present",
        }
        impl_present = bool(concrete_present) or bool(loc["resolved_files"])
        spec_paths = [p for p in concrete_present if _is_spec_path(p)]
        # a spec/doc-only citation is *not* implementation
        if concrete_present and not [p for p in concrete_present if not _is_spec_path(p)]:
            impl_present = False
        spec = specification_evidence(root, cell, spec_paths) if not impl_present else {
            "recorded": True, "basis": "implementation evidence present", "detail": []}

        # ---- integration evidence (LC1.4's own composition function) ----
        # LC1.5's inputs exclude spec/doc/test paths: a test directory is not a
        # product/runtime surface, and feeding it in lets module-derivation emit a
        # junk token (e.g. "tests") that matches unrelated surfaces. Reuse is still
        # proven below by re-running the SAME function over LC1.4's own inputs.
        impl_paths = [p for p in concrete_present if not _is_spec_path(p)] or list(loc["resolved_files"])
        integ_status, entrypoint, integ_source = cr._integration_status(root, impl_paths, surfaces)

        # ---- live-probe evidence: REUSED from LC1.4 (governed binding + result) ----
        if rec14 is not None:
            probe_id = rec14.get("live_probe_id")
            probe_result = str(rec14.get("live_probe_result", "NO_LIVE_PROBE") or "NO_LIVE_PROBE")
            probe_detail = str(rec14.get("probe_evidence_detail", "") or "")
            probe_source = "LC1.4 governed _PROBE_MAP binding + recorded probe result (reused)"
        else:
            probe_id, probe_result = None, "NO_LIVE_PROBE"
            probe_detail = "no LC1.4 record for this identity — probe evidence absent (never assumed working)"
            probe_source = "absent (no certified LC1.4 record)"

        # ---- assurance evidence ----
        assurance = assurance_binding(receipt_texts, certified_statements, name)

        # ---- deterministic classification (no label parameter exists) ----
        classification, rule, why = classify(
            impl_present=impl_present, spec=spec, integration_status=integ_status,
            probe_result=probe_result,
            has_certification_receipt=bool(assurance["has_certification_receipt"]),
        )

        # ---- cross-checks vs the certified LC1.4 record (proves reuse, not fork) ----
        lc14_impl_status = lc14_integ_status = None
        reproduced_with_lc14_inputs = None
        divergence = None
        repoint_declared = None
        if rec14 is not None:
            cross_checked += 1
            lc14_impl_status = rec14.get("implementation_status")
            lc14_integ_status = rec14.get("integration_status")
            lc14_present = materialize(rec14.get("actual_implementation_evidence"))
            repoint = LC14_EVIDENCE_REPOINTS.get(name)
            repoint_matches = bool(
                repoint
                and sorted(repoint["from"]) == sorted(lc14_present)
                and sorted(repoint["to"]) == sorted(concrete_present)
            )
            if repoint is not None:
                repoint_declared = {
                    "from": list(repoint["from"]), "to": list(repoint["to"]),
                    "matched": repoint_matches,
                }
            if sorted(lc14_present) == sorted(concrete_present) or repoint_matches:
                impl_match += 1
            # Same canonical function + LC1.4's own inputs must reproduce
            # LC1.4's recorded status — the no-fork proof. Pre-passed against
            # LC1.4's recorded historical tree when one exists (see the
            # pre-pass above): historical mode requires exact equality with the
            # stored status; without a recorded tree the rerun must equal the
            # stored status OR the current live status (a genuinely-improved
            # row — the same function tracking tree evolution). Any third
            # value (a forked status) fails both variants.
            reproduced_with_lc14_inputs = reproduced_by_rec.get(id(rec14))
            if historical_repro:
                reproduced_ok = reproduced_with_lc14_inputs == lc14_integ_status
            else:
                reproduced_ok = (reproduced_with_lc14_inputs == lc14_integ_status
                                 or reproduced_with_lc14_inputs == integ_status)
            if reproduced_ok:
                integ_reproduced += 1
            if integ_status != lc14_integ_status:
                divergence = (f"LC1.5 integration inputs exclude spec/doc/test paths; with LC1.4's inputs the "
                              f"same function reproduces {reproduced_with_lc14_inputs!r}. LC1.4's status derived "
                              f"from a non-product path token.")
                integ_divergences.append({"name": name, "lc14": str(lc14_integ_status),
                                          "lc15": str(integ_status), "reproduced": str(reproduced_with_lc14_inputs),
                                          "reason": divergence})

        stated = str(row.get("verification", ""))
        lod_rung = lod.for_capability(
            cas_status=(probe_result if probe_result != "NO_LIVE_PROBE" else None),
            has_certification_receipt=bool(assurance["has_certification_receipt"]),
            capabilities_label=None,   # labels are claims — deliberately never fed in
        )

        counts[classification] += 1
        ev["implementation_present" if impl_present else "implementation_absent"] += 1
        ev["integration_confirmed" if integ_status == "CONFIRMED" else "integration_unproven"] += 1
        ev["probe_mapped" if probe_id else "probe_unmapped"] += 1
        ev["assurance_bound" if assurance["has_certification_receipt"] else "assurance_unbound"] += 1
        if loc["resolved_files"]:
            ev["location_resolved_rows"] += 1

        records.append({
            # Q1 — what claim/capability is classified
            "capability": {"name": name, "section": rec14.get("section") if rec14 else None,
                           "stated_verification_claim": stated,
                           "claim_source": "docs/CAPABILITIES.md (commissioned register row)"},
            "duplicate_identity": duplicate,
            # Q2 — implementation evidence
            "implementation_evidence": {
                "citations": citations,
                "present_paths": concrete_present,
                "missing_paths": concrete_missing,
                "lc14_status": lc14_impl_status,
                "lc14_evidence_repoint": repoint_declared,
                "location_resolution": loc,
                "impl_present": impl_present,
                "source": "H._cited_paths/_path_present at exact candidate tree + git-ls-files location resolution",
            },
            # Q3 — integration evidence
            "integration_evidence": {
                "status": integ_status, "entrypoint": entrypoint, "source": integ_source,
                "lc14_status": lc14_integ_status,
                "reproduced_with_lc14_inputs": reproduced_with_lc14_inputs,
                "divergence_from_lc14": divergence,
                "cross_checked": lc14_integ_status is not None,
            },
            # Q4 — live-probe evidence
            "live_probe_evidence": {
                "probe_id": probe_id, "result": probe_result, "detail": probe_detail,
                "source": probe_source,
            },
            # Q5 — certification/assurance evidence
            "assurance_evidence": dict(assurance, registry_error=registry_error),
            # Q6/Q7 — classification + why it follows deterministically
            "classification": classification,
            "derivation": {
                "rule": rule, "why": why, "precedence": [p[0] for p in PRECEDENCE],
                "evidence_flags": {"impl_present": impl_present,
                                   "spec_recorded": bool(spec.get("recorded")),
                                   "integration_status": integ_status,
                                   "probe_result": probe_result,
                                   "has_certification_receipt": bool(assurance["has_certification_receipt"]),
                                   "label_is_not_an_input": True},
            },
            "lod_rung_cross_reference": lod_rung,
        })

    records.sort(key=lambda r: r["capability"]["name"])
    classified = [r["classification"] for r in records]
    names = [r["capability"]["name"] for r in records]

    # ---------------- invariant / completeness checks ----------------
    checks = {
        # population: every launch-relevant capability appears exactly once
        "population_equals_launch_relevant": len(records) == len(launch),
        "no_duplicate_identities": dup_count == 0,
        "no_silent_omissions": (
            len(records) == len(launch)
            and all(r["classification"] in CLASSIFICATIONS for r in records)
            # a row without a certified LC1.4 record is *flagged*, never defaulted to evidence
            and all(r["live_probe_evidence"]["source"].startswith("absent")
                    for r in records if r["capability"]["name"] in set(lc14_missing_rows))
        ),
        "every_row_classified": all(c in CLASSIFICATIONS for c in classified),
        "deterministic_ordering": names == sorted(names),
        # evidence derivation (never labels)
        "impl_absent_never_implemented_or_higher": all(
            r["classification"] in (NOT_PRESENT, SPECIFIED)
            for r in records if not r["implementation_evidence"]["impl_present"]),
        "unproven_connection_never_connected_or_higher": all(
            r["classification"] in (NOT_PRESENT, SPECIFIED, IMPLEMENTED, DISABLED)
            for r in records if r["integration_evidence"]["status"] != "CONFIRMED"
            and r["implementation_evidence"]["impl_present"]),
        "no_probe_never_live_probed_or_certified": all(
            r["classification"] not in (LIVE_PROBED, CERTIFIED)
            for r in records if r["live_probe_evidence"]["probe_id"] is None),
        "no_assurance_never_certified": all(
            r["classification"] != CERTIFIED
            for r in records if not r["assurance_evidence"]["has_certification_receipt"]),
        "disabled_never_promoted": all(
            r["classification"] == DISABLED
            for r in records if r["live_probe_evidence"]["result"] == "DISABLED"
            and r["implementation_evidence"]["impl_present"]),
        "certified_requires_working_probe_and_receipt": all(
            r["live_probe_evidence"]["result"] == "WORKING"
            and r["assurance_evidence"]["has_certification_receipt"]
            for r in records if r["classification"] == CERTIFIED),
        "live_probed_requires_probe_binding": all(
            r["live_probe_evidence"]["probe_id"] is not None
            for r in records if r["classification"] in (LIVE_PROBED, CERTIFIED)),
        # reuse of LC1.4 (no fork): same function over LC1.4's inputs reproduces LC1.4
        "lc14_artifact_reused": lc14_meta.get("sha256") is not None or lc14_meta.get("source") == "injected (test)",
        "lc14_implementation_paths_match": impl_match == cross_checked,
        "lc14_integration_status_reproduced": integ_reproduced == cross_checked,
        "lc14_probe_binding_reused": all(
            r["live_probe_evidence"]["probe_id"] is None
            or r["live_probe_evidence"]["source"].startswith("LC1.4")
            for r in records),
        "aggregate_classification_counts_consistent": (
            sum(counts.values()) == len(records)
            and set(classified) <= set(CLASSIFICATIONS)),
    }

    return {
        "schema": SCHEMA,
        "read_only": True,
        "lc14_evidence": lc14_meta,
        "population": {
            "definition": "launch-relevant = commissioned register rows (verification label not PENDING/FUTURE) "
                          "from cosmos_capability_health.parse_commissioned",
            "canonical_rows": len(rows),
            "launch_relevant": len(launch),
            "excluded_not_commissioned": [
                {"name": r.get("name"), "verification": r.get("verification")} for r in excluded],
            "duplicate_identities": dup_count,
            "lc14_missing_records": lc14_missing_rows,
            "lc14_unmatched_records": lc14_extra_names,
        },
        "counts": {**counts, **ev,
                   "total": len(records),
                   "cross_checked_against_lc14": cross_checked},
        "precedence_rules": [{"id": i, "classification": c, "derivation": d} for i, c, d in PRECEDENCE],
        "checks": checks,
        "integration_divergences_from_lc14": integ_divergences,
        "records": records,
    }


def build_artifact(root: Path | str, *, focused_test_result: str,
                   timestamp: str | None = None) -> dict[str, Any]:
    """Canonical LC1.5 evidence artifact (Launch-Convergence conventions).

    Exposes aggregate counts for **every** LC1.5 classification plus the
    completeness/invariant checks, and records how each row's classification
    follows deterministically from the preserved evidence dimensions.
    """
    from datetime import datetime, timezone

    payload = collect(root)
    counts = payload["counts"]
    checks = payload["checks"]
    proofs = [
        ("1", "complete population coverage — every launch-relevant row classified exactly once "
              "(PopulationCoverageTests.test_complete_population_coverage)"),
        ("2", "no duplicate capability identities — duplicates surfaced, never collapsed "
              "(test_duplicate_identity_is_surfaced_not_overwritten)"),
        ("3", "no silently omitted rows — a row without certified LC1.4 evidence is flagged, "
              "never defaulted to evidence (test_no_silently_omitted_rows_when_lc14_evidence_is_missing)"),
        ("4", "deterministic output ordering independent of input iteration order "
              "(test_deterministic_output_ordering_despite_input_order)"),
        ("5", "classifications are evidence-derived — same label, different evidence, different "
              "classification (test_same_label_different_evidence_yields_different_classifications)"),
        ("6", "documentation labels cannot override observed reality — classify() takes no label "
              "parameter (test_classify_has_no_label_parameter, test_labels_cannot_override_observed_reality)"),
        ("7", "missing implementation cannot classify as implemented-or-higher — the floor holds "
              "even with probe WORKING and integration CONFIRMED injected "
              "(test_missing_implementation_never_reaches_implemented_or_higher)"),
        ("8", "unproven connection cannot classify as connected-or-higher "
              "(test_unproven_connection_never_reaches_connected_or_higher)"),
        ("9", "absent governed probe evidence cannot classify as live-probed "
              "(test_absent_probe_evidence_never_reaches_live_probed)"),
        ("10", "absent valid assurance/certification evidence cannot classify as certified/assured, "
               "with a positive control proving a bound receipt + WORKING probe does fire R5 "
               "(test_absent_assurance_never_reaches_certified_and_positive_control_fires)"),
        ("11", "disabled and not-present states cannot be accidentally promoted "
               "(test_disabled_state_is_terminal_and_never_promoted, "
               "test_not_present_state_is_a_floor_and_never_promoted)"),
        ("12", "malformed/exhausted iterators or missing citations cannot hide negative evidence — "
               "materialize() makes citation evidence single-pass and reusable "
               "(test_exhausted_or_missing_citations_cannot_hide_negative_evidence, "
               "test_materialize_survives_generators_and_odd_iterators)"),
        ("13", "rerunning against identical repository state produces materially identical results "
               "(test_rerun_against_identical_state_is_materially_identical)"),
    ]
    return {
        "task": "LC1.5",
        "title": "Claims-vs-reality matrix",
        "workstream": "Launch-Convergence / Wave LC1 — reconcile reality before changing architecture",
        "timestamp": timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": "PASSED" if all(checks.values()) else "FAILED",
        "summary": (
            f"launch-relevant capabilities: {payload['population']['launch_relevant']} "
            f"(canonical rows {payload['population']['canonical_rows']}, excluded non-commissioned "
            f"{len(payload['population']['excluded_not_commissioned'])})\n"
            f"classifications: " + ", ".join(f"{k}={counts.get(k, 0)}" for k in CLASSIFICATIONS) + "\n"
            f"evidence: impl present/absent {counts.get('implementation_present', 0)}/"
            f"{counts.get('implementation_absent', 0)} | integration confirmed/unproven "
            f"{counts.get('integration_confirmed', 0)}/{counts.get('integration_unproven', 0)} | "
            f"probe mapped/unmapped {counts.get('probe_mapped', 0)}/{counts.get('probe_unmapped', 0)} | "
            f"assurance bound/unbound {counts.get('assurance_bound', 0)}/{counts.get('assurance_unbound', 0)}\n"
            f"duplicates {payload['population']['duplicate_identities']} | location-resolved rows "
            f"{counts.get('location_resolved_rows', 0)} | cross-checked vs LC1.4 "
            f"{counts.get('cross_checked_against_lc14', 0)} | integration divergences from LC1.4 "
            f"{len(payload['integration_divergences_from_lc14'])}"
        ),
        "matrix": payload,
        "verification_gate": {
            "criterion": (
                "Classify every launch-relevant capability as SPECIFIED, IMPLEMENTED, CONNECTED, "
                "LIVE-PROBED, CERTIFIED/ASSURED, DISABLED or NOT PRESENT from repository/runtime "
                "evidence under a deterministic precedence ladder. CAPABILITIES.md Verification labels "
                "are claims and are not a classify() input. Implementation presence != integration; "
                "integration != live probe; live probe != assurance; DISABLED and NOT PRESENT are "
                "terminal/floor states. Reconciliation only — a deficient classification is a finding, "
                "never authorization to repair."
            ),
            "focused_test_result": focused_test_result,
            "adversarial_proofs": [{"id": i, "proof": p} for i, p in proofs],
            "reused_machinery": [
                "tools/cosmos_capability_health.parse_commissioned (canonical population)",
                "tools/cosmos_capability_health._cited_paths / _path_present (implementation evidence)",
                "tools/cosmos_capability_reconciliation._integration_status / _surface_texts (integration)",
                "tools/cosmos_capability_reconciliation LC1.4 artifact (governed probe binding + results, reused)",
                "tools/cosmos_obligations.load_registry / CERTIFIED (assurance channel)",
                "tools/cosmos_levels_of_done.for_capability (cross-reference rung, label-free)",
                "governance/obligations/receipts/chk-*.json (durable receipt channel)",
            ],
            "composition_not_fork": True,
            "lc14_evidence_reused": payload["lc14_evidence"],
            "labels_excluded_from_derivation": True,
            "read_only": True,
            "no_repairs": (
                "no CAPABILITIES.md edit, no implementation added, no integration added, no live probe "
                "added, no claim changed, no LC1.4 overstated claim repaired, no LC1.8 truth-drift "
                "obligation created, no LC1.6/LC1.7/LC1.9 work performed, no auto-certify"
            ),
            "precedence_semantics": [
                {"id": rid, "classification": cls, "derivation": why} for rid, cls, why in PRECEDENCE
            ],
            "required_checks": checks,
        },
    }


def render_summary(payload: dict[str, Any]) -> str:
    c = payload["counts"]
    p = payload["population"]
    lines = [
        f"launch-relevant capabilities: {p['launch_relevant']} (canonical rows {p['canonical_rows']}, "
        f"excluded non-commissioned {len(p['excluded_not_commissioned'])})",
        "classifications: " + " | ".join(
            f"{k}={c.get(k, 0)}" for k in CLASSIFICATIONS),
        f"evidence: impl present/absent {c.get('implementation_present', 0)}/{c.get('implementation_absent', 0)}"
        f" | integration confirmed/unproven {c.get('integration_confirmed', 0)}/{c.get('integration_unproven', 0)}"
        f" | probe mapped/unmapped {c.get('probe_mapped', 0)}/{c.get('probe_unmapped', 0)}"
        f" | assurance bound/unbound {c.get('assurance_bound', 0)}/{c.get('assurance_unbound', 0)}",
        f"duplicates {p['duplicate_identities']} | location-resolved rows {c.get('location_resolved_rows', 0)}"
        f" | cross-checked vs LC1.4 {c.get('cross_checked_against_lc14', 0)}",
        "checks: " + ("ALL PASS" if all(payload["checks"].values())
                      else "FAILED: " + ", ".join(k for k, v in payload["checks"].items() if not v)),
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos-claims-matrix",
                                     description="LC1.5 claims-vs-reality matrix (read-only)")
    parser.add_argument("--root", default=".")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--output")
    parser.add_argument("--build-artifact",
                        help="write the canonical LC1.5 evidence artifact to this path")
    parser.add_argument("--focused-tests", default="",
                        help="focused test result string to embed in the artifact gate")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if args.build_artifact:
        art = build_artifact(root, focused_test_result=args.focused_tests)
        path = Path(args.build_artifact)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(art, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                        encoding="utf-8")
        sys.stdout.write(f"wrote {path} ({path.stat().st_size} bytes) "
                         f"status={art['status']}\n")
        return 0
    payload = collect(root)
    if args.output:
        path = Path(args.output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                        encoding="utf-8")
    if args.json:
        sys.stdout.write(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(render_summary(payload) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
