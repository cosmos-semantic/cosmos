#!/usr/bin/env python3
"""Cosmos forge-protection observer (observe-and-alarm default).

Reads whether the forge's branch protection matches governance policy and
classifies the state. It is deliberately OBSERVE-ONLY: there is no code path in
this module that applies, removes, or modifies branch protection. Making
protection authoritative is an authority act the agent does not hold (operator,
or a separate Cosmos service identity) — see
docs/design/FORGE-PROTECTION-OBSERVE-AND-ALARM.md.

Classification:
* ``enforced``               protected AND the required check is a required status check
* ``protected-missing-check``protected but the required check is not required
* ``unprotected``            no branch protection
* ``unreachable``            the forge could not be queried (fail-honest, never fail-silent)

CLI::

    python tools/cosmos_forge_protection.py status --repo .
"""
from __future__ import annotations

import json
from tools import cosmos_proc as subprocess
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

POLICY_RELATIVE = Path("governance") / "policy" / "forge-protection.json"
# W1.02: every git child in this observer is bounded — a wedged git must reach
# the documented `unreachable` classification within the timeout instead of
# hanging the observer forever (LC1.8 register row L9, tool-hang).
GIT_TIMEOUT = 30
DEFAULTS = {"forge_protection": "required", "protected_branch": "main",
            "required_check": "cosmos-certification"}


def load_policy(repo: Path) -> dict[str, Any]:
    path = repo / POLICY_RELATIVE
    if not path.is_file():
        return {**DEFAULTS, "source": "default (no policy file)"}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        # Fail toward the safe default (observe & alarm); never silently disable.
        return {**DEFAULTS, "source": "unreadable policy; using defaults"}
    return {
        "forge_protection": data.get("forge_protection", DEFAULTS["forge_protection"]),
        "protected_branch": data.get("protected_branch", DEFAULTS["protected_branch"]),
        "required_check": data.get("required_check", DEFAULTS["required_check"]),
        "source": str(path),
    }


def _repo_slug(repo: Path) -> str | None:
    result = subprocess.run(["git", "-C", str(repo), "remote", "get-url", "origin"],
                            capture_output=True, text=True, timeout=GIT_TIMEOUT)
    if result.returncode != 0:
        return None
    url = result.stdout.strip()
    for sep in ("github.com/", "github.com:"):
        if sep in url:
            slug = url.split(sep, 1)[1]
            return slug[:-4] if slug.endswith(".git") else slug
    return None


def _gh_protection(slug: str, branch: str) -> tuple[str, Any]:
    """Read-only branch-protection query. Returns (kind, payload). kind is one of
    'ok' (payload=json), 'unprotected', 'unreachable'."""
    result = subprocess.run(
        ["gh", "api", f"repos/{slug}/branches/{branch}/protection"],
        capture_output=True, text=True, timeout=30)
    if result.returncode == 0:
        try:
            return "ok", json.loads(result.stdout)
        except json.JSONDecodeError:
            return "unreachable", "unparseable protection response"
    err = (result.stderr or result.stdout).lower()
    if "branch not protected" in err or "404" in err:
        return "unprotected", None
    return "unreachable", (result.stderr or result.stdout).strip()[:200]


def observe(repo: Path) -> dict[str, Any]:
    """Classify the forge protection state vs policy. Read-only; never mutates."""
    policy = load_policy(repo)
    branch = policy["protected_branch"]
    required_check = policy["required_check"]
    try:
        slug = _repo_slug(repo)
    except subprocess.TimeoutExpired:
        # W1.02: bounded, loud, truthful — a hung git is reported as the
        # documented fail-honest `unreachable` state with its real cause,
        # never an infinite hang (silent failure) and never a success.
        return {"state": "unreachable",
                "reason": f"git remote get-url origin timed out after {GIT_TIMEOUT}s (bounded hung git)",
                "policy": policy, "alarm": policy["forge_protection"] != "off"}
    if not slug:
        return {"state": "unreachable", "reason": "no github origin remote",
                "policy": policy, "alarm": policy["forge_protection"] != "off"}
    kind, payload = _gh_protection(slug, branch)
    if kind == "unprotected":
        state, reason = "unprotected", f"branch {branch} has no protection"
    elif kind == "unreachable":
        state, reason = "unreachable", f"could not read protection ({payload})"
    else:
        checks = (((payload.get("required_status_checks") or {}).get("contexts")) or [])
        if required_check in checks:
            state, reason = "enforced", f"{required_check} required on protected {branch}"
        else:
            state = "protected-missing-check"
            reason = f"{branch} protected but required check '{required_check}' is not required"
    # Alarm when the state is not fully enforced and the policy requires it.
    needs = policy["forge_protection"]
    alarm = (needs != "off") and (state != "enforced")
    return {"state": state, "reason": reason, "slug": slug, "branch": branch,
            "required_check": required_check, "policy_mode": needs,
            "alarm": alarm,
            "authority_note": ("agent is observe-only; applying protection is an operator / "
                               "service-identity authority act (the agent holds no admin)")}


def alarm_line(repo: Path) -> str | None:
    """A one-line binding alarm when protection drifts from policy, else None."""
    result = observe(repo)
    if not result.get("alarm"):
        return None
    persist = " (persists every session until reconciled)" if result["policy_mode"] == "required" else ""
    return (f"Forge protection: {result['state'].upper()} — {result['reason']}{persist}. "
            "Cosmos observes only; apply protection via operator authority "
            "(docs/operations/github-branch-protection.md).")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)

    def option(name: str, default: str) -> str:
        return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default

    repo = Path(option("--repo", ".")).resolve()
    if args and args[0] == "status":
        result = observe(repo)
        print(json.dumps(result, indent=2))
        return 0 if result["state"] == "enforced" else 2
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
