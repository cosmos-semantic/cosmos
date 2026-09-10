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
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from tools.cosmos_door_common import (
    END_MARKER as CLAUDE_END_MARKER,
    MANIFEST_NAME,
    START_MARKER as CLAUDE_START_MARKER,
)
from tools.cosmos_door_helpers import _exclude_local_file, _project_root
from tools.cosmos_session_brief import build_brief, render_markdown
from tools.reference_environment_harness import load_environment_pack


# ---------------------------------------------------------------------------
# Adapter definition
# ---------------------------------------------------------------------------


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
    """

    name: str
    label: str
    target: str
    style: str = "markdown"
    marker_namespace: str = ""
    description: str = ""
    render_extra: Callable[[Any, str | None], Any] | None = field(default=None, compare=False)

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
            f"@{graph_path}\n\n"
            f"Claude Code remains the external coding environment. Use all of "
            f"your normal Claude Code tools and workflow in this project. The "
            f"imported files above are the current Cosmos world definition for "
            f"this checkout. Other Cosmos files referenced by the manifest, "
            f"plus `.cosmos/runtime.sqlite3` when present, remain available in "
            f"the workspace for normal inspection when relevant.\n"
            f"For complex, multi-file, or architectural work, the subatomic "
            f"planning protocol at `skills-local/subatomic-planning/SKILL.md` is "
            f"available for adaptive execution tracking.\n"
            f"{brief_section}{adapter.end_marker}\n"
        )
    return (
        f"{adapter.start_marker}\n"
        f"# Cosmos world doorway ({adapter.label})\n\n"
        f"This checkout is attached to Cosmos environment `{environment_id}`.\n\n"
        f"@{MANIFEST_NAME}\n"
        f"@{graph_path}\n\n"
        f"{adapter.description}\n"
        f"The world is presented, not inferred: read the imported files above "
        f"as the current Cosmos world definition for this checkout. Other "
        f"Cosmos files referenced by the manifest, plus `.cosmos/runtime.sqlite3` "
        f"when present, remain available in the workspace for normal inspection "
        f"when relevant.\n"
        f"For complex, multi-file, or architectural work, the subatomic "
        f"planning protocol at `skills-local/subatomic-planning/SKILL.md` is "
        f"available for adaptive execution tracking.\n"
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
        f"Graph: @{graph_path}\n"
        f"{adapter.description}\n"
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
            f"@{(pack.manifest['graph'])}",
        ],
    }


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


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
        target=".cursorrules",
        style="markdown",
        marker_namespace="CURSOR",
        description=(
            "Cursor's project rules file. Cursor applies these rules to every "
            "Composer / Agent invocation in this project. Use the world "
            "presented below as authoritative; do not infer repository state "
            "from prior chat history."
        ),
    ),
    "windsurf": ProjectAdapter(
        name="windsurf",
        label="Windsurf",
        target=".windsurfrules",
        style="markdown",
        marker_namespace="WINDSURF",
        description=(
            "Windsurf's project rules file. The Cascade agent reads this on "
            "every invocation; treat the imported world as authoritative."
        ),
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
}


# ---------------------------------------------------------------------------
# Public attach API
# ---------------------------------------------------------------------------


def get_adapter(name: str) -> ProjectAdapter:
    if name not in ADAPTERS:
        available = ", ".join(sorted(ADAPTERS))
        raise KeyError(f"unknown adapter {name!r}; available: {available}")
    return ADAPTERS[name]


def attach_adapter(adapter_name: str, project_root: Path | str) -> dict[str, Any]:
    adapter = get_adapter(adapter_name)
    root = _project_root(project_root)
    manifest_path = root / MANIFEST_NAME
    if not manifest_path.is_file():
        raise FileNotFoundError(
            f"Cosmos world manifest not found: {manifest_path}. Attach the "
            "project to Cosmos first."
        )

    pack = load_environment_pack(manifest_path)
    graph_path = str(pack.manifest["graph"])
    graph_file = (root / graph_path).resolve()
    if not graph_file.is_file():
        raise FileNotFoundError(f"Cosmos world graph not found: {graph_file}")

    brief_markdown: str | None = None
    brief_error: str | None = None
    try:
        brief = build_brief(pack)
        brief_markdown = render_markdown(brief)
    except Exception as exc:  # noqa: BLE001 - best-effort embed
        brief_error = f"{type(exc).__name__}: {exc}"

    target_path = root / adapter.target
    target_path.parent.mkdir(parents=True, exist_ok=True)

    if adapter.style == "json":
        if adapter.render_extra is None:
            raise ValueError(f"json-style adapter {adapter.name!r} has no render_extra")
        body = adapter.render_extra(pack, brief_markdown)
        if adapter.name == "continue":
            # Continue expects a top-level wrapper with a `config` key for
            # the inner object. The `docs` field is conventional.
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
    return [attach_adapter(name, project_root) for name in ADAPTERS]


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
    parser.add_argument("project_root", type=Path)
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
