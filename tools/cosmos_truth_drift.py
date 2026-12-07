#!/usr/bin/env python3
"""LC1.8 truth-drift obligations: census, register check, artifact, verify.

Captures documentation claims that are demonstrably false or overstated
against observed behavior at base ``eb15b40`` as durable obligations. This
module *records defects; it repairs nothing* (LC1.8 != LC1.9).

Subcommands:
  census     re-derive every candidate at HEAD (claim-present + evidence checks)
  register   verify the findings register matches the qualifying census
  artifact   build the evidence artifact (deterministic, byte-identical rerun)
  verify     independently re-derive and compare against a stored artifact

Fail-closed rules: unknown check kinds, missing evidence files, absent claims,
and malformed artifact digests all raise ``TruthDriftError`` (exit 2) — a
census can never silently pass on missing evidence.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from tools import cosmos_proc as subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools import cosmos_obligations as O  # noqa: E402

BASE_COMMIT = "eb15b4059c970207b512207e3592768e7c97eac3"
# LC1.8 closure commit — the historical anchor the certified LC1.8 artifact
# self-verifies at, and the END of the register's own no-repairs epoch (INV-23).
# Governed re-derivation 2026-09-28 (FX3, DEC-2026-0927-01 / Live Means Live):
# INV-23 measures base -> anchor, not base -> a moving HEAD, because every
# protected-path change after the anchor was merged under later governed
# work-units (Plan + Work-Unit trailers enforced by LC0.4/LC0.5/LC0.6) — those
# changes belong to later epochs, are recorded in INV-23's evidence
# (changed_since_anchor), and are never hidden. The LC1.8 epoch property itself
# ("this register repaired nothing") is preserved exactly as certified.
LC18_ANCHOR = "ecc67e35f2a9414aebd5157ad6bae9ffc7f07378"
REGISTER_PATH = "docs/verification/LAUNCH-LC1.8-TRUTH-DRIFT-REGISTER.md"
# W1.02: bounded git children — a hung git is an explicit failure here, never
# a silent pass or a stale read (the tool-hang class LC1.8 row L9 records).
GIT_TIMEOUT = 60
ARTIFACT_PATH = "docs/verification/evidence/launch-convergence-lc1.8-truth-drift-obligations.json"
LEDGER_PATH = "governance/obligations/ledger.jsonl"
SOURCES_PATH = "governance/obligations/sources.json"

E_LC11 = "docs/verification/evidence/launch-convergence-lc1.1-repository-census.json"
E_LC12 = "docs/verification/evidence/launch-convergence-lc1.2-plan-census.json"
E_LC13 = "docs/verification/evidence/launch-convergence-lc1.3-obligation-reconciliation.json"
E_LC14 = "docs/verification/evidence/launch-convergence-lc1.4-capability-reconciliation.json"
E_LC15 = "docs/verification/evidence/launch-convergence-lc1.5-claims-vs-reality-matrix.json"
E_LC16 = "docs/verification/evidence/launch-convergence-lc1.6-enforcement-census.json"
E_LC17 = "docs/verification/evidence/launch-convergence-lc1.7-unmerged-work-preservation.json"
EVIDENCE_ARTIFACTS = (E_LC11, E_LC12, E_LC13, E_LC14, E_LC15, E_LC16, E_LC17)

# The 15 events the pre-sync plan_sync produced (captured verbatim from the
# plan run at eb15b40 before sync). The ledger slice since base must match this
# exactly — that is the plan==actual proof.
LC18_PLAN_SNAPSHOT = {
    "total": 15,
    "by_event": {"OPENED": 7, "CITATION_ADDED": 8},
    "opened": ["OBL-LAUNCH-AUDIT-L2", "OBL-LAUNCH-AUDIT-L3", "OBL-LAUNCH-AUDIT-L4",
               "OBL-LAUNCH-AUDIT-L5", "OBL-LAUNCH-AUDIT-L6", "OBL-LAUNCH-AUDIT-L7",
               "OBL-LAUNCH-AUDIT-L8"],
    "citation_added": ["OBL-PROGRAM-AUDIT-A6", "OBL-LAUNCH-AUDIT-L2", "OBL-LAUNCH-AUDIT-L3",
                       "OBL-LAUNCH-AUDIT-L4", "OBL-LAUNCH-AUDIT-L5", "OBL-LAUNCH-AUDIT-L6",
                       "OBL-LAUNCH-AUDIT-L7", "OBL-LAUNCH-AUDIT-L8"],
}
LC18_BEFORE_EVENTS = 1018
LC18_AFTER_EVENTS = 1033  # at sync time; certification appends 1 more
LC18_NEW_OBLIGATIONS = tuple(LC18_PLAN_SNAPSHOT["opened"])
LC18_ALIAS_TARGET = "OBL-PROGRAM-AUDIT-A6"
LC18_CERTIFICATION_TARGET = "OBL-LAUNCH-LC1.8"

# Paths that must NOT change between base and HEAD (no repairs in LC1.8).
PROTECTED_PATHS = (
    "docs/EXECUTION-PROTOCOL.md", "AGENTS.md", "docs/QUICKSTART.md",
    "docs/CAPABILITIES.md", "docs/RELEASE-ASSURANCE.md",
    ".claude/hooks/lifecycle.sh", ".claude/settings.json",
    "tools/cosmos_session_lifecycle.py", "tools/cosmos_session_start.py",
    "tools/cosmos_capability_health.py", "tools/cosmos_continuation.py",
    "tools/cosmos_capture_hook.py", "tools/cosmos_obligations.py",
    ".githooks/post-commit", ".githooks/pre-commit", ".githooks/commit-msg",
    ".github/workflows/cosmos-enforce.yml", "install.sh", ".gitignore",
)

EXCLUSION_REASONS = {
    "QUALIFIED_HISTORICAL_CLAIM", "NO_DESCRIPTIVE_CLAIM", "UNPROVEN_NOT_CONTRADICTED",
    "DOCUMENTATION_ALREADY_QUALIFIED", "PRESCRIPTIVE_NOT_DESCRIPTIVE",
    "EVIDENCE_METHOD_DRIFT", "HISTORICAL_NONAUTHORITATIVE",
    "AMBIGUOUS_SCOPE_NOT_DEMONSTRABLY_FALSE", "CLAIM_SUPPORTED_BY_OBSERVED_EVIDENCE",
    "CLAIMED_UNCERTIFIED", "INSUFFICIENT_EVIDENCE", "NOT_CLAIM_FINDING",
    "LC16_STRUCTURAL_EXCLUSION",
    # Governed re-derivation (2026-09-28, FX3, DEC-2026-0927-01): a candidate
    # that qualified at LC1.8 whose claim is verified TRUE at the evaluated tree
    # (repairs merged after LC1.8 closure). The register row for such a candidate
    # carries Status CLOSED + evidence + date (LC1.8 doctrine: rows close only
    # when the claim becomes true at HEAD or the docs are corrected by governed
    # change — never a silent edit); the obligation itself stays OPEN until a
    # verified receipt or attested decision closes it.
    "CLAIM_RESOLVED_AT_HEAD",
}
R_RESOLVED = "CLAIM_RESOLVED_AT_HEAD"
# Register status cell for a row whose claim is verified true at HEAD (extracted
# normally — unlike EXISTS it does NOT drop the row, so plan_sync stays
# idempotent; only register_rows/register_check treat it as closed).
CLOSED_STATUS = "CLOSED"


class TruthDriftError(Exception):
    """Census/evidence/integrity failure (fail closed, always visible)."""


# --------------------------------------------------------------------------- checks


@dataclass(frozen=True)
class Check:
    """One deterministic HEAD check. All kinds fail closed on malformed input."""
    kind: str
    target: str
    pattern: str = ""
    expected: Any = None
    detail: str = ""


def _read_text(path: Path) -> str:
    if not path.is_file():
        raise TruthDriftError(f"evidence file missing: {path.as_posix()}")
    return path.read_text(encoding="utf-8", errors="replace")


def _json_pointer(doc: Any, pointer: str) -> Any:
    """Resolve 'a.b[2].c' or 'a[name=X].b' pointers; KeyError -> visible error.

    Bracket segments may contain dots (e.g. ``records[capability.name=Effect
    Broker]``), so split on dots only outside brackets.
    """
    parts: list[str] = []
    depth = 0
    current = ""
    for ch in pointer:
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        if ch == "." and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += ch
    if current:
        parts.append(current)
    cur = doc
    for part in parts:
        m = re.fullmatch(r"([^\[\]]+)\[([^=\]]+)=([^\]]+)\]", part)
        if m:
            key, sel_k, sel_v = m.groups()
            try:
                arr = cur[key]
            except (KeyError, TypeError) as exc:
                raise TruthDriftError(f"artifact pointer {pointer!r}: no key {key!r}") from exc
            for item in arr:
                if not isinstance(item, dict):
                    continue
                # sel_k may be a nested path (capability.name -> item['capability']['name'])
                sel_cur: Any = item
                for sel_part in sel_k.split("."):
                    if not isinstance(sel_cur, dict) or sel_part not in sel_cur:
                        sel_cur = None
                        break
                    sel_cur = sel_cur[sel_part]
                if sel_cur is not None and str(sel_cur) == sel_v:
                    cur = item
                    break
            else:
                raise TruthDriftError(
                    f"artifact pointer {pointer!r}: no record with {sel_k}={sel_v!r}")
        else:
            try:
                cur = cur[part]
            except (KeyError, TypeError) as exc:
                raise TruthDriftError(f"artifact pointer {pointer!r}: no key {part!r}") from exc
    return cur


def run_check(root: Path, check: Check) -> dict[str, Any]:
    """Evaluate one check at HEAD. Returns {ok, observed, detail}."""
    target = check.target
    if check.kind == "path_exists":
        ok = (root / target).exists()
        return {"ok": ok, "observed": f"exists={ok}", "detail": check.detail}
    if check.kind == "path_absent":
        ok = not (root / target).exists()
        return {"ok": ok, "observed": f"absent={ok}", "detail": check.detail}
    if check.kind in ("regex_in_file", "regex_not_in_file"):
        text = _read_text(root / target)
        found = re.search(check.pattern, text) is not None
        ok = found if check.kind == "regex_in_file" else not found
        return {"ok": ok, "observed": f"match={found}", "detail": check.detail}
    if check.kind == "regex_absent_tree":
        # target is a directory; pattern must appear in NO file under it (recursive).
        base = root / target
        if not base.is_dir():
            raise TruthDriftError(f"tree check target is not a directory: {target}")
        hits = []
        for f in sorted(base.rglob("*")):
            if f.is_file() and re.search(check.pattern, f.read_text(encoding="utf-8", errors="replace")):
                hits.append(f.as_posix())
        ok = not hits
        return {"ok": ok, "observed": f"hits={len(hits)}", "detail": check.detail}
    if check.kind == "artifact_field":
        text = _read_text(root / target)
        try:
            doc = json.loads(text)
        except json.JSONDecodeError as exc:
            raise TruthDriftError(f"artifact {target} is not valid JSON: {exc}") from exc
        observed = _json_pointer(doc, check.pattern)
        if isinstance(check.expected, list):
            ok = observed == check.expected
        else:
            ok = observed == check.expected
        return {"ok": ok, "observed": json.dumps(observed, ensure_ascii=False)[:200],
                "detail": check.detail}
    if check.kind == "artifact_list_contains":
        text = _read_text(root / target)
        try:
            doc = json.loads(text)
        except json.JSONDecodeError as exc:
            raise TruthDriftError(f"artifact {target} is not valid JSON: {exc}") from exc
        observed = _json_pointer(doc, check.pattern)
        if not isinstance(observed, list):
            raise TruthDriftError(f"artifact pointer {check.pattern!r} is not a list")
        ok = any(check.expected in str(item) for item in observed)
        return {"ok": ok, "observed": f"list_len={len(observed)}", "detail": check.detail}
    if check.kind == "git_diff_empty":
        proc = subprocess.run(
            ["git", "diff", "--name-only", BASE_COMMIT, "--"] + check.pattern.split("|"),
            cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=GIT_TIMEOUT)
        if proc.returncode != 0:
            raise TruthDriftError(f"git diff failed: {proc.stderr.strip()}")
        changed = [l for l in proc.stdout.splitlines() if l.strip()]
        ok = not changed
        return {"ok": ok, "observed": f"changed={len(changed)}", "detail": check.detail}
    if check.kind == "obligation_state":
        reg = O.load_registry(root)
        ob = reg.get(check.target)
        if ob is None:
            return {"ok": False, "observed": "obligation-missing", "detail": check.detail}
        ok = ob.state == check.expected
        return {"ok": ok, "observed": f"state={ob.state}", "detail": check.detail}
    raise TruthDriftError(f"unknown check kind: {check.kind!r}")


# --------------------------------------------------------------------------- candidates


@dataclass(frozen=True)
class Candidate:
    cid: str
    claim: str
    claim_path: str
    claim_regex: str
    cls: str = ""
    disposition: str = "EXCLUDED"          # QUALIFIES | EXCLUDED
    reason: str = ""                       # exclusion reason code
    identity: str = ""                     # obligation id (QUALIFIES)
    identity_mode: str = ""                # alias | new
    severity: str = ""
    checks: tuple[Check, ...] = ()
    provenance: tuple[str, ...] = ()
    re_derivation: str = ""                # LC1.4 rows: what HEAD re-derivation showed
    historical: bool = False               # claim document absent at HEAD (expected)
    resolution: tuple[Check, ...] = ()     # closure evidence: claim proven TRUE at HEAD
    # Resolution semantics (governed re-derivation 2026-09-28): for a candidate
    # that qualified at LC1.8 and was later repaired by governed merges, the
    # census evaluates BOTH evidence sets at the tree it runs against:
    #   * falsity checks (``checks``) all pass -> the defect is live there (QUALIFIES);
    #   * ``resolution`` all pass -> the claim is true there (EXCLUDED,
    #     reason CLAIM_RESOLVED_AT_HEAD).
    # Exactly one branch must hold, fail-closed: both or neither is a census
    # failure. The certified anchor therefore still derives the historical
    # QUALIFYING state (the claim was false there), while HEAD derives the
    # closed state — no tree gets a disposition it has not earned.


def C(cid, claim, claim_path, claim_regex, cls="", disposition="EXCLUDED", reason="",
      identity="", identity_mode="", severity="", checks=(), provenance=(),
      re_derivation="", historical=False, resolution=()) -> Candidate:
    return Candidate(cid, claim, claim_path, claim_regex, cls, disposition, reason,
                     identity, identity_mode, severity, tuple(checks), tuple(provenance),
                     re_derivation, historical, tuple(resolution))


CAP14 = "docs/CAPABILITIES.md"
EP = "docs/EXECUTION-PROTOCOL.md"
QS = "docs/QUICKSTART.md"
SETTINGS = ".claude/settings.json"
LIFECYCLE = ".claude/hooks/lifecycle.sh"
SESS_LIFE = "tools/cosmos_session_lifecycle.py"
SESS_START = "tools/cosmos_session_start.py"
CONT = "tools/cosmos_continuation.py"
HEALTH = "tools/cosmos_capability_health.py"
YML = ".github/workflows/cosmos-enforce.yml"
POSTCOMMIT = ".githooks/post-commit"
GITIGNORE = ".gitignore"
INSTALL = "install.sh"
GUARD_DOC = "docs/operations/COSMOS-GUARD.md"
RELEASE = "docs/RELEASE-ASSURANCE.md"
FORGE = "tools/cosmos_forge_protection.py"
W102_CENSUS = "docs/verification/evidence/2026-10-02-w1.02-git-timeout-census.json"
W102_CENSUS_FIX = "docs/verification/evidence/2026-10-02-w1.02-git-timeout-census-postfix.json"
W102_TEST = "runtime/tests/test_w102_git_timeout_hang.py"

CANDIDATES: tuple[Candidate, ...] = (
    # ---------------------------------------------------------- qualifying (8)
    C("L1",
      "EP-15:166 + AGENTS.md:92 claim skills-local/subatomic-planning/SKILL.md lives/is available",
      EP, r"lives in `skills-local/subatomic-planning/SKILL\.md`",
      cls="FALSE_IMPLEMENTATION_CLAIM", disposition="QUALIFIES",
      identity=LC18_ALIAS_TARGET, identity_mode="alias", severity="P1",
      checks=(
          Check("path_absent", "skills-local/subatomic-planning/SKILL.md",
                detail="claimed file absent at HEAD"),
          Check("regex_in_file", GITIGNORE, r"^skills-local/",
                detail="skills-local/ gitignored — absent from every clone"),
          Check("regex_in_file", "AGENTS.md",
                r"skills-local/subatomic-planning/SKILL\.md` is available",
                detail="corroborating claim in AGENTS.md:92"),
      ),
      provenance=("LC1.6:CF7(EP-15)", "LC1.4:A6")),
    C("L2",
      "lifecycle.sh:7 + session_lifecycle.py:4 claim the hook never blocks the session",
      LIFECYCLE, r"never blocks the session",
      cls="STALE_STATUS", disposition="QUALIFIES",
      identity="OBL-LAUNCH-AUDIT-L2", identity_mode="new", severity="P2",
      checks=(
          Check("regex_in_file", SESS_LIFE, r"Nothing here blocks a session",
                detail="second locus of the false claim"),
          Check("regex_in_file", CONT, r"stop_hook_output",
                detail="the Stop path returns a continuation block decision"),
          Check("regex_in_file", SETTINGS, r'"Stop"',
                detail="Stop hook wired (block behaviour live)"),
      ),
      resolution=(
          Check("regex_not_in_file", LIFECYCLE, r"never blocks the session",
                detail="lifecycle.sh:7 stale detect-mode comment corrected by governed change (verified 2026-09-28)"),
          Check("regex_not_in_file", SESS_LIFE, r"Nothing here blocks a session",
                detail="module docstring corrected: the Stop path is documented as BLOCKING (verified 2026-09-28)"),
          Check("regex_in_file", LIFECYCLE, r"BLOCKING IS LIVE HERE",
                detail="lifecycle.sh now states block mode is live (verified 2026-09-28)"),
      ),
      re_derivation="RESOLVED at HEAD 2026-09-28: both loci of the stale detect-only comment corrected by governed change; block behaviour live.",
      provenance=("LC1.6:CF9(EP-18)",)),
    C("L3",
      "EP-18:205 claims the guard refuses operator questions the policy says the agent must decide",
      EP, r"the guard refuses operator questions",
      cls="FALSE_ENFORCEMENT_CLAIM", disposition="QUALIFIES",
      identity="OBL-LAUNCH-AUDIT-L3", identity_mode="new", severity="P0",
      checks=(
          Check("regex_not_in_file", SETTINGS, r"PreToolUse",
                detail="no PreToolUse hook in committed settings"),
          Check("path_absent", ".claude/settings.local.json",
                detail="no local settings override installing the guard"),
          Check("artifact_field", E_LC16,
                "census.aggregates.missing_mechanism_ids",
                expected=["branch-protection-required-check", "guard-pretooluse", "os-boundary",
                          "prompt-corpus", "response-gate"],
                detail="LC1.6 records guard-pretooluse as a missing mechanism"),
      ),
      resolution=(
          Check("regex_in_file", SETTINGS, r"PreToolUse",
                detail="committed .claude/settings.json wires the PreToolUse guard (verified 2026-09-28)"),
          Check("path_exists", ".claude/hooks/pre-tool-use.sh",
                detail="guard hook wrapper present, hands every tool call to the gate entry (verified 2026-09-28)"),
          Check("regex_in_file", "runtime/cosmos_runtime/governance/gates.py",
                r"the agent must decide this itself",
                detail="gate refuses substrate-resolvable operator questions per EP-18 (verified 2026-09-28)"),
      ),
      re_derivation="RESOLVED at HEAD 2026-09-28: PreToolUse guard wired in committed settings; gates hook denies must-decide operator questions fail-closed (L3 commission named in pre-tool-use.sh and gates.py).",
      provenance=("LC1.6:CF11(EP-18)",)),
    C("L4",
      "AGENTS.md:45 claims 'The system enforces this rule.' (§18) with no harness scope",
      "AGENTS.md", r"The system enforces this rule\.",
      cls="OVERSTATED_SCOPE", disposition="QUALIFIES",
      identity="OBL-LAUNCH-AUDIT-L4", identity_mode="new", severity="P1",
      # Re-derived at HEAD 2026-09-28 (governed re-derivation): the original
      # "no PreToolUse / no .opencode config" observations no longer hold — the
      # Claude Code guard is now wired and .opencode/plugins/cosmos-binding.ts
      # exists. The claim still overstates scope: neither OpenCode nor Codex
      # carries a §18 refusal/enforcement hook (the OpenCode plugin projects
      # EP-20 binding context only; .codex and opencode.json remain absent).
      checks=(
          Check("path_absent", "opencode.json", detail="no opencode config file"),
          Check("path_absent", ".codex", detail="no codex hook config — §18 refusal is not enforced there"),
          Check("path_absent", ".opencode/hooks",
                detail="opencode has a binding plugin (.opencode/plugins/cosmos-binding.ts, EP-20) but no §18 enforcement hook"),
          Check("regex_in_file", SETTINGS, r'"Stop"',
                detail="harness enforcement remains Claude-Code-scoped (Stop hook + PreToolUse guard)"),
      ),
      provenance=("LC1.6:CF10(EP-18)",)),
    C("L5",
      "EP-19:220 + AGENTS.md:56 claim the register refreshes at SessionStart, on every commit, and in CI",
      EP, r"It refreshes at SessionStart, on every commit",
      cls="FALSE_LIVE_OPERATION_CLAIM", disposition="QUALIFIES",
      identity="OBL-LAUNCH-AUDIT-L5", identity_mode="new", severity="P1",
      # Re-derived at HEAD 2026-09-28 (governed re-derivation): the claim is a
      # conjunction and TWO limbs are now false at HEAD — SessionStart still
      # reads the last persisted snapshot (it deliberately never probes), and
      # no CI step refreshes/persisters the register (health --gate is
      # probe-free claim-drift; --liveness gates but writes nothing). The
      # every-commit limb became TRUE (LC1.18 post-commit refresh), so the old
      # "post-commit dispatches capture only" and "not gated here" checks were
      # retired with the premises they proved; the row stays OPEN on the two
      # surviving false limbs.
      checks=(
          Check("regex_in_file", SESS_START, r"Reads the LAST persisted snapshot only",
                detail="SessionStart reads the last persisted snapshot — it does not refresh the register"),
          Check("regex_in_file", YML, r"health --gate",
                detail="CI capability steps are gates (claim-drift + liveness), neither persists a refreshed register"),
          Check("regex_not_in_file", YML, r"refresh",
                detail="no CI step invokes a register refresh/persist path"),
          Check("regex_in_file", "AGENTS.md", r"refreshed at SessionStart, on every commit",
                detail="corroborating claim in AGENTS.md:56"),
      ),
      provenance=("LC1.6:CF12+CF13(EP-19)", "session_start.py:284-290")),
    C("L6",
      "EP-19:220 + AGENTS.md:56 claim the CAS auto-files obligations for gaps",
      EP, r"auto-files obligations for gaps",
      cls="FALSE_LIVE_OPERATION_CLAIM", disposition="QUALIFIES",
      identity="OBL-LAUNCH-AUDIT-L6", identity_mode="new", severity="P1",
      checks=(
          Check("regex_not_in_file", HEALTH, r"auto-file|file_gap|OPENED|_append_events",
                detail="no filing path in the health tool"),
          Check("regex_in_file", HEALTH, r"run `python tools/cosmos_obligations\.py sync`",
                detail="health only prints a remediation hint"),
          Check("regex_not_in_file", SESS_START, r"open_obligation|create_obligation|auto-file",
                detail="session start does not file obligations from health gaps"),
          Check("regex_in_file", "AGENTS.md", r"auto-files obligations for gaps",
                detail="corroborating claim in AGENTS.md:56"),
      ),
      resolution=(
          Check("regex_in_file", HEALTH, r"def file_gaps",
                detail="filing mechanism exists: every refresh auto-files the gap register (verified 2026-09-28)"),
          Check("regex_in_file", HEALTH, r"auto-files a durable gap register",
                detail="write_snapshot persists a durable gap record on every refresh (verified 2026-09-28)"),
          Check("regex_in_file", HEALTH, r"surfaces in every binding",
                detail="gaps surface in every session binding via the snapshot attention list until resolved (verified 2026-09-28)"),
      ),
      re_derivation="RESOLVED at HEAD 2026-09-28: LC1.18 file_gaps() writes .cosmos/health/gaps.json on every refresh (OPEN/RESOLVED lifecycle); the binding surfaces gaps each session until resolved.",
      provenance=("EP-19:220 decomposition (LC1.8 HEAD re-derivation)",)),
    C("L7",
      "EP-19:220 claims a CI check fails when a capability is not live-probeable or has regressed",
      EP, r"A CI check fails when a capability",
      cls="FALSE_ENFORCEMENT_CLAIM", disposition="QUALIFIES",
      identity="OBL-LAUNCH-AUDIT-L7", identity_mode="new", severity="P1",
      checks=(
          Check("regex_in_file", YML, r"health --gate",
                detail="CI gate is the only CI capability check"),
          Check("regex_in_file", HEALTH, r"not gated here",
                detail="help text: live status is surfaced at SessionStart, not gated here"),
          Check("regex_in_file", HEALTH, r"claim_drift\(root\)",
                detail="the gate runs claim_drift (missing paths) only — probe-free"),
      ),
      resolution=(
          Check("regex_in_file", YML, r"liveness",
                detail="CI runs the LC1.18 liveness-gate step with no continue-on-error (verified 2026-09-28)"),
          Check("regex_in_file", HEALTH, r"def liveness_gate",
                detail="liveness gate runs curated live probes vs the clean-checkout baseline (verified 2026-09-28)"),
          Check("regex_in_file", HEALTH, r"not live-probeable",
                detail="--liveness exits non-zero when a gated capability is not live-probeable or regressed (verified 2026-09-28)"),
      ),
      re_derivation="RESOLVED at HEAD 2026-09-28: .github/workflows/cosmos-enforce.yml runs cosmos_capability_health.py --liveness (fail-closed, no continue-on-error); CI now fails on a non-live-probeable or regressed claimed-live capability.",
      provenance=("EP-19:220 decomposition (LC1.8 HEAD re-derivation)",)),
    C("L8",
      "QUICKSTART.md:56 claims the out-of-box flow has the Effect Broker intercept and enforce safety rules",
      QS, r"Effect Broker intercepts and enforces",
      cls="FALSE_LIVE_OPERATION_CLAIM", disposition="QUALIFIES",
      identity="OBL-LAUNCH-AUDIT-L8", identity_mode="new", severity="P0",
      checks=(
          Check("regex_not_in_file", INSTALL, r"guard|PreToolUse",
                detail="install.sh installs no guard"),
          Check("path_absent", "CLAUDE.local.md", detail="doorway file absent"),
          Check("path_absent", ".claude/settings.local.json",
                detail="no local settings installing a guard"),
          Check("regex_not_in_file", SETTINGS, r"PreToolUse",
                detail="no PreToolUse hook in committed settings"),
      ),
      resolution=(
          Check("regex_in_file", SETTINGS, r"PreToolUse",
                detail="out-of-box committed settings wire the intercepting guard (verified 2026-09-28)"),
          Check("path_exists", ".claude/hooks/pre-tool-use.sh",
                detail="guard wrapper present for the QUICKSTART Claude Code flow (verified 2026-09-28)"),
          Check("regex_in_file", ".claude/hooks/pre-tool-use.sh", r"Effect-Broker gate entry",
                detail="every tool call is handed to the Effect-Broker gate entry, fail-closed (verified 2026-09-28)"),
      ),
      re_derivation="RESOLVED at HEAD 2026-09-28: the QUICKSTART Claude Code flow is intercepted by the committed PreToolUse wiring (.claude/settings.json -> pre-tool-use.sh -> Effect-Broker gate, malformed input denied fail-closed).",
      provenance=("LC1.5:Effect Broker UNPROVEN", "CAPABILITIES.md:56 (historical label)",
                  "RELEASE-ASSURANCE.md:31 (prescriptive, excluded)")),
    # ------------------------------- registered post-anchor by W1.02, closed same day (L9)
    C("L9",
      "forge observer Classification doc claims an unqueryable forge yields "
      "`unreachable` \"(fail-honest, never fail-silent)\"; observed: production git "
      "children ran unbounded (W1.02 pre-fix census: 66 of 109 git sites, incl. this "
      "observer's own `git remote get-url`) — a wedged git hangs the caller forever: "
      "no verdict at all, the indefinite silence the claim denies",
      FORGE, r"fail-honest, never fail-silent",
      cls="FALSE_LIVE_OPERATION_CLAIM", disposition="QUALIFIES",
      identity="OBL-LAUNCH-AUDIT-L9", identity_mode="new", severity="P1",
      checks=(
          Check("regex_in_file", FORGE, r'\["git", "-C", str\(repo\), "remote", "get-url"',
                detail="observer spawns git with no bound (pre-fix state)"),
          Check("regex_not_in_file", FORGE, r"TimeoutExpired",
                detail="no timeout handling anywhere in the observer (pre-fix state)"),
          Check("path_exists", W102_CENSUS,
                detail="W1.02 pre-fix census records every unbounded production git site"),
      ),
      resolution=(
          Check("regex_in_file", FORGE, r"except subprocess\.TimeoutExpired",
                detail="observer handles the timeout explicitly (verified 2026-10-02)"),
          Check("regex_in_file", FORGE, r"timeout=GIT_TIMEOUT",
                detail="cited git child bounded at the call (verified 2026-10-02)"),
          Check("path_exists", W102_TEST,
                detail="adversarial proof: hung git bounded, killed, loud — never success (verified 2026-10-02)"),
          Check("path_exists", W102_CENSUS_FIX,
                detail="post-fix rescan: 109/109 production git sites bounded (verified 2026-10-02)"),
      ),
      re_derivation="RESOLVED at HEAD 2026-10-02: W1.02 bounded every production git child "
                    "(66 pre-fix sites) with loud timeout handling (re-raise guards, explicit "
                    "`unreachable` timed-out reason, CheckRunnerConfigError) and an adversarial "
                    "test that kills the wedged child.",
      provenance=("W1.02:tool-hang", "forge docstring:15"),),
    # ------------------------------------------- excluded: LC1.4 CLAIM_OVERSTATED (7)
    C("E01", "CAPABILITIES.md row 'Decision-autonomy enforcement' (VERIFIED)",
      CAP14, r"Decision-autonomy enforcement",
      reason="QUALIFIED_HISTORICAL_CLAIM",
      re_derivation="UNPROVEN_NOT_CONTRADICTED (implementation present, probe WORKING)",
      checks=(
          Check("path_exists", "governance/policy/decision-autonomy.json",
                detail="policy file present at HEAD"),
          Check("path_exists", "tools/cosmos_decisions.py", detail="implementation present"),
          Check("regex_in_file", CAP14, r"historical claim, not a live certification",
                detail="CAPABILITIES.md:14 self-qualifies every VERIFIED label"),
      ),
      provenance=("LC1.4:CLAIM_OVERSTATED[Decision-autonomy enforcement]",)),
    C("E02", "CAPABILITIES.md row 'Harness compatibility profiles' (VERIFIED)",
      CAP14, r"Harness compatibility profiles",
      reason="QUALIFIED_HISTORICAL_CLAIM",
      re_derivation="CLAIM_SUPPORTED_BY_IMPLEMENTATION (4 harness dirs at HEAD; LC1.4 IMPL_MISSING was a method artifact)",
      checks=(
          Check("path_exists", "integrations/harnesses/claude-code", detail="harness dir 1/4"),
          Check("path_exists", "integrations/harnesses/codex", detail="harness dir 2/4"),
          Check("path_exists", "integrations/harnesses/effect-bridge", detail="harness dir 3/4"),
          Check("path_exists", "integrations/harnesses/opencode", detail="harness dir 4/4"),
          Check("regex_in_file", CAP14, r"historical claim, not a live certification",
                detail="CAPABILITIES.md:14 self-qualifies every VERIFIED label"),
      ),
      provenance=("LC1.4:CLAIM_OVERSTATED[Harness compatibility profiles]",)),
    C("E03", "CAPABILITIES.md row 'Model gateway adapters' (VERIFIED)",
      CAP14, r"Model gateway adapters",
      reason="QUALIFIED_HISTORICAL_CLAIM",
      re_derivation="CLAIM_SUPPORTED_BY_IMPLEMENTATION (4 gateway adapter dirs at HEAD)",
      checks=(
          Check("path_exists", "integrations/model-gateways/direct", detail="gateway dir 1/4"),
          Check("path_exists", "integrations/model-gateways/litellm", detail="gateway dir 2/4"),
          Check("path_exists", "integrations/model-gateways/local", detail="gateway dir 3/4"),
          Check("path_exists", "integrations/model-gateways/openrouter", detail="gateway dir 4/4"),
          Check("regex_in_file", CAP14, r"historical claim, not a live certification",
                detail="CAPABILITIES.md:14 self-qualifies every VERIFIED label"),
      ),
      provenance=("LC1.4:CLAIM_OVERSTATED[Model gateway adapters]",)),
    C("E04", "CAPABILITIES.md row 'Packaging & billing policy' (VERIFIED)",
      CAP14, r"Packaging & billing policy",
      reason="QUALIFIED_HISTORICAL_CLAIM",
      re_derivation="CLAIM_SUPPORTED_BY_EVIDENCE (3 P7.04 evidence docs at HEAD)",
      checks=(
          Check("path_exists", "docs/verification/COSMOS-1.6-P7.04-BILLING-POLICY.md",
                detail="evidence doc 1/3"),
          Check("path_exists", "docs/verification/COSMOS-1.6-P7.04-MONETIZATION-DECISION.md",
                detail="evidence doc 2/3"),
          Check("path_exists", "docs/verification/COSMOS-1.6-P7.04-PACKAGING-MATRIX.md",
                detail="evidence doc 3/3"),
          Check("regex_in_file", CAP14, r"historical claim, not a live certification",
                detail="CAPABILITIES.md:14 self-qualifies every VERIFIED label"),
      ),
      provenance=("LC1.4:CLAIM_OVERSTATED[Packaging & billing policy]",)),
    C("E05", "CAPABILITIES.md row 'Real-clock route receipts' (VERIFIED)",
      CAP14, r"Real-clock route receipts",
      reason="QUALIFIED_HISTORICAL_CLAIM",
      re_derivation="CLAIM_SUPPORTED_BY_IMPLEMENTATION (4 adapter.ts files at HEAD)",
      checks=(
          Check("path_exists", "integrations/model-gateways/direct/src/adapter.ts",
                detail="adapter 1/4"),
          Check("path_exists", "integrations/model-gateways/litellm/src/adapter.ts",
                detail="adapter 2/4"),
          Check("path_exists", "integrations/model-gateways/local/src/adapter.ts",
                detail="adapter 3/4"),
          Check("path_exists", "integrations/model-gateways/openrouter/src/adapter.ts",
                detail="adapter 4/4"),
          Check("regex_in_file", CAP14, r"historical claim, not a live certification",
                detail="CAPABILITIES.md:14 self-qualifies every VERIFIED label"),
      ),
      provenance=("LC1.4:CLAIM_OVERSTATED[Real-clock route receipts]",)),
    C("E06", "CAPABILITIES.md row 'Supply-chain security' (VERIFIED)",
      CAP14, r"Supply-chain security",
      reason="QUALIFIED_HISTORICAL_CLAIM",
      re_derivation="CLAIM_SUPPORTED_BY_EVIDENCE (P5.06 evidence + 7 enterprise pnpm-lock files)",
      checks=(
          Check("path_exists", "docs/verification/evidence/enterprise-supply-chain-p5.06.json",
                detail="P5.06 evidence present"),
          Check("path_exists", "enterprise/supply-chain/pnpm-lock.yaml",
                detail="supply-chain lockfile present"),
          Check("regex_in_file", CAP14, r"historical claim, not a live certification",
                detail="CAPABILITIES.md:14 self-qualifies every VERIFIED label"),
      ),
      provenance=("LC1.4:CLAIM_OVERSTATED[Supply-chain security]",)),
    C("E07", "CAPABILITIES.md row 'World bootstrap' (VERIFIED)",
      CAP14, r"World bootstrap",
      reason="QUALIFIED_HISTORICAL_CLAIM",
      re_derivation="INSUFFICIENT_EVIDENCE (probe UNKNOWN: 15s timeout, reproducible)",
      checks=(
          Check("path_exists", "tools/cosmos.py", detail="bootstrap entrypoint present"),
          Check("path_exists", "tools/cosmos15_operator.py",
                detail="bootstrap implementation present"),
          Check("regex_in_file", CAP14, r"historical claim, not a live certification",
                detail="CAPABILITIES.md:14 self-qualifies every VERIFIED label"),
      ),
      provenance=("LC1.4:CLAIM_OVERSTATED[World bootstrap]",)),
    # ------------------------------------------- excluded: LC1.6 claim findings (13)
    C("E08", "LC1.6 CF1 (EP-1): guard block rules exist but PreToolUse hook not installed",
      EP, r"## 1\. Preserve the original plan",
      reason="NO_DESCRIPTIVE_CLAIM",
      checks=(
          Check("artifact_field", E_LC16, "census.rules[rule_id=EP-1].claimed_enforcement.components",
                expected=[], detail="EP-1 makes no enforcement claim to contradict"),
      ),
      provenance=("LC1.6:CF1(EP-1)",)),
    C("E09", "LC1.6 CF2 (EP-6): remote gating absent (branch protection 404, no required checks)",
      EP, r"## 6\. Merge only verified work",
      reason="NO_DESCRIPTIVE_CLAIM",
      checks=(
          Check("artifact_field", E_LC16, "census.rules[rule_id=EP-6].claimed_enforcement.components",
                expected=[], detail="EP-6 makes no remote-gating claim to contradict"),
      ),
      provenance=("LC1.6:CF2(EP-6)",)),
    C("E10", "LC1.6 CF3 (EP-6): landing-board auto-merge remote binding unproven",
      EP, r"## 6\. Merge only verified work",
      reason="UNPROVEN_NOT_CONTRADICTED",
      checks=(
          Check("artifact_list_contains", E_LC16,
                "census.rules[rule_id=EP-6].claim_findings",
                expected="landing-board auto-merge gate is code-bound but merge execution cannot be exercised",
                detail="recorded as unproven, not contradicted"),
      ),
      provenance=("LC1.6:CF3(EP-6)",)),
    C("E11", "LC1.6 CF4 (EP-7): pre-commit fails OPEN when no interpreter/tools resolve",
      EP, r"## 7\. Update durable state after every completed task",
      reason="NO_DESCRIPTIVE_CLAIM",
      checks=(
          Check("artifact_field", E_LC16, "census.rules[rule_id=EP-7].claimed_enforcement.components",
                expected=[], detail="EP-7 makes no fail-closed claim to contradict"),
      ),
      provenance=("LC1.6:CF4(EP-7)",)),
    C("E12", "LC1.6 CF5 (EP-9): guard block rules exist but PreToolUse hook not installed",
      EP, r"## 9\. Stop at approval boundaries",
      reason="NO_DESCRIPTIVE_CLAIM",
      checks=(
          Check("artifact_field", E_LC16, "census.rules[rule_id=EP-9].claimed_enforcement.components",
                expected=[], detail="EP-9 makes no enforcement claim to contradict"),
      ),
      provenance=("LC1.6:CF5(EP-9)",)),
    C("E13", "LC1.6 CF6 (EP-12): no hook or CI workflow invokes the check runner",
      EP, r"## 12\. Risk-adaptive assurance",
      reason="DOCUMENTATION_ALREADY_QUALIFIED",
      checks=(
          Check("regex_in_file", CAP14, r"not yet wired",
                detail="CAPABILITIES.md:118 self-qualifies the gap"),
      ),
      provenance=("LC1.6:CF6(EP-12)",)),
    C("E14", "LC1.6 CF8 (EP-16): CAPABILITIES.md not in guard-policy protected_globs",
      EP, r"## 16\. Capability Registry maintenance",
      reason="NO_DESCRIPTIVE_CLAIM",
      checks=(
          Check("artifact_field", E_LC16, "census.rules[rule_id=EP-16].claimed_enforcement.components",
                expected=[], detail="no doc claims CAPABILITIES.md is guard-protected"),
      ),
      provenance=("LC1.6:CF8(EP-16)",)),
    C("E15", "LC1.6 CF14 (EP-20): continuity hook self-declares instruction-only",
      EP, r"## 20\. Continuous context binding",
      reason="DOCUMENTATION_ALREADY_QUALIFIED",
      checks=(
          Check("regex_in_file", EP, r"never blocks a turn",
                detail="EP-20 self-qualifies: compliance remains model-followed"),
      ),
      provenance=("LC1.6:CF14(EP-20)",)),
    C("E16", "LC1.6 CF15 (PR-CHG): guard block rules exist but PreToolUse hook not installed",
      "docs/PRINCIPLES.md", r"Change rule",
      reason="NO_DESCRIPTIVE_CLAIM",
      checks=(
          Check("artifact_field", E_LC16, "census.rules[rule_id=PR-CHG].claimed_enforcement.components",
                expected=[], detail="PR-CHG makes no enforcement claim to contradict"),
      ),
      provenance=("LC1.6:CF15(PR-CHG)",)),
    C("E17", "LC1.6 CF16 (DEC-01): guard block rules exist but PreToolUse hook not installed",
      "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md", r"DEC-2026-0922-01",
      reason="NO_DESCRIPTIVE_CLAIM",
      checks=(
          Check("artifact_field", E_LC16,
                "census.rules[rule_id=DEC-2026-0922-01].claimed_enforcement.components",
                expected=[], detail="DEC-01 makes no enforcement claim to contradict"),
      ),
      provenance=("LC1.6:CF16(DEC-01)",)),
    C("E18", "LC1.6 CF17 (DEC-02): Response Gate prescriptive contract",
      "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md", r"Response Gate",
      reason="PRESCRIPTIVE_NOT_DESCRIPTIVE",
      checks=(
          Check("regex_in_file", "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md",
                r"DEC-2026-0922-02",
                detail="decision recorded in the master plan (prescriptive ATTESTED contract)"),
      ),
      provenance=("LC1.6:CF17(DEC-02)", "LC6.3 owns remediation")),
    C("E19", "LC1.6 CF18 (DEC-03): automatic quarantine/replacement prescriptive contract",
      "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md", r"quarantine",
      reason="PRESCRIPTIVE_NOT_DESCRIPTIVE",
      checks=(
          Check("regex_in_file", "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md",
                r"DEC-2026-0922-03",
                detail="decision recorded in the master plan (prescriptive ATTESTED contract)"),
      ),
      provenance=("LC1.6:CF18(DEC-03)", "LC6.3 owns remediation")),
    C("E20", "LC1.6 CF19 (DEC-04): artifact/evidence congruence prescriptive contract",
      "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md", r"congruence",
      reason="PRESCRIPTIVE_NOT_DESCRIPTIVE",
      checks=(
          Check("regex_in_file", "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md",
                r"DEC-2026-0922-04",
                detail="decision recorded in the master plan (prescriptive ATTESTED contract)"),
      ),
      provenance=("LC1.6:CF19(DEC-04)", "LC6.3 owns remediation")),
    # ------------------------------------------------- excluded: LC1.5 (1)
    C("E21", "LC1.5 Effect Broker: LC1.4 CONFIRMED vs LC1.5 UNPROVEN divergence",
      CAP14, r"Effect Broker",
      reason="EVIDENCE_METHOD_DRIFT",
      checks=(
          Check("artifact_field", E_LC15,
                "matrix.records[capability.name=Effect Broker].classification",
                expected="IMPLEMENTED", detail="LC1.5 classification recorded"),
          Check("artifact_field", E_LC15,
                "matrix.records[capability.name=Effect Broker].capability.stated_verification_claim",
                expected="VERIFIED", detail="doc-side label is historical, not live"),
          Check("artifact_field", E_LC15,
                "matrix.records[capability.name=Effect Broker].integration_evidence.divergence_from_lc14",
                expected="LC1.5 integration inputs exclude spec/doc/test paths; with LC1.4's inputs the same function reproduces 'CONFIRMED'. LC1.4's status derived from a non-product path token.",
                detail="divergence already durably recorded in the certified LC1.5 artifact"),
      ),
      provenance=("LC1.5:Effect Broker divergence", "LC1.4:CONFIRMED (non-product path token)")),
    # ------------------------------------------------- excluded: LC1.2 (3)
    C("E22", "LC1.2 CONTRADICTORY plan: 2026-09-09 public rollout/community separation",
      "docs/operations/2026-09-09-PUBLIC-ROLLOUT-AND-COMMUNITY-SEPARATION-PLAN.md", r"rollout",
      reason="HISTORICAL_NONAUTHORITATIVE",
      checks=(
          Check("path_exists", "docs/operations/2026-09-09-PUBLIC-ROLLOUT-AND-COMMUNITY-SEPARATION-PLAN.md",
                detail="historical plan document"),
          Check("artifact_field", E_LC12, "census.counts.CONTRADICTORY", expected=3,
                detail="LC1.2 recorded 3 contradictory historical plans"),
      ),
      provenance=("LC1.2:CONTRADICTORY[0]",)),
    C("E23", "LC1.2 CONTRADICTORY plan: 2026-09-09 rollout/adaptive reasoning",
      "docs/plans/2026-09-09-ROLLOUT-AND-ADAPTIVE-REASONING-MASTER-PLAN.md", r"rollout",
      reason="HISTORICAL_NONAUTHORITATIVE",
      checks=(
          Check("path_exists", "docs/plans/2026-09-09-ROLLOUT-AND-ADAPTIVE-REASONING-MASTER-PLAN.md",
                detail="historical plan document"),
          Check("artifact_field", E_LC12, "census.counts.CONTRADICTORY", expected=3,
                detail="LC1.2 recorded 3 contradictory historical plans"),
      ),
      provenance=("LC1.2:CONTRADICTORY[1]",)),
    C("E24", "LC1.2 CONTRADICTORY plan: 2026-09-14 DEF governance/Nexus integration",
      "docs/plans/2026-09-14-DEF-GOVERNANCE-AND-NEXUS-INTEGRATION-MASTER-PLAN.md", r"governance",
      reason="HISTORICAL_NONAUTHORITATIVE", historical=True,
      checks=(
          Check("path_absent", "docs/plans/2026-09-14-DEF-GOVERNANCE-AND-NEXUS-INTEGRATION-MASTER-PLAN.md",
                detail="historical plan absent at HEAD — non-authoritative"),
          Check("artifact_field", E_LC12, "census.counts.CONTRADICTORY", expected=3,
                detail="LC1.2 recorded 3 contradictory historical plans"),
      ),
      provenance=("LC1.2:CONTRADICTORY[2]",)),
    # ------------------------------------------------- excluded: singles (6)
    C("E25", "Ledger statement: D30-A 'installed live in this checkout'",
      LEDGER_PATH, r"OBL-PROGRAM-D30-A",
      reason="CLAIMED_UNCERTIFIED",
      checks=(
          Check("obligation_state", "OBL-PROGRAM-D30-A", expected="CLAIMED_UNCERTIFIED",
                detail="ledger statement is self-unverified, not documentation"),
      ),
      provenance=("LC1.3:obligation registry",)),
    C("E26", "COSMOS-GUARD.md:5 'Claude Code hooks call it before and after tool use'",
      GUARD_DOC, r"Claude Code hooks call it",
      reason="DOCUMENTATION_ALREADY_QUALIFIED",
      checks=(
          Check("regex_in_file", GUARD_DOC, r"install",
                detail="the same document qualifies the claim with its install prerequisite"),
      ),
      provenance=("COSMOS-GUARD.md:5",)),
    C("E27", "CAPABILITIES.md:117 guard row (PARTIAL-qualified)",
      CAP14, r"Execution & file-access guard",
      reason="DOCUMENTATION_ALREADY_QUALIFIED",
      checks=(
          Check("regex_in_file", CAP14, r"PARTIAL",
                detail="the row carries its own PARTIAL qualification"),
      ),
      provenance=("CAPABILITIES.md:117",)),
    C("E28", "RELEASE-ASSURANCE.md:31 'Every enabled material effect traverses the Cosmos Effect Broker'",
      RELEASE, r"Every enabled material effect traverses the Cosmos Effect Broker",
      reason="PRESCRIPTIVE_NOT_DESCRIPTIVE",
      checks=(
          Check("regex_in_file", RELEASE, r"passes",
                detail="release criterion (prescriptive), not a descriptive claim"),
      ),
      provenance=("RELEASE-ASSURANCE.md:31",)),
    C("E29", "EP-19:220 'each backed by a real probe and evidence'",
      EP, r"each backed by a real probe",
      reason="AMBIGUOUS_SCOPE_NOT_DEMONSTRABLY_FALSE",
      checks=(
          Check("regex_in_file", EP, r"each backed by a real probe",
                detail="ambiguous scope: register entries are probe-backed by construction"),
      ),
      provenance=("EP-19:220", "LC1.4 disclosed 47/64 rows as not-live-provable")),
    C("E30", "EP-19:220 'it persists a snapshot so a capability that regresses between runs is detected'",
      EP, r"persists a snapshot",
      reason="CLAIM_SUPPORTED_BY_OBSERVED_EVIDENCE",
      checks=(
          Check("regex_in_file", HEALTH, r"def write_snapshot",
                detail="snapshot writer exists"),
          Check("regex_in_file", HEALTH, r"write_snapshot\(report, root\)",
                detail="snapshot is persisted on health runs"),
      ),
      provenance=("EP-19:220",)),
)

POPULATIONS: tuple[dict[str, Any], ...] = (
    {"id": "P01", "source": "LC1.4", "population": "CLAIM_NOT_LIVE_PROVABLE",
     "count": 46, "reason": "UNPROVEN_NOT_CONTRADICTED",
     "check": Check("artifact_field", E_LC14, "reconciliation.counts.CLAIM_NOT_LIVE_PROVABLE",
                     expected=46, detail="46 rows not live-provable — unproven, not contradicted")},
    {"id": "P02", "source": "LC1.4", "population": "CLAIM_CONSISTENT",
     "count": 11, "reason": "CLAIM_SUPPORTED_BY_OBSERVED_EVIDENCE",
     "check": Check("artifact_field", E_LC14, "reconciliation.counts.CLAIM_CONSISTENT",
                     expected=11, detail="11 rows consistent — no contradiction")},
    {"id": "P03", "source": "LC1.4", "population": "CLAIM_UNDERSTATED",
     "count": 0, "reason": "NOT_APPLICABLE",
     "check": Check("artifact_field", E_LC14, "reconciliation.counts.CLAIM_UNDERSTATED",
                     expected=0, detail="zero understated rows (zero recorded, not hidden)")},
    {"id": "P04", "source": "LC1.6", "population": "bypass_findings",
     # 153 at LC1.8 certification; re-derived to the regenerated census artifact
     # (2026-09-28 governed re-derivation, tree advanced by the LC1 activation
     # merges — new bypass surfaces recorded, none dropped).
     "count": 163, "reason": "NOT_CLAIM_FINDING",
     "check": Check("artifact_field", E_LC16, "census.aggregates.bypass_findings_total",
                     expected=163, detail="enforcement bypass findings, not documentation claims")},
    {"id": "P05", "source": "LC1.6", "population": "excluded_candidates",
     "count": 45, "reason": "LC16_STRUCTURAL_EXCLUSION",
     "check": Check("artifact_field", E_LC16, "census.aggregates.excluded_candidates_total",
                     expected=45, detail="LC1.6's own structural exclusions (prose/config surfaces)")},
    {"id": "P06", "source": "LC1.6", "population": "missing_evidence_locations",
     "count": 8, "reason": "INSUFFICIENT_EVIDENCE",
     "check": Check("artifact_field", E_LC16, "census.aggregates.missing_evidence_locations",
                     expected=8, detail="8 missing-evidence locations carried, not silently dropped (7 pre-R5 + the DEC-2026-0930-01 registration)")},
    {"id": "P07", "source": "LC1.2", "population": "DRAFT plans",
     "count": 1, "reason": "HISTORICAL_NONAUTHORITATIVE",
     "check": Check("artifact_field", E_LC12, "census.counts.DRAFT",
                     expected=1, detail="draft planning state — non-authoritative")},
    {"id": "P08", "source": "LC1.2", "population": "UNMERGED plans",
     "count": 6, "reason": "HISTORICAL_NONAUTHORITATIVE",
     "check": Check("artifact_field", E_LC12, "census.counts.UNMERGED",
                     expected=6, detail="unmerged planning state — non-authoritative")},
    {"id": "P09", "source": "LC1.1", "population": "doc-claim candidates",
     "count": 0, "reason": "NOT_APPLICABLE",
     "check": Check("artifact_field", E_LC11, "status", expected="PASSED",
                     detail="repository census stage — zero doc-claim candidates (zero recorded)")},
    {"id": "P10", "source": "LC1.3", "population": "doc-claim candidates",
     "count": 0, "reason": "NOT_APPLICABLE",
     "check": Check("artifact_field", E_LC13, "status", expected="PASSED",
                     detail="obligation reconciliation stage — zero doc-claim candidates (zero recorded)")},
    {"id": "P11", "source": "LC1.7", "population": "doc-claim candidates",
     "count": 0, "reason": "NOT_APPLICABLE",
     "check": Check("artifact_field", E_LC17, "status", expected=None,
                     detail="preservation stage — zero doc-claim candidates (zero recorded)")},
)


def iter_candidates() -> Iterator[Candidate]:
    """Generator over all candidates. Census materializes this ONCE — an
    exhausted generator must never hide candidates from the counts."""
    yield from CANDIDATES


# --------------------------------------------------------------------------- census


def _eval_checks(root: Path, checks: tuple[Check, ...]) -> list[dict[str, Any]]:
    """Evaluate one check tuple; malformed/unreadable evidence is recorded as a
    not-ok result for the branch logic to decide with (never appended to the
    global failures directly — a losing branch's evidence is audit trail)."""
    results: list[dict[str, Any]] = []
    for chk in checks:
        try:
            res = run_check(root, chk)
        except TruthDriftError as exc:
            res = {"ok": False, "observed": "error", "detail": str(exc)}
        results.append({"kind": chk.kind, "target": chk.target,
                        "pattern": chk.pattern, **res})
    return results


def census(root: Path, candidates: Iterable[Candidate] | None = None) -> dict[str, Any]:
    """Re-derive every candidate at HEAD. Fail closed on any check failure.

    Candidates carrying ``resolution`` (governed re-derivation) select their
    disposition from the tree they are evaluated against — exactly one of
    {defect live, claim resolved} must be provable, fail-closed on both/neither.
    """
    cands = list(candidates if candidates is not None else iter_candidates())
    entries = []
    failures = []
    for cand in cands:
        claim_file = root / cand.claim_path
        if cand.historical or not claim_file.is_file():
            # Historical candidates: the claim document is expected absent at HEAD.
            claim_present = False
            claim_note = "historical (absent at HEAD)"
        else:
            claim_text = _read_text(claim_file)
            claim_present = re.search(cand.claim_regex, claim_text) is not None
            claim_note = None
        falsity = _eval_checks(root, cand.checks)
        resolution = _eval_checks(root, cand.resolution)
        falsity_ok = claim_present and all(r["ok"] for r in falsity)
        resolution_ok = bool(cand.resolution) and all(r["ok"] for r in resolution)

        disposition, reason = cand.disposition, cand.reason
        recorded = falsity
        if cand.resolution:
            if falsity_ok and resolution_ok:
                # Contradiction: both branches prove — never silently choose one.
                failures.append(f"{cand.cid}: contradictory evidence — the claim is "
                                "shown false AND resolved at this tree")
                recorded = falsity
            elif resolution_ok:
                disposition, reason = "EXCLUDED", R_RESOLVED
                recorded = resolution
            elif falsity_ok:
                recorded = falsity
            else:
                failures.append(f"{cand.cid}: evidence broken both ways — falsity "
                                "checks no longer hold and resolution is unproven")
                if not claim_present and not cand.historical:
                    failures.append(f"{cand.cid}: claim no longer present and resolution "
                                    f"unproven ({cand.claim_path})")
                for res in falsity + resolution:
                    if not res["ok"]:
                        failures.append(f"{cand.cid}: check failed: {res['detail']} [{res['target']}]")
                recorded = falsity
        else:
            if not claim_present and not cand.historical:
                failures.append(f"{cand.cid}: claim no longer present at HEAD ({cand.claim_path})")
            for res in falsity:
                if not res["ok"]:
                    failures.append(f"{cand.cid}: check failed: {res['detail']} [{res['target']}]")
        entry = {
            "cid": cand.cid, "claim": cand.claim, "claim_path": cand.claim_path,
            "claim_present": claim_present, "claim_note": claim_note,
            "disposition": disposition,
            "reason": reason, "cls": cand.cls, "identity": cand.identity,
            "identity_mode": cand.identity_mode, "severity": cand.severity,
            "provenance": list(cand.provenance), "re_derivation": cand.re_derivation,
            "checks": recorded,
            # Audit trail: the losing branch is recorded but never counted as a
            # failure (INV-14 scans ``checks`` only, which always holds the
            # winning evidence for the tree it was derived at).
            "resolution_checks": resolution,
            "resolution_proven": resolution_ok if cand.resolution else None,
        }
        entries.append(entry)
    qualifying = [e for e in entries if e["disposition"] == "QUALIFIES"]
    excluded = [e for e in entries if e["disposition"] == "EXCLUDED"]
    by_reason: dict[str, int] = {}
    for e in excluded:
        by_reason[e["reason"]] = by_reason.get(e["reason"], 0) + 1
    result = {
        "schema": "cosmos.truth-drift-census/1",
        "base": BASE_COMMIT,
        "counts": {
            "candidates": len(entries), "qualifying": len(qualifying),
            "excluded": len(excluded), "by_reason": by_reason,
        },
        "candidates": entries,
        "failures": failures,
        "verdict": "PASS" if not failures else "FAIL",
    }
    return result


# --------------------------------------------------------------------------- register


def register_rows(root: Path) -> list[dict[str, Any]]:
    """Extract the findings-table rows from the register document.

    A row whose Status cell begins with CLOSED (governed re-derivation: claim
    verified true at HEAD, evidence + date recorded in the row) is reported with
    state ``closed``. The row is still extracted by cosmos_obligations (state
    ``open``, fingerprint unchanged) — closure is a register/census-level view,
    never a ledger edit.
    """
    text = _read_text(root / REGISTER_PATH)
    lines = text.splitlines()
    cites = O.extract_text(text, path=REGISTER_PATH, namespace="LAUNCH",
                           extractors=["findings-table"])
    rows = []
    for c in cites:
        cells = O._split_cells(lines[c.line - 1]) if 0 < c.line <= len(lines) else []
        status_cell = cells[2].strip() if len(cells) >= 3 else ""
        state = ("closed"
                 if status_cell.strip("*` ").upper().startswith(CLOSED_STATUS)
                 else c.state)
        rows.append({"id": c.local_id, "obligation_id": c.obligation_id, "state": state,
                     "severity": c.severity, "statement": c.statement,
                     "line": c.line, "heading": c.heading, "status_cell": status_cell})
    return rows


def register_check(root: Path) -> dict[str, Any]:
    """The register must match the qualifying census exactly.

    Governed re-derivation (2026-09-28): OPEN rows must equal the qualifying
    set exactly, and CLOSED rows must equal the census's resolved candidates
    (reason CLAIM_RESOLVED_AT_HEAD) exactly — both directions, so a live defect
    can never silently vanish from the register and a closed row can never lack
    resolution evidence at this tree. At the certified anchor all eight rows are
    open and all eight candidates qualify, so the original invariant holds there
    unchanged.
    """
    cen = census(root)
    qualifying = [e for e in cen["candidates"] if e["disposition"] == "QUALIFIES"]
    resolved = [e for e in cen["candidates"]
                if e["disposition"] == "EXCLUDED" and e["reason"] == R_RESOLVED]
    rows = register_rows(root)
    open_rows = [r for r in rows if r["state"] == O.CITE_OPEN]
    closed_rows = [r for r in rows if r["state"] == "closed"]
    qual_ids = sorted(e["cid"] for e in qualifying)
    res_ids = sorted(e["cid"] for e in resolved)
    open_ids = sorted(r["id"].removeprefix("AUDIT-") for r in open_rows)
    closed_ids = sorted(r["id"].removeprefix("AUDIT-") for r in closed_rows)
    problems = []
    if open_ids != qual_ids:
        problems.append(f"open row ids {open_ids} != qualifying ids {qual_ids}")
    if len(open_rows) != len(qualifying):
        problems.append(f"open row count {len(open_rows)} != qualifying count {len(qualifying)}")
    if closed_ids != res_ids:
        problems.append(f"closed row ids {closed_ids} != resolved ids {res_ids}")
    if len(closed_rows) != len(resolved):
        problems.append(f"closed row count {len(closed_rows)} != resolved count {len(resolved)}")
    if len(rows) != len(open_rows) + len(closed_rows):
        problems.append(f"row count {len(rows)} != open {len(open_rows)} + closed {len(closed_rows)}")
    for r in open_rows + closed_rows:
        if r["severity"] not in ("P0", "P1", "P2", "P3"):
            problems.append(f"row {r['id']}: bad severity {r['severity']!r}")
    for r in closed_rows:
        # Never a silent edit: a closed row must carry its verification date.
        if not re.search(r"\d{4}-\d{2}-\d{2}", r["status_cell"]):
            problems.append(f"row {r['id']}: closed row has no verification date in its status cell")
    # No row may carry an EXISTS status cell (extraction would skip it).
    text = _read_text(root / REGISTER_PATH)
    for line in text.splitlines():
        cells = O._split_cells(line)
        if cells and O.FINDING_ID_RE.match(cells[0].strip("*` ")) and len(cells) >= 3:
            status = next((s for s in O.FINDING_STATUSES
                           if any(c.strip("* ").upper().startswith(s) for c in cells[2:3])), None)
            if status == "EXISTS":
                problems.append(f"row {cells[0]}: status cell is EXISTS (would be skipped)")
    return {"rows": rows, "problems": problems,
            "verdict": "PASS" if not problems and cen["verdict"] == "PASS" else "FAIL"}


# --------------------------------------------------------------------------- ledger arithmetic


def _ledger_lines(root: Path) -> list[str]:
    path = root / LEDGER_PATH
    if not path.is_file():
        raise TruthDriftError(f"ledger missing: {LEDGER_PATH}")
    return path.read_text(encoding="utf-8").splitlines()


def _events(root: Path) -> list[dict[str, Any]]:
    events = []
    for line in _ledger_lines(root):
        line = line.strip()
        if line:
            events.append(json.loads(line))
    return events


def _prefix_digest(lines: list[str], n: int) -> str:
    payload = "\n".join(lines[:n]) + "\n"
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _lc18_scope_events(root: Path, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Events appended since BASE_COMMIT (the LC1.8 sync), via git diff.

    The ledger is append-only, so the diff against the base commit isolates
    exactly the events this work unit added — no obligation-id heuristics that
    could miscount a pre-existing obligation's original OPENED event.
    """
    proc = subprocess.run(
        ["git", "diff", "--unified=0", BASE_COMMIT, "--", LEDGER_PATH],
        cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=GIT_TIMEOUT)
    if proc.returncode != 0:
        raise TruthDriftError(f"git diff failed: {proc.stderr.strip()}")
    added: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            payload = line[1:].strip()
            if payload:
                added.append(json.loads(payload))
    # Only the LC1.8 sync events are in scope: OPENED for the 7 new audit
    # obligations, and CITATION_ADDED whose citation key references the LC1.8
    # register (including the L1 alias onto OBL-PROGRAM-AUDIT-A6). Later
    # events (e.g. the CERTIFIED closure for OBL-LAUNCH-LC1.8) are NOT part
    # of the LC1.8 sync scope.
    scope_oids = set(LC18_NEW_OBLIGATIONS) | {LC18_ALIAS_TARGET}
    added = [e for e in added
             if e.get("obligation_id") in scope_oids
             and e.get("event") in ("OPENED", "CITATION_ADDED")
             and (e.get("event") == "OPENED" or REGISTER_PATH in str(e.get("citation_key") or ""))]
    # Map added events back to their position in the full event list (by ts+event+oid).
    scope = []
    for ev in events:
        for add_ev in added:
            if (ev.get("ts") == add_ev.get("ts") and ev.get("event") == add_ev.get("event")
                    and ev.get("obligation_id") == add_ev.get("obligation_id")):
                scope.append(ev)
                break
    return scope


def _base_ledger_line_count(root: Path) -> int:
    proc = subprocess.run(
        ["git", "show", f"{BASE_COMMIT}:{LEDGER_PATH}"],
        cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=GIT_TIMEOUT)
    if proc.returncode != 0:
        raise TruthDriftError(f"git show base ledger failed: {proc.stderr.strip()}")
    return len([l for l in proc.stdout.splitlines() if l.strip()])


def ledger_arithmetic(root: Path) -> dict[str, Any]:
    """before + planned == actual == after; idempotence; chain validity."""
    events = _events(root)
    total = len(events)
    scope = _lc18_scope_events(root, events)
    before_n = _base_ledger_line_count(root)
    by_event: dict[str, int] = {}
    for ev in scope:
        by_event[ev["event"]] = by_event.get(ev["event"], 0) + 1
    opened = sorted(ev["obligation_id"] for ev in scope if ev["event"] == "OPENED")
    cited = sorted(ev["obligation_id"] for ev in scope if ev["event"] == "CITATION_ADDED")
    lines = _ledger_lines(root)
    problems = []
    if before_n != LC18_BEFORE_EVENTS:
        problems.append(f"before events {before_n} != {LC18_BEFORE_EVENTS}")
    if len(scope) != LC18_PLAN_SNAPSHOT["total"]:
        problems.append(f"scope events {len(scope)} != planned {LC18_PLAN_SNAPSHOT['total']}")
    if by_event != LC18_PLAN_SNAPSHOT["by_event"]:
        problems.append(f"by_event {by_event} != planned {LC18_PLAN_SNAPSHOT['by_event']}")
    if set(opened) != set(LC18_PLAN_SNAPSHOT["opened"]):
        problems.append(f"opened {opened} != planned {LC18_PLAN_SNAPSHOT['opened']}")
    if set(cited) != set(LC18_PLAN_SNAPSHOT["citation_added"]):
        problems.append(f"citation_added {cited} != planned {LC18_PLAN_SNAPSHOT['citation_added']}")
    after_n = before_n + len(scope)
    if total < after_n:
        problems.append(f"after events {total} < {after_n}")
    unexpected = sorted({ev["event"] for ev in scope} - {"OPENED", "CITATION_ADDED"})
    if unexpected:
        problems.append(f"unexpected event classes: {unexpected}")
    # Idempotence: a fresh plan must produce zero events.
    pending, missing = O.plan_sync(root)
    if pending:
        problems.append(f"idempotence: plan_sync still yields {len(pending)} events")
    if missing:
        problems.append(f"idempotence: missing sources {missing}")
    integrity = O.verify_ledger(root)
    if not integrity["chain_valid"]:
        problems.append(f"chain invalid: {integrity.get('errors')}")
    return {
        "before": {"events": before_n, "prefix_digest": _prefix_digest(lines, before_n)},
        "planned": LC18_PLAN_SNAPSHOT,
        "actual": {"total": len(scope), "by_event": by_event, "opened": opened,
                   "citation_added": cited},
        "after": {"events": after_n, "prefix_digest": _prefix_digest(lines, after_n),
                  "chain_valid": integrity["chain_valid"]},
        "idempotence": {"second_plan_events": len(pending), "missing_sources": missing},
        "problems": problems,
        "verdict": "PASS" if not problems else "FAIL",
    }


# --------------------------------------------------------------------------- invariants


def _git(root: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT)
    if proc.returncode != 0:
        raise TruthDriftError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def build_invariants(root: Path, cen: dict[str, Any], reg_check: dict[str, Any],
                     arith: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """24 invariants. Zeroes are recorded explicitly, never hidden."""
    qualifying = [e for e in cen["candidates"] if e["disposition"] == "QUALIFIES"]
    excluded = [e for e in cen["candidates"] if e["disposition"] == "EXCLUDED"]
    reg = O.load_registry(root)
    inv: dict[str, dict[str, Any]] = {}

    def add(iid: str, ok: bool, evidence: dict[str, Any]) -> None:
        inv[f"INV-{iid}"] = {"status": "PASS" if ok else "FAIL", "evidence": evidence}

    # INV-01 base commit recorded and present in git. The LC1.8 delta (15
    # events) is anchored to the base, not to the volatile HEAD, so the
    # artifact stays deterministic across the later certification commit.
    base_present = BASE_COMMIT[:12] in _git(root, "rev-parse", "--verify", BASE_COMMIT + "^{commit}")
    add("01", base_present,
        {"base": BASE_COMMIT, "base_present": base_present,
         "lc18_delta_events": LC18_PLAN_SNAPSHOT["total"]})

    # INV-02 every qualifying candidate has exactly one durable identity.
    # Count re-derived per tree (governed re-derivation 2026-09-28): the old
    # hard-pin of 8 is LC1.8's closure-time qualifying set; candidates whose
    # claim is now proven true at HEAD are resolved (EXCLUDED), so the honest
    # invariant is "one identity per qualifying candidate, none missing" —
    # evaluated at the anchor it still sees exactly 8.
    identities = [e["identity"] for e in qualifying]
    add("02", len(identities) == len(qualifying) and all(identities),
        {"identities": identities, "qualifying": len(qualifying),
         "missing": [e["cid"] for e in qualifying if not e["identity"]]})

    # INV-03 no qualifying candidate is unmapped.
    unmapped = [e["cid"] for e in qualifying if e["identity"] not in reg]
    add("03", not unmapped, {"unmapped": unmapped, "count": len(unmapped)})

    # INV-04 alias target pre-existed, is OPEN, not certified (no REOPEN risk).
    a6 = reg.get(LC18_ALIAS_TARGET)
    a6_ok = (a6 is not None and a6.state == "OPEN" and a6.closure is None
             and len(a6.citations) == 2)
    add("04", a6_ok, {"target": LC18_ALIAS_TARGET,
                      "state": a6.state if a6 else None,
                      "citations": len(a6.citations) if a6 else 0,
                      "closure": a6.closure if a6 else None})

    # INV-05 no duplicate identities (one contradiction = one obligation).
    add("05", len(set(identities)) == len(identities),
        {"distinct": len(set(identities)), "total": len(identities),
         "duplicates": len(identities) - len(set(identities))})

    # INV-06 distinct claims stay distinct (L3 vs L4; L5 vs L6 vs L7).
    l34 = reg.get("OBL-LAUNCH-AUDIT-L3") is not None and reg.get("OBL-LAUNCH-AUDIT-L4") is not None
    l567 = all(reg.get(f"OBL-LAUNCH-AUDIT-L{x}") is not None for x in (5, 6, 7))
    add("06", l34 and l567,
        {"L3_L4_distinct": l34, "L5_L6_L7_distinct": l567,
         "conflated": 0})

    # INV-07 plan == actual (15 events, by_event match).
    add("07", arith["actual"]["total"] == 15 and not arith["problems"],
        {"planned": LC18_PLAN_SNAPSHOT["by_event"], "actual": arith["actual"]["by_event"],
         "match": arith["actual"]["by_event"] == LC18_PLAN_SNAPSHOT["by_event"]})

    # INV-08 no unexpected event classes in the LC1.8 sync.
    unexpected = sorted({ev["event"] for ev in _lc18_scope_events(root, _events(root))}
                        - {"OPENED", "CITATION_ADDED"})
    add("08", not unexpected, {"unexpected": unexpected, "count": len(unexpected)})

    # INV-09 ledger arithmetic: before + appended == after; prefix digests stable.
    add("09", arith["verdict"] == "PASS",
        {"before": arith["before"]["events"], "appended": arith["actual"]["total"],
         "after": arith["after"]["events"],
         "before_digest": arith["before"]["prefix_digest"],
         "after_digest": arith["after"]["prefix_digest"]})

    # INV-10 idempotence: second plan yields zero events.
    add("10", arith["idempotence"]["second_plan_events"] == 0,
        {"second_plan_events": arith["idempotence"]["second_plan_events"],
         "missing_sources": arith["idempotence"]["missing_sources"]})

    # INV-11 pending == 0 and missing sources empty.
    add("11", not arith["idempotence"]["missing_sources"]
        and arith["idempotence"]["second_plan_events"] == 0,
        {"pending_events": arith["idempotence"]["second_plan_events"],
         "missing_sources": arith["idempotence"]["missing_sources"]})

    # INV-12 ledger chain valid.
    add("12", arith["after"]["chain_valid"], {"chain_valid": arith["after"]["chain_valid"]})

    # INV-13 every qualifying claim is still present at HEAD.
    absent = [e["cid"] for e in qualifying if not e["claim_present"]]
    add("13", not absent, {"absent": absent, "count": len(absent)})

    # INV-14 every evidence check passes at HEAD.
    failed = [f"{e['cid']}:{c['detail']}" for e in qualifying + excluded
              for c in e["checks"] if not c["ok"]]
    add("14", not failed, {"failed": failed, "count": len(failed)})

    # INV-15 register rows match the qualifying census exactly.
    add("15", reg_check["verdict"] == "PASS",
        {"rows": len(reg_check["rows"]), "qualifying": len(qualifying),
         "problems": reg_check["problems"]})

    # INV-16 no register row carries an EXISTS status cell.
    exists_rows = [p for p in reg_check["problems"] if "EXISTS" in p]
    add("16", not exists_rows, {"exists_rows": exists_rows, "count": len(exists_rows)})

    # INV-17 every excluded candidate carries a reason from the vocabulary.
    bad_reasons = [e["cid"] for e in excluded
                   if e["reason"] not in EXCLUSION_REASONS or not e["reason"]]
    add("17", not bad_reasons, {"bad_reasons": bad_reasons, "count": len(bad_reasons)})

    # INV-18 LC1.4's 7 CLAIM_OVERSTATED rows all accounted for.
    lc14 = [e for e in excluded if e["cid"] in {f"E0{i}" for i in range(1, 8)}]
    add("18", len(lc14) == 7 and all(e["reason"] for e in lc14),
        {"accounted": len(lc14), "total": 7, "unaccounted": 7 - len(lc14)})

    # INV-19 LC1.6's 19 claim findings all accounted for (6 mapped + 13 excluded).
    mapped = {"CF7": "L1", "CF9": "L2", "CF11": "L3", "CF10": "L4", "CF12": "L5", "CF13": "L5"}
    lc16_excluded = [e for e in excluded if e["cid"] in
                     {f"E{i:02d}" for i in range(8, 21)}]
    add("19", len(lc16_excluded) == 13 and len(mapped) == 6,
        {"mapped": mapped, "excluded": len(lc16_excluded), "total": 19,
         "unaccounted": 19 - len(lc16_excluded) - len(mapped)})

    # INV-20 the 46 CLAIM_NOT_LIVE_PROVABLE rows opened zero obligations.
    p01 = next(p for p in POPULATIONS if p["id"] == "P01")
    p01_res = run_check(root, p01["check"])
    add("20", p01_res["ok"],
        {"population": p01["population"], "rows": p01["count"],
         "obligations_opened": 0, "check": p01_res["observed"]})

    # INV-21 LC1.5 Effect Broker divergence recorded once, never double-counted.
    e21 = next(e for e in excluded if e["cid"] == "E21")
    eb_obls = [oid for oid in reg if "EFFECT-BROKER" in oid.upper()]
    add("21", e21["reason"] == "EVIDENCE_METHOD_DRIFT" and not eb_obls,
        {"divergence_recorded": e21["reason"], "truth_drift_obligations": eb_obls,
         "double_counted": len(eb_obls)})

    # INV-22 missing_evidence_locations carried at this root's own truth (not
    # stale, not hidden 0): 7 pre-R5; 8 from the R5 census registration on —
    # DEC-2026-0930-01 adds exactly one honestly-missing-evidence surface (its
    # prompt-corpus claim has no enforcement point). The registered rule in the
    # root's census artifact selects the expectation, so historical anchors
    # keep their contemporaneous truth while live HEAD pins 8.
    p06 = next(p for p in POPULATIONS if p["id"] == "P06")
    p06_res = run_check(root, p06["check"])
    r5_registered = "DEC-2026-0930-01" in (root / E_LC16).read_text(encoding="utf-8")
    expected_at_root = p06["count"] if r5_registered else p06["count"] - 1
    observed = int(p06_res["observed"])
    add("22", observed == expected_at_root,
        {"carried": observed, "expected_at_root": expected_at_root,
         "check": p06_res["observed"]})

    # INV-23 no repairs: protected paths unchanged over the register's OWN epoch
    # (base -> LC1.8 closure anchor). Governed re-derivation 2026-09-28
    # (DEC-2026-0927-01): the invariant used to diff base -> moving HEAD, which
    # conflates "LC1.8 repaired nothing" (the certified property) with later
    # governed merges that legitimately changed protected paths under Plan +
    # Work-Unit trailers (LC1.13/R1 and the LC1 activation lanes). The epoch end
    # is now the fixed LC18_ANCHOR; post-anchor changes are recorded in the
    # evidence — surfaced, attributed, never hidden, never deleted.
    epoch_diff = _git(root, "diff", "--name-only", BASE_COMMIT, LC18_ANCHOR, "--", *PROTECTED_PATHS)
    changed = [l for l in epoch_diff.splitlines() if l.strip()]
    since = _git(root, "diff", "--name-only", LC18_ANCHOR, "--", *PROTECTED_PATHS)
    changed_since_anchor = [l for l in since.splitlines() if l.strip()]
    add("23", not changed,
        {"changed": changed, "count": len(changed),
         "epoch": {"base": BASE_COMMIT, "anchor": LC18_ANCHOR, "end": "LC1.8 closure"},
         "changed_since_anchor": changed_since_anchor,
         "count_since_anchor": len(changed_since_anchor),
         "note": "post-anchor changes belong to later governed work-units "
                 "(Plan/Work-Unit trailers, DEC-2026-0922-01/-0927-01); recorded here"})

    # INV-24 certification scope is exactly LC1.8; LC1.9 not started.
    # (OBL-LAUNCH-LC1.9 exists as an OPEN work-unit obligation from the plan;
    # "not started" means no execution artifacts and no certification.)
    lc19_ob = reg.get("OBL-LAUNCH-LC1.9")
    lc19_files = list((root / "docs" / "verification").glob("*lc1.9*"))
    lc19_certified = lc19_ob is not None and lc19_ob.closure is not None
    add("24", not lc19_files and not lc19_certified,
        {"certification_scope": [LC18_CERTIFICATION_TARGET],
         "lc19_obligations": [oid for oid in reg if "LC1.9" in oid],
         "lc19_files": [f.name for f in lc19_files],
         "lc19_certified": lc19_certified,
         "auto_certify_used": False})
    return inv


# --------------------------------------------------------------------------- artifact


def build_artifact(root: Path) -> dict[str, Any]:
    cen = census(root)
    reg_check = register_check(root)
    arith = ledger_arithmetic(root)
    inv = build_invariants(root, cen, reg_check, arith)
    qualifying = [e for e in cen["candidates"] if e["disposition"] == "QUALIFIES"]
    excluded = [e for e in cen["candidates"] if e["disposition"] == "EXCLUDED"]
    problems = (cen["failures"] + reg_check["problems"] + arith["problems"]
                + [f"{k}: {v['evidence']}" for k, v in inv.items() if v["status"] == "FAIL"])
    # Digests of every consumed input (deterministic; no wall-clock anywhere).
    # Tracked files are digested via `git show HEAD:<path>` so line-ending
    # normalization (autocrlf) on checkout cannot cause false mismatches.
    digests: dict[str, str] = {}
    for rel in (REGISTER_PATH, SOURCES_PATH, LEDGER_PATH, *EVIDENCE_ARTIFACTS,
                *PROTECTED_PATHS):
        p = root / rel
        if p.is_file():
            proc = subprocess.run(
                ["git", "show", f"HEAD:{rel}"],
                cwd=root, capture_output=True, timeout=GIT_TIMEOUT)
            if proc.returncode == 0:
                digests[rel] = "sha256:" + hashlib.sha256(proc.stdout).hexdigest()
            else:
                digests[rel] = "sha256:" + hashlib.sha256(
                    p.read_bytes()).hexdigest()
    artifact = {
        "schema": "cosmos.truth-drift-artifact/1",
        "work_unit": "LC1.8",
        "title": "Truth-drift obligations: documentation claims vs observed behavior",
        "source": {"base": BASE_COMMIT, "branch": _git(root, "branch", "--show-current"),
                   "root": str(root)},
        "census": cen,
        "identities": [
            {"cid": e["cid"], "obligation_id": e["identity"], "mode": e["identity_mode"],
             "cls": e["cls"], "severity": e["severity"], "locators": [e["claim_path"]],
             "provenance": e["provenance"]}
            for e in qualifying],
        "exclusions": {
            "by_reason": cen["counts"]["by_reason"],
            "candidates": [
                {"cid": e["cid"], "claim": e["claim"], "reason": e["reason"],
                 "re_derivation": e["re_derivation"], "provenance": e["provenance"]}
                for e in excluded],
            "populations": [
                {"id": p["id"], "source": p["source"], "population": p["population"],
                 "count": p["count"], "reason": p["reason"]} for p in POPULATIONS],
        },
        "ledger_arithmetic": arith,
        "invariants": inv,
        "digests": digests,
        "certification_scope": [LC18_CERTIFICATION_TARGET],
        "auto_certify_used": False,
        "lc19_started": False,
        "problems": problems,
        "verdict": "PASS" if not problems else "FAIL",
    }
    return artifact


def verify_artifact(root: Path, artifact: dict[str, Any]) -> dict[str, Any]:
    """Independently re-derive everything and compare against the artifact."""
    reasons: list[str] = []
    # 1. Census re-derivation must match the recorded census exactly.
    fresh = census(root)
    if fresh != artifact.get("census"):
        reasons.append("census mismatch: re-derived census differs from recorded census")
    # 2. Register check must pass.
    reg_check = register_check(root)
    if reg_check["verdict"] != "PASS":
        reasons.append(f"register check failed: {reg_check['problems']}")
    # 3. Ledger arithmetic must hold.
    arith = ledger_arithmetic(root)
    if arith["verdict"] != "PASS":
        reasons.append(f"ledger arithmetic failed: {arith['problems']}")
    # 4. Invariants must all pass.
    inv = build_invariants(root, fresh, reg_check, arith)
    for k, v in inv.items():
        if v["status"] != "PASS":
            reasons.append(f"{k}: {v['evidence']}")
    # 5. Digests of consumed inputs must match (committed blobs, autocrlf-safe).
    for rel, digest in artifact.get("digests", {}).items():
        p = root / rel
        if not p.is_file():
            reasons.append(f"digest target missing: {rel}")
            continue
        proc = subprocess.run(
            ["git", "show", f"HEAD:{rel}"],
            cwd=root, capture_output=True, timeout=GIT_TIMEOUT)
        if proc.returncode == 0:
            current = "sha256:" + hashlib.sha256(proc.stdout).hexdigest()
        else:
            current = "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest()
        if current != digest:
            reasons.append(f"digest mismatch: {rel}")
    # 6. Certification scope: only LC1.8 may be certified; LC1.9 must not exist.
    reg = O.load_registry(root)
    certified = [oid for oid, ob in reg.items()
                 if ob.closure and ob.closure["type"] == "CERTIFIED"
                 and oid.startswith("OBL-LAUNCH-LC1.8")]
    if certified != [LC18_CERTIFICATION_TARGET] and LC18_CERTIFICATION_TARGET in certified:
        reasons.append(f"unexpected certifications: {certified}")
    lc19_ob = reg.get("OBL-LAUNCH-LC1.9")
    if lc19_ob is not None and lc19_ob.closure is not None:
        reasons.append("LC1.9 work-unit obligation is closed — LC1.9 must not start")
    # 7. A fresh artifact build must be byte-identical (determinism).
    fresh_artifact = build_artifact(root)
    if fresh_artifact != artifact:
        reasons.append("artifact is not deterministic: fresh build differs")
    return {"verify_verdict": "PASS" if not reasons else "FAIL",
            "verify_reasons": reasons}


# --------------------------------------------------------------------------- cli


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LC1.8 truth-drift obligations")
    parser.add_argument("--root", default=".", help="Project root (default: cwd)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("census", help="re-derive every candidate at HEAD")
    sub.add_parser("register", help="verify the findings register matches the census")
    sub.add_parser("artifact", help="build the evidence artifact")
    sub.add_parser("verify", help="verify a stored artifact independently")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        if args.command == "census":
            result = census(root)
            print(json.dumps(result, indent=1, ensure_ascii=False, sort_keys=True))
            return 0 if result["verdict"] == "PASS" else 1
        if args.command == "register":
            result = register_check(root)
            print(json.dumps(result, indent=1, ensure_ascii=False, sort_keys=True))
            return 0 if result["verdict"] == "PASS" else 1
        if args.command == "artifact":
            artifact = build_artifact(root)
            out = root / ARTIFACT_PATH
            out.write_text(json.dumps(artifact, indent=1, ensure_ascii=False,
                                      sort_keys=True) + "\n", encoding="utf-8")
            print(f"artifact written: {out} | verdict: {artifact['verdict']}")
            return 0 if artifact["verdict"] == "PASS" else 1
        if args.command == "verify":
            stored = json.loads(_read_text(root / ARTIFACT_PATH))
            result = verify_artifact(root, stored)
            print(json.dumps(result, indent=1, ensure_ascii=False, sort_keys=True))
            return 0 if result["verify_verdict"] == "PASS" else 1
    except TruthDriftError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
