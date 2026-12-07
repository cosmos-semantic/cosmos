"""Scorecard (owner decision, 2026-10-10): every milestone records before/after numbers; a feature that moves none
gets parked.

Runs are appended to one file (default ``~/.cosmos/scorecard/runs.jsonl``, or ``COSMOS_SCORECARD_FILE``, or ``--file``), one JSON
object per line, with a timestamp. ``show`` prints the trend per metric. Metric definitions are fixed here so that
the numbers stay comparable across milestones.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

SCHEMA = "cosmos.scorecard-run/1"
SCORECARD_ENV = "COSMOS_SCORECARD_FILE"


def default_file() -> Path:
    """Where runs are recorded: outside every repository, so that no check or demo writes into a repo it judges
    (the repo's scorecard/runs.jsonl is frozen history). ``COSMOS_SCORECARD_FILE`` overrides it."""
    override = os.environ.get(SCORECARD_ENV)
    return Path(override) if override else Path.home() / ".cosmos" / "scorecard" / "runs.jsonl"

METRICS: dict[str, dict[str, str]] = {
    "right_context_hit_rate": {
        "label": "right-context hit rate (fixed + hidden tasks)", "unit": "%", "better": "higher",
        "source": "scripts/demo/m3_quality.ps1"},
    "memory_recall_fresh_session": {
        "label": "memory recall in a fresh session", "unit": "%", "better": "higher",
        "source": "scripts/demo/m5_continuity.ps1 (step d), m4_remember.ps1"},
    "unprompted_use": {
        "label": "unprompted Cosmos use (per model)", "unit": "%", "better": "higher",
        "source": "scripts/demo/m5_continuity.ps1 (step f)"},
    "time_to_first_context": {
        "label": "time to first useful context (warm bind)", "unit": "s", "better": "lower",
        "source": "scripts/demo/m5z_autodetect.ps1"},
    "setup_steps_new_project": {
        "label": "setup steps for a new project (after install)", "unit": "steps", "better": "lower",
        "source": "scripts/demo/m5z_autodetect.ps1"},
    "owner_clicks_per_merge": {
        "label": "owner clicks per merge (baseline 1)", "unit": "clicks", "better": "lower",
        "source": "scripts/demo/g_gate.ps1 (merges that needed no click)"},
    "gate_minutes_per_pr": {
        "label": "merge gate minutes per PR", "unit": "min", "better": "lower",
        "source": "scripts/demo/g_gate.ps1"},
    "minutes_to_catch_stuck_agent": {
        "label": "minutes before a stuck agent is caught", "unit": "min", "better": "lower",
        "source": "scripts/demo/w_watchdog.ps1 (scaled to production defaults)"},
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def record(metric: str, value: float, *, file: Path, model: Optional[str] = None, milestone: Optional[str] = None,
           note: str = "", context: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    if metric not in METRICS:
        raise ValueError(f"unknown metric {metric!r}; known: {', '.join(METRICS)}")
    run = {"schema": SCHEMA, "at": _now(), "metric": metric, "value": float(value), "model": model,
           "milestone": milestone, "note": note}
    if context is not None:
        run["context"] = context
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(run) + "\n")
    return run


def _schema_error(run: Any) -> Optional[str]:
    if not isinstance(run, dict):
        return "expected a JSON object"
    if run.get("schema") != SCHEMA:
        return f"schema must be {SCHEMA!r}"
    if not isinstance(run.get("at"), str) or not run["at"].strip():
        return "at must be a non-empty string"
    metric = run.get("metric")
    if not isinstance(metric, str) or (metric not in METRICS and metric != ATTEMPT_METRIC):
        return "metric is missing or unknown"
    if "value" not in run:
        return "value is missing"
    value = run["value"]
    if not (metric == ATTEMPT_METRIC and value is None) and (isinstance(value, bool) or not isinstance(value, (int, float))):
        return "value must be numeric (or null for a gate attempt)"
    if value is not None:
        try:
            finite = math.isfinite(value)
        except OverflowError:
            finite = False
        if not finite:
            return "value must be finite"
    if "context" in run and not isinstance(run["context"], dict):
        return "context must be an object when present"
    return None


def load(file: Path, *, diagnostics: Optional[list[str]] = None) -> list[dict[str, Any]]:
    """Retain valid rows and isolate each bad JSONL line; callers displaying or certifying evidence collect diagnostics."""
    if not file.is_file():
        return []
    runs = []

    def invalid(line_number: int, reason: str) -> None:
        if diagnostics is not None:
            diagnostics.append(f"{file}: line {line_number}: {reason}")

    for line_number, line in enumerate(file.read_bytes().splitlines(), 1):
        if not line.strip():
            continue
        try:
            run = json.loads(line.decode("utf-8"))
        except UnicodeDecodeError:
            invalid(line_number, "invalid UTF-8")
            continue
        except json.JSONDecodeError as error:
            invalid(line_number, f"invalid JSON: {error.msg}")
            continue
        except ValueError as error:
            invalid(line_number, f"invalid JSON: {error}")
            continue
        reason = _schema_error(run)
        if reason is not None:
            invalid(line_number, f"schema-invalid row: {reason}")
            continue
        runs.append(run)
    return runs


GATE_TARGET_TYPICAL_MIN = 5.0  # F-015: a typical PR is checked in this many minutes or less ...
GATE_TARGET_WORST_MIN = 10.0  # ... and the worst case in this many
_MINUTES = re.compile(r"^Minutes:\s*([0-9.]+)\s*$", re.MULTILINE)
REAL_GATE_ORIGIN = "canonical-github-runtime"


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


def gate_engine_identity(code_root: Path) -> Optional[str]:
    """Stable judging code, including its repository import closure; bookkeeping-only commits keep this identity."""
    from tools import cosmos_gate_fast as fast
    try:
        entries = fast.tree_entries(code_root)
        if entries is None:
            return None
        files = fast.own_code({"module": "tools/cosmos_gate.py", "argv": []}, entries, code_root)
        if not files:
            return None
        return _digest({"imports": files, "gate": fast.gate_hashes(code_root)})
    except Exception:
        return None


def gate_cohort_key(context: dict[str, Any]) -> Optional[str]:
    fields = {name: context.get(name) for name in ("engine_sha256", "profile_sha256", "interpreter_sha256")}
    if any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value) for value in fields.values()):
        return None
    return _digest(fields)


def gate_runtime_context(code_root: Path, profile_sha256: str, runtime_sha: str) -> dict[str, Any]:
    """Actual running gate interpreter, rather than a CLI observer's interpreter. Caller establishes runtime/forge origin."""
    executable = Path(sys.executable).resolve()
    interpreter = {"executable": str(executable), "binary_sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
                   "version": sys.version, "implementation": sys.implementation.name,
                   "cache_tag": sys.implementation.cache_tag}
    context = {"engine_sha256": gate_engine_identity(code_root), "profile_sha256": profile_sha256,
               "interpreter_sha256": _digest(interpreter), "interpreter": interpreter, "runtime_sha": runtime_sha}
    context["cohort_sha256"] = gate_cohort_key(context)
    return context


ATTEMPT_METRIC = "gate_attempt"  # the life of one real judgment: started, then measured, closed or broken


def _append_attempt_event(event: str, context: dict[str, Any], *, file: Optional[Path], note: str) -> dict[str, Any]:
    """An attempt event. It has no duration of its own (value None), so it is kept apart from gate_minutes_per_pr, whose
    every value is a measured number of minutes."""
    run = {"schema": SCHEMA, "at": _now(), "metric": ATTEMPT_METRIC, "event": event, "value": None, "model": None,
           "milestone": "F-015", "note": note, "context": context}
    path = file or default_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(run) + "\n")
        handle.flush()
        os.fsync(handle.fileno())  # the start must survive the judging process being killed a moment later
    return run


def begin_gate_attempt(context: Optional[dict[str, Any]], *, pr: int, sha: str,
                       file: Optional[Path] = None) -> Optional[str]:
    """Persist a real judgment's identity before it is evaluated, and return it. An attempt that never records an end
    (the process was killed, the machine stopped) stays started and unmatched: incomplete, of unknown duration."""
    if (context or {}).get("origin") != REAL_GATE_ORIGIN:
        return None
    attempt = uuid.uuid4().hex
    _append_attempt_event("start", {**(context or {}), "attempt": attempt, "pr": pr, "candidate_sha": sha}, file=file,
                          note="a real gate judgment started")
    return attempt


def close_gate_attempt(context: Optional[dict[str, Any]], *, attempt: str, outcome: str,
                       file: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """End an attempt that completed without being a duration measurement (a refusal, a lessons PR, no required check)."""
    if (context or {}).get("origin") != REAL_GATE_ORIGIN or not attempt:
        return None
    return _append_attempt_event("closed", {**(context or {}), "attempt": attempt, "outcome": outcome}, file=file,
                                 note="the judgment completed; it is not a duration measurement")


def record_gate_attempt(result: dict[str, Any], *, file: Optional[Path] = None,
                        attempt: Optional[str] = None) -> Optional[dict[str, Any]]:
    """Append every real positive-duration judgment, including failures. Never reinterpret a demo as a gate round."""
    context = result.get("runtime_context") or {}
    if (context.get("origin") != REAL_GATE_ORIGIN or result.get("refused") or result.get("dry_run")
            or result.get("governance_only") or result.get("owned") == "lessons"):
        return None
    minutes = float(result.get("minutes", 0))
    checks = [c for c in result.get("checks", []) if c.get("kind") == "required"]
    if not math.isfinite(minutes) or minutes <= 0 or not any(c.get("class") != "governance" for c in checks):
        return None
    reused = sum(str(c.get("tail", "")).startswith("re-used:") for c in checks)
    observed = {**context, "pr": result["pr"], "candidate_sha": result["sha"], "verdict": result["verdict"],
                "required_complete": all(c.get("status") in ("pass", "fail", "not-applicable") for c in checks),
                "pass_reused": reused, "required_observations": len(checks), "install_cache_condition": "not recorded"}
    if attempt:
        observed["attempt"] = attempt
    return record("gate_minutes_per_pr", minutes, file=file or default_file(), milestone="F-015",
                  note="actual installed gate judgment; failed and incomplete attempts retained", context=observed)


def record_gate_interruption(context: Optional[dict[str, Any]], *, pr: int, sha: str, minutes: float, error: str,
                             file: Optional[Path] = None, attempt: Optional[str] = None) -> Optional[dict[str, Any]]:
    """A real judgment that raised after it started is an attempt as well: it is appended as a failed, incomplete
    observation for its cohort, so a cohort never meets its targets because the attempts that broke were left out.
    When its elapsed time is not a measured positive number, it is recorded as unknown (no minutes are invented)."""
    if (context or {}).get("origin") != REAL_GATE_ORIGIN:
        return None
    observed = {**(context or {}), "pr": pr, "candidate_sha": sha, "verdict": "error", "required_complete": False,
                "pass_reused": 0, "required_observations": 0, "install_cache_condition": "not recorded",
                "interrupted": str(error)[:300]}
    if attempt:
        observed["attempt"] = attempt
    try:
        minutes = float(minutes)
    except (TypeError, ValueError):
        minutes = float("nan")
    if not math.isfinite(minutes) or minutes <= 0:
        return _append_attempt_event("error", {**observed, "duration_unknown": True}, file=file,
                                     note="the judgment raised after it started; its duration is unknown")
    return record("gate_minutes_per_pr", minutes, file=file or default_file(), milestone="F-015",
                  note="actual installed gate judgment that raised after it started; kept as failed and incomplete",
                  context=observed)


def _minutes_statistics(minutes: list[float]) -> dict[str, Any]:
    minutes = sorted(minutes)
    if not minutes:
        return {"runs": 0}
    median = minutes[len(minutes) // 2]
    return {"runs": len(minutes), "median": median, "p90": minutes[min(len(minutes) - 1, int(0.9 * len(minutes)))],
            "worst": minutes[-1], "typical_target": GATE_TARGET_TYPICAL_MIN, "worst_target": GATE_TARGET_WORST_MIN,
            "meets_targets": median <= GATE_TARGET_TYPICAL_MIN and minutes[-1] <= GATE_TARGET_WORST_MIN}


def gate_minutes_cohort_summary(runs: list[dict[str, Any]], context: dict[str, Any], *,
                                evidence_diagnostics: Optional[list[str]] = None) -> dict[str, Any]:
    """All attributed attempts for one explicit engine/profile/interpreter, never a best-run or success-only slice."""
    key = gate_cohort_key(context)
    selected, unattributed, other = [], 0, 0
    starts: list[str] = []
    ended: set[str] = set()
    unknown_errors = 0
    for run in runs:
        if run.get("metric") == ATTEMPT_METRIC:
            actual = run.get("context") or {}
            if key is None or gate_cohort_key(actual) != key or actual.get("origin") != REAL_GATE_ORIGIN:
                continue
            if run.get("event") == "start":
                starts.append(str(actual.get("attempt")))
            else:
                ended.add(str(actual.get("attempt")))
                unknown_errors += bool(run.get("event") == "error" and actual.get("duration_unknown"))
            continue
        if run.get("metric") != "gate_minutes_per_pr":
            continue
        actual = run.get("context") or {}
        try:
            value = float(run["value"])
        except (ValueError, TypeError, KeyError):
            value = float("nan")
        if (actual.get("origin") != REAL_GATE_ORIGIN or not gate_cohort_key(actual)
                or not isinstance(actual.get("runtime_sha"), str)
                or not re.fullmatch(r"[0-9a-f]{40,64}", actual["runtime_sha"])
                or not math.isfinite(value) or value <= 0):
            unattributed += 1
        elif key is not None and gate_cohort_key(actual) == key:
            selected.append(run)
        else:
            other += 1
    summary = _minutes_statistics([float(run["value"]) for run in selected])
    ended |= {str(run["context"]["attempt"]) for run in selected if run["context"].get("attempt")}
    unmatched = sum(attempt not in ended for attempt in starts)  # started, never measured, closed or broken: killed
    unknown = unknown_errors + unmatched
    incomplete = sum(not run["context"].get("required_complete") for run in selected)
    # an attempt of unknown duration, measured or not, means the cohort's timings are not the whole story
    diagnostics = list(evidence_diagnostics or [])
    summary["meets_targets"] = bool(summary.get("meets_targets")) and not incomplete and not unknown and not diagnostics
    return {**summary, "cohort_sha256": key, "incomplete_attempts": incomplete + unknown,
            "attempts_started": len(starts), "unmatched_starts": unmatched, "unknown_duration_attempts": unknown,
            "failed_attempts": sum(run["context"].get("verdict") != "success" for run in selected) + unknown_errors,
            "no_pass_reuse_attempts": sum(not run["context"].get("pass_reused") for run in selected),
            "with_pass_reuse_attempts": sum(bool(run["context"].get("pass_reused")) for run in selected),
            "runtime_shas": sorted({run["context"]["runtime_sha"] for run in selected}),
            "unattributed_or_demo_runs": unattributed, "other_cohort_runs": other,
            "evidence_errors": len(diagnostics), "evidence_diagnostics": diagnostics}


def gate_minutes_summary(evidence_dir: Path) -> dict[str, Any]:
    """F-015 gate_minutes_per_pr, measured on the real gate: the Minutes line of every evidence file the gate wrote for a PR it
    ran checks on (a refusal that ran nothing reports 0 minutes and is not a measurement). Median, 90th percentile and
    worst, against the targets."""
    minutes: list[float] = []
    if evidence_dir.is_dir():
        for path in evidence_dir.glob("*.md"):
            match = _MINUTES.search(path.read_text(encoding="utf-8", errors="replace"))
            if match and float(match.group(1)) > 0:
                minutes.append(float(match.group(1)))
    return _minutes_statistics(minutes)


def gate_minutes_line(summary: dict[str, Any]) -> str:
    if not summary.get("runs"):
        return "gate minutes per PR: no judged PR in the gate's evidence yet"
    verdict = "meets the targets" if summary["meets_targets"] else "does NOT meet the targets"
    return (f"gate minutes per PR (real rounds): median {summary['median']:g}, 90th percentile {summary['p90']:g}, worst "
            f"{summary['worst']:g} over {summary['runs']} judged PR(s); targets {summary['typical_target']:g} typical and "
            f"{summary['worst_target']:g} worst: {verdict}")


def _evidence_lines(diagnostics: list[str]) -> list[str]:
    if not diagnostics:
        return []
    return [*(f"scorecard evidence error: {diagnostic}" for diagnostic in diagnostics),
            f"target certification blocked: {len(diagnostics)} unreadable or schema-invalid scorecard row(s)"]


def gate_cohort_lines(runs: list[dict[str, Any]], engine_sha256: str, profile_sha256: str, *,
                      evidence_diagnostics: Optional[list[str]] = None) -> list[str]:
    """Show every interpreter cohort for the installed engine/profile, rather than choosing an observer's Python."""
    contexts = {}
    for run in runs:
        context = run.get("context") or {}
        key = gate_cohort_key(context)
        # attempt events open a cohort too: a judgment that started and was killed is shown before any measured one
        if (run.get("metric") in ("gate_minutes_per_pr", ATTEMPT_METRIC) and context.get("origin") == REAL_GATE_ORIGIN and key
                and context.get("engine_sha256") == engine_sha256 and context.get("profile_sha256") == profile_sha256):
            contexts[key] = context
    lines = []
    for key, context in sorted(contexts.items()):
        summary = gate_minutes_cohort_summary(runs, context, evidence_diagnostics=evidence_diagnostics)
        lines.append(f"runtime cohort {key[:12]}: {gate_minutes_line(summary)}; "
                     f"failed attempts {summary['failed_attempts']}, incomplete {summary['incomplete_attempts']}; "
                     f"no pass reuse {summary['no_pass_reuse_attempts']}, with pass reuse {summary['with_pass_reuse_attempts']}. "
                     f"Unattributed/demo runs {summary['unattributed_or_demo_runs']}, other cohorts {summary['other_cohort_runs']}. "
                     "Install cold/warm conditions must be evidenced separately; they are not inferred from a fast clock.")
    if not lines:
        lines = ["runtime cohort: no attributed real gate attempt for the installed engine/profile yet"]
    lines.extend(_evidence_lines(list(evidence_diagnostics or [])))
    return lines


def trend_text(file: Path) -> str:
    diagnostics: list[str] = []
    runs = load(file, diagnostics=diagnostics)
    lines = [f"scorecard: {file} ({len(runs)} runs)", *_evidence_lines(diagnostics)]
    for metric, spec in METRICS.items():
        mine = [r for r in runs if r["metric"] == metric]
        if not mine:
            lines.append(f"  {spec['label']}: no runs yet")
            continue
        first, latest = mine[0], mine[-1]
        arrow = "="
        if len(mine) > 1 and latest["value"] != first["value"]:
            better = (latest["value"] > first["value"]) == (spec["better"] == "higher")
            arrow = "improved" if better else "worse"
        lines.append(f"  {spec['label']} [{spec['unit']}]: first {first['value']:g} ({first['at']}), "
                     f"latest {latest['value']:g} ({latest['at']}){', ' + arrow if arrow != '=' else ''}, "
                     f"{len(mine)} run(s)")
        for run in mine[-3:]:
            tag = f" model={run['model']}" if run.get("model") else ""
            tag += f" milestone={run['milestone']}" if run.get("milestone") else ""
            note = f" - {run['note']}" if run.get("note") else ""
            lines.append(f"      {run['at']} {run['value']:g}{spec['unit']}{tag}{note}")
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos scorecard", description="record and show the milestone scorecard")
    sub = parser.add_subparsers(dest="command", required=True)
    rec = sub.add_parser("record", help="record one run of a metric")
    rec.add_argument("--metric", required=True, choices=sorted(METRICS))
    rec.add_argument("--value", type=float, required=True)
    rec.add_argument("--model", default=None)
    rec.add_argument("--milestone", default=None)
    rec.add_argument("--note", default="")
    rec.add_argument("--file", type=Path, default=None)
    show = sub.add_parser("show", help="the trend per metric")
    show.add_argument("--file", type=Path, default=None)
    sub.add_parser("metrics", help="the metric definitions")
    now = sub.add_parser("now", help="the live count of agent-held duties (docs/handover.json)")
    now.add_argument("--handover", type=Path, default=Path("docs") / "handover.json")
    args = parser.parse_args(argv)
    if getattr(args, "file", None) is None and args.command in ("record", "show"):
        args.file = default_file()
    if args.command == "record":
        run = record(args.metric, args.value, file=args.file, model=args.model, milestone=args.milestone,
                     note=args.note)
        print(json.dumps(run, indent=2))
    elif args.command == "now":
        from tools.cosmos_gate_governance import agent_held_count
        held, total = agent_held_count(args.handover.read_text(encoding="utf-8"))
        print(f"agent-held duties: {held} of {total} (docs/handover.json: the count may only go down)")
        from tools import cosmos_wake  # F-017: wake latency across the tools that reach the watchdog
        wake = cosmos_wake.wake_summary()
        worst = "none measured" if wake["worst_latency_s"] is None else f"worst {wake['worst_latency_s']} s"
        print(f"wake latency: {wake['measured']} measured, {wake['flagged_over_2_min']} flagged over 2 min, {worst}")
        from tools import cosmos_gate  # F-015: the gate's real minutes per PR, from its own evidence files
        print(gate_minutes_line(gate_minutes_summary(cosmos_gate.gate_home() / "evidence")))
        diagnostics: list[str] = []
        try:
            from tools import cosmos_gate_runtime
            engine = gate_engine_identity(cosmos_gate_runtime.runtime_root())
            profile_path = cosmos_gate.gate_home() / "profile.json"
            if not profile_path.is_file():
                raise FileNotFoundError("installed profile is absent")
            profile = cosmos_gate.load_profile(profile_path)
            runs = load(default_file(), diagnostics=diagnostics)
            if engine:
                print("\n".join(gate_cohort_lines(runs, engine, cosmos_gate.profile_hash(profile),
                                                  evidence_diagnostics=diagnostics)))
            else:
                print("runtime cohort: installed engine identity is unavailable")
                if diagnostics:
                    print("\n".join(_evidence_lines(diagnostics)))
        except (OSError, ValueError):
            print("runtime cohort: installed profile or scorecard attribution is unavailable")
            if diagnostics:
                print("\n".join(_evidence_lines(diagnostics)))
    elif args.command == "show":
        print(trend_text(args.file))
    else:
        print(json.dumps(METRICS, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
