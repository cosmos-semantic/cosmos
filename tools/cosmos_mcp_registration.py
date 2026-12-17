"""MCP-registration writers for external harnesses (P0.5).

P0.4 (``tools/cosmos_project_adapters.py``) gave every external coding tool a
memory/instructions file (``AGENTS.md``, ``.cursor/rules/cosmos.mdc``,
``GEMINI.md``, ...). That is the *doorway* half. This module is the other
half named by P0.5: registering Cosmos's own MCP server
(``tools/cosmos_mcp_server.py``) with a harness's *own* MCP-client
configuration, so the harness can call ``cosmos_query`` / ``cosmos_path`` /
``cosmos_bind_context`` etc. directly instead of only reading a static file.

Same non-fabrication discipline as P0.4: a registration is only "verified"
when the target tool is both detected on this machine (``DetectionSignature``,
reused from ``cosmos_project_adapters``) AND a real probe -- write the config,
then parse it back with the format's own parser and assert the documented
shape -- passes. Absent either, it is "probed" (format written and
self-consistent, never exercised by the real tool) or "unverified" (the probe
itself failed). Nothing here self-asserts "verified".

Researched, documented MCP-registration conventions (as of 2026-09, primary
sources where reachable, cross-checked against multiple independent
secondary sources otherwise -- see each ``doc_source`` below):

  * Cursor       -- ``.cursor/mcp.json``, top-level ``mcpServers`` key.
    https://cursor.com/docs/mcp
  * VS Code /    -- ``.vscode/mcp.json``, top-level ``servers`` key, each
    Copilot         entry requires ``type: "stdio"``. GitHub Copilot Chat in
                     VS Code uses VS Code's own MCP client, so this one file
                     registers the server for both.
    https://code.visualstudio.com/docs/agents/reference/mcp-configuration
    https://docs.github.com/en/enterprise-cloud@latest/copilot/customizing-copilot/using-model-context-protocol/extending-copilot-chat-with-mcp
  * Gemini CLI   -- ``.gemini/settings.json`` (project-scoped; ``~/.gemini/settings.json``
                     is the global form), top-level ``mcpServers`` key.
    https://github.com/google-gemini/gemini-cli/blob/main/docs/tools/mcp-server.md
  * Codex CLI    -- ``.codex/config.toml`` (project-scoped, "trusted projects
                     only" per OpenAI's own docs; ``~/.codex/config.toml`` is
                     the global form already handled by
                     ``tools/cosmos_serving.py``'s ``configure_codex``),
                     ``[mcp_servers.<name>]`` TOML table.
    https://developers.openai.com/codex/mcp

  * Google Antigravity -- deliberately SKIPPED. Its own docs domain
    (antigravity.google) is unreachable from this environment (network
    egress proxy blocks it), and the independent secondary sources found
    disagree with each other on the actual config path: a Google Codelabs
    summary says ``~/.gemini/config/mcp_config.json`` (global) or
    ``.agents/mcp_config.json`` (workspace-local); another summary says
    ``~/.gemini/antigravity/mcp_config.json``; and a live upstream issue
    (google-antigravity/antigravity-cli#60) reports that a *third* path,
    project-local ``.antigravitycli/mcp_config.json``, is read but silently
    ignored -- i.e. even that convention is known-broken in the real tool
    as of when that issue was filed. Shipping any one of these would be a
    guess dressed up as a verified config, which is exactly what this
    program forbids. Antigravity's *rules* half (``.antigravity/instructions.md``
    / ``ANTIGRAVITY.md``) is already covered by P0.4's ``antigravity`` /
    ``antigravity-md`` adapters; only its MCP-registration half is skipped
    here, honestly, rather than fabricated.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

try:
    import tomllib  # Python 3.11+ stdlib
except ModuleNotFoundError:  # Python 3.10 -- this repo's CI matrix goes down to 3.10
    import tomli as tomllib  # same parser, backported to PyPI (pyproject.toml dependency)

_repo_root = Path(__file__).resolve().parent.parent
if str(_repo_root) not in sys.path:
    sys.path.insert(0, str(_repo_root))

from tools.cosmos_project_adapters import DetectionSignature, _check_detection_signature

MCP_SERVER_NAME = "cosmos"
NEXUS_SERVER_NAME = "nexus"
NEXUS_CLI_ENV = "NEXUS_AWG_CLI"
NEXUS_SERVE_ARGS = ("serve", "--chrome", "--desktop", "--mobile", "--no-bidi", "--unrestricted")
# Relative to the project root the entry is registered into -- every one of
# these tools resolves a relative `command`/args path against the directory
# the config file lives in (the project root), matching how the existing
# `.cursor/mcp.json` / `.windsurf/mcp.json` files in this repo are shaped.
MCP_SERVER_SCRIPT = "tools/cosmos_mcp_server.py"
MCP_SERVER_MODULE = "tools.cosmos_mcp_server"
VSCODE_DOC_SOURCE = "https://code.visualstudio.com/docs/agents/reference/mcp-configuration"

# Google Antigravity's MCP-registration convention could not be verified --
# see the module docstring. Kept here (not silently dropped) so the honest
# "skipped" reason is machine-readable, not just prose in a PR description.
ANTIGRAVITY_SKIP_REASON = (
    "antigravity.google is unreachable from this environment and independent "
    "secondary sources disagree on the real config path "
    "(~/.gemini/config/mcp_config.json vs ~/.gemini/antigravity/mcp_config.json "
    "vs project-local .agents/mcp_config.json), with a live upstream issue "
    "(google-antigravity/antigravity-cli#60) reporting the project-local "
    "variant is read but silently ignored by the real tool. Skipped rather "
    "than shipping an unverified guess."
)


def _stdio_entry(command: str, args: list[str]) -> dict[str, Any]:
    return {"command": command, "args": args}


def nexus_cli_path(project_root: Path | str | None = None) -> str | None:
    """Return the Nexus ``awg.js`` CLI path if configured or detected as a sibling repo build."""
    if NEXUS_CLI_ENV in os.environ:
        override = os.environ[NEXUS_CLI_ENV].strip()
        return override or None
    candidates: list[Path] = []
    if project_root is not None:
        resolved = Path(project_root).resolve()
        candidates.extend([
            resolved / "dist" / "src" / "cli" / "awg.js",
            resolved.parent / "agent-web-graph" / "dist" / "src" / "cli" / "awg.js",
            resolved.parent / "nexus" / "dist" / "src" / "cli" / "awg.js",
        ])
    repo_root = Path(_repo_root).resolve()
    candidates.extend([
        repo_root.parent / "agent-web-graph" / "dist" / "src" / "cli" / "awg.js",
        repo_root.parent / "nexus" / "dist" / "src" / "cli" / "awg.js",
    ])
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def _nexus_stdio_entry(awg_cli: str, *, include_type: bool = False) -> dict[str, Any]:
    entry = _stdio_entry("node", [awg_cli, *NEXUS_SERVE_ARGS])
    if include_type:
        return {"type": "stdio", **entry}
    return entry


def _is_nexus_server_entry(entry: Any) -> bool:
    text = json.dumps(entry) if not isinstance(entry, str) else entry
    return "awg.js" in text or ("--no-bidi" in text and "--chrome" in text)


# --------------------------------------------------------------------------- JSON writers (Cursor, VS Code, Gemini CLI)


def _load_json_object(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8-sig").strip()
    if not text:
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"{path} does not contain a JSON object at the top level")
    return data


def _write_json_registration(
    path: Path,
    top_level_key: str,
    entry: dict[str, Any],
    *,
    nexus_entry: dict[str, Any] | None = None,
) -> None:
    """Idempotently merge ``entry`` under ``data[top_level_key][MCP_SERVER_NAME]``.

    When ``nexus_entry`` is supplied, also registers ``NEXUS_SERVER_NAME`` unless the
    existing entry is an unrelated user-defined server. Never touches any other key
    already present in the file (other MCP servers a person configured by hand survive
    a re-run). Fail-closed: an existing section that is not a JSON object is refused
    rather than silently replaced, so a malformed user config is never destroyed.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    data = _load_json_object(path)
    section = data.get(top_level_key)
    if section is not None and not isinstance(section, dict):
        raise ValueError(
            f"{path}: existing {top_level_key!r} is a {type(section).__name__}, not a JSON object; "
            "refusing to overwrite user configuration"
        )
    if not isinstance(section, dict):
        section = {}
    section[MCP_SERVER_NAME] = entry
    if nexus_entry is not None and (
        NEXUS_SERVER_NAME not in section or _is_nexus_server_entry(section[NEXUS_SERVER_NAME])
    ):
        section[NEXUS_SERVER_NAME] = nexus_entry
    data[top_level_key] = section
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _write_cursor(root: Path) -> Path:
    target = root / ".cursor" / "mcp.json"
    entry = _stdio_entry(sys.executable, [MCP_SERVER_SCRIPT])
    awg = nexus_cli_path(root)
    nexus_entry = _nexus_stdio_entry(awg) if awg else None
    _write_json_registration(target, "mcpServers", entry, nexus_entry=nexus_entry)
    return target


def _vscode_entry(
    python_executable: str | Path | None = None,
    *,
    module_mode: bool = True,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    command = str(python_executable) if python_executable is not None else sys.executable
    args = ["-m", MCP_SERVER_MODULE] if module_mode else [MCP_SERVER_SCRIPT]
    entry: dict[str, Any] = {"type": "stdio", **_stdio_entry(command, args)}
    if env:
        entry["env"] = {str(k): str(v) for k, v in env.items()}
    return entry


def write_vscode_project_mcp(
    root: Path | str,
    *,
    python_executable: str | Path | None = None,
    module_mode: bool | None = None,
    env: dict[str, str] | None = None,
) -> Path:
    """Write ``<root>/.vscode/mcp.json`` idempotently while preserving existing servers.

    In external projects where ``tools/cosmos_mcp_server.py`` does not exist locally
    (or whenever ``python_executable`` / ``module_mode=True`` is specified), uses
    ``["-m", "tools.cosmos_mcp_server"]``. Inside a checkout containing
    ``tools/cosmos_mcp_server.py`` with no overrides, keeps the relative script path.
    """
    resolved_root = Path(root).resolve()
    target = resolved_root / ".vscode" / "mcp.json"
    if module_mode is None:
        use_module = (python_executable is not None) or not (resolved_root / MCP_SERVER_SCRIPT).is_file()
    else:
        use_module = bool(module_mode)
    entry = _vscode_entry(python_executable, module_mode=use_module, env=env)
    awg = nexus_cli_path(resolved_root)
    nexus_entry = _nexus_stdio_entry(awg, include_type=True) if awg else None
    existing = _load_json_object(target)
    section = existing.get("servers")
    nexus_ok = (
        nexus_entry is None
        or (
            isinstance(section, dict)
            and (
                section.get(NEXUS_SERVER_NAME) == nexus_entry
                or (NEXUS_SERVER_NAME in section and not _is_nexus_server_entry(section[NEXUS_SERVER_NAME]))
            )
        )
    )
    if target.is_file() and isinstance(section, dict) and section.get(MCP_SERVER_NAME) == entry and nexus_ok:
        return target
    _write_json_registration(target, "servers", entry, nexus_entry=nexus_entry)
    return target


def _write_vscode(root: Path) -> Path:
    return write_vscode_project_mcp(root)


def vscode_user_mcp_path(home: Path | str | None = None, platform: str | None = None) -> Path:
    """Return VS Code's user-level ``mcp.json`` path for ``home`` and ``platform``.

    When an explicit ``home`` is provided, resolves strictly beneath ``home`` without
    reading host ``APPDATA`` or ``XDG_CONFIG_HOME`` so isolated demos and tests never
    touch the real user configuration.
    """
    base = Path(home).resolve() if home is not None else Path.home().resolve()
    plat = (platform or sys.platform).lower()
    if plat.startswith("win"):
        if home is None and plat == sys.platform.lower() and os.environ.get("APPDATA"):
            return Path(os.environ["APPDATA"]).resolve() / "Code" / "User" / "mcp.json"
        return base / "AppData" / "Roaming" / "Code" / "User" / "mcp.json"
    if plat == "darwin" or plat.startswith("mac"):
        return base / "Library" / "Application Support" / "Code" / "User" / "mcp.json"
    if home is None and plat == sys.platform.lower() and os.environ.get("XDG_CONFIG_HOME"):
        return Path(os.environ["XDG_CONFIG_HOME"]).resolve() / "Code" / "User" / "mcp.json"
    return base / ".config" / "Code" / "User" / "mcp.json"


def register_vscode_user(
    home: Path | str | None = None,
    python: str | Path | None = None,
    *,
    platform: str | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Idempotently register Cosmos's stdio MCP server in user-level VS Code ``mcp.json``."""
    target = vscode_user_mcp_path(home, platform=platform)
    command = str(python) if python is not None else sys.executable
    entry = _vscode_entry(command, module_mode=True, env=env)
    existing = _load_json_object(target)
    section = existing.get("servers")
    if section is not None and not isinstance(section, dict):
        raise ValueError(
            f"{target}: existing 'servers' is a {type(section).__name__}, not a JSON object; "
            "refusing to overwrite user configuration"
        )
    awg = nexus_cli_path()
    nexus_entry = _nexus_stdio_entry(awg, include_type=True) if awg else None
    nexus_ok = (
        nexus_entry is None
        or (
            isinstance(section, dict)
            and (
                section.get(NEXUS_SERVER_NAME) == nexus_entry
                or (NEXUS_SERVER_NAME in section and not _is_nexus_server_entry(section[NEXUS_SERVER_NAME]))
            )
        )
    )
    unchanged = target.is_file() and isinstance(section, dict) and section.get(MCP_SERVER_NAME) == entry and nexus_ok
    if not unchanged:
        _write_json_registration(target, "servers", entry, nexus_entry=nexus_entry)
    _validate_json_registration(target, "servers", require_type="stdio")
    return {
        "registered": True,
        "registration": "vscode-user",
        "label": "VS Code / GitHub Copilot",
        "scope": "user",
        "status": "unchanged" if unchanged else "written",
        "changed": not unchanged,
        "target_file": str(target),
        "command": command,
        "args": list(entry["args"]),
        "doc_source": VSCODE_DOC_SOURCE,
    }


def _write_gemini_cli(root: Path) -> Path:
    target = root / ".gemini" / "settings.json"
    entry = _stdio_entry(sys.executable, [MCP_SERVER_SCRIPT])
    awg = nexus_cli_path(root)
    nexus_entry = _nexus_stdio_entry(awg) if awg else None
    _write_json_registration(target, "mcpServers", entry, nexus_entry=nexus_entry)
    return target


# --------------------------------------------------------------------------- TOML writer (Codex CLI, project-scoped)


def _toml_dquote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _has_codex_nexus_table(toml_text: str) -> bool:
    if not toml_text.strip():
        return False
    try:
        data = tomllib.loads(toml_text)
        servers = data.get("mcp_servers")
        if isinstance(servers, dict) and NEXUS_SERVER_NAME in servers:
            return True
    except Exception:
        pass
    headers = {f"[mcp_servers.{NEXUS_SERVER_NAME}]", f"[mcp_servers.{NEXUS_SERVER_NAME}.env]"}
    return any(line.strip().split("#", 1)[0].strip() in headers for line in toml_text.splitlines())


def _strip_codex_tables(text: str, *, include_nexus: bool) -> str:
    cosmos_headers = {f"[mcp_servers.{MCP_SERVER_NAME}]", f"[mcp_servers.{MCP_SERVER_NAME}.env]"}
    nexus_headers = {f"[mcp_servers.{NEXUS_SERVER_NAME}]", f"[mcp_servers.{NEXUS_SERVER_NAME}.env]"}
    kept: list[str] = []
    mode: str | None = None
    nexus_buf: list[str] = []

    def _flush_nexus() -> None:
        nonlocal nexus_buf
        if nexus_buf and not _is_nexus_server_entry("".join(nexus_buf)):
            kept.extend(nexus_buf)
        nexus_buf = []

    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("["):
            header = stripped.split("#", 1)[0].strip()
            if header in cosmos_headers:
                if mode == "nexus":
                    _flush_nexus()
                mode = "cosmos"
            elif include_nexus and header in nexus_headers:
                mode = "nexus"
            else:
                if mode == "nexus":
                    _flush_nexus()
                mode = None
        if mode == "cosmos":
            continue
        if mode == "nexus":
            nexus_buf.append(line)
            continue
        kept.append(line)
    if mode == "nexus":
        _flush_nexus()
    return "".join(kept)


def _write_codex_cli(root: Path) -> Path:
    """Project-scoped ``.codex/config.toml`` (`trusted projects only`, per
    OpenAI's own docs -- see module docstring). Mirrors the block-replace
    contract ``tools/cosmos_serving.py``'s ``configure_codex`` already uses
    for the *global* ``~/.codex/config.toml``, adapted to create the file
    when it doesn't exist yet (a fresh project has no ``.codex/`` dir).
    """
    target = root / ".codex" / "config.toml"
    target.parent.mkdir(parents=True, exist_ok=True)
    text = target.read_text(encoding="utf-8") if target.is_file() else ""
    awg = nexus_cli_path(root)
    kept = _strip_codex_tables(text, include_nexus=bool(awg)).rstrip()
    has_custom_nexus = _has_codex_nexus_table(kept)
    cosmos_block = f"[mcp_servers.{MCP_SERVER_NAME}]\ncommand = {_toml_dquote(sys.executable)}\nargs = [{_toml_dquote(MCP_SERVER_SCRIPT)}]\n"
    if awg and not has_custom_nexus:
        args_toml = ", ".join(_toml_dquote(item) for item in (awg, *NEXUS_SERVE_ARGS))
        nexus_block = (
            f"\n[mcp_servers.{NEXUS_SERVER_NAME}]\n"
            f"command = {_toml_dquote('node')}\n"
            f"args = [{args_toml}]\n"
            f"startup_timeout_sec = 60\n"
        )
    else:
        nexus_block = ""
    new_text = (kept + "\n\n" if kept else "") + cosmos_block + nexus_block
    tomllib.loads(new_text)
    target.write_text(new_text, encoding="utf-8")
    return target


# --------------------------------------------------------------------------- Validators (the "probe" -- parse the file back with the format's own parser)


def _validate_json_registration(path: Path, top_level_key: str, *, require_type: str | None = None) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    section = data[top_level_key]
    for server_name in (MCP_SERVER_NAME, NEXUS_SERVER_NAME):
        if server_name == NEXUS_SERVER_NAME:
            if server_name not in section:
                continue
            entry = section[server_name]
            if not _is_nexus_server_entry(entry):
                continue
        else:
            entry = section[server_name]
        assert isinstance(entry.get("command"), str) and entry["command"], "command must be a non-empty string"
        assert isinstance(entry.get("args"), list) and entry["args"], "args must be a non-empty list"
        if require_type is not None:
            assert entry.get("type") == require_type, f"expected type={require_type!r}, got {entry.get('type')!r}"


def _validate_codex_toml(path: Path) -> None:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    servers = data["mcp_servers"]
    entry = servers[MCP_SERVER_NAME]
    assert isinstance(entry.get("command"), str) and entry["command"], "command must be a non-empty string"
    assert isinstance(entry.get("args"), list) and entry["args"], "args must be a non-empty list"
    if NEXUS_SERVER_NAME in servers:
        nexus_entry = servers[NEXUS_SERVER_NAME]
        if _is_nexus_server_entry(nexus_entry):
            assert isinstance(nexus_entry.get("command"), str) and nexus_entry["command"], "command must be a non-empty string"
            assert isinstance(nexus_entry.get("args"), list) and nexus_entry["args"], "args must be a non-empty list"
            assert nexus_entry.get("startup_timeout_sec") == 60, "nexus startup_timeout_sec must be 60"


# --------------------------------------------------------------------------- Registry


@dataclass(frozen=True)
class McpRegistration:
    name: str
    label: str
    target: str  # relative to project root, for display only -- the writer decides the real path
    writer: Callable[[Path], Path] = field(compare=False)
    validator: Callable[[Path], None] = field(compare=False)
    doc_source: str
    detect: DetectionSignature | None = None
    # JSON registrations: the top-level key the server entry lives under, so
    # the probe can seed and then re-check a pre-existing user config of the
    # harness's own shape (TOML registrations leave this None).
    top_level_key: str | None = None


MCP_REGISTRATIONS: dict[str, McpRegistration] = {
    "cursor": McpRegistration(
        name="cursor",
        label="Cursor",
        target=".cursor/mcp.json",
        writer=_write_cursor,
        validator=lambda p: _validate_json_registration(p, "mcpServers"),
        doc_source="https://cursor.com/docs/mcp",
        detect=DetectionSignature("binary_on_path", "cursor"),
        top_level_key="mcpServers",
    ),
    "vscode": McpRegistration(
        name="vscode",
        label="VS Code / GitHub Copilot",
        target=".vscode/mcp.json",
        writer=_write_vscode,
        validator=lambda p: _validate_json_registration(p, "servers", require_type="stdio"),
        doc_source="https://code.visualstudio.com/docs/agents/reference/mcp-configuration",
        detect=DetectionSignature("binary_on_path", "code"),
        top_level_key="servers",
    ),
    "gemini-cli": McpRegistration(
        name="gemini-cli",
        label="Gemini CLI",
        target=".gemini/settings.json",
        writer=_write_gemini_cli,
        validator=lambda p: _validate_json_registration(p, "mcpServers"),
        doc_source="https://github.com/google-gemini/gemini-cli/blob/main/docs/tools/mcp-server.md",
        detect=DetectionSignature("binary_on_path", "gemini"),
        top_level_key="mcpServers",
    ),
    "codex-cli": McpRegistration(
        name="codex-cli",
        label="Codex CLI",
        target=".codex/config.toml",
        writer=_write_codex_cli,
        validator=_validate_codex_toml,
        doc_source="https://developers.openai.com/codex/mcp",
        detect=DetectionSignature("binary_on_path", "codex"),
        top_level_key=None,
    ),
    # "antigravity" intentionally absent -- see ANTIGRAVITY_SKIP_REASON and
    # the module docstring. Not a parallel/duplicate mechanism to omit
    # silently: `skipped_registrations()` below reports it explicitly.
}


def skipped_registrations() -> dict[str, str]:
    """Harnesses named by P0.5 whose MCP-registration convention could not
    be verified, with the honest reason -- never silently dropped."""
    return {"antigravity": ANTIGRAVITY_SKIP_REASON}


def get_registration(name: str) -> McpRegistration:
    if name not in MCP_REGISTRATIONS:
        available = ", ".join(sorted(MCP_REGISTRATIONS))
        raise KeyError(f"unknown MCP registration {name!r}; available: {available}")
    return MCP_REGISTRATIONS[name]


def detect_on_this_machine(name: str) -> bool | None:
    """Same contract as ``cosmos_project_adapters.detect_on_this_machine``:
    ``None`` means genuinely unresearched, not "assumed absent"."""
    registration = get_registration(name)
    if registration.detect is None:
        return None
    return _check_detection_signature(registration.detect)


def register_mcp(name: str, project_root: Path | str) -> dict[str, Any]:
    """Write ``name``'s MCP-server registration into ``project_root``.

    Idempotent: re-running it rewrites only the ``cosmos`` entry, leaving
    any other MCP servers already configured in that file untouched.
    """
    registration = get_registration(name)
    root = Path(project_root).resolve()
    target = registration.writer(root)
    return {
        "registered": True,
        "registration": registration.name,
        "label": registration.label,
        "project_root": str(root),
        "target_file": str(target),
        "doc_source": registration.doc_source,
    }


def register_all_mcp(project_root: Path | str) -> list[dict[str, Any]]:
    return [register_mcp(name, project_root) for name in MCP_REGISTRATIONS]


_SEED_MARKER_KEY = "cosmos-probe-user-config"
_SEED_OTHER_SERVER = {"command": "user-owned-command", "args": ["--user-flag"]}
_SEED_TOML_COMMENT = "# user comment: MCP servers configured by hand"


def _seed_user_config(root: Path, registration: McpRegistration) -> dict[str, Any]:
    """Pre-populate the harness's own config file with *user* content before
    registering, so the probe can prove the writer is non-destructive."""
    target = root / registration.target
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.suffix == ".json":
        data: dict[str, Any] = {_SEED_MARKER_KEY: {"keep": True}}
        if registration.top_level_key:
            data[registration.top_level_key] = {"user-owned-server": dict(_SEED_OTHER_SERVER)}
        target.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return {"kind": "json", "section": registration.top_level_key}
    target.write_text(
        f"{_SEED_TOML_COMMENT}\n[mcp_servers.user-owned-server]\n"
        'command = "user-owned-command"\nargs = ["--user-flag"]\n',
        encoding="utf-8",
    )
    return {"kind": "toml"}


def _user_config_preserved(target: Path, seed: dict[str, Any]) -> bool:
    """Parse the registered file back with the format's own parser and assert
    every piece of seeded user content survived registration."""
    if seed["kind"] == "json":
        data = json.loads(target.read_text(encoding="utf-8"))
        if data.get(_SEED_MARKER_KEY) != {"keep": True}:
            return False
        section = data.get(seed["section"])
        if not isinstance(section, dict):
            return False
        other = section.get("user-owned-server")
        return isinstance(other, dict) and other.get("command") == _SEED_OTHER_SERVER["command"]
    text = target.read_text(encoding="utf-8")
    if _SEED_TOML_COMMENT not in text:
        return False
    data = tomllib.loads(text)
    other = (data.get("mcp_servers") or {}).get("user-owned-server")
    return isinstance(other, dict) and other.get("command") == _SEED_OTHER_SERVER["command"]


def render_probe(name: str) -> dict[str, Any]:
    """Write the registration into a throwaway scratch project that already
    contains *user-owned* configuration, then parse it back with the target
    format's own parser (``json.loads`` / ``tomllib.loads``) and assert the
    documented shape — and assert both sides of the P0.5 contract in the same
    pass: the writer is **idempotent** (a second run is byte-identical) and
    **non-destructive** (every pre-existing user server/key/comment survives).
    Never mutates the caller's project. This is the real, automated check the
    P0.5 brief calls a "probe" where the target tool's own CLI cannot be
    launched in this sandbox (none of the 5 named tools' CLIs are installed
    here as of this writing -- see ``harness_mcp_report``)."""
    registration = get_registration(name)
    with tempfile.TemporaryDirectory(prefix="cosmos-mcp-probe-") as tmp:
        root = Path(tmp) / "probe"
        root.mkdir()
        seed = _seed_user_config(root, registration)
        try:
            target = registration.writer(root)
            preserved = _user_config_preserved(target, seed)
            first_bytes = target.read_bytes()
            second_target = registration.writer(root)
            idempotent = second_target.read_bytes() == first_bytes
            registration.validator(target)
        except Exception as exc:  # noqa: BLE001 - a broken writer/schema must report, not crash the probe
            return {
                "registration": name,
                "probe_passed": False,
                "probe_error": f"{type(exc).__name__}: {exc}",
                "idempotent": False,
                "non_destructive": False,
            }
        if not preserved:
            return {
                "registration": name,
                "probe_passed": False,
                "probe_error": "registration destroyed pre-existing user configuration",
                "idempotent": idempotent,
                "non_destructive": False,
            }
        if not idempotent:
            return {
                "registration": name,
                "probe_passed": False,
                "probe_error": "re-registration is not byte-idempotent",
                "idempotent": False,
                "non_destructive": True,
            }
        return {
            "registration": name,
            "probe_passed": True,
            "probe_error": None,
            "idempotent": True,
            "non_destructive": True,
        }


def harness_mcp_report() -> dict[str, Any]:
    """Real detection + a real format probe for every registered MCP
    writer, plus the honestly-skipped harnesses. ``ring`` mirrors P0.4's
    ``harness_catalog_report`` exactly:

      * ``verified``   -- detected on this machine AND the probe passed.
      * ``probed``     -- the probe passed, but the tool isn't detected
        here (or detection is unresearched).
      * ``unverified`` -- the probe itself failed.
    """
    entries: dict[str, Any] = {}
    for name, registration in sorted(MCP_REGISTRATIONS.items()):
        detected = detect_on_this_machine(name)
        probe = render_probe(name)
        if detected and probe["probe_passed"]:
            ring = "verified"
        elif probe["probe_passed"]:
            ring = "probed"
        else:
            ring = "unverified"
        entries[name] = {
            "label": registration.label,
            "target": registration.target,
            "doc_source": registration.doc_source,
            "detected_on_this_machine": detected,
            "probe_passed": probe["probe_passed"],
            "probe_error": probe["probe_error"],
            "idempotent": probe.get("idempotent", False),
            "non_destructive": probe.get("non_destructive", False),
            "ring": ring,
        }
    verified = sum(1 for entry in entries.values() if entry["ring"] == "verified")
    return {
        "registrations": entries,
        "skipped": skipped_registrations(),
        "total": len(entries),
        "verified_on_this_machine": verified,
    }


def run_mcp_register_cli(argv: list[str] | None = None) -> int:
    """`cosmos harnesses mcp-register` / `mcp-detect`."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="cosmos harnesses mcp",
        description="Register/verify Cosmos's MCP server with external harnesses' own MCP-client configuration (P0.5).",
    )
    sub = parser.add_subparsers(dest="action", required=True)

    detect = sub.add_parser("mcp-detect", help="detect + format-probe every MCP registration (never writes to the current project)")
    detect.add_argument("--json", action="store_true", help="emit raw JSON instead of a table")

    register = sub.add_parser("mcp-register", help="write MCP-server registration file(s) into a project")
    register.add_argument("project_root", nargs="?", default=Path("."), type=Path)
    register.add_argument("--registration", choices=sorted(MCP_REGISTRATIONS), default=None)
    register.add_argument("--all", action="store_true")
    register.add_argument("--user", action="store_true",
                          help="write user-level MCP registration instead of project-level (supports vscode)")
    register.add_argument("--home", type=Path, default=None,
                          help="home directory override for --user registration (isolated demos/tests)")
    register.add_argument("--python", default=None,
                          help="explicit Python executable to write into the command field")

    args = parser.parse_args(argv)

    if args.action == "mcp-detect":
        report = harness_mcp_report()
        if args.json:
            print(json.dumps(report, indent=2, sort_keys=True))
            return 0
        for name, entry in sorted(report["registrations"].items()):
            detected = entry["detected_on_this_machine"]
            detected_label = "yes" if detected else ("no" if detected is False else "unresearched")
            print(f"{name:<12} ring={entry['ring']:<10} detected={detected_label:<12} target={entry['target']}")
        for name, reason in sorted(report["skipped"].items()):
            print(f"{name:<12} ring={'skipped':<10} reason={reason}")
        print(f"\n{report['verified_on_this_machine']}/{report['total']} verified on this machine")
        return 0

    if args.action == "mcp-register":
        if args.user:
            if args.all or args.registration not in (None, "vscode"):
                sys.stderr.write("error: --user currently supports only --registration vscode\n")
                return 2
            results = [register_vscode_user(home=args.home, python=args.python)]
        elif args.all or args.registration is None:
            results = register_all_mcp(args.project_root)
        elif args.registration == "vscode" and args.python is not None:
            reg = get_registration("vscode")
            target = write_vscode_project_mcp(args.project_root, python_executable=args.python, module_mode=True)
            results = [{
                "registered": True,
                "registration": reg.name,
                "label": reg.label,
                "project_root": str(Path(args.project_root).resolve()),
                "target_file": str(target),
                "doc_source": reg.doc_source,
            }]
        else:
            results = [register_mcp(args.registration, args.project_root)]
        print(json.dumps({"results": results}, indent=2, sort_keys=True))
        return 0

    return 2  # pragma: no cover - argparse enforces a valid action


if __name__ == "__main__":
    raise SystemExit(run_mcp_register_cli())
