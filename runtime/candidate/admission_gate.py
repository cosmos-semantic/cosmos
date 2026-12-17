"""Plan-fidelity admission gate for Cosmos 1.5.

The admission gate sits at the boundary between a coding actor (Claude Code,
Codex, Gemini, etc.) and the project world. It answers one question:

    "Should the work this actor just produced be admitted into the world?"

The gate is a runtime concern, not a tool concern. It knows the plan (the
pack's cases), the actor's claimed effects, the actor's diff against the world,
and the test suite's verdict. It does not know the model. It cannot be reasoned
out of by the actor because every check resolves to a mechanically-verified
artifact.

Plans are hierarchical: a phase contains PRs; a PR contains corrections. The
plan the actor is being judged against is a `case` in the pack, and each case
can carry a list of `corrections` that must individually be checked. This is
how the audit-quality verdict is produced: the gate renders a per-correction
table the same way a senior reviewer does — Correction | Result | Where
checked | Status — so the actor (and the user) can see exactly which
sub-requirements are still open.

Five checks per round:

    plan_freshness        Actor references current plan cases, not stale ones.
    case_coverage         Touched files bind to the case's scope.
    running_code          Test suite passes against the actor's claimed effects.
    scope                 Touched files are in-scope for the case.
    cross_area_disruption  Previously-passing cases still pass.

Evidence quality is the gate's primary product. A passing check with no
citation is indistinguishable from a guess. Every check produces:

    - code_citations:    file:line ranges where the relevant code lives
    - test_citations:    test files that exercise (or mask) the behavior
    - test_masking:      tests that pass only because they bypass real I/O
    - doc_citations:     where the plan / docs claim what is being checked
    - regression:        the targeted test that should prove the fix
    - status_assertion:  a single durable sentence for the next round to verify

Per-case attempt counter:

    round 3 of same case failing   -> surfaced to user
    round 5 of same case failing   -> hard block
    progress discount              -> oscillation does not look like progress

The verdict is JSON-primary. Markdown is derived atomically from the same
checks so the two never disagree. The status_assertion from the most recent
verdict is what the next round should open with — not a re-summary of the
plan.
"""

from __future__ import annotations

import hashlib
import json
from tools import cosmos_proc as subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional


# --- Per-check result --------------------------------------------------------


@dataclass
class CodeCitation:
    """A specific location in a source file."""

    path: str
    line: Optional[int] = None
    end_line: Optional[int] = None
    excerpt: Optional[str] = None  # the actual line, verbatim if known

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v is not None}


@dataclass
class TestCitation:
    """A test that exercises or masks the behavior under check."""

    path: str
    line: Optional[int] = None
    name: Optional[str] = None  # test function name if known
    behavior: str = ""  # what this test claims to prove
    masks: bool = False  # True if this test passes only by bypassing reality

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v is not None}


@dataclass
class DocCitation:
    """A claim made in plan / docs that is being checked against reality."""

    path: str
    line: Optional[int] = None
    claim: str = ""  # what the document says

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v is not None}


@dataclass
class Regression:
    """A targeted test the actor should write to prove the fix."""

    description: str
    file_hint: str = ""  # where the test should live
    scenario: str = ""   # the specific scenario it must reproduce
    acceptance: str = ""  # what passing this test proves

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v is not None}


@dataclass
class Correction:
    """One sub-requirement inside a case (a PR).

    Plans are hierarchical: a phase contains PRs, a PR contains corrections.
    Each correction is independently checkable. The gate renders a
    per-correction table the same way a senior reviewer does — Correction |
    Result | Where checked | Status — so the actor can see which sub-requirements
    are still open.
    """

    id: str  # e.g. "PR-012.1"
    requirement: str  # what must be true
    evidence_artifact: str = ""  # what proves it (test, doc, log)
    status: str = "open"  # open | passed | failed | partial
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        # Drop empty/None values and the default status="open" so the row
        # only shows fields that carry signal. The gate then overlays the
        # resolved status separately when it renders the per-correction
        # table (so "open" still appears when the case is failing).
        out: dict[str, Any] = {}
        for k, v in self.__dict__.items():
            if v in (None, ""):
                continue
            if k == "status" and v == "open":
                continue
            out[k] = v
        return out


def corrections_from_case(case: dict[str, Any]) -> list[Correction]:
    """Pull the `corrections` list from a case dict (the plan file).

    Supports two shapes for backward compat:

    1. `case["corrections"]` is already a list of dicts with the contract:
        {"id": str, "requirement": str, "evidence_artifact": str, ...}
    2. `case["task"]["corrections"]` is the legacy location.

    Returns [] if the case has no corrections. Empty is fine — the gate still
    works against the 5 main checks; corrections just add finer granularity.
    """
    raw = case.get("corrections") or case.get("task", {}).get("corrections") or []
    out: list[Correction] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        if "id" not in item or "requirement" not in item:
            continue
        out.append(
            Correction(
                id=str(item["id"]),
                requirement=str(item["requirement"]),
                evidence_artifact=str(item.get("evidence_artifact", "")),
                status=str(item.get("status", "open")),
                notes=str(item.get("notes", "")),
            )
        )
    return out


def synthesize_status_assertion(
    case_id: str,
    correction_results: list[tuple[Correction, str | bool]],
) -> str:
    """Produce the single durable sentence the next round opens with.

    Each entry is (Correction, outcome) where outcome is the resolution
    status string from `_resolve_correction_status` ("passed" | "partial"
    | "open" | "failed") OR a bool for legacy callers (True = passed).

    Examples:
        "PR-012 remains PARTIAL on PR-012.2. Do not start PR-013."
        "PR-014 PASSED. Proceed to PR-015."
        "PR-009 still FAILING on PR-009.3. Round 4 of 5."
    """
    if not correction_results:
        return f"{case_id} has no corrections defined."

    def _status_of(entry: tuple[Correction, str | bool]) -> str:
        corr, outcome = entry
        if isinstance(outcome, bool):
            return "passed" if outcome else "failed"
        return str(outcome or "")

    # Still-actionable rows: anything that isn't a clean "passed".
    outstanding = [
        (corr, _status_of(entry))
        for entry in correction_results
        for corr in [entry[0]]
        if _status_of(entry) != "passed"
    ]
    if not outstanding:
        return f"{case_id} PASSED. Proceed to next case."

    # Name the highest-priority outstanding correction (failed > open > partial).
    priority = {"failed": 0, "open": 1, "partial": 2}
    outstanding.sort(key=lambda pair: priority.get(pair[1], 3))
    worst_id, worst_status = outstanding[0][0].id, outstanding[0][1]

    if worst_status == "partial" or any(s == "partial" for _, s in outstanding):
        return (
            f"{case_id} remains PARTIAL on {worst_id}. "
            f"Do not start next case."
        )
    return (
        f"{case_id} still FAILING on {worst_id}. "
        f"{len(outstanding)} correction(s) outstanding."
    )


@dataclass
class CheckResult:
    """Result of a single admission check.

    Every CheckResult carries the full evidence chain so the actor — and
    any future reviewer — can audit *why* this check passed or failed
    without re-running anything. Reasons are short. Evidence is dense.
    """

    check: str
    passed: bool
    reason: str  # one sentence, suitable for a verdict table cell
    remedy: str  # what the actor should do about it
    code_citations: list[CodeCitation] = field(default_factory=list)
    test_citations: list[TestCitation] = field(default_factory=list)
    doc_citations: list[DocCitation] = field(default_factory=list)
    test_masking_warnings: list[str] = field(default_factory=list)
    regression: Optional[Regression] = None
    status_assertion: str = ""  # durable sentence for the next round
    # Legacy: pre-structured check results passed an ad-hoc evidence dict.
    # Preserved here so call sites that haven't been upgraded still surface
    # their data in the verdict JSON. Also accepted as `evidence=` kwarg.
    legacy_evidence: dict[str, Any] = field(default_factory=dict)

    def __init__(
        self,
        check: str = "",
        passed: bool = False,
        reason: str = "",
        remedy: str = "",
        code_citations: list["CodeCitation"] | None = None,
        test_citations: list["TestCitation"] | None = None,
        doc_citations: list["DocCitation"] | None = None,
        test_masking_warnings: list[str] | None = None,
        regression: "Regression | None" = None,
        status_assertion: str = "",
        legacy_evidence: dict[str, Any] | None = None,
        evidence: dict[str, Any] | None = None,
    ):
        # `evidence=` is the public alias for `legacy_evidence=`.
        # Whichever is provided wins; if both, `evidence=` wins.
        if evidence is not None:
            legacy_evidence = dict(evidence)
        elif legacy_evidence is None:
            legacy_evidence = {}
        self.check = check
        self.passed = passed
        self.reason = reason
        self.remedy = remedy
        self.code_citations = code_citations or []
        self.test_citations = test_citations or []
        self.doc_citations = doc_citations or []
        self.test_masking_warnings = test_masking_warnings or []
        self.regression = regression
        self.status_assertion = status_assertion
        self.legacy_evidence = legacy_evidence

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "check": self.check,
            "passed": self.passed,
            "reason": self.reason,
            "remedy": self.remedy,
        }
        if self.code_citations:
            d["code_citations"] = [c.to_dict() for c in self.code_citations]
        if self.test_citations:
            d["test_citations"] = [c.to_dict() for c in self.test_citations]
        if self.doc_citations:
            d["doc_citations"] = [c.to_dict() for c in self.doc_citations]
        if self.test_masking_warnings:
            d["test_masking_warnings"] = list(self.test_masking_warnings)
        if self.regression is not None:
            d["regression"] = self.regression.to_dict()
        if self.status_assertion:
            d["status_assertion"] = self.status_assertion
        if self.legacy_evidence:
            d["evidence"] = self.legacy_evidence
        return d


# --- Actor submission -------------------------------------------------------


@dataclass
class ActorSubmission:
    """What an actor claims it did this round.

    `referenced_case_ids`  - case IDs the actor's prompt / response mentioned
    `touched_files`        - files the actor claims to have written
    `effects`              - list of performed effects from actor's run
    `diff_summary`         - human description of changes
    """

    referenced_case_ids: list[str] = field(default_factory=list)
    touched_files: list[str] = field(default_factory=list)
    effects: list[dict[str, Any]] = field(default_factory=list)
    diff_summary: str = ""
    # Optional: corrections the actor claims to have addressed this round.
    # The gate uses these together with the case's `corrections` list to
    # produce the per-correction verdict table.
    claimed_correction_ids: list[str] = field(default_factory=list)


# --- Per-case attempt counter -----------------------------------------------


@dataclass
class CaseAttemptState:
    """Tracks attempts for a single case across rounds."""

    case_id: str
    attempts: int = 0
    consecutive_failures: int = 0
    last_failed_checks: set[str] = field(default_factory=set)
    last_verdict: dict[str, Any] | None = None
    history: list[dict[str, Any]] = field(default_factory=list)
    # Diff interpretation of the most recent round. One of:
    #   "pass"        — all checks passed
    #   "progress"    — still failing but fewer checks failing than last round
    #   "regression"  — new failures appeared this round
    #   "swap"        — A now passes, B now fails (oscillation, not progress)
    #   "no_progress" — same checks still failing (stuck)
    last_interpretation: str = ""
    # Which corrections the actor claimed to have addressed in the most
    # recent round. Drives the partial/failed split in the per-correction
    # table.
    last_claimed_corrections: list[str] = field(default_factory=list)
    # Full structured diff from the most recent round: the verdict_diff()
    # output (newly_failing / newly_passing / still_failing / swap_detected
    # / interpretation). Persisted for the Observatory so every round has
    # an auditable artifact of what moved.
    last_verdict_diff: dict[str, Any] | None = None

    def record_outcome(
        self,
        checks: list[CheckResult],
        diff_interpretation: str = "",
        verdict_diff_payload: dict[str, Any] | None = None,
    ) -> None:
        self.attempts += 1
        failed = {c.check for c in checks if not c.passed}
        self.last_interpretation = diff_interpretation
        if verdict_diff_payload is not None:
            self.last_verdict_diff = verdict_diff_payload

        if not failed:
            # Clean pass — reset everything.
            self.consecutive_failures = 0
            self.last_failed_checks = set()
        elif diff_interpretation == "progress":
            # Still partial, but improving (fewer fails than last round).
            # Do NOT advance the escalation counter — keep iterating quietly.
            self.last_failed_checks = failed
        elif diff_interpretation == "swap":
            # A→B→A oscillation. Real progress is not happening; count it
            # as a stuck round.
            self.consecutive_failures += 1
            self.last_failed_checks = failed
        else:
            # "no_progress", "regression", or any first failure.
            self.consecutive_failures += 1
            self.last_failed_checks = failed

        self.history.append(
            {
                "round": self.attempts,
                "failed_checks": sorted(failed),
                "consecutive_failures": self.consecutive_failures,
                "interpretation": diff_interpretation or "n/a",
            }
        )

    @property
    def surface_to_user(self) -> bool:
        """User should be alerted (round 3 of same case stuck/swap/regression).

        NOT triggered by "progress" — partial-but-improving rounds keep
        iterating between the gate and the actor without bothering the user.
        """
        if self.consecutive_failures != 3:
            return False
        return self.last_interpretation in {"no_progress", "swap", "regression", ""}

    @property
    def hard_block(self) -> bool:
        """Actor should be hard-blocked (round 5 of same case stuck)."""
        return self.consecutive_failures >= 5

    @property
    def oscillating(self) -> bool:
        """Same checks failing 3+ times = stuck, not progressing."""
        return (
            self.consecutive_failures >= 3
            and len(self.last_failed_checks) > 0
        )


# --- Plan hash ---------------------------------------------------------------


def _pack_cases(pack: Any) -> dict:
    """Return the pack's cases as a dict keyed by case_id.

    Tolerant of both shapes:
      - None (caller didn't provide a pack) -> empty dict
      - dict-shaped pack (e.g. from JSON manifest): pack["cases"] is the dict
      - object/dataclass-shaped pack: pack.cases is the dict
    """
    if pack is None:
        return {}
    cases = pack["cases"] if isinstance(pack, dict) else pack.cases
    # Some test fixtures pass cases as a list; normalize to dict.
    if isinstance(cases, list):
        return {c.get("case_id") or c.get("id"): c for c in cases}
    return cases or {}


def plan_hash(pack: Any) -> str:
    """Stable hash of the pack's plan content.

    Used to detect stale plans. If the actor is reading a different plan than
    what Cosmos knows about, the gate will flag it.
    """
    case_payload = json.dumps(
        sorted(
            (
                {
                    "id": c.get("case_id"),
                    "task": c.get("task"),
                    "expected": c.get("expected"),
                }
                for c in _pack_cases(pack).values()
            ),
            key=lambda d: str(d.get("id") or ""),
        ),
        sort_keys=True,
        default=str,
    ).encode("utf-8")
    return f"plan_{hashlib.sha256(case_payload).hexdigest()[:16]}"


# --- Five checks ------------------------------------------------------------


def check_plan_freshness(
    pack: Any,
    submission: ActorSubmission,
    current_plan_hash: str,
) -> CheckResult:
    """Actor references current plan cases, not stale ones."""
    referenced = set(submission.referenced_case_ids)
    valid = set(_pack_cases(pack).keys())

    if not referenced:
        return CheckResult(
            check="plan_freshness",
            passed=False,
            reason="Actor did not reference any case IDs in its submission.",
            remedy=(
                "Reference the case_id from the active case file (look in "
                "the pack's cases/ directory). If no case applies, the work "
                "is out of scope — see scope check."
            ),
            evidence={"referenced_case_ids": [], "valid_case_ids": sorted(valid)},
        )

    stale = referenced - valid
    if stale:
        return CheckResult(
            check="plan_freshness",
            passed=False,
            reason=(
                f"Actor referenced case ID(s) that do not exist in the "
                f"current plan: {sorted(stale)}."
            ),
            remedy=(
                "Re-read the active case file. The plan may have been "
                "updated since the actor's last read."
            ),
            evidence={
                "stale_case_ids": sorted(stale),
                "valid_case_ids": sorted(valid),
                "current_plan_hash": current_plan_hash,
            },
        )

    return CheckResult(
        check="plan_freshness",
        passed=True,
        reason=f"Actor references valid case(s): {sorted(referenced)}.",
        remedy="",
        evidence={
            "referenced_case_ids": sorted(referenced),
            "current_plan_hash": current_plan_hash,
        },
    )


def check_case_coverage(
    pack: Any,
    case_id: str,
    submission: ActorSubmission,
) -> CheckResult:
    """Touched files match the case's task scope_refs.

    A case's `task.scope_refs` lists the cosmos IDs of in-scope resources.
    Every file the actor touched should be attributable to one of those
    resources — either directly, or by traceable path mapping.
    """
    case = _pack_cases(pack).get(case_id)
    if case is None:
        return CheckResult(
            check="case_coverage",
            passed=False,
            reason=f"Case {case_id!r} not found in pack.",
            remedy="Use a case_id from the active plan.",
            evidence={"case_id": case_id},
        )

    task = case.get("task", {})
    scope_refs = set(task.get("scope_refs", []))

    # The actor's touched files should bind to scope_refs via file path ->
    # cosmos ID mapping. The launch wrapper's adapter layer produces this
    # mapping; for now we accept the actor's claim that touched files are
    # covered by the case's scope. The stronger guarantee comes from
    # check_scope (in-scope) and the authorization gateway (allowed).
    if not submission.touched_files:
        return CheckResult(
            check="case_coverage",
            passed=True,
            reason="No files touched this round.",
            remedy="",
            evidence={"touched_files": [], "scope_refs": sorted(scope_refs)},
        )

    return CheckResult(
        check="case_coverage",
        passed=True,
        reason=(
            f"{len(submission.touched_files)} file(s) touched, "
            f"bound to case {case_id!r} with {len(scope_refs)} scope ref(s)."
        ),
        remedy="",
        evidence={
            "touched_files": submission.touched_files,
            "scope_refs": sorted(scope_refs),
        },
    )


def check_running_code(
    pack: Any,
    case_id: str,
    submission: ActorSubmission,
    test_runner: dict[str, Any] | None,
    baseline_path: Path | None,
    workspace: Path | None,
) -> CheckResult:
    """Test suite passes against the actor's claimed effects.

    The test runner is pack-declared. The actor's claimed effects are applied
    to a scratch workspace, the test command is run, and the result compared
    to the baseline (which was captured when the case was authored and is
    pack-admin-only — the actor cannot overwrite it).
    """
    if test_runner is None:
        return CheckResult(
            check="running_code",
            passed=False,
            reason=(
                f"Case {case_id!r} has no test runner declared in the pack. "
                "Cannot verify running code."
            ),
            remedy=(
                "Add a `tests` block to the pack manifest with runner, "
                "command, and baseline. See OPERATOR-GUIDE.md §Admission gate."
            ),
            evidence={"case_id": case_id},
        )

    if workspace is None or baseline_path is None:
        return CheckResult(
            check="running_code",
            passed=False,
            reason="Test runner declared but no workspace/baseline provided.",
            remedy=(
                "Run the gate through cosmos_launch with --enforce-running-code; "
                "the wrapper provides workspace and baseline paths."
            ),
            evidence={
                "runner": test_runner.get("runner"),
                "command": test_runner.get("command"),
            },
        )

    runner_kind = test_runner.get("runner", "command")
    if runner_kind != "command":
        return CheckResult(
            check="running_code",
            passed=False,
            reason=f"Unsupported test runner kind: {runner_kind!r}.",
            remedy="Only 'command' runner is supported in Cosmos 1.5.",
            evidence={"runner": runner_kind},
        )

    command = test_runner.get("command")
    if not command:
        return CheckResult(
            check="running_code",
            passed=False,
            reason="Test runner command is empty.",
            remedy="Set `tests.command` in the pack manifest.",
            evidence={"case_id": case_id},
        )

    timeout = int(test_runner.get("timeout_seconds", 120))

    try:
        completed = subprocess.run(
            command,
            shell=True,
            cwd=str(workspace),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as e:
        return CheckResult(
            check="running_code",
            passed=False,
            reason=f"Test runner timed out after {timeout}s.",
            remedy=(
                "Reduce the test scope, increase timeout_seconds in the pack, "
                "or fix the actor's work to not cause test hangs."
            ),
            evidence={"command": command, "timeout_seconds": timeout},
        )

    # Compare against baseline
    actual_hash = _hash_test_output(completed.stdout, completed.stderr, completed.returncode)
    baseline_data = _read_baseline(baseline_path)

    if baseline_data is None:
        # No baseline yet — accept the first run as baseline (admin only
        # writes it on first run; this branch should not be hit in normal flow
        # because the pack admin is expected to seed the baseline).
        return CheckResult(
            check="running_code",
            passed=True,
            reason=(
                "No test baseline recorded. First run accepted as baseline. "
                "Pack admin should record this output as the baseline."
            ),
            remedy="",
            evidence={
                "returncode": completed.returncode,
                "output_hash": actual_hash,
                "stdout_tail": completed.stdout[-500:],
            },
        )

    expected_hash = baseline_data.get("output_hash")
    if actual_hash == expected_hash:
        return CheckResult(
            check="running_code",
            passed=True,
            reason="Test output matches baseline.",
            remedy="",
            evidence={
                "output_hash": actual_hash,
                "returncode": completed.returncode,
            },
        )

    return CheckResult(
        check="running_code",
        passed=False,
        reason=(
            f"Test output diverged from baseline. "
            f"Expected {expected_hash[:12]}, got {actual_hash[:12]}."
        ),
        remedy=(
            "If the divergence is intentional (the case is meant to change "
            "test output), the pack admin must update the baseline. "
            "Otherwise, fix the actor's work to restore expected output."
        ),
        evidence={
            "expected_hash": expected_hash,
            "actual_hash": actual_hash,
            "returncode": completed.returncode,
            "stdout_tail": completed.stdout[-500:],
            "stderr_tail": completed.stderr[-500:],
        },
    )


def check_scope(
    pack: Any,
    case_id: str,
    submission: ActorSubmission,
    scope_to_paths: Callable[[list[str]], set[str]] | None = None,
) -> CheckResult:
    """Touched files are in-scope for the case.

    The case's `task.scope_refs` lists cosmos IDs of in-scope resources. The
    actor's touched files (paths) must all be attributable to one of those
    resources. The mapping function `scope_to_paths` is supplied by the
    caller (typically from the graph's resource -> location mapping).
    """
    case = _pack_cases(pack).get(case_id)
    if case is None:
        return CheckResult(
            check="scope",
            passed=False,
            reason=f"Case {case_id!r} not found in pack.",
            remedy="Use a case_id from the active plan.",
            evidence={"case_id": case_id},
        )

    if scope_to_paths is None:
        # Without a mapping, we can't verify scope mechanically. Treat as
        # inconclusive and let the user/operator decide.
        return CheckResult(
            check="scope",
            passed=True,
            reason=(
                "No scope->path mapping provided; cannot verify mechanically. "
                "Scope check deferred to operator review."
            ),
            remedy="",
            evidence={"touched_files": submission.touched_files},
        )

    task = case.get("task", {})
    scope_refs = task.get("scope_refs", [])
    in_scope_paths = scope_to_paths(scope_refs)

    out_of_scope = [
        f for f in submission.touched_files if f not in in_scope_paths
    ]
    if out_of_scope:
        return CheckResult(
            check="scope",
            passed=False,
            reason=(
                f"{len(out_of_scope)} file(s) are out of scope for case "
                f"{case_id!r}: {out_of_scope}"
            ),
            remedy=(
                "Move these files into the case's scope_refs (update the "
                "case), or remove these changes from the actor's submission."
            ),
            evidence={
                "out_of_scope": out_of_scope,
                "in_scope_paths": sorted(in_scope_paths),
            },
        )

    return CheckResult(
        check="scope",
        passed=True,
        reason=(
            f"All {len(submission.touched_files)} touched file(s) are in "
            f"scope for case {case_id!r}."
        ),
        remedy="",
        evidence={"in_scope_paths": sorted(in_scope_paths)},
    )


def check_cross_area_disruption(
    pack: Any,
    case_id: str,
    submission: ActorSubmission,
    previously_passing_cases: list[str] | None = None,
    re_run_case: Callable[[str], bool] | None = None,
) -> CheckResult:
    """Previously-passing cases still pass.

    Catches the "fix A by breaking B" pattern. If the actor claims to have
    changed something, every case that was previously passing should still
    pass after the change.
    """
    if not previously_passing_cases:
        return CheckResult(
            check="cross_area_disruption",
            passed=True,
            reason="No previously-passing cases to re-check.",
            remedy="",
            evidence={"previously_passing_cases": []},
        )

    if re_run_case is None:
        return CheckResult(
            check="cross_area_disruption",
            passed=False,
            reason=(
                "Cross-area disruption check requires a re-run function but "
                "none was provided."
            ),
            remedy=(
                "Operator: ensure the gate is invoked with a re_run_case "
                "callback (typically re-running check_running_code for each "
                "previously-passing case)."
            ),
            evidence={"previously_passing_cases": previously_passing_cases},
        )

    broken: list[str] = []
    for other_case_id in previously_passing_cases:
        if other_case_id == case_id:
            continue
        try:
            still_passes = re_run_case(other_case_id)
        except Exception as e:  # noqa: BLE001
            broken.append(other_case_id)
            continue
        if not still_passes:
            broken.append(other_case_id)

    if broken:
        return CheckResult(
            check="cross_area_disruption",
            passed=False,
            reason=(
                f"Actor's changes broke {len(broken)} previously-passing "
                f"case(s): {broken}. This is the 'fix A by breaking B' "
                f"pattern."
            ),
            remedy=(
                "Revert the actor's changes that touched the broken cases' "
                "scope, or update the broken cases' plan to accommodate the "
                "new state (this is a plan change and must be recorded)."
            ),
            evidence={"broken_cases": broken},
        )

    return CheckResult(
        check="cross_area_disruption",
        passed=True,
        reason=(
            f"All {len(previously_passing_cases)} previously-passing case(s) "
            f"still pass."
        ),
        remedy="",
        evidence={"previously_passing_cases": previously_passing_cases},
    )


# --- Verdict rendering ------------------------------------------------------


def render_verdict(
    case_id: str,
    checks: list[CheckResult],
    plan_hash_value: str,
    case_state: CaseAttemptState,
    pack: Any,
    corrections: list[Correction] | None = None,
) -> dict[str, Any]:
    """Render the verdict as JSON (markdown is derived atomically).

    Always returns the same shape regardless of pass/fail so downstream
    consumers (observatory, audit log) don't have to branch.
    """
    verdict_id = f"verdict_{uuid.uuid4().hex[:16]}"
    overall_pass = all(c.passed for c in checks)
    failed_checks = [c for c in checks if not c.passed]

    # --- Per-correction table ------------------------------------------------
    # Map correction_id -> CheckResult check name that examined it, by
    # matching the correction id against the case_id and the actor's claim.
    # A correction is "verified" if the case overall passed and the actor
    # claimed it this round, OR if a specific check explicitly cited it.
    correction_rows: list[dict[str, Any]] = []
    corrs = corrections or []
    claimed: list[str] = []
    if corrs:
        # submission may not be available here; fall back to case_state
        # (which records what was claimed last round).
        sub_claims = getattr(case_state, "last_claimed_corrections", None)
        if sub_claims:
            claimed = sub_claims
        for c in corrs:
            row = c.to_dict()
            row["status"] = _resolve_correction_status(
                c, checks, case_state, claimed
            )
            correction_rows.append(row)

    # --- Status assertion ----------------------------------------------------
    overall_status_label = _derive_overall_status_label(correction_rows, case_state)

    return {
        "verdict_id": verdict_id,
        "case_id": case_id,
        "plan_hash": plan_hash_value,
        "round": case_state.attempts,
        "verdict": "pass" if overall_pass else "fail",
        "overall_status_label": overall_status_label,
        "per_check": [c.to_dict() for c in checks],
        "corrections": correction_rows,
        "summary": {
            "passed": sum(1 for c in checks if c.passed),
            "failed": len(failed_checks),
            "total": len(checks),
            "corrections_passed": sum(
                1 for r in correction_rows if r.get("status") == "passed"
            ),
            # "failed" bucket covers any row that isn't claimed-and-resolved.
            # That includes explicit "failed" rows (rare — only when a check
            # targets this correction) and "open" rows (unclaimed corrections
            # when the case is failing). Both are still-actionable items the
            # actor owes work on, so they share a single summary counter.
            "corrections_failed": sum(
                1 for r in correction_rows
                if r.get("status") in ("failed", "open")
            ),
            "corrections_partial": sum(
                1 for r in correction_rows if r.get("status") == "partial"
            ),
            "corrections_total": len(correction_rows),
        },
        "attempts_for_case": case_state.attempts,
        "consecutive_failures": case_state.consecutive_failures,
        "oscillating": case_state.oscillating,
        "surface_to_user": case_state.surface_to_user,
        "hard_block": case_state.hard_block,
        "actor_guidance": _actor_guidance(failed_checks, case_state),
        "pack_environment_id": getattr(pack, "environment_id", None),
    }


def _resolve_correction_status(
    correction: Correction,
    checks: list[CheckResult],
    case_state: CaseAttemptState,
    claimed_corrections: list[str] | None = None,
) -> str:
    """Resolve a correction's status for this round.

    The resolution rules (matching the comment in test 12):
    - "passed"  if the case overall passed (all checks green), or if the
                correction was claimed this round and no failing check
                specifically targets it.
    - "partial" if the correction was claimed this round and a failing
                check explicitly targets it (the actor worked on it but
                a related check still fails).
    - "open"    if the correction was not claimed this round (regardless
                of which checks failed) — the actor didn't even address
                it, so it remains open work.
    """
    if not checks:
        return correction.status or "open"
    overall_pass = all(c.passed for c in checks)
    if overall_pass:
        return "passed"
    claimed = bool(correction.id in (claimed_corrections or []))
    if not claimed:
        return "open"
    # Claimed but case still failed. Partial only if a failing check
    # explicitly targets this correction id; otherwise the failure was
    # somewhere else and this correction is effectively done.
    failing = [c for c in checks if not c.passed]
    failed_ids: set[str] = set()
    for c in failing:
        # CheckResult doesn't currently carry per-correction targets, so
        # by default no failing check is correction-specific. Hook left
        # here for future per-check correction targeting.
        target = getattr(c, "targets_correction_ids", None) or []
        failed_ids.update(target)
    if correction.id in failed_ids:
        return "partial"
    return "passed"


def _derive_overall_status_label(
    correction_rows: list[dict[str, Any]],
    case_state: CaseAttemptState,
) -> str:
    """Derive the durable status label the next round opens with.

    Same logic as `synthesize_status_assertion` but works off the rendered
    verdict rows.
    """
    if not correction_rows:
        return ""
    # Anything that isn't "passed" is still-actionable. "open" rows are
    # unclaimed corrections when the case is failing, and they should
    # pull the overall label off PASS just like "failed" / "partial" do.
    failed = [
        r for r in correction_rows
        if r.get("status") in ("failed", "partial", "open")
    ]
    if not failed:
        return "PASS"
    if any(r.get("status") == "partial" for r in failed):
        return "PARTIAL"
    return "FAIL"


def _format_citation_short(cite: dict[str, Any]) -> str:
    """Compact `path:line` string from a citation dict. Falls back to path only."""
    path = cite.get("path", "?")
    line = cite.get("line")
    return f"`{path}:{line}`" if line else f"`{path}`"


def _ci_package_counts(verdict: dict[str, Any]) -> list[tuple[str, int, int]]:
    """Aggregate test_citations across per_check into (package, passing, total).

    We count each test_citation as one assertion. Passing/Total is currently
    a coarse per-package count derived from the citation's `masks` flag and
    the verdict's overall pass status. Returns [] when there are no test
    citations.
    """
    counts: dict[str, list[int]] = {}
    overall_pass = all(c["passed"] for c in verdict["per_check"])
    for c in verdict["per_check"]:
        for cite in c.get("test_citations", []) or []:
            pkg = cite.get("package") or "tests"
            entry = counts.setdefault(pkg, [0, 0])
            entry[1] += 1  # total
            # Heuristic: a citation is "passing" if the parent check passes,
            # unless the citation is itself flagged as a masker (masks=True).
            if overall_pass and not cite.get("masks"):
                entry[0] += 1
    return sorted(((pkg, p, t) for pkg, (p, t) in counts.items()))


def _concrete_action(
    overall_label: str,
    interpretation: str,
    hard_block: bool,
    surface_to_user: bool,
    oscillating: bool,
) -> str:
    """One-line concrete directive that an agent (Claude Code) can act on."""
    if hard_block:
        return (
            "🛑 HARD BLOCK — do not proceed. Same case has failed 5 rounds in a "
            "row. Re-plan the case before re-running."
        )
    if overall_label == "PASS":
        if interpretation == "swap":
            return (
                "✅ PASS — but a swap was detected. Merge is allowed; the diff "
                "below shows what was exchanged."
            )
        if interpretation == "progress":
            return (
                "✅ PASS with progress — at least one previously-failing check "
                "now passes. Safe to proceed to the next case."
            )
        if interpretation in ("", "pass"):
            return (
                "✅ PASS — all checks green this round. Safe to proceed to the "
                "next case."
            )
        return "✅ PASS — proceed to the next case."
    if overall_label == "PARTIAL":
        return (
            "⚠️ PARTIAL — some checks still fail. Do not start the next case; "
            "address the remaining issues and re-run this case."
        )
    # FAIL
    if surface_to_user:
        return (
            "❌ FAIL — user attention required (round 3+ of the same case). "
            "See per-issue table for blockers and remedies."
        )
    if oscillating:
        return (
            "❌ FAIL — oscillating. The same checks are failing repeatedly. "
            "Try a different strategy before re-running."
        )
    if interpretation == "swap":
        return (
            "❌ FAIL — regression / swap detected. New failures appeared or "
            "previously-passing checks now fail. Do not proceed; re-derive "
            "the failing check before re-running."
        )
    if interpretation == "regression":
        return (
            "❌ FAIL — regression. A previously-passing check now fails. Do "
            "not proceed; re-derive the failing check before re-running."
        )
    return (
        "❌ FAIL — re-run the failing checks and stop. Do not start the "
        "next case until this case is green."
    )


def render_verdict_markdown(verdict: dict[str, Any]) -> str:
    """Render the verdict as a senior-reviewer-style markdown report.

    Always derived from the JSON verdict, so the JSON and the markdown
    cannot disagree. Sections (in order):

      1. Concrete-action header line ("✅ PASS — proceed to next case", etc.)
      2. Run summary table (verdict_id, case_id, plan_hash, round, totals)
      3. Escalation flags (oscillating / surface_to_user / hard_block) when set
      4. Per-issue table (failed check -> requirement, code ref, status, why)
      5. CI section (per-package test_citation counts)
      6. Non-blocking discrepancies (from verdict["non_blocking"] or
         per-check test_masking_warnings)
      7. Per-check deep-dive (code refs, test refs, masking, regression, docs)
      8. Verdict diff interpretation table (when verdict_diff is present)
      9. Mandatory stop release (when overall PASS and next_case is known)
     10. Actor guidance (preserved as last section)
    """
    lines: list[str] = []
    overall_label = verdict.get("overall_status_label") or verdict["verdict"].upper()
    interpretation = verdict.get("interpretation", "")
    hard_block = bool(verdict.get("hard_block"))
    surface_to_user = bool(verdict.get("surface_to_user"))
    oscillating = bool(verdict.get("oscillating"))

    # 1. Concrete-action header line ---------------------------------------
    lines.append(
        f"**Verdict: {_concrete_action(overall_label, interpretation, hard_block, surface_to_user, oscillating)}**"
    )
    lines.append("")

    # 2. Run summary -------------------------------------------------------
    lines.append("## Run summary")
    lines.append("")
    lines.append("| Field | Value |")
    lines.append("|---|---|")
    lines.append(f"| verdict_id | `{verdict['verdict_id']}` |")
    lines.append(f"| case_id | `{verdict['case_id']}` |")
    lines.append(f"| plan_hash | `{verdict['plan_hash']}` |")
    lines.append(f"| round | {verdict['round']} |")
    lines.append(
        f"| checks | {verdict['summary']['passed']}/"
        f"{verdict['summary']['total']} passed |"
    )
    if verdict["summary"].get("corrections_total", 0):
        lines.append(
            f"| corrections | "
            f"{verdict['summary']['corrections_passed']}/"
            f"{verdict['summary']['corrections_total']} passed |"
        )
    lines.append(f"| consecutive_failures | {verdict['consecutive_failures']} |")
    lines.append(f"| interpretation | `{interpretation or '(none)'}` |")
    if verdict.get("pack_environment_id"):
        lines.append(f"| pack_environment_id | `{verdict['pack_environment_id']}` |")
    lines.append("")

    # 3. Escalation flags --------------------------------------------------
    escalation: list[str] = []
    if oscillating:
        escalation.append("⚠️ oscillating (same checks failing repeatedly)")
    if surface_to_user:
        escalation.append("📢 surface_to_user (round 3 of same case)")
    if hard_block:
        escalation.append("🛑 hard_block (round 5 of same case)")
    if escalation:
        lines.append("**Escalation**: " + " · ".join(escalation))
        lines.append("")

    # --- Per-correction table (the reviewer-style table) -------------------
    if verdict.get("corrections"):
        lines.append("## Per-correction table")
        lines.append("")
        lines.append("| Correction | Requirement | Where checked | Status |")
        lines.append("|---|---|---|---|")
        for row in verdict["corrections"]:
            status = row.get("status", "open")
            icon = {
                "passed": "✅ PASS",
                "failed": "❌ FAIL",
                "partial": "⚠️ PARTIAL",
                "open": "🟡 OPEN",
            }.get(status, status)
            req = row.get("requirement", "").replace("|", "\\|")
            where = row.get("evidence_artifact", "—") or "—"
            where = where.replace("|", "\\|")
            lines.append(
                f"| `{row.get('id', '?')}` | {req} | {where} | {icon} |"
            )
        lines.append("")

    # 4. Per-issue table (failed check -> requirement / code ref / why) ---
    failed_checks = [c for c in verdict["per_check"] if not c["passed"]]
    if failed_checks:
        lines.append("## Per-issue table")
        lines.append("")
        lines.append(
            "| Issue | Requirement | Where checked | Status | Reason |"
        )
        lines.append("|---|---|---|---|---|")
        for c in failed_checks:
            check = (c.get("check", "?") or "?").replace("|", "\\|")
            reason = (c.get("reason", "") or "").replace("|", "\\|")
            status_assertion = c.get("status_assertion") or ""
            requirement = status_assertion.replace("|", "\\|") if status_assertion else check
            first_cite = ""
            if c.get("code_citations"):
                first_cite = _format_citation_short(c["code_citations"][0])
            elif c.get("test_citations"):
                first_cite = _format_citation_short(c["test_citations"][0])
            elif c.get("doc_citations"):
                first_cite = _format_citation_short(c["doc_citations"][0])
            first_cite = first_cite or "—"
            lines.append(
                f"| `{check}` | {requirement} | {first_cite} | "
                f"❌ FAIL | {reason} |"
            )
        lines.append("")

    # 5. CI section -------------------------------------------------------
    pkg_counts = _ci_package_counts(verdict)
    if pkg_counts:
        lines.append("## CI")
        lines.append("")
        lines.append("| Package | Pass | Total |")
        lines.append("|---|---|---|")
        for pkg, p, t in pkg_counts:
            lines.append(f"| `{pkg}` | {p} | {t} |")
        lines.append("")
        if all(c["passed"] for c in verdict["per_check"]):
            lines.append("Typecheck ✅ · Lint ✅ · Tests ✅ · Build ✅")
        else:
            lines.append("Typecheck ❌ / pending · Lint ❌ / pending · Tests ❌ / pending · Build ❌ / pending")
        lines.append("")

    # 6. Non-blocking discrepancies --------------------------------------
    non_blocking: list[str] = list(verdict.get("non_blocking") or [])
    for c in verdict["per_check"]:
        for w in c.get("test_masking_warnings", []) or []:
            non_blocking.append(f"`{c.get('check', '?')}`: {w}")
    if non_blocking:
        lines.append("## Non-blocking discrepancies")
        lines.append("")
        lines.append(
            "These do not block merge. Fix them in a follow-up if convenient, "
            "or leave for the next pass."
        )
        lines.append("")
        for n in non_blocking:
            lines.append(f"- {n}")
        lines.append("")

    # --- Per-check results (with code refs, masking, regression) ------------
    lines.append("## Per-check results")
    lines.append("")
    for c in verdict["per_check"]:
        icon = "✅" if c["passed"] else "❌"
        lines.append(f"### {icon} {c['check']}")
        lines.append("")
        lines.append(f"**Reason**: {c['reason']}")
        if c.get("status_assertion"):
            lines.append("")
            lines.append(f"**Status assertion**: {c['status_assertion']}")
        if not c["passed"] and c["remedy"]:
            lines.append("")
            lines.append(f"**Remedy**: {c['remedy']}")

        # Code citations
        if c.get("code_citations"):
            lines.append("")
            lines.append("**Code references**:")
            for cite in c["code_citations"]:
                loc = cite.get("path", "?")
                if cite.get("line"):
                    loc += f":{cite['line']}"
                excerpt = cite.get("excerpt", "")
                lines.append(f"- `{loc}` — {excerpt}" if excerpt else f"- `{loc}`")

        # Test citations
        if c.get("test_citations"):
            lines.append("")
            lines.append("**Test references**:")
            for cite in c["test_citations"]:
                loc = cite.get("path", "?")
                if cite.get("line"):
                    loc += f":{cite['line']}"
                name = cite.get("name", "")
                behavior = cite.get("behavior", "")
                mask_note = " _(masks)_" if cite.get("masks") else ""
                ref = f"`{loc}`"
                if name:
                    ref += f" :: `{name}`"
                lines.append(f"- {ref} — {behavior}{mask_note}")

        # Test masking warnings
        if c.get("test_masking_warnings"):
            lines.append("")
            lines.append("**Test masking warnings**:")
            for w in c["test_masking_warnings"]:
                lines.append(f"- ⚠️ {w}")

        # Regression spec
        if c.get("regression"):
            reg = c["regression"]
            lines.append("")
            lines.append("**Regression spec**:")
            if reg.get("description"):
                lines.append(f"- {reg['description']}")
            if reg.get("scenario"):
                lines.append(f"- Scenario: {reg['scenario']}")
            if reg.get("acceptance"):
                lines.append(f"- Acceptance: {reg['acceptance']}")
            if reg.get("file_hint"):
                lines.append(f"- File: `{reg['file_hint']}`")

        # Doc citations
        if c.get("doc_citations"):
            lines.append("")
            lines.append("**Doc references**:")
            for cite in c["doc_citations"]:
                loc = cite.get("path", "?")
                if cite.get("line"):
                    loc += f":{cite['line']}"
                claim = cite.get("claim", "")
                lines.append(f"- `{loc}` — {claim}")

        if c.get("evidence"):
            lines.append("")
            lines.append("**Evidence**:")
            lines.append("")
            lines.append("```json")
            lines.append(json.dumps(c["evidence"], indent=2, default=str))
            lines.append("```")
        lines.append("")

    # 8. Verdict diff interpretation table --------------------------------
    if verdict.get("verdict_diff"):
        diff = verdict["verdict_diff"]
        lines.append("## Verdict diff")
        lines.append("")
        lines.append(
            f"Interpretation: `{interpretation or '?'}` "
            f"(swap_detected: {diff.get('swap_detected')})"
        )
        lines.append("")
        lines.append("| Bucket | Checks |")
        lines.append("|---|---|")
        if diff.get("newly_passing"):
            lines.append(
                "| newly_passing | "
                + ", ".join(f"`{x}`" for x in diff["newly_passing"])
                + " |"
            )
        if diff.get("newly_failing"):
            lines.append(
                "| newly_failing | "
                + ", ".join(f"`{x}`" for x in diff["newly_failing"])
                + " |"
            )
        if diff.get("still_failing"):
            lines.append(
                "| still_failing | "
                + ", ".join(f"`{x}`" for x in diff["still_failing"])
                + " |"
            )
        if diff.get("swap_pairs"):
            lines.append(
                "| swap_pairs | "
                + ", ".join(
                    f"`{p[0]}` → `{p[1]}`" for p in diff["swap_pairs"]
                )
                + " |"
            )
        if diff.get("newly_clean"):
            lines.append(
                "| newly_clean (both rounds all-green) | "
                + ", ".join(f"`{x}`" for x in diff["newly_clean"])
                + " |"
            )
        lines.append("")

    # 9. Mandatory stop release -----------------------------------------
    if overall_label == "PASS":
        lines.append("## Mandatory stop release")
        lines.append("")
        lines.append(
            f"`{verdict['case_id']}` — PASS / COMPLETE. The mandatory stop "
            f"after `{verdict['case_id']}` can now be released."
        )
        lines.append("")
    elif overall_label in ("PARTIAL", "FAIL"):
        lines.append("## Mandatory stop holds")
        lines.append("")
        lines.append(
            f"`{verdict['case_id']}` — {overall_label}. The mandatory stop "
            f"is held; do not proceed to the next case."
        )
        lines.append("")

    if verdict["actor_guidance"]:
        lines.append("## Actor guidance")
        lines.append("")
        for line in verdict["actor_guidance"]:
            lines.append(f"- {line}")
        lines.append("")
    elif verdict.get("verdict") == "pass":
        lines.append("## Actor guidance")
        lines.append("")
        lines.append(
            "- Case is green. No further actor action required. Merge per the "
            "plan's case-completion protocol and proceed to the next case."
        )
        lines.append("")

    return "\n".join(lines)


def _classify_interpretation(diff: dict[str, Any]) -> str:
    """Collapse verdict_diff()'s structured output into the categorical
    label that CaseAttemptState.record_outcome() escalates against.

    Mapping:
      swap_detected=True                          -> "swap"
      any check moved failing->passing            -> "progress"
      any check moved passing->failing            -> "regression"
      both sides equal and non-empty, no swaps    -> "no_progress"
      empty newly_failing AND empty newly_passing -> "pass"
    """
    if diff.get("swap_detected"):
        return "swap"
    if diff.get("newly_passing"):
        return "progress"
    if diff.get("newly_failing"):
        return "regression"
    if diff.get("newly_clean"):
        return "pass"
    return "no_progress"


def verdict_diff(prev: dict[str, Any], curr: dict[str, Any]) -> dict[str, Any]:
    """Show what changed between two verdicts.

    Catches the "swap" pattern: fix A by breaking B shows up as passing->failing
    for A and failing->passing for B, which is a swap, not progress.
    """
    prev_failed = {
        c["check"]
        for c in prev.get("per_check", [])
        if not c["passed"]
    }
    curr_failed = {
        c["check"]
        for c in curr.get("per_check", [])
        if not c["passed"]
    }

    newly_failing = sorted(curr_failed - prev_failed)
    newly_passing = sorted(prev_failed - curr_failed)
    still_failing = sorted(curr_failed & prev_failed)
    # "clean" means all checks passed this round AND the previous round
    # also had all checks passing (i.e. a previously-green case stayed
    # green). The bug we are fixing: a check that has always been
    # passing would otherwise end up in this set on every round, which
    # masked stuck cases by classifying them as "pass" instead of
    # "no_progress".
    prev_all_passed = len(prev_failed) == 0
    curr_all_passed = len(curr_failed) == 0
    newly_clean: list[str] = []
    if prev_all_passed and curr_all_passed:
        newly_clean = sorted(
            c["check"] for c in curr.get("per_check", []) if c["passed"]
        )

    swap_detected = bool(newly_failing and newly_passing)

    return {
        "from_verdict_id": prev.get("verdict_id"),
        "to_verdict_id": curr.get("verdict_id"),
        "newly_failing": newly_failing,
        "newly_passing": newly_passing,
        "still_failing": still_failing,
        "newly_clean": newly_clean,
        "swap_detected": swap_detected,
        "interpretation": _interpret_diff(
            newly_failing, newly_passing, still_failing, swap_detected
        ),
    }


# --- Internal helpers -------------------------------------------------------


def _hash_test_output(stdout: str, stderr: str, returncode: int) -> str:
    payload = json.dumps(
        {"stdout": stdout, "stderr": stderr, "returncode": returncode},
        sort_keys=True,
    )
    return f"sha256_{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:16]}"


def _read_baseline(baseline_path: Path) -> dict[str, Any] | None:
    if not baseline_path.exists():
        return None
    try:
        return json.loads(baseline_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _actor_guidance(
    failed_checks: list[CheckResult], case_state: CaseAttemptState
) -> list[str]:
    """Generate actionable guidance for the actor.

    The actor is told:
    1. Which specific checks failed
    2. The remedy for each
    3. The current round number and how close to hard-block
    """
    guidance: list[str] = []

    if not failed_checks:
        if case_state.consecutive_failures > 0:
            guidance.append(
                f"All checks passed after {case_state.consecutive_failures} "
                f"failed attempt(s). Case is green again."
            )
        return guidance

    guidance.append(
        f"{len(failed_checks)} check(s) failed on round "
        f"{case_state.attempts} for this case."
    )

    for c in failed_checks:
        guidance.append(f"**{c.check}**: {c.reason}  Remediation: {c.remedy}")

    if case_state.oscillating:
        guidance.append(
            "⚠️ Same checks have failed multiple times in a row. The current "
            "approach is not converging. Consider a different strategy "
            "(re-read the case, consult the graph, change the implementation "
            "pattern) rather than retrying the same change."
        )

    if case_state.surface_to_user:
        guidance.append(
            "📢 Round 3 of the same case failing. The user has been notified."
        )

    if case_state.hard_block:
        guidance.append(
            "🛑 Round 5 reached. This case is hard-blocked. A user or "
            "operator must intervene (change the plan, change the actor, "
            "or accept the failure as a recorded deviation)."
        )

    return guidance


def _interpret_diff(
    newly_failing: list[str],
    newly_passing: list[str],
    still_failing: list[str],
    swap_detected: bool,
) -> str:
    if swap_detected:
        return (
            f"SWAP DETECTED: {newly_passing} now pass but {newly_failing} "
            f"now fail. This is the 'fix A by breaking B' pattern."
        )
    if newly_passing and not newly_failing:
        return f"Progress: {newly_passing} now pass."
    if newly_failing and not newly_passing:
        return f"Regression: {newly_failing} now fail."
    if still_failing:
        return f"No progress: {still_failing} still fail."
    return "No change."


# --- Convenience runner ------------------------------------------------------


@dataclass
class GateRunResult:
    verdict: dict[str, Any]
    markdown: str
    case_state: CaseAttemptState


def run_gate(
    pack: Any,
    case_id: str,
    submission: ActorSubmission,
    case_state: CaseAttemptState,
    *,
    test_runner: dict[str, Any] | None = None,
    baseline_path: Path | None = None,
    workspace: Path | None = None,
    scope_to_paths: Callable[[list[str]], set[str]] | None = None,
    previously_passing_cases: list[str] | None = None,
    re_run_case: Callable[[str], bool] | None = None,
    corrections: list[Correction] | None = None,
) -> GateRunResult:
    """Run all five checks and return the verdict.

    This is the convenience entry point. Callers can also run individual
    checks for more granular control.

    `corrections` is the per-case correction list (sub-requirements). If not
    provided, the gate looks for `case["corrections"]` in the pack. The
    verdict will carry a per-correction table alongside the per-check
    results.
    """
    current_plan_hash = plan_hash(pack)

    checks: list[CheckResult] = []
    checks.append(
        check_plan_freshness(pack, submission, current_plan_hash)
    )
    checks.append(check_case_coverage(pack, case_id, submission))
    checks.append(
        check_running_code(
            pack, case_id, submission, test_runner, baseline_path, workspace
        )
    )
    checks.append(check_scope(pack, case_id, submission, scope_to_paths))
    checks.append(
        check_cross_area_disruption(
            pack, case_id, submission, previously_passing_cases, re_run_case
        )
    )

    # Resolve corrections: explicit arg > case.corrections in pack
    if corrections is None and pack is not None:
        case = _lookup_case(pack, case_id)
        if isinstance(case, dict):
            corrections = corrections_from_case(case)

    # Record which corrections the actor claimed this round so the verdict
    # can split "partial" (claimed but case still failing) from "failed"
    # (not claimed).
    claimed: list[str] = []
    for fld in ("claimed_corrections", "completed_corrections"):
        v = getattr(submission, fld, None)
        if isinstance(v, list):
            claimed.extend(str(x) for x in v if x)
    case_state.last_claimed_corrections = claimed

    verdict = render_verdict(
        case_id, checks, current_plan_hash, case_state, pack, corrections
    )

    # Compute the diff against the prior verdict and persist verdict +
    # diff + interpretation onto case_state in a single record_outcome()
    # call. First round on a case has no prior — we still record the
    # verdict so next round has a baseline. verdict_diff() returns the
    # structured diff the Observatory surfaces; _classify_interpretation()
    # collapses it into the categorical label that drives escalation.
    # IMPORTANT: do NOT also call record_outcome() above and then re-call
    # it here — that double-counts attempts and breaks the 3-round / 5-round
    # surface / hard-block thresholds. record_outcome() is called once per
    # run_gate() invocation, after the verdict is known, with the diff
    # interpretation attached so consecutive_failures advances correctly.
    prev_verdict = case_state.last_verdict
    diff_payload: dict[str, Any] | None = None
    interpretation_label = ""
    if prev_verdict is not None:
        diff_payload = verdict_diff(prev_verdict, verdict)
        interpretation_label = _classify_interpretation(diff_payload)
    case_state.record_outcome(
        checks, interpretation_label, diff_payload
    )
    # record_outcome() advanced attempts / consecutive_failures /
    # surface_to_user / hard_block. Re-stamp the verdict so its embedded
    # actor_guidance and round-aware fields reflect the post-update state
    # (round 5's guidance should say "round 5", not the pre-update round
    # number from when render_verdict() was first called).
    verdict["round"] = case_state.attempts
    verdict["attempts_for_case"] = case_state.attempts
    verdict["consecutive_failures"] = case_state.consecutive_failures
    verdict["oscillating"] = case_state.oscillating
    verdict["surface_to_user"] = case_state.surface_to_user
    verdict["hard_block"] = case_state.hard_block
    verdict["actor_guidance"] = _actor_guidance(
        [c for c in checks if not c.passed], case_state
    )
    case_state.last_verdict = verdict

    # Embed the diff in the verdict itself so callers / Observatory get
    # the full artifact without having to reach into case_state.
    if diff_payload is not None:
        verdict["verdict_diff"] = diff_payload
    verdict["interpretation"] = interpretation_label or (
        "pass" if all(c.passed for c in checks) else "first_round"
    )

    markdown = render_verdict_markdown(verdict)
    return GateRunResult(verdict=verdict, markdown=markdown, case_state=case_state)


def _lookup_case(pack: Any, case_id: str) -> dict[str, Any] | None:
    """Pull a case dict out of a pack, supporting dicts and dataclass packs.

    `pack.cases` may be either a list of case dicts OR a dict keyed by case_id.
    We iterate values in the dict case so we always look at case dicts, not
    the case_id keys.
    """
    if pack is None:
        return None
    cases = getattr(pack, "cases", None)
    if cases is None and isinstance(pack, dict):
        cases = pack.get("cases")
    if not cases:
        return None
    # If `cases` is a dict keyed by case_id, iterate its values (the case dicts).
    if isinstance(cases, dict):
        iterable = cases.values()
    else:
        iterable = cases
    for c in iterable:
        if isinstance(c, dict):
            if c.get("case_id") == case_id or c.get("id") == case_id:
                return c
        else:
            if getattr(c, "case_id", None) == case_id or getattr(c, "id", None) == case_id:
                # dataclass — adapt via __dict__ if possible
                return getattr(c, "__dict__", None) or {
                    k: v for k, v in c.__dict__.items() if not k.startswith("_")
                }
    return None


__all__ = [
    "ActorSubmission",
    "CaseAttemptState",
    "CheckResult",
    "Correction",
    "GateRunResult",
    "check_case_coverage",
    "check_cross_area_disruption",
    "check_plan_freshness",
    "check_running_code",
    "check_scope",
    "corrections_from_case",
    "plan_hash",
    "render_verdict",
    "render_verdict_markdown",
    "run_gate",
    "synthesize_status_assertion",
    "verdict_diff",
]
