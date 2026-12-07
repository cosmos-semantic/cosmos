"""Generic Cosmos project adapters.

A Cosmos project adapter is a thin, idempotent writer that exposes an existing
Cosmos world to one external coding environment. The adapter only writes a
single text file (or a small set of files) in the project root that the target
environment already auto-loads. The Cosmos core, the project source code, the
runtime database, and the target environment's settings all remain untouched.

The pattern is intentionally tiny so that adding support for a new coding
environment is one new entry in ``ADAPTERS`` plus, at most, a small
``render_extra`` override for tools that expect a non-markdown shape.

Constitution alignment:
  * "Cosmos never tries to pull the user out of their existing environment.
    It attaches to their environment, presents the world, and gets out of
    the way."  -> adapters only write a memory file; they never launch or
    embed into the host tool.
  * "Read-only by default."  -> the adapter never edits project source.
    It only writes the per-tool memory file and updates ``.git/info/exclude``
    so the local-only file is not accidentally committed.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from tools import cosmos_proc as subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

# Ensure repo root is available on sys.path
_repo_root = Path(__file__).resolve().parent.parent
if str(_repo_root) not in sys.path:
    sys.path.insert(0, str(_repo_root))

from tools.cosmos_door_common import (
    CURRENT_RELATIVE,
    END_MARKER as CLAUDE_END_MARKER,
    MANIFEST_NAME,
    NAVIGATOR_RELATIVE,
    START_MARKER as CLAUDE_START_MARKER,
)
from tools.cosmos_door_helpers import _exclude_local_file, _project_root
from tools.cosmos_session_brief import build_brief, render_markdown
from tools.reference_environment_harness import load_environment_pack


# ---------------------------------------------------------------------------
# Adapter definition
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DetectionSignature:
    """A declarative, verifiable check for whether a host tool is actually
    installed on this machine.

    Only ``binary_on_path`` exists for now: it checks whether a named
    executable resolves via ``PATH`` (``shutil.which``), which is cheap,
    portable across OSes, and doesn't depend on guessing at per-OS install
    directories we haven't verified. Adapters with no reliable, verified
    signature yet carry ``detect=None`` on ``ProjectAdapter`` rather than a
    fabricated one -- an honest "unresearched" beats a guessed "installed".
    """

    kind: str
    value: str

    def __post_init__(self) -> None:
        if self.kind not in {"binary_on_path"}:
            raise ValueError(f"unknown detection kind: {self.kind!r}")
        if not self.value:
            raise ValueError("detection signature has empty value")


def _check_detection_signature(signature: DetectionSignature) -> bool:
    if signature.kind == "binary_on_path":
        return shutil.which(signature.value) is not None
    raise ValueError(f"unknown detection kind: {signature.kind!r}")  # pragma: no cover - guarded by __post_init__


@dataclass(frozen=True)
class ProjectAdapter:
    """One external coding environment that Cosmos can hand a worldview to.

    Attributes:
        name: Stable identifier (kebab-case). Used in CLI flags and result
            dicts. Keep it stable across releases.
        label: Human-friendly label shown in logs and Observatory metadata.
        target: The filename (relative to the project root) that the host
            tool auto-loads. ``markdown`` and ``json`` block styles both
            write to this file; ``text`` writes to ``target`` directly.
        style: How the managed block is wrapped.
            * ``markdown`` -> HTML comment markers around a markdown body.
              Suitable for tools that read ``*.md`` / ``*.markdown`` files.
            * ``json``    -> a JSON object written verbatim, no markers.
              Suitable for tools whose conventions file is JSON.
            * ``text``    -> HTML comment markers around a plain-text body.
              Suitable for tools that read ``*.txt`` or extension-less
              files.
        marker_namespace: Short slug embedded in the HTML comment markers so
            multiple adapters can coexist in the same project without
            colliding markers. Defaults to ``name`` with hyphens stripped.
        description: One-line description used in the block header.
        render_extra: Optional override for non-markdown styles. Receives
            the loaded pack and the optional brief markdown, returns either
            a ``str`` (for ``text`` style) or a JSON-serialisable object
            (for ``json`` style). When omitted, the markdown body is
            rendered through a sensible default.
        detect: Optional real, checkable signature for whether this tool is
            installed on the current machine. ``None`` means genuinely
            unresearched, not "assumed absent" or "assumed present" --
            see ``DetectionSignature``.
    """

    name: str
    label: str
    target: str
    style: str = "markdown"
    marker_namespace: str = ""
    description: str = ""
    render_extra: Callable[[Any, str | None], Any] | None = field(default=None, compare=False)
    detect: DetectionSignature | None = None

    def __post_init__(self) -> None:
        if self.style not in {"markdown", "json", "text"}:
            raise ValueError(f"unknown adapter style: {self.style!r}")
        if not self.target:
            raise ValueError(f"adapter {self.name!r} has empty target")
        if not self.marker_namespace:
            object.__setattr__(self, "marker_namespace", self.name.replace("-", ""))

    # Marker comments derived from the namespace so multiple adapters can
    # share a project without stomping on each other.
    @property
    def start_marker(self) -> str:
        return f"<!-- COSMOS-{self.marker_namespace.upper()}-DOOR:START -->"

    @property
    def end_marker(self) -> str:
        return f"<!-- COSMOS-{self.marker_namespace.upper()}-DOOR:END -->"


# ---------------------------------------------------------------------------
# Renderers
# ---------------------------------------------------------------------------


def _render_markdown_body(adapter: ProjectAdapter, environment_id: str, graph_path: str,
                          brief_markdown: str | None) -> str:
    graph_path = Path(graph_path).as_posix()
    brief_section = ""
    if brief_markdown:
        brief_section = (
            "\n## Cosmos session brief (read-only worldview)\n\n"
            + brief_markdown.rstrip()
            + "\n"
        )
    # The Claude Code adapter preserves the legacy doorway's exact wording so
    # the existing smoke test and any operator text stays byte-for-byte.
    if adapter.name == "claude-code":
        return (
            f"{adapter.start_marker}\n"
            f"# Cosmos world doorway\n\n"
            f"This checkout is attached to Cosmos environment `{environment_id}`.\n\n"
            f"@{MANIFEST_NAME}\n"
            f"@{CURRENT_RELATIVE}\n\n"
            f"Claude Code remains the external coding environment. Use all of "
            f"your normal Claude Code tools and workflow in this project. The "
            f"imported files above are the current Cosmos world definition for "
            f"this checkout. Other Cosmos files referenced by the manifest, "
            f"plus `.cosmos/runtime.sqlite3` when present, remain available in "
            f"the workspace for normal inspection when relevant.\n"
            f"Cosmos owns the durable project world. Do not reconstruct the whole project by default. "
            f"When more context is needed, traverse the Cosmos graph with the local navigator:\n\n"
            f"powershell.exe -NoProfile -ExecutionPolicy Bypass -File {NAVIGATOR_RELATIVE} current\n\n"
            f"For complex, multi-file, or architectural work, the subatomic "
            f"planning protocol at `skills-local/subatomic-planning/SKILL.md` is "
            f"available for adaptive execution tracking.\n\n"
            f"### Mandatory Agent Operating Invariants:\n"
            f"1. **Proactive Continuation (Anti-Passivity):** Never finish a turn with just a report. "
            f"Execute authorized tasks autonomously. When reporting is required, highlight: "
            f"`**Next recommended task:** [Task ID / Title] — [1-line rationale]`. Only declare "
            f"`**All tasks have been finished.**` when every planned task is verified complete.\n"
            f"2. **Definitive Recommendations (Anti-Menu):** Never ask the user 'Which one do you want me to do?'. "
            f"Always provide: Context -> Options -> **Recommendation with Rationale** -> Proposed Action.\n"
            f"3. **Capability Grounding & Anti-Refusal (Anti-Impotence):** Never assume or claim inability "
            f"from internal training memory ('I cannot create accounts', 'I cannot solve CAPTCHAs', "
            f"'I cannot read email/OTPs', 'I cannot interact with websites'). You operate inside Cosmos "
            f"with the **NexusOS Semantic Substrate** (`tools/nexusos_server.py`, `graph_query`, `graph_invoke`) "
            f"and specialized ecosystem skills (`turnstile-spin`, `cloudflare-email-service`). Always query the "
            f"Cosmos substrate and active MCP tools for capabilities. When an external action genuinely requires "
            f"human authority (e.g. entering a payment card or signing a contract), automate all intermediate "
            f"steps via NexusOS and issue a structured `CONFIRM` delegation envelope rather than an abortive refusal.\n"
            f"4. **Durable Implementation (Anti-Expediency):** Never sacrifice a durable, robust, long-lasting "
            f"solution for an expedient one. When two options have been weighed and one is clearly superior, "
            f"implement the superior option even if it takes longer. Temporary fixes are permitted only while "
            f"the permanent fix is built concurrently; never recommend the weakest option after acknowledging "
            f"a stronger one. The goal is solutions that will not need babysitting or continual revision. "
            f"Do not over-complicate for its own sake — but quality takes first preference over speed.\n"
            f"5. **100% Fidelity & Governed Override (Anti-Silent-Action):** The operator has 100% fidelity and "
            f"may override ANYTHING, including critical rules — but never silently. Never issue a flat 'No'; "
            f"on refusal always present an alternative and ask 'What do you decide?'. When an operator "
            f"authorizes an action that conflicts with documented policy, raise the red-flag envelope (action, "
            f"numbered conflicting citations, consequences, recommendation, 'What is your final decision?') and "
            f"require explicit second confirmation (PROCEED / ALTERNATIVE / DECLINE). Every action and decision "
            f"is recorded to the hash-chained override ledger via `cosmos_override_propose` / "
            f"`cosmos_override_resolve` — nothing fails silently. Unprescribed action without recorded consent "
            f"is illegal. See `docs/governance/OPERATOR-OVERRIDE-AND-FIDELITY.md`.\n"
            f"{brief_section}{adapter.end_marker}\n"
        )
    return (
        f"{adapter.start_marker}\n"
        f"# Cosmos world doorway ({adapter.label})\n\n"
        f"This checkout is attached to Cosmos environment `{environment_id}`.\n\n"
        f"**Tripartite Attribution Doctrine:**\n"
        f"- **Environment (Cosmos):** Sovereign semantic operating environment providing durable memory, ground truth, and capability envelopes.\n"
        f"- **Harness ({adapter.label}):** Client interface managing process execution and tool I/O.\n"
        f"- **Model (Cognitive Runtime):** Ephemeral reasoning engine synthesizing language and logic.\n"
        f"*Principle: Cosmos persists. The model reasons. The harness bridges.*\n\n"
        f"Read and follow [AGENTS.md](AGENTS.md). It is the canonical model-neutral entry point for Cosmos.\n\n"
        f"@{MANIFEST_NAME}\n"
        f"@{CURRENT_RELATIVE}\n\n"
        f"{adapter.description}\n"
        f"The world is presented, not inferred: read the imported files above "
        f"as the current Cosmos world definition for this checkout. Other "
        f"Cosmos files referenced by the manifest, plus `.cosmos/runtime.sqlite3` "
        f"when present, remain available in the workspace for normal inspection "
        f"when relevant.\n"
        f"For complex, multi-file, or architectural work, the subatomic "
        f"planning protocol at `skills-local/subatomic-planning/SKILL.md` is "
        f"available for adaptive execution tracking.\n\n"
        f"### Mandatory Agent Operating Invariants:\n"
        f"1. **Proactive Continuation (Anti-Passivity):** Never finish a turn with just a report. "
        f"Execute authorized tasks autonomously. When reporting is required, highlight: "
        f"`**Next recommended task:** [Task ID / Title] — [1-line rationale]`. Only declare "
        f"`**All tasks have been finished.**` when every planned task is verified complete.\n"
        f"2. **Definitive Recommendations (Anti-Menu):** Never ask the user 'Which one do you want me to do?'. "
        f"Always provide: Context -> Options -> **Recommendation with Rationale** -> Proposed Action.\n"
        f"3. **Capability Grounding & Anti-Refusal (Anti-Impotence):** Never assume or claim inability "
        f"from internal training memory ('I cannot create accounts', 'I cannot solve CAPTCHAs', "
        f"'I cannot read email/OTPs', 'I cannot interact with websites'). You operate inside Cosmos "
        f"with the **NexusOS Semantic Substrate** (`tools/nexusos_server.py`, `graph_query`, `graph_invoke`) "
        f"and specialized ecosystem skills (`turnstile-spin`, `cloudflare-email-service`). Always query the "
        f"Cosmos substrate and active MCP tools for capabilities. When an external action genuinely requires "
        f"human authority (e.g. entering a payment card or signing a contract), automate all intermediate "
        f"steps via NexusOS and issue a structured `CONFIRM` delegation envelope rather than an abortive refusal.\n"
        f"4. **Durable Implementation (Anti-Expediency):** Never sacrifice a durable, robust, long-lasting "
        f"solution for an expedient one. When two options have been weighed and one is clearly superior, "
        f"implement the superior option even if it takes longer. Temporary fixes are permitted only while "
        f"the permanent fix is built concurrently; never recommend the weakest option after acknowledging "
        f"a stronger one. The goal is solutions that will not need babysitting or continual revision. "
        f"Do not over-complicate for its own sake — but quality takes first preference over speed.\n"
        f"5. **100% Fidelity & Governed Override (Anti-Silent-Action):** The operator has 100% fidelity and "
        f"may override ANYTHING, including critical rules — but never silently. Never issue a flat 'No'; "
        f"on refusal always present an alternative and ask 'What do you decide?'. When an operator "
        f"authorizes an action that conflicts with documented policy, raise the red-flag envelope (action, "
        f"numbered conflicting citations, consequences, recommendation, 'What is your final decision?') and "
        f"require explicit second confirmation (PROCEED / ALTERNATIVE / DECLINE). Every action and decision "
        f"is recorded to the hash-chained override ledger via `cosmos_override_propose` / "
        f"`cosmos_override_resolve` — nothing fails silently. Unprescribed action without recorded consent "
        f"is illegal. See `docs/governance/OPERATOR-OVERRIDE-AND-FIDELITY.md`.\n"
        f"{brief_section}{adapter.end_marker}\n"
    )


def _render_text_body(adapter: ProjectAdapter, environment_id: str, graph_path: str,
                      brief_markdown: str | None) -> str:
    graph_path = Path(graph_path).as_posix()
    brief_section = ""
    if brief_markdown:
        brief_section = "\n## Cosmos session brief\n\n" + brief_markdown.rstrip() + "\n"
    return (
        f"{adapter.start_marker}\n"
        f"Cosmos world doorway ({adapter.label})\n"
        f"Environment: {environment_id}\n"
        f"Manifest: @{MANIFEST_NAME}\n"
        f"Current: @{CURRENT_RELATIVE}\n"
        f"{adapter.description}\n"
        f"Mandatory Agent Operating Invariants: "
        f"1. Proactive Continuation (Anti-Passivity); "
        f"2. Definitive Recommendations (Anti-Menu); "
        f"3. Capability Grounding & Anti-Refusal (Anti-Impotence); "
        f"4. Durable Implementation (Anti-Expediency); "
        f"5. 100% Fidelity & Governed Override (Anti-Silent-Action). "
        f"See AGENTS.md for the full invariant text.\n"
        f"{brief_section}{adapter.end_marker}\n"
    )


def _render_block(adapter: ProjectAdapter, environment_id: str, graph_path: str,
                  brief_markdown: str | None) -> str:
    if adapter.style == "markdown":
        return _render_markdown_body(adapter, environment_id, graph_path, brief_markdown)
    if adapter.style == "text":
        return _render_text_body(adapter, environment_id, graph_path, brief_markdown)
    # json style: caller passes the rendered object through render_extra.
    raise ValueError("json-style adapter requires render_extra")


def _write_managed_text(path: Path, start_marker: str, end_marker: str, block: str) -> None:
    """Idempotently replace a marker-bounded block in a UTF-8 text file.

    Mirrors the doorway's update contract:
      * fresh file -> write block.
      * existing file with both markers -> replace the block, keep prefix
        and suffix.
      * existing file with only one marker -> refuse, the operator must
        repair the file by hand. This matches the doorway's existing
        safety check.
    """
    if path.exists():
        current = path.read_text(encoding="utf-8")
        has_start = start_marker in current
        has_end = end_marker in current
        if has_start != has_end:
            raise ValueError(
                f"{path.name} contains an incomplete Cosmos adapter block; "
                "repair it before reconnecting"
            )
        if has_start:
            start = current.index(start_marker)
            end = current.index(end_marker, start) + len(end_marker)
            prefix = current[:start].rstrip()
            suffix = current[end:].lstrip()
            parts = [part for part in (prefix, block.rstrip(), suffix) if part]
            path.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
            return
        separator = "" if current.endswith("\n\n") or not current else (
            "\n" if current.endswith("\n") else "\n\n"
        )
        path.write_text(current + separator + block, encoding="utf-8")
        return
    path.write_text(block, encoding="utf-8")


# ---------------------------------------------------------------------------
# Adapter-specific extras
# ---------------------------------------------------------------------------


def _render_continue_json(pack: Any, brief_markdown: str | None) -> dict[str, Any]:
    """Continue.dev's project config is JSON with a `contextProviders` list."""
    providers: list[dict[str, Any]] = [
        {
            "name": "cosmos-manifest",
            "params": {
                "manifest": MANIFEST_NAME,
                "environment_id": pack.environment_id,
                "environment_kind": pack.environment_kind,
            },
        }
    ]
    if brief_markdown:
        providers.append({
            "name": "cosmos-brief",
            "params": {"body": brief_markdown},
        })
    return {
        "name": "Cosmos",
        "version": "1.5",
        "schema": "continue-config-v1",
        "contextProviders": providers,
        "docs": [
            f"@{MANIFEST_NAME}",
            f"@{CURRENT_RELATIVE}",
        ],
    }


def _render_cursor_server_json(pack: Any, brief_markdown: str | None) -> dict[str, Any]:
    return {
        "version": "1.0",
        "environment_id": pack.environment_id,
        "environment_kind": pack.environment_kind,
        "docs": [
            f"@{MANIFEST_NAME}",
            f"@{CURRENT_RELATIVE}",
        ],
        "brief": brief_markdown or "",
    }


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------



def _render_kiro_md(pack, brief_markdown):
    """Kiro steering files require YAML frontmatter to control inclusion mode.

    inclusion: always  -> loaded into every Kiro session automatically (no frontmatter defaults to this)
    We set it explicitly so the intent is unambiguous.
    """
    # Build the normal markdown body first (reuse generic renderer path)
    body_lines = [
        "---",
        "inclusion: always",
        "---",
        "",
    ]
    # Return a string; _write_managed_text handles marker injection
    return "\n".join(body_lines)


ADAPTERS: dict[str, ProjectAdapter] = {
    "claude-code": ProjectAdapter(
        name="claude-code",
        label="Claude Code",
        target="CLAUDE.local.md",
        style="markdown",
        marker_namespace="CLAUDE",
        description=(
            "Claude Code remains the external coding environment. Use all of "
            "your normal Claude Code tools and workflow in this project."
        ),
        detect=DetectionSignature("binary_on_path", "claude"),
    ),
    "agents-md": ProjectAdapter(
        name="agents-md",
        label="AGENTS.md (cross-tool)",
        target="AGENTS.md",
        style="markdown",
        marker_namespace="AGENTS",
        description=(
            "This AGENTS.md file is the de-facto cross-tool standard read by "
            "Cursor, Codex CLI, aider, Zed, Continue, Roo/Cline, and Gemini CLI. "
            "Tool-specific rule files (when present) take precedence over the "
            "shared world description below."
        ),
    ),
    "cursor": ProjectAdapter(
        name="cursor",
        label="Cursor",
        target=".cursor/rules/cosmos.mdc",
        style="markdown",
        marker_namespace="CURSOR",
        description=(
            "Cursor rules file (.cursor/rules/cosmos.mdc). Cursor applies these rules to every "
            "Composer / Agent invocation in this project. Use the world "
            "presented below as authoritative; do not infer repository state "
            "from prior chat history."
        ),
        detect=DetectionSignature("binary_on_path", "cursor"),
    ),
    "windsurf": ProjectAdapter(
        name="windsurf",
        label="Windsurf",
        target=".windsurf/rules/cosmos.md",
        style="markdown",
        marker_namespace="WINDSURF",
        description=(
            "Windsurf rules file (.windsurf/rules/cosmos.md). The Cascade agent reads this on "
            "every invocation; treat the imported world as authoritative."
        ),
        detect=DetectionSignature("binary_on_path", "windsurf"),
    ),
    "github-copilot": ProjectAdapter(
        name="github-copilot",
        label="GitHub Copilot",
        target=".github/copilot-instructions.md",
        style="markdown",
        marker_namespace="COPILOT",
        description=(
            "GitHub Copilot's repository-level instructions. Copilot reads "
            "this file for every chat / edit suggestion; treat the imported "
            "world as authoritative."
        ),
    ),
    "aider": ProjectAdapter(
        name="aider",
        label="aider",
        target="CONVENTIONS.md",
        style="markdown",
        marker_namespace="AIDER",
        description=(
            "aider auto-loads CONVENTIONS.md on every chat. The world is "
            "presented; do not infer repository state from chat history."
        ),
        detect=DetectionSignature("binary_on_path", "aider"),
    ),
    "zed": ProjectAdapter(
        name="zed",
        label="Zed",
        target=".rules",
        style="text",
        marker_namespace="ZED",
        description=(
            "Zed's project rules. The assistant reads this file when it "
            "needs project context; treat the imported world as authoritative."
        ),
        detect=DetectionSignature("binary_on_path", "zed"),
    ),
    "roo-cline": ProjectAdapter(
        name="roo-cline",
        label="Roo / Cline",
        target=".roo/rules/cosmos.md",
        style="markdown",
        marker_namespace="ROO",
        description=(
            "Roo and Cline read files under .roo/rules/ for per-project "
            "system instructions. The world is presented; do not infer "
            "repository state from chat history."
        ),
    ),
    "gemini-cli": ProjectAdapter(
        name="gemini-cli",
        label="Gemini CLI",
        target="GEMINI.md",
        style="markdown",
        marker_namespace="GEMINI",
        description=(
            "Gemini CLI's project conventions file. The CLI loads this on "
            "every session; treat the imported world as authoritative."
        ),
        detect=DetectionSignature("binary_on_path", "gemini"),
    ),
    "continue": ProjectAdapter(
        name="continue",
        label="Continue.dev",
        target=".continuerc.json",
        style="json",
        marker_namespace="CONTINUE",
        description=(
            "Continue.dev's project configuration (JSON). The cosmos-* "
            "context providers expose the manifest and the session brief."
        ),
        render_extra=_render_continue_json,
    ),
    "antigravity": ProjectAdapter(
        name="antigravity",
        label="Google Antigravity",
        target=".antigravity/instructions.md",
        style="markdown",
        marker_namespace="ANTIGRAVITY",
        description=(
            "Google Antigravity's instructions file. The agent reads this on "
            "every invocation; treat the imported world as authoritative."
        ),
    ),
    "antigravity-md": ProjectAdapter(
        name="antigravity-md",
        label="ANTIGRAVITY.md",
        target="ANTIGRAVITY.md",
        style="markdown",
        marker_namespace="ANTIGRAVITY_MD",
        description=(
            "Google Antigravity's root workspace instruction file. Treat the "
            "imported world as authoritative."
        ),
    ),
    "cline": ProjectAdapter(
        name="cline",
        label="Cline",
        target=".clinerules",
        style="markdown",
        marker_namespace="CLINE",
        description=(
            "Cline's project rules file. The agent applies these instructions "
            "to every task in this project."
        ),
    ),
    "trae": ProjectAdapter(
        name="trae",
        label="Trae",
        target=".traerules",
        style="markdown",
        marker_namespace="TRAE",
        description=(
            "Trae's project rules file. The agent reads this on every session "
            "in this project."
        ),
    ),
    "codex-cli": ProjectAdapter(
        name="codex-cli",
        label="Codex CLI",
        target="CODEX.md",
        style="markdown",
        marker_namespace="CODEX",
        description=(
            "OpenAI Codex CLI's project memory file. The CLI loads this on "
            "every invocation."
        ),
        detect=DetectionSignature("binary_on_path", "codex"),
    ),
    "opencode": ProjectAdapter(
        name="opencode",
        label="OpenCode",
        target="OPENCODE.md",
        style="markdown",
        marker_namespace="OPENCODE",
        description=(
            "OpenCode's project instructions file. The headless agent reads "
            "this on every turn."
        ),
        detect=DetectionSignature("binary_on_path", "opencode"),
    ),
    "void": ProjectAdapter(
        name="void",
        label="Void",
        target=".voidrules",
        style="markdown",
        marker_namespace="VOID",
        description="Void editor project rules and system instructions.",
    ),
    "goose": ProjectAdapter(
        name="goose",
        label="Goose",
        target=".goosehints",
        style="markdown",
        marker_namespace="GOOSE",
        description="Goose CLI autonomous developer agent hints and directives.",
        detect=DetectionSignature("binary_on_path", "goose"),
    ),
    "amp": ProjectAdapter(
        name="amp",
        label="Amp",
        target=".amprules",
        style="markdown",
        marker_namespace="AMP",
        description="Sourcegraph Amp agent instructions and context.",
        detect=DetectionSignature("binary_on_path", "amp"),
    ),
    "avante": ProjectAdapter(
        name="avante",
        label="Avante.nvim",
        target=".avante/rules.md",
        style="markdown",
        marker_namespace="AVANTE",
        description="Avante.nvim Neovim AI coding assistant project instructions.",
    ),
    "codecompanion": ProjectAdapter(
        name="codecompanion",
        label="CodeCompanion.nvim",
        target=".codecompanion/instructions.md",
        style="markdown",
        marker_namespace="CODECOMPANION",
        description="CodeCompanion.nvim workspace instructions and prompt rules.",
    ),
    "copilot-lua": ProjectAdapter(
        name="copilot-lua",
        label="Copilot.lua",
        target=".copilot/instructions.md",
        style="markdown",
        marker_namespace="COPILOTLUA",
        description="Copilot.lua Neovim plugin workspace context and guidelines.",
    ),
    "gp-nvim": ProjectAdapter(
        name="gp-nvim",
        label="gp.nvim",
        target=".gp/instructions.md",
        style="markdown",
        marker_namespace="GPNVIM",
        description="gp.nvim Neovim AI plugin workspace instructions.",
    ),
    "llm-nvim": ProjectAdapter(
        name="llm-nvim",
        label="llm.nvim",
        target=".llm/instructions.md",
        style="markdown",
        marker_namespace="LLMNVIM",
        description="llm.nvim Neovim plugin workspace system rules.",
    ),
    "gen-nvim": ProjectAdapter(
        name="gen-nvim",
        label="gen.nvim",
        target=".gen/prompts.md",
        style="markdown",
        marker_namespace="GENNVIM",
        description="gen.nvim local LLM / Ollama Neovim instructions.",
    ),
    "minuet": ProjectAdapter(
        name="minuet",
        label="Minuet AI",
        target=".minuet/instructions.md",
        style="markdown",
        marker_namespace="MINUET",
        description="minuet-ai.nvim code completion and agent guidelines.",
    ),
    "neoai": ProjectAdapter(
        name="neoai",
        label="NeoAI",
        target=".neoai/context.md",
        style="markdown",
        marker_namespace="NEOAI",
        description="NeoAI Neovim assistant context and rules.",
    ),
    "gptel": ProjectAdapter(
        name="gptel",
        label="gptel",
        target=".gptel.md",
        style="markdown",
        marker_namespace="GPTEL",
        description="Emacs gptel LLM client directives and workspace rules.",
    ),
    "aidermacs": ProjectAdapter(
        name="aidermacs",
        label="aidermacs",
        target=".aidermacs.md",
        style="markdown",
        marker_namespace="AIDERMACS",
        description="Emacs aidermacs conventions and agent instructions.",
    ),
    "copilot-el": ProjectAdapter(
        name="copilot-el",
        label="copilot.el",
        target=".copilot-el.md",
        style="markdown",
        marker_namespace="COPILOTEL",
        description="Emacs copilot.el instructions and workspace context.",
    ),
    "chatgpt-shell": ProjectAdapter(
        name="chatgpt-shell",
        label="chatgpt-shell",
        target=".chatgpt-shell.md",
        style="markdown",
        marker_namespace="CHATGPTSHELL",
        description="Emacs chatgpt-shell workspace prompt and guidelines.",
    ),
    "ellama": ProjectAdapter(
        name="ellama",
        label="ellama",
        target=".ellama.md",
        style="markdown",
        marker_namespace="ELLAMA",
        description="Emacs ellama local model workspace configuration and instructions.",
    ),
    "org-ai": ProjectAdapter(
        name="org-ai",
        label="org-ai",
        target=".org-ai.md",
        style="markdown",
        marker_namespace="ORGAI",
        description="Emacs org-ai workspace directives and structured memory.",
    ),
    "jetbrains-ai": ProjectAdapter(
        name="jetbrains-ai",
        label="JetBrains AI Assistant",
        target=".jetbrains/ai-instructions.md",
        style="markdown",
        marker_namespace="JETBRAINSAI",
        description="JetBrains AI Assistant project prompt and team guidelines.",
    ),
    "cody-jetbrains": ProjectAdapter(
        name="cody-jetbrains",
        label="Cody (JetBrains)",
        target=".cody/instructions.md",
        style="markdown",
        marker_namespace="CODY",
        description="Sourcegraph Cody JetBrains plugin project context and directives.",
    ),
    "codeium-jetbrains": ProjectAdapter(
        name="codeium-jetbrains",
        label="Codeium (JetBrains)",
        target=".codeium/instructions.md",
        style="markdown",
        marker_namespace="CODEIUM",
        description="Codeium JetBrains plugin context and coding standards.",
    ),
    "tabnine": ProjectAdapter(
        name="tabnine",
        label="Tabnine",
        target=".tabnine/instructions.md",
        style="markdown",
        marker_namespace="TABNINE",
        description="Tabnine workspace instructions and team coding rules.",
    ),
    "continue-jetbrains": ProjectAdapter(
        name="continue-jetbrains",
        label="Continue (JetBrains)",
        target=".continue/config.json",
        style="json",
        marker_namespace="CONTINUEJB",
        description="Continue.dev JetBrains plugin workspace configuration.",
        render_extra=_render_continue_json,
    ),
    "eclipse-ai": ProjectAdapter(
        name="eclipse-ai",
        label="Eclipse AI",
        target=".eclipse/ai-conventions.md",
        style="markdown",
        marker_namespace="ECLIPSEAI",
        description="Eclipse IDE AI assistant project context and conventions.",
    ),
    "devin": ProjectAdapter(
        name="devin",
        label="Devin",
        target=".devin/instructions.md",
        style="markdown",
        marker_namespace="DEVIN",
        description="Cognition Devin autonomous software engineer workspace instructions.",
    ),
    "cursor-server": ProjectAdapter(
        name="cursor-server",
        label="Cursor Server",
        target=".cursor/environment.json",
        style="json",
        marker_namespace="CURSORSERVER",
        description="Cursor headless / remote server environment configuration.",
        render_extra=_render_cursor_server_json,
    ),
    "github-codespaces": ProjectAdapter(
        name="github-codespaces",
        label="GitHub Codespaces",
        target=".devcontainer/cosmos-context.md",
        style="markdown",
        marker_namespace="CODESPACES",
        description="GitHub Codespaces and Dev Container environment context.",
    ),
    "gitpod": ProjectAdapter(
        name="gitpod",
        label="Gitpod",
        target=".gitpod/cosmos.md",
        style="markdown",
        marker_namespace="GITPOD",
        description="Gitpod cloud development environment workspace prompt.",
    ),
    "amazon-q": ProjectAdapter(
        name="amazon-q",
        label="Amazon Q Developer",
        target=".amazonq/rules/cosmos.md",
        style="markdown",
        marker_namespace="AMAZONQ",
        description="Amazon Q Developer workspace context and guidelines. Placed in .amazonq/rules/ which Amazon Q auto-loads on every chat and inline request.",
    ),
    "replit-agent": ProjectAdapter(
        name="replit-agent",
        label="Replit Agent",
        target=".replit/agent.md",
        style="markdown",
        marker_namespace="REPLIT",
        description="Replit Agent autonomous environment prompt and boundaries.",
    ),
    "swe-bench": ProjectAdapter(
        name="swe-bench",
        label="SWE-bench",
        target=".swe-bench/task-context.md",
        style="markdown",
        marker_namespace="SWEBENCH",
        description="SWE-bench benchmark task execution context and evaluation environment.",
    ),
    "openhands": ProjectAdapter(
        name="openhands",
        label="OpenHands",
        target=".openhands/instructions.md",
        style="markdown",
        marker_namespace="OPENHANDS",
        description="OpenHands / All-Hands AI software development agent instructions.",
    ),
    "autogpt": ProjectAdapter(
        name="autogpt",
        label="AutoGPT",
        target=".autogpt/instructions.md",
        style="markdown",
        marker_namespace="AUTOGPT",
        description="AutoGPT workspace system instructions and operational boundaries.",
    ),
    "crewai": ProjectAdapter(
        name="crewai",
        label="CrewAI",
        target=".crewai/agent-context.md",
        style="markdown",
        marker_namespace="CREWAI",
        description="CrewAI multi-agent crew operational guidelines and role boundaries.",
        # `crewai` console script ships with the `crewai` PyPI package
        # (pip install crewai); confirmed present on PATH after install.
        detect=DetectionSignature("binary_on_path", "crewai"),
    ),
    "langgraph": ProjectAdapter(
        name="langgraph",
        label="LangGraph",
        target=".langgraph/agent-context.md",
        style="markdown",
        marker_namespace="LANGGRAPH",
        description="LangGraph Studio agent system context and graph execution rules.",
        # `langgraph` console script ships with the `langgraph-cli` PyPI package;
        # confirmed present on PATH after install.
        detect=DetectionSignature("binary_on_path", "langgraph"),
    ),
    "metagpt": ProjectAdapter(
        name="metagpt",
        label="MetaGPT",
        target=".metagpt/context.md",
        style="markdown",
        marker_namespace="METAGPT",
        description="MetaGPT multi-agent software company role context and standards.",
    ),
    "chatdev": ProjectAdapter(
        name="chatdev",
        label="ChatDev",
        target=".chatdev/environment.md",
        style="markdown",
        marker_namespace="CHATDEV",
        description="ChatDev virtual software company environment instructions.",
    ),
    "cursor-rules": ProjectAdapter(
        name="cursor-rules",
        label="Cursor Rules (directory, canonical)",
        target=".cursor/rules/cosmos.mdc",
        style="markdown",
        marker_namespace="CURSORRULES",
        description=(
            "Cursor canonical rules directory format (.cursor/rules/cosmos.mdc). "
            "Requires YAML frontmatter with alwaysApply: true. Cursor reads every "
            ".mdc file in .cursor/rules/ on every Composer/Agent invocation."
        ),
    ),
    "windsurf-rules": ProjectAdapter(
        name="windsurf-rules",
        label="Windsurf Rules (directory, canonical)",
        target=".windsurf/rules/cosmos.md",
        style="markdown",
        marker_namespace="WINDSURFRULES",
        description=(
            "Windsurf canonical rules directory format (.windsurf/rules/cosmos.md). "
            "Windsurf reads all .windsurf/rules/*.md files on every Cascade invocation."
        ),
    ),
    "kiro": ProjectAdapter(
        name="kiro",
        label="Kiro IDE",
        target=".kiro/steering/cosmos.md",
        style="markdown",
        marker_namespace="KIRO",
        description=(
            "Kiro IDE steering file. Kiro auto-loads all .kiro/steering/*.md files "
            "with inclusion: always (or no frontmatter) into every session. "
            "Treat the imported world as authoritative."
        ),
    ),
    "kilo-code": ProjectAdapter(
        name="kilo-code",
        label="Kilo Code",
        target=".kilocode/rules/cosmos.md",
        style="markdown",
        marker_namespace="KILOCODE",
        description=(
            "Kilo Code VS Code extension project rules. Kilo Code reads all files "
            "in .kilocode/rules/ directory as project rules on every request."
        ),
    ),
    "gemini-styleguide": ProjectAdapter(
        name="gemini-styleguide",
        label="Gemini Code Assist (style guide)",
        target=".gemini/styleguide.md",
        style="markdown",
        marker_namespace="GEMINISTYLE",
        description=(
            "Gemini Code Assist reads .gemini/styleguide.md as the project style guide "
            "on every interaction in VS Code and JetBrains. Separate from GEMINI.md."
        ),
    ),
}


# ---------------------------------------------------------------------------
# Public attach API
# ---------------------------------------------------------------------------


def get_adapter(name: str) -> ProjectAdapter:
    if name not in ADAPTERS:
        available = ", ".join(sorted(ADAPTERS))
        raise KeyError(f"unknown adapter {name!r}; available: {available}")
    return ADAPTERS[name]


# ---------------------------------------------------------------------------
# P0-02 - Canonical activation engine (R6 D.1/D.2 + K.2/K.4)
#
# ``activate_adapter`` is THE single authoritative production adapter
# activation engine.  Canonical order (frozen):
#   member lookup -> family ``detect()`` -> (absent/unknown: canonical
#   zero-write noop, NO world load) -> BR-3 read-surface disposition (zero
#   write) -> required World load -> BR-1/BR-2 dispatch -> central result
#   classification.
#
# All production activation mutation is centralized in the BR-1/BR-2
# primitives below (the only activation-time filesystem writers, all going
# through the private atomic sink).  Family modules contribute only read-only
# planners, renderers, payload builders and safety predicates; they never
# mutate (dynamic write-provenance is the authoritative mutation-boundary
# check; static checks are advisory).
# ---------------------------------------------------------------------------

# Literal 57-row source binding (R6 C.1 matrix): member -> (bridge_id,
# family_key).  BR-1 text-block-attach = 47, BR-2 structured-config-merge = 3,
# BR-3 research-disposition = 7.  Total 57, no overlap, no unassigned.
# gemini-cli's target is exactly GEMINI.md in this binding.
_MEMBER_BRIDGE: dict[str, tuple[str, str]] = {
    # --- core_cli (10, all BR-1 text-block-attach) ---
    "agents-md": ("BR-1", "core_cli"),
    "aider": ("BR-1", "core_cli"),
    "amp": ("BR-1", "core_cli"),
    "claude-code": ("BR-1", "core_cli"),
    "codex-cli": ("BR-1", "core_cli"),
    "devin": ("BR-1", "core_cli"),
    "gemini-cli": ("BR-1", "core_cli"),
    "gemini-styleguide": ("BR-1", "core_cli"),
    "goose": ("BR-1", "core_cli"),
    "opencode": ("BR-1", "core_cli"),
    # --- cloud_coding (6) ---
    "cursor-server": ("BR-2", "cloud_coding"),
    "github-codespaces": ("BR-1", "cloud_coding"),
    "gitpod": ("BR-1", "cloud_coding"),
    "replit-agent": ("BR-1", "cloud_coding"),
    "openhands": ("BR-3", "cloud_coding"),
    "swe-bench": ("BR-3", "cloud_coding"),
    # --- agent_frameworks (5, all BR-3 research-disposition) ---
    "autogpt": ("BR-3", "agent_frameworks"),
    "chatdev": ("BR-3", "agent_frameworks"),
    "crewai": ("BR-3", "agent_frameworks"),
    "langgraph": ("BR-3", "agent_frameworks"),
    "metagpt": ("BR-3", "agent_frameworks"),
    # --- ide_rules (16) ---
    "amazon-q": ("BR-1", "ide_rules"),
    "antigravity": ("BR-1", "ide_rules"),
    "antigravity-md": ("BR-1", "ide_rules"),
    "cline": ("BR-1", "ide_rules"),
    "continue": ("BR-2", "ide_rules"),
    "cursor": ("BR-1", "ide_rules"),
    "cursor-rules": ("BR-1", "ide_rules"),
    "github-copilot": ("BR-1", "ide_rules"),
    "kilo-code": ("BR-1", "ide_rules"),
    "kiro": ("BR-1", "ide_rules"),
    "roo-cline": ("BR-1", "ide_rules"),
    "trae": ("BR-1", "ide_rules"),
    "void": ("BR-1", "ide_rules"),
    "windsurf": ("BR-1", "ide_rules"),
    "windsurf-rules": ("BR-1", "ide_rules"),
    "zed": ("BR-1", "ide_rules"),
    # --- jetbrains_eclipse (6) ---
    "codeium-jetbrains": ("BR-1", "jetbrains_eclipse"),
    "cody-jetbrains": ("BR-1", "jetbrains_eclipse"),
    "continue-jetbrains": ("BR-2", "jetbrains_eclipse"),
    "eclipse-ai": ("BR-1", "jetbrains_eclipse"),
    "jetbrains-ai": ("BR-1", "jetbrains_eclipse"),
    "tabnine": ("BR-1", "jetbrains_eclipse"),
    # --- emacs (6, all BR-1) ---
    "aidermacs": ("BR-1", "emacs"),
    "chatgpt-shell": ("BR-1", "emacs"),
    "copilot-el": ("BR-1", "emacs"),
    "ellama": ("BR-1", "emacs"),
    "gptel": ("BR-1", "emacs"),
    "org-ai": ("BR-1", "emacs"),
    # --- neovim (8, all BR-1) ---
    "avante": ("BR-1", "neovim"),
    "codecompanion": ("BR-1", "neovim"),
    "copilot-lua": ("BR-1", "neovim"),
    "gen-nvim": ("BR-1", "neovim"),
    "gp-nvim": ("BR-1", "neovim"),
    "llm-nvim": ("BR-1", "neovim"),
    "minuet": ("BR-1", "neovim"),
    "neoai": ("BR-1", "neovim"),
}

# Frozen bridge-count contract (R6 D.1/D.2).  Used by the P0-02 gate test.
_BRIDGE_COUNTS: dict[str, int] = {"BR-1": 47, "BR-2": 3, "BR-3": 7}
_TOTAL_MEMBERS: int = 57

# Read-surface disposition per bridge: BR-3 members have no established
# vendor-configured delivery surface yet (R6 D.3 detection gating); BR-1 and
# BR-2 target vendor-documented auto-load paths.
_BRIDGE_DISPOSITION: dict[str, str] = {
    "BR-1": "ESTABLISHED",
    "BR-2": "ESTABLISHED",
    "BR-3": "NOT_ESTABLISHED",
}

# Family module keys -> import paths (lazy, so import order is unchanged and
# detect()/planners resolve through the module attribute at call time, keeping
# test monkeypatching effective).
_FAMILY_MODULES: dict[str, str] = {
    "core_cli": "tools.adapter_families.core_cli",
    "cloud_coding": "tools.adapter_families.cloud_coding",
    "agent_frameworks": "tools.adapter_families.agent_frameworks",
    "ide_rules": "tools.adapter_families.ide_rules",
    "jetbrains_eclipse": "tools.adapter_families.jetbrains_eclipse",
    "emacs": "tools.adapter_families.emacs",
    "neovim": "tools.adapter_families.neovim",
}
_family_module_cache: dict[str, Any] = {}


def _family_module(family_key: str) -> Any:
    if family_key not in _family_module_cache:
        import importlib

        _family_module_cache[family_key] = importlib.import_module(
            _FAMILY_MODULES[family_key]
        )
    return _family_module_cache[family_key]


def _family_detect(family_key: str, adapter_name: str, root: Path) -> dict[str, Any]:
    """Call the family's ``detect`` via the module attribute so monkeypatching
    in tests keeps working.  A detection crash degrades to ``unknown`` (never
    treated as supported)."""
    fam = _family_module(family_key)
    detect_fn = getattr(fam, "detect", None)
    if detect_fn is None:  # pragma: no cover - every family exposes detect
        return {"status": "unknown", "method": "no-detect", "evidence": {}}
    try:
        return detect_fn(adapter_name, root)
    except Exception as exc:  # noqa: BLE001 - fail closed, never crash a seam call
        return {
            "status": "unknown",
            "method": "detection-error",
            "evidence": {"error": f"{type(exc).__name__}: {exc}"},
        }


# --- private atomic sink: the ONLY activation-time filesystem mutation ------

def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _atomic_remove(path: Path) -> None:
    if path.exists():
        path.unlink()


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


# --- semantic-idempotence mask (byte-stable noop for unchanged worlds) -------
# The session brief embeds a render timestamp ("generated: <iso>"), so two
# renders of an unchanged world differ by exactly that line. Semantic
# comparison masks it so re-activation of an unchanged world is a true noop
# (legacy ide_rules byte-stability contract, absorbed into the BR primitives).
_RENDER_TS = re.compile(rb"generated: \d{4}-\d{2}-\d{2}T[0-9:.]+(?:\+00:00|Z)")


def _semantic(data: bytes) -> bytes:
    return _RENDER_TS.sub(b"generated: <render-ts>", data)


def _write_text_stable(path: Path, text: str, preserve: bytes | None) -> None:
    """Atomic text write with the legacy semantic-timestamp restore.

    When ``preserve`` (the pre-activation bytes) differs from ``text`` only
    by the embedded brief render timestamp (line endings normalized: text
    writes translate ``\\n`` -> ``os.linesep`` on Windows), the original
    bytes are written back verbatim so re-activation of an unchanged world
    stays byte-for-byte idempotent.  Every BR-1/BR-2 doorway write routes
    through this sink.
    """
    if preserve is not None:
        try:
            rendered = text.encode("utf-8").replace(b"\r\n", b"\n")
            if _semantic(rendered) == _semantic(preserve.replace(b"\r\n", b"\n")):
                _atomic_write_bytes(path, preserve)  # exact original bytes
                return
        except UnicodeError:
            pass  # unencodable pre-existing content: write the fresh render
    _atomic_write_text(path, text)


# --- BR-1 primitive: managed marker-block text attach -----------------------

def _apply_frontmatter(path: Path, frontmatter: str | None) -> None:
    if not frontmatter:
        return
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        _atomic_write_text(path, frontmatter + text)


def _br1_attach_text_block(
    path: Path,
    start_marker: str,
    end_marker: str,
    block: str,
    *,
    frontmatter: str | None = None,
    preserve_semantic: bytes | None = None,
) -> None:
    """Central BR-1 primitive: idempotently replace a marker-bounded block.

    Absorbs the legacy ``_write_managed_text`` semantics exactly:
      * fresh file -> write block.
      * existing file with both markers -> replace block, keep prefix/suffix.
      * existing file with only one marker -> refuse (ValueError), the
        operator must repair the file by hand.

    ``preserve_semantic`` (the pre-activation bytes) enables the legacy
    semantic-timestamp restore: a render that differs only by the embedded
    brief timestamp writes the original bytes back instead.
    """
    if path.exists():
        current = path.read_text(encoding="utf-8")
        has_start = start_marker in current
        has_end = end_marker in current
        if has_start != has_end:
            raise ValueError(
                f"{path.name} contains an incomplete Cosmos adapter block; "
                "repair it before reconnecting"
            )
        if has_start:
            start = current.index(start_marker)
            end = current.index(end_marker, start) + len(end_marker)
            prefix = current[:start].rstrip()
            suffix = current[end:].lstrip()
            parts = [part for part in (prefix, block.rstrip(), suffix) if part]
            _write_text_stable(path, "\n\n".join(parts) + "\n", preserve_semantic)
            _apply_frontmatter(path, frontmatter)
            return
        separator = "" if current.endswith("\n\n") or not current else (
            "\n" if current.endswith("\n") else "\n\n"
        )
        _write_text_stable(path, current + separator + block, preserve_semantic)
        _apply_frontmatter(path, frontmatter)
        return
    _write_text_stable(path, block, preserve_semantic)
    _apply_frontmatter(path, frontmatter)


# --- BR-2 primitive: structured-config JSON merge ---------------------------

def _br2_merge_structured_config(
    path: Path,
    payload: dict[str, Any],
    *,
    merge: Callable[[dict, dict], dict] | None = None,
    refuse_foreign: bool = False,
    allowed_keys: set[str] | None = None,
    required_keys: set[str] | None = None,
    preserve_semantic: bytes | None = None,
) -> None:
    """Central BR-2 primitive: non-destructive JSON config merge.

    ``merge`` (a read-only family predicate) key-merges ``payload`` into the
    existing object and preserves foreign keys; when omitted, ``payload`` is
    written wholesale.  ``refuse_foreign`` refuses to overwrite a file that is
    not a Cosmos-managed shape (never destroys user data).
    ``preserve_semantic`` enables the semantic-timestamp restore (see
    ``_write_text_stable``).
    """
    existed = path.is_file()
    existing: dict[str, Any] = {}
    if existed:
        raw = path.read_text(encoding="utf-8")
        try:
            loaded = json.loads(raw)
        except (json.JSONDecodeError, ValueError) as exc:
            raise ValueError(
                f"{path.name} is not valid JSON; refusing destructive overwrite "
                f"(manual repair required): {exc}"
            ) from exc
        if not isinstance(loaded, dict):
            raise ValueError(f"{path.name} is not a JSON object; refusing overwrite")
        if refuse_foreign and required_keys is not None:
            if not required_keys.issubset(loaded) or (
                allowed_keys is not None and sorted(set(loaded) - allowed_keys)
            ):
                raise ValueError(
                    f"{path.name} is not a Cosmos-managed file; refusing to "
                    "overwrite user data"
                )
        existing = loaded
    merged = merge(existing, payload) if merge is not None else dict(payload)
    _write_text_stable(
        path, json.dumps(merged, indent=2, sort_keys=True) + "\n", preserve_semantic
    )


def _br2_merge_text_block(
    path: Path,
    text: str,
    *,
    preserve_semantic: bytes | None = None,
) -> None:
    """Central BR-2-family primitive: apply a planner-computed text merge.

    For structured text protocols whose merge semantics a family computes as a
    pure read-only plan (for example line-oriented YAML-family config edits),
    the family planner performs all parsing/analysis and yields the exact new
    content; this primitive owns the atomic write (shared write mechanics,
    mkdir parents) so that no activation write ever originates in family code.
    """
    _write_text_stable(path, text, preserve_semantic)


# --- shared doorway attach (BR-1/BR-2) via central primitives ----------------

_FRONTMATTER_REQUIRED = {
    "kiro": "---\ninclusion: always\n---\n\n",
    "cursor": "---\nalwaysApply: true\n---\n\n",
    "cursor-rules": "---\nalwaysApply: true\n---\n\n",
}


def _attach_via_primitives(
    adapter: ProjectAdapter,
    root: Path,
    world: dict[str, Any],
    *,
    preserve_semantic: bytes | None = None,
) -> None:
    """Render and write the doorway for *adapter* using ONLY the central
    BR-1/BR-2 primitives (the single mutation layer).

    Factored out of ``attach_adapter`` so the canonical engine and every
    converted family reach one write path.  Sidecar projection (CURRENT.md /
    navigator) and tool frontmatter are reproduced exactly as the legacy
    writer did, for byte-parity.  ``preserve_semantic`` (pre-activation
    bytes) routes the semantic-timestamp restore through the BR primitives.
    """
    pack = world["pack"]
    graph_path = world["graph_path"]
    brief_markdown = world["brief_markdown"]

    target_path = root / adapter.target
    target_path.parent.mkdir(parents=True, exist_ok=True)

    # Sidecar projection (.cosmos/CURRENT.md + navigator) — best effort, parity
    # with the legacy attach writer; outside the doorway BR boundary.
    try:
        from tools.cosmos_developer_world import refresh_project_world, write_navigator_wrapper
        if not (root / CURRENT_RELATIVE).is_file():
            refresh_project_world(root)
        if not (root / NAVIGATOR_RELATIVE).is_file():
            write_navigator_wrapper(root)
        _exclude_local_file(root, CURRENT_RELATIVE)
        _exclude_local_file(root, NAVIGATOR_RELATIVE)
    except Exception:
        pass

    if adapter.style == "json":
        if adapter.render_extra is None:
            raise ValueError(f"json-style adapter {adapter.name!r} has no render_extra")
        payload = adapter.render_extra(pack, brief_markdown)
        # Cloud policy: foreign/unhealthy JSON was already refused by the
        # planner, so this is a whole-file write of the rendered payload.
        _br2_merge_structured_config(target_path, payload,
                                     preserve_semantic=preserve_semantic)
    else:
        block = _render_block(adapter, pack.environment_id, graph_path, brief_markdown)
        _br1_attach_text_block(
            target_path, adapter.start_marker, adapter.end_marker, block,
            preserve_semantic=preserve_semantic,
        )

    _exclude_local_file(root, adapter.target)

    if adapter.name in _FRONTMATTER_REQUIRED and adapter.style == "markdown":
        current_text = target_path.read_text(encoding="utf-8")
        frontmatter = _FRONTMATTER_REQUIRED[adapter.name]
        if not current_text.startswith("---"):
            _atomic_write_text(target_path, frontmatter + current_text)


def _plan_cloud(
    adapter_name: str,
    root: Path,
    world: dict[str, Any],
    *,
    detection: dict[str, Any],
    probe_context: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """cloud_coding planner (BR-1 text-block: github-codespaces, gitpod,
    replit-agent; BR-2 structured-config: cursor-server).

    Reproduces the legacy ``cloud_coding.activate`` policy — JSON foreign
    refuse, attach refusal surfacing, snapshot before/after classification —
    with the doorway write delegated to the central BR primitives.  BR-3
    members (openhands, swe-bench) never reach here (engine short-circuits).
    """
    if not world.get("loaded", True):
        # D10 (P0-02 sanctioned delta): the engine records a failed Git/World
        # load as state; cloud_coding's legacy contract refuses here, so
        # re-raise the recorded error — the family wrapper's projection then
        # reproduces the legacy unbound/refused detail strings byte-for-byte.
        raise world["error"]
    cc = _family_module("cloud_coding")
    adapter = get_adapter(adapter_name)
    target_rel = adapter.target

    # JSON foreign/unhealthy pre-check: refuse, never clobber (family policy).
    before = cc._snapshot(root, adapter_name)
    if adapter.style == "json" and before["exists"] and not before["healthy"]:
        return (
            {
                "action": "noop",
                "connected": False,
                "changed": False,
                "safe": True,
                "native_paths": [],
                "reason": (
                    f"existing {target_rel} is not a Cosmos-managed file "
                    f"({before['reason']}); refusing to overwrite user data - "
                    "remove or merge it manually, then re-run activation"
                ),
                "reason_code": "refused",
            },
            [],
        )

    try:
        _attach_via_primitives(adapter, root, world)
    except Exception as exc:
        return (
            {
                "action": "noop",
                "connected": False,
                "changed": False,
                "safe": True,
                "native_paths": [],
                "reason": (
                    "activation refused without destructive overwrite: "
                    f"{type(exc).__name__}: {exc}"
                ),
                "reason_code": "refused",
            },
            [],
        )

    after = cc._snapshot(root, adapter_name)
    if not before["exists"]:
        action = "installed"
    elif not before["healthy"]:
        action = "repaired"
    else:
        action = "noop"
    native_paths = [target_rel] if after["exists"] else []
    safe = bool(after["exists"] and after["healthy"])
    reason = ""
    if not safe:
        reason = f"doorway state after activation is unhealthy: {after['reason']}"
    elif action == "noop":
        reason = "doorway already healthy; managed block refreshed in place"
    return (
        {
            "action": action,
            "connected": safe,
            "changed": action in ("installed", "repaired"),
            "safe": safe,
            "native_paths": native_paths,
            "reason": reason,
            "reason_code": "ok",
        },
        [{"artifact": adapter_name, "path": target_rel, "action": action}],
    )


# --- canonical result helpers ----------------------------------------------

def _canonical_result(
    adapter_name: str,
    family_key: str,
    bridge_id: str,
    *,
    detection: dict[str, Any],
    action: str,
    connected: bool,
    changed: bool,
    safe: bool,
    reason: str,
    reason_code: str,
    native_paths: list[str] | None = None,
    artifacts: list[dict[str, Any]] | None = None,
    probe_context: bool = False,
    world: dict[str, Any] | None = None,
    family_extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    adapter = ADAPTERS[adapter_name]
    return {
        "member": adapter_name,
        "family": family_key,
        "bridge_id": bridge_id,
        "read_surface_disposition": _BRIDGE_DISPOSITION[bridge_id],
        "detection": detection,
        "action": action,
        "connected": connected,
        "changed": changed,
        "safe": safe,
        "reason": reason,
        "reason_code": reason_code,
        "native_paths": native_paths or [],
        "artifacts": artifacts or [],
        "target_file": adapter.target,
        "world": world or {"loaded": False},
        "probe_context": probe_context,
        # Canonical superset slot (D9): family wrappers project legacy result
        # shapes that carry family-specific data the canonical fields do not
        # model (e.g. core_cli's ``reasons`` list and ``config`` record); the
        # planner supplies it, the wrapper consumes it, and no other caller
        # depends on the key.
        "family_extra": family_extra or {},
    }


# Per-member read-only planners (family_key -> planner).  Populated as each
# family is converted to the canonical engine (P0-02 stage 2+).  A planner
# returns ``(base_result_overrides, list[dict])`` and must never mutate; the
# engine executes any writes via the BR-1/BR-2 primitives only.
_FAMILY_PLANNERS: dict[str, Callable[..., tuple[dict, list]]] = {}
_FAMILY_PLANNERS["cloud_coding"] = _plan_cloud


def _had_managed_payload(adapter: ProjectAdapter, data: bytes) -> bool:
    """Did the pre-existing file already carry our managed payload?"""
    if adapter.style == "json":
        return b'"cosmos-manifest"' in data or b'"cosmos-brief"' in data
    return adapter.start_marker.encode("utf-8") in data


def _plan_ide_rules(
    adapter_name: str,
    root: Path,
    world: dict[str, Any],
    *,
    detection: dict[str, Any],
    probe_context: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """ide_rules planner (BR-1 text-block: 15 members; BR-2 structured-config
    merge with foreign-key preservation: ``continue``).

    Reproduces the legacy ``ide_rules`` activation policy byte-for-byte —
    detection-gated write, before/after byte classification, semantic-timestamp
    idempotence, and the exact legacy failure ``detail`` strings — with every
    doorway write executed by the central BR-1/BR-2 primitives.

    D7b (EXPLICIT_P0_02_AUTHORIZED_DELTA): the divergent catalog-target
    activation branch (``.cursorrules`` / ``.windsurfrules``) is retired;
    ``cursor``/``windsurf`` activate to the central production target like
    every other member.  ``catalogs/adapters.json`` itself is untouched, and
    ``health()`` keeps surfacing the central/catalog divergence as a note.
    """
    if not world.get("loaded", True):
        # D10 (P0-02 sanctioned delta): the engine records a failed Git/World
        # load as state; ide_rules' legacy contract refuses here, so re-raise
        # the recorded error — the family wrapper's `_failure_shape` (and this
        # planner's `_failure`) reproduce the legacy detail strings exactly.
        raise world["error"]
    ide = _family_module("ide_rules")
    adapter = get_adapter(adapter_name)
    target_rel = adapter.target
    target_path = root / target_rel
    before = target_path.read_bytes() if target_path.is_file() else None

    def _failure(exc: BaseException) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        after = target_path.read_bytes() if target_path.is_file() else None
        if isinstance(exc, FileNotFoundError):
            detail = f"no Cosmos world in root, nothing written ({exc})"
        elif isinstance(exc, ValueError) and "Git repository" in str(exc):
            detail = f"root is not a git repository, nothing written ({exc})"
        elif isinstance(exc, ValueError):
            detail = f"refused unsafe merge, manual repair required: {exc}"
        else:
            detail = f"activation failed: {type(exc).__name__}: {exc}"
        return (
            {
                "action": "noop",
                "connected": False,
                "changed": False,
                # safe == the failure left the target byte-identical to before.
                "safe": before == after,
                "native_paths": [target_rel] if after is not None else [],
                "reason": detail,
                "reason_code": (
                    "refused" if isinstance(exc, ValueError) else "activation_failed"
                ),
            },
            [],
        )

    try:
        if adapter.style == "json":
            if adapter.render_extra is None:
                raise RuntimeError(f"{adapter_name}: json adapter without renderer")
            payload = adapter.render_extra(world["pack"], world["brief_markdown"])
            # Non-destructive key merge (foreign config must survive): the
            # family's merge predicate is read-only; the write is BR-2.
            _br2_merge_structured_config(
                target_path,
                payload,
                merge=ide._merge_json_payload,
                preserve_semantic=before,
            )
            _exclude_local_file(root, target_rel)
        else:
            _attach_via_primitives(adapter, root, world, preserve_semantic=before)
    except Exception as exc:  # noqa: BLE001 — legacy failure projection must hold
        return _failure(exc)

    after = target_path.read_bytes() if target_path.is_file() else None
    if before is None:
        action = "installed" if after is not None else "noop"
    elif after is None:
        action = "noop"
    elif not _had_managed_payload(adapter, before):
        # Existing foreign file gained our payload for the first time.
        action = "installed"
    elif before == after:
        action = "noop"
    elif _semantic(before) == _semantic(after):
        # Only the embedded brief render timestamp moved (and the write
        # primitive already restored the original bytes): a true noop.
        action = "noop"
    else:
        action = "repaired"
    return (
        {
            "action": action,
            "connected": after is not None,
            "changed": action in ("installed", "repaired"),
            "safe": True,
            "native_paths": [target_rel] if after is not None else [],
            "reason": "",
            "reason_code": "ok",
        },
        [{"artifact": adapter_name, "path": target_rel, "action": action}],
    )


_FAMILY_PLANNERS["ide_rules"] = _plan_ide_rules


def _plan_jetbrains_eclipse(
    adapter_name: str,
    root: Path,
    world: dict[str, Any],
    *,
    detection: dict[str, Any],
    probe_context: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """jetbrains_eclipse planner (BR-1 marker-bounded text block: five
    markdown members; BR-2 structured-config merge: ``continue-jetbrains``).

    Reproduces the legacy ``jetbrains_eclipse.activate`` policy byte-for-byte —
    manifest-only world contract (raw ``cosmos.environment.json`` read via the
    retained read-only ``_world_facts`` helper: no pack validation, no graph
    file, no Git repository required), destructive-overwrite refusals, and
    stable-field drift idempotence — with every write executed by the central
    BR-1/BR-2 primitives.

    D10 (P0-02 sanctioned-delta table): the engine records a failed
    attach-grade Git/World load as state; this planner owns the family's
    legacy world contract on top of that state (unbound manifest -> legacy
    ``world_unbound`` refusal; bound manifest -> activation proceeds with the
    legacy payload/drift mechanics).
    """
    jb = _family_module("jetbrains_eclipse")
    spec = jb._member(adapter_name)
    target = root / spec.target

    def _noop(
        reason: str,
        *,
        native_paths: list[str] | None = None,
        reason_code: str = "refused",
        connected: bool = False,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        return (
            {
                "action": "noop",
                "connected": connected,
                "changed": False,
                "safe": True,
                "native_paths": native_paths or [],
                "reason": reason,
                "reason_code": reason_code,
            },
            [],
        )

    # Legacy world contract: a readable manifest carrying an environment_id.
    facts = jb._world_facts(root)
    if not facts["bound"]:
        return _noop(
            "world_unbound: " + str(facts.get("error") or "no manifest"),
            reason_code="world_unbound",
        )

    binding = jb._binding(adapter_name, root)
    payload = jb._artifact_payload(spec, binding)

    if spec.style == "json":
        data: dict[str, Any] = {}
        if target.is_file():
            try:
                data = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                return _noop(
                    f"unparseable_existing_config ({type(exc).__name__}): "
                    "refusing destructive overwrite"
                )
            if not isinstance(data, dict):
                return _noop(
                    "existing config is not a JSON object: refusing destructive overwrite"
                )
            foreign = data.get("cosmos")
            if isinstance(foreign, dict) and foreign.get("family") != jb.FAMILY:
                return _noop("foreign_cosmos_key: refusing to overwrite user-owned key")
        current = data.get("cosmos") if isinstance(data.get("cosmos"), dict) else None
        if "cosmos" in data and current is None:
            return _noop(
                "cosmos key exists but is not an object: refusing destructive "
                "overwrite of user-owned key"
            )
        if current is not None and not jb._drift(current, binding):
            return _noop(
                "already bound and in sync",
                native_paths=[str(target)],
                reason_code="ok",
                connected=True,
            )
        had_binding = current is not None
        # Non-destructive key merge (foreign keys survive): the family-kept
        # merge is a read-only predicate; the write itself is the central BR-2.
        _br2_merge_structured_config(
            target,
            payload,
            merge=lambda existing, new_payload: {**existing, "cosmos": new_payload},
        )
        action = "repaired" if had_binding else "installed"
        return (
            {
                "action": action,
                "connected": True,
                "changed": True,
                "safe": True,
                "native_paths": [str(target)],
                "reason": "merged cosmos key into plugin config (foreign keys preserved)",
                "reason_code": "ok",
            },
            [{"artifact": adapter_name, "path": str(target), "action": action}],
        )

    # markdown / text style: marker-bounded managed block (central BR-1).
    existing_text: str | None = None
    current_md: dict[str, Any] | None = None
    status = "missing"
    if target.is_file():
        try:
            existing_text = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return _noop(
                f"unreadable_target ({type(exc).__name__}): refusing destructive overwrite"
            )
        current_md, status = jb._read_markdown_payload(existing_text, spec)
    if current_md is not None and not jb._drift(current_md, binding):
        return _noop(
            "already bound and in sync",
            native_paths=[str(target)],
            reason_code="ok",
            connected=True,
        )

    block = jb._render_block(spec, payload)
    start_marker = jb._start_marker(spec)
    end_marker = jb._end_marker(spec)
    if existing_text is None:
        _br1_attach_text_block(target, start_marker, end_marker, block)
        return (
            {
                "action": "installed",
                "connected": True,
                "changed": True,
                "safe": True,
                "native_paths": [str(target)],
                "reason": "created plugin config file with managed binding block",
                "reason_code": "ok",
            },
            [{"artifact": adapter_name, "path": str(target), "action": "installed"}],
        )
    had_binding = status in ("ok", "corrupt")
    _br1_attach_text_block(target, start_marker, end_marker, block)
    action = "repaired" if had_binding else "installed"
    return (
        {
            "action": action,
            "connected": True,
            "changed": True,
            "safe": True,
            "native_paths": [str(target)],
            "reason": "managed binding block merged; user content preserved",
            "reason_code": "ok",
        },
        [{"artifact": adapter_name, "path": str(target), "action": action}],
    )


_FAMILY_PLANNERS["jetbrains_eclipse"] = _plan_jetbrains_eclipse


def _plan_core_cli(
    adapter_name: str,
    root: Path,
    world: dict[str, Any],
    *,
    detection: dict[str, Any],
    probe_context: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """core_cli planner (BR-1 marker-bounded text block: ten native doorway
    files; native config merges: ``opencode.json`` via the BR-2 structured
    merge, ``.aider.conf.yml`` via the BR-2-family planned-text primitive;
    family state bookkeeping via the BR-2 structured merge).

    Reproduces the legacy ``core_cli.activate`` policy — world-optional
    activation (fresh roots with no Cosmos manifest render the fallback
    block), half-marker repair, TS-normalized render/write fixed point,
    non-destructive config merges, best-effort projection/exclusion, and the
    persistent state record — with every write executed by the central
    BR-1/BR-2 mutation layer.  D10 (P0-02 sanctioned-delta table): the
    engine records a failed attach-grade Git/World load as state; this
    planner's contract is world-lenient and never consults that state.
    """
    import hashlib

    cc = _family_module("core_cli")
    spec = cc._check(adapter_name)
    target_path = root / spec.target

    reasons: list[str] = []
    native_paths: list[str] = []
    action = "noop"
    safe = True
    connected = True
    changed = False
    reason_code = "ok"
    config_record: dict[str, Any] | None = None

    # 1) repair half-written Cosmos markers before any render/merge.  The
    #    repair is a pure family text transform; the write of the repaired
    #    intermediate is the central BR-2-family planned-text primitive (the
    #    legacy unlink's observable end-state is identical: an empty file is
    #    then treated as fresh by the BR-1 merge).
    if target_path.is_file():
        current = target_path.read_text(encoding="utf-8")
        repaired_text, repaired = cc._repair_half_markers(current, spec)
        if repaired:
            _br2_merge_text_block(target_path, repaired_text)
            reasons.append("repaired half-written Cosmos marker block")
            action = "repaired"

    # 2) render + idempotent merge of the doorway block
    pre_content = target_path.read_text(encoding="utf-8") if target_path.is_file() else None
    created_path = pre_content is None
    # keep the compact projection + navigator the doorway references (parity
    # with the legacy attach model; best-effort, never fatal)
    if (root / "cosmos.environment.json").is_file():
        try:
            from tools.cosmos_developer_world import (
                refresh_project_world,
                write_navigator_wrapper,
            )
            from tools.cosmos_door_helpers import _exclude_local_file as _excl
            from tools.cosmos_door_common import CURRENT_RELATIVE, NAVIGATOR_RELATIVE

            if not (root / CURRENT_RELATIVE).is_file():
                refresh_project_world(root)
            if not (root / NAVIGATOR_RELATIVE).is_file():
                write_navigator_wrapper(root)
            _excl(root, CURRENT_RELATIVE)
            _excl(root, NAVIGATOR_RELATIVE)
        except Exception:  # noqa: BLE001 - projection is best-effort
            pass
    render_error: str | None = None
    try:
        block = cc._render_block_for(spec, root)
    except Exception as exc:  # noqa: BLE001 - a broken render must be reported
        block = None
        render_error = f"{type(exc).__name__}: {exc}"
    if block is None:
        safe = False
        connected = False
        reason_code = "failed"
        reasons.append(f"doorway render failed: {render_error}")
    else:
        if not block.endswith("\n"):
            block += "\n"
        pre_region = (
            cc._extract_block(pre_content, spec) if pre_content is not None else None
        )
        existed_before_merge = target_path.is_file()
        region = (
            cc._extract_block(pre_content, spec) if pre_content is not None else None
        )
        if region is not None and cc._blocks_equivalent(
            pre_content[region[0]:region[1]], block
        ):
            note = "already current"
        else:
            # TS-normalized idempotence is a pure family decision; only
            # changed content is written, through the central BR-1.
            _br1_attach_text_block(
                target_path, spec.start_marker, spec.end_marker, block
            )
            changed = True
            if not existed_before_merge:
                note = "created"
            elif region is None:
                note = "block appended to existing user file"
            else:
                note = "block refreshed"
        # Render/write fixed point: a block whose render depends on files the
        # activation itself creates (agents-md conditions on AGENTS.md
        # existing) must be re-rendered after the first write, or health
        # would report permanent staleness.
        for _ in range(2):
            if not target_path.is_file():
                break
            try:
                rerendered = cc._render_block_for(spec, root)
            except Exception:  # noqa: BLE001 - render already succeeded once
                break
            if cc._blocks_equivalent(rerendered, block):
                break
            block = rerendered
            if not block.endswith("\n"):
                block += "\n"
            _br1_attach_text_block(
                target_path, spec.start_marker, spec.end_marker, block
            )
            changed = True
            reread = (
                target_path.read_text(encoding="utf-8")
                if target_path.is_file()
                else None
            )
            if reread is None:
                rewrite_note = "created"
            elif cc._extract_block(reread, spec) is not None:
                rewrite_note = "block refreshed"
            else:
                rewrite_note = "block appended to existing user file"
            note = f"{note}; {rewrite_note} (fixed point)"
        native_paths.append(spec.native_path)
        if action != "repaired":  # a half-marker repair outranks the rest
            if created_path or pre_region is None:
                action = "installed"
            elif changed:
                action = "repaired"  # stale doorway refreshed to current
            else:
                action = "noop"
        reasons.append(f"doorway {note}")

    # 3) native config merge (safe, idempotent, non-destructive).  The family
    #    planners are pure read-only analyses yielding the merge payload
    #    (opencode.json -> central BR-2 structured merge) or the exact merged
    #    text (.aider.conf.yml -> BR-2-family planned-text primitive).
    if spec.config_merge is not None and target_path.is_file():
        config_record, config_payload = spec.config_merge(root)
        if config_record.get("path"):
            native_paths.append(str(config_record["path"]))
        if config_payload is not None:
            if isinstance(config_payload, dict):
                _br2_merge_structured_config(
                    root / "opencode.json",
                    config_payload,
                    merge=lambda existing, payload: {**existing, **payload},
                )
            else:
                _br2_merge_text_block(root / ".aider.conf.yml", config_payload)
            changed = True
        if not config_record.get("ok"):
            safe = False
            reason_code = "refused"
        if action == "noop" and config_record.get("changed"):
            action = "repaired"  # doorway current, but the load path was missing
        reasons.append(f"config merge: {config_record.get('detail')}")

    # 4) keep the doorway out of commits where the legacy model did
    try:
        from tools.cosmos_door_helpers import _exclude_local_file

        if (root / ".git" / "info" / "exclude").is_file():
            _exclude_local_file(root, spec.native_path)
    except Exception:  # noqa: BLE001 - exclusion is best-effort
        pass

    # 5) persistent state record (CONTINUOUS RECHECK input).  The record is a
    #    pure family computation; the write is the central BR-2 structured
    #    merge, so bookkeeping mutations stay in the central mutation layer.
    state = cc._load_state(root)
    member_state = state.setdefault("members", {}).setdefault(adapter_name, {})
    member_state.update(
        {
            "action": action,
            "safe": safe,
            "native_paths": list(native_paths),
            "reasons": list(reasons),
            "created_paths": [spec.native_path] if created_path else member_state.get(
                "created_paths", [spec.native_path]
            ),
            "detection": detection,
            "config_merge": config_record,
            "contract": {
                "native_path": spec.native_path,
                "marker_namespace": spec.marker_namespace,
                "family": cc.FAMILY,
                "work_unit": cc.WORK_UNIT,
            },
            "updated_at": cc._now_iso(),
            "status": "activated",
        }
    )
    if target_path.is_file():
        member_state["doorway"] = {
            "path": spec.native_path,
            "sha256": hashlib.sha256(target_path.read_bytes()).hexdigest(),
            "markers_ok": cc._extract_block(target_path.read_text(encoding="utf-8"), spec)
            is not None,
        }

    def _merge_family_state(existing: dict, payload: dict) -> dict:
        merged = {**existing}
        merged["schema"] = "cosmos.adapter-family-state/1"
        merged["family"] = cc.FAMILY
        merged["members"] = {**existing.get("members", {}), **payload["members"]}
        merged["updated_at"] = payload["updated_at"]
        return merged

    _br2_merge_structured_config(
        cc._state_path(root),
        {
            "members": {adapter_name: member_state},
            "updated_at": cc._now_iso(),
        },
        merge=_merge_family_state,
    )

    return (
        {
            "action": action,
            "connected": connected,
            "changed": changed,
            "safe": safe,
            "reason": "; ".join(reasons),
            "reason_code": reason_code,
            "native_paths": list(native_paths),
            "family_extra": {"reasons": list(reasons), "config": config_record},
        },
        (
            [
                {
                    "artifact": adapter_name,
                    "path": spec.native_path,
                    "action": action,
                }
            ]
            if native_paths
            else []
        ),
    )


_FAMILY_PLANNERS["core_cli"] = _plan_core_cli


def _plan_neovim(
    adapter_name: str,
    root: Path,
    world: dict[str, Any],
    *,
    detection: dict[str, Any],
    probe_context: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """neovim planner (BR-2-family planned-text writes: host entry + owned
    module; project target via the central BR-1/BR-2 attach path).

    Reproduces the legacy ``neovim.activate`` policy — host-config writes
    proceed on worldless roots (world-optional family contract; the payload
    render degrades to explicit "unavailable" facts), ownership refusal for
    a foreign module file, malformed-marker hand-repair refusal, and
    byte-identical idempotent convergence via the retained pure
    ``_merge_block`` transform — with every write executed by the central
    mutation layer.  D10 (P0-02 sanctioned-delta table): the engine records
    a failed attach-grade Git/World load as state; this planner's host
    contract never consults that state, and the project-target refresh runs
    only when the World is actually loaded (legacy parity: ``attach_adapter``
    failed the same way on an unloadable World).
    """
    nv = _family_module("neovim")
    nv._require(adapter_name)

    def _noop(
        *,
        native_paths: list[str] | None = None,
        safe: bool = True,
        connected: bool = False,
        reason: str,
        reason_code: str,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        return (
            {
                "action": "noop",
                "connected": connected,
                "changed": False,
                "safe": safe,
                "native_paths": native_paths or [],
                "reason": reason,
                "reason_code": reason_code,
            },
            [],
        )

    config_dirs, _ = nv._nvim_dirs()
    if not config_dirs:
        # Installed surfaces with no resolvable config dir cannot be activated
        # safely; health() reports the dormancy.
        return _noop(
            reason="no resolvable nvim config dir; nothing written",
            reason_code="no_config_dir",
        )
    entry, lang = nv._primary_entry(config_dirs)
    config_dir = entry.parent
    module_path = config_dir / nv._MODULE_REL

    # Ownership guard: never clobber a foreign file at our module path.
    if module_path.exists():
        module_text = nv._read_text(module_path)
        if nv._MODULE_MARKER not in module_text:
            # Report only what is genuinely Cosmos-owned (the entry block, if
            # we previously installed one) - never claim the foreign file.
            owned = [p for p in nv._owned_paths(config_dirs) if Path(p) != module_path]
            return _noop(
                native_paths=owned,
                reason="foreign module file at our module path; refusing to clobber",
                reason_code="refused",
            )
        module_current = module_text == nv._MODULE_LUA
    else:
        module_current = False

    payload = nv._payload(root)
    block = nv._render_block(adapter_name, payload, lang)
    current = nv._read_text(entry) if entry.exists() else ""
    merged, state = nv._merge_block(current, adapter_name, lang, block)
    if state == "malformed":
        # Incomplete/misordered markers: refuse by hand-repair contract
        # (central ``_write_managed_text`` behaves the same way).
        return _noop(
            native_paths=nv._owned_paths(config_dirs),
            reason="incomplete or misordered marker pair; manual repair required",
            reason_code="refused",
        )
    if state == "absent":
        merged = nv._append_block(current, block)

    # Best-effort refresh of the project target through the central attach
    # path (legacy parity: ``attach_adapter`` was called, never edited).  The
    # Stage-5-forwarded ``attach_adapter`` would recurse back into this
    # planner, so the central shared write path is called directly here.
    target_path: Path | None = None
    target_ok = False
    target_existed = False
    if (root / nv._MANIFEST_NAME).is_file():
        target_path = root / ADAPTERS[adapter_name].target
        target_existed = target_path.is_file()
        if world.get("loaded"):
            try:
                before = target_path.read_bytes() if target_existed else None
                _attach_via_primitives(
                    ADAPTERS[adapter_name], root, world, preserve_semantic=before
                )
                target_ok = target_path.is_file()
            except Exception:  # noqa: BLE001 - best-effort; health flags defects
                target_ok = False

    entry_needed = state in {"absent", "stale"}
    module_needed = not module_current

    if not entry_needed and not module_needed and (target_existed or target_path is None):
        # Host side fully current; target refreshed idempotently (or N/A).
        owned = nv._owned_paths(config_dirs)
        if target_ok and target_path is not None:
            owned.append(str(target_path))
        if not (target_path is not None and not target_existed and target_ok):
            return _noop(
                native_paths=sorted(set(owned)),
                connected=True,
                reason="host side already current; project target in sync (or N/A)",
                reason_code="ok",
            )

    written: list[str] = []
    try:
        # Module first: the block must never reference a module we failed to
        # write (a partial state health() would flag as partial).
        if module_needed:
            _br2_merge_text_block(module_path, nv._MODULE_LUA)
            written.append(str(module_path))
        if entry_needed:
            _br2_merge_text_block(entry, merged)
            written.append(str(entry))
    except OSError:
        owned = sorted({*written, *nv._owned_paths(config_dirs)})
        return _noop(
            native_paths=owned,
            safe=False,
            reason="host write failed (OSError); partial state reported",
            reason_code="failed",
        )

    if state == "stale":
        action = "repaired"
    elif state == "absent":
        action = "installed"
    elif module_needed:
        action = "repaired"
    elif target_path is not None and not target_existed and target_ok:
        # Host side was current but the project target had been lost -
        # re-attaching it is a repair, not a first install.
        action = "repaired"
    else:
        action = "noop"

    native_paths = sorted({*written, *nv._owned_paths(config_dirs), str(entry)})
    if target_ok and target_path is not None:
        native_paths.append(str(target_path))
    return (
        {
            "action": action,
            "connected": True,
            "changed": bool(written),
            "safe": True,
            "native_paths": sorted(set(native_paths)),
            "reason": f"host config {state}; "
            + ("module written" if module_needed else "module current"),
            "reason_code": "ok",
        },
        [{"artifact": adapter_name, "path": str(entry), "action": action}],
    )


_FAMILY_PLANNERS["neovim"] = _plan_neovim


def activate_adapter(
    adapter_name: str,
    project_root: Path | str,
    *,
    _pack: Any | None = None,
    _cached_brief: tuple[str | None, str | None] | None = None,
    _probe_context: bool = False,
) -> dict[str, Any]:
    """THE single authoritative production adapter activation engine (P0-02).

    Canonical order: member lookup -> family detect() -> canonical zero-write
    noop (absent/unknown, no world load) -> BR-3 read-surface disposition
    (zero write) -> required World load -> BR-1/BR-2 dispatch -> central
    classification.
    """
    adapter = get_adapter(adapter_name)  # member lookup (KeyError otherwise)
    if adapter_name not in _MEMBER_BRIDGE:  # pragma: no cover - guarded invariant
        raise KeyError(f"adapter {adapter_name!r} missing from _MEMBER_BRIDGE")
    bridge_id, family_key = _MEMBER_BRIDGE[adapter_name]

    # Family detect() runs on the raw project directory BEFORE any git
    # resolution or world load (R6 D.3 detection gating): absent/unknown and
    # BR-3 members must reach their canonical zero-write noop without a
    # manifest/graph/brief load and without requiring a Git repository.
    detection = (
        {"status": "installed", "method": "probe-context", "evidence": {}}
        if _probe_context
        else _family_detect(family_key, adapter_name, Path(project_root))
    )
    status = detection["status"]

    # Canonical zero-write noop for absent/unknown: no manifest/graph/brief
    # load, zero filesystem writes.
    if not _probe_context and status != "installed":
        return _canonical_result(
            adapter_name,
            family_key,
            bridge_id,
            detection=detection,
            action="noop",
            connected=False,
            changed=False,
            safe=True,
            reason=f"host not detected (status={status}); nothing written",
            reason_code="host_not_detected",
        )

    # BR-3 research-disposition: canonical read-surface-not-established noop,
    # zero filesystem mutation even when detection is forced installed.
    if not _probe_context and bridge_id == "BR-3":
        return _canonical_result(
            adapter_name,
            family_key,
            bridge_id,
            detection=detection,
            action="noop",
            connected=False,
            changed=False,
            safe=True,
            reason=(
                "read surface not established (R6 D.3); no doorway write is "
                "authorized until the vendor read surface is researched"
            ),
            reason_code="read_surface_not_established",
        )

    # Required World load happens only for installed BR-1/BR-2 members (or a
    # probe render): resolve the Git root first, then load the World state.
    # D10 (P0-02 sanctioned-delta table): the ENGINE records a failed
    # Git/World load as *state* instead of raising — family planners own their
    # legacy world contract on top of that state (strict families re-raise the
    # recorded error so their wrappers keep reproducing the legacy refusal
    # projections byte-for-byte; world-lenient families run their
    # world-optional steps).  Probe renders keep the attach-grade strict
    # raise contract (writer-level verification, never a lenient write path).
    try:
        root = _project_root(project_root)
        world = _load_world(root, _pack, _cached_brief)
    except Exception as exc:  # noqa: BLE001 - recorded as world state (D10)
        if _probe_context:
            raise
        # Raw project root (not the resolved Git toplevel): the world-lenient
        # family contracts predate the Git-root requirement and operate on the
        # directory they were handed, exactly as their legacy bodies did.
        root = Path(project_root)
        world = {
            "loaded": False,
            "pack": None,
            "root": root,
            "manifest_path": root / MANIFEST_NAME,
            "graph_path": None,
            "graph_file": None,
            "brief_markdown": None,
            "brief_error": f"{type(exc).__name__}: {exc}",
            "environment_id": None,
            "environment_kind": None,
            "error": exc,
        }

    planner = _FAMILY_PLANNERS.get(family_key)
    if planner is None:  # pragma: no cover - populated as families convert
        raise NotImplementedError(
            f"family {family_key!r} not yet wired to the canonical engine"
        )
    overrides, artifacts = planner(
        adapter_name,
        root,
        world,
        detection=detection,
        probe_context=_probe_context,
    )
    result = _canonical_result(
        adapter_name,
        family_key,
        bridge_id,
        detection=detection,
        action=overrides.get("action", "noop"),
        connected=overrides.get("connected", False),
        changed=overrides.get("changed", False),
        safe=overrides.get("safe", True),
        reason=overrides.get("reason", ""),
        reason_code=overrides.get("reason_code", "ok"),
        native_paths=overrides.get("native_paths", []),
        artifacts=artifacts,
        probe_context=_probe_context,
        world=world,
        family_extra=overrides.get("family_extra"),
    )
    return result


def _load_world(
    root: Path,
    _pack: Any | None,
    _cached_brief: tuple[str | None, str | None] | None,
) -> dict[str, Any]:
    """Load the required World state (manifest -> pack -> graph -> brief) for
    an installed BR-1/BR-2 member.  Missing manifest/graph raise the legacy
    FileNotFoundError contract."""
    manifest_path = root / MANIFEST_NAME
    if not manifest_path.is_file():
        raise FileNotFoundError(
            f"Cosmos world manifest not found: {manifest_path}. Attach the "
            "project to Cosmos first."
        )
    pack = _pack if _pack is not None else load_environment_pack(manifest_path)
    graph_path = str(pack.manifest["graph"])
    graph_file = (root / graph_path).resolve()
    if not graph_file.is_file():
        raise FileNotFoundError(f"Cosmos world graph not found: {graph_file}")
    if _cached_brief is not None:
        brief_markdown, brief_error = _cached_brief
    else:
        brief_markdown = None
        brief_error = None
        try:
            brief_markdown = render_markdown(build_brief(pack))
        except Exception as exc:  # noqa: BLE001 - best-effort embed
            brief_error = f"{type(exc).__name__}: {exc}"
    return {
        "loaded": True,
        "pack": pack,
        "root": root,
        "manifest_path": manifest_path,
        "graph_path": graph_path,
        "graph_file": graph_file,
        "brief_markdown": brief_markdown,
        "brief_error": brief_error,
        "environment_id": pack.environment_id,
        "environment_kind": pack.environment_kind,
    }


def attach_adapter(
    adapter_name: str,
    project_root: Path | str,
    *,
    _pack: Any | None = None,
    _cached_brief: tuple[str | None, str | None] | None = None,
) -> dict[str, Any]:
    adapter = get_adapter(adapter_name)
    root = _project_root(project_root)
    manifest_path = root / MANIFEST_NAME
    if not manifest_path.is_file():
        raise FileNotFoundError(
            f"Cosmos world manifest not found: {manifest_path}. Attach the "
            "project to Cosmos first."
        )

    pack = _pack if _pack is not None else load_environment_pack(manifest_path)
    graph_path = str(pack.manifest["graph"])
    graph_file = (root / graph_path).resolve()
    if not graph_file.is_file():
        raise FileNotFoundError(f"Cosmos world graph not found: {graph_file}")

    if _cached_brief is not None:
        brief_markdown, brief_error = _cached_brief
    else:
        brief_markdown = None
        brief_error = None
        try:
            brief = build_brief(pack)
            brief_markdown = render_markdown(brief)
        except Exception as exc:  # noqa: BLE001 - best-effort embed
            brief_error = f"{type(exc).__name__}: {exc}"

    target_path = root / adapter.target
    target_path.parent.mkdir(parents=True, exist_ok=True)

    # Ensure compact projection (.cosmos/CURRENT.md) and navigator (.cosmos/cosmos-world.ps1) exist
    try:
        from tools.cosmos_developer_world import refresh_project_world, write_navigator_wrapper
        if not (root / CURRENT_RELATIVE).is_file():
            refresh_project_world(root)
        if not (root / NAVIGATOR_RELATIVE).is_file():
            write_navigator_wrapper(root)
        _exclude_local_file(root, CURRENT_RELATIVE)
        _exclude_local_file(root, NAVIGATOR_RELATIVE)
    except Exception:
        pass

    if adapter.style == "json":
        if adapter.render_extra is None:
            raise ValueError(f"json-style adapter {adapter.name!r} has no render_extra")
        body = adapter.render_extra(pack, brief_markdown)
        if adapter.name == "continue":
            payload: Any = body
        else:
            payload = body
        target_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    else:
        block = _render_block(adapter, pack.environment_id, graph_path, brief_markdown)
        _write_managed_text(target_path, adapter.start_marker, adapter.end_marker, block)

    _exclude_local_file(root, adapter.target)

    # Tool-specific frontmatter: some tools require YAML at the top of their rules files.
    # Prepend only if not already present (idempotent).
    _FRONTMATTER_REQUIRED = {
        "kiro":         "---\ninclusion: always\n---\n\n",
        "cursor":       "---\nalwaysApply: true\n---\n\n",
        "cursor-rules": "---\nalwaysApply: true\n---\n\n",
    }
    if adapter.name in _FRONTMATTER_REQUIRED and adapter.style == "markdown":
        current_text = target_path.read_text(encoding="utf-8")
        frontmatter = _FRONTMATTER_REQUIRED[adapter.name]
        if not current_text.startswith("---"):
            target_path.write_text(frontmatter + current_text, encoding="utf-8")

    runtime_db = root / ".cosmos" / "runtime.sqlite3"
    return {
        "connected": True,
        "adapter": adapter.name,
        "adapter_label": adapter.label,
        "project_root": str(root),
        "environment_id": pack.environment_id,
        "environment_kind": pack.environment_kind,
        "target_file": str(target_path),
        "manifest": str(manifest_path),
        "graph": str(graph_file),
        "runtime_database": str(runtime_db),
        "runtime_database_present": runtime_db.is_file(),
        "memory_includes_brief": brief_markdown is not None,
        "memory_brief_error": brief_error,
        "settings_changed": False,
    }


def attach_all(project_root: Path | str) -> list[dict[str, Any]]:
    """Attach every registered adapter. Returns one result dict per adapter.

    This is the convenience entry point for operators who want Cosmos to
    hand the world to every supported host in one pass. The function is
    idempotent: re-running it rewrites each managed file in place.
    """
    root = _project_root(project_root)
    manifest_path = root / MANIFEST_NAME
    if not manifest_path.is_file():
        raise FileNotFoundError(
            f"Cosmos world manifest not found: {manifest_path}. Attach the "
            "project to Cosmos first."
        )
    pack = load_environment_pack(manifest_path)
    brief_markdown: str | None = None
    brief_error: str | None = None
    try:
        brief = build_brief(pack)
        brief_markdown = render_markdown(brief)
    except Exception as exc:  # noqa: BLE001 - best-effort embed
        brief_error = f"{type(exc).__name__}: {exc}"

    # Ensure compact projection and navigator wrapper exist once upfront
    try:
        from tools.cosmos_developer_world import refresh_project_world, write_navigator_wrapper
        if not (root / CURRENT_RELATIVE).is_file():
            refresh_project_world(root)
        if not (root / NAVIGATOR_RELATIVE).is_file():
            write_navigator_wrapper(root)
        _exclude_local_file(root, CURRENT_RELATIVE)
        _exclude_local_file(root, NAVIGATOR_RELATIVE)
    except Exception:
        pass

    return [
        attach_adapter(
            name,
            project_root,
            _pack=pack,
            _cached_brief=(brief_markdown, brief_error),
        )
        for name in ADAPTERS
    ]


# ---------------------------------------------------------------------------
# Harness catalog (P0.4) -- real detection, real render probes, never a
# fabricated "verified" status.
# ---------------------------------------------------------------------------


def detect_on_this_machine(adapter_name: str) -> bool | None:
    """Whether ``adapter_name``'s host tool is installed on this machine.

    Returns ``None`` (not ``False``) when the adapter has no
    ``DetectionSignature`` yet -- genuinely unresearched, distinct from a
    checked-and-absent tool.
    """
    adapter = get_adapter(adapter_name)
    if adapter.detect is None:
        return None
    return _check_detection_signature(adapter.detect)


def _build_probe_project(root: Path) -> None:
    """Initialise a throwaway git repo + Cosmos world under ``root``."""
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, timeout=60)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Cosmos Harness Probe"], check=True, timeout=60)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "cosmos-probe@example.invalid"], check=True, timeout=60)
    (root / "README.md").write_text("# Harness probe\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True, timeout=60)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "initial"], check=True, timeout=60)

    from tools.cosmos15_operator import bootstrap_developer_project
    bootstrap_developer_project(root, name="Harness Probe")


def render_probe(adapter_name: str) -> dict[str, Any]:
    """Prove ``adapter_name``'s renderer actually produces a managed file.

    Runs ``attach_adapter`` for real against a throwaway, git-initialised
    scratch project -- never a "trust me" static status. Never mutates the
    caller's project.
    """
    get_adapter(adapter_name)  # raises KeyError early for an unknown name
    with tempfile.TemporaryDirectory(prefix="cosmos-harness-probe-") as tmp:
        root = Path(tmp) / "probe"
        root.mkdir()
        _build_probe_project(root)
        try:
            result = attach_adapter(adapter_name, root)
        except Exception as exc:  # noqa: BLE001 - a broken adapter must report, not crash the probe
            return {
                "adapter": adapter_name,
                "probe_passed": False,
                "probe_error": f"{type(exc).__name__}: {exc}",
            }
        target = Path(result["target_file"])
        return {
            "adapter": adapter_name,
            "probe_passed": target.is_file() and target.stat().st_size > 0,
            "probe_error": None,
            "target_file": str(target),
        }


def harness_catalog_report() -> dict[str, Any]:
    """Real detection + a real render probe for every registered adapter.

    ``ring`` is computed here, never self-asserted by an adapter entry:
      * ``verified``   -- detected on this machine AND the render probe
        passed.
      * ``probed``     -- the render probe passed, but detection is either
        unresearched (``detect=None``) or the tool isn't on this machine.
      * ``unverified`` -- the render probe itself failed.

    Runs one shared scratch project for the whole catalog (a single git
    init) rather than one per adapter, so this stays cheap enough to run
    from a CLI on every invocation instead of needing a cache.
    """
    with tempfile.TemporaryDirectory(prefix="cosmos-harness-catalog-") as tmp:
        root = Path(tmp) / "probe"
        root.mkdir()
        _build_probe_project(root)

        manifest_path = root / MANIFEST_NAME
        pack = load_environment_pack(manifest_path)
        brief_markdown: str | None = None
        brief_error: str | None = None
        try:
            brief = build_brief(pack)
            brief_markdown = render_markdown(brief)
        except Exception as exc:  # noqa: BLE001 - best-effort embed
            brief_error = f"{type(exc).__name__}: {exc}"

        entries: dict[str, Any] = {}
        for name, adapter in sorted(ADAPTERS.items()):
            detected = detect_on_this_machine(name)
            try:
                result = attach_adapter(
                    name, root, _pack=pack, _cached_brief=(brief_markdown, brief_error),
                )
                target = Path(result["target_file"])
                probe_passed = target.is_file() and target.stat().st_size > 0
                probe_error = None
            except Exception as exc:  # noqa: BLE001 - a broken adapter must not crash the catalog
                probe_passed = False
                probe_error = f"{type(exc).__name__}: {exc}"

            if detected and probe_passed:
                ring = "verified"
            elif probe_passed:
                ring = "probed"
            else:
                ring = "unverified"

            entries[name] = {
                "label": adapter.label,
                "target": adapter.target,
                "detected_on_this_machine": detected,
                "probe_passed": probe_passed,
                "probe_error": probe_error,
                "ring": ring,
            }

    verified = sum(1 for entry in entries.values() if entry["ring"] == "verified")
    return {"adapters": entries, "total": len(entries), "verified_on_this_machine": verified}


def run_harnesses_cli(argv: list[str] | None = None) -> int:
    """`cosmos harnesses detect` -- lists installed/verified harnesses."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="cosmos harnesses",
        description="Detect and verify external coding-tool adapters on this machine.",
    )
    sub = parser.add_subparsers(dest="action", required=True)
    detect = sub.add_parser("detect", help="list installed/verified harnesses on this machine")
    detect.add_argument("--json", action="store_true", help="emit raw JSON instead of a table")
    args = parser.parse_args(argv)

    if args.action == "detect":
        report = harness_catalog_report()
        if args.json:
            print(json.dumps(report, indent=2, sort_keys=True))
            return 0
        for name, entry in sorted(report["adapters"].items()):
            detected = entry["detected_on_this_machine"]
            detected_label = "yes" if detected else ("no" if detected is False else "unresearched")
            print(f"{name:<22} ring={entry['ring']:<10} detected={detected_label:<12} target={entry['target']}")
        print(f"\n{report['verified_on_this_machine']}/{report['total']} verified on this machine")
        return 0
    return 2  # pragma: no cover - argparse enforces a valid action


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="cosmos-project-adapter",
        description=(
            "Expose an existing Cosmos project world to one or more external "
            "coding environments. Writes only a per-tool memory file in the "
            "project root; never edits the host tool's settings, permissions, "
            "or model selection."
        ),
    )
    parser.add_argument("project_root", nargs="?", default=Path("."), type=Path)
    parser.add_argument(
        "--adapter",
        choices=sorted(ADAPTERS),
        default=None,
        help=(
            "Adapter name to attach. Default: --all. Use `cosmos-list-adapters` "
            "(below) to print the registry."
        ),
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Attach every registered adapter (default behaviour).",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="Print the adapter registry and exit.",
    )
    args = parser.parse_args()

    if args.list:
        print(json.dumps(
            {
                name: {
                    "label": adapter.label,
                    "target": adapter.target,
                    "style": adapter.style,
                }
                for name, adapter in sorted(ADAPTERS.items())
            },
            indent=2,
            sort_keys=True,
        ))
        return 0

    if args.adapter is None or args.all:
        results = attach_all(args.project_root)
    else:
        results = [attach_adapter(args.adapter, args.project_root)]

    print(json.dumps({"results": results}, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
