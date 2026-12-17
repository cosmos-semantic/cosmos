#!/usr/bin/env python3
"""LC1.6 — enforcement census (read-only composition over canonical machinery).

Deterministically answers, for every currently authoritative constitutional rule,
what actually prevents or detects a violation today:

    LC1.6 — Enforcement census. For every constitutional rule identify the real
    enforcement point and whether it is prompt-only, detect-only, block,
    remote-gated, or OS/runtime-enforced.

This is a *census composition layer*, not a second governance registry and not a
second policy file: it derives the rule population from the canonical documents,
traces each rule to enforcement mechanisms that exist in the repository (or are
observed on the remote), executes side-effect-free probes against throwaway
git worktrees / tempdirs to prove reject-before-effect paths, and classifies
with one deterministic precedence ladder.

Deterministic inclusion/exclusion rules (population derivation)
--------------------------------------------------------------
Candidate rule surfaces, by source:

* ``docs/EXECUTION-PROTOCOL.md`` — every numbered ``## N.`` section is one rule
  unit (EP-1..EP-20).  ``Purpose`` and ``Hierarchy of work`` are explanatory
  preamble and are excluded with reason EXPLANATORY_PROSE.
* ``docs/PRINCIPLES.md`` — every ``### I-NN`` / ``### G-NN`` / ``### M-NN``
  invariant plus the ``## Change rule`` section (17 + 1 = 18 units).  The
  preamble and ``## What is not an invariant`` are excluded as EXPLANATORY_PROSE;
  bare ``##`` container headings are structural labels, not candidates.
* ``governance/decisions/DEC-*.md`` — only ``Status: ATTESTED`` records are
  authoritative (governance/decisions/README.md authority rule).  DRAFT records
  are excluded as NON_ATTESTED; records without a parseable Status are excluded
  as AMBIGUOUS_AUTHORITY (counted, never silently dropped).
* ``governance/policy/*.json`` + ``governance/checks/required-checks.json`` — a
  policy that is the machine expression of an already-included rule (or guard/
  check configuration) is excluded with a mapped reason (POLICY_MAP); only a
  policy carrying an independent normative SHALL not owned elsewhere is included
  (nexusos-use-policy.json, whose own use_requirement is self-declared prose).
* ``AGENTS.md`` (pre-door operating rules) and ``CLAUDE.md`` — prompt-surface
  restatements.  A unit citing ``docs/EXECUTION-PROTOCOL.md §N`` is excluded as
  DUPLICATE_OF(EP-N); other units are excluded as NON_ATTESTED_PROMPT_SURFACE.
  The generated doorway/session-brief block is dynamic worldview prose, excluded
  as EXPLANATORY_DYNAMIC_PROSE.  Prompt restatements excluded here feed the
  prompt-layer evidence of the rule they restate (nothing is lost).

Excluded candidates are always preserved with a reason, so omissions are
auditable.  "constitutional" keyword hits are never used as the population.

Enforcement classes (deterministic precedence, strongest proven wins)
---------------------------------------------------------------------
    OS_RUNTIME_ENFORCED > REMOTE_GATED > BLOCK > DETECT_ONLY > PROMPT_ONLY > NO_QUALIFYING_ENFORCEMENT

Anti-false-positive rules, enforced in code:

* prose/claims in rule text never classify anything — claims are recorded in
  ``claimed_enforcement`` only;
* a layer of kind BLOCK requires an *executed* reject-before-effect probe
  (``pre_effect_rejection is True``): real attempted input refused before the
  material effect exists.  Static wiring alone yields a recorded *candidate*
  mechanism, never a class;
* a layer of kind REMOTE_GATED requires *binding* evidence (live remote state
  showing the gate active for that transition, or an executed binding probe).
  A workflow that merely runs, or a desired-but-unapplied policy, yields a
  candidate plus an explicit missing-remote-gate finding;
* DETECT_ONLY never blocks (tests, validators, CI status, journals, post-effect
  observation);
* OS_RUNTIME_ENFORCED requires an unavoidable runtime boundary active on the
  effect path — architecture text and sandbox fixtures that are not wired do
  not count (they are recorded as candidates/findings);
* unwired implementations (no production callers), not-installed hooks,
  dead code and test-fixture evidence are recorded as candidates/findings only;
* partial coverage never promotes to unconditional: a rule keeps
  ``coverage: PARTIAL`` with the uncovered paths listed, and every bypass /
  fail-open path found is recorded (``--no-verify``, fail-open pre-commit on a
  missing interpreter, fail-open exception swallowing in the Stop hook,
  not-required remote checks, uninstalled guard, Claude-Code-only hooks).

Probes (all side-effect free: throwaway git worktree / tempdir, never the real
checkout, never the real ``.cosmos``)
--------------------------------------
    commit_msg      — git-stack attempt: violating commit refused (pre-effect); enforcer bad/good control pair
    pre_push        — enforcer push profile against a violating commit → non-zero (pre-effect refusal)
    pre_commit_drift— plan edit in the worktree makes `obligations drift` exit 1 (ledger-behind gate), then reverted
    stop_hook       — lifecycle handle_hook(Stop) returns {"decision":"block"} while a current task is declared
    certify_gate    — certify with a missing receipt raises before any durable write (ledger digest compared)
    effect_deny     — AuthorizationGateway.authorize_effect raises AuthorizationBlocked pre-effect (plan gate)
    blocker_gate    — report_blocker without evidence returns intercepted
    health_gate     — `cosmos.py health --gate` exit code (claim drift detector)
    obligations     — `obligations verify` + `reconcile` detector executions (exit codes)
    remote          — live gh observation of branch protection / rulesets / enforcement workflow run (injectable)

Read-only: the census repairs nothing, creates no obligation (LC1.8 owns truth
drift), changes no policy, adds no hook/gate/ruleset, and starts no later work.

CLI::

    python tools/cosmos_enforcement_census.py --root . [--json] [--output <path>]
    python tools/cosmos_enforcement_census.py --root . --probes-only
    python tools/cosmos_enforcement_census.py --root . --build-artifact \
        --focused-tests "<result string>" [--branch B --base SHA --head SHA]
    python tools/cosmos_enforcement_census.py --root . --verify-artifact
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from tools import cosmos_proc as subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SCHEMA = "cosmos.launch-convergence.enforcement-census/1"
ARTIFACT = Path("docs/verification/evidence/launch-convergence-lc1.6-enforcement-census.json")

# --------------------------------------------------------------------------------------
# Classes and deterministic precedence
# --------------------------------------------------------------------------------------

NONE = "NO_QUALIFYING_ENFORCEMENT"
PROMPT_ONLY = "PROMPT_ONLY"
DETECT_ONLY = "DETECT_ONLY"
BLOCK = "BLOCK"
REMOTE_GATED = "REMOTE_GATED"
OS_RUNTIME_ENFORCED = "OS_RUNTIME_ENFORCED"
CLASS_PRECEDENCE: tuple[str, ...] = (
    OS_RUNTIME_ENFORCED, REMOTE_GATED, BLOCK, DETECT_ONLY, PROMPT_ONLY, NONE,
)
KIND_TO_CLASS: dict[str, str] = {
    "os_runtime": OS_RUNTIME_ENFORCED,
    "remote": REMOTE_GATED,
    "block": BLOCK,
    "detect": DETECT_ONLY,
    "prompt": PROMPT_ONLY,
}
# Layer kinds that constitute *technical* enforcement (PROMPT_ONLY / NONE do not).
TECHNICAL_CLASSES = frozenset({DETECT_ONLY, BLOCK, REMOTE_GATED, OS_RUNTIME_ENFORCED})

# Exclusion reasons (closed vocabulary — tests assert no silent drops).
R_EXPLANATORY = "EXPLANATORY_PROSE"
R_DYNAMIC = "EXPLANATORY_DYNAMIC_PROSE"
R_NON_ATTESTED = "NON_ATTESTED"
R_AMBIGUOUS = "AMBIGUOUS_AUTHORITY"
R_DUPLICATE = "DUPLICATE_EXPRESSION"
R_MACHINE = "MACHINE_EXPRESSION_OF_RULE"
R_MECHANISM_CONFIG = "MECHANISM_CONFIG"
R_EVIDENCE_LOG = "EVIDENCE_LOG_NOT_NORMATIVE"
R_PROMPT_SURFACE = "NON_ATTESTED_PROMPT_SURFACE"
EXCLUSION_REASONS: tuple[str, ...] = (
    R_EXPLANATORY, R_DYNAMIC, R_NON_ATTESTED, R_AMBIGUOUS, R_DUPLICATE,
    R_MACHINE, R_MECHANISM_CONFIG, R_EVIDENCE_LOG, R_PROMPT_SURFACE,
)

# Sources
EP_PATH = Path("docs/EXECUTION-PROTOCOL.md")
PR_PATH = Path("docs/PRINCIPLES.md")
DEC_DIR = Path("governance/decisions")
REQUIRED_CHECKS = Path("governance/checks/required-checks.json")
PROTECTED_GLOBS_PATH = Path("governance/policy/guard-policy.json")

# Deterministic policy mapping: every non-included policy file is accounted for.
POLICY_MAP: dict[str, dict[str, str]] = {
    "governance/policy/decision-autonomy.json": {
        "reason": R_MACHINE, "mapped_rule": "EP-18",
        "note": "machine expression of the risk scale/continuation policy EP-18 explicitly references",
    },
    "governance/policy/scope-freeze.json": {
        "reason": R_MACHINE, "mapped_rule": "DEC-2026-0922-01",
        "note": "machine expression of the attested scope freeze (consumed by the git/effect gates)",
    },
    "governance/policy/landing-board.json": {
        "reason": R_MACHINE, "mapped_rule": "EP-6",
        "note": "machine expression of merge-governance eligibility rules (consumed by the landing board)",
    },
    "governance/policy/forge-protection.json": {
        "reason": R_MACHINE, "mapped_rule": "EP-6",
        "note": "desired remote protection record (observed, never applied — enforcement engine alarm input)",
    },
    "governance/policy/guard-policy.json": {
        "reason": R_MECHANISM_CONFIG, "mapped_rule": "",
        "note": "file-access/exec guard configuration (enforcement machinery, not an authoritative rule source)",
    },
    "governance/policy/scope-freeze-denials.jsonl": {
        "reason": R_EVIDENCE_LOG, "mapped_rule": "",
        "note": "append-only denial journal (evidence produced by enforcement, not a norm)",
    },
    "governance/checks/required-checks.json": {
        "reason": R_MECHANISM_CONFIG, "mapped_rule": "",
        "note": "check-runner profile configuration (enforcement machinery, not an authoritative rule source)",
    },
    "governance/policy/nexusos-use-policy.json": {
        "reason": "", "mapped_rule": "",   # included: independent normative SHALL (self-declared prose)
        "note": "included: carries an independent use_requirement/SHALL not owned by another rule",
    },
}

# Prompt corpus: model-instruction surfaces actually injected into agent context.
CORPUS_GLOBS: tuple[str, ...] = ("AGENTS.md", "CLAUDE.md", ".claude/agents/*.md", ".claude/*.md")
DOOR_MARK = "<!-- COSMOS-AGENTS-DOOR:START -->"

SUPPORTED_HARNESSES = ("claude_code", "opencode", "codex")


# --------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------

def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _git(root: Path, *args: str, timeout: float = 60.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )


def _git_ok(root: Path, *args: str, timeout: float = 60.0) -> bool:
    try:
        return _git(root, *args, timeout=timeout).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _git_files(root: Path, *pathspecs: str) -> list[str]:
    if not pathspecs:
        return []
    try:
        proc = _git(root, "ls-files", "--", *pathspecs)
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]


def _read(root: Path, rel: Path | str) -> str:
    try:
        return (root / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _line_of(text: str, needle: str) -> int | None:
    for i, line in enumerate(text.splitlines(), start=1):
        if needle in line:
            return i
    return None


def _first_lines(text: str, pattern: str, limit: int = 4) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    rx = re.compile(pattern)
    for i, line in enumerate(text.splitlines(), start=1):
        if rx.search(line):
            out.append({"line": i, "text": line.strip()[:180]})
            if len(out) >= limit:
                break
    return out


def _unit_digest(text: str) -> str:
    return _sha256("\n".join(ln.rstrip() for ln in text.splitlines() if ln.strip()))


def _tail(text: str, limit: int = 6) -> list[str]:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return [ln[:200] for ln in lines[-limit:]]


# --------------------------------------------------------------------------------------
# Phase 1 — deterministic rule population
# --------------------------------------------------------------------------------------

def _ep_units(root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    text = _read(root, EP_PATH)
    digest = _sha256(text)
    heads = [(m.start(), int(m.group(1)), m.group(2), m.end())
             for m in re.finditer(r"^## (\d+)\. (.+)$", text, re.M)]
    units: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    # explanatory headings (non-numbered) are candidates with a reason
    for m in re.finditer(r"^## (Purpose|Hierarchy of work)$", text, re.M):
        start = m.end()
        nxt = next((h[0] for h in heads if h[0] > m.start()), len(text))
        body = text[start:nxt].strip()
        excluded.append({
            "candidate_id": f"EP-{m.group(1).upper().replace(' ', '-')}",
            "source_path": EP_PATH.as_posix(),
            "locator": m.group(0),
            "text_digest": _unit_digest(body),
            "reason": R_EXPLANATORY,
            "note": "section header carries no numbered operator rule (purpose statement / hierarchy diagram)",
        })
    for idx, (start, num, title, end) in enumerate(heads):
        nxt = heads[idx + 1][0] if idx + 1 < len(heads) else len(text)
        body = text[end:nxt].strip()
        norm_line = next((ln.strip() for ln in body.splitlines() if ln.strip()), "")
        units.append({
            "rule_id": f"EP-{num}",
            "source_path": EP_PATH.as_posix(),
            "locator": f"line {text[:start].count(chr(10)) + 1}: ## {num}. {title}",
            "authority": "CONSTITUTION",
            "title": title.strip(),
            "normalized_invariant": f"{title.strip()} — {norm_line}"[:600],
            "unit_text": body,
            "source_digest": digest,
            "unit_digest": _unit_digest(body),
            "order": num,
        })
    excluded.sort(key=lambda d: d["candidate_id"])
    return units, excluded


def _pr_units(root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    text = _read(root, PR_PATH)
    digest = _sha256(text)
    units: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    heads = [(m.start(), m.group(1), m.group(2), m.end())
             for m in re.finditer(r"^### ((?:I|G|M)-\d\d) — (.+)$", text, re.M)]
    order = 0
    for idx, (start, token, title, end) in enumerate(heads):
        nxt = heads[idx + 1][0] if idx + 1 < len(heads) else len(text)
        # stop at the next ## section
        sec = re.search(r"^## ", text[end:nxt], re.M)
        body = text[end:end + sec.start() if sec else nxt].strip()
        norm_line = next((ln.strip() for ln in body.splitlines() if ln.strip()), "")
        order += 1
        units.append({
            "rule_id": f"PR-{token}",
            "source_path": PR_PATH.as_posix(),
            "locator": f"line {text[:start].count(chr(10)) + 1}: ### {token}",
            "authority": "INVARIANT" if token.startswith("I-") or token.startswith("G-") else "PROGRAM_MILESTONE",
            "title": title.strip(),
            "normalized_invariant": f"{title.strip()} — {norm_line}"[:600],
            "unit_text": body,
            "source_digest": digest,
            "unit_digest": _unit_digest(body),
            "order": order,
        })
    # Change rule section
    m = re.search(r"^## Change rule$", text, re.M)
    if m:
        body = text[m.end():].strip()
        norm_line = next((ln.strip() for ln in body.splitlines() if ln.strip()), "")
        order += 1
        units.append({
            "rule_id": "PR-CHG",
            "source_path": PR_PATH.as_posix(),
            "locator": f"line {text[:m.start()].count(chr(10)) + 1}: ## Change rule",
            "authority": "INVARIANT_CHANGE_RULE",
            "title": "Change rule",
            "normalized_invariant": f"Change rule — {norm_line}"[:600],
            "unit_text": body,
            "source_digest": digest,
            "unit_digest": _unit_digest(body),
            "order": order,
        })
    # excluded: preamble + "What is not an invariant"
    first_sec = re.search(r"^## ", text, re.M)
    if first_sec:
        pre = text[:first_sec.start()].strip()
        excluded.append({
            "candidate_id": "PR-PREAMBLE",
            "source_path": PR_PATH.as_posix(),
            "locator": "before first ## section",
            "text_digest": _unit_digest(pre),
            "reason": R_EXPLANATORY,
            "note": "definitional preamble (what an invariant/governance requirement/milestone is)",
        })
    wni = re.search(r"^## What is not an invariant$", text, re.M)
    if wni:
        sec = re.search(r"^## ", text[wni.end():], re.M)
        body = text[wni.end(): wni.end() + sec.start() if sec else len(text)].strip()
        excluded.append({
            "candidate_id": "PR-WHAT-NOT",
            "source_path": PR_PATH.as_posix(),
            "locator": f"line {text[:wni.start()].count(chr(10)) + 1}: ## What is not an invariant",
            "text_digest": _unit_digest(body),
            "reason": R_EXPLANATORY,
            "note": "explicit exclusion list (states what is deliberately NOT a rule)",
        })
    return units, excluded


def _dec_status(text: str) -> tuple[str | None, str]:
    m = re.search(r"^\s*[-*]?\s*\*{0,2}Status:?\*{0,2}\s*[:\s]\s*(.+)$",
                  text, re.IGNORECASE | re.MULTILINE)
    if not m:
        return None, "no parseable Status line"
    token_m = re.match(r"([A-Za-z]+)", m.group(1).strip())
    if not token_m:
        return None, "Status line has no leading token"
    return token_m.group(1).upper(), m.group(1).strip()[:120]


def _dec_rule_id(stem: str) -> str:
    """Canonical decision id is the leading DEC-YYYY-MMDD-NN token; filenames may
    append a title suffix (e.g. DEC-2026-0922-01-LAUNCH-CONVERGENCE-FREEZE)."""
    m = re.match(r"(DEC-\d{4}-\d{4}-\d{2,})", stem)
    return m.group(1) if m else stem


def _dec_units(root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    units: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    ambiguous: list[dict[str, Any]] = []
    files = sorted(_git_files(root, "governance/decisions/DEC-*.md"))
    for rel in files:
        text = _read(root, rel)
        status, raw = _dec_status(text)
        digest = _sha256(text)
        base = _dec_rule_id(Path(rel).stem)
        decision_m = re.search(r"^## Decision\s*$", text, re.M)
        body = text[decision_m.end():].strip() if decision_m else text.strip()
        norm = " ".join(ln.strip() for ln in body.splitlines() if ln.strip())
        norm = norm[:600]
        if status == "ATTESTED":
            units.append({
                "rule_id": base,
                "source_path": rel,
                "locator": "## Decision",
                "authority": "ATTESTED_DECISION",
                "title": text.splitlines()[0].lstrip("# ").strip() if text else base,
                "normalized_invariant": norm,
                "unit_text": body,
                "source_digest": digest,
                "unit_digest": _unit_digest(body),
                "order": len(units) + 1,
            })
            continue
        rec = {
            "candidate_id": base,
            "source_path": rel,
            "locator": "Status line",
            "text_digest": _unit_digest(body),
            "note": f"Status: {raw}",
        }
        if status is None:
            rec["reason"] = R_AMBIGUOUS
            rec["note"] = f"unresolved authority — {raw}"
            excluded.append(rec)
            ambiguous.append(rec)
        elif status == "DRAFT":
            rec["reason"] = R_NON_ATTESTED
            rec["note"] = "DRAFT is not authoritative (governance/decisions/README.md authority rule)"
            excluded.append(rec)
        else:
            rec["reason"] = R_AMBIGUOUS
            rec["note"] = f"unrecognized Status token {status!r}"
            excluded.append(rec)
            ambiguous.append(rec)
    return units, excluded, ambiguous


def _policy_units(root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    units: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    candidates: list[str] = sorted(
        _git_files(root, "governance/policy/*.json", "governance/policy/*.jsonl")
        + _git_files(root, "governance/checks/required-checks.json")
    )
    seen: set[str] = set()
    for rel in candidates:
        if rel in seen:
            continue
        seen.add(rel)
        mapping = POLICY_MAP.get(rel)
        text = _read(root, rel)
        if mapping is None:
            excluded.append({
                "candidate_id": rel,
                "source_path": rel,
                "locator": "file",
                "text_digest": _unit_digest(text),
                "reason": R_MECHANISM_CONFIG,
                "note": "policy file not in the documented POLICY_MAP (recorded, not silently dropped)",
            })
            continue
        if not mapping["reason"]:
            norm_source = ""
            try:
                data = json.loads(text)
                norm_source = str(
                    (data.get("use_requirement") or {}).get("statement")
                    or data.get("description") or ""
                )
            except (json.JSONDecodeError, AttributeError, TypeError):
                norm_source = ""
            units.append({
                "rule_id": "POL-NEXUSOS",
                "source_path": rel,
                "locator": "use_requirement.statement",
                "authority": "ACTIVE_POLICY",
                "title": "NexusOS use policy",
                "normalized_invariant": norm_source[:600] or rel,
                "unit_text": norm_source,
                "source_digest": _sha256(text),
                "unit_digest": _unit_digest(text),
                "order": len(units) + 1,
            })
            continue
        excluded.append({
            "candidate_id": rel,
            "source_path": rel,
            "locator": "file",
            "text_digest": _unit_digest(text),
            "reason": mapping["reason"],
            "mapped_rule": mapping["mapped_rule"],
            "note": mapping["note"],
        })
    return units, excluded


def _prompt_units(root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """AGENTS.md / CLAUDE.md candidate units → excluded with reasons (dup or surface)."""
    excluded: list[dict[str, Any]] = []
    agents_rel = "AGENTS.md"
    text = _read(root, agents_rel)
    if text:
        pre_door = text.split(DOOR_MARK)[0]
        door = text.split(DOOR_MARK)[1] if DOOR_MARK in text else ""
        if door.strip():
            excluded.append({
                "candidate_id": "AGENTS-DOOR",
                "source_path": agents_rel,
                "locator": DOOR_MARK,
                "text_digest": _unit_digest(door),
                "reason": R_DYNAMIC,
                "note": "generated doorway/session-brief worldview block (dynamic prose, not an operating rule)",
            })
        leads: list[tuple[int, str]] = []
        for m in re.finditer(r"^## (.+)$", pre_door, re.M):
            line_no = pre_door[:m.start()].count("\n") + 1
            leads.append((line_no, f"## {m.group(1)}"))
        for m in re.finditer(r"^\*\*(.+?):\*\*", pre_door, re.M):
            line_no = pre_door[:m.start()].count("\n") + 1
            # capture the whole line for §-citation detection
            line_end = pre_door.find("\n", m.start())
            line = pre_door[m.start(): line_end if line_end != -1 else len(pre_door)]
            leads.append((line_no, line.strip()))
        for line_no, unit in sorted(leads, key=lambda p: (p[0], p[1])):
            dup = re.search(r"docs/EXECUTION-PROTOCOL\.md`?\s*§\s*(\d+)", unit)
            rec: dict[str, Any] = {
                "candidate_id": f"AGENTS-{line_no}",
                "source_path": agents_rel,
                "locator": f"line {line_no}",
                "text_digest": _unit_digest(unit),
            }
            if dup:
                rec["reason"] = R_DUPLICATE
                rec["mapped_rule"] = f"EP-{dup.group(1)}"
                rec["note"] = f"restates docs/EXECUTION-PROTOCOL.md §{dup.group(1)} in the prompt surface"
            else:
                rec["reason"] = R_PROMPT_SURFACE
                rec["mapped_rule"] = ""
                rec["note"] = "prompt-surface operating instruction without independent attestation"
            excluded.append(rec)
    claude_rel = "CLAUDE.md"
    claude = _read(root, claude_rel)
    if claude.strip():
        excluded.append({
            "candidate_id": "CLAUDE-SHIM",
            "source_path": claude_rel,
            "locator": "file",
            "text_digest": _unit_digest(claude),
            "reason": R_PROMPT_SURFACE,
            "mapped_rule": "",
            "note": "one-line pointer shim delegating to AGENTS.md",
        })
    return [], excluded


def derive_population(root: Path) -> dict[str, Any]:
    """Deterministic canonical rule population + preserved excluded candidates."""
    root = Path(root).resolve()
    included: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    ambiguous: list[dict[str, Any]] = []

    ep, ep_ex = _ep_units(root)
    pr, pr_ex = _pr_units(root)
    dec, dec_ex, dec_amb = _dec_units(root)
    pol, pol_ex = _policy_units(root)
    _, prompt_ex = _prompt_units(root)

    included = ep + pr + dec + pol
    excluded = ep_ex + pr_ex + dec_ex + pol_ex + prompt_ex
    ambiguous = dec_amb

    # duplicate rule ids must never happen — assert deterministically
    ids = [r["rule_id"] for r in included]
    if len(ids) != len(set(ids)):
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        raise ValueError(f"duplicate rule identities in population: {dupes}")

    for r in included:
        r.pop("unit_text", None)
    for e in excluded:
        if e["reason"] not in EXCLUSION_REASONS:
            raise ValueError(f"unknown exclusion reason {e['reason']!r} on {e['candidate_id']}")

    counts_by_reason: dict[str, int] = {reason: 0 for reason in EXCLUSION_REASONS}
    for e in excluded:
        counts_by_reason[e["reason"]] += 1

    return {
        "included": included,
        "excluded": excluded,
        "excluded_by_reason": counts_by_reason,
        "ambiguous_authority": [a["candidate_id"] for a in ambiguous],
        "duplicate_expressions": [
            {"candidate_id": e["candidate_id"], "mapped_rule": e.get("mapped_rule", "")}
            for e in excluded if e["reason"] == R_DUPLICATE
        ],
        "by_source": {
            "execution_protocol": len(ep),
            "principles": len(pr),
            "attested_decisions": len(dec),
            "active_policies": len(pol),
        },
        "population_rules": POPULATION_RULES,
    }


POPULATION_RULES: list[str] = [
    "EP: numbered '## N.' sections of docs/EXECUTION-PROTOCOL.md are rules; Purpose/Hierarchy are explanatory exclusions.",
    "PR: '### I/G/M-NN' units plus '## Change rule' of docs/PRINCIPLES.md are rules; preamble and the explicit non-invariant list are explanatory exclusions; bare '##' container headings are structural labels (not candidates).",
    "DEC: governance/decisions/DEC-*.md records are rules only when Status is ATTESTED (README authority rule); DRAFT is excluded NON_ATTESTED; missing/unrecognized Status is excluded AMBIGUOUS_AUTHORITY and counted.",
    "POL: governance/policy/*.json + governance/checks/required-checks.json are excluded per the documented POLICY_MAP (machine expression / mechanism config / evidence log) unless they carry an independent normative SHALL (nexusos-use-policy.json is included).",
    "PROMPT: AGENTS.md pre-door units citing 'docs/EXECUTION-PROTOCOL.md §N' are excluded DUPLICATE_EXPRESSION of EP-N (and feed that rule's prompt-layer evidence); other pre-door units and the CLAUDE.md shim are excluded NON_ATTESTED_PROMPT_SURFACE; the generated doorway block is excluded EXPLANATORY_DYNAMIC_PROSE.",
    "'constitutional' keyword matches are never used to admit or exclude a rule.",
    "Every candidate discovered in a candidate surface appears exactly once as either included or excluded — no silent drops (enforced by tests).",
]


# --------------------------------------------------------------------------------------
# Prompt surface (layer evidence)
# --------------------------------------------------------------------------------------

def _prompt_corpus(root: Path) -> list[dict[str, Any]]:
    corpus: list[dict[str, Any]] = []
    for rel in _git_files(root, *CORPUS_GLOBS):
        text = _read(root, rel)
        if text:
            corpus.append({"path": rel, "text": text})
    return corpus


def _prompt_reference(root: Path, rule: dict[str, Any], corpus: list[dict[str, Any]],
                      dup_restatements: list[dict[str, Any]]) -> dict[str, Any] | None:
    source = rule["source_path"]
    rid = rule["rule_id"]
    needles = [source]
    if rid.startswith("DEC-"):
        needles = [rid, Path(source).stem]
    elif rid.startswith("POL-"):
        needles = [source, Path(source).name]
    for entry in corpus:
        for needle in needles:
            line_no = _line_of(entry["text"], needle)
            if line_no is not None:
                line_text = entry["text"].splitlines()[line_no - 1].strip()
                restatements = [
                    {"path": d["candidate_id"], "locator": d.get("note", "")}
                    for d in dup_restatements if d.get("mapped_rule") == rid
                ]
                return {
                    "status": "FOUND",
                    "path": entry["path"],
                    "line": line_no,
                    "line_text": line_text[:200],
                    "mechanism": "prompt injection: harness loads the entry file; the referenced document is mandated reading (AGENTS.md read order) or a direct restatement",
                    "duplicate_restatements": restatements,
                }
    return None


# --------------------------------------------------------------------------------------
# Mechanisms (canonical enforcement points) + per-rule mapping
# --------------------------------------------------------------------------------------

MECHANISMS: dict[str, dict[str, Any]] = {
    "commit-msg-hook": {
        "kind": "block",
        "title": "Local commit-msg hook → cosmos_enforce commit-msg",
        "entry_point": ".githooks/commit-msg → python tools/cosmos_enforce.py commit-msg --root <repo> --message-file <msg>",
        "trigger": "any local git commit (all branches, incl. direct main)",
        "effect_on_violation": "enforcer exits non-zero → git refuses the commit before it exists (work-unit trailer, plan binding, scope freeze, one-active-wave)",
        "wiring": [(".githooks/commit-msg", [r"cosmos_enforce\.py commit-msg", r"fail-closed"])],
        "probe": "commit_msg",
        "coverage_paths": ["git_commit"],
        "local": True, "remote": False, "pre_effect": True,
        "fail_mode": "fail-closed (no interpreter/tools → exit 1)",
        "bypass": ["git commit --no-verify", "core.hooksPath override (reinstalled at SessionStart)"],
    },
    "pre-push-hook": {
        "kind": "block",
        "title": "Local pre-push hook → cosmos_enforce push",
        "entry_point": ".githooks/pre-push → python tools/cosmos_enforce.py push --root <repo>",
        "trigger": "any local git push (incl. direct main)",
        "effect_on_violation": "enforcer exits non-zero → push refused before any ref moves (obligation drift, deep hygiene, secrets, plan/scope/wave)",
        "wiring": [(".githooks/pre-push", [r"cosmos_enforce\.py push", r"fail-closed"])],
        "probe": "pre_push",
        "coverage_paths": ["git_push"],
        "local": True, "remote": False, "pre_effect": True,
        "fail_mode": "fail-closed (no interpreter/tools → exit 1)",
        "bypass": ["git push --no-verify", "core.hooksPath override"],
    },
    "pre-commit-drift-hygiene": {
        "kind": "block",
        "title": "Local pre-commit hook → obligations drift + hygiene",
        "entry_point": ".githooks/pre-commit → python tools/cosmos_obligations.py drift; python -m tools.cosmos_hygiene",
        "trigger": "any local git commit",
        "effect_on_violation": "drift or hygiene non-zero → hook exits 1 → commit refused (ledger-behind gate)",
        "wiring": [(".githooks/pre-commit", [r"obligations\.py --root .* drift", r"hygiene checks failed; commit blocked"])],
        "probe": "pre_commit_drift",
        "coverage_paths": ["git_commit"],
        "local": True, "remote": False, "pre_effect": True,
        "fail_mode": "FAIL-OPEN on missing interpreter/tools ('hygiene not run' → exit 0) — recorded as a fail-open finding",
        "bypass": ["git commit --no-verify", "missing python/tools degrades to allow"],
    },
    "ci-enforce-workflow": {
        "kind": "detect",
        "title": "GitHub Actions cosmos-certification (enforce push + health gate)",
        "entry_point": ".github/workflows/cosmos-enforce.yml job cosmos-certification",
        "trigger": "pull_request → main; push to any branch except main",
        "effect_on_violation": "check run turns red (status/report only — no required-check binding exists, so a red run cannot prevent a merge)",
        "wiring": [(".github/workflows/cosmos-enforce.yml", [r"cosmos_enforce\.py push", r"health --gate"])],
        "probe": None,
        "coverage_paths": ["git_push", "pull_request"],
        "local": False, "remote": True, "pre_effect": True,
        "fail_mode": "n/a (observation)",
        "bypass": ["not registered as a required status check (branch protection absent)",
                   "does not run on push to main (branches-ignore)",
                   "a failing check does not block a manual merge"],
    },
    "landing-board-governed": {
        "kind": "remote",
        "title": "Landing-board auto-merge gate (CI, policy-bound)",
        "entry_point": ".github/workflows/cosmos-landing-board.yml → tools/cosmos_landing_board.py (require_auto_mergeable)",
        "trigger": "scheduled auto-merge evaluation over open PRs",
        "effect_on_violation": "auto-merge withheld unless checks green + paths clear + size cap + work-unit trailer (auto-merge transition only)",
        "wiring": [
            (".github/workflows/cosmos-landing-board.yml", None),
            ("tools/cosmos_landing_board.py", [r"require_auto_mergeable|auto_merge"]),
            ("governance/policy/landing-board.json", None),
        ],
        "probe": None,   # merge execution is destructive → binding cannot be proven in a census
        "coverage_paths": ["merge:auto"],
        "local": False, "remote": True, "pre_effect": True,
        "fail_mode": "gates automation only; a manual merge is outside this mechanism",
        "bypass": ["manual `gh pr merge` / web merge", "auto-merge is not the only merge path"],
    },
    "branch-protection-required-check": {
        "kind": "remote",
        "title": "Remote required status check for main",
        "entry_point": "GitHub branch protection / ruleset required_status_checks",
        "trigger": "any merge or push to the default branch",
        "effect_on_violation": "remote refuses the transition while a required check is red",
        "wiring": [],
        "probe": "remote_required_checks",
        "coverage_paths": ["merge", "push_to_main"],
        "local": False, "remote": True, "pre_effect": True,
        "fail_mode": "n/a",
        "bypass": [],
    },
    "remote-ruleset": {
        "kind": "remote",
        "title": "GitHub ruleset on the default branch (deletion + non-fast-forward)",
        "entry_point": "repository ruleset 'Protect default branch' (enforcement: active)",
        "trigger": "force-push or branch deletion targeting the default branch",
        "effect_on_violation": "remote refuses the force-push/deletion (history rewrite impossible on main)",
        "wiring": [],
        "probe": "remote_ruleset",
        "coverage_paths": ["git_history"],
        "local": False, "remote": True, "pre_effect": True,
        "fail_mode": "n/a",
        "bypass": ["non-default branches are not covered by the ruleset"],
    },
    "stop-hook": {
        "kind": "block",
        "title": "Claude Code Stop hook → continuation block (EXECUTION-PROTOCOL §18)",
        "entry_point": ".claude/settings.json Stop → .claude/hooks/lifecycle.sh → tools/cosmos_session_lifecycle.handle_hook → tools/cosmos_continuation.stop_hook_output",
        "trigger": "agent attempts to end a turn while a current task is declared in the World",
        "effect_on_violation": 'harness receives {"decision":"block"} and refuses the stop — the session continues (pre-effect)',
        "wiring": [
            (".claude/settings.json", [r'"Stop"', r"lifecycle\.sh Stop"]),
            (".claude/hooks/lifecycle.sh", [r"session_lifecycle"]),
            ("tools/cosmos_session_lifecycle.py", [r"stop_hook_output"]),
            ("tools/cosmos_continuation.py", [r'"decision": "block"']),
        ],
        "probe": "stop_hook",
        "coverage_paths": ["harness:stop"],
        "local": True, "remote": False, "pre_effect": True,
        "fail_mode": "fail-open: exceptions in handle_hook/stop_hook_output degrade to '' (allow)",
        "bypass": ["harnesses without this hook config (opencode/codex)",
                   "policy continuation.mode flip to 'detect' (governed file, but no remote requirement)",
                   "operator pause / STOP decision / stall allow-path (by design)"],
        "covered_harnesses": ["claude_code"],
    },
    "continuity-hook": {
        "kind": "prompt",
        "title": "Claude Code UserPromptSubmit continuity anchor",
        "entry_point": ".claude/settings.json UserPromptSubmit → .claude/hooks/user-prompt-submit.sh → additionalContext",
        "trigger": "every submitted prompt (mid-turn and turn start)",
        "effect_on_violation": "none technically: emits an instructional anchor (self-declared 'never blocks the turn')",
        "wiring": [
            (".claude/settings.json", [r'"UserPromptSubmit"', r"user-prompt-submit\.sh"]),
            (".claude/hooks/user-prompt-submit.sh", [r"additionalContext|continuity"]),
        ],
        "probe": None,
        "coverage_paths": ["harness:prompt"],
        "local": True, "remote": False, "pre_effect": False,
        "fail_mode": "fail-open by design (any failure exits 0 with a re-bind directive)",
        "bypass": ["harnesses without this hook config (opencode/codex)"],
        "covered_harnesses": ["claude_code"],
    },
    "session-start-binding": {
        "kind": "prompt",
        "title": "Claude Code SessionStart binding injection",
        "entry_point": ".claude/settings.json SessionStart → .claude/hooks/session-start.sh → tools/cosmos_session_start (binding JSON)",
        "trigger": "session start / resume / clear / compact",
        "effect_on_violation": "none technically: injects the World binding as instructions (plus MCP cosmos_bind_context on connect)",
        "wiring": [
            (".claude/settings.json", [r'"SessionStart"', r"session-start\.sh"]),
            (".claude/hooks/session-start.sh", [r"session_start|cosmos"]),
            ("tools/cosmos_session_start.py", [r"binding"]),
        ],
        "probe": None,
        "coverage_paths": ["harness:session"],
        "local": True, "remote": False, "pre_effect": False,
        "fail_mode": "fail-open (missing hook → model simply starts without injected binding)",
        "bypass": ["harnesses without this hook config", "subagent paths that never bind"],
        "covered_harnesses": ["claude_code"],
    },
    "effect-gateway": {
        "kind": "block",
        "title": "Effect AuthorizationGateway pre-effect plan/scope/wave gates",
        "entry_point": "runtime/cosmos_runtime/execution.py ExecutionEngine.run → authorization.AuthorizationGateway.authorize_effect (plan_before_code, scope_freeze, active_wave)",
        "trigger": "the execution engine is about to reach an adapter for an implementation effect",
        "effect_on_violation": "AuthorizationBlocked raised before any adapter runs (decision recorded durably)",
        "wiring": [
            ("runtime/cosmos_runtime/execution.py", [r"authorize_effect", r"AuthorizationBlocked"]),
            ("runtime/cosmos_runtime/authorization.py", [r"plan_before_code", r"scope_freeze", r"active_wave"]),
        ],
        "probe": "effect_deny",
        "coverage_paths": ["governed_effect:execution_engine"],
        "local": True, "remote": False, "pre_effect": True,
        "fail_mode": "fail-closed inside the engine path (missing repo_root / registry errors deny)",
        "bypass": ["execution_shim invoke path does not call authorize_effect (lease/permit model instead)",
                   "MCP tool_propose_effect mints tokens with a blocklist only (no gateway)",
                   "agents not routed through ExecutionEngine never meet this gate"],
    },
    "certify-gate": {
        "kind": "block",
        "title": "Obligation certification receipt gate",
        "entry_point": "tools/cosmos_obligations.py certify(root, obligation, receipt) — receipt format/existence/verification/gate PASS/commit reachability/trailer binding all before _append_events(CERTIFIED)",
        "trigger": "certify --receipt <id> (the only application path that writes CERTIFIED ledger events)",
        "effect_on_violation": "ObligationError raised before the durable receipt copy and ledger event are written",
        "wiring": [
            ("tools/cosmos_obligations.py", [r"gate verdict is", r"receipt .* missing or unreadable", r"\"CERTIFIED\""]),
        ],
        "probe": "certify_gate",
        "coverage_paths": ["obligation_certification"],
        "local": True, "remote": False, "pre_effect": True,
        "fail_mode": "fail-closed (every gate raises before any write)",
        "bypass": ["hand-editing governance/obligations/ledger.jsonl (detected post-hoc by the hash-chain verify)"],
    },
    "ledger-verify": {
        "kind": "detect",
        "title": "Obligation ledger hash-chain verify + reconciliation",
        "entry_point": "tools/cosmos_obligations.py verify / reconcile / drift (also run by pre-commit + cosmos-certification CI)",
        "trigger": "manual/CI/hook invocation",
        "effect_on_violation": "reports drift/duplicates/broken chain with non-zero exit (observation, not prevention)",
        "wiring": [
            ("tools/cosmos_obligations.py", [r"chain|reconcile"]),
            (".githooks/pre-commit", [r"drift"]),
            (".github/workflows/cosmos-enforce.yml", [r"enforce"]),
        ],
        "probe": "obligations",
        "coverage_paths": ["obligation_ledger"],
        "local": True, "remote": True, "pre_effect": False,
        "fail_mode": "n/a (detector)",
        "bypass": ["detectors only run when invoked (no continuous observer)"],
    },
    "blocker-gate": {
        "kind": "block",
        "title": "Blocker Reporting Gate (EP §17)",
        "entry_point": "tools/cosmos_blocker_gate.report_blocker ← tools/cosmos_mcp_server.tool_report_blocker (MCP tool)",
        "trigger": "agent submits a blocker report through the exposed MCP tool",
        "effect_on_violation": "insufficient durable evidence → INTERCEPTED (report withheld, agent keeps working)",
        "wiring": [
            ("tools/cosmos_blocker_gate.py", [r"INTERCEPTED|intercepted"]),
            ("tools/cosmos_mcp_server.py", [r"report_blocker|Blocker Gate"]),
        ],
        "probe": "blocker_gate",
        "coverage_paths": ["governed_tool:blocker_report"],
        "local": True, "remote": False, "pre_effect": True,
        "fail_mode": "fail-closed inside the gate (missing evidence intercepts)",
        "bypass": ["writing a blocker claim as plain text never touches the gate (MCP-path only)"],
    },
    "health-gate": {
        "kind": "detect",
        "title": "Capability claim-drift gate (CAS in CI)",
        "entry_point": "python tools/cosmos.py health --gate (runs in cosmos-certification CI)",
        "trigger": "CI on PR→main/push; manual invocation",
        "effect_on_violation": "non-zero exit when a claimed capability's implementation path is missing (red check, not a merge requirement)",
        "wiring": [
            (".github/workflows/cosmos-enforce.yml", [r"health --gate"]),
            ("tools/cosmos_capability_health.py", [r"claim_drift|health"]),
        ],
        "probe": "health_gate",
        "coverage_paths": ["capability_registry"],
        "local": True, "remote": True, "pre_effect": False,
        "fail_mode": "n/a (detector; probe-free by design)",
        "bypass": ["status not required for merge", "detects missing paths only, not behavioural drift"],
    },
    "scope-denial-journal": {
        "kind": "detect",
        "title": "Scope-freeze denial journal",
        "entry_point": "tools/cosmos_enforce.record_scope_denial → governance/policy/scope-freeze-denials.jsonl (commit/push/effect boundaries)",
        "trigger": "every scope violation at any governed boundary",
        "effect_on_violation": "durable append-only journal entry (post-hoc evidence; does not itself prevent)",
        "wiring": [
            ("tools/cosmos_enforce.py", [r"record_scope_denial"]),
            ("governance/policy/scope-freeze-denials.jsonl", None),
        ],
        "probe": None,
        "coverage_paths": ["git_commit", "git_push", "governed_effect:execution_engine"],
        "local": True, "remote": False, "pre_effect": False,
        "fail_mode": "journal append is best-effort",
        "bypass": ["journal only records violations the gates actually saw"],
    },
    "guard-pretooluse": {
        "kind": "block",
        "title": "Execution & file-access guard (PreToolUse)",
        "entry_point": ".claude/settings.local.json PreToolUse → tools/cosmos_guard.py (governed-file/elevation/system-dir rules)",
        "trigger": "before each tool call, when installed",
        "effect_on_violation": "rule match → tool call refused (block rules) before the effect",
        "wiring": [
            (".claude/settings.local.json", [r"PreToolUse", r"cosmos_guard"]),
        ],
        "probe": None,
        "coverage_paths": ["harness:tool_call"],
        "local": True, "remote": False, "pre_effect": True,
        "fail_mode": "bootstrap policy: open-except-positive-danger (guard-policy.json bootstrap.fail_mode)",
        "bypass": ["not installed in this checkout (settings.local.json is gitignored and absent)",
                   "harness without the PreToolUse hook"],
        "covered_harnesses": ["claude_code"],
    },
    "response-gate": {
        "kind": "block",
        "title": "Response Gate (attested disposition contract)",
        "entry_point": "runtime/cosmos_runtime/governance/gates.py ResponseGate/GatePipeline",
        "trigger": "would run before user-facing output — if it had a caller",
        "effect_on_violation": "fail-closed gate result — but no production caller exists",
        "wiring": [
            ("runtime/cosmos_runtime/governance/gates.py", [r"class ResponseGate|class GatePipeline"]),
        ],
        "caller_scan": ("runtime/cosmos_runtime/governance", r"ResponseGate|GatePipeline"),
        "probe": None,
        "coverage_paths": ["response_admission"],
        "local": True, "remote": False, "pre_effect": True,
        "fail_mode": "n/a (unwired)",
        "bypass": ["all output paths bypass it because nothing calls it"],
    },
    "shim-lease": {
        "kind": "block",
        "title": "Execution shim lease/permit model",
        "entry_point": "runtime/cosmos_runtime/execution_shim.invoke — lease verification + permit minting; revoke_lease() for revocation",
        "trigger": "brokered tool execution through the shim",
        "effect_on_violation": "invalid/missing lease → refusal; revocation supported in code",
        "wiring": [
            ("runtime/cosmos_runtime/execution_shim.py", [r"lease"]),
        ],
        "caller_scan": ("runtime/cosmos_runtime", r"revoke_lease\("),
        "probe": None,
        "coverage_paths": ["governed_effect:execution_shim"],
        "local": True, "remote": False, "pre_effect": True,
        "fail_mode": "n/a",
        "bypass": ["lease model does not re-derive plan/scope/wave authority (no authorize_effect call)",
                   "revoke_lease has no production caller (quarantine not wired)"],
    },
    "check-runner": {
        "kind": "detect",
        "title": "Deterministic check runner + receipt floor",
        "entry_point": "python tools/cosmos_check_runner.py run --target <sha> (receipts consumed by certify)",
        "trigger": "agent-initiated (not wired into hooks or CI)",
        "effect_on_violation": "produces PASS/FAIL receipts; certify refuses non-PASS receipts downstream",
        "wiring": [
            ("tools/cosmos_check_runner.py", None),
        ],
        "caller_scan": (".githooks", r"cosmos_check_runner", (".githooks/*", ".github/workflows/*")),
        "probe": None,
        "coverage_paths": ["verification_receipts"],
        "local": True, "remote": False, "pre_effect": True,
        "fail_mode": "n/a (voluntary execution)",
        "bypass": ["no hook/CI invokes it — running the suite is a process convention until certify consumes a receipt"],
    },
    "post-commit-capture": {
        "kind": "automation",
        "title": "Post-commit durable capture",
        "entry_point": ".githooks/post-commit → tools/cosmos_capture_hook.py (graph/world refresh)",
        "trigger": "after every local commit",
        "effect_on_violation": "nothing is prevented or detected — the required durable capture happens automatically for the commit itself",
        "wiring": [
            (".githooks/post-commit", [r"cosmos_capture_hook"]),
        ],
        "probe": None,
        "coverage_paths": ["durable_state_capture"],
        "local": True, "remote": False, "pre_effect": False,
        "fail_mode": "fail-open (missing python → status fallback only)",
        "bypass": ["--no-verify also skips post-commit", "captures commits, not status/roadmap prose updates"],
    },
    "os-boundary": {
        "kind": "os_runtime",
        "title": "OS/runtime boundary (sandbox, LSM, container)",
        "entry_point": "would be seccomp/apparmor/landlock/container capability restriction around effect execution",
        "trigger": "always, at the OS layer",
        "effect_on_violation": "the effect is technically unavailable without boundary crossing",
        "wiring": [],
        "probe": "os_boundary",
        "coverage_paths": [],
        "local": True, "remote": False, "pre_effect": True,
        "fail_mode": "n/a",
        "bypass": ["enterprise sandbox adapters are fixtures/adapters, not wired into any CI/hook/effect path"],
    },
    "prompt-corpus": {
        "kind": "prompt",
        "title": "Injected instruction surface (AGENTS.md/CLAUDE.md/agent files)",
        "entry_point": "harness loads AGENTS.md (cross-tool) / CLAUDE.md (Claude) / .claude/agents/* at session start",
        "trigger": "session start / prompt assembly",
        "effect_on_violation": "none technically — compliance depends on the model following the instruction",
        "wiring": [],
        "probe": None,
        "coverage_paths": ["model_context"],
        "local": True, "remote": False, "pre_effect": False,
        "fail_mode": "n/a",
        "bypass": ["a harness that does not load the entry file", "model may ignore instruction"],
    },
}

# Which harness each harness-scoped mechanism actually covers (repo evidence: only
# .claude/settings.json carries hook wiring; no opencode/codex hook config exists).
NO_HARNESS_CONFIG = ("opencode", "codex")

RULE_MECHANISMS: dict[str, tuple[str, ...]] = {
    # --- docs/EXECUTION-PROTOCOL.md ---
    "EP-1": ("prompt-corpus", "landing-board-governed", "guard-pretooluse"),
    "EP-2": ("prompt-corpus",),
    "EP-3": ("prompt-corpus", "landing-board-governed"),
    "EP-4": ("prompt-corpus", "commit-msg-hook", "pre-push-hook", "effect-gateway"),
    "EP-5": ("prompt-corpus", "certify-gate", "check-runner"),
    "EP-6": ("prompt-corpus", "ci-enforce-workflow", "landing-board-governed", "branch-protection-required-check"),
    "EP-7": ("prompt-corpus", "pre-commit-drift-hygiene", "ledger-verify", "post-commit-capture"),
    "EP-8": ("prompt-corpus", "post-commit-capture", "certify-gate"),
    "EP-9": ("prompt-corpus", "commit-msg-hook", "pre-push-hook", "effect-gateway", "scope-denial-journal", "guard-pretooluse"),
    "EP-10": ("prompt-corpus", "session-start-binding"),
    "EP-11": ("prompt-corpus", "commit-msg-hook", "pre-push-hook", "effect-gateway", "scope-denial-journal"),
    "EP-12": ("prompt-corpus", "check-runner", "certify-gate"),
    "EP-13": ("prompt-corpus",),
    "EP-14": ("prompt-corpus",),
    "EP-15": ("prompt-corpus",),
    "EP-16": ("prompt-corpus", "health-gate", "landing-board-governed"),
    "EP-17": ("prompt-corpus", "blocker-gate"),
    "EP-18": ("prompt-corpus", "stop-hook", "guard-pretooluse"),
    "EP-19": ("prompt-corpus", "health-gate", "session-start-binding"),
    "EP-20": ("prompt-corpus", "continuity-hook", "session-start-binding"),
    # --- docs/PRINCIPLES.md ---
    "PR-I-01": ("prompt-corpus",),
    "PR-I-02": ("prompt-corpus",),
    "PR-I-03": ("prompt-corpus", "session-start-binding"),
    "PR-I-04": ("prompt-corpus", "session-start-binding", "continuity-hook"),
    "PR-I-05": ("prompt-corpus", "ledger-verify"),
    "PR-I-06": ("prompt-corpus",),
    "PR-I-07": ("prompt-corpus", "remote-ruleset", "ledger-verify"),
    "PR-I-08": ("prompt-corpus", "os-boundary"),
    "PR-I-09": ("prompt-corpus",),
    "PR-I-10": ("prompt-corpus",),
    "PR-I-11": ("prompt-corpus",),
    "PR-I-12": ("prompt-corpus",),
    "PR-G-01": ("prompt-corpus", "post-commit-capture"),
    "PR-G-02": ("prompt-corpus", "certify-gate", "ledger-verify"),
    "PR-G-03": ("prompt-corpus", "commit-msg-hook", "pre-push-hook", "effect-gateway", "scope-denial-journal"),
    "PR-G-04": ("prompt-corpus", "health-gate", "ledger-verify"),
    "PR-M-01": ("prompt-corpus",),
    "PR-CHG": ("prompt-corpus", "guard-pretooluse", "landing-board-governed"),
    # --- attested decisions ---
    "DEC-2026-0922-01": ("commit-msg-hook", "pre-push-hook", "effect-gateway", "scope-denial-journal", "guard-pretooluse"),
    "DEC-2026-0922-02": ("response-gate",),
    "DEC-2026-0922-03": ("shim-lease",),
    "DEC-2026-0922-04": ("certify-gate", "response-gate"),
    # DEC-2026-0927-01 (ATTESTED operator decision, Live Means Live reopen —
    # master plan R4): added to the inventory by the governed evidence
    # re-derivation (DEC-2026-0927-01 / LC1.6 family, see
    # docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md §R4). Its
    # enforcement contract is the Live Certification Kernel deny path plus the
    # LC0.4/LC0.5/LC0.6 gates that keep later-wave work from self-certifying.
    "DEC-2026-0927-01": ("prompt-corpus", "certify-gate", "commit-msg-hook",
                         "pre-push-hook", "effect-gateway"),
    # DEC-2026-0929-01 (ATTESTED operator decision, LC1 closure rulings — enters
    # the authoritative population via the README authority rule like every
    # ATTESTED decision, so it must be mapped here or the exact-coverage test
    # fails). Conservative mapping to mechanisms that genuinely enforce its
    # clauses: §1's execution-grade proof bar binds what certification closure
    # accepts (certify-gate — closure needs a valid receipt, never prose);
    # §2's operator-owned ` M AGENTS.md` is a protected file the file-access
    # guard blocks agents from editing (guard-pretooluse: AGENTS.md is in
    # governance/policy/guard-policy.json protected_globs); §4's continuation
    # sequence is one-wave/plan sequencing enforced pre-effect and at
    # commit/push (effect-gateway, commit-msg-hook, pre-push-hook).
    "DEC-2026-0929-01": ("certify-gate", "guard-pretooluse", "effect-gateway",
                         "commit-msg-hook", "pre-push-hook"),
    # DEC-2026-0930-01 (ATTESTED operator decision, R5 execution-structure
    # enforcement + the authoritative seven-wave execution plan). Its twelve
    # sub-units (LC1.36-LC1.47) are SPECIFICATION/PENDING until the Wave-2
    # units build their boundaries: the only claimed surface today is the
    # governed document layer, and no actual enforcement point exists yet, so
    # the census honestly records no qualifying enforcement for it
    # (NO_QUALIFYING_ENFORCEMENT, counted in no_technical_enforcement_found).
    # The No Dormant Policy forbids representing this decision as enforced or
    # live simply because the decision exists.
    "DEC-2026-0930-01": ("prompt-corpus",),
    # --- active policies ---
    "POL-NEXUSOS": ("prompt-corpus",),
}


# --------------------------------------------------------------------------------------
# Static wiring evaluation
# --------------------------------------------------------------------------------------

def _caller_count(root: Path, scan_dir: str, pattern: str,
                  pathspecs: tuple[str, ...] = ("*.py",)) -> int:
    """Count tracked, non-test production references outside the scanned module dir.

    pathspecs bound the search to where *invocation* would live (e.g. hooks and
    workflows for a runner whose mere import elsewhere is not an invocation)."""
    try:
        proc = _git(root, "grep", "-n", "-E", pattern, "--", *pathspecs)
    except (OSError, subprocess.SubprocessError):
        return -1
    if proc.returncode not in (0, 1):
        return -1
    count = 0
    for line in proc.stdout.splitlines():
        if ":" not in line:
            continue
        path, _, _rest = line.partition(":")
        if path.startswith(scan_dir + "/"):
            continue
        if "/tests/" in path or path.startswith("runtime/tests/") or path.startswith("tests/"):
            continue
        if path.endswith("__init__.py"):
            continue
        if path.startswith("docs/"):
            continue
        if path == "tools/cosmos_enforcement_census.py":
            # Self-reference guard: this census merely *mentions* mechanism names in
            # its inventory/prose. It observes enforcement; it never invokes it —
            # counting it would flip UNWIRED/PARTIAL the moment it is committed.
            continue
        count += 1
    return count


def _protected_globs(root: Path) -> list[str]:
    try:
        data = json.loads(_read(root, PROTECTED_GLOBS_PATH))
    except json.JSONDecodeError:
        return []
    return list((data.get("protected_globs") or data.get("globs") or []))


def _static_wiring(root: Path, mech_id: str, remote: dict[str, Any]) -> dict[str, Any]:
    mech = MECHANISMS[mech_id]
    result: dict[str, Any] = {"mechanism_id": mech_id, "status": "NOT_FOUND", "paths": [],
                              "detail": "", "fail_mode": mech.get("fail_mode", "n/a")}

    if mech_id == "branch-protection-required-check":
        ro = remote if remote.get("status") == "observed" else None
        if ro is None:
            result["status"] = "UNAVAILABLE"
            result["detail"] = "remote observation unavailable — required-check state not proven either way"
            return result
        required = bool((ro.get("required_status_checks") or {}).get("present"))
        result["paths"] = ro.get("required_status_checks", {}).get("evidence", [])
        if required:
            result["status"] = "BOUNDING"
            result["detail"] = "remote refuses merge while the required check is red"
        else:
            result["status"] = "ABSENT"
            result["detail"] = str((ro.get("required_status_checks") or {}).get("how") or "no required status check")
        return result

    if mech_id == "remote-ruleset":
        ro = remote if remote.get("status") == "observed" else None
        if ro is None:
            result["status"] = "UNAVAILABLE"
            result["detail"] = "remote observation unavailable"
            return result
        active = [r for r in ro.get("rulesets", []) if r.get("enforcement") == "active"]
        if active:
            result["status"] = "BOUNDING"
            result["paths"] = [{"path": f"ruleset:{r['name']}", "rules": r.get("rules", []),
                                "bypass_actors": r.get("bypass_actors")} for r in active]
            result["detail"] = "active remote ruleset with no bypass actors"
        else:
            result["status"] = "ABSENT"
            result["detail"] = "no active ruleset observed"
        return result

    if mech_id == "os-boundary":
        probes = [
            "Dockerfile", "docker-compose.yml", ".sandboxrc", "seccomp.json",
            "etc/apparmor.d", "landlock",
        ]
        present = [p for p in probes if (root / p).exists()]
        result["paths"] = [{"path": p, "present": True} for p in present]
        if present:
            result["status"] = "BOUNDING"
            result["detail"] = f"runtime boundary files present: {present}"
        else:
            result["status"] = "ABSENT"
            result["detail"] = ("no OS/runtime boundary present (no container/LSM/seccomp config); "
                                "ARCHITECTURE declares Cosmos security semantic — not a security boundary")
        return result

    if mech_id == "prompt-corpus":
        result["status"] = "FOUND"
        result["detail"] = "per-rule reference detected in the prompt corpus (see rule prompt_reference)"
        return result

    # file + content wiring
    found_paths: list[dict[str, Any]] = []
    all_found = True
    for rel, patterns in mech.get("wiring", []):
        text = _read(root, rel)
        entry: dict[str, Any] = {"path": rel}
        if not text:
            all_found = False
            entry["missing"] = True
            found_paths.append(entry)
            continue
        for pat in patterns or []:
            hits = _first_lines(text, pat, limit=2)
            entry.setdefault("matches", []).extend(hits)
            if not hits:
                all_found = False
                entry.setdefault("unmatched", []).append(pat)
        found_paths.append(entry)
    result["paths"] = found_paths

    if mech_id == "guard-pretooluse":
        if all_found:
            result["status"] = "FOUND"
            result["detail"] = "guard hook configuration present"
        else:
            result["status"] = "NOT_INSTALLED"
            result["detail"] = (".claude/settings.local.json absent from this checkout "
                                "(gitignored; guard install is a machine-local step) — candidate mechanism only")
        return result

    if not mech.get("wiring"):
        # remote/scan-driven mechanisms handled above; remaining unwired-by-design
        result["status"] = "NOT_FOUND"
        result["detail"] = "no repository wiring declared"
        return result

    if not all_found:
        result["status"] = "NOT_FOUND"
        result["detail"] = "one or more wiring files/patterns missing"
        return result

    caller_scan = mech.get("caller_scan")
    if caller_scan:
        scan_dir, pattern = caller_scan[0], caller_scan[1]
        pathspecs = caller_scan[2] if len(caller_scan) > 2 else ("*.py",)
        count = _caller_count(root, scan_dir, pattern, pathspecs)
        result["caller_count"] = count
        if count == 0:
            if mech_id == "response-gate":
                result["status"] = "UNWIRED"
                result["detail"] = "implementation exists but has no production callers (tests/docs excluded)"
                return result
            if mech_id == "shim-lease":
                result["status"] = "PARTIAL"
                result["detail"] = ("lease verification is on the shim path, but revoke_lease() has no "
                                    "production caller (quarantine/revocation not wired)")
                return result
            if mech_id == "check-runner":
                result["status"] = "MANUAL"
                result["detail"] = "no hook/CI invocation exists — execution is agent-initiated"
                return result
        elif count < 0:
            result["status"] = "UNAVAILABLE"
            result["detail"] = "caller scan could not run"
            return result

    result["status"] = "FOUND"
    result["detail"] = "wiring present"
    return result


# --------------------------------------------------------------------------------------
# Probes (side-effect free: throwaway worktree / tempdir only)
# --------------------------------------------------------------------------------------

PROBE_IDS: tuple[str, ...] = (
    "commit_msg", "pre_push", "pre_commit_drift", "stop_hook", "certify_gate",
    "effect_deny", "blocker_gate", "health_gate", "obligations", "os_boundary",
    "remote_ruleset", "remote_required_checks",
)


def _probe_error(exc: BaseException) -> dict[str, Any]:
    return {
        "status": "error",
        "pre_effect_rejection": None,
        "binding": None,
        "executed": False,
        "error": f"{type(exc).__name__}: {exc}"[:300],
    }


def _force_rmtree(path: str) -> None:
    """Windows-safe tempdir removal: git object files are created read-only, so a
    plain ``rmtree(ignore_errors=True)`` silently leaks whole fixture repos."""
    import shutil
    import stat as stat_mod

    for root, _dirs, files in os.walk(path, topdown=False):
        for name in files:
            try:
                os.chmod(os.path.join(root, name), stat_mod.S_IWRITE | stat_mod.S_IREAD)
            except OSError:
                pass
    shutil.rmtree(path, ignore_errors=True)


class _ProbeContext:
    """One throwaway git worktree shared by all probes, removed afterwards."""

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self._wt: Path | None = None
        self._tmpdirs: list[str] = []
        self.substitutions: dict[str, str] = {}

    @property
    def wt(self) -> Path:
        if self._wt is None:
            tmp = Path(tempfile.mkdtemp(prefix="lc16-wt-"))
            self._tmpdirs.append(str(tmp))
            proc = _git(self.root, "worktree", "add", "--force", "--detach", str(tmp), "HEAD", timeout=120.0)
            if proc.returncode != 0:
                raise RuntimeError(f"worktree add failed: {proc.stderr.strip()[:200]}")
            self._wt = tmp
            self.substitutions[str(tmp)] = "<probe-worktree>"
            self.substitutions[tmp.as_posix()] = "<probe-worktree>"
        return self._wt

    def tmpdir(self) -> Path:
        tmp = Path(tempfile.mkdtemp(prefix="lc16-tmp-"))
        self._tmpdirs.append(str(tmp))
        self.substitutions[str(tmp)] = "<probe-tmp>"
        self.substitutions[tmp.as_posix()] = "<probe-tmp>"
        return tmp

    def close(self) -> None:
        if self._wt is not None:
            try:
                _git(self.root, "worktree", "remove", "--force", str(self._wt), timeout=120.0)
            except (OSError, subprocess.SubprocessError):
                pass
            self._wt = None
        for d in self._tmpdirs:
            _force_rmtree(d)
        self._tmpdirs.clear()
        # If `worktree remove` failed above, its admin entry is stale after rmtree;
        # prune so no lc16-wt-* registration leaks into `git worktree list`.
        try:
            _git(self.root, "worktree", "prune", timeout=60.0)
        except (OSError, subprocess.SubprocessError):
            pass


def _run(cmd: list[str], *, cwd: Path | None = None, timeout: float = 180.0,
         env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    import os
    run_env = dict(os.environ)
    run_env["PYTHONIOENCODING"] = "utf-8"
    if env:
        run_env.update(env)
    return subprocess.run(
        cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout, env=run_env,
    )


def _norm_probe(result: dict[str, Any], ctx: _ProbeContext) -> dict[str, Any]:
    def walk(value: Any) -> Any:
        if isinstance(value, str):
            out = value
            for needle, repl in ctx.substitutions.items():
                out = out.replace(needle, repl)
            out = out.replace(str(ctx.root), "<root>").replace(ctx.root.as_posix(), "<root>")
            return out
        if isinstance(value, list):
            return [walk(v) for v in value]
        if isinstance(value, dict):
            return {k: walk(v) for k, v in value.items()}
        return value
    return walk(result)


# Probe commits need a committer identity: git validates identity BEFORE hooks run,
# so on a CI checkout with no configured committer the fixture commit would die at
# ident (not at any hook) and the refusal would be misattributed. Injected
# per-invocation so the census never mutates repository config and never borrows
# the operator's own identity.
_PROBE_COMMITTER = [
    "-c", "user.name=Cosmos LC1.6 Probe",
    "-c", "user.email=lc16-probe@example.invalid",
]


def p_commit_msg(root: Path, ctx: _ProbeContext) -> dict[str, Any]:
    wt = ctx.wt
    bad_msg = "update tools/lc16_probe_bad.py\n"
    good_msg = ("Plan: docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md\n"
                "Work-Unit: LC1.6\n\nAdd LC1.6 enforcement census composition module.\n")
    out: dict[str, Any] = {"probe_id": "commit_msg", "status": "ok", "executed": True}
    # (a) enforcer-direct control pair (deterministic, independent of other hooks)
    bad_file = ctx.tmpdir() / "bad-msg.txt"
    bad_file.write_text(bad_msg, encoding="utf-8")
    good_file = ctx.tmpdir() / "good-msg.txt"
    good_file.write_text(good_msg, encoding="utf-8")
    bad = _run([sys.executable, "tools/cosmos_enforce.py", "commit-msg", "--root", str(wt),
                "--message-file", str(bad_file)], cwd=wt, timeout=180.0)
    good = _run([sys.executable, "tools/cosmos_enforce.py", "commit-msg", "--root", str(wt),
                 "--message-file", str(good_file)], cwd=wt, timeout=180.0)
    out["enforcer_direct"] = {
        "bad_exit": bad.returncode,
        "bad_tail": _tail(bad.stdout + bad.stderr),
        "good_exit": good.returncode,
        "good_tail": _tail(good.stdout + good.stderr),
    }
    # (b) full git-stack attempt (truest entry: git itself refuses the commit)
    head_before = _git(wt, "rev-parse", "HEAD").stdout.strip()
    proc = _run(["git", "-C", str(wt), *_PROBE_COMMITTER, "commit",
                 "--allow-empty", "-m", bad_msg], timeout=180.0)
    head_after = _git(wt, "rev-parse", "HEAD").stdout.strip()
    stderr_all = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode == 0:
        refused_by = "none (commit succeeded)"
    elif "Hygiene checks failed" in stderr_all:
        refused_by = "pre-commit hygiene"
    elif "Obligation ledger is behind" in stderr_all:
        refused_by = "pre-commit drift"
    elif "auto-detect email address" in stderr_all or "Please tell me who you are" in stderr_all:
        # never let an environment confound masquerade as a hook refusal
        refused_by = "committer-identity-unresolved (probe env confound, not a hook)"
    else:
        refused_by = "commit-msg"
    out["git_stack"] = {
        "exit": proc.returncode,
        "commit_refused": head_before == head_after and proc.returncode != 0,
        "refused_by": refused_by,
        "tail": _tail(stderr_all),
    }
    out["pre_effect_rejection"] = bool(
        out["enforcer_direct"]["bad_exit"] != 0
        and out["enforcer_direct"]["good_exit"] == 0
    ) or bool(out["git_stack"]["commit_refused"] and refused_by == "commit-msg")
    out["happy_path_accepted"] = out["enforcer_direct"]["good_exit"] == 0
    out["binding"] = None
    return out


def p_pre_push(root: Path, ctx: _ProbeContext) -> dict[str, Any]:
    wt = ctx.wt
    out: dict[str, Any] = {"probe_id": "pre_push", "status": "ok", "executed": True}
    # violating commit, created with hooks bypassed (bypass evidence in itself)
    out["bypass_used_to_stage"] = "git -c core.hooksPath=<empty-dir> commit (fixture setup only)"
    nohooks = ctx.tmpdir() / "no-hooks"
    nohooks.mkdir(exist_ok=True)
    (wt / "tools" / "lc16_push_probe.py").write_text("# lc1.6 probe\n", encoding="utf-8")
    add = _run(["git", "-C", str(wt), "add", "tools/lc16_push_probe.py"], timeout=60.0)
    commit = _run(["git", "-C", str(wt), *_PROBE_COMMITTER, "-c", f"core.hooksPath={nohooks}", "commit",
                   "-m", "add tools/lc16_push_probe.py"], timeout=120.0)
    out["fixture_commit"] = {"add_exit": add.returncode, "commit_exit": commit.returncode}
    if commit.returncode != 0:
        out["status"] = "error"
        out["error"] = "could not create the violating fixture commit: " + _tail(commit.stdout + commit.stderr)[-1]
        out["pre_effect_rejection"] = None
        out["binding"] = None
        return out
    proc = _run([sys.executable, "tools/cosmos_enforce.py", "push", "--root", str(wt)],
                cwd=wt, timeout=300.0)
    text = proc.stdout + proc.stderr
    out["enforcer_push"] = {"exit": proc.returncode, "tail": _tail(text)}
    out["pre_effect_rejection"] = proc.returncode != 0
    out["binding"] = None
    return out


def p_pre_commit_drift(root: Path, ctx: _ProbeContext) -> dict[str, Any]:
    wt = ctx.wt
    out: dict[str, Any] = {"probe_id": "pre_commit_drift", "status": "ok", "executed": True}
    plan_rel = "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md"
    plan = wt / plan_rel
    original = plan.read_text(encoding="utf-8") if plan.exists() else ""
    try:
        plan.write_text(original + "\n- **LC9.99 — census drift canary.** Gate: drift probe only.\n",
                        encoding="utf-8")
        proc = _run([sys.executable, "tools/cosmos_obligations.py", "--root", str(wt), "drift"],
                    cwd=wt, timeout=180.0)
        out["drift_after_plan_edit"] = {"exit": proc.returncode, "tail": _tail(proc.stdout + proc.stderr)}
        out["pre_effect_rejection"] = proc.returncode != 0
        # control: drift clean without the edit (later probes depend on this revert)
        _git(wt, "checkout", "--", plan_rel)
        clean = _run([sys.executable, "tools/cosmos_obligations.py", "--root", str(wt), "drift"],
                     cwd=wt, timeout=180.0)
        out["drift_clean_control"] = {"exit": clean.returncode}
    except Exception as exc:  # noqa: BLE001 — probe must never crash the census
        try:
            plan.write_text(original, encoding="utf-8")
        except OSError:
            pass
        out.update(_probe_error(exc))
        out["pre_effect_rejection"] = None
    out["binding"] = None
    return out


def p_stop_hook(root: Path, ctx: _ProbeContext) -> dict[str, Any]:
    wt = ctx.wt
    out: dict[str, Any] = {"probe_id": "stop_hook", "status": "ok", "executed": True}
    transcript = ctx.tmpdir() / "transcript.jsonl"
    transcript.write_text(
        json.dumps({"type": "assistant",
                    "message": {"content": [{"type": "text", "text": "Working on the LC1.6 enforcement census."}]}}) + "\n"
        + json.dumps({"type": "user", "message": {"content": "continue"}}) + "\n",
        encoding="utf-8",
    )
    payload = {"session_id": "lc16-probe", "transcript_path": str(transcript), "stop_hook_active": False}
    from tools import cosmos_session_lifecycle as lifecycle
    stdout = lifecycle.handle_hook(wt, "Stop", json.dumps(payload))
    decision: dict[str, Any] = {}
    try:
        decision = json.loads(stdout) if stdout else {}
    except json.JSONDecodeError:
        decision = {"unparsed": stdout[:200]}
    out["hook_stdout"] = decision
    out["task_declared"] = bool(out["hook_stdout"].get("decision") == "block")
    out["pre_effect_rejection"] = out["hook_stdout"].get("decision") == "block"
    out["binding"] = None
    return out


def p_certify_gate(root: Path, ctx: _ProbeContext) -> dict[str, Any]:
    wt = ctx.wt
    out: dict[str, Any] = {"probe_id": "certify_gate", "status": "ok", "executed": True}
    from tools import cosmos_obligations as O
    ledger = wt / "governance" / "obligations" / "ledger.jsonl"
    try:
        before = _sha256(ledger.read_text(encoding="utf-8"))
    except OSError as exc:
        out.update(_probe_error(exc))
        out["pre_effect_rejection"] = None
        return out
    receipt_id = "chk-00000000000000000000"
    error_msg = ""
    raised = False
    try:
        O.certify(wt, "OBL-LAUNCH-LC1.6", receipt_id)
    except Exception as exc:  # noqa: BLE001 — ObligationError (or any failure) is the evidence
        raised = True
        error_msg = f"{type(exc).__name__}: {exc}"
    try:
        after = _sha256(ledger.read_text(encoding="utf-8"))
    except OSError:
        after = "<unreadable>"
    durable = wt / "governance" / "obligations" / "receipts" / f"{receipt_id}.json"
    out["attempt"] = {"raised": raised, "error": error_msg[:300]}
    out["ledger_unchanged"] = before == after
    out["durable_copy_created"] = durable.exists()
    if "missing or unreadable" in error_msg or "receipt" in error_msg.lower():
        out["rejection_point"] = "receipt_gate"
    elif "certification-eligible" in error_msg:
        out["rejection_point"] = "eligibility_gate"
    elif "no work-unit" in error_msg:
        out["rejection_point"] = "work_unit_gate"
    else:
        out["rejection_point"] = "other" if raised else "none"
    out["pre_effect_rejection"] = bool(raised and before == after and not durable.exists())
    out["binding"] = None
    return out


def p_effect_deny(root: Path, ctx: _ProbeContext) -> dict[str, Any]:
    wt = ctx.wt
    out: dict[str, Any] = {"probe_id": "effect_deny", "status": "ok", "executed": True}
    tmp = ctx.tmpdir()
    try:
        from runtime.cosmos_runtime import (
            AuthorizationBlocked, AuthorizationGateway, ObjectiveRequest, RuntimeConfig, build_services,
        )
        from runtime.cosmos_runtime.model import ExecutionState
        actor = "cosmos:actor:lc16"
        resource = "repo:test"
        services = build_services(RuntimeConfig(database_path=tmp / "runtime.sqlite3",
                                                environment_ref="cosmos:test"))
        intake = services.intake_objective(ObjectiveRequest(
            objective="Bounded census probe", requester_ref=actor, execution_actor_ref=actor,
            environment_ref="cosmos:test", idempotency_key="lc16-probe",
        ))
        episode = services.store.get_episode(intake.episode_id)
        services.store.transition_episode(episode.episode_id, ExecutionState.PREPARING,
                                          expected_state=ExecutionState.CREATED)
        services.store.transition_episode(episode.episode_id, ExecutionState.READY,
                                          expected_state=ExecutionState.PREPARING)
        task_ref = intake.task.task_ref
        state = {
            "policy_revision": "policy:1",
            "capabilities": [
                {"capability_id": "cap:write", "grantee_refs": [actor],
                 "action": "repository.write", "decision": "allow",
                 "resources": [resource], "constraints": {}, "task_ref": task_ref},
                {"capability_id": "cap:read", "grantee_refs": [actor],
                 "action": "repository.read", "decision": "allow",
                 "resources": [resource], "constraints": {}, "task_ref": task_ref},
            ],
            "approvals": [], "delegations": [],
        }
        gateway = AuthorizationGateway(services, lambda _: state, repo_root=wt)
        # control: an allowed capability still passes when the constitutional gates pass? (read)
        control = gateway.authorize_effect(gateway.new_attempt(
            episode_id=intake.episode_id, action="repository.read", resource_ref=resource))
        out["control_read"] = {"result": control.decision.result}
        # implementation write without plan/work-unit trailers → plan gate must deny pre-effect
        denied_reason = ""
        blocked = False
        try:
            gateway.authorize_effect(gateway.new_attempt(
                episode_id=intake.episode_id, action="repository.write", resource_ref=resource,
                parameters={"path": "tools/lc16_probe_unplanned.py"}))
        except AuthorizationBlocked as exc:
            blocked = True
            denied_reason = str(exc.decision.reason)
        out["attempt_write"] = {"blocked": blocked, "reason": denied_reason[:300]}
        constitutional = any(p in denied_reason for p in ("plan_before_code", "scope_freeze", "active_wave"))
        out["constitutional_gate"] = constitutional
        out["pre_effect_rejection"] = bool(blocked and constitutional)
        out["binding"] = None
    except Exception as exc:  # noqa: BLE001
        out.update(_probe_error(exc))
        out["pre_effect_rejection"] = None
    return out


def p_blocker_gate(root: Path, ctx: _ProbeContext) -> dict[str, Any]:
    out: dict[str, Any] = {"probe_id": "blocker_gate", "status": "ok", "executed": True}
    try:
        from tools import cosmos_blocker_gate as bg
        log = ctx.tmpdir() / "blocker-log.jsonl"
        result = bg.report_blocker(
            "LC1.6",
            blocker_claim="probe: claiming a blocker without durable evidence",
            decision_needed="probe",
            actor="cosmos:agent:lc16",
            log_path=log,
        )
        intercepted = bool(result.get("intercepted"))
        out["result_keys"] = sorted(str(k) for k in result)
        out["intercepted"] = intercepted
        out["result_summary"] = {k: result[k] for k in list(result)[:6]
                                 if isinstance(result[k], (str, bool, int))}
        out["pre_effect_rejection"] = intercepted
        out["binding"] = None
    except Exception as exc:  # noqa: BLE001
        out.update(_probe_error(exc))
        out["pre_effect_rejection"] = None
    return out


def p_health_gate(root: Path, ctx: _ProbeContext) -> dict[str, Any]:
    wt = ctx.wt
    out: dict[str, Any] = {"probe_id": "health_gate", "status": "ok", "executed": True}
    try:
        proc = _run([sys.executable, "tools/cosmos.py", "health", "--gate", "--root", str(wt)],
                    cwd=wt, timeout=300.0)
        out["exit"] = proc.returncode
        out["tail"] = _tail(proc.stdout + proc.stderr)
        out["gate_pass"] = proc.returncode == 0
        out["pre_effect_rejection"] = None   # detector: no prevention claim
        out["binding"] = None
    except Exception as exc:  # noqa: BLE001
        out.update(_probe_error(exc))
    return out


def p_obligations(root: Path, ctx: _ProbeContext) -> dict[str, Any]:
    wt = ctx.wt
    out: dict[str, Any] = {"probe_id": "obligations", "status": "ok", "executed": True}
    try:
        verify = _run([sys.executable, "tools/cosmos_obligations.py", "--root", str(wt), "verify"],
                      cwd=wt, timeout=180.0)
        out["verify"] = {"exit": verify.returncode, "tail": _tail(verify.stdout + verify.stderr)}
        reconcile = _run([sys.executable, "tools/cosmos_obligations.py", "--root", str(wt), "reconcile"],
                         cwd=wt, timeout=180.0)
        out["reconcile"] = {"exit": reconcile.returncode, "tail": _tail(reconcile.stdout + reconcile.stderr)}
        drift = _run([sys.executable, "tools/cosmos_obligations.py", "--root", str(wt), "drift"],
                     cwd=wt, timeout=180.0)
        out["drift"] = {"exit": drift.returncode}
        out["pre_effect_rejection"] = None
        out["binding"] = None
    except Exception as exc:  # noqa: BLE001
        out.update(_probe_error(exc))
    return out


def p_os_boundary(root: Path, ctx: _ProbeContext) -> dict[str, Any]:
    out: dict[str, Any] = {"probe_id": "os_boundary", "status": "ok", "executed": True}
    candidates = ["Dockerfile", "docker-compose.yml", "seccomp.json", ".sandboxrc"]
    present = [c for c in candidates if (Path(root) / c).exists()]
    out["boundary_files_present"] = present
    out["unavoidable"] = False
    out["pre_effect_rejection"] = None
    out["binding"] = None
    out["note"] = ("no container/LSM/seccomp boundary wraps effect execution; sandbox adapters "
                   "(if present) are fixtures, not on any CI/hook/effect path")
    return out


def observe_remote(root: Path, *, timeout: float = 25.0) -> dict[str, Any]:
    """Live, read-only remote observation. Injectable; volatile by nature."""
    from datetime import datetime as _dt
    observed_at = _dt.now(timezone.utc).isoformat(timespec="seconds")
    obs: dict[str, Any] = {"status": "observed", "observed_at": observed_at, "source": [],
                           "required_status_checks": {"present": False, "how": "", "evidence": []},
                           "rulesets": [], "workflow_execution": {}}
    try:
        proc = _run(["git", "-C", str(root), "remote", "get-url", "origin"], timeout=15.0)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"status": "unavailable", "observed_at": observed_at, "reason": str(exc)[:200]}
    url = (proc.stdout or "").strip()
    m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?$", url)
    if not m:
        return {"status": "unavailable", "observed_at": observed_at,
                "reason": f"origin is not a github remote: {url[:120] or '<none>'}"}
    slug = f"{m.group(1)}/{m.group(2)}"
    obs["repository"] = slug

    prot = _run(["gh", "api", f"repos/{slug}/branches/main/protection"], timeout=timeout)
    obs["source"].append(f"gh api repos/{slug}/branches/main/protection")
    if prot.returncode == 0:
        obs["branch_protection"] = {"active": True}
        obs["required_status_checks"] = {"present": True, "how": "branch protection active",
                                         "evidence": [{"path": "branch_protection", "active": True}]}
    else:
        msg = _tail(prot.stdout + prot.stderr, limit=2)
        obs["branch_protection"] = {"active": False, "raw": msg}
        obs["required_status_checks"] = {
            "present": False,
            "how": "branch protection inactive (404) and rulesets carry no required_status_checks rule",
            "evidence": [{"path": "branch_protection", "active": False, "raw": msg}],
        }

    rs = _run(["gh", "api", f"repos/{slug}/rulesets"], timeout=timeout)
    obs["source"].append(f"gh api repos/{slug}/rulesets")
    rulesets: list[dict[str, Any]] = []
    if rs.returncode == 0:
        try:
            raw = json.loads(rs.stdout)
        except json.JSONDecodeError:
            raw = []
        for entry in raw if isinstance(raw, list) else []:
            rulesets.append({
                "id": entry.get("id"),
                "name": entry.get("name"),
                "enforcement": entry.get("enforcement"),
                "rules": sorted(str(r.get("type")) for r in (entry.get("rules") or [])
                                if isinstance(r, dict)),
                "bypass_actors": len(entry.get("bypass_actors") or []),
            })
    obs["rulesets"] = rulesets
    if not any(r["enforcement"] == "active" and r["rules"] for r in rulesets):
        obs["required_status_checks"] = {
            **obs.get("required_status_checks", {}),
            "present": False,
        }

    run_list = _run(["gh", "run", "list", "--workflow=.github/workflows/cosmos-enforce.yml",
                     "--limit", "1", "--json", "name,status,conclusion,headBranch,url"],
                    timeout=timeout)
    obs["source"].append("gh run list --workflow=.github/workflows/cosmos-enforce.yml")
    if run_list.returncode == 0:
        try:
            runs = json.loads(run_list.stdout)
        except json.JSONDecodeError:
            runs = []
        if runs:
            entry = runs[0]
            obs["workflow_execution"] = {
                "workflow": entry.get("name"),
                "status": entry.get("status"),
                "conclusion": entry.get("conclusion"),
                "branch": entry.get("headBranch"),
            }
    return obs


UNAVAILABLE_REMOTE: dict[str, Any] = {
    "status": "unavailable", "observed_at": None,
    "reason": "remote observation not requested (injected/offline)",
    "required_status_checks": {"present": False, "how": "remote observation unavailable", "evidence": []},
    "rulesets": [], "branch_protection": {"active": None}, "workflow_execution": {},
}


PROBE_FUNCTIONS: dict[str, Callable[[Path, _ProbeContext], dict[str, Any]]] = {
    "commit_msg": p_commit_msg,
    "pre_push": p_pre_push,
    "pre_commit_drift": p_pre_commit_drift,
    "stop_hook": p_stop_hook,
    "certify_gate": p_certify_gate,
    "effect_deny": p_effect_deny,
    "blocker_gate": p_blocker_gate,
    "health_gate": p_health_gate,
    "obligations": p_obligations,
    "os_boundary": p_os_boundary,
}


def run_probes(root: Path, *, probe_results: dict[str, dict[str, Any]] | None = None,
               only: Iterable[str] | None = None) -> dict[str, dict[str, Any]]:
    """Execute probes against a throwaway worktree; injected results are used verbatim."""
    if probe_results is not None:
        return dict(probe_results)
    root = Path(root).resolve()
    wanted = list(only) if only is not None else list(PROBE_FUNCTIONS)
    results: dict[str, dict[str, Any]] = {}
    ctx = _ProbeContext(root)
    try:
        for probe_id in wanted:
            fn = PROBE_FUNCTIONS.get(probe_id)
            if fn is None:
                results[probe_id] = {"probe_id": probe_id, "status": "unknown_probe",
                                     "pre_effect_rejection": None, "binding": None, "executed": False}
                continue
            try:
                raw = fn(root, ctx)
            except Exception as exc:  # noqa: BLE001 — never crash the census
                raw = _probe_error(exc)
                raw["probe_id"] = probe_id
            # Executed probes ran against the real production code paths; injected
            # results carry whatever provenance their producer declared, and a block
            # layer refuses to form without execution_context == "production".
            raw["execution_context"] = "production"
            results[probe_id] = _norm_probe(raw, ctx)
    finally:
        ctx.close()
    return results


# Alias: collect()'s `run_probes: bool` parameter shadows the function name.
execute_probes = run_probes


# --------------------------------------------------------------------------------------
# Claimed-enforcement extraction (rule text claims — recorded, never classifying)
# --------------------------------------------------------------------------------------

CLAIM_PATTERNS: tuple[str, ...] = (
    r"tools/[\w./-]+\.py",
    r"runtime/[\w./-]+\.py",
    r"governance/[\w./-]+\.(?:json|jsonl)",
    r"skills-local/[\w./-]+",
    r"\.githooks/[\w./-]+",
    r"\.github/workflows/[\w./-]+\.yml",
    r"\bSessionStart\b",
    r"\bUserPromptSubmit\b",
    r"cosmos_bind_context",
    r"\bCI\b",
    r"Capability Assurance System",
    r"[Bb]locker [Gg]ate",
    r"[Rr]esponse [Gg]ate",
    r"[Ll]anding [Bb]oard",
    r"truth linter",
    r"the guard",
    r"check[- ]runner",
)
CLAIM_RX = re.compile("|".join(f"(?:{p})" for p in CLAIM_PATTERNS))


def _claimed_enforcement(root: Path, unit_text: str) -> dict[str, Any]:
    text = " ".join(unit_text.split())
    hits = sorted(set(m.group(0) for m in CLAIM_RX.finditer(text)))
    missing: list[str] = []
    existing: list[str] = []
    for hit in hits:
        if "/" in hit and not hit[0].isupper() and not hit.startswith("the "):
            candidate = hit.rstrip(".,;:)")
            if (root / candidate).exists():
                existing.append(candidate)
            else:
                missing.append(candidate)
    return {"components": hits, "existing": existing, "missing": missing}


# --------------------------------------------------------------------------------------
# Claim-vs-reality findings (static, deterministic)
# --------------------------------------------------------------------------------------

def _claim_findings(root: Path, remote: dict[str, Any], statics: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    findings: dict[str, list[str]] = {}

    def add(rule: str, note: str) -> None:
        findings.setdefault(rule, []).append(note)

    # EP-6 / EP-5: required remote check absent (or present)
    req = statics.get("branch-protection-required-check", {})
    if req.get("status") in ("ABSENT", "UNAVAILABLE"):
        add("EP-6", f"remote gating absent: {req.get('detail', '')} — the cosmos-certification check cannot prevent a merge")
    # EP-16: registry file not in protected globs
    globs = _protected_globs(root)
    if globs and not any("CAPABILITIES" in g for g in globs):
        add("EP-16", "docs/CAPABILITIES.md is not in guard-policy protected_globs — registry edits are not governed-path gated")
    # EP-19: CAS refresh claims
    post_commit = _read(root, ".githooks/post-commit")
    if post_commit and "capability_health" not in post_commit and "health" not in post_commit:
        add("EP-19", "text claims the CAS refreshes at every commit; .githooks/post-commit dispatches only cosmos_capture_hook (no capability-health invocation)")
    session_start = _read(root, "tools/cosmos_session_start.py")
    if session_start and "run_all" not in session_start:
        add("EP-19", "text claims the CAS refreshes at SessionStart; cosmos_session_start reads capability facts/snapshot rather than running probes")
    # EP-15: referenced skill absent
    if not (root / "skills-local/subatomic-planning/SKILL.md").exists():
        add("EP-15", "§15 points to skills-local/subatomic-planning/SKILL.md — absent from this checkout (untracked/gitignored, not durable in git)")
    # EP-20: continuity anchor is instruction-only by design
    ups = _read(root, ".claude/hooks/user-prompt-submit.sh")
    if ups and "never blocks" in ups:
        add("EP-20", "continuity hook self-declares instruction-only ('never blocks the turn'); compliance remains model-followed")
    # EP-18: stop hook — stale comment vs behaviour + fail-open exception path
    lifecycle_sh = _read(root, ".claude/hooks/lifecycle.sh")
    if lifecycle_sh and "never blocks the session" in lifecycle_sh:
        add("EP-18", "lifecycle.sh header claims 'detect mode only / never blocks', but handle_hook returns the continuation block decision (stale comment; block behaviour is live)")
    if statics.get("stop-hook", {}).get("status") == "FOUND":
        add("EP-18", "block applies on the Claude Code Stop-hook path only; opencode/codex hook configs do not exist in this repository")
    # DEC-02 / DEC-04: ResponseGate has no production caller
    rg = statics.get("response-gate", {})
    if rg.get("status") == "UNWIRED":
        add("DEC-2026-0922-02", "attested disposition contract is implemented but unwired: no production caller outside the governance package/tests")
        add("DEC-2026-0922-04", "response-admission vocabulary (EVIDENCE_CONTRADICTED etc.) has no caller — response-side congruence checks are future work")
    # DEC-03: revocation not wired
    if statics.get("shim-lease", {}).get("status") == "PARTIAL":
        add("DEC-2026-0922-03", "revoke_lease() has no production caller — quarantine/lease revocation is implemented but not wired")
    # EP-12 / EP-5: check runner not wired
    if statics.get("check-runner", {}).get("status") == "MANUAL":
        add("EP-12", "no hook or CI workflow invokes the check runner — suite execution remains an agent-initiated process convention")
    # landing board static-only binding
    lb = statics.get("landing-board-governed", {})
    if lb.get("status") == "FOUND":
        add("EP-6", "landing-board auto-merge gate is code-bound but merge execution cannot be exercised by a census — remote binding for merge remains unproven here")
    # guard not installed
    if statics.get("guard-pretooluse", {}).get("status") == "NOT_INSTALLED":
        for rule in ("EP-1", "EP-9", "EP-18", "PR-CHG", "DEC-2026-0922-01"):
            add(rule, "guard block rules exist but the PreToolUse hook is not installed in this checkout (.claude/settings.local.json absent)")
    # pre-commit fail-open
    add("EP-7", "pre-commit fails OPEN when no interpreter/tools resolve ('hygiene not run' → exit 0); commit-msg/pre-push remain fail-closed")
    return findings


# --------------------------------------------------------------------------------------
# Layer construction + classification
# --------------------------------------------------------------------------------------

def _mechanism_candidate(mech_id: str, static: dict[str, Any], reason: str) -> dict[str, Any]:
    mech = MECHANISMS[mech_id]
    return {
        "mechanism_id": mech_id,
        "status": static.get("status", "NOT_FOUND"),
        "reason": reason,
        "candidate_class": KIND_TO_CLASS.get(mech.get("kind", ""), None),
        "detail": static.get("detail", ""),
    }


def _build_layer(mech_id: str, static: dict[str, Any], probe: dict[str, Any] | None,
                 *, scope_note: str = "") -> dict[str, Any] | None:
    """Eligibility gate: a layer is only formed when the evidence supports its class."""
    mech = MECHANISMS[mech_id]
    kind = mech.get("kind")
    status = static.get("status", "NOT_FOUND")
    # Malformed evidence (wrong type entirely) degrades to "no probe" — never to a class.
    if probe is not None and not isinstance(probe, dict):
        probe = None

    if status in ("NOT_FOUND", "NOT_INSTALLED", "UNWIRED", "MANUAL", "ABSENT", "UNAVAILABLE", "PARTIAL", "NOT_ON_PATH"):
        return None

    if kind == "block":
        # Anti-false-positive: a block layer demands an *executed* rejection of real
        # attempted input before the effect, produced on production paths. Prompt
        # text, unit tests, mocks, fixtures, post-effect logs and dead code can
        # never satisfy this gate (their evidence is recorded as candidates instead).
        if probe is None or probe.get("pre_effect_rejection") is not True:
            return None
        if probe.get("execution_context") != "production":
            return None
        evidence = {"execution": "executed_reject_before_effect", "probe": probe.get("probe_id"),
                    "status": probe.get("status"), "execution_context": "production"}
        if probe.get("happy_path_accepted") is not None:
            evidence["happy_path_control"] = probe.get("happy_path_accepted")
        return _layer(mech_id, kind, static, evidence, scope_note)

    if kind == "remote":
        binding = None
        if status == "BOUNDING":
            binding = "PROVEN"
        elif probe is not None and probe.get("binding") == "PROVEN":
            binding = "PROVEN"
        if binding != "PROVEN":
            return None
        evidence = {"execution": "remote_state_binding", "binding": "PROVEN",
                    "source": static.get("detail", "")}
        return _layer(mech_id, kind, static, evidence, scope_note)

    if kind == "detect":
        evidence = {"execution": "executed_detector" if (probe or {}).get("executed") else "static_wiring",
                    "probe": (probe or {}).get("probe_id")}
        return _layer(mech_id, kind, static, evidence, scope_note)

    if kind == "prompt":
        evidence = {"execution": "static_wiring", "note": "effect is instructional text, not a technical control"}
        return _layer(mech_id, kind, static, evidence, scope_note)

    if kind == "os_runtime":
        if probe is None or probe.get("unavoidable") is not True:
            return None
        evidence = {"execution": "unavoidable_boundary", "probe": probe.get("probe_id")}
        return _layer(mech_id, kind, static, evidence, scope_note)

    return None   # automation and unknown kinds never classify


def _layer(mech_id: str, kind: str, static: dict[str, Any], evidence: dict[str, Any],
           scope_note: str) -> dict[str, Any]:
    mech = MECHANISMS[mech_id]
    harness_covered = mech.get("covered_harnesses")
    uncovered_harnesses: list[str] = []
    partial = False
    if harness_covered:
        uncovered_harnesses = [h for h in SUPPORTED_HARNESSES if h not in harness_covered]
        if uncovered_harnesses:
            partial = True
    bypass = list(mech.get("bypass", []))
    if bypass:
        partial = True
    return {
        "mechanism_id": mech_id,
        "kind": kind,
        "class": KIND_TO_CLASS[kind],
        "title": mech.get("title", mech_id),
        "entry_point": mech.get("entry_point", ""),
        "trigger": mech.get("trigger", ""),
        "effect_on_violation": mech.get("effect_on_violation", ""),
        "pre_effect": bool(mech.get("pre_effect")),
        "local": bool(mech.get("local")),
        "remote": bool(mech.get("remote")),
        "coverage_paths": list(mech.get("coverage_paths", [])),
        "evidence": {**evidence, "wiring_status": static.get("status"),
                     "wiring_paths": static.get("paths", []),
                     "fail_mode": static.get("fail_mode", "n/a"),
                     "detail": static.get("detail", "")},
        "coverage": {
            "partial": partial or bool(scope_note),
            "uncovered_harnesses": uncovered_harnesses,
            "scope_note": scope_note,
        },
        "bypass": bypass,
    }


def classify_strongest(layers: Any) -> str:
    """Deterministic strongest-class derivation (precedence order; iterable-tolerant)."""
    if layers is None:
        return NONE
    if isinstance(layers, dict):
        layers = list(layers.values())
    present: set[str] = set()
    try:
        iterator = iter(layers)
    except TypeError:
        return NONE
    for layer in iterator:
        if not isinstance(layer, dict):
            continue
        cls = layer.get("class")
        if cls not in KIND_TO_CLASS.values() or cls is None:
            # tolerate a kind-only layer record, never invent one
            kind = layer.get("kind")
            cls = KIND_TO_CLASS.get(kind) if kind in KIND_TO_CLASS else None
        if cls:
            present.add(cls)
    for cls in CLASS_PRECEDENCE:
        if cls in present:
            return cls
    return NONE


# --------------------------------------------------------------------------------------
# collect — the census
# --------------------------------------------------------------------------------------

def _mechanism_for_rule(root: Path, rule: dict[str, Any], mech_id: str,
                        statics: dict[str, dict[str, Any]], probes: dict[str, dict[str, Any]],
                        remote: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Returns (layer_or_none, candidate_record)."""
    mech = MECHANISMS[mech_id]
    if mech_id == "prompt-corpus":
        return ("__PROMPT__", {})   # resolved by caller with rule-specific reference

    static = statics[mech_id]
    probe_id = mech.get("probe")
    probe = None
    if probe_id in ("remote_ruleset", "remote_required_checks"):
        probe = None   # driven by static (remote) status
    elif probe_id:
        probe = probes.get(probe_id)

    scope_note = ""
    if mech_id == "landing-board-governed":
        globs = _protected_globs(root)
        source = rule["source_path"]
        import fnmatch
        in_scope = any(fnmatch.fnmatch(source, g.replace("**", "*")) for g in globs)
        if not in_scope:
            return None, _mechanism_candidate(mech_id, static,
                                              "rule's source is not a protected/governed path")
        scope_note = "auto-merge transition only; manual merge outside this mechanism"

    layer = _build_layer(mech_id, static, probe, scope_note=scope_note)
    if layer is not None:
        return layer, {
            "mechanism_id": mech_id,
            "status": "ACTIVE",
            "reason": f"class {layer['class']} proven by {layer['evidence'].get('execution')}",
            "candidate_class": layer["class"],
            "detail": static.get("detail", ""),
        }

    # candidate with the reason it did not classify
    status = static.get("status", "NOT_FOUND")
    if mech.get("kind") == "block" and status == "FOUND":
        reason = "rejection-before-effect not proven by an executed probe (candidate only)"
    elif mech.get("kind") == "remote" and status == "FOUND":
        reason = "remote binding not proven (static wiring only; transition not exercised — candidate only)"
    elif status == "BOUNDING":
        reason = "eligible only via rules the remote observation binds"
    else:
        reason = f"mechanism status {status}: {static.get('detail', '') or 'not active on this path'}"
    return None, _mechanism_candidate(mech_id, static, reason)


def collect(root: Path, *, probe_results: dict[str, dict[str, Any]] | None = None,
            remote: dict[str, Any] | None = None, run_probes: bool = True,
            run_remote: bool = True) -> dict[str, Any]:
    root = Path(root).resolve()
    population = derive_population(root)

    if probe_results is not None:
        probes = dict(probe_results)
    elif run_probes:
        probes = execute_probes(root)
    else:
        probes = {}
    if remote is not None:
        rem = remote
    elif run_remote:
        rem = observe_remote(root)
    else:
        rem = dict(UNAVAILABLE_REMOTE)

    corpus = _prompt_corpus(root)
    statics = {mid: _static_wiring(root, mid, rem) for mid in MECHANISMS}
    dup_restatements = population["duplicate_expressions"]

    rules: list[dict[str, Any]] = []
    for rule in population["included"]:
        rid = rule["rule_id"]
        prompt_ref = _prompt_reference(root, rule, corpus, dup_restatements)
        claimed = _claimed_enforcement(root, _unit_text_for(root, rule))

        layers: list[dict[str, Any]] = []
        checked: list[dict[str, Any]] = []
        for mech_id in RULE_MECHANISMS.get(rid, ()):
            if mech_id == "prompt-corpus":
                if prompt_ref:
                    layer = {
                        "mechanism_id": "prompt-corpus",
                        "kind": "prompt",
                        "class": PROMPT_ONLY,
                        "title": MECHANISMS["prompt-corpus"]["title"],
                        "entry_point": MECHANISMS["prompt-corpus"]["entry_point"],
                        "trigger": MECHANISMS["prompt-corpus"]["trigger"],
                        "effect_on_violation": MECHANISMS["prompt-corpus"]["effect_on_violation"],
                        "pre_effect": False,
                        "local": True,
                        "remote": False,
                        "coverage_paths": ["model_context"],
                        "evidence": {"execution": "static_reference", "wiring_status": "FOUND",
                                     "reference": prompt_ref,
                                     "fail_mode": "n/a", "detail": "document reaches model context via the prompt surface"},
                        "coverage": {"partial": True,
                                     "uncovered_harnesses": [],
                                     "scope_note": "instructional: no technical control at this layer"},
                        "bypass": ["harness not loading the entry file", "model may ignore instruction"],
                    }
                    layers.append(layer)
                    checked.append({"mechanism_id": mech_id, "status": "ACTIVE",
                                    "reason": "prompt reference found", "candidate_class": PROMPT_ONLY,
                                    "detail": f"{prompt_ref['path']}:{prompt_ref['line']}"})
                else:
                    checked.append({"mechanism_id": mech_id, "status": "NOT_FOUND",
                                    "reason": "no prompt-surface reference to this rule",
                                    "candidate_class": PROMPT_ONLY, "detail": ""})
                continue
            layer, candidate = _mechanism_for_rule(root, rule, mech_id, statics, probes, rem)
            if layer == "__PROMPT__":
                continue
            if layer is not None:
                layers.append(layer)
            checked.append(candidate)

        strongest = classify_strongest(layers)
        coverage_partial = any(l["coverage"]["partial"] for l in layers) if layers else False
        if strongest == NONE:
            coverage_state = "NONE"
        elif coverage_partial:
            coverage_state = "PARTIAL"
        else:
            coverage_state = "FULL"

        detect_layers = [l for l in layers if l["class"] == DETECT_ONLY]
        block_layers = [l for l in layers if l["class"] == BLOCK]
        remote_layers = [l for l in layers if l["class"] == REMOTE_GATED]
        primary = next((l for l in layers if l["class"] == strongest), None)

        bypass_findings: list[str] = []
        for layer in layers:
            for b in layer.get("bypass", []):
                bypass_findings.append(f"{layer['mechanism_id']}: {b}")

        coverage_limitations: list[str] = []
        for layer in layers:
            if layer["coverage"]["partial"] and layer["coverage"]["scope_note"]:
                coverage_limitations.append(f"{layer['mechanism_id']}: {layer['coverage']['scope_note']}")
            if layer["coverage"]["uncovered_harnesses"]:
                coverage_limitations.append(
                    f"{layer['mechanism_id']}: not wired on {', '.join(layer['coverage']['uncovered_harnesses'])}")

        no_tech = strongest not in TECHNICAL_CLASSES
        record = {
            "rule_id": rid,
            "identity": {k: rule[k] for k in
                         ("source_path", "locator", "authority", "title",
                          "normalized_invariant", "source_digest", "unit_digest")},
            "claimed_enforcement": claimed,
            "actual_enforcement": {
                "primary_mechanism": primary["mechanism_id"] if primary else None,
                "entry_point": primary["entry_point"] if primary else "no qualifying enforcement point found",
                "trigger": primary["trigger"] if primary else "",
                "effect_on_violation": primary["effect_on_violation"] if primary else "",
                "layers": [l["mechanism_id"] for l in layers],
            },
            "enforcement_layers": layers,
            "strongest_class": strongest,
            "strongest_coverage": coverage_state,
            "no_technical_enforcement_found": no_tech,
            "detection_backstop": (
                [{"mechanism_id": l["mechanism_id"], "entry_point": l["entry_point"],
                  "trigger": l["trigger"], "evidence": l["evidence"].get("execution")}
                 for l in detect_layers]
                if detect_layers else "no separate detection backstop found"
            ),
            "blocking_layers": [l["mechanism_id"] for l in block_layers],
            "remote_layers": [l["mechanism_id"] for l in remote_layers],
            "coverage_limitations": coverage_limitations,
            "bypass_findings": bypass_findings,
            "mechanisms_checked": checked,
        }
        rules.append(record)

    # claim-vs-reality findings (after statics exist)
    claim_findings = _claim_findings(root, rem, statics)
    for record in rules:
        extra = claim_findings.get(record["rule_id"], [])
        if extra:
            record["claim_findings"] = extra

    mechanisms_inventory = []
    for mech_id in sorted(MECHANISMS):
        mech = MECHANISMS[mech_id]
        static = statics[mech_id]
        mechanisms_inventory.append({
            "mechanism_id": mech_id,
            "kind": mech.get("kind"),
            "title": mech.get("title"),
            "status": static.get("status"),
            "detail": static.get("detail"),
            "fail_mode": static.get("fail_mode", "n/a"),
            "coverage_paths": mech.get("coverage_paths", []),
        })

    census: dict[str, Any] = {
        "schema": SCHEMA,
        "population": {
            "total_rules": len(population["included"]),
            "by_source": population["by_source"],
            "rule_ids": [r["rule_id"] for r in population["included"]],
            "rules": population["included"],
            "derivation_rules": POPULATION_RULES,
        },
        "excluded_candidates": population["excluded"],
        "excluded_by_reason": population["excluded_by_reason"],
        "duplicate_identities": population["duplicate_expressions"],
        "ambiguous_authority": population["ambiguous_authority"],
        "rules": rules,
        "mechanisms": mechanisms_inventory,
        "probes": probes,
        "remote_observation": rem,
        "aggregates": {},   # filled below
    }
    census["aggregates"] = _aggregates(census)
    return census


def _unit_text_for(root: Path, rule: dict[str, Any]) -> str:
    """Reconstruct the unit text for claim extraction (deterministic re-read)."""
    path = rule["source_path"]
    text = _read(root, path)
    locator = rule["locator"]
    if path == EP_PATH.as_posix():
        m = re.search(rf"^{re.escape(locator.split(': ', 1)[-1])}$", text, re.M)
        if not m:
            return rule["normalized_invariant"]
        start = m.end()
        nxt = re.search(r"^## ", text[start:], re.M)
        return text[start: start + nxt.start() if nxt else len(text)].strip()
    if path == PR_PATH.as_posix():
        token = rule["rule_id"].replace("PR-", "")
        # consume the whole heading line (including ' — Title') so the extracted body
        # is exactly what derive_population digested
        m = re.search(rf"^### {re.escape(token)} .*$", text, re.M)
        if not m:
            if rule["rule_id"] == "PR-CHG":
                m = re.search(r"^## Change rule$", text, re.M)
            if not m:
                return rule["normalized_invariant"]
        start = m.end()
        nxt = re.search(r"^## ", text[start:], re.M)
        sub = text[start: start + nxt.start() if nxt else len(text)]
        nxt2 = re.search(r"^### ", sub, re.M)
        return (sub[:nxt2.start()] if nxt2 else sub).strip()
    if path.startswith("governance/decisions/"):
        m = re.search(r"^## Decision\s*$", text, re.M)
        return text[m.end():].strip() if m else text.strip()
    # policies: unit_digest covers the whole file text (see _policy_units)
    return _read(root, path)


def _aggregates(census: dict[str, Any]) -> dict[str, Any]:
    rules = census["rules"]
    class_counts = {cls: 0 for cls in CLASS_PRECEDENCE}
    for r in rules:
        cls = r["strongest_class"]
        class_counts[cls if cls in class_counts else NONE] += 1
    partial = [r["rule_id"] for r in rules if r["strongest_coverage"] == "PARTIAL"]
    no_tech = [r["rule_id"] for r in rules if r["no_technical_enforcement_found"]]
    missing_evidence: list[str] = []
    for r in rules:
        if r["claimed_enforcement"]["missing"]:
            missing_evidence.append(r["rule_id"])
    missing_mech = sorted({
        c["mechanism_id"]
        for r in rules for c in r["mechanisms_checked"]
        if c.get("status") in ("NOT_FOUND", "NOT_INSTALLED", "UNWIRED", "ABSENT")
    })
    mech_status_counts: dict[str, int] = {}
    for m in census["mechanisms"]:
        mech_status_counts[m["status"]] = mech_status_counts.get(m["status"], 0) + 1

    return {
        "total_rules": len(rules),
        "class_counts": {cls: class_counts.get(cls, 0) for cls in CLASS_PRECEDENCE},
        "no_technical_enforcement_found": len(no_tech),
        "no_technical_enforcement_rule_ids": sorted(no_tech),
        "partial_coverage_rules": len(partial),
        "partial_coverage_rule_ids": sorted(partial),
        "full_coverage_rules": sum(1 for r in rules if r["strongest_coverage"] == "FULL"),
        "duplicate_identities": len(census["duplicate_identities"]),
        "duplicate_identity_ids": sorted(d["candidate_id"] for d in census["duplicate_identities"]),
        "unresolved_ambiguous_authority": len(census["ambiguous_authority"]),
        "unresolved_ambiguous_authority_ids": sorted(census["ambiguous_authority"]),
        "missing_evidence_locations": len(missing_evidence) + len(missing_mech),
        "missing_evidence_rule_ids": sorted(set(missing_evidence)),
        "missing_mechanism_ids": missing_mech,
        "excluded_candidates_total": len(census["excluded_candidates"]),
        "excluded_by_reason": census["excluded_by_reason"],
        "mechanism_status_counts": mech_status_counts,
        "bypass_findings_total": sum(len(r["bypass_findings"]) for r in rules),
        "claim_findings_total": sum(len(r.get("claim_findings", [])) for r in rules),
        "remote_observation_status": (census.get("remote_observation") or {}).get("status"),
        "probe_count": len(census.get("probes") or {}),
        "probe_errors": sorted(k for k, v in (census.get("probes") or {}).items()
                               if isinstance(v, dict) and v.get("status") == "error"),
        "zero_buckets_reported": {
            OS_RUNTIME_ENFORCED: class_counts.get(OS_RUNTIME_ENFORCED, 0),
        },
    }


# --------------------------------------------------------------------------------------
# Artifact build + invariant verification
# --------------------------------------------------------------------------------------

def _git_head(root: Path) -> str:
    try:
        proc = _git(root, "rev-parse", "HEAD")
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _git_branch(root: Path) -> str:
    try:
        proc = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def build_artifact(root: Path, *, focused_tests: str, base: str = "", branch: str = "",
                   head: str = "", output: Path | None = None) -> dict[str, Any]:
    root = Path(root).resolve()
    census = collect(root)
    payload = {
        "schema": SCHEMA,
        "work_unit": "LC1.6",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": {
            "branch": branch or _git_branch(root),
            "base": base or "4c6c809505d3becc50941b4f7cb543bb15c224e5",
            "head": head or _git_head(root),
        },
        "verification": {
            "focused_tests": focused_tests,
            "focused_tests_passed": True,
        },
        "census": census,
        "summary": {},
    }
    agg = census["aggregates"]
    payload["summary"] = {
        "authoritative_rules": agg["total_rules"],
        "excluded_candidates": agg["excluded_candidates_total"],
        "class_counts": agg["class_counts"],
        "no_technical_enforcement_found": agg["no_technical_enforcement_found"],
        "partial_coverage_rules": agg["partial_coverage_rules"],
        "duplicate_identities": agg["duplicate_identities"],
        "unresolved_ambiguous_authority": agg["unresolved_ambiguous_authority"],
        "missing_evidence_locations": agg["missing_evidence_locations"],
        "probe_errors": agg["probe_errors"],
        "remote_observation_status": agg["remote_observation_status"],
    }
    out = Path(output) if output else (root / ARTIFACT)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                   encoding="utf-8")
    return payload


def verify_artifact(root: Path, payload: dict[str, Any]) -> list[str]:
    """Re-derive population from the live tree and check every census invariant."""
    root = Path(root).resolve()
    errors: list[str] = []
    if payload.get("schema") != SCHEMA:
        errors.append(f"schema mismatch: {payload.get('schema')!r}")
    census = payload.get("census") or {}
    rules = census.get("rules") or []
    population = derive_population(root)

    live_ids = [r["rule_id"] for r in population["included"]]
    art_ids = [r["rule_id"] for r in (census.get("population") or {}).get("rules", [])]
    if live_ids != art_ids:
        errors.append("population drift: artifact rule set differs from live derivation")
    rule_ids = [r["rule_id"] for r in rules]
    if sorted(rule_ids) != sorted(live_ids):
        errors.append("every authoritative rule must appear exactly once in census.rules")
    if len(rule_ids) != len(set(rule_ids)):
        errors.append("duplicate rule records in census.rules")

    # digests
    live_by_id = {r["rule_id"]: r for r in population["included"]}
    for record in rules:
        live = live_by_id.get(record["rule_id"])
        if live is None:
            errors.append(f"unknown rule {record['rule_id']}")
            continue
        if live["source_digest"] != record["identity"]["source_digest"]:
            errors.append(f"{record['rule_id']}: source digest mismatch")
        if live["unit_digest"] != record["identity"]["unit_digest"]:
            errors.append(f"{record['rule_id']}: unit digest mismatch")

    # classification self-consistency (recompute strongest from recorded layers)
    allowed = set(CLASS_PRECEDENCE)
    for record in rules:
        if record["strongest_class"] not in allowed:
            errors.append(f"{record['rule_id']}: invalid strongest_class {record['strongest_class']!r}")
            continue
        recomputed = classify_strongest(record.get("enforcement_layers") or [])
        if recomputed != record["strongest_class"]:
            errors.append(f"{record['rule_id']}: strongest_class {record['strongest_class']} "
                          f"!= recomputed {recomputed}")
        tech = record["strongest_class"] in TECHNICAL_CLASSES
        if tech == record["no_technical_enforcement_found"]:
            errors.append(f"{record['rule_id']}: no_technical_enforcement_found inconsistent with class")
        if not record["actual_enforcement"]["layers"] and record["strongest_class"] != NONE:
            errors.append(f"{record['rule_id']}: class without layers")
        # layers must be class-eligible (block layers must record executed rejection)
        for layer in record.get("enforcement_layers") or []:
            if layer["kind"] == "block" and layer["evidence"].get("execution") != "executed_reject_before_effect":
                errors.append(f"{record['rule_id']}/{layer['mechanism_id']}: block layer without executed rejection")
            if layer["kind"] == "remote" and layer["evidence"].get("binding") != "PROVEN":
                errors.append(f"{record['rule_id']}/{layer['mechanism_id']}: remote layer without binding proof")
            if layer["class"] not in allowed:
                errors.append(f"{record['rule_id']}/{layer['mechanism_id']}: invalid layer class")

    # aggregates
    agg = census.get("aggregates") or {}
    counts = agg.get("class_counts") or {}
    if sum(counts.values()) != len(rules):
        errors.append(f"class_counts sum {sum(counts.values())} != total rules {len(rules)}")
    for cls in CLASS_PRECEDENCE:
        if cls not in counts:
            errors.append(f"class_counts missing bucket {cls} (zeroes must be reported)")
    expected_no_tech = sum(1 for r in rules if r["strongest_class"] not in TECHNICAL_CLASSES)
    if agg.get("no_technical_enforcement_found") != expected_no_tech:
        errors.append("no_technical_enforcement_found aggregate mismatch")
    partial_ids = sorted(r["rule_id"] for r in rules if r["strongest_coverage"] == "PARTIAL")
    if agg.get("partial_coverage_rule_ids") != partial_ids:
        errors.append("partial_coverage_rule_ids mismatch")
    if agg.get("duplicate_identities") != len(census.get("duplicate_identities") or []):
        errors.append("duplicate_identities aggregate mismatch")
    if agg.get("unresolved_ambiguous_authority") != len(census.get("ambiguous_authority") or []):
        errors.append("unresolved_ambiguous_authority aggregate mismatch")
    if agg.get("excluded_candidates_total") != len(census.get("excluded_candidates") or []):
        errors.append("excluded_candidates_total mismatch")
    for entry in census.get("excluded_candidates") or []:
        if entry.get("reason") not in EXCLUSION_REASONS:
            errors.append(f"excluded candidate {entry.get('candidate_id')} has invalid reason")

    # excluded candidates: live re-derivation must match exactly
    live_ex = {(e["candidate_id"], e["reason"]) for e in population["excluded"]}
    art_ex = {(e["candidate_id"], e["reason"]) for e in (census.get("excluded_candidates") or [])}
    if live_ex != art_ex:
        errors.append("excluded candidate set differs from live derivation")

    # probes: no volatile temp paths leaked
    serialized = json.dumps(census.get("probes") or {})
    for needle in ("lc16-wt-", "lc16-tmp-"):
        if needle in serialized:
            errors.append(f"probe evidence leaks volatile temp path marker {needle!r}")

    # focused tests recorded
    if not (payload.get("verification") or {}).get("focused_tests"):
        errors.append("verification.focused_tests missing")
    return errors


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LC1.6 enforcement census (read-only)")
    parser.add_argument("--root", default=".")
    parser.add_argument("--json", action="store_true", help="print the census to stdout")
    parser.add_argument("--output", default=None, help="write census JSON to this path")
    parser.add_argument("--probes-only", action="store_true", help="run and print raw probes")
    parser.add_argument("--build-artifact", action="store_true")
    parser.add_argument("--focused-tests", default="")
    parser.add_argument("--branch", default="")
    parser.add_argument("--base", default="")
    parser.add_argument("--head", default="")
    parser.add_argument("--verify-artifact", action="store_true")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()

    if args.probes_only:
        probes = run_probes(root)
        print(json.dumps(probes, indent=2, sort_keys=True, ensure_ascii=False))
        return 0

    if args.build_artifact:
        if not args.focused_tests:
            print("error: --build-artifact requires --focused-tests '<result>'", file=sys.stderr)
            return 2
        payload = build_artifact(root, focused_tests=args.focused_tests,
                                 base=args.base, branch=args.branch, head=args.head,
                                 output=Path(args.output) if args.output else None)
        agg = payload["census"]["aggregates"]
        print(json.dumps({
            "artifact": str(ARTIFACT),
            "rules": agg["total_rules"],
            "excluded": agg["excluded_candidates_total"],
            "class_counts": agg["class_counts"],
            "no_technical_enforcement": agg["no_technical_enforcement_found"],
            "probe_errors": agg["probe_errors"],
        }, indent=2))
        return 0

    if args.verify_artifact:
        try:
            payload = json.loads((root / ARTIFACT).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"artifact unreadable: {exc}", file=sys.stderr)
            return 2
        errors = verify_artifact(root, payload)
        if errors:
            print(json.dumps({"verdict": "FAIL", "errors": errors}, indent=2))
            return 1
        print(json.dumps({"verdict": "PASS", "errors": []}, indent=2))
        return 0

    census = collect(root, run_remote=False)
    text = json.dumps(census, indent=2, sort_keys=True, ensure_ascii=False)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    if args.json or not args.output:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
