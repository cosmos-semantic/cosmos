"""Branch protection as a gate check (F-008 item 4, owner directive 2026-10-12).

``SPEC`` is what the owner applied to main: enforce_admins true, strict false, cosmos/gate required, no force pushes, no
deletions. ``cosmos gate protect`` sends exactly ``body_for(SPEC)``, and the required check ``gate:protection`` reads main's
protection on every run and fails if any setting differs from SPEC (a weaker setting is a looser main; a stricter one is
still reported, because the owner set the values, not the gate).

Pure functions over the GitHub protection JSON; the forge supplies the JSON (tools/cosmos_gate.py).
"""
from __future__ import annotations

from typing import Any, Optional

SPEC: dict[str, Any] = {
    "enforce_admins": True,
    "strict": False,
    "contexts": ["cosmos/gate"],
    "allow_force_pushes": False,
    "allow_deletions": False,
}


def body_for(spec: dict[str, Any] = SPEC) -> dict[str, Any]:
    """The request body that applies the spec (GitHub's branch protection API)."""
    return {"required_status_checks": {"strict": spec["strict"], "contexts": list(spec["contexts"])},
            "enforce_admins": spec["enforce_admins"], "required_pull_request_reviews": None, "restrictions": None,
            "allow_force_pushes": spec["allow_force_pushes"], "allow_deletions": spec["allow_deletions"]}


def _flag(value: Any) -> Optional[bool]:
    """GitHub reports these as {"enabled": bool}; a bare bool is accepted too. Anything else is unknown (None)."""
    if isinstance(value, dict) and isinstance(value.get("enabled"), bool):
        return value["enabled"]
    if isinstance(value, bool):
        return value
    return None


def current_summary(raw: dict[str, Any]) -> dict[str, Any]:
    """The settings this check compares, read from GitHub's protection JSON."""
    checks = raw.get("required_status_checks") or {}
    contexts = list(checks.get("contexts") or []) + [str(c.get("context", "")) for c in checks.get("checks", [])
                                                     if isinstance(c, dict)]
    return {"enforce_admins": _flag(raw.get("enforce_admins")),
            "strict": checks.get("strict") if isinstance(checks.get("strict"), bool) else None,
            "contexts": sorted(set(contexts)),
            "allow_force_pushes": _flag(raw.get("allow_force_pushes")),
            "allow_deletions": _flag(raw.get("allow_deletions"))}


def differences(current: dict[str, Any], spec: dict[str, Any] = SPEC) -> list[str]:
    """Every setting that is not what the owner applied, each named with the direction it moved."""
    problems: list[str] = []
    if current["enforce_admins"] is not spec["enforce_admins"]:
        problems.append("enforce_admins is not on: admins could merge past the gate (looser than applied)"
                        if current["enforce_admins"] is not True else "enforce_admins differs from applied")
    if current["strict"] is not spec["strict"]:
        problems.append(f"strict is {current['strict']}, the owner applied {spec['strict']}")
    missing = [c for c in spec["contexts"] if c not in current["contexts"]]
    if missing:
        problems.append(f"{', '.join(missing)} is not a required check (looser than applied)")
    if current["allow_force_pushes"] is not spec["allow_force_pushes"]:
        problems.append("force pushes are allowed or unknown (looser than applied)")
    if current["allow_deletions"] is not spec["allow_deletions"]:
        problems.append("deletions are allowed or unknown (looser than applied)")
    return problems


def protection_result(raw: Optional[dict[str, Any]], error: Optional[str] = None,
                      spec: dict[str, Any] = SPEC) -> dict[str, Any]:
    """The gate:protection required check. ``raw`` is main's protection JSON; ``error`` says why it could not be read."""
    if raw is None:
        problem = error or "main has no branch protection"
        return {"name": "gate:protection", "kind": "required", "class": "governance", "status": "fail", "seconds": 0.0,
                "tail": f"could not read main's protection: {problem}"}
    problems = differences(current_summary(raw), spec)
    return {"name": "gate:protection", "kind": "required", "class": "governance",
            "status": "fail" if problems else "pass", "seconds": 0.0,
            "tail": "; ".join(problems) if problems else "main's protection is exactly what the owner applied"}
