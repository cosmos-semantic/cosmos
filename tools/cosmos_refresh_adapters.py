#!/usr/bin/env python3
"""Cosmos daily adapter refresh script.

Run daily (via Windows Scheduled Task or CI) to:
1. Refresh all 57 doorway files with current world state (attach_all)
2. Run the adapter health check to detect stale paths
3. Surface any issues in .cosmos/adapter-health.json

Usage:
    python tools/cosmos_refresh_adapters.py [--root PATH] [--health-only] [--attach-only]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools import cosmos_background as bg  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    # W3.04: R3a runs this from a scheduled task; contain its whole subtree.
    # Health-only semantics are unchanged.
    bg.enforce_containment()
    parser = argparse.ArgumentParser(
        prog="cosmos-refresh-adapters",
        description="Daily adapter refresh: rewrite doorways + run health check.",
    )
    parser.add_argument("--root", type=Path, default=Path("."),
                        help="Project root (default: current directory)")
    parser.add_argument("--health-only", action="store_true",
                        help="Only run health check, skip attach_all")
    parser.add_argument("--attach-only", action="store_true",
                        help="Only run attach_all, skip health check")
    parser.add_argument("--force-health", action="store_true",
                        help="Force health check even if recently run")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    exit_code = 0

    # ── Step 1: attach_all (rewrite all 57 doorway files)
    if not args.health_only:
        print("\n[cosmos-refresh] Step 1: Refreshing all adapter doorway files...")
        try:
            from tools.cosmos_project_adapters import attach_all
            results = attach_all(root)
            ok = sum(1 for r in results if r["connected"])
            no_brief = sum(1 for r in results if not r["memory_includes_brief"])
            failed = [r["adapter"] for r in results if not r["connected"]]
            print(f"[cosmos-refresh] attach_all: {ok}/{len(results)} connected"
                  + (f", {no_brief} without brief" if no_brief else "")
                  + (f", FAILED: {failed}" if failed else ""))
            if failed:
                exit_code = 1
        except Exception as e:
            print(f"[cosmos-refresh] attach_all ERROR: {e}", file=sys.stderr)
            exit_code = 1

    # ── Step 2: adapter health check
    if not args.attach_only:
        print("\n[cosmos-refresh] Step 2: Running adapter health check...")
        try:
            from tools.cosmos_adapter_health import run_health_check
            report = run_health_check(root, force=args.force_health)
            if report.get("review_needed", 0) > 0:
                exit_code = max(exit_code, 1)
        except Exception as e:
            print(f"[cosmos-refresh] health check ERROR: {e}", file=sys.stderr)

    print(f"\n[cosmos-refresh] Done. Exit code: {exit_code}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
