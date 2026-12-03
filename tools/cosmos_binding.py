"""Live World binding for any harness (P0.3).

One implementation of "what is true right now in this World" shared by every
entry point: the Claude Code SessionStart hook and the Cosmos MCP server (which
serves Codex, Cursor, VS Code, Gemini CLI and any other MCP client). The facts
and the rendered text come from ``tools.cosmos_session_start`` so the binding a
Claude session sees and the binding an MCP client sees can never disagree.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

MAX_INSTRUCTIONS_CHARS = 6000


def _identity_verdict(identity: dict[str, Any] | None) -> dict[str, Any]:
    """The single admission computation for every ``binding()`` return path.

    Always defers to the production validator. A non-None dict is NOT
    evidence of a valid identity: it may be forged, malformed, incomplete or
    carry a superseded schema, so it must pass ``admit_identity`` to be
    reported ADMITTED. ``no-identity-supplied`` is the honest reason when the
    caller established nothing.
    """
    from tools.cosmos_identity import admit_identity, identity_status

    if identity is None:
        return {"admitted": False, "reasons": ["no-identity-supplied"],
                "status": "NOT-ADMITTED", "identity": None}
    verdict = admit_identity(identity)
    return {"admitted": bool(verdict["admitted"]),
            "reasons": list(verdict.get("reasons") or []),
            "status": identity_status(identity),
            "identity": verdict.get("identity")}


def find_project_root(start: Path | None = None) -> Path | None:
    """The nearest directory at or above ``start`` that holds a Cosmos manifest or a git repository."""
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "cosmos.environment.json").is_file():
            return candidate
    for candidate in (current, *current.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def binding(root: Path | None = None, identity: dict[str, Any] | None = None) -> dict[str, Any]:
    """Facts and rendered text for the project; never raises.

    W1.03: ``identity`` is the calling MCP client's real
    endpoint/session/harness identity, supplied by
    ``tools.cosmos_identity.build_identity``. It is returned alongside the
    unchanged World/HEAD/plan/wave/work-unit facts and is NOT authoritative
    here: it is a statement about the caller, not about the World, and it is
    never defaulted to "unknown".

    INVARIANT: identity admission is ONE computation on EVERY return path.
    :func:`_identity_verdict` is the only thing that decides
    ``identity_status``, and it always calls the production validator
    ``tools.cosmos_identity.admit_identity``. A degraded or failed binding
    therefore cannot represent an identity as ADMITTED — availability of the
    World facts and validity of the caller's identity are independent, and
    only the validator may pronounce the latter.
    """
    project = root or find_project_root()
    verdict = _identity_verdict(identity)
    if project is None:
        return {"bound": False, "project_root": None, "identity": identity,
                "identity_available": identity is not None,
                "identity_status": verdict["status"],
                "identity_admission": verdict,
                "text": "Cosmos binding unavailable: no Cosmos project found at or above the working directory."}
    try:
        from tools import cosmos_session_start as session

        facts = session.collect(project)
        text = session.render(facts, "mcp")
    except Exception as exc:  # the binding must degrade visibly, never disappear
        return {"bound": False, "project_root": str(project), "identity": identity,
                "identity_available": identity is not None,
                "identity_status": verdict["status"],
                "identity_admission": verdict,
                "text": f"Cosmos binding unavailable ({type(exc).__name__}: {exc}). Run the navigator: "
                        "powershell.exe -NoProfile -ExecutionPolicy Bypass -File .cosmos/cosmos-world.ps1 current"}
    world = facts.get("world") or {}
    task = facts.get("task") or {}
    obligations = facts.get("obligations") or {}
    return {
        "bound": bool(world.get("bound")),
        "project_root": str(project),
        "environment": world.get("environment"),
        "head": world.get("head"),
        "world_stale": world.get("stale"),
        "current_task": task.get("objective"),
        "current_task_source": task.get("source"),
        "conflicting_declarations": task.get("conflicts"),
        "working_tree": facts.get("tree"),
        "obligations": {k: obligations.get(k) for k in ("available", "unresolved", "by_state", "ledger_in_sync", "active")}
        if obligations.get("available") else obligations,
        "decisions": facts.get("decisions"),
        "enforcement": facts.get("enforcement"),
        # W1.03: who asked for this binding. Explicit and machine-readable;
        # absent identity stays visibly absent. ``verdict`` is the SAME
        # computation the degraded paths above used, so status cannot differ
        # between a healthy and an unavailable binding.
        "identity": identity,
        "identity_available": identity is not None,
        "identity_status": verdict["status"],
        "identity_admission": verdict,
        "text": text,
    }


def instructions(root: Path | None = None, detail: str = "governance") -> str:
    """Binding text sized for an MCP ``initialize`` result.

    ``detail="project"`` gives the project-first text (task, rules, decisions, files).
    The default keeps the governance text the SessionStart hook has always used.
    """
    if detail == "project":
        from tools.cosmos_bind import project_text
        text = project_text(root or find_project_root() or Path.cwd())
    else:
        text = binding(root)["text"]
    if len(text) > MAX_INSTRUCTIONS_CHARS:
        text = text[: MAX_INSTRUCTIONS_CHARS - 80].rstrip() + "\n… (truncated; call cosmos_bind_context for the full binding)"
    return text
