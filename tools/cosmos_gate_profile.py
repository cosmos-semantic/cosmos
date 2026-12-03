"""Cosmos approves its own gate profile only when the new profile is provably not weaker than the last approved one
(backlog F-008; handover H-18). Trust-path code: changing it needs the owner's approval for the exact SHA.

A profile is not weaker when ALL of these hold (additions are always allowed):
  * every previously required check is still required, with the same argv (the interpreter path is normalised);
  * no path filter of a required check is narrowed, and an always-run check stays always-run;
  * nothing makes a stale pass reusable (X-131): no declared input (what a check's reuse is keyed on, F-015) is narrowed, an
    always-run check gains no path filter, and a popup or guard check (never reused) keeps its class;
  * nothing moves from required to advisory or on-demand, and no required check's module changes;
  * the holdout keeps its cases_file (and is not dropped); real_projects are unchanged or extended;
  * strict is unchanged; budget_seconds is not reduced.

Anything else is a weakening. Each weakening names the exact change and a safer alternative. Pure functions only.
"""
from __future__ import annotations

import os
from typing import Any

PYTHON_NAMES = ("python", "python.exe", "python3", "python3.exe", "pythonw.exe")
# The classes whose pass the fast gate never reuses (tools/cosmos_gate_fast.NEVER_REUSED); a test keeps the two equal. Moving a
# check out of them makes its pass reusable, which is a weakening.
NEVER_REUSED_CLASSES = ("popup", "guard")

# The one admitted case of a check gaining declared inputs: the lists F-015 PR A gave the five always-run demos, as approved with
# PR #484 (tools/cosmos_gate_service.py at 30c8423). The accepted baseline only moves up, so it must be able to absorb that
# profile. A list is admitted when it covers at least these entries (wider is stricter; anything narrower or different is
# refused), and no other check is admitted. Inert once the accepted baseline carries the lists.
_PR484_INSTALL_INPUTS = ("tools/", "runtime/", "spec/", "schemas/", "catalogs/", "pyproject.toml", "README.md", "LICENSE",
                         "MANIFEST.in", "install.ps1", "install.sh", "scripts/demo/demo_common.ps1")
APPROVED_FIRST_DECLARED_INPUTS = {
    "demo:m2_attach": _PR484_INSTALL_INPUTS + ("scripts/demo/m2_attach.ps1", "scripts/demo/m2_mcp_client.py"),
    "demo:m3_bind": _PR484_INSTALL_INPUTS + ("scripts/demo/m3_bind.ps1", "scripts/demo/m2_mcp_client.py"),
    "demo:m4_remember": _PR484_INSTALL_INPUTS + ("scripts/demo/m4_remember.ps1", "scripts/demo/m2_mcp_client.py"),
    "demo:m5z_autodetect -NoModel": _PR484_INSTALL_INPUTS + ("scripts/demo/m5z_autodetect.ps1", "scripts/demo/m5z_client.py",
                                                             "scripts/demo/m5z_report.ps1"),
    "demo:w_watchdog -NoModel": _PR484_INSTALL_INPUTS + ("scripts/demo/w_watchdog.ps1",),
}


def normalized_argv(step: dict[str, Any]) -> list[str]:
    """The step's argv with the interpreter path replaced by <python> (the path differs between machines, not the check)."""
    argv = [str(part) for part in (step.get("argv") or [])]
    if argv:
        base = os.path.basename(argv[0]).lower()
        if base in PYTHON_NAMES or base.startswith("python"):
            argv[0] = "<python>"
    return argv


def _covered(old_paths: list[str], new_paths: list[str]) -> bool:
    """Every old path is still matched by a new path (the gate's matching is a prefix match, startswith)."""
    return all(any(path.startswith(prefix) for prefix in new_paths) for path in old_paths)


def _uncovered_inputs(old_inputs: list[str], step: dict[str, Any]) -> list[str]:
    """The old declared inputs the new step no longer keys its reuse on. A declared entry is an exact path or a directory
    ending with "/" (the gate's declared_match). Without declared inputs the key is the files under the path filter, or the
    whole tree for an always-run check, so dropping the list is not weaker unless a path filter leaves an old entry out."""
    new_inputs = [str(p) for p in (step.get("declared_inputs") or [])]
    if new_inputs:
        return [old for old in old_inputs
                if not any(old == entry or (entry.endswith("/") and old.startswith(entry)) for entry in new_inputs)]
    prefixes = [str(p) for p in (step.get("when_changed") or [])]
    if not prefixes:
        return []
    return [old for old in old_inputs if not any(old.startswith(prefix) for prefix in prefixes)]


def _admitted_first_inputs(name: str, step: dict[str, Any]) -> bool:
    """True only for one of the five demos carrying at least the lists the owner approved with PR #484."""
    approved = APPROVED_FIRST_DECLARED_INPUTS.get(name)
    return approved is not None and not _uncovered_inputs(list(approved), step)


def weakenings(old: dict[str, Any], new: dict[str, Any]) -> list[dict[str, str]]:
    """Each way the new profile is weaker than the old one, with a safer alternative. Empty means not weaker."""
    found: list[dict[str, str]] = []

    def weaken(reason: str, alternative: str) -> None:
        found.append({"reason": reason, "alternative": alternative})

    if bool(old.get("strict")) != bool(new.get("strict")):
        weaken("strict was changed", "keep strict as it is; it is approved by the owner from a terminal")

    new_required = {step["name"]: step for step in new.get("required", []) if isinstance(step, dict) and "name" in step}
    new_advisory = {step["name"]: step for step in new.get("advisory", []) if isinstance(step, dict) and "name" in step}
    for old_step in old.get("required", []):
        name = old_step.get("name")
        step = new_required.get(name)
        if step is None:
            if name in new_advisory:
                weaken(f"required check {name} was moved to advisory (it can no longer block a merge)",
                       "keep it required; if it no longer applies, narrow its path filter or let its module be absent")
            else:
                weaken(f"required check {name} was removed", "keep it; add its replacement as a new check first")
            continue
        if normalized_argv(old_step) != normalized_argv(step):
            weaken(f"the command of required check {name} was changed", "add a new check for the new command and keep this one")
        if old_step.get("module") != step.get("module"):
            weaken(f"the test module of required check {name} was changed",
                   "add the new module as a new check and keep this one")
        if step.get("on_demand") and not old_step.get("on_demand"):
            weaken(f"required check {name} was moved to on-demand (it no longer runs on every PR)",
                   "keep it required on every PR")
        if old_step.get("always") and not step.get("always"):
            weaken(f"required check {name} no longer runs on every PR (its path filter was added)",
                   "keep it always-run, or add a new, narrower check beside it")
        old_paths = [str(p) for p in (old_step.get("when_changed") or [])]
        new_paths = [str(p) for p in (step.get("when_changed") or [])]
        if old_paths and not _covered(old_paths, new_paths):
            weaken(f"the path filter of required check {name} was narrowed (it no longer covers {', '.join(old_paths)})",
                   "keep the old path filter; add a new check for a new area")
        if not old_paths and not old_step.get("always") and new_paths:
            weaken(f"required check {name} gained a path filter, so it runs less often",
                   "keep it running on every PR it ran on before")
        # X-131: what makes a stale pass reusable is part of a profile's strength.
        old_inputs = [str(p) for p in (old_step.get("declared_inputs") or [])]
        lost = _uncovered_inputs(old_inputs, step)
        if lost:
            weaken(f"the declared inputs of required check {name} were narrowed (a change to {', '.join(lost[:4])}"
                   f"{' and more' if len(lost) > 4 else ''} no longer decides whether its pass is reused)",
                   "keep the old declared inputs; add new entries beside them, or add a new check for a narrower scope")
        elif step.get("declared_inputs") and not old_inputs and not _admitted_first_inputs(name, step):
            weaken(f"required check {name} gained declared inputs, so its pass is reused where it was re-run before",
                   "keep it keyed as it was; add a new check beside it for the narrower scope")
        if old_step.get("always") and not old_paths and new_paths:
            weaken(f"required check {name} is always-run but gained a path filter, so its pass is reused whatever changes "
                   "outside it", "keep it keyed on the whole tree; add a new, narrower check beside it")
        if old_step.get("class") in NEVER_REUSED_CLASSES and step.get("class") not in NEVER_REUSED_CLASSES:
            weaken(f"required check {name} changed class from {old_step.get('class')} to {step.get('class')}, so its pass can "
                   "be reused (a popup or guard check is judged on every run)",
                   "keep its class; add a new check beside it for the new scope")

    old_holdout = old.get("holdout")
    new_holdout = new.get("holdout")
    if old_holdout is not None:
        if new_holdout is None:
            weaken("the holdout set was dropped", "keep the holdout set; its cases are added by the reviewer")
        elif str(old_holdout.get("cases_file")) != str(new_holdout.get("cases_file")):
            weaken("the holdout cases_file was changed (its cases cannot be compared)",
                   "keep the same cases_file; add cases to it with `cosmos gate holdout add`")

    old_projects = {str(p.get("name")): p for p in (old.get("real_projects") or [])}
    new_projects = {str(p.get("name")): p for p in (new.get("real_projects") or [])}
    for name, project in old_projects.items():
        after = new_projects.get(name)
        if after is None:
            weaken(f"the real project {name} was removed", "keep it; a real project that is absent is skipped, not failed")
        elif str(after.get("path")) != str(project.get("path")) or str(after.get("task")) != str(project.get("task")):
            weaken(f"the real project {name} changed its path or task", "keep the old entry; add a new one beside it")
        elif not set(project.get("expect") or []) <= set(after.get("expect") or []):
            weaken(f"the real project {name} lost an expected item", "keep every expected item; add more if needed")

    if int(new.get("budget_seconds") or 0) < int(old.get("budget_seconds") or 0):
        weaken(f"the budget was cut from {old.get('budget_seconds')} to {new.get('budget_seconds')} seconds",
               "keep the old budget; raise it if the checks need more time")
    return found


def difference(old: dict[str, Any], new: dict[str, Any]) -> dict[str, list[str]]:
    """The additions, changes and removals by check name, for the approval record (what the owner would be shown)."""
    def by_name(profile: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {str(step.get("name")): step for step in profile.get("required", []) + profile.get("advisory", [])}

    before, after = by_name(old), by_name(new)
    return {"added": [name for name in after if name not in before],
            "changed": [name for name in after if name in before and after[name] != before[name]],
            "removed": [name for name in before if name not in after]}
