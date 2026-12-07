#!/usr/bin/env python3
"""Cosmos enforcement dispatcher (spec R4) — ONE entry point, ZERO new verification.

This is deliberately NOT a check engine. It is a thin dispatcher that maps a git
trigger (commit / push / commit-msg) to the subset of the EXISTING engines
appropriate for it, runs them, aggregates pass/fail, and points at the receipts
those engines already produce. It owns no verification logic: plan-before-code
(LC0.4) is likewise a single rule in ``tools/cosmos_obligations.py`` (the
registry engine) dispatched from here — reimplementing any check would be the
RC-7 duplication failure the spec forbids.

Existing engines invoked (never reimplemented):
* ``tools/cosmos_hygiene.py``               — schema/ledger/staleness/fixtures (pre-commit).
* ``tools/cosmos_obligations.py``           — ledger-vs-sources drift (commit + push)
                                                and the one deterministic
                                                plan-before-code rule
                                                ``plan_binding_violation`` (LC0.4,
                                                commit-msg + push).
* ``tools/cosmos_check_runner.py``          — isolated-worktree required checks + receipts (push).
* ``tools/cosmos_security_qualification.py`` — hardcoded-secret pattern scan (push).

Trigger → checks:
* ``commit``      : obligation drift.  (Hygiene is invoked directly by the
                     pre-commit hook already; kept there to avoid double-run.)
* ``push``        : obligation drift + hygiene deep + hardcoded-secret pattern scan
                     + plan-before-code over the pushed commit range (LC0.4:
                     rejects a locally bypassed unplanned implementation commit;
                     CI ranges come from the GitHub event, local pushes from
                     commits not visible on any origin branch, and an
                     undeterminable range fails closed)
                     + the convergence scope freeze over the same range (LC0.5:
                     rejects a locally bypassed out-of-scope implementation
                     commit unless it links an attested operator change record
                     or a recognized repair exception; blocked attempts are
                     recorded durably)
                     + one-active-wave over the same range (LC0.6: rejects a
                     locally bypassed later-wave implementation commit while the
                     derived active wave's launch obligations remain unresolved).
                     (Corrected 2026-09-20: this previously claimed the secret scan
                     ran "via hygiene deep", but cosmos_hygiene.py never invoked it —
                     nothing scanned for secrets on push. Now a real, separate check.)
                     The heavier full-suite receipt is produced by CI (Layer D),
                     not re-run in the client push path by default.
* ``commit-msg``  : Work-Unit trailer presence (delegated to check_commit_message)
                      + plan-before-code binding for implementation changes (LC0.4,
                      delegated to check_plan_binding → cosmos_obligations.
                      plan_binding_violation; documentation-only changes keep the
                      pre-existing policy, merge commits follow the governed path)
                      + the convergence scope freeze (LC0.5, delegated to
                      check_scope_binding → cosmos_obligations.
                      scope_binding_violation; blocked attempts recorded durably)
                      + one-active-wave (LC0.6, delegated to check_one_active_wave
                      → cosmos_obligations.wave_binding_violation; rejects a
                      later-wave activation while the active wave is unresolved).

Every check reports (ok, name, detail); the dispatcher aggregates. Fail-closed:
a check that cannot run is treated as a failure, never a silent pass.

CLI (called by git hooks)::

    python tools/cosmos_enforce.py commit     --root <repo>
    python tools/cosmos_enforce.py push       --root <repo>
    python tools/cosmos_enforce.py commit-msg --root <repo> --message-file <path>

Exit codes: 0 all checks passed, 1 a check failed (block), 2 usage error.
"""
from __future__ import annotations

import json
import os
import re
from tools import cosmos_proc as subprocess
import sys
from pathlib import Path
from typing import Any, Callable

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# A Work-Unit trailer names the unit a commit advances (obligations parses the same).
WORK_UNIT_TRAILER = re.compile(r"^Work-Unit:\s*\S+", re.IGNORECASE | re.MULTILINE)


def _has_obligation_registry(root: Path) -> bool:
    return (root / "governance" / "obligations" / "sources.json").is_file()


def check_obligation_drift(root: Path) -> tuple[bool, str, str]:
    """Reuse cosmos_obligations drift detection (read-only). Fail-closed."""
    if not _has_obligation_registry(root):
        return True, "obligation-drift", "no obligation registry (skipped)"
    try:
        from tools import cosmos_obligations as obl
        pending, missing = obl.plan_sync(root)
        if pending:
            return False, "obligation-drift", f"ledger behind sources ({len(pending)} pending); run obligations sync"
        return True, "obligation-drift", "ledger in sync"
    except Exception as exc:
        return False, "obligation-drift", f"drift check could not run ({type(exc).__name__}: {exc}); fail-closed"


def check_hygiene(root: Path, deep: bool = False) -> tuple[bool, str, str]:
    """Reuse the existing hygiene runner. Fail-closed on any inability to run."""
    try:
        from tools import cosmos_hygiene
        argv = ["--root", str(root)] + (["--deep"] if deep else [])
        rc = cosmos_hygiene.run_hygiene_cli(argv)
        return (rc == 0, "hygiene", "passed" if rc == 0 else f"hygiene failed (rc={rc})")
    except SystemExit as exc:  # argparse/cli may raise SystemExit
        return (int(exc.code or 0) == 0, "hygiene", f"hygiene exited {exc.code}")
    except Exception as exc:
        return False, "hygiene", f"hygiene could not run ({type(exc).__name__}: {exc}); fail-closed"


def check_secret_scan(root: Path) -> tuple[bool, str, str]:
    """Reuse the existing hardcoded-secret pattern scan. Fail-closed."""
    try:
        from tools.cosmos_security_qualification import InternalSecurityQualifier
        result = InternalSecurityQualifier(repo_root=root).scan_for_secrets()
        if result["passed"]:
            return True, "secret-scan", "clean"
        locations = ", ".join(f"{f['file']}:{f['line']}" for f in result["findings"][:5])
        return False, "secret-scan", f"{result['secrets_found']} hardcoded secret pattern(s) found: {locations}"
    except Exception as exc:
        return False, "secret-scan", f"secret scan could not run ({type(exc).__name__}: {exc}); fail-closed"


def check_commit_message(message: str) -> tuple[bool, str, str]:
    """A commit must carry a Work-Unit trailer naming the unit it advances (R4.3)."""
    if WORK_UNIT_TRAILER.search(message or ""):
        return True, "work-unit-trailer", "present"
    return False, "work-unit-trailer", "missing 'Work-Unit: <id>' trailer (required to attribute the commit)"


def _git_lines(root: Path, *args: str) -> list[str] | None:
    """Run git quietly; None when git fails or the repository is unavailable."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return [line for line in proc.stdout.splitlines() if line.strip()]


def check_plan_binding(root: Path, message: str | None = None) -> tuple[bool, str, str]:
    """commit-msg gate (LC0.4): implementation changes must bind an active
    committed plan and an active work-unit.

    The rule itself lives in ``cosmos_obligations.plan_binding_violation``
    (one deterministic rule, dispatched here like every other check).
    Fail-closed: staged changes that cannot be determined block the commit.
    Merge commits follow the governed merge path here (their content against
    *all* parents is re-checked by the push gate via the combined diff).
    """
    msg = message or ""
    if _git_lines(root, "rev-parse", "-q", "--verify", "MERGE_HEAD") is not None:
        return True, "plan-binding", "merge commit (governed merge path; constituent commits are validated at push)"
    staged = _git_lines(root, "diff", "--cached", "--name-only")
    if staged is None:
        return False, "plan-binding", "cannot determine staged changes (not a git repository or git failed); fail-closed"
    try:
        from tools import cosmos_obligations as obl
        violation = obl.plan_binding_violation(root, message=msg, changed_paths=staged, commit=None)
    except Exception as exc:
        return False, "plan-binding", f"plan binding could not run ({type(exc).__name__}: {exc}); fail-closed"
    if violation:
        return False, "plan-binding", violation
    if any(obl.is_implementation_path(p) for p in staged):
        return True, "plan-binding", "implementation bound to active committed plan + work-unit"
    return True, "plan-binding", "non-implementation change (existing policy applies)"


def _resolve_push_range(root: Path) -> tuple[list[str] | None, str]:
    """Determine which commits the push gate must validate (LC0.4).

    Resolution order:
      1. GitHub ``pull_request`` event: ``origin/<base>..HEAD`` (the PR's commits).
      2. GitHub ``push`` event: ``<event before-sha>..HEAD`` (the pushed
         commits; an all-zero before-sha means a new branch, so
         ``origin/main..HEAD``).
      3. Local / manual: commits not visible on any origin branch
         (``HEAD --not --remotes=origin``).

    A ``push`` event whose before-sha cannot be derived (missing or
    malformed ``GITHUB_EVENT_PATH`` payload) fails closed and never falls
    through to the local-range algorithm.

    Returns ``(commits, note)``; ``commits`` is None (fail-closed) when the
    range cannot be determined.
    """
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    if event == "pull_request":
        base = os.environ.get("GITHUB_BASE_REF", "")
        for ref in ([f"origin/{base}", base] if base else []):
            commits = _git_lines(root, "rev-list", f"{ref}..HEAD")
            if commits is not None:
                return commits, f"pull-request range {ref}..HEAD"
        return None, "pull-request base ref could not be resolved"
    if event == "push":
        before = os.environ.get("GITHUB_EVENT_BEFORE", "")
        if not before:
            # GitHub push events provide the 'before' SHA in GITHUB_EVENT_PATH JSON
            # when GITHUB_EVENT_BEFORE environment variable is not set.
            event_path = os.environ.get("GITHUB_EVENT_PATH", "")
            if event_path:
                try:
                    event_data = json.loads(Path(event_path).read_text(encoding="utf-8"))
                    before = event_data.get("before", "")
                except Exception:
                    return None, "push event payload could not be read or parsed; fail-closed"
            # If still no before, the push range cannot be derived: fail
            # closed, never fall through to the local-range algorithm.
            if not before:
                return None, "push event before-sha could not be derived; fail-closed"
        if before and set(before) == {"0"}:
            commits = _git_lines(root, "rev-list", "origin/main..HEAD")
            if commits is not None:
                return commits, "new-branch push range origin/main..HEAD"
            return None, "new-branch push range could not resolve origin/main"
        if before:
            commits = _git_lines(root, "rev-list", f"{before}..HEAD")
            if commits is not None:
                return commits, f"push range {before[:12]}..HEAD"
            return None, f"push before-sha {before[:12]} could not be resolved"
    if _git_lines(root, "remote", "get-url", "origin") is None:
        return None, "no origin remote and no CI event context"
    commits = _git_lines(root, "rev-list", "HEAD", "--not", "--remotes=origin")
    if commits is None:
        return None, "local range HEAD --not --remotes=origin failed"
    return commits, "local range HEAD --not --remotes=origin"


def check_plan_binding_push(root: Path) -> tuple[bool, str, str]:
    """push gate (LC0.4): every commit being pushed that changes
    implementation must bind an active committed plan (validated against the
    commit's parent) and an active work-unit. This is the gate that rejects a
    locally bypassed (``--no-verify``) unplanned change: the local pre-push
    hook and the CI ``cosmos-enforce`` workflow both run this profile, and an
    undeterminable range fails closed.

    Merge commits are checked via the combined diff (content differing from
    *all* parents, i.e. conflict-resolution content); branch content is
    validated on its own commits, where its real trailers live.
    """
    commits, note = _resolve_push_range(root)
    if commits is None:
        return False, "plan-binding", f"push range undetermined ({note}); fail-closed"
    if not commits:
        return True, "plan-binding", f"{note}: no new commits to validate"
    try:
        from tools import cosmos_obligations as obl
    except Exception as exc:
        return False, "plan-binding", f"plan binding could not run ({type(exc).__name__}: {exc}); fail-closed"
    checked = merges = 0
    for sha in reversed(commits):  # oldest first
        parents = _git_lines(root, "rev-list", "--parents", "-n", "1", sha)
        if not parents:
            return False, "plan-binding", f"commit {sha[:12]} could not be read; fail-closed"
        is_merge = len(parents[0].split()) > 2
        args = ["diff-tree", "--no-commit-id", "--name-only", "-r", "--no-renames", "--root"]
        if is_merge:
            args.append("--cc")
        paths = _git_lines(root, *args, sha)
        if paths is None:
            return False, "plan-binding", f"commit {sha[:12]} changed paths could not be read; fail-closed"
        message_lines = _git_lines(root, "log", "-1", "--format=%B", sha)
        if message_lines is None:
            return False, "plan-binding", f"commit {sha[:12]} message could not be read; fail-closed"
        if is_merge:
            merges += 1
        violation = obl.plan_binding_violation(
            root, message="\n".join(message_lines), changed_paths=paths, commit=sha,
        )
        if violation:
            return False, "plan-binding", f"{note}: commit {sha[:12]}: {violation}"
        checked += 1
    detail = f"{note}: {checked} commit(s) validated"
    if merges:
        detail += f" ({merges} merge commit(s) checked via combined diff)"
    return True, "plan-binding", detail


def _commit_change_set(root: Path, sha: str) -> tuple[str, list[str], bool] | None:
    """``(message, changed paths, is_merge)`` for one commit, or None when any
    part cannot be read (fail-closed). Merge commits use the combined diff
    (content differing from *all* parents), exactly as the plan gate does.
    """
    parents = _git_lines(root, "rev-list", "--parents", "-n", "1", sha)
    if not parents:
        return None
    is_merge = len(parents[0].split()) > 2
    args = ["diff-tree", "--no-commit-id", "--name-only", "-r", "--no-renames", "--root"]
    if is_merge:
        args.append("--cc")
    paths = _git_lines(root, *args, sha)
    if paths is None:
        return None
    message_lines = _git_lines(root, "log", "-1", "--format=%B", sha)
    if message_lines is None:
        return None
    return "\n".join(message_lines), paths, is_merge


def check_scope_binding(root: Path, message: str | None = None) -> tuple[bool, str, str]:
    """commit-msg gate (LC0.5): the convergence scope freeze — an
    implementation change must be Launch-Convergence programme work or link
    an attested operator change record / recognized repair exception. The rule
    is ``cosmos_obligations.scope_binding_violation`` (dispatched here like
    every other check). Blocked attempts are recorded durably
    (``record_scope_denial``). Merge commits follow the governed merge path
    here (re-checked at push via the combined diff).
    """
    msg = message or ""
    if _git_lines(root, "rev-parse", "-q", "--verify", "MERGE_HEAD") is not None:
        return True, "scope-freeze", "merge commit (governed merge path; constituent commits are validated at push)"
    staged = _git_lines(root, "diff", "--cached", "--name-only")
    if staged is None:
        violation = "cannot determine staged changes (not a git repository or git failed); fail-closed"
        try:
            from tools import cosmos_obligations as obl
            obl.record_scope_denial(
                root, boundary="commit-msg", attempted={"changed_paths": []},
                declared=obl.scope_declared(msg), violation=violation,
            )
        except Exception:
            pass
        return False, "scope-freeze", violation
    try:
        from tools import cosmos_obligations as obl
        violation = obl.scope_binding_violation(root, message=msg, changed_paths=staged, commit=None)
    except Exception as exc:
        violation = f"scope freeze could not run ({type(exc).__name__}: {exc}); fail-closed"
    if violation:
        detail = violation
        try:
            recorded = obl.record_scope_denial(
                root, boundary="commit-msg", attempted={"changed_paths": staged},
                declared=obl.scope_declared(msg), violation=violation,
            )
            if not recorded:
                detail += " (denial record could not be written)"
        except Exception:
            detail += " (denial record could not be written)"
        return False, "scope-freeze", detail
    if any(obl.is_implementation_path(p) for p in staged):
        return True, "scope-freeze", "implementation change is in convergence scope (programme plan or recognized exemption)"
    return True, "scope-freeze", "non-implementation change (not feature implementation)"


def check_scope_binding_push(root: Path) -> tuple[bool, str, str]:
    """push gate (LC0.5): the convergence scope freeze over the pushed commit
    range — a locally bypassed (``--no-verify``) out-of-scope implementation
    commit is rejected at the remote boundary and recorded. Merge commits are
    checked via the combined diff; an undeterminable range fails closed.
    """
    commits, note = _resolve_push_range(root)
    if commits is None:
        violation = f"push range undetermined ({note}); fail-closed"
        try:
            from tools import cosmos_obligations as obl
            obl.record_scope_denial(
                root, boundary="push", attempted={"changed_paths": []},
                declared={}, violation=violation,
            )
        except Exception:
            pass
        return False, "scope-freeze", violation
    if not commits:
        return True, "scope-freeze", f"{note}: no new commits to validate"
    try:
        from tools import cosmos_obligations as obl
    except Exception as exc:
        return False, "scope-freeze", f"scope freeze could not run ({type(exc).__name__}: {exc}); fail-closed"
    checked = merges = 0
    for sha in reversed(commits):  # oldest first
        change_set = _commit_change_set(root, sha)
        if change_set is None:
            violation = f"commit {sha[:12]} could not be read (message/changed paths); fail-closed"
            obl.record_scope_denial(
                root, boundary="push", attempted={"changed_paths": []},
                declared={}, violation=violation, commit=sha,
            )
            return False, "scope-freeze", f"{note}: {violation}"
        message, paths, is_merge = change_set
        if is_merge:
            merges += 1
        violation = obl.scope_binding_violation(root, message=message, changed_paths=paths, commit=sha)
        if violation:
            obl.record_scope_denial(
                root, boundary="push", attempted={"changed_paths": paths},
                declared=obl.scope_declared(message), violation=violation, commit=sha,
            )
            return False, "scope-freeze", f"{note}: commit {sha[:12]}: {violation}"
        checked += 1
    detail = f"{note}: {checked} commit(s) in convergence scope"
    if merges:
        detail += f" ({merges} merge commit(s) checked via combined diff)"
    return True, "scope-freeze", detail


def check_one_active_wave(root: Path, message: str | None = None) -> tuple[bool, str, str]:
    """commit-msg gate (LC0.6): an implementation change may not activate a
    later wave while the derived active wave's launch obligations remain
    unresolved. The rule is ``cosmos_obligations.wave_binding_violation``
    (dispatched here like every other check). Merge commits follow the governed
    merge path here (re-checked at push via the combined diff).
    """
    msg = message or ""
    if _git_lines(root, "rev-parse", "-q", "--verify", "MERGE_HEAD") is not None:
        return True, "one-active-wave", "merge commit (governed merge path; constituent commits are validated at push)"
    staged = _git_lines(root, "diff", "--cached", "--name-only")
    if staged is None:
        return False, "one-active-wave", "cannot determine staged changes (not a git repository or git failed); fail-closed"
    try:
        from tools import cosmos_obligations as obl
        violation = obl.wave_binding_violation(root, message=msg, changed_paths=staged, commit=None)
    except Exception as exc:
        return False, "one-active-wave", f"active wave could not run ({type(exc).__name__}: {exc}); fail-closed"
    if violation:
        return False, "one-active-wave", violation
    return True, "one-active-wave", "work-unit binding is within the derived active wave"


def check_one_active_wave_push(root: Path) -> tuple[bool, str, str]:
    """push gate (LC0.6): the one-active-wave rule over the pushed commit range
    — a locally bypassed later-wave implementation commit is rejected at the
    remote boundary. Merge commits are checked via the combined diff; an
    undeterminable range fails closed.
    """
    commits, note = _resolve_push_range(root)
    if commits is None:
        return False, "one-active-wave", f"push range undetermined ({note}); fail-closed"
    if not commits:
        return True, "one-active-wave", f"{note}: no new commits to validate"
    try:
        from tools import cosmos_obligations as obl
    except Exception as exc:
        return False, "one-active-wave", f"active wave could not run ({type(exc).__name__}: {exc}); fail-closed"
    checked = merges = 0
    for sha in reversed(commits):  # oldest first
        change_set = _commit_change_set(root, sha)
        if change_set is None:
            return False, "one-active-wave", f"commit {sha[:12]} could not be read (message/changed paths); fail-closed"
        message, paths, is_merge = change_set
        if is_merge:
            merges += 1
        violation = obl.wave_binding_violation(root, message=message, changed_paths=paths, commit=sha)
        if violation:
            return False, "one-active-wave", f"{note}: commit {sha[:12]}: {violation}"
        checked += 1
    detail = f"{note}: {checked} commit(s) within the active wave"
    if merges:
        detail += f" ({merges} merge commit(s) checked via combined diff)"
    return True, "one-active-wave", detail


TRIGGERS: dict[str, Callable[[Path], list[tuple[bool, str, str]]]] = {
    "commit": lambda root: [check_obligation_drift(root)],
    "push": lambda root: [
        check_obligation_drift(root),
        check_hygiene(root, deep=True),
        check_secret_scan(root),
        check_plan_binding_push(root),
        check_scope_binding_push(root),
        check_one_active_wave_push(root),
    ],
}


def dispatch(trigger: str, root: Path, *, message: str | None = None) -> dict[str, Any]:
    """Run the checks for a trigger and aggregate. No verification logic here."""
    if trigger == "commit-msg":
        results = [
            check_commit_message(message or ""),
            check_plan_binding(root, message),
            check_scope_binding(root, message),
            check_one_active_wave(root, message),
        ]
    elif trigger in TRIGGERS:
        results = TRIGGERS[trigger](root)
    else:
        return {"trigger": trigger, "ok": False, "checks": [], "error": f"unknown trigger {trigger!r}"}
    ok = all(r[0] for r in results)
    return {"trigger": trigger, "ok": ok,
            "checks": [{"ok": r[0], "name": r[1], "detail": r[2]} for r in results]}


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print(__doc__)
        return 2
    trigger = args[0]

    def option(name: str, default: str = "") -> str:
        return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default

    root = Path(option("--root", ".")).resolve()
    message = None
    if trigger == "commit-msg":
        mf = option("--message-file")
        if not mf:
            print("cosmos-enforce: commit-msg requires --message-file", file=sys.stderr)
            return 2
        try:
            message = Path(mf).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            print(f"cosmos-enforce: cannot read message file ({exc}); fail-closed", file=sys.stderr)
            return 1

    report = dispatch(trigger, root, message=message)
    for check in report.get("checks", []):
        mark = "ok " if check["ok"] else "FAIL"
        stream = sys.stdout if check["ok"] else sys.stderr
        print(f"[cosmos-enforce:{report['trigger']}] {mark} {check['name']}: {check['detail']}", file=stream)
    if report.get("error"):
        print(f"[cosmos-enforce] {report['error']}", file=sys.stderr)
        return 2
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
