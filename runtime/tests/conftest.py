from __future__ import annotations

import os
from pathlib import Path
import pytest

from tools.reference_self_hosting_environment import (
    clean_worktree_environment,
    repository_root,
    tracked_worktree_changes,
)


@pytest.fixture(scope="session", autouse=True)
def auto_isolate_dirty_worktree_for_self_hosting():
    """AR-4 fixture: automatically decouples self-hosting tests from dirty host worktree."""
    root = repository_root()
    try:
        changed = tracked_worktree_changes(root)
    except Exception:
        changed = ()

    if not changed:
        yield root
        return

    with clean_worktree_environment(root) as worktree_path:
        old_val = os.environ.get("COSMOS_SELF_HOSTING_WORKTREE_ROOT")
        os.environ["COSMOS_SELF_HOSTING_WORKTREE_ROOT"] = str(worktree_path)
        try:
            yield worktree_path
        finally:
            if old_val is not None:
                os.environ["COSMOS_SELF_HOSTING_WORKTREE_ROOT"] = old_val
            else:
                os.environ.pop("COSMOS_SELF_HOSTING_WORKTREE_ROOT", None)


@pytest.fixture(scope="session", autouse=True)
def cosmos_repository_pollution_guard():
    """W1a.05: fail the pytest session if the repository's .cosmos/ changes.

    unittest runs are guarded by ``_pollution_guard.install()`` (see that
    module); pytest does not call ``TestResult.stopTestRun``, so it gets this
    session fixture built on the same fingerprinting.
    """
    from runtime.tests import _pollution_guard

    if not _pollution_guard.enabled():
        yield None
        return
    guard = _pollution_guard.PollutionGuard(_pollution_guard.REPO_ROOT)
    yield guard
    report = guard.report()
    if report is not None:
        pytest.fail(report, pytrace=False)
