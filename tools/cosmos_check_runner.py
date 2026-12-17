"""Cosmos isolated check runner (program decision D27-C, work unit W0.5.11a).

Cosmos runs the required checks itself, in a clean isolated git worktree, and
produces a fail-closed receipt bound to the exact code state that was checked.

Design rules:

* **Exact code state.** The target is snapshotted to a commit object. When the
  working tree is targeted (the default), uncommitted and untracked-but-not-ignored
  files are captured through a *temporary* git index, so the operator's index,
  HEAD and branches are never modified.
* **Isolation.** Checks run in ``git worktree add --detach`` of that snapshot, in a
  temporary directory with its own TEMP. Gitignored machine-local state (``.cosmos/``,
  ``cosmos.environment.json`` …) is deliberately absent: a check that only passes
  with it is environment-coupled and must show as such.
* **Fail closed.** Timeouts, launch errors, unparseable output, zero tests run,
  malformed policy, or evidence that a check touched the operator's real
  ``.cosmos/`` state never yield PASS. Unknown is not success.
* **Receipts, not a new ledger.** Receipts are content-addressed JSON files under
  ``.cosmos/receipts/checks/``; their integrity is verifiable with ``verify``. The
  kernel Event Ledger (program W2) indexes them rather than this module chaining them.
* **Forge corroboration is optional and never silent.** CI results for the same
  SHA are read through an adapter; unavailable or divergent results are recorded
  explicitly and never reported as agreement.

CLI::

    python -m tools.cosmos_check_runner run [--repo .] [--target WORKTREE|HEAD|<sha>]
        [--profile standard] [--baseline <receipt.json>] [--gate strict|ratchet]
        [--shards N | --shard I/N] [--with-ci] [--json]
    python -m tools.cosmos_check_runner verify <receipt.json>
    python -m tools.cosmos_check_runner show <receipt.json>

Exit codes: 0 PASS, 1 FAIL, 2 UNKNOWN, 3 configuration/usage error.

Sharding (work unit LC1.16)
---------------------------

``--shards N`` splits the discovered unittest population of every *shardable*
check across N concurrent child processes. Each child snapshots the same commit,
creates its **own** isolated worktree, and runs only its own slice under its own
bounded per-shard deadline; the parent aggregates every child payload into ONE
sealed receipt with the same schema and the same ratchet semantics as a serial
run.

* **Partition.** ``shard(test_id) = sha256(test_id) mod N`` over the sorted
  population. It is a true partition: every test id maps to exactly one shard,
  so the shard union equals the full population with no test lost and none
  double-counted, independent of discovery order and stable across processes.
* **Aggregation.** Per-check counts are summed, failing ids are set-unioned.
  Because shard id sets are disjoint, ``failures+errors-|failing ids|`` (the
  unmatched count) is exactly additive, so ``ratchet_compare`` sees the same
  numbers a serial run would have produced. Zero added failure can hide behind
  aggregation.
* **Non-shardable checks** (arbitrary argv, ``exit-code``/``pytest`` parsers,
  unsupported unittest flags, failed or empty discovery) run exactly once,
  unchanged, in the runner's own worktree: the serial remainder.
* **Fail closed.** A missing, wedged, timed-out or malformed shard makes its
  checks UNKNOWN; a shard receipt can never carry a gate verdict (``--shard``
  refuses ``--gate ratchet``/``--baseline``), so partial coverage can never be
  mistaken for a green run.

Live progress (work unit LC1.16)
--------------------------------

At every phase and test boundary the run atomically (temp file + ``os.replace``)
publishes ``.cosmos/run-monitor/<run_id>.progress.json`` with schema
``cosmos.run-progress/1``:

``run_id``, ``objective``, ``work_unit``, ``pid``, ``started_at``,
``elapsed_s``, ``expected_p50_s``, ``expected_p95_s``, ``phase``, ``shard``
(``null`` or ``"I/N"``, 1-based), ``check``, ``tests_discovered``,
``tests_completed``, ``current_test``, ``last_progress_at``, ``cpu_percent``,
``worktree``, ``failures_so_far``, ``stall`` (``{"state": "ok|soft|hard",
"since"}``) and ``next_action``.

``objective``/``work_unit`` default to ``verify <profile> profile @ <commit>``
and ``check-runner:<profile>`` (overridable with ``--objective``/``--work-unit``
or ``COSMOS_OBJECTIVE``/``COSMOS_WORK_UNIT``). ``expected_p50_s``/
``expected_p95_s`` come from the historical ``duration_seconds`` distribution
in ``<repo>/.cosmos/receipts/checks/*.json`` (same relative path wherever the
runner runs; absent history is ``null``, never an error). Soft no-progress
budget = ``min(300 s, p95)`` when history exists, else 300 s; the bounded hard
stall budget = ``min(900 s, 3 x soft)``. Progress is observability only: it is
never part of the sealed receipt and never changes a verdict.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import queue
import re
import shutil
import signal
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

RUNNER_VERSION = "1.1.0"
RECEIPT_SCHEMA = "cosmos.check-receipt/1"
POLICY_SCHEMA = "cosmos.required-checks/1"
POLICY_RELATIVE_PATH = Path("governance") / "checks" / "required-checks.json"
RECEIPTS_RELATIVE_DIR = Path(".cosmos") / "receipts" / "checks"
WORKTREE_TARGET = "WORKTREE"

# Live progress (LC1.16). The file name and schema are fixed by the coordinator;
# worker S2 consumes this file, so treat the shape as a cross-worker contract.
PROGRESS_SCHEMA = "cosmos.run-progress/1"
RUN_MONITOR_RELATIVE_DIR = Path(".cosmos") / "run-monitor"
PROGRESS_PROTOCOL_PREFIX = "COSMOS-PROGRESS "
SHARD_PAYLOAD_SCHEMA = "cosmos.check-shard/1"
POPULATION_SCHEMA = "cosmos.shard-population/1"
PROGRESS_KEYS = (
    "schema", "run_id", "objective", "work_unit", "pid", "started_at",
    "elapsed_s", "expected_p50_s", "expected_p95_s", "phase", "shard", "check",
    "tests_discovered", "tests_completed", "current_test", "last_progress_at",
    "cpu_percent", "worktree", "failures_so_far", "stall", "next_action",
)
SOFT_NO_PROGRESS_SECONDS = 300.0
HARD_STALL_SECONDS = 900.0
TICK_SECONDS = 5.0
PROGRESS_WRITE_MIN_INTERVAL_S = 0.05
HISTORY_SAMPLE_LIMIT = 500

# Sharding (LC1.16).
SHARD_OVERHEAD_SECONDS = 300
DISCOVERY_TIMEOUT_SECONDS = 600
MAX_BATCH_ARGV_CHARS = 12000
SUPPORTED_DISCOVER_FLAGS = frozenset({"-v", "-q", "-f", "-b", "--verbose", "--quiet", "--failfast", "--buffer"})

PASS, FAIL, UNKNOWN = "PASS", "FAIL", "UNKNOWN"
EXIT_CODES = {PASS: 0, FAIL: 1, UNKNOWN: 2}
EXIT_CONFIG_ERROR = 3

VALID_PARSERS = ("unittest", "pytest", "exit-code")
# Windows reserved device names cannot hold file content; stray files with these
# names (e.g. an accidental `> nul` redirect) are excluded from snapshots and recorded.
WINDOWS_RESERVED_NAMES = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}
LOG_TAIL_CHARS = 4000
# Full per-check log retention. Receipt chk-1d433ed21c46e235729b (final
# regression round 2 on 0f64b7a) failed pollution/census/studio checks whose
# tracebacks had scrolled out of the 4000-char tail, making them
# unattributable: the complete captured output is persisted next to the tail,
# capped so disk pressure can never fail a run.
FULL_LOG_MAX_BYTES = 5 * 1024 * 1024
FULL_LOG_TRUNCATED_MARKER = "[cosmos-check-runner: full log truncated to {cap} bytes; {omitted} bytes omitted]"

# Live-session-owned paths under .cosmos: written by design from OUTSIDE the
# isolated worktree — the per-turn continuity hook, the OpenCode binding
# plugin, git hooks recording outcomes on the primary checkout, and the
# adapter-health refresh. Receipt chk-1d433ed21c46e235729b recorded
# state_guard.changed_count=2 with sessions/continuity-last.json and
# sessions/opencode-binding-plugin.log: live session machinery, not test
# pollution, so any run during an active session was reported as
# isolation-not-proven. Receipt chk-96de3cdd0431ab5ad041 then recorded
# adapter-health.json written by the operator's live/foreign adapter-health
# refresh (tools/cosmos_adapter_health.py / tools/cosmos_refresh_adapters.py)
# during a run — unreachable from tests in the isolated worktree, which write
# their own worktree's .cosmos. Mirrors the doctrine already applied in
# runtime/tests/_pollution_guard.py (LIVE_OWNED_PATHS): a path scoped to
# live writers is excluded rather than disabling the guard. Everything else
# stays watched; a test writing THESE paths would be masked (accepted: they
# are hook-owned by contract).
LIVE_OWNED_PATHS = frozenset({
    "sessions/continuity-last.json",
    "sessions/opencode-binding-plugin.log",
    "hook-status.json",
    "adapter-health.json",  # live/foreign adapter-health refresh (receipt chk-96de3cdd0431ab5ad041)
    "runtime.sqlite3",      # live session/hook runtime store writes
})
# Prefix-scoped live-owned state: per-turn trigger records appended by the
# commissioned hook chain itself (LP3's record_trigger wiring — primary
# .cosmos/triggers/*.jsonl on every turn boundary; gitignored live evidence),
# plus capability-health refresh artifacts (`--no-write` register runs still
# append .cosmos/health/refresh-log.jsonl; background refresh writes
# .cosmos/health/*.out|*.json — live-writer state, LP10 triage).
LIVE_OWNED_PREFIXES = ("triggers/", "health/")


class CheckRunnerConfigError(Exception):
    """Raised for malformed policy or invalid invocation (exit code 3)."""


# --------------------------------------------------------------------------- policy


@dataclass(frozen=True)
class CheckSpec:
    id: str
    argv: tuple[str, ...]
    parser: str
    timeout_seconds: int
    required: bool = True

    def resolved_argv(self) -> list[str]:
        return [sys.executable if part == "{python}" else part for part in self.argv]


def load_policy(policy_path: Path, profile: str) -> tuple[list[CheckSpec], str]:
    """Load and validate a check profile. Returns (checks, sha256 digest of policy file)."""
    checks, digest, _meta = load_policy_full(policy_path, profile)
    return checks, digest


def load_policy_full(policy_path: Path, profile: str) -> tuple[list[CheckSpec], str, dict[str, Any]]:
    """Load a check profile. Returns (checks, sha256 digest, profile metadata).

    Metadata currently carries ``shards`` (declared parallelism, default 1); a
    malformed value is a configuration error rather than a silent serial run.
    """
    try:
        raw = policy_path.read_bytes()
    except OSError as exc:
        raise CheckRunnerConfigError(f"required-checks policy not found: {policy_path}") from exc
    digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CheckRunnerConfigError(f"required-checks policy is not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != POLICY_SCHEMA:
        raise CheckRunnerConfigError(f"policy schema must be {POLICY_SCHEMA!r}")
    profiles = data.get("profiles")
    if not isinstance(profiles, dict) or profile not in profiles:
        raise CheckRunnerConfigError(f"profile {profile!r} not defined in policy")
    checks_raw = profiles[profile].get("checks") if isinstance(profiles[profile], dict) else None
    if not isinstance(checks_raw, list) or not checks_raw:
        raise CheckRunnerConfigError(f"profile {profile!r} defines no checks")
    checks: list[CheckSpec] = []
    seen: set[str] = set()
    for index, item in enumerate(checks_raw):
        if not isinstance(item, dict):
            raise CheckRunnerConfigError(f"check #{index} must be an object")
        check_id = item.get("id")
        argv = item.get("argv")
        parser = item.get("parser")
        timeout = item.get("timeout_seconds")
        required = item.get("required", True)
        if not isinstance(check_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", check_id):
            raise CheckRunnerConfigError(f"check #{index} has invalid id {check_id!r}")
        if check_id in seen:
            raise CheckRunnerConfigError(f"duplicate check id {check_id!r}")
        if not isinstance(argv, list) or not argv or not all(isinstance(p, str) and p for p in argv):
            raise CheckRunnerConfigError(f"check {check_id!r} argv must be a non-empty list of strings")
        if parser not in VALID_PARSERS:
            raise CheckRunnerConfigError(f"check {check_id!r} parser must be one of {VALID_PARSERS}")
        if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0:
            raise CheckRunnerConfigError(f"check {check_id!r} timeout_seconds must be a positive integer")
        if not isinstance(required, bool):
            raise CheckRunnerConfigError(f"check {check_id!r} required must be a boolean")
        seen.add(check_id)
        checks.append(CheckSpec(check_id, tuple(argv), parser, timeout, required))
    meta: dict[str, Any] = {"shards": 1}
    shards = profiles[profile].get("shards", 1) if isinstance(profiles[profile], dict) else 1
    if not isinstance(shards, int) or isinstance(shards, bool) or shards < 1:
        raise CheckRunnerConfigError(f"profile {profile!r} shards must be a positive integer")
    meta["shards"] = shards
    return checks, digest, meta


# --------------------------------------------------------------------------- git snapshot

# W1.02: bounded git children in the receipt machinery — a hung git fails the
# snapshot loudly (CheckRunnerConfigError), never a silent/stale snapshot.
GIT_TIMEOUT = 60


def _git(repo: Path, *args: str, env: dict[str, str] | None = None, check: bool = True) -> subprocess.CompletedProcess:
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=GIT_TIMEOUT,
        )
    except subprocess.TimeoutExpired as exc:
        raise CheckRunnerConfigError(
            f"git {' '.join(args)} timed out after {GIT_TIMEOUT}s — hung git bounded (W1.02), never a silent snapshot"
        ) from exc
    if check and completed.returncode != 0:
        raise CheckRunnerConfigError(f"git {' '.join(args)} failed: {completed.stderr.strip() or completed.stdout.strip()}")
    return completed


@dataclass(frozen=True)
class Snapshot:
    requested: str
    commit: str
    tree: str
    base_head: str | None
    includes_uncommitted: bool
    excluded_paths: tuple[str, ...] = ()


def _reserved_untracked_paths(repo: Path) -> list[str]:
    listing = _git(repo, "ls-files", "--others", "--exclude-standard", "-z").stdout
    reserved = []
    for path in filter(None, listing.split("\0")):
        stem = Path(path).name.split(".")[0].lower()
        if stem in WINDOWS_RESERVED_NAMES:
            reserved.append(path)
    return sorted(reserved)


def snapshot_target(repo: Path, target: str = WORKTREE_TARGET) -> Snapshot:
    """Resolve the target to an immutable commit without touching the operator's index or refs."""
    repo = Path(_git(repo, "rev-parse", "--show-toplevel").stdout.strip())
    if target != WORKTREE_TARGET:
        commit = _git(repo, "rev-parse", "--verify", f"{target}^{{commit}}").stdout.strip()
        tree = _git(repo, "rev-parse", f"{commit}^{{tree}}").stdout.strip()
        return Snapshot(target, commit, tree, commit, False)

    head_proc = _git(repo, "rev-parse", "--verify", "HEAD", check=False)
    head = head_proc.stdout.strip() if head_proc.returncode == 0 else None
    excluded = _reserved_untracked_paths(repo)
    with tempfile.TemporaryDirectory(prefix="cosmos-check-index-") as tmp:
        env = dict(os.environ)
        env["GIT_INDEX_FILE"] = str(Path(tmp) / "index")
        if head:
            _git(repo, "read-tree", head, env=env)
        pathspec = ["--", "."] + [f":(exclude,literal){p}" for p in excluded]
        add = _git(repo, "add", "-A", *pathspec, env=env, check=False)
        if add.returncode != 0:
            raise CheckRunnerConfigError(f"could not snapshot working tree: {add.stderr.strip()}")
        tree = _git(repo, "write-tree", env=env).stdout.strip()
    if head and tree == _git(repo, "rev-parse", f"{head}^{{tree}}").stdout.strip():
        return Snapshot(WORKTREE_TARGET, head, tree, head, False, tuple(excluded))
    commit_env = dict(os.environ)
    commit_env.update({
        "GIT_AUTHOR_NAME": "Cosmos Check Runner", "GIT_AUTHOR_EMAIL": "cosmos-check-runner@localhost",
        "GIT_COMMITTER_NAME": "Cosmos Check Runner", "GIT_COMMITTER_EMAIL": "cosmos-check-runner@localhost",
    })
    parent = ["-p", head] if head else []
    commit = _git(repo, "commit-tree", tree, *parent, "-m", "cosmos check snapshot (working tree)", env=commit_env).stdout.strip()
    return Snapshot(WORKTREE_TARGET, commit, tree, head, True, tuple(excluded))


# --------------------------------------------------------------------------- execution


@dataclass
class CheckResult:
    id: str
    argv: list[str]
    parser: str
    required: bool
    verdict: str
    exit_code: int | None
    duration_seconds: float
    timed_out: bool
    tests_run: int | None
    failures: int | None
    errors: int | None
    skipped: int | None
    failing_tests: list[str]
    reasons: list[str]
    log_file: str | None = None
    log_sha256: str | None = None
    output_tail: str = ""
    # Complete captured output. Deliberately NOT part of to_dict(): receipt
    # fields (and therefore digests) stay exactly as they were; the full text
    # is persisted separately as <check_id>.full.log for diagnosis.
    output_full: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "argv": self.argv, "parser": self.parser, "required": self.required,
            "verdict": self.verdict, "exit_code": self.exit_code,
            "duration_seconds": round(self.duration_seconds, 3), "timed_out": self.timed_out,
            "tests_run": self.tests_run, "failures": self.failures, "errors": self.errors,
            "skipped": self.skipped, "failing_tests": self.failing_tests, "reasons": self.reasons,
            "log_file": self.log_file, "log_sha256": self.log_sha256, "output_tail": self.output_tail,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CheckResult:
        """Rebuild a result from a shard payload; unknown/missing keys fail loudly."""
        full = data.get("output_full", "")
        return cls(
            id=data["id"], argv=list(data["argv"]), parser=data["parser"],
            required=bool(data["required"]), verdict=data["verdict"],
            exit_code=data["exit_code"], duration_seconds=float(data["duration_seconds"]),
            timed_out=bool(data["timed_out"]), tests_run=data["tests_run"],
            failures=data["failures"], errors=data["errors"], skipped=data["skipped"],
            failing_tests=list(data["failing_tests"]), reasons=list(data["reasons"]),
            log_file=data.get("log_file"), log_sha256=data.get("log_sha256"),
            output_tail=data.get("output_tail", ""),
            output_full=full if isinstance(full, str) else "",
        )

    def to_payload_dict(self) -> dict[str, Any]:
        """Receipt fields plus the full output — shard payloads only, never receipts."""
        payload = self.to_dict()
        payload["output_full"] = self.output_full
        return payload


def _kill_process_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.kill_tree(proc.pid)  # in-process Win32 (tools/cosmos_proc), no taskkill process
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


_TICK = object()


def _drain(q: queue.Queue[bytes | None], chunks: list[bytes], on_line: Callable[[str], None] | None, seconds: float, eof_seen: bool = False) -> None:
    """Collect anything the reader thread still has, bounded in time.

    After EOF (``eof_seen``) the reader has already queued everything it read,
    so a non-blocking sweep is complete — no artificial wait. Otherwise (the
    child was killed on timeout) wait for the reader's EOF, bounded by
    ``seconds``.
    """
    def _take(line: bytes) -> bool:
        if line is None:
            return False
        chunks.append(line)
        if on_line is not None:
            on_line(line.decode("utf-8", errors="replace"))
        return True

    if eof_seen:
        while True:
            try:
                line = q.get_nowait()
            except queue.Empty:
                return
            if not _take(line):
                return
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            line = q.get(timeout=0.2)
        except queue.Empty:
            continue
        if not _take(line):
            return


def _pump(
    q: queue.Queue[bytes | None],
    deadline: float,
    on_line: Callable[[str], None] | None = None,
    on_tick: Callable[[], None] | None = None,
    tick_seconds: float = TICK_SECONDS,
    on_timeout: Callable[[], None] | None = None,
    chunks: list[bytes] | None = None,
) -> tuple[bool, bool]:
    """Drain ``q`` until EOF or ``deadline``; returns (timed_out, eof).

    This is the only place a long-running child is waited on, so every wait in
    the runner is bounded and every emitted line is visible as it arrives.
    Raw lines are appended to ``chunks`` (the accumulated output) while
    ``on_line`` observes the same lines decoded, live.
    """
    timed_out = False
    eof = False
    next_tick = time.monotonic() + tick_seconds
    while True:
        try:
            line = q.get(timeout=0.2)
        except queue.Empty:
            line = _TICK
        if line is None:
            eof = True
            break
        if line is not _TICK:
            if chunks is not None:
                chunks.append(line)
            if on_line is not None:
                on_line(line.decode("utf-8", errors="replace"))
        now = time.monotonic()
        if now >= deadline:
            timed_out = True
            if on_timeout is not None:
                on_timeout()
            break
        if on_tick is not None and now >= next_tick:
            next_tick = now + tick_seconds
            on_tick()
    if on_tick is not None:
        on_tick()
    return timed_out, eof


def _reader_thread(stream: Any, q: queue.Queue[bytes | None]) -> threading.Thread:
    def _read() -> None:
        try:
            for line in iter(stream.readline, b""):
                q.put(line)
        except (OSError, ValueError):
            pass
        finally:
            q.put(None)

    thread = threading.Thread(target=_read, daemon=True)
    thread.start()
    return thread


def _execute(
    argv: list[str],
    cwd: Path,
    env: dict[str, str],
    timeout: int,
    on_line: Callable[[str], None] | None = None,
    on_tick: Callable[[], None] | None = None,
    tick_seconds: float = TICK_SECONDS,
    on_start: Callable[[int], None] | None = None,
) -> tuple[int | None, str, bool, str | None]:
    """Run argv; returns (exit_code, combined_output, timed_out, launch_error).

    Output is consumed *while the child runs* (not buffered until exit) so a long
    check stays observable: ``on_line`` sees every completed line immediately,
    ``on_tick`` fires every ``tick_seconds`` while the child is alive, and the
    ``timeout`` deadline is enforced by the parent process itself rather than by
    a single blocking ``communicate()``. Return-value semantics are unchanged.
    """
    popen_kwargs: dict[str, Any] = {
        "cwd": str(cwd), "env": env, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT,
        "stdin": subprocess.DEVNULL,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        popen_kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(argv, **popen_kwargs)
    except OSError as exc:
        return None, "", False, f"launch failed: {exc}"
    if on_start is not None:
        on_start(proc.pid)

    q: queue.Queue[bytes | None] = queue.Queue()
    _reader_thread(proc.stdout, q)

    chunks: list[bytes] = []
    timed_out = False
    eof = False
    deadline = time.monotonic() + timeout
    try:
        timed_out, eof = _pump(q, deadline, on_line, on_tick, tick_seconds,
                               on_timeout=lambda: _kill_process_tree(proc), chunks=chunks)
        if not timed_out:
            # stdout hit EOF, but the child may still be alive: wait out the rest
            # of the same bounded deadline instead of waiting forever.
            try:
                proc.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                timed_out = True
                eof = False
                _kill_process_tree(proc)
            if on_tick is not None:
                on_tick()
    except BaseException:
        _kill_process_tree(proc)
        raise
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            pass
    _drain(q, chunks, on_line, seconds=10.0, eof_seen=eof and not timed_out)
    try:
        if proc.stdout is not None:
            proc.stdout.close()
    except OSError:
        pass
    output = b"".join(chunks).decode("utf-8", errors="replace")
    return proc.returncode, output, timed_out, None


_UNITTEST_RAN = re.compile(r"^Ran (\d+) tests? in [\d.]+s", re.MULTILINE)
_UNITTEST_FAILED = re.compile(r"^FAILED \(([^)]*)\)\s*$", re.MULTILINE)
_UNITTEST_OK = re.compile(r"^OK(?: \(([^)]*)\))?\s*$", re.MULTILINE)
# Names and locations may contain spaces (e.g. unittest's "ERROR: repository
# .cosmos unchanged (cosmos pollution guard)"); the non-greedy groups break at
# the first " (" and ")" exactly as the old \S+ pattern did for single-token
# names, so both unittest summary formats keep parsing identically.
_UNITTEST_CASE = re.compile(r"^(FAIL|ERROR): (.+?) \((.+?)\)", re.MULTILINE)
_PYTEST_SUMMARY = re.compile(r"^=+ (.+?) in [\d.]+s(?: \([^)]*\))? =+\s*$", re.MULTILINE)
_PYTEST_CASE = re.compile(r"^(FAILED|ERROR) (\S+)", re.MULTILINE)
# Live per-test boundaries: unittest prints `name (location) ... ok/FAIL/ERROR`,
# pytest prints `path::name PASSED`. Kept in lockstep with the parsers above so
# progress counters name tests exactly the way the receipt does.
_UNITTEST_LINE = re.compile(r"^(.+?) \((.+?)\) \.\.\. (ok|FAIL|ERROR|skipped\b.*)$", re.MULTILINE)
_PYTEST_LINE = re.compile(r"^(\S+::\S+) (PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\b", re.MULTILINE)


def _unittest_test_id(name: str, location: str) -> str:
    return location if location.endswith("." + name) else f"{location}.{name}"


def line_progress(line: str, parser: str) -> tuple[str | None, bool]:
    """Map one verbose output line to (test_id, failed); (None, False) if not a boundary."""
    if parser == "unittest":
        match = _UNITTEST_LINE.match(line.rstrip("\r\n"))
        if match:
            return _unittest_test_id(match.group(1), match.group(2)), match.group(3).startswith(("FAIL", "ERROR"))
    elif parser == "pytest":
        match = _PYTEST_LINE.match(line.rstrip("\r\n"))
        if match:
            return match.group(1), match.group(2) in ("FAILED", "ERROR")
    return None, False


def _parse_counts(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for key, value in re.findall(r"(\w+)=(\d+)", text):
        counts[key] = int(value)
    return counts


def parse_unittest(output: str) -> dict[str, Any] | None:
    ran = _UNITTEST_RAN.findall(output)
    if not ran:
        return None
    tests_run = int(ran[-1])
    failed = _UNITTEST_FAILED.findall(output)
    ok = _UNITTEST_OK.findall(output)
    if failed:
        counts = _parse_counts(failed[-1])
    elif ok:
        counts = _parse_counts(ok[-1] or "")
    else:
        return None
    failing = []
    for _kind, name, location in _UNITTEST_CASE.findall(output):
        test_id = _unittest_test_id(name, location)
        if test_id not in failing:
            failing.append(test_id)
    return {
        "tests_run": tests_run,
        "failures": counts.get("failures", 0),
        "errors": counts.get("errors", 0),
        "skipped": counts.get("skipped", 0),
        "failing_tests": sorted(failing),
    }


def parse_pytest(output: str) -> dict[str, Any] | None:
    summaries = _PYTEST_SUMMARY.findall(output)
    if not summaries:
        return None
    summary = summaries[-1]
    counts: dict[str, int] = {}
    for number, word in re.findall(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected)", summary):
        key = "errors" if word.startswith("error") else word
        counts[key] = counts.get(key, 0) + int(number)
    if not counts and "no tests ran" not in summary:
        return None
    failing = sorted({name for _kind, name in _PYTEST_CASE.findall(output)})
    tests_run = counts.get("passed", 0) + counts.get("failed", 0) + counts.get("xfailed", 0) + counts.get("xpassed", 0)
    return {
        "tests_run": tests_run,
        "failures": counts.get("failed", 0),
        "errors": counts.get("errors", 0),
        "skipped": counts.get("skipped", 0),
        "failing_tests": failing,
    }


PARSERS: dict[str, Callable[[str], dict[str, Any] | None]] = {"unittest": parse_unittest, "pytest": parse_pytest}


def evaluate_check(spec: CheckSpec, exit_code: int | None, output: str, timed_out: bool, launch_error: str | None, duration: float) -> CheckResult:
    reasons: list[str] = []
    parsed: dict[str, Any] | None = None
    verdict = UNKNOWN
    if launch_error:
        reasons.append(launch_error)
    elif timed_out:
        reasons.append(f"timed out after {spec.timeout_seconds}s")
    elif spec.parser == "exit-code":
        verdict = PASS if exit_code == 0 else FAIL
        if exit_code != 0:
            reasons.append(f"exit code {exit_code}")
    else:
        parsed = PARSERS[spec.parser](output)
        if parsed is None:
            reasons.append(f"could not parse {spec.parser} output (fail closed)")
        elif parsed["tests_run"] == 0:
            reasons.append("zero tests ran (nothing verified)")
        elif parsed["failures"] or parsed["errors"]:
            verdict = FAIL
            reasons.append(f"{parsed['failures']} failures, {parsed['errors']} errors")
        elif exit_code != 0:
            reasons.append(f"parser reported success but exit code was {exit_code} (fail closed)")
        else:
            verdict = PASS
    return CheckResult(
        id=spec.id, argv=list(spec.argv), parser=spec.parser, required=spec.required, verdict=verdict,
        exit_code=exit_code, duration_seconds=duration, timed_out=timed_out,
        tests_run=parsed["tests_run"] if parsed else None,
        failures=parsed["failures"] if parsed else None,
        errors=parsed["errors"] if parsed else None,
        skipped=parsed["skipped"] if parsed else None,
        failing_tests=parsed["failing_tests"] if parsed else [],
        reasons=reasons, output_tail=output[-LOG_TAIL_CHARS:], output_full=output,
    )


# --------------------------------------------------------------------------- state guard


def _state_fingerprint(directory: Path) -> dict[str, tuple[int, int]]:
    state: dict[str, tuple[int, int]] = {}
    if not directory.is_dir():
        return state
    for path in directory.rglob("*"):
        try:
            if path.is_file():
                stat = path.stat()
                state[path.relative_to(directory).as_posix()] = (stat.st_size, stat.st_mtime_ns)
        except OSError:
            continue
    return state


def _is_live_owned_path(relative_path: str) -> bool:
    """True for live-session-owned paths (exact key, basename, or live prefix)."""
    return (
        relative_path in LIVE_OWNED_PATHS
        or relative_path.rsplit("/", 1)[-1] in LIVE_OWNED_PATHS
        or relative_path.startswith(LIVE_OWNED_PREFIXES)
    )


def _changed_paths(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]], ignore_prefix: str | tuple[str, ...]) -> list[str]:
    prefixes: tuple[str, ...] = (ignore_prefix,) if isinstance(ignore_prefix, str) else tuple(ignore_prefix)
    changed = {p for p in set(before) | set(after) if before.get(p) != after.get(p)}
    return sorted(
        p for p in changed
        if not any(p.startswith(prefix) for prefix in prefixes)
        and not _is_live_owned_path(p)  # live-session writes are not pollution (see LIVE_OWNED_PATHS)
    )


# --------------------------------------------------------------------------- live progress (LC1.16)


def _new_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"run-{stamp}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> bool:
    """Publish JSON atomically: write a same-directory temp file, then ``os.replace``.

    A reader (worker S2's monitor) therefore always sees either the previous
    complete document or the next one — never a truncated or partial file.
    Returns False instead of raising: progress is observability, never a gate.
    """
    path = Path(path)
    tmp = path.parent / f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        return False


def _process_cpu_seconds(pid: int) -> float | None:
    """Cumulative CPU seconds consumed by ``pid`` (None when unknowable)."""
    try:
        if os.name == "nt":
            import ctypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            k32.OpenProcess.restype = ctypes.c_void_p
            k32.GetProcessTimes.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ]
            k32.GetProcessTimes.restype = ctypes.c_int
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return None
            try:
                creation, exiting, kernel, user = (ctypes.c_longlong() for _ in range(4))
                if not k32.GetProcessTimes(
                    handle,
                    ctypes.byref(creation), ctypes.byref(exiting),
                    ctypes.byref(kernel), ctypes.byref(user),
                ):
                    return None
                return (kernel.value + user.value) / 1e7  # 100ns units -> seconds
            finally:
                k32.CloseHandle(handle)
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        fields = text[text.rfind(")") + 2:].split()
        ticks = int(fields[11]) + int(fields[12])  # utime + stime
        return ticks / float(os.sysconf("SC_CLK_TCK"))
    except (OSError, ValueError, IndexError, AttributeError):
        return None


def _cpu_percent(pid: int | None, cache: dict[int, tuple[float, float]]) -> float | None:
    """CPU%% for ``pid`` since the previous sample of the same pid (None on the first)."""
    if not pid:
        return None
    now_wall = time.time()
    now_cpu = _process_cpu_seconds(pid)
    if now_cpu is None:
        cache.pop(pid, None)
        return None
    previous = cache.get(pid)
    cache[pid] = (now_wall, now_cpu)
    if previous is None:
        return None
    wall_delta = now_wall - previous[0]
    if wall_delta <= 0:
        return None
    return round(max(0.0, (now_cpu - previous[1]) / wall_delta * 100.0), 1)


_PHASE_ACTIONS = {
    "init": "resolve snapshot and policy",
    "discovery": "wait for test discovery",
    "execute": "monitor test progress",
    "shards": "monitor shard progress",
    "remainder": "monitor serial remainder checks",
    "aggregate": "aggregate shard results",
    "seal": "seal receipt",
    "done": "run complete",
}


class RunProgress:
    """Atomic live-progress publisher for one check-runner run (LC1.16).

    Exactly one writer per ``run_id``. In aggregator mode the shard workers do
    not touch the file: they publish the same document as
    ``COSMOS-PROGRESS {json}`` protocol lines on stdout (``protocol=True``) and
    the aggregator merges them, so N concurrent children can never clobber each
    other's progress.

    ``last_progress_at`` only advances on *real* forward motion (phase, check,
    test boundary); periodic ``write()`` refreshes ``elapsed_s``/``cpu_percent``
    without touching it, which is what makes the stall state meaningful.
    """

    def __init__(
        self,
        monitor_dir: Path,
        run_id: str,
        objective: str,
        work_unit: str,
        *,
        expected_p50: float | None = None,
        expected_p95: float | None = None,
        enabled: bool = True,
        protocol: bool = False,
        pid: int | None = None,
        wall_start: float | None = None,
        mono_start: float | None = None,
    ) -> None:
        self.run_id = run_id
        self.objective = objective
        self.work_unit = work_unit
        self.expected_p50 = expected_p50
        self.expected_p95 = expected_p95
        self.enabled = enabled
        self.protocol = protocol
        self.pid = os.getpid() if pid is None else pid
        self.executor_pid: int | None = None
        # "own": sample the active executor process; "external": the value is
        # supplied by whoever observes the real worker (aggregator mode, where
        # the executor is a grandchild process of a shard worker).
        self.cpu_mode = "own"
        self.path = Path(monitor_dir) / f"{run_id}.progress.json"
        self._wall_start = time.time() if wall_start is None else wall_start
        self._mono_start = time.monotonic() if mono_start is None else mono_start
        self._last_progress = self._mono_start
        self._last_progress_wall = self._wall_start
        self._last_write = 0.0
        self._last_cpu_sample = 0.0
        self._cpu_cache: dict[int, tuple[float, float]] = {}
        self._failures: list[str] = []
        self._doc: dict[str, Any] = {
            "schema": PROGRESS_SCHEMA,
            "run_id": run_id,
            "objective": objective,
            "work_unit": work_unit,
            "pid": self.pid,
            "started_at": datetime.fromtimestamp(self._wall_start, timezone.utc).isoformat(),
            "elapsed_s": 0.0,
            "expected_p50_s": expected_p50,
            "expected_p95_s": expected_p95,
            "phase": "init",
            "shard": None,
            "check": None,
            "tests_discovered": None,
            "tests_completed": 0,
            "current_test": None,
            "last_progress_at": datetime.fromtimestamp(self._wall_start, timezone.utc).isoformat(),
            "cpu_percent": None,
            "worktree": None,
            "failures_so_far": [],
            "stall": {"state": "ok", "since": None},
            "next_action": "resolve snapshot and policy",
        }

    # -- budgets ---------------------------------------------------------
    @property
    def soft_budget(self) -> float:
        """No-progress budget: ~5 minutes, or the stricter historical p95."""
        if self.expected_p95:
            return float(min(SOFT_NO_PROGRESS_SECONDS, max(1.0, float(self.expected_p95))))
        return SOFT_NO_PROGRESS_SECONDS

    @property
    def hard_budget(self) -> float:
        """Bounded hard-stall budget: never more than 3x the soft budget."""
        return float(min(HARD_STALL_SECONDS, self.soft_budget * 3.0))

    # -- state -----------------------------------------------------------
    def set_executor(self, pid: int | None) -> None:
        self.executor_pid = pid

    def set_cpu_source(self, mode: str) -> None:
        if mode not in ("own", "external"):
            raise ValueError(f"unknown cpu source {mode!r}")
        self.cpu_mode = mode

    def note_failures(self, test_ids: list[str]) -> None:
        """Merge externally reported failures (aggregator: shard worker events)."""
        marked = False
        for test_id in test_ids:
            if test_id and test_id not in self._failures:
                self._failures.append(test_id)
                marked = True
        if marked:
            self._last_progress = time.monotonic()
            self._last_progress_wall = time.time()

    def update(self, *, mark_progress: bool = False, **fields: Any) -> None:
        """Set document fields; ``mark_progress=True`` also resets the stall clock."""
        for key, value in fields.items():
            if key not in self._doc:
                raise KeyError(f"unknown progress field {key!r}")
            self._doc[key] = value
        if mark_progress:
            self._last_progress = time.monotonic()
            self._last_progress_wall = time.time()

    def note_test(self, test_id: str, *, failed: bool = False) -> None:
        """Record a completed test boundary."""
        self._doc["tests_completed"] = int(self._doc["tests_completed"] or 0) + 1
        self._doc["current_test"] = test_id
        if failed and test_id not in self._failures:
            self._failures.append(test_id)
        self._last_progress = time.monotonic()
        self._last_progress_wall = time.time()

    def document(self) -> dict[str, Any]:
        """Recompute volatile fields and return the exact document to publish."""
        now_mono = time.monotonic()
        now_wall = time.time()
        idle = max(0.0, now_mono - self._last_progress)
        soft, hard = self.soft_budget, self.hard_budget
        if idle >= hard:
            state, budget = "hard", hard
        elif idle >= soft:
            state, budget = "soft", soft
        else:
            state, budget = "ok", 0.0
        since = None
        if state != "ok":
            since = datetime.fromtimestamp(now_wall - (idle - budget), timezone.utc).isoformat()
        if self.cpu_mode == "own" and now_mono - self._last_cpu_sample >= 1.0:
            self._last_cpu_sample = now_mono
            self._doc["cpu_percent"] = _cpu_percent(self.executor_pid or self.pid, self._cpu_cache)
        self._doc["elapsed_s"] = round(now_wall - self._wall_start, 3)
        self._doc["last_progress_at"] = datetime.fromtimestamp(self._last_progress_wall, timezone.utc).isoformat()
        self._doc["failures_so_far"] = list(self._failures)
        self._doc["stall"] = {"state": state, "since": since}
        if state == "hard":
            action = (f"stall hard: no progress for {idle:.0f}s (> {hard:.0f}s); "
                      f"preserve evidence, stop pid {self.pid} and re-plan")
        elif state == "soft":
            action = (f"diagnose: no progress for {idle:.0f}s (soft budget {soft:.0f}s); "
                      f"inspect check={self._doc['check']} shard={self._doc['shard']} "
                      f"worktree={self._doc['worktree']}")
        else:
            action = _PHASE_ACTIONS.get(str(self._doc["phase"]), "monitor")
        self._doc["next_action"] = action
        return self._doc

    def write(self, force: bool = False) -> bool:
        """Publish the document (protocol line and/or atomic file)."""
        doc = self.document()
        now = time.monotonic()
        if not force and (now - self._last_write) < PROGRESS_WRITE_MIN_INTERVAL_S:
            return False
        self._last_write = now
        if self.protocol:
            try:
                print(PROGRESS_PROTOCOL_PREFIX + json.dumps(doc, ensure_ascii=False), flush=True)
            except (OSError, ValueError):
                pass
        if not self.enabled:
            return False
        if not _atomic_write_json(self.path, doc):
            self.enabled = False  # never let observability break verification
            return False
        return True


def percentile(values: list[float], quantile: float) -> float | None:
    """Nearest-rank percentile (deterministic, no interpolation)."""
    if not values:
        return None
    ordered = sorted(values)
    rank = min(max(math.ceil(quantile * len(ordered)), 1), len(ordered))
    return round(float(ordered[rank - 1]), 3)


def expected_durations(repo_root: Path, profile: str | None) -> list[float]:
    """Historical ``duration_seconds`` samples for ``profile`` (any profile if None).

    Read from ``<repo>/.cosmos/receipts/checks/*.json`` — the same relative path
    from a worktree as from the runner's repo root. Missing directories,
    corrupted receipts and non-numeric fields are tolerated: whatever cannot be
    read is simply not sampled.
    """
    directory = Path(repo_root) / RECEIPTS_RELATIVE_DIR
    try:
        paths = sorted(directory.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    samples: list[float] = []
    for path in paths[:HISTORY_SAMPLE_LIMIT]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        policy = data.get("policy")
        if profile is not None and (not isinstance(policy, dict) or policy.get("profile") != profile):
            continue
        sources: list[dict[str, Any]] = [data]
        checks = data.get("checks")
        if isinstance(checks, list):
            sources.extend(item for item in checks if isinstance(item, dict))
        for source in sources:
            duration = source.get("duration_seconds")
            if isinstance(duration, (int, float)) and not isinstance(duration, bool):
                samples.append(float(duration))
    return samples


def expected_percentiles(repo_root: Path, profile: str | None) -> tuple[float | None, float | None]:
    samples = expected_durations(repo_root, profile)
    return percentile(samples, 0.50), percentile(samples, 0.95)


# --------------------------------------------------------------------------- sharding (LC1.16)


@dataclass(frozen=True)
class ShardPlan:
    """A check that can be partitioned: an unittest ``discover`` invocation."""

    check_id: str
    start_dir: str
    pattern: str
    top_level_dir: str
    flags: tuple[str, ...]


def shardable_plan(spec: CheckSpec) -> ShardPlan | None:
    """Return the shard plan for ``spec``, or None (=> run it once, unchanged).

    Only ``python -m unittest discover`` checks with well-known flags qualify;
    anything else (pytest, exit-code, custom argv, unsupported flags) is
    non-shardable and runs exactly once as the serial remainder.
    """
    if spec.parser != "unittest":
        return None
    argv = list(spec.argv)
    if len(argv) < 4 or argv[1] != "-m" or argv[2] != "unittest" or argv[3] != "discover":
        return None
    start = None
    pattern = None
    top = None
    flags: list[str] = []
    tokens = argv[4:]
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in ("-s", "-p", "-t"):
            if index + 1 >= len(tokens):
                return None
            value = tokens[index + 1]
            if token == "-s":
                start = value
            elif token == "-p":
                pattern = value
            else:
                top = value
            index += 2
            continue
        if token in SUPPORTED_DISCOVER_FLAGS:
            flags.append(token)
            index += 1
            continue
        return None  # unknown flag or positional name: stay serial, stay correct
    if start is None:
        return None
    return ShardPlan(spec.id, start, pattern or "test*.py", top or start, tuple(flags))


_DISCOVER_SCRIPT = """
import json, sys, unittest
start, pattern, top, out = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
kwargs = {"pattern": pattern}
if top:
    kwargs["top_level_dir"] = top
suite = unittest.defaultTestLoader.discover(start, **kwargs)
ids = []
def walk(node):
    for item in node:
        if isinstance(item, unittest.TestSuite):
            walk(item)
        else:
            ids.append(item.id())
walk(suite)
with open(out, "w", encoding="utf-8") as handle:
    json.dump(sorted(set(ids)), handle)
"""


def discover_population(plan: ShardPlan, cwd: Path, env: dict[str, str], timeout: float, out_file: Path) -> list[str] | None:
    """Discover the check's test ids inside ``cwd``; None means "not shardable".

    Discovery runs the same loader and the same ``-s/-p/-t`` arguments the
    serial command would use, so the discovered ids are byte-identical to the
    ids a serial run would execute and report.
    """
    argv = [sys.executable, "-c", _DISCOVER_SCRIPT, plan.start_dir, plan.pattern, plan.top_level_dir, str(out_file)]
    exit_code, _output, timed_out, launch_error = _execute(argv, cwd, env, int(max(1, timeout)))
    if launch_error or timed_out or exit_code != 0:
        return None
    try:
        data = json.loads(Path(out_file).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, list) or not all(isinstance(item, str) for item in data):
        return None
    return sorted(set(data))


def shard_index_for(test_id: str, count: int) -> int:
    """Stable shard of ``test_id``: sha256 mod count (order-independent)."""
    return int(hashlib.sha256(test_id.encode("utf-8")).hexdigest(), 16) % count


def partition_population(ids: list[str], count: int) -> list[list[str]]:
    """Split ``ids`` into ``count`` disjoint buckets whose union is the input.

    Because membership is a pure function of the id, this is a true partition:
    no test is lost, no test is double-counted, and every process computes the
    same assignment without coordination.
    """
    if count < 1:
        raise CheckRunnerConfigError("shard count must be >= 1")
    buckets: list[list[str]] = [[] for _ in range(count)]
    for test_id in sorted(set(ids)):
        buckets[shard_index_for(test_id, count)].append(test_id)
    return buckets


def shard_argv(spec: CheckSpec, plan: ShardPlan, ids: list[str]) -> list[str]:
    """The exact serial-equivalent command that runs only ``ids``."""
    base = [spec.resolved_argv()[0], "-m", "unittest", *plan.flags]
    return base + list(ids)


def shard_env(env: dict[str, str], worktree: Path, plan: ShardPlan) -> dict[str, str]:
    """Environment for by-id runs: expose the check's top-level directory.

    ``unittest discover -s <dir>`` puts ``<dir>`` on ``sys.path`` and reports
    bare ids (``test_mod.Case.test_x``). Running those ids explicitly must
    resolve them the same way, otherwise every test would fail to import —
    so the same directory is injected through ``PYTHONPATH``, first, matching
    discover's ordering.
    """
    top = (Path(worktree) / plan.top_level_dir).resolve()
    child_env = dict(env)
    existing = child_env.get("PYTHONPATH")
    child_env["PYTHONPATH"] = str(top) + (os.pathsep + existing if existing else "")
    return child_env


def build_batches(spec: CheckSpec, plan: ShardPlan, ids: list[str], max_chars: int = MAX_BATCH_ARGV_CHARS) -> list[list[str]]:
    """Chunk a shard's ids so no single command line hits the OS argv ceiling.

    Chunks are sequential and ordered; their union is exactly ``ids``.
    """
    base = shard_argv(spec, plan, [])
    used = sum(len(part) + 1 for part in base)
    batches: list[list[str]] = []
    current: list[str] = []
    for test_id in ids:
        cost = len(test_id) + 1
        if current and used + cost > max_chars:
            batches.append(current)
            current = []
            used = sum(len(part) + 1 for part in base)
        current.append(test_id)
        used += cost
    if current:
        batches.append(current)
    return batches


def merge_check_results(spec: CheckSpec, components: list[CheckResult], label: str | None = None) -> CheckResult:
    """Merge per-batch/per-shard results for one check into a single result.

    Equivalence contract (why aggregation cannot hide a failure): shard id sets
    are disjoint, so summed ``failures``/``errors`` minus the union of
    ``failing_tests`` equals the sum of the per-shard unmatched counts — the
    exact quantity ``ratchet_compare`` bounds. Counts sum, ids union, the worst
    verdict wins, and an empty or unparsable component can only make the merged
    result UNKNOWN, never PASS.
    """
    if not components:
        raise CheckRunnerConfigError(f"no results to merge for check {spec.id!r}")
    counts_known = all(component.tests_run is not None for component in components)
    tests_run = sum(component.tests_run or 0 for component in components)
    failures = sum(component.failures or 0 for component in components)
    errors = sum(component.errors or 0 for component in components)
    skipped = sum(component.skipped or 0 for component in components)
    failing = sorted({name for component in components for name in component.failing_tests})
    reasons: list[str] = []
    for component in components:
        for reason in component.reasons:
            prefixed = f"{label}: {reason}" if label else reason
            if prefixed not in reasons:
                reasons.append(prefixed)
    if any(component.verdict == FAIL for component in components) or (counts_known and (failures + errors) > 0):
        verdict = FAIL
    elif any(component.verdict == UNKNOWN for component in components) or not counts_known:
        verdict = UNKNOWN
    elif tests_run == 0:
        verdict = UNKNOWN
        reasons.append("zero tests ran (nothing verified)")
    else:
        verdict = PASS
    exit_codes = [component.exit_code for component in components]
    exit_code = None if any(code is None for code in exit_codes) else next((code for code in exit_codes if code), 0)
    tail = "".join(component.output_tail for component in components)[-LOG_TAIL_CHARS:]
    full = "".join(component.output_full for component in components)
    return CheckResult(
        id=spec.id, argv=list(spec.argv), parser=spec.parser, required=spec.required,
        verdict=verdict, exit_code=exit_code,
        duration_seconds=sum(component.duration_seconds for component in components),
        timed_out=any(component.timed_out for component in components),
        tests_run=tests_run if counts_known else None,
        failures=failures if counts_known else None,
        errors=errors if counts_known else None,
        skipped=skipped if counts_known else None,
        failing_tests=failing, reasons=reasons, output_tail=tail, output_full=full,
    )


def unknown_component(spec: CheckSpec, reason: str) -> CheckResult:
    """A fail-closed placeholder: a missing shard can never look like a pass."""
    return CheckResult(
        id=spec.id, argv=list(spec.argv), parser=spec.parser, required=spec.required,
        verdict=UNKNOWN, exit_code=None, duration_seconds=0.0, timed_out=False,
        tests_run=None, failures=None, errors=None, skipped=None,
        failing_tests=[], reasons=[reason], output_tail="",
    )


# --------------------------------------------------------------------------- forge corroboration


class ForgeAdapter:
    """Reads CI results for a commit. Subclasses return None when unavailable."""

    name = "none"

    def check_runs(self, repo: Path, sha: str) -> list[dict[str, Any]] | None:  # pragma: no cover - interface
        raise NotImplementedError


class GitHubCliAdapter(ForgeAdapter):
    name = "github-cli"

    def check_runs(self, repo: Path, sha: str) -> list[dict[str, Any]] | None:
        if shutil.which("gh") is None:
            return None
        name = subprocess.run(["gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"],
                              cwd=str(repo), capture_output=True, text=True)
        if name.returncode != 0 or not name.stdout.strip():
            return None
        api = subprocess.run(
            ["gh", "api", f"repos/{name.stdout.strip()}/commits/{sha}/check-runs", "--paginate",
             "--jq", ".check_runs[] | {name, status, conclusion}"],
            cwd=str(repo), capture_output=True, text=True,
        )
        if api.returncode != 0:
            return None
        runs = []
        for line in api.stdout.splitlines():
            line = line.strip()
            if line:
                try:
                    runs.append(json.loads(line))
                except json.JSONDecodeError:
                    return None
        return runs


def corroborate(adapter: ForgeAdapter, repo: Path, snapshot: Snapshot, local_verdict: str) -> dict[str, Any]:
    if snapshot.includes_uncommitted:
        return {"adapter": adapter.name, "status": "NOT_APPLICABLE", "reason": "snapshot includes uncommitted changes; no CI run can exist for it"}
    runs = adapter.check_runs(repo, snapshot.commit)
    if runs is None:
        return {"adapter": adapter.name, "status": "UNAVAILABLE", "reason": "CI results could not be read (never treated as agreement)"}
    if not runs:
        return {"adapter": adapter.name, "status": "NO_RUNS", "runs": []}
    completed = all(r.get("status") == "completed" for r in runs)
    failed = [r.get("name") for r in runs if r.get("conclusion") not in (None, "success", "skipped", "neutral")]
    ci_verdict = (FAIL if failed else PASS) if completed else UNKNOWN
    if not completed:
        status = "PENDING"
    elif ci_verdict == local_verdict:
        status = "AGREES"
    else:
        status = "DIVERGENT"
    return {"adapter": adapter.name, "status": status, "ci_verdict": ci_verdict, "failed_runs": failed, "runs": runs}


# --------------------------------------------------------------------------- ratchet


def _unmatched_counts(check: dict[str, Any]) -> int:
    """Aggregate failures+errors not attributable to a named failing test id."""
    total = (check.get("failures") or 0) + (check.get("errors") or 0)
    named = len(set(check.get("failing_tests") or ()))
    return max(0, total - named)


def ratchet_compare(current: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    """New failures relative to a baseline receipt. UNKNOWN required checks fail the ratchet.

    Both axes are compared per check: the named failing ids and any aggregate
    failure/error counts the parser could not attribute to an id. Unmatched
    counts may never grow versus the baseline — growth is recorded in
    ``new_failures`` and fails the ratchet, so an unidentified new failure
    cannot hide behind a stable named set.
    """
    base_checks = {c["id"]: c for c in baseline.get("checks", [])}
    new_failures: dict[str, list[str]] = {}
    fixed: dict[str, list[str]] = {}
    reasons: list[str] = []
    for check in current.get("checks", []):
        base = base_checks.get(check["id"])
        if check["required"] and check["verdict"] == UNKNOWN:
            reasons.append(f"{check['id']}: current result UNKNOWN (fail closed)")
            continue
        if base is None:
            if check["required"] and check["verdict"] != PASS:
                reasons.append(f"{check['id']}: not in baseline and not passing")
            continue
        if base.get("verdict") == UNKNOWN:
            reasons.append(f"{check['id']}: baseline result UNKNOWN; cannot compare")
            continue
        current_failing = set(check.get("failing_tests") or [])
        base_failing = set(base.get("failing_tests") or [])
        added = sorted(current_failing - base_failing)
        removed = sorted(base_failing - current_failing)
        if added:
            new_failures[check["id"]] = added
        if removed:
            fixed[check["id"]] = removed
        base_unmatched = _unmatched_counts(base)
        current_unmatched = _unmatched_counts(check)
        if current_unmatched > base_unmatched:
            extra = current_unmatched - base_unmatched
            new_failures.setdefault(check["id"], []).append(
                f"<{extra} unidentified failure/error count(s) "
                f"(baseline {base_unmatched}, current {current_unmatched})>"
            )
            reasons.append(
                f"{check['id']}: unmatched failure/error counts grew "
                f"{base_unmatched} -> {current_unmatched} (fail closed)"
            )
        if check["verdict"] == FAIL and not current_failing:
            reasons.append(f"{check['id']}: failing without identifiable test ids (fail closed)")
    verdict = PASS if not new_failures and not reasons else (FAIL if new_failures else UNKNOWN)
    return {
        "baseline_receipt_id": baseline.get("receipt_id"),
        "baseline_commit": (baseline.get("target") or {}).get("commit"),
        "new_failures": new_failures,
        "fixed": fixed,
        "reasons": reasons,
        "verdict": verdict,
    }


# --------------------------------------------------------------------------- receipts


def _canonical(data: dict[str, Any]) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def seal_receipt(body: dict[str, Any]) -> dict[str, Any]:
    unsigned = {k: v for k, v in body.items() if k not in ("receipt_id", "receipt_digest")}
    digest = hashlib.sha256(_canonical(unsigned)).hexdigest()
    sealed = dict(unsigned)
    sealed["receipt_digest"] = f"sha256:{digest}"
    sealed["receipt_id"] = f"chk-{digest[:20]}"
    return sealed


def verify_receipt(receipt: dict[str, Any]) -> tuple[bool, str]:
    expected = seal_receipt(receipt)
    if receipt.get("schema") != RECEIPT_SCHEMA:
        return False, "unexpected schema"
    if receipt.get("receipt_digest") != expected["receipt_digest"] or receipt.get("receipt_id") != expected["receipt_id"]:
        return False, "receipt content does not match its digest (tampered or corrupted)"
    return True, "receipt digest verified"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_full_log(path: Path, output: str, max_bytes: int = FULL_LOG_MAX_BYTES) -> bool:
    """Persist a check's complete captured output next to its tail (capped).

    Truncation keeps both halves — the head, which tail-only retention drops
    (early-test output), and the tail, which holds the final summary — with an
    explicit marker stating how much was omitted. Disk pressure must never
    fail a verification run, so an OSError returns False instead of raising.
    """
    try:
        data = output.encode("utf-8", errors="replace")
        if len(data) > max_bytes:
            half = max_bytes // 2
            marker = (
                FULL_LOG_TRUNCATED_MARKER.format(cap=max_bytes, omitted=len(data) - 2 * half) + "\n"
            ).encode("utf-8")
            data = data[:half] + marker + data[-half:]
        path.write_bytes(data)
        return True
    except OSError:
        return False


# --------------------------------------------------------------------------- execution modes


def _runner_env(run_tmp: Path) -> dict[str, str]:
    env = dict(os.environ)
    env.update({
        "PYTHONDONTWRITEBYTECODE": "1",
        "COSMOS_CHECK_RUN": "1",
        "TMP": str(run_tmp), "TEMP": str(run_tmp), "TMPDIR": str(run_tmp),
    })
    return env


def _ignore_prefixes(cosmos_state: Path, receipts_dir: Path, monitor_dir: Path, run_id: str) -> tuple[str, ...]:
    """State-guard exclusions: the receipt store plus *this run's* progress file.

    Only ``run-monitor/<run_id>`` is exempt — a check that writes any other
    file under ``.cosmos/run-monitor`` is still pollution and still fails.
    """
    prefixes: list[str] = []
    try:
        prefixes.append(Path(receipts_dir).resolve().relative_to(cosmos_state.resolve()).as_posix())
    except ValueError:
        prefixes.append("\0")
    try:
        monitor_rel = Path(monitor_dir).resolve().relative_to(cosmos_state.resolve()).as_posix()
        prefixes.append(f"{monitor_rel}/{run_id}")
    except ValueError:
        prefixes.append("\0")
    return tuple(prefixes)


def _line_handler(progress: RunProgress, parser: str) -> Callable[[str], None]:
    def on_line(line: str) -> None:
        test_id, failed = line_progress(line, parser)
        if test_id is not None:
            progress.note_test(test_id, failed=failed)

    return on_line


def _execute_checks(
    checks: list[CheckSpec],
    cwd: Path,
    env: dict[str, str],
    progress: RunProgress,
    *,
    phase: str = "execute",
) -> list[CheckResult]:
    """Run checks serially in ``cwd`` — the original path, now observable.

    Semantics are unchanged (same argv, same timeouts, same evaluation); only
    progress emission is added, at each phase and test boundary.
    """
    results: list[CheckResult] = []
    for spec in checks:
        progress.update(mark_progress=True, phase=phase, check=spec.id, shard=None)
        progress.write(force=True)
        t0 = time.monotonic()
        exit_code, output, timed_out, launch_error = _execute(
            spec.resolved_argv(), cwd, env, spec.timeout_seconds,
            on_line=_line_handler(progress, spec.parser),
            on_tick=lambda: progress.write(),
            on_start=lambda pid: progress.set_executor(pid),
        )
        results.append(evaluate_check(spec, exit_code, output, timed_out, launch_error, time.monotonic() - t0))
        progress.set_executor(None)
        progress.update(mark_progress=True, check=None)
        progress.write(force=True)
    return results


def _discovery_timeout(spec: CheckSpec) -> float:
    return float(min(DISCOVERY_TIMEOUT_SECONDS, max(60, spec.timeout_seconds)))


def _load_population(path: Path, snapshot: Snapshot) -> dict[str, list[str]]:
    """Read the aggregator's population file; bound to this exact snapshot."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CheckRunnerConfigError(f"cannot read population file {path}: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != POPULATION_SCHEMA:
        raise CheckRunnerConfigError(f"population file {path} must have schema {POPULATION_SCHEMA!r}")
    target = data.get("target") or {}
    if target.get("commit") != snapshot.commit or target.get("tree") != snapshot.tree:
        raise CheckRunnerConfigError("population file does not match the snapshot under test (fail closed)")
    checks = data.get("checks")
    if not isinstance(checks, dict):
        raise CheckRunnerConfigError("population file has no checks mapping")
    population: dict[str, list[str]] = {}
    for check_id, ids in checks.items():
        if not isinstance(check_id, str) or not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
            raise CheckRunnerConfigError(f"population for {check_id!r} must be a list of test ids")
        population[check_id] = sorted(set(ids))
    return population


def empty_population_result(spec: CheckSpec, reason: str = "zero tests ran (nothing verified)") -> CheckResult:
    """Serial-equivalent result for a check whose population is empty (UNKNOWN)."""
    return CheckResult(
        id=spec.id, argv=list(spec.argv), parser=spec.parser, required=spec.required,
        verdict=UNKNOWN, exit_code=0, duration_seconds=0.0, timed_out=False,
        tests_run=0, failures=0, errors=0, skipped=0, failing_tests=[], reasons=[reason], output_tail="",
    )


def _run_shard_worker(
    repo: Path,
    snapshot: Snapshot,
    *,
    profile: str,
    policy_path: Path | None,
    shard_index: int,
    shard_count: int,
    population_path: Path | None,
    result_out: Path,
    run_id: str,
    objective: str,
    work_unit: str,
    progress_enabled: bool,
    progress_protocol: bool,
    keep_worktree: bool,
    monitor_dir: Path,
    ignore: tuple[str, ...],
    expected: tuple[float | None, float | None],
) -> dict[str, Any]:
    """Run shard ``shard_index`` of the population in an isolated worktree.

    The worker never writes a receipt and never gates: it produces a shard
    payload for the aggregator, which is the only component allowed to seal a
    receipt. Progress goes to the protocol stream when the aggregator drives it
    (single writer), otherwise to the run's own progress file.
    """
    run_root = Path(tempfile.mkdtemp(prefix="cosmos-shard-"))
    worktree = run_root / "worktree"
    run_tmp = run_root / "tmp"
    run_tmp.mkdir()
    p50, p95 = expected
    progress = RunProgress(
        monitor_dir, run_id, objective, work_unit,
        expected_p50=p50, expected_p95=p95,
        enabled=progress_enabled and not progress_protocol,
        protocol=progress_protocol,
    )
    shard_label = f"{shard_index + 1}/{shard_count}"
    results: list[CheckResult] = []
    empty_checks: list[str] = []
    payload_reasons: list[str] = []
    populations: dict[str, list[str]] = {}
    bucket_total = 0
    policy_digest = None
    polluted: list[str] = []
    worktree_created = False
    try:
        _git(repo, "worktree", "add", "--detach", str(worktree), snapshot.commit)
        worktree_created = True
        effective_policy = policy_path or (worktree / POLICY_RELATIVE_PATH)
        checks, policy_digest, _meta = load_policy_full(effective_policy, profile)
        env = _runner_env(run_tmp)
        progress.update(mark_progress=True, phase="discovery", worktree=str(worktree))
        progress.write(force=True)
        if population_path is not None:
            populations = _load_population(population_path, snapshot)
        else:
            for spec in checks:
                plan = shardable_plan(spec)
                if plan is None:
                    continue
                ids = discover_population(plan, worktree, env, _discovery_timeout(spec),
                                          run_root / f"population-{spec.id}.json")
                if ids is None:
                    payload_reasons.append(
                        f"{spec.id}: discovery failed in the shard worker (the aggregator must run it serially)")
                    continue
                populations[spec.id] = ids
        before = _state_fingerprint(repo / ".cosmos")
        progress.update(mark_progress=True, phase="execute", shard=shard_label)
        progress.write(force=True)
        for spec in checks:
            plan = shardable_plan(spec)
            if plan is None:
                continue  # non-shardable checks are the aggregator's serial remainder
            ids = populations.get(spec.id)
            if ids is None:
                payload_reasons.append(f"{spec.id}: absent from the shard population")
                continue
            bucket = [test_id for test_id in ids if shard_index_for(test_id, shard_count) == shard_index]
            bucket_total += len(bucket)
            if not bucket:
                empty_checks.append(spec.id)
                continue
            progress.update(mark_progress=True, check=spec.id, tests_discovered=len(bucket))
            progress.write(force=True)
            batches = build_batches(spec, plan, bucket)
            batch_env = shard_env(env, worktree, plan)
            components: list[CheckResult] = []
            for batch_number, batch in enumerate(batches, start=1):
                argv = shard_argv(spec, plan, batch)
                batch_spec = CheckSpec(spec.id, tuple(argv), spec.parser, spec.timeout_seconds, spec.required)
                t0 = time.monotonic()
                exit_code, output, timed_out, launch_error = _execute(
                    argv, worktree, batch_env, spec.timeout_seconds,
                    on_line=_line_handler(progress, spec.parser),
                    on_tick=lambda: progress.write(),
                    on_start=lambda pid: progress.set_executor(pid),
                )
                component = evaluate_check(batch_spec, exit_code, output, timed_out, launch_error, time.monotonic() - t0)
                tag = f"shard {shard_label}" + (f" batch {batch_number}" if len(batches) > 1 else "")
                component.reasons = [f"{tag}: {reason}" for reason in component.reasons]
                components.append(component)
                progress.set_executor(None)
            merged = merge_check_results(spec, components)
            results.append(merged)
            progress.update(mark_progress=True, check=None)
            progress.write(force=True)
        polluted = _changed_paths(before, _state_fingerprint(repo / ".cosmos"), ignore)
    finally:
        if worktree_created and not keep_worktree:
            _git(repo, "worktree", "remove", "--force", str(worktree), check=False)
            _git(repo, "worktree", "prune", check=False)
        if not keep_worktree:
            shutil.rmtree(run_root, ignore_errors=True)

    payload: dict[str, Any] = {
        "schema": SHARD_PAYLOAD_SCHEMA,
        "run_id": run_id,
        "shard": {"index": shard_index, "count": shard_count},
        "target": {"commit": snapshot.commit, "tree": snapshot.tree},
        "policy": {"profile": profile, "digest": policy_digest},
        "checks": [result.to_payload_dict() for result in results],
        "empty_checks": sorted(empty_checks),
        "tests_discovered": bucket_total,
        "tests_completed": sum(result.tests_run or 0 for result in results),
        "state_guard": {"watched": ".cosmos", "changed_paths": polluted[:50], "changed_count": len(polluted)},
        "reasons": payload_reasons,
    }
    result_out = Path(result_out)
    try:
        result_out.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CheckRunnerConfigError(f"cannot create shard result directory {result_out.parent}: {exc}") from exc
    if not _atomic_write_json(result_out, payload):
        raise CheckRunnerConfigError(f"cannot write shard result to {result_out}")
    payload["result_out"] = str(result_out)
    progress.update(mark_progress=True, phase="done", check=None)
    progress.write(force=True)
    return payload


def _payload_verdict(payload: dict[str, Any]) -> str:
    """Verdict of a shard payload using the receipt's required-check semantics.

    A payload with no required results is UNKNOWN: partial coverage can never
    read as success.
    """
    required = [check for check in payload.get("checks", []) if check.get("required")]
    if any(check.get("verdict") == FAIL for check in required):
        return FAIL
    if required and all(check.get("verdict") == PASS for check in required):
        return PASS
    return UNKNOWN


def _validate_payload(
    payload: Any,
    *,
    shard_index: int,
    shard_count: int,
    snapshot: Snapshot,
    profile: str,
    run_id: str,
    expected_check_ids: set[str],
    expected_discovered: int,
) -> tuple[str | None, dict[str, CheckResult]]:
    """Return (rejection reason, parsed results). A rejection fails closed."""
    if not isinstance(payload, dict):
        return "payload is not an object", {}
    if payload.get("schema") != SHARD_PAYLOAD_SCHEMA:
        return f"payload schema is not {SHARD_PAYLOAD_SCHEMA!r}", {}
    if payload.get("run_id") != run_id:
        return "run id mismatch", {}
    shard = payload.get("shard")
    if not isinstance(shard, dict) or shard.get("index") != shard_index or shard.get("count") != shard_count:
        return "shard identity mismatch", {}
    target = payload.get("target")
    if not isinstance(target, dict) or target.get("commit") != snapshot.commit or target.get("tree") != snapshot.tree:
        return "target commit/tree mismatch", {}
    policy = payload.get("policy")
    if not isinstance(policy, dict) or policy.get("profile") != profile:
        return "profile mismatch", {}
    checks = payload.get("checks")
    empty = payload.get("empty_checks")
    if not isinstance(checks, list) or not isinstance(empty, list):
        return "payload has no checks list", {}
    results: dict[str, CheckResult] = {}
    try:
        for entry in checks:
            result = CheckResult.from_dict(entry)
            if result.id in results:
                return f"duplicate check {result.id!r}", {}
            results[result.id] = result
    except (KeyError, TypeError, ValueError) as exc:
        return f"malformed check entry ({exc})", {}
    if set(results) & set(empty):
        return "check reported both executed and empty", {}
    if set(results) | set(empty) != expected_check_ids:
        return "check coverage differs from the shardable set", {}
    if payload.get("tests_discovered") != expected_discovered:
        return (f"discovered-count mismatch (payload {payload.get('tests_discovered')!r}, "
                f"expected {expected_discovered})"), {}
    completed = payload.get("tests_completed")
    if completed != sum(result.tests_run or 0 for result in results.values()):
        return "completed-count mismatch", {}
    guard = payload.get("state_guard")
    if not isinstance(guard, dict) or not isinstance(guard.get("changed_count"), int):
        return "malformed state guard", {}
    if not isinstance(payload.get("reasons"), list):
        return "malformed reasons", {}
    return None, results


def _drain_child(job: dict[str, Any], shard_state: dict[int, dict[str, Any]], progress: RunProgress) -> None:
    while True:
        try:
            line = job["q"].get_nowait()
        except queue.Empty:
            return
        if line is None:
            job["stdout_closed"] = True
            return
        text = line.decode("utf-8", errors="replace")
        if text.startswith(PROGRESS_PROTOCOL_PREFIX):
            try:
                document = json.loads(text[len(PROGRESS_PROTOCOL_PREFIX):])
            except json.JSONDecodeError:
                continue
            _merge_child_event(document, shard_state, progress)
        else:
            job["tail"].append(text)
            joined = "".join(job["tail"])
            if len(joined) > LOG_TAIL_CHARS:
                job["tail"] = [joined[-LOG_TAIL_CHARS:]]


def _merge_child_event(document: Any, shard_state: dict[int, dict[str, Any]], progress: RunProgress) -> None:
    """Fold one worker's progress document into the run's single document.

    Counters are cumulative per worker, so the aggregate is a sum over workers.
    The stall clock only advances when the event carries real forward motion —
    a worker that keeps ticking without completing anything cannot mask a stall.
    """
    if not isinstance(document, dict) or document.get("schema") != PROGRESS_SCHEMA:
        return
    shard = document.get("shard")
    if isinstance(shard, str):
        match = re.fullmatch(r"(\d+)/(\d+)", shard)
        index: int | None = int(match.group(1)) - 1 if match else None
    else:
        index = None
    state = shard_state.setdefault(
        index if index is not None else -1, {"completed": -1, "current": None, "check": None}
    )
    completed = int(document.get("tests_completed") or 0)
    current = document.get("current_test")
    check = document.get("check")
    moved = (
        completed > state["completed"]
        or (current is not None and current != state["current"])
        or (check is not None and check != state["check"])
    )
    state["completed"] = max(state["completed"], completed)
    state["current"] = current
    state["check"] = check
    fields: dict[str, Any] = {
        "tests_completed": sum(max(0, entry["completed"]) for entry in shard_state.values()),
        "shard": shard,
        "check": check,
        "worktree": document.get("worktree"),
        "cpu_percent": document.get("cpu_percent"),
    }
    if moved:
        fields["current_test"] = current
    progress.update(mark_progress=moved, **fields)
    failures = document.get("failures_so_far")
    if isinstance(failures, list):
        progress.note_failures([item for item in failures if isinstance(item, str)])
    progress.write(force=moved)


def _run_sharded(
    repo: Path,
    snapshot: Snapshot,
    checks: list[CheckSpec],
    *,
    profile: str,
    policy_path: Path | None,
    worktree: Path,
    env: dict[str, str],
    run_root: Path,
    run_id: str,
    objective: str,
    work_unit: str,
    shard_count: int,
    progress: RunProgress,
    keep_worktree: bool,
    shard_grace_seconds: int,
    ignore: tuple[str, ...],
) -> tuple[list[CheckResult], dict[str, Any], list[str]]:
    """Discover the population, run ``shard_count`` concurrent isolated workers,
    and merge their payloads into policy-ordered results.

    Returns (results, sharding block, top-level receipt reasons). Any missing,
    wedged, timed-out or malformed shard becomes an UNKNOWN component, so the
    merge can only fail closed.
    """
    reasons: list[str] = []
    progress.update(mark_progress=True, phase="discovery", worktree=str(worktree))
    progress.write(force=True)
    plans: dict[str, ShardPlan] = {}
    populations: dict[str, list[str]] = {}
    fallback: list[str] = []
    for spec in checks:
        plan = shardable_plan(spec)
        if plan is None:
            continue
        ids = discover_population(plan, worktree, env, _discovery_timeout(spec),
                                  run_root / f"population-{spec.id}.json")
        if ids is None:
            fallback.append(f"{spec.id}: discovery unavailable; running it serially")
            continue
        plans[spec.id] = plan
        populations[spec.id] = ids
    if not plans or not any(populations.values()):
        results = _execute_checks(checks, worktree, env, progress, phase="execute")
        block = {
            "enabled": False,
            "count": shard_count,
            "algorithm": "sha256-mod-n",
            "reason": "no shardable test population" if plans else "no shardable check",
            "fallback": fallback,
        }
        return results, block, reasons

    population_path = run_root / "population.json"
    if not _atomic_write_json(population_path, {
        "schema": POPULATION_SCHEMA,
        "run_id": run_id,
        "target": {"commit": snapshot.commit, "tree": snapshot.tree},
        "checks": {check_id: populations[check_id] for check_id in plans},
    }):
        raise CheckRunnerConfigError("cannot write the shard population file")
    discovered_total = sum(len(ids) for ids in populations.values())
    progress.update(mark_progress=True, tests_discovered=discovered_total)
    progress.write(force=True)

    shard_specs = [spec for spec in checks if spec.id in plans]
    remainder = [spec for spec in checks if spec.id not in plans]
    # Bounded per-shard budget: everything the workers can run, end to end,
    # plus fixed setup slack (worktree creation and worker startup).
    budget = float(sum(spec.timeout_seconds for spec in shard_specs) + shard_grace_seconds)
    expected_discovered = {
        index: sum(
            len([t for t in populations[check_id] if shard_index_for(t, shard_count) == index])
            for check_id in plans
        )
        for index in range(shard_count)
    }

    jobs: list[dict[str, Any]] = []
    # Spawn the runner by its absolute file path: the target repo (and any test
    # fixture repo) need not be importable as ``tools``, and the executing copy
    # of this module is exactly the code the workers run.
    runner_file = str(Path(__file__).resolve())
    for index in range(shard_count):
        argv = [
            sys.executable, runner_file, "run",
            "--repo", str(repo), "--target", snapshot.commit, "--profile", profile,
            "--shard", f"{index + 1}/{shard_count}",
            "--population", str(population_path),
            "--result-out", str(run_root / f"shard-{index}.json"),
            "--run-id", run_id,
            "--progress-stream",
            "--objective", objective,
            "--work-unit", work_unit,
            "--shard-grace", str(shard_grace_seconds),
        ]
        if policy_path is not None:
            argv += ["--policy", str(policy_path)]
        if keep_worktree:
            argv += ["--keep-worktree"]
        child_env = dict(env)
        child_env["PYTHONUNBUFFERED"] = "1"
        child_tmp = run_root / f"tmp-{index}"
        child_tmp.mkdir(exist_ok=True)
        child_env.update({"TMP": str(child_tmp), "TEMP": str(child_tmp), "TMPDIR": str(child_tmp)})
        popen_kwargs: dict[str, Any] = {
            "cwd": str(repo), "env": child_env, "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True
        if index:
            # Stagger starts so concurrent ``git worktree add`` calls on the
            # same repository never race each other's locks.
            time.sleep(0.15 * index)
        proc = subprocess.Popen(argv, **popen_kwargs)
        reader_queue: queue.Queue[bytes | None] = queue.Queue()
        _reader_thread(proc.stdout, reader_queue)
        jobs.append({
            "index": index, "proc": proc, "q": reader_queue, "argv": argv,
            "started": time.monotonic(), "deadline": time.monotonic() + budget,
            "stdout_closed": False, "done": False, "timed_out": False,
            "exit_code": None, "tail": [],
        })

    shard_state: dict[int, dict[str, Any]] = {}
    progress.update(mark_progress=True, phase="shards", shard=None, check=None)
    progress.set_cpu_source("external")
    progress.write(force=True)
    pending = list(jobs)
    while pending:
        still: list[dict[str, Any]] = []
        for job in pending:
            _drain_child(job, shard_state, progress)
            if job["stdout_closed"] and job["proc"].poll() is not None:
                job["done"] = True
                job["exit_code"] = job["proc"].returncode
                continue
            if time.monotonic() >= job["deadline"]:
                job["timed_out"] = True
                _kill_process_tree(job["proc"])
                _drain_child(job, shard_state, progress)
                job["exit_code"] = job["proc"].poll()
                job["done"] = True
                job["tail"].append(f"[killed after per-shard budget of {budget:.0f}s]\n")
                continue
            still.append(job)
        pending = still
        if pending:
            progress.write(force=False)
            time.sleep(0.1)
    for job in jobs:
        try:
            if job["proc"].stdout is not None:
                job["proc"].stdout.close()
        except OSError:
            pass

    # -- aggregate -------------------------------------------------------
    progress.update(mark_progress=True, phase="aggregate", shard=None, check=None)
    progress.write(force=True)
    payloads: dict[int, dict[str, Any]] = {}
    results_by_shard: dict[int, dict[str, CheckResult]] = {}
    problems: dict[int, str] = {}
    for job in jobs:
        index = job["index"]
        path = run_root / f"shard-{index}.json"
        if job["timed_out"]:
            problems[index] = f"shard {index + 1}/{shard_count} exceeded the per-shard budget of {budget:.0f}s"
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            problems[index] = (f"shard {index + 1}/{shard_count} produced no readable result "
                               f"(exit code {job['exit_code']}); {exc}")
            continue
        rejection, parsed = _validate_payload(
            payload,
            shard_index=index, shard_count=shard_count, snapshot=snapshot, profile=profile,
            run_id=run_id, expected_check_ids=set(plans), expected_discovered=expected_discovered[index],
        )
        if rejection:
            problems[index] = f"shard {index + 1}/{shard_count} result rejected: {rejection}"
            continue
        payloads[index] = payload
        results_by_shard[index] = parsed
    for index in sorted(problems):
        message = problems[index]
        tail = "".join(jobs[index]["tail"]).strip().replace("\n", " ")
        if tail:
            message = f"{message} | tail: {tail[-400:]}"
        reasons.append(message)

    remainder_results = []
    progress.set_cpu_source("own")
    if remainder:
        remainder_results = _execute_checks(remainder, worktree, env, progress, phase="remainder")
    merged: dict[str, CheckResult] = {result.id: result for result in remainder_results}
    for spec in shard_specs:
        components: list[CheckResult] = []
        for index in range(shard_count):
            if index in problems:
                components.append(unknown_component(spec, problems[index]))
            elif spec.id in results_by_shard.get(index, {}):
                components.append(results_by_shard[index][spec.id])
            else:
                components.append(unknown_component(spec, f"shard {index + 1}/{shard_count} did not report {spec.id}"))
        merged[spec.id] = merge_check_results(spec, components) if components else empty_population_result(spec)
    results: list[CheckResult] = []
    for spec in checks:
        if spec.id in merged:
            results.append(merged[spec.id])
        else:
            results.append(unknown_component(spec, "no shard or remainder result produced this check (fail closed)"))

    block: dict[str, Any] = {
        "enabled": True,
        "count": shard_count,
        "algorithm": "sha256-mod-n",
        "tests_discovered": discovered_total,
        "per_shard_timeout_seconds": round(budget, 3),
        "fallback": fallback,
        "shards": [
            {
                "index": job["index"],
                "pid": job["proc"].pid,
                "exit_code": job["exit_code"],
                "timed_out": job["timed_out"],
                "duration_seconds": round(time.monotonic() - job["started"], 3),
                "tests_completed": shard_state.get(job["index"], {}).get("completed", 0),
            }
            for job in jobs
        ],
    }
    if problems:
        block["problems"] = {str(index): problems[index] for index in sorted(problems)}
    return results, block, reasons


def run_checks(
    repo: Path | str,
    *,
    target: str = WORKTREE_TARGET,
    profile: str = "standard",
    policy_path: Path | None = None,
    baseline: dict[str, Any] | None = None,
    gate: str = "strict",
    adapter: ForgeAdapter | None = None,
    receipts_dir: Path | None = None,
    keep_worktree: bool = False,
    shards: int | None = None,
    shard: tuple[int, int] | None = None,
    run_id: str | None = None,
    objective: str | None = None,
    work_unit: str | None = None,
    progress: bool = True,
    progress_protocol: bool = False,
    result_out: Path | str | None = None,
    population_path: Path | str | None = None,
    shard_grace_seconds: int = SHARD_OVERHEAD_SECONDS,
    monitor_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Snapshot, isolate, run required checks, and return a sealed receipt (also written to disk).

    Modes:
      * default — serial execution in one isolated worktree (original behavior).
      * ``shards=N`` — aggregator: N concurrent isolated workers, one merged
        sealed receipt.
      * ``shard=(index, count)`` — worker: one slice, returned as a shard
        payload (never a receipt, never a gate).
    """
    if gate not in ("strict", "ratchet"):
        raise CheckRunnerConfigError("gate must be 'strict' or 'ratchet'")
    if gate == "ratchet" and baseline is None:
        raise CheckRunnerConfigError("gate 'ratchet' requires a baseline receipt")
    if shards is not None and (not isinstance(shards, int) or isinstance(shards, bool) or shards < 1):
        raise CheckRunnerConfigError("shards must be a positive integer")
    if shard is None and (population_path is not None or progress_protocol or result_out is not None):
        raise CheckRunnerConfigError("--population, --progress-stream and --result-out require --shard I/N")
    shard_index: int | None = None
    shard_count: int | None = None
    if shard is not None:
        shard_index, shard_count = shard
        if shards is not None:
            raise CheckRunnerConfigError("--shard and --shards are mutually exclusive")
        if shard_count < 1 or shard_index < 0 or shard_index >= shard_count:
            raise CheckRunnerConfigError(f"invalid shard spec {shard_index + 1}/{shard_count}")
        if gate != "strict" or baseline is not None:
            raise CheckRunnerConfigError(
                "a shard worker cannot gate: run --shards N so the aggregator compares the baseline "
                "against the merged receipt")

    repo = Path(_git(Path(repo), "rev-parse", "--show-toplevel").stdout.strip())
    run_id = run_id or _new_run_id()
    started = _utc_now()
    snapshot = snapshot_target(repo, target)
    monitor_dir = Path(monitor_dir) if monitor_dir else (repo / RUN_MONITOR_RELATIVE_DIR)
    receipts_dir = receipts_dir or (repo / RECEIPTS_RELATIVE_DIR)
    cosmos_state = repo / ".cosmos"
    ignore = _ignore_prefixes(cosmos_state, receipts_dir, monitor_dir, run_id)
    objective = objective or os.environ.get("COSMOS_OBJECTIVE") or f"verify {profile} profile @ {snapshot.commit[:12]}"
    work_unit = work_unit or os.environ.get("COSMOS_WORK_UNIT") or f"check-runner:{profile}"

    if shard_index is not None:
        # -- worker mode: one slice, one payload, no receipt, no gate -------
        out_path = Path(result_out) if result_out else (
            Path(tempfile.gettempdir()) / f"cosmos-shard-{run_id}-{shard_index + 1}of{shard_count}.json")
        return _run_shard_worker(
            repo, snapshot,
            profile=profile, policy_path=policy_path,
            shard_index=shard_index, shard_count=shard_count,
            population_path=Path(population_path) if population_path else None,
            result_out=out_path, run_id=run_id, objective=objective, work_unit=work_unit,
            progress_enabled=progress, progress_protocol=progress_protocol,
            keep_worktree=keep_worktree, monitor_dir=monitor_dir, ignore=ignore,
            expected=expected_percentiles(repo, profile),
        )

    run_root = Path(tempfile.mkdtemp(prefix="cosmos-check-"))
    worktree = run_root / "worktree"
    run_tmp = run_root / "tmp"
    run_tmp.mkdir()
    p50, p95 = expected_percentiles(repo, profile)
    run_progress = RunProgress(
        monitor_dir, run_id, objective, work_unit,
        expected_p50=p50, expected_p95=p95, enabled=progress,
    )
    run_progress.write(force=True)

    results: list[CheckResult] = []
    reasons: list[str] = []
    policy_digest = None
    sharding_block: dict[str, Any] | None = None
    worktree_created = False
    polluted: list[str] = []
    try:
        _git(repo, "worktree", "add", "--detach", str(worktree), snapshot.commit)
        worktree_created = True
        run_progress.update(mark_progress=True, worktree=str(worktree))
        run_progress.write(force=True)
        effective_policy = policy_path or (worktree / POLICY_RELATIVE_PATH)
        checks, policy_digest, profile_meta = load_policy_full(effective_policy, profile)
        env = _runner_env(run_tmp)
        before = _state_fingerprint(cosmos_state)
        effective_shards = profile_meta["shards"] if shards is None else shards
        if effective_shards > 1 and any(shardable_plan(spec) for spec in checks):
            results, sharding_block, shard_reasons = _run_sharded(
                repo, snapshot, checks,
                profile=profile, policy_path=policy_path, worktree=worktree, env=env,
                run_root=run_root, run_id=run_id, objective=objective, work_unit=work_unit,
                shard_count=effective_shards, progress=run_progress,
                keep_worktree=keep_worktree, shard_grace_seconds=shard_grace_seconds, ignore=ignore,
            )
            reasons.extend(shard_reasons)
        else:
            results = _execute_checks(checks, worktree, env, run_progress, phase="execute")
        after = _state_fingerprint(cosmos_state)
        polluted = _changed_paths(before, after, ignore)
    finally:
        if worktree_created and not keep_worktree:
            _git(repo, "worktree", "remove", "--force", str(worktree), check=False)
            _git(repo, "worktree", "prune", check=False)
        if not keep_worktree:
            shutil.rmtree(run_root, ignore_errors=True)

    required = [r for r in results if r.required]
    if any(r.verdict == FAIL for r in required):
        verdict = FAIL
    elif required and all(r.verdict == PASS for r in required):
        verdict = PASS
    else:
        verdict = UNKNOWN
        if not required:
            reasons.append("profile has no required checks (nothing verified)")
    if polluted:
        reasons.append(f"checks modified the operator's real .cosmos state ({len(polluted)} paths); isolation not proven")
        if verdict == PASS:
            verdict = UNKNOWN

    body: dict[str, Any] = {
        "schema": RECEIPT_SCHEMA,
        "runner_version": RUNNER_VERSION,
        "started_at": started,
        "completed_at": _utc_now(),
        "target": {
            "requested": snapshot.requested,
            "commit": snapshot.commit,
            "tree": snapshot.tree,
            "base_head": snapshot.base_head,
            "includes_uncommitted": snapshot.includes_uncommitted,
            "excluded_paths": list(snapshot.excluded_paths),
        },
        "policy": {"profile": profile, "digest": policy_digest, "source": "snapshot" if policy_path is None else str(policy_path)},
        "environment": {"python": platform.python_version(), "platform": platform.platform(), "isolation": "git-worktree"},
        "checks": [r.to_dict() for r in results],
        "state_guard": {"watched": ".cosmos", "changed_paths": polluted[:50], "changed_count": len(polluted)},
        "verdict": verdict,
        "reasons": reasons,
        "gate": gate,
    }
    if sharding_block is not None:
        body["sharding"] = sharding_block
    if baseline is not None:
        body["ratchet"] = ratchet_compare(body, baseline)
    body["gate_verdict"] = body["ratchet"]["verdict"] if gate == "ratchet" else verdict
    if adapter is not None:
        body["ci"] = corroborate(adapter, repo, snapshot, verdict)

    receipt = seal_receipt(body)
    receipts_dir.mkdir(parents=True, exist_ok=True)
    logs_dir = receipts_dir / receipt["receipt_id"]
    logs_dir.mkdir(exist_ok=True)
    for result in results:
        (logs_dir / f"{result.id}.tail.log").write_text(result.output_tail, encoding="utf-8")
        write_full_log(logs_dir / f"{result.id}.full.log", result.output_full)
    (receipts_dir / f"{receipt['receipt_id']}.json").write_text(json.dumps(receipt, indent=2, ensure_ascii=False), encoding="utf-8")

    if all(result.tests_run is not None for result in results):
        run_progress.update(tests_discovered=sum(result.tests_run or 0 for result in results))
    run_progress.update(mark_progress=True, phase="done", check=None, shard=None)
    run_progress.write(force=True)
    return receipt


# --------------------------------------------------------------------------- CLI


def _summary(receipt: dict[str, Any]) -> str:
    target = receipt["target"]
    lines = [
        f"Cosmos check receipt {receipt['receipt_id']}",
        f"  target: {target['requested']} -> commit {target['commit'][:12]} (tree {target['tree'][:12]})"
        + (" [includes uncommitted changes]" if target["includes_uncommitted"] else ""),
        f"  profile: {receipt['policy']['profile']}   isolation: {receipt['environment']['isolation']}",
    ]
    for check in receipt["checks"]:
        counts = ""
        if check["tests_run"] is not None:
            counts = f" ran={check['tests_run']} failures={check['failures']} errors={check['errors']} skipped={check['skipped']}"
        lines.append(f"  [{check['verdict']}] {check['id']} ({check['duration_seconds']}s){counts}")
        for reason in check["reasons"]:
            lines.append(f"      - {reason}")
        for test in check["failing_tests"][:25]:
            lines.append(f"      x {test}")
    for reason in receipt["reasons"]:
        lines.append(f"  ! {reason}")
    sharding = receipt.get("sharding")
    if isinstance(sharding, dict):
        state = "enabled" if sharding.get("enabled") else "disabled"
        lines.append(
            f"  sharding: {state} count={sharding.get('count')} "
            f"algorithm={sharding.get('algorithm', 'n/a')} "
            f"discovered={sharding.get('tests_discovered', 'n/a')}"
        )
        for problem in sharding.get("problems", {}).values():
            lines.append(f"      - {problem}")
    if "ratchet" in receipt:
        ratchet = receipt["ratchet"]
        lines.append(f"  ratchet vs {ratchet['baseline_receipt_id']}: {ratchet['verdict']}")
        for check_id, tests in ratchet["new_failures"].items():
            for test in tests:
                lines.append(f"      NEW {check_id}: {test}")
        for reason in ratchet["reasons"]:
            lines.append(f"      - {reason}")
    if "ci" in receipt:
        lines.append(f"  CI corroboration ({receipt['ci']['adapter']}): {receipt['ci']['status']}")
    lines.append(f"  VERDICT: {receipt['verdict']}   GATE ({receipt['gate']}): {receipt['gate_verdict']}")
    return "\n".join(lines)


def _load_receipt(path: str) -> dict[str, Any]:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CheckRunnerConfigError(f"cannot read receipt {path}: {exc}") from exc


def _parse_shard_arg(value: str) -> tuple[int, int]:
    """Parse ``I/N`` (1-based shard selection) into a 0-based (index, count)."""
    match = re.fullmatch(r"(\d+)/(\d+)", value.strip())
    if not match:
        raise argparse.ArgumentTypeError(f"shard must look like I/N (e.g. 1/4), got {value!r}")
    selected, total = int(match.group(1)), int(match.group(2))
    if total < 1 or selected < 1 or selected > total:
        raise argparse.ArgumentTypeError(f"shard {value!r} out of range (1 <= I <= N)")
    return selected - 1, total


def _payload_summary(payload: dict[str, Any], verdict: str) -> str:
    shard = payload.get("shard", {})
    lines = [
        (
            f"Cosmos check shard {shard.get('index', '?') + 1 if isinstance(shard.get('index'), int) else '?'}"
            f"/{shard.get('count', '?')}  VERDICT: {verdict}"
        ),
        f"  target: commit {payload['target']['commit'][:12]} (tree {payload['target']['tree'][:12]})",
        (
            f"  profile: {payload['policy']['profile']}   checks reported: {len(payload['checks'])}"
            f"   empty: {payload['empty_checks']}"
        ),
        f"  result: {payload.get('result_out', '(not recorded)')}",
    ]
    for check in payload["checks"]:
        counts = ""
        if check["tests_run"] is not None:
            counts = f" ran={check['tests_run']} failures={check['failures']} errors={check['errors']}"
        lines.append(f"  [{check['verdict']}] {check['id']} ({check['duration_seconds']}s){counts}")
        for reason in check["reasons"]:
            lines.append(f"      - {reason}")
        for test in check["failing_tests"][:25]:
            lines.append(f"      x {test}")
    for reason in payload.get("reasons", []):
        lines.append(f"  ! {reason}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos-check-runner", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    run_p = sub.add_parser("run", help="run required checks in an isolated worktree")
    run_p.add_argument("--repo", default=".")
    run_p.add_argument("--target", default=WORKTREE_TARGET, help="WORKTREE (default, includes uncommitted), HEAD, or a commit-ish")
    run_p.add_argument("--profile", default="standard")
    run_p.add_argument("--policy", help="override policy file (default: the policy inside the snapshot)")
    run_p.add_argument("--baseline", help="baseline receipt JSON for ratchet comparison")
    run_p.add_argument("--gate", choices=["strict", "ratchet"], default="strict")
    run_p.add_argument("--with-ci", action="store_true", help="corroborate with forge CI results for the same SHA")
    run_p.add_argument("--keep-worktree", action="store_true")
    run_p.add_argument("--json", action="store_true")
    sharding = run_p.add_argument_group("sharding and live progress (LC1.16)")
    sharding.add_argument("--shards", type=int, metavar="N",
                          help="run N shards concurrently in isolated worktrees and aggregate one receipt")
    sharding.add_argument("--shard", type=_parse_shard_arg, metavar="I/N",
                          help="run only shard I of N (worker mode: writes a payload, never a gated receipt)")
    sharding.add_argument("--population", help="test-id population file (set by the aggregator in worker mode)")
    sharding.add_argument("--result-out", help="where a worker writes its payload (default: a temp file)")
    sharding.add_argument("--run-id", help="run identifier used for live progress (default: generated)")
    sharding.add_argument("--objective", help="progress: what this run is for")
    sharding.add_argument("--work-unit", help="progress: work unit label")
    sharding.add_argument("--progress-stream", action="store_true",
                          help="worker mode: publish progress as COSMOS-PROGRESS lines on stdout instead of the file")
    sharding.add_argument("--no-progress", action="store_true", help="disable live progress publication")
    sharding.add_argument("--shard-grace", type=int, default=SHARD_OVERHEAD_SECONDS,
                          help=f"fixed per-shard setup slack in seconds (default {SHARD_OVERHEAD_SECONDS})")
    verify_p = sub.add_parser("verify", help="verify a receipt's integrity")
    verify_p.add_argument("receipt")
    show_p = sub.add_parser("show", help="print a receipt summary")
    show_p.add_argument("receipt")
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            baseline = _load_receipt(args.baseline) if args.baseline else None
            outcome = run_checks(
                args.repo, target=args.target, profile=args.profile,
                policy_path=Path(args.policy) if args.policy else None,
                baseline=baseline, gate=args.gate,
                adapter=GitHubCliAdapter() if args.with_ci else None,
                keep_worktree=args.keep_worktree,
                shards=args.shards, shard=args.shard,
                run_id=args.run_id, objective=args.objective, work_unit=args.work_unit,
                progress=not args.no_progress, progress_protocol=args.progress_stream,
                result_out=Path(args.result_out) if args.result_out else None,
                population_path=Path(args.population) if args.population else None,
                shard_grace_seconds=args.shard_grace,
            )
            if args.shard is not None:
                # Worker mode: a payload for the aggregator, never a gate.
                verdict = _payload_verdict(outcome)
                print(json.dumps(outcome, indent=2) if args.json else _payload_summary(outcome, verdict))
                return EXIT_CODES[verdict]
            receipt = outcome
            print(json.dumps(receipt, indent=2) if args.json else _summary(receipt))
            return EXIT_CODES[receipt["gate_verdict"]]
        receipt = _load_receipt(args.receipt)
        if args.command == "verify":
            ok, message = verify_receipt(receipt)
            print(message)
            return 0 if ok else 1
        print(_summary(receipt))
        return EXIT_CODES.get(receipt.get("gate_verdict", UNKNOWN), 2)
    except CheckRunnerConfigError as exc:
        print(f"cosmos-check-runner: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
