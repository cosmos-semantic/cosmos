#!/usr/bin/env python3
"""Cosmos adapter health checker (Layer 3 of the adapter maintenance system).

Periodically verifies that each adapter in catalogs/adapters.json is still
using the correct auto-load target path, checks for deprecation signals on
each tool's docs page, and writes a health report to .cosmos/adapter-health.json.

If stale or deprecated adapters are found, creates a governance obligation so
the issue surfaces in every agent's SessionStart binding.

Usage:
    python tools/cosmos_adapter_health.py [--root PATH] [--force] [--report-only]

    --root        Project root (default: auto-detected from CWD)
    --force       Run even if last check was recent
    --report-only Print report without writing files or creating obligations

Schedule:
    Run daily via Windows Scheduled Task or post-merge git hook.
    The script respects health_check_interval_days from the catalog and
    skips if the last check is within that window (unless --force).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

CATALOG_PATH = "catalogs/adapters.json"
HEALTH_REPORT_PATH = ".cosmos/adapter-health.json"
OBLIGATIONS_DIR = "governance/obligations"
CHECK_TIMEOUT_SECONDS = 10

# Deprecation signals: if any of these strings appear in a docs page near
# a known target path, flag the adapter for review.
DEPRECATION_SIGNALS = [
    "deprecated",
    "legacy",
    "no longer supported",
    "use instead",
    "replaced by",
    "has been removed",
    "will be removed",
]

# New tool signals: if a docs page mentions these alongside a file path pattern,
# flag as a potential new adapter target.
NEW_TOOL_SIGNALS = [
    "project rules",
    "custom instructions",
    "workspace instructions",
    "system prompt",
    "auto-loaded",
    "automatically loaded",
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_catalog(root: Path) -> dict[str, Any]:
    catalog_path = root / CATALOG_PATH
    if not catalog_path.is_file():
        raise FileNotFoundError(f"Adapter catalog not found: {catalog_path}")
    return json.loads(catalog_path.read_text(encoding="utf-8"))


def _load_health_report(root: Path) -> dict[str, Any]:
    report_path = root / HEALTH_REPORT_PATH
    if report_path.is_file():
        try:
            return json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    return {}


def _should_skip(catalog: dict[str, Any], health: dict[str, Any], force: bool) -> bool:
    """Return True if the last check was recent enough to skip."""
    if force:
        return False
    interval_days = catalog.get("health_check_interval_days", 30)
    last_checked = health.get("checked_at")
    if not last_checked:
        return False
    try:
        last_dt = datetime.fromisoformat(last_checked.replace("Z", "+00:00"))
        age_days = (datetime.now(timezone.utc) - last_dt).days
        return age_days < interval_days
    except (ValueError, TypeError):
        return False


def _fetch_page(url: str, timeout: int = CHECK_TIMEOUT_SECONDS) -> tuple[str, str | None]:
    """Fetch a URL, return (content_lower, error_message)."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "cosmos-adapter-health/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(65536)  # Read first 64KB only
            try:
                content = raw.decode("utf-8", errors="replace")
            except Exception:
                content = ""
            return content.lower(), None
    except urllib.error.HTTPError as e:
        return "", f"HTTP {e.code}"
    except urllib.error.URLError as e:
        return "", f"URLError: {e.reason}"
    except Exception as e:
        return "", f"{type(e).__name__}: {e}"


def check_adapter(name: str, entry: dict[str, Any]) -> dict[str, Any]:
    """Check one adapter. Returns a result dict with status, signals, and notes."""
    result: dict[str, Any] = {
        "name": name,
        "label": entry.get("label", name),
        "target": entry.get("target"),
        "docs_url": entry.get("docs_url"),
        "checked_at": _utc_now(),
        "status": "ok",
        "deprecated_in_catalog": entry.get("deprecated", False),
        "signals": [],
        "fetch_error": None,
        "notes": entry.get("notes"),
    }

    docs_url = entry.get("docs_url")
    if not docs_url:
        result["status"] = "no_docs_url"
        return result

    target = entry.get("target", "")
    content, error = _fetch_page(docs_url)

    if error:
        result["fetch_error"] = error
        result["status"] = "fetch_error"
        return result

    # Check for deprecation signals near the target filename
    target_basename = Path(target).name if target else ""
    target_parent = Path(target).parent.name if target else ""

    signals_found = []
    if target_basename:
        target_bn_lower = target_basename.lower()
        for signal in DEPRECATION_SIGNALS:
            if signal in content:
                # Require the signal to appear within 150 chars of the exact target filename.
                # This prevents GitHub README changelogs from triggering false positives.
                idx = content.find(signal)
                while idx != -1:
                    context = content[max(0, idx - 150):idx + 150]
                    if target_bn_lower in context:
                        signals_found.append(
                            f"deprecation signal '{signal}' found within 150 chars of '{target_basename}'"
                        )
                        break
                    idx = content.find(signal, idx + 1)

    if signals_found:
        result["signals"] = signals_found
        result["status"] = "review_needed"

    return result


def run_health_check(root: Path, force: bool = False, report_only: bool = False) -> dict[str, Any]:
    """Run the full health check. Returns the report dict."""
    catalog = _load_catalog(root)
    health = _load_health_report(root)

    if _should_skip(catalog, health, force):
        interval = catalog.get("health_check_interval_days", 30)
        print(f"[cosmos-adapter-health] Last check was recent (interval: {interval}d). Use --force to override.")
        return health

    adapters = catalog.get("adapters", {})
    print(f"[cosmos-adapter-health] Checking {len(adapters)} adapters...")

    results = []
    ok_count = 0
    review_count = 0
    error_count = 0
    deprecated_count = 0

    for name, entry in adapters.items():
        result = check_adapter(name, entry)
        results.append(result)

        status = result["status"]
        label = result["label"]

        if result["deprecated_in_catalog"]:
            deprecated_count += 1
            print(f"  [DEPRECATED] {name:30s} {label} -> {result['target']}")
        elif status == "ok":
            ok_count += 1
            print(f"  [OK       ] {name:30s} {label}")
        elif status == "review_needed":
            review_count += 1
            print(f"  [REVIEW   ] {name:30s} {label}: {'; '.join(result['signals'])}")
        elif status == "fetch_error":
            error_count += 1
            print(f"  [FETCH ERR] {name:30s} {label}: {result['fetch_error']}")
        else:
            print(f"  [{status.upper():9s}] {name:30s} {label}")

    report: dict[str, Any] = {
        "__schema": "cosmos.adapter-health-report/1",
        "checked_at": _utc_now(),
        "catalog_version": catalog.get("version"),
        "total": len(results),
        "ok": ok_count,
        "review_needed": review_count,
        "fetch_errors": error_count,
        "deprecated_in_catalog": deprecated_count,
        "results": results,
    }

    if not report_only:
        report_path = root / HEALTH_REPORT_PATH
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\n[cosmos-adapter-health] Report written: {report_path}")

        # Create a governance obligation if any adapters need review
        if review_count > 0:
            _maybe_create_obligation(root, report, review_count)

    print(f"\n[cosmos-adapter-health] Summary: {ok_count} OK | {review_count} needs review | "
          f"{error_count} fetch errors | {deprecated_count} deprecated in catalog")

    if review_count > 0:
        print(f"\n[cosmos-adapter-health] ACTION REQUIRED: {review_count} adapter(s) may have stale target paths.")
        print("  Run: python tools/cosmos_adapter_health.py --report-only  to see details")
        print("  Then update catalogs/adapters.json and tools/cosmos_project_adapters.py")
        print("  Then re-run: python tools/cosmos_project_adapters.py . --all")

    return report


def _maybe_create_obligation(root: Path, report: dict[str, Any], review_count: int) -> None:
    """Create or update a governance obligation for adapter review."""
    obligations_dir = root / OBLIGATIONS_DIR
    if not obligations_dir.is_file():
        # Try sources.json
        sources = obligations_dir / "sources.json"
        if not sources.is_file():
            return  # No obligation registry in this project
    try:
        from tools import cosmos_obligations as obl
        statement = (
            f"Adapter health check: {review_count} adapter(s) flagged for review "
            f"(possible path changes or deprecations detected). "
            f"Run 'python tools/cosmos_adapter_health.py' and update the registry. "
            f"Last checked: {report['checked_at']}"
        )
        # Only create if no existing open obligation for adapter health
        registry = obl.load_registry(root)
        for ob in registry.values():
            ob_stmt = getattr(ob, "statement", getattr(ob, "body", str(ob)))
            if "adapter health" in ob_stmt.lower() and ob.state in (obl.OPEN, obl.IN_PROGRESS):
                return  # Already tracked
        obl.create_obligation(
            root=root,
            statement=statement,
            source_path="catalogs/adapters.json",
            obligation_id=f"OBL-ADAPTER-HEALTH-{report['checked_at'][:10].replace('-', '')}",
        )
        print("[cosmos-adapter-health] Governance obligation created for adapter review.")
    except Exception as e:
        print(f"[cosmos-adapter-health] Note: could not create obligation: {e}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cosmos-adapter-health",
        description="Check all Cosmos adapter target paths for deprecation and staleness.",
    )
    parser.add_argument("--root", type=Path, default=Path("."),
                        help="Project root (default: current directory)")
    parser.add_argument("--force", action="store_true",
                        help="Run even if last check was within the interval window")
    parser.add_argument("--report-only", action="store_true",
                        help="Print report without writing files or creating obligations")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    try:
        report = run_health_check(root, force=args.force, report_only=args.report_only)
        return 1 if report.get("review_needed", 0) > 0 else 0
    except FileNotFoundError as e:
        print(f"[cosmos-adapter-health] ERROR: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
