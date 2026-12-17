"""Test-run pollution guard for the repository's real ``.cosmos/`` World (W1a.05).

Tests must never write context leases, evidence, override records, effect
logs, or any other state into ``<repo>/.cosmos``: on an operator's machine
that directory *is* the durable project World.

Design
------
* ``PollutionGuard(repo_root)`` fingerprints ``<repo_root>/.cosmos`` (every
  path with its kind, size, and ``st_mtime_ns``) and can diff a later
  fingerprint against that baseline.
* ``install()`` takes the baseline for the real repository once per process
  and wraps ``unittest.TestResult.stopTestRun``. ``TextTestRunner.run`` calls
  ``stopTestRun`` exactly once, *before* it prints errors and before
  ``unittest.main`` derives the exit status from ``wasSuccessful()``. The
  wrapper appends a synthetic error describing every added/changed/removed
  path, so a polluting run prints the diff and exits non-zero.
* Installation is idempotent (a marker attribute on ``unittest.TestResult``)
  because the module may be imported twice under different names
  (``_pollution_guard`` under ``discover -s runtime/tests`` and
  ``runtime.tests._pollution_guard`` under dotted/pytest imports).

Where it is installed
---------------------
* ``python -m unittest discover -s runtime/tests`` does NOT import
  ``runtime/tests/__init__.py`` (the start dir is the top-level dir), so the
  guard is installed by ``test_aaa_pollution_guard.py``, which sorts first
  and is imported during discovery, i.e. before any test executes.
* Dotted runs (``python -m unittest runtime.tests.test_x``) import the
  package ``__init__``, which installs the guard.
* pytest: ``runtime/tests/conftest.py`` has a session fixture using the same
  ``PollutionGuard``.

Limitation: a ``discover`` run with a ``-p`` pattern that excludes
``test_aaa_pollution_guard.py`` is not guarded; every CI workflow also runs
the unfiltered ``discover -s runtime/tests``.

Environment leak guard (R-0 follow-up, 2026-09-17)
--------------------------------------------------
Tests that set ``COSMOS_*`` environment variables or change the working
directory without restoring them silently redirect later tests (a leaked
``COSMOS_STUDIO_EFFECT_LOG`` made ``test_cosmos_delta_cli`` read a deleted
log whenever it ran after ``test_cosmos_control_center``). ``install()``
also wraps ``TestResult.startTest``/``stopTest``: each test's ``COSMOS_*``
environment and cwd are snapshotted; a leak is reported as an error on the
leaking test itself, and the snapshot is restored so the leak cannot
cascade. Set ``COSMOS_TEST_ENV_GUARD=off`` to disable.

Set ``COSMOS_TEST_POLLUTION_GUARD=off`` to disable (for example when an
operator's live Claude Code hooks legitimately write ``.cosmos`` while the
suite is running in the same checkout).
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from typing import Dict, Tuple

REPO_ROOT = Path(__file__).resolve().parents[2]
_MARKER = "_cosmos_pollution_guard_installed"
_ENV_MARKER = "_cosmos_env_leak_guard_installed"
ENV_PREFIX = "COSMOS_"

Fingerprint = Dict[str, Tuple[str, int, int]]

# Live-session-owned paths: written by design from OUTSIDE the suite — the
# per-turn continuity hook, the OpenCode binding plugin, and git hooks
# recording real outcomes on the primary checkout. Mirrors the check-runner
# state_guard's receipts exclusion and the tracker obligation "state guard
# cannot distinguish live-session hook writes from test pollution": a path
# scoped to live writers is excluded rather than disabling the guard.
# Legitimate TEST writes must still use temp roots; a test writing THESE
# paths inside the watched repo would be masked (accepted: they are
# hook-owned by contract).
# `adapter-health.json` added 2026-09-28 citing receipt chk-96de3cdd0431ab5ad041:
# the operator's live/foreign adapter-health refresh wrote primary
# .cosmos/adapter-health.json during a check run; not reachable from the suite.
LIVE_OWNED_PATHS = frozenset({
    "sessions/continuity-last.json",
    "sessions/opencode-binding-plugin.log",
    "hook-status.json",
    "adapter-health.json",
    "runtime.sqlite3",
})
# Prefix-scoped live-owned state: the per-turn trigger records written by the
# real hooks themselves (LP3 wired record_trigger into the commissioned hook
# chain — primary-checkout .cosmos/triggers/*.jsonl appends on every turn
# boundary by design; gitignored live evidence, fixture tests write their own
# temp roots), plus the capability-health refresh artifacts (a `--no-write`
# register run still appends .cosmos/health/refresh-log.jsonl, and the
# SessionStart/post-commit background refresh writes .cosmos/health/*.out|*.json
# — live-writer state, LP10's concurrent-run triage). Same doctrine as the
# exact-path set above.
# LC1.16 LP13 (receipt chk-bc6b67899d7fa4574483, new id
# "cosmos pollution guard.repository .cosmos unchanged"): fingerprint keys are
# directory-relative paths WITHOUT a trailing slash, so the prefix DIRECTORY
# key itself ("triggers", "health") never matched `startswith("triggers/")`.
# In the receipt's FRESH shard worktrees (.cosmos absent → empty baseline) the
# first live-owned append CREATES that directory, which reported
# `added: ['triggers']` and failed the run — a false positive against the very
# subtree this list documents as live-owned. Proven by LP13's fresh-worktree
# batch-4 trace: {'added': ['triggers']} first fired on
# test_cosmos_studio.TestCosmosStudio.test_api_chat_dispatch_* (the commissioned
# dispatch path writing its firing record), and no such diff exists in any
# checkout where .cosmos/triggers already existed. The match now covers the
# whole documented scope — the prefix directory AND its contents — and NOTHING
# ELSE: a test-created .cosmos/evidence/…, .cosmos/certifications/…,
# .cosmos/receipts/…, .cosmos/graph.json or any other non-live path still fires
# exactly as before (proof: test_detects_creation_of_missing_dot_cosmos,
# test_detects_deliberate_lease_write, test_detects_modified_and_removed_files).
LIVE_OWNED_PREFIXES = ("triggers/", "health/")
_LIVE_OWNED_PREFIX_DIRS = frozenset(prefix.rstrip("/") for prefix in LIVE_OWNED_PREFIXES)


def fingerprint(cosmos_dir: Path) -> Fingerprint:
    """Return {relative_path: (kind, size, mtime_ns)} for a ``.cosmos`` tree.

    A missing directory has the empty fingerprint, so creating ``.cosmos``
    during a run is detected as pollution too.
    """
    result: Fingerprint = {}
    if not cosmos_dir.exists():
        return result
    for dirpath, dirnames, filenames in os.walk(cosmos_dir):
        base = Path(dirpath)
        for name in dirnames:
            rel = (base / name).relative_to(cosmos_dir).as_posix()
            result[rel] = ("dir", 0, 0)
        for name in filenames:
            path = base / name
            try:
                st = path.stat()
            except OSError:
                continue
            rel = path.relative_to(cosmos_dir).as_posix()
            result[rel] = ("file", st.st_size, st.st_mtime_ns)
    return result


class PollutionGuard:
    def __init__(self, repo_root: Path | str) -> None:
        self.repo_root = Path(repo_root)
        self.cosmos_dir = self.repo_root / ".cosmos"
        self.baseline = fingerprint(self.cosmos_dir)

    def diff(self) -> dict[str, list[str]]:
        current = fingerprint(self.cosmos_dir)
        before = self.baseline

        def _is_live_owned(key: str) -> bool:
            return (
                key in LIVE_OWNED_PATHS
                or key.rsplit("/", 1)[-1] in LIVE_OWNED_PATHS
                or key.startswith(LIVE_OWNED_PREFIXES)
                # the prefix directory entry itself (fingerprint keys carry no
                # trailing slash — LC1.16 LP13; see the doctrine note above)
                or key in _LIVE_OWNED_PREFIX_DIRS
            )

        return {
            "added": sorted(k for k in set(current) - set(before) if not _is_live_owned(k)),
            "removed": sorted(k for k in set(before) - set(current) if not _is_live_owned(k)),
            "changed": sorted(
                k for k in current
                if k in before and current[k] != before[k] and current[k][0] == "file"
                and not _is_live_owned(k)
            ),
        }

    def report(self) -> str | None:
        """Human-readable pollution report, or None when the tree is unchanged."""
        d = self.diff()
        if not any(d.values()):
            return None
        lines = [
            f"TEST POLLUTION: {self.cosmos_dir} was modified during the test run.",
            "Tests must use a temporary root (pass root=... or patch the module root).",
        ]
        for kind in ("added", "changed", "removed"):
            items = d[kind]
            if items:
                shown = ", ".join(items[:25])
                more = f" (+{len(items) - 25} more)" if len(items) > 25 else ""
                lines.append(f"  {kind} ({len(items)}): {shown}{more}")
        return "\n".join(lines)

    def check_result(self, result: unittest.TestResult) -> bool:
        """Record pollution as an error on ``result``. Returns True if polluted."""
        message = self.report()
        if message is None:
            return False
        result.errors.append((_PollutionMarker(), message))
        return True


class _PollutionMarker(unittest.TestCase):
    """Placeholder test so the runner can describe the synthetic error."""

    def runTest(self) -> None:  # pragma: no cover - never executed
        pass

    def id(self) -> str:
        return "cosmos.pollution_guard.repository_dot_cosmos_unchanged"

    def __str__(self) -> str:
        return "repository .cosmos unchanged (cosmos pollution guard)"

    def shortDescription(self) -> str | None:
        return None


def enabled() -> bool:
    return os.environ.get("COSMOS_TEST_POLLUTION_GUARD", "").strip().lower() not in {
        "0", "off", "false", "no",
    }


class EnvironmentLeakError(AssertionError):
    """A test left COSMOS_* environment variables or the working directory changed."""


def environment_snapshot() -> tuple[dict[str, str], str]:
    return ({k: v for k, v in os.environ.items() if k.startswith(ENV_PREFIX)}, os.getcwd())


def environment_leaks(before: tuple[dict[str, str], str], after: tuple[dict[str, str], str]) -> list[str]:
    env_before, cwd_before = before
    env_after, cwd_after = after
    leaks = []
    for key in sorted(set(env_before) | set(env_after)):
        if env_before.get(key) != env_after.get(key):
            if key not in env_before:
                leaks.append(f"{key} was set and not removed")
            elif key not in env_after:
                leaks.append(f"{key} was removed and not restored")
            else:
                leaks.append(f"{key} was changed and not restored")
    if cwd_before != cwd_after:
        leaks.append(f"working directory changed to {cwd_after} and not restored")
    return leaks


def restore_environment(snapshot: tuple[dict[str, str], str]) -> None:
    env_before, cwd_before = snapshot
    for key in [k for k in os.environ if k.startswith(ENV_PREFIX) and k not in env_before]:
        del os.environ[key]
    os.environ.update(env_before)
    try:
        os.chdir(cwd_before)
    except OSError:
        pass


def env_guard_enabled() -> bool:
    return os.environ.get("COSMOS_TEST_ENV_GUARD", "").strip().lower() not in {"0", "off", "false", "no"}


def install_env_guard() -> bool:
    """Wrap startTest/stopTest once per process so environment leaks fail the leaking test."""
    if getattr(unittest.TestResult, _ENV_MARKER, False):
        return True
    if not env_guard_enabled():
        return False
    original_start = unittest.TestResult.startTest
    original_stop = unittest.TestResult.stopTest

    def startTest(self: unittest.TestResult, test: unittest.TestCase) -> None:
        snapshots = self.__dict__.setdefault("_cosmos_env_snapshots", {})
        snapshots[id(test)] = environment_snapshot()
        original_start(self, test)

    def stopTest(self: unittest.TestResult, test: unittest.TestCase) -> None:
        before = self.__dict__.get("_cosmos_env_snapshots", {}).pop(id(test), None)
        if before is not None:
            leaks = environment_leaks(before, environment_snapshot())
            if leaks:
                restore_environment(before)
                try:
                    raise EnvironmentLeakError(
                        "TEST ENVIRONMENT LEAK (restored by the cosmos env guard): " + "; ".join(leaks)
                        + ". Restore it in the test (mock.patch.dict, addCleanup, or finally).")
                except EnvironmentLeakError:
                    self.addError(test, sys.exc_info())
        original_stop(self, test)

    unittest.TestResult.startTest = startTest  # type: ignore[method-assign]
    unittest.TestResult.stopTest = stopTest  # type: ignore[method-assign]
    setattr(unittest.TestResult, _ENV_MARKER, True)
    return True


def install(repo_root: Path | str = REPO_ROOT) -> PollutionGuard | None:
    """Install the guards on unittest.TestResult once per process."""
    install_env_guard()
    existing = getattr(unittest.TestResult, _MARKER, None)
    if existing is not None:
        return existing
    if not enabled():
        return None
    guard = PollutionGuard(repo_root)
    original = unittest.TestResult.stopTestRun

    def stopTestRun(self: unittest.TestResult) -> None:
        original(self)
        guard.check_result(self)

    unittest.TestResult.stopTestRun = stopTestRun  # type: ignore[method-assign]
    setattr(unittest.TestResult, _MARKER, guard)
    return guard
