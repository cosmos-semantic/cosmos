"""Run EVERY required check of the gate profile against HEAD, before a push (owner rule, 2026-10-11).

Not only the modules a change touched: the whole required list, in a detached worktree of HEAD, through the same runner
the gate uses (holdout, real projects and the repo-write guard included). It prints one table and exits 1 on any failure.
Nothing is pushed, merged or reported to a forge. The profile is the owner's (gate home), read but not changed.

Run: python -m tools.cosmos_gate_selfcheck [--budget-seconds N]
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

from tools import cosmos_gate as gate
from tools import cosmos_gate_fast as fast
from tools import cosmos_proc as subprocess  # every process start goes through the launcher


def failure_evidence(failed: list[dict]) -> str:
    """Each failing check's status and its last output (the gate's evidence shows the same). Empty when nothing failed."""
    blocks = []
    for result in failed:
        blocks.append(f"### {result['name']} ({result['status']})\n```\n{str(result.get('tail') or '(no output)')[-1200:]}\n```")
    return "\n".join(blocks)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.cosmos_gate_selfcheck")
    parser.add_argument("--budget-seconds", type=float, default=0)
    args = parser.parse_args(argv)
    repo = Path(__file__).resolve().parents[1]
    profile_path = gate.gate_home() / "profile.json"
    if not profile_path.is_file():
        print(f"no gate profile at {profile_path}: create it with cosmos setup first", file=sys.stderr)
        return 2
    profile = gate.load_profile(profile_path)
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    budget = args.budget_seconds or float(profile.get("budget_seconds", gate.DEFAULT_BUDGET_S))
    scratch = Path(tempfile.mkdtemp(prefix="cosmos-selfcheck-"))
    worktree = scratch / "wt"
    cache = gate.gate_home() / "cache" / "selfcheck.git"
    cache.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "--detach", str(worktree), head], check=True,
                   capture_output=True, text=True)
    steps = [dict(step, kind="required") for step in profile.get("required", [])]
    started = time.time()
    try:
        with fast.heavy_job("gate self-check", gate.gate_home()):  # X-012: one heavy job per machine
            results = gate.run_checks(profile, steps, worktree, time.time() + budget, cache)
    finally:
        subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(worktree)], capture_output=True, text=True)
        shutil.rmtree(scratch, ignore_errors=True)
    print(f"gate self-check of HEAD {head[:12]} against the owner's profile "
          f"(sha256 {gate.profile_hash(profile)[:12]}): every required check")
    print("")
    print("| check | class | status | seconds |")
    print("|---|---|---|---|")
    for result in results:
        print(f"| {result['name']} | {result.get('class') or '-'} | {result['status']} | {result['seconds']} |")
    failed = [r for r in results if r["status"] in ("fail", "timeout", "not-run")]
    passed = [r for r in results if r["status"] == "pass"]
    skipped = [r for r in results if r["status"] not in ("pass", "fail", "timeout", "not-run")]
    evidence = failure_evidence(failed)
    if evidence:
        print("")
        print(evidence)  # the failing check's own last output: a failure is shown, never only counted
    print("")
    print(f"SELFCHECK {len(passed)} passed, {len(failed)} failed, {len(skipped)} not applicable or skipped, "
          f"{round((time.time() - started) / 60, 2)} minutes")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
