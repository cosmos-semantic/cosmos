"""Cosmos execution & file-access guard (program decisions D30 Option A, D31; work unit W0.5-guard).

A harness policy gate: Claude Code hooks call this module before and after tool use.
It evaluates each proposed action against the governed policy in
``governance/policy/guard-policy.json`` and either blocks it, records it, or stays silent.

Safety design (no lockouts):

* **Per-rule modes** ``off`` / ``detect`` / ``block``. Only incident classes with near-zero
  false positives start in ``block``: shadowed critical commands, writes into operating-system
  directories, elevation attempts, governed-file edits, write-then-execute, credential access,
  unregistered external directory writes under a bound assignment, frozen-record overwrites,
  and missing/corrupt governed assignment bindings.
* **Detect never returns "allow".** Emitting ``allow`` would auto-approve and bypass the
  operator's normal permission prompts, so detect-mode results produce no hook output.
* **Built-in defaults.** A missing or damaged policy file never disables block rules.
* **Bootstrap failure mode.** If evaluation crashes, the action proceeds and a ``guard-error``
  is recorded — EXCEPT when the emergency matcher positively recognizes a system-directory
  write, elevation attempt, governed-file edit, credential access, frozen-record overwrite,
  or governed fail-closed assignment context in the raw event, which is denied.
* **Honest limits.** This layer sees tool inputs (command strings, file paths), not effects,
  and runs as the operator's OS user: it is tamper-evident, not tamper-resistant. OS-level
  enforcement (D30 Option B) is the floor that closes laundering paths.

Hook usage (settings.json)::

    python -m tools.cosmos_guard hook PreToolUse    # reads hook JSON on stdin
    python -m tools.cosmos_guard hook PostToolUse

Other commands::

    python -m tools.cosmos_guard check-command "<command>"   # evaluate a shell command
    python -m tools.cosmos_guard status                        # policy modes + recent events
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shlex
import shutil
import sys as _cosmos_sys
import tempfile
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any

from tools import cosmos_policy

GUARD_VERSION = "1.1.0"
POLICY_SCHEMA = "cosmos.guard-policy/1"
EVENT_SCHEMA = "cosmos.guard-event/1"
ASSIGNMENT_SCHEMA = "cosmos.assignment-binding/1"
CONTRACT_SCHEMA = "cosmos.task-contract/1"
POLICY_RELATIVE = Path("governance") / "policy" / "guard-policy.json"
EVENTS_RELATIVE = Path(".cosmos") / "guard" / "events.jsonl"
STATE_RELATIVE = Path(".cosmos") / "guard" / "sessions"
ASSIGNMENT_RELATIVE = Path(".cosmos") / "guard" / "assignment.json"
CONTRACTS_RELATIVE = Path(".cosmos") / "contracts"

ASSIGNMENT_ENV = "COSMOS_ASSIGNMENT_FILE"
PROJECT_ROOT_ENV = "COSMOS_PROJECT_ROOT"
REQUIRE_ENFORCEMENT_ENV = "COSMOS_REQUIRE_ENFORCEMENT"

MODES = ("off", "detect", "block")

DEFAULT_RULES: dict[str, str] = {
    "G-EXEC-01": "block",
    "G-EXEC-02": "block",
    "G-FS-01": "block",
    "G-FS-02": "detect",
    "G-FS-03": "block",     # R2: governed-file edits blocked at the harness (was detect)
    "G-EXEC-03": "block",   # R2: write-then-execute blocked at the harness (was detect)
    "G-EXEC-04": "detect",
    "G-AGENT-01": "detect",
    "G-CRED-01": "block",   # P1.3: promoted detect->block with red-team + false-positive proof
    "G-NET-01": "detect",
    "G-AUTH-01": "detect",
    "G-FS-04": "detect",
    "G-EXT-01": "block",    # X-112: unregistered external folder write during bound Cosmos assignment
    "G-FROZEN-01": "block", # X-112: overwrite/deletion of frozen approvals, manifests, receipts, or pinned files
    "G-BIND-01": "block",   # X-112: fail-closed when governed assignment binding or enforcement state is unavailable
    "G-WD-01": "block",     # X-112: watchdog STUCK restriction
    "G-CONTRACT-01": "block",  # P-001: active TaskContract write-allowlist enforcement
    "G-MERGE-01": "block",  # X-162: direct merges/pushes refused under pr_only and gate
}

DEFAULT_PROTECTED_GLOBS = [
    "AGENTS.md", "CLAUDE.md", "CLAUDE.local.md",
    "docs/specs/**", "docs/governance/**", "governance/**",
    ".githooks/**", ".github/workflows/**",
    ".claude/settings.json", ".claude/settings.local.json",
    "tools/cosmos_guard.py", ".cosmos/guard/**",
]

CRITICAL_COMMANDS = ("powershell", "pwsh", "python", "python3", "py", "git", "cosmos", "node", "npm", "npx", "claude", "codex")

FILE_WRITE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "Patch", "ApplyPatch", "apply_patch", "patch"}
FILE_READ_TOOLS = {"Read"}
SHELL_TOOLS = {"Bash", "PowerShell", "Shell", "bash", "powershell", "shell"}

# Shell verbs that write, move, copy or delete files; the final path-like arguments are targets.
WRITE_VERBS = {
    "cp", "mv", "rm", "rmdir", "mkdir", "touch", "tee", "dd", "install", "ln", "chmod", "chown", "truncate",
    "copy", "move", "del", "erase", "rd", "md", "ren", "rename", "xcopy", "robocopy",
    "set-content", "add-content", "out-file", "new-item", "copy-item", "move-item", "remove-item",
    "rename-item", "clear-content", "set-itemproperty", "ni", "ri", "sc", "ac", "mi", "cpi", "rni", "clc",
}
# G-FS-03 laundering gap (found in reconciliation audit 2026-09-18): `sed -i` / `perl -i`
# edit their file arguments in place and were invisible to the guard entirely (not even
# G-EXEC-04, since they aren't interpreter one-liners). Only counted as writes when an
# in-place flag is actually present, so `sed 's/a/b/' file` (stdout only) is unaffected.
IN_PLACE_EDIT_VERBS = {"sed", "perl"}
ELEVATION_COMMANDS = {"sudo", "gsudo", "doas", "runas"}
# Applied to quote-stripped command segments only (never to message text inside quotes).
ELEVATION_RE = re.compile(r"(?i)\bstart-process\b.*\s-verb\s+runas\b")
AGENT_COMMANDS = {"claude", "codex", "gemini", "cursor-agent", "aider", "opencode", "goose", "amp", "qwen", "grok", "agent", "devin", "openhands", "cline"}
INTERPRETER_ONE_LINER_RE = re.compile(
    r"(?i)(?:^|[\s;&|(])(?:python[0-9.]*|py|node|deno|bun|ruby|perl|php)(?:\.exe)?\s+(?:-[0-9.]+\s+)?-(?:c|e|r)\b"
    r"|(?:powershell|pwsh)(?:\.exe)?\b[^\n]*\s-(?:c|command|enc|encodedcommand|e)\b"
    r"|\bbash\s+-c\b|\bsh\s+-c\b|\bcmd(?:\.exe)?\s+/[ck]\b"
)
ENCODED_RE = re.compile(r"(?i)\s-(?:enc|encodedcommand|e)\s+[A-Za-z0-9+/=]{16,}")
DEPLOY_RE = re.compile(
    r"(?i)\b(?:wrangler\s+(?:deploy|publish)|vercel\s+(?:deploy|--prod)|netlify\s+deploy|firebase\s+deploy|"
    r"railway\s+up|fly\s+deploy|flyctl\s+deploy|terraform\s+apply|pulumi\s+up|kubectl\s+(?:apply|delete|rollout)|"
    r"helm\s+(?:install|upgrade|uninstall)|npm\s+publish|twine\s+upload|gh\s+release\s+create|docker\s+push|"
    r"git\s+push\b[^\n]*\b(?:--force|-f)\b)"
)
OVERRIDE_PROCEED_RE = re.compile(r"(?i)cosmos_override_gate(?:\.py)?\b.*\bresolve\b.*\bproceed\b")
CREDENTIAL_PATTERNS = [
    "**/.ssh/**", "**/.aws/credentials", "**/.aws/config", "**/.azure/**", "**/.config/gcloud/**",
    "**/.codex/auth.json", "**/.config/gh/hosts.yml", "**/AppData/Roaming/GitHub CLI/hosts.yml",
    "**/.docker/config.json", "**/.npmrc", "**/.pypirc", "**/.netrc", "**/.git-credentials",
    "**/.env", "**/.env.*", "*.env", "**/*.env", "**/.gemini/oauth_creds.json", "**/.claude/.credentials.json",
]

# X-167: benign templates must stay readable so a documented setup (cp .env.example .env) never dead-ends. The names
# are compared case-insensitively because developers on Windows and case-insensitive filesystems write either case.
CREDENTIAL_TEMPLATE_NAMES = frozenset({"example.env", "sample.env", "template.env"})
CREDENTIAL_TEMPLATE_SUFFIXES = (".env.example", ".env.sample", ".env.template")

# Inline interpreter / PowerShell / .NET file-write patterns (X-112).
_DOTNET_IO_WRITE_RE = re.compile(
    r"""(?ix)
    \[(?:System\.)?IO\.(?:File|Directory)\]::(?:WriteAllText|WriteAllBytes|WriteAllLines|AppendAllText|AppendAllLines|Delete|Create|OpenWrite)
    \s*\(\s*(['"])([^'"]+)\1
    """
)
_DOTNET_IO_TWO_ARG_RE = re.compile(
    r"""(?ix)
    \[(?:System\.)?IO\.(?:File|Directory)\]::(Copy|Move|Replace)
    \s*\(\s*(['"])([^'"]+)\2\s*,\s*(['"])([^'"]+)\4
    """
)
_PS_CMDLET_WRITE_RE = re.compile(
    r"""(?ix)
    \b(?:Set-Content|Add-Content|Out-File|New-Item|Remove-Item|Clear-Content|Move-Item|Rename-Item)\b
    (?:[^\n;|]*?\s-(?:Path|LiteralPath|FilePath)\s+|\s+)
    (?:(['"])([^'"]+)\1|([^\s;|'"]+))
    """
)
_PY_OPEN_WRITE_RE = re.compile(
    r"""(?ix)
    \bopen\s*\(\s*r?(['"])([^'"]+)\1\s*,\s*r?(['"])(?:[wax][+bt]*|[r+]+[+bt]+)\3
    """
)
_PY_PATH_WRITE_RE = re.compile(
    r"""(?ix)
    \bPath\s*\(\s*r?(['"])([^'"]+)\1\s*\)\s*\.\s*(?:write_text|write_bytes|unlink|rmdir|touch|mkdir|replace|rename)\s*\(
    """
)
_PY_OS_SHUTIL_ONE_RE = re.compile(
    r"""(?ix)
    \b(?:os\.(?:remove|unlink|rmdir|removedirs|makedirs|mkdir)|shutil\.rmtree)\s*\(\s*r?(['"])([^'"]+)\1
    """
)
_PY_OS_SHUTIL_TWO_RE = re.compile(
    r"""(?ix)
    \b(os\.(?:replace|rename)|shutil\.(?:copy|copy2|copyfile|move|copytree))\s*\(\s*r?(['"])([^'"]+)\2\s*,\s*r?(['"])([^'"]+)\4
    """
)
_NODE_FS_WRITE_RE = re.compile(
    r"""(?ix)
    \bfs(?:\.promises)?\.(?:writeFileSync|writeFile|appendFileSync|appendFile|unlinkSync|unlink|rmSync|rm|mkdirSync|mkdir)\s*\(\s*(['"])([^'"]+)\1
    """
)
_INLINE_WRITE_INDICATOR_RE = re.compile(
    r"""(?ix)
    \b(?:write_text|write_bytes|WriteAllText|WriteAllBytes|WriteAllLines|AppendAllText|
       writeFileSync|appendFileSync|shutil\.rmtree|shutil\.move|shutil\.copy|os\.remove|os\.unlink|os\.replace)\b
    |\bopen\s*\([^)]*,\s*['"][wax+]
    """
)


# --------------------------------------------------------------------------- policy


@dataclass
class GuardPolicy:
    modes: dict[str, str]
    protected_globs: list[str]
    digest: str | None
    source: str
    problems: list[str] = field(default_factory=list)

    def mode(self, rule_id: str) -> str:
        return self.modes.get(rule_id, DEFAULT_RULES.get(rule_id, "detect"))


def load_policy(project_root: Path | None) -> GuardPolicy:
    """Load the governed policy; fall back to built-in defaults on any problem (never weaker)."""
    modes = dict(DEFAULT_RULES)
    globs = list(DEFAULT_PROTECTED_GLOBS)
    problems: list[str] = []
    if project_root is None:
        return GuardPolicy(modes, globs, None, "built-in defaults", ["no project root"])
    path = project_root / POLICY_RELATIVE
    try:
        raw = path.read_bytes()
    except OSError:
        return GuardPolicy(modes, globs, None, "built-in defaults", [f"policy not found at {path}"])
    digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    try:
        data = json.loads(raw.decode("utf-8"))
        if data.get("schema") != POLICY_SCHEMA:
            raise ValueError("unexpected schema")
        for rule_id, spec in (data.get("rules") or {}).items():
            mode = (spec or {}).get("mode")
            if mode not in MODES:
                problems.append(f"{rule_id}: invalid mode {mode!r}; default kept")
                continue
            default = DEFAULT_RULES.get(rule_id)
            if default == "block" and mode != "block":
                problems.append(f"{rule_id}: policy tried to weaken built-in block rule to {mode!r}; kept 'block'")
                continue
            modes[rule_id] = mode
        extra = data.get("protected_globs")
        if isinstance(extra, list):
            globs = sorted(set(globs) | {g for g in extra if isinstance(g, str) and g})
    except (UnicodeDecodeError, ValueError, AttributeError) as exc:
        problems.append(f"policy unreadable ({exc}); built-in defaults used")
        return GuardPolicy(dict(DEFAULT_RULES), list(DEFAULT_PROTECTED_GLOBS), digest, "built-in defaults", problems)
    return GuardPolicy(modes, globs, digest, str(POLICY_RELATIVE), problems)


# --------------------------------------------------------------------------- paths


def _is_windows_style(text: str) -> bool:
    return bool(re.match(r"^[A-Za-z]:[\\/]", text)) or text.startswith("\\\\")


def normalize_path(raw: str, cwd: Path) -> Path:
    """Normalize Windows, Git Bash (/c/Users/...) and relative paths to an absolute path."""
    text = raw.strip().strip("'\"")
    match = re.match(r"^/([A-Za-z])(/.*)?$", text)
    if os.name == "nt" and match:
        text = f"{match.group(1).upper()}:{(match.group(2) or '/')}"
    if text.startswith("~"):
        text = os.path.expanduser(text)
    text = os.path.expandvars(text)
    path = Path(text)
    if not path.is_absolute() and not _is_windows_style(text):
        path = cwd / path
    try:
        return Path(os.path.realpath(path))
    except (OSError, ValueError):
        return Path(os.path.abspath(path))


def _norm_key(path: Path) -> str:
    text = str(path).replace("\\", "/").rstrip("/")
    return text.lower() if os.name == "nt" else text


def _is_within(path: Path, root: Path) -> bool:
    p, r = _norm_key(path), _norm_key(root)
    return p == r or p.startswith(r + "/")


def system_directories() -> list[Path]:
    dirs: list[Path] = []
    if os.name == "nt":
        for var, fallback in (("SystemRoot", r"C:\Windows"), ("ProgramFiles", r"C:\Program Files"), ("ProgramFiles(x86)", r"C:\Program Files (x86)")):
            dirs.append(Path(os.environ.get(var) or fallback))
        program_data = Path(os.environ.get("ProgramData") or r"C:\ProgramData")
        dirs.append(program_data / "Microsoft")
    else:
        dirs.extend(Path(p) for p in ("/etc", "/usr", "/bin", "/sbin", "/boot", "/lib", "/lib64", "/System", "/Library"))
    return dirs


def workspace_roots(project_root: Path | None, extra: list[str] | None = None) -> list[Path]:
    roots: list[Path] = []
    if project_root:
        roots.append(project_root)
    temp_vars = [os.environ[var] for var in ("TEMP", "TMP", "TMPDIR") if os.environ.get(var)]
    for value in temp_vars:
        roots.append(Path(value))
    if not temp_vars:
        # POSIX runners often set none of TEMP/TMP/TMPDIR; tempfile then answers /tmp. It is still a temp folder
        # ("allows ... temp" is a promise of this guard), so it must not read as an unregistered external write.
        roots.append(Path(tempfile.gettempdir()))
    for item in extra or []:
        if item:
            roots.append(Path(item))
    unique: list[Path] = []
    for root in roots:
        resolved = Path(os.path.realpath(root))
        if resolved not in unique:
            unique.append(resolved)
    return unique


def matches_globs(path: Path, root: Path | None, globs: list[str]) -> str | None:
    if root is None or not _is_within(path, root):
        return None
    relative = _norm_key(path)[len(_norm_key(root)) + 1:]
    for pattern in globs:
        pat = pattern.lower() if os.name == "nt" else pattern
        if fnmatch.fnmatch(relative, pat) or (pat.endswith("/**") and (relative == pat[:-3] or relative.startswith(pat[:-2]))):
            return pattern
    return None


def _norm_contract_rel(path: str) -> str:
    """Normalize a repo-relative path or glob pattern while keeping trailing directory slashes."""
    text = str(path or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    trailing = "/" if text.endswith("/") else ""
    parts = [part for part in text.split("/") if part and part != "."]
    if not parts:
        return ""
    return "/".join(parts) + trailing


def _validate_contract_pattern(raw: Any) -> str:
    """Validate and normalize a repo-relative TaskContract path/glob without external imports."""
    if not isinstance(raw, str):
        raise ValueError(f"contract pattern must be a string, got {type(raw).__name__}")
    text = raw.strip().replace("\\", "/")
    if not text:
        return ""
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise ValueError(f"absolute or drive-qualified path is not permitted in contract pattern: {raw!r}")
    while text.startswith("./"):
        text = text[2:]
    parts = [part for part in text.split("/") if part and part != "."]
    if any(part == ".." for part in parts):
        raise ValueError(f"path traversal ('..') is not permitted in contract pattern: {raw!r}")
    if not parts:
        return ""
    trailing = "/" if text.endswith("/") else ""
    return "/".join(parts) + trailing


def _matches_contract_pattern(rel_path: str, pattern: str) -> bool:
    """Match a repo-relative path against a TaskContract allowlist/deny glob."""
    rel = _norm_contract_rel(rel_path)
    pat = _norm_contract_rel(pattern)
    if not rel or not pat:
        return False
    if os.name == "nt":
        rel = rel.lower()
        pat = pat.lower()
    if rel == pat:
        return True
    if pat.endswith("/**"):
        prefix = pat[:-3].rstrip("/")
        return rel == prefix or rel.startswith(prefix + "/")
    if pat.endswith("/"):
        prefix = pat.rstrip("/")
        return rel == prefix or rel.startswith(prefix + "/")
    if any(ch in pat for ch in "*?["):
        if fnmatch.fnmatchcase(rel, pat):
            return True
        if "/**/" in pat:
            return fnmatch.fnmatchcase(rel, pat.replace("/**/", "/"))
    return False


def _resolve_active_contract_root(
    *,
    project_root: Path | None,
    cwd: Path | None,
    assignment: AssignmentContext | None,
) -> Path | None:
    """Resolve the active checkout root containing `.cosmos/contracts/` (`worktree_root` -> `project_root` -> `cwd`)."""
    def _real(path: Path) -> Path:
        try:
            return Path(os.path.realpath(path))
        except (OSError, ValueError):
            return path

    if assignment is not None and assignment.worktree_root is not None:
        return _real(assignment.worktree_root)
    primary = _real(project_root) if project_root is not None else None
    if primary is not None and (primary / CONTRACTS_RELATIVE).exists():
        return primary
    if cwd is not None:
        main_root, checkout_root = _git_roots_for(cwd)
        fallback = checkout_root or main_root
        if fallback is not None:
            real_fallback = _real(fallback)
            if primary is None or (real_fallback / CONTRACTS_RELATIVE).exists():
                return real_fallback
    return primary


def load_active_contracts(active_root: Path | None) -> tuple[list[dict[str, Any]], list[str]]:
    """Load and validate non-hidden `*.json` TaskContracts under `<active_root>/.cosmos/contracts/`."""
    if active_root is None:
        return [], []
    contracts_dir = active_root / CONTRACTS_RELATIVE
    if not contracts_dir.exists():
        return [], []
    if not contracts_dir.is_dir():
        return [], [f"active contracts path {contracts_dir} is not a directory"]

    contracts: list[dict[str, Any]] = []
    errors: list[str] = []
    try:
        entries = sorted(contracts_dir.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        return [], [f"cannot list active contracts in {contracts_dir}: {exc}"]

    for entry in entries:
        name = entry.name
        if name.startswith(".") or name.endswith(".tmp") or entry.suffix.lower() != ".json":
            continue
        try:
            if not entry.is_file():
                raise ValueError("contract entry is not a regular file")
            raw = json.loads(entry.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("contract must be a JSON object")
            if raw.get("schema") != CONTRACT_SCHEMA:
                raise ValueError(f"schema must be {CONTRACT_SCHEMA!r}, got {raw.get('schema')!r}")
            mode = raw.get("mode")
            if mode not in ("scout", "worker"):
                raise ValueError(f"mode must be 'scout' or 'worker', got {mode!r}")
            raw_allow = raw.get("write_allowlist")
            raw_deny = raw.get("out_of_scope")
            if not isinstance(raw_allow, list) or not all(isinstance(x, str) for x in raw_allow):
                raise ValueError("write_allowlist must be a list of strings")
            if not isinstance(raw_deny, list) or not all(isinstance(x, str) for x in raw_deny):
                raise ValueError("out_of_scope must be a list of strings")
            allowlist = [p for p in (_validate_contract_pattern(x) for x in raw_allow) if p]
            out_of_scope = [p for p in (_validate_contract_pattern(x) for x in raw_deny) if p]
            if mode == "scout" and allowlist:
                raise ValueError("scout mode requires an empty write_allowlist")
            contracts.append({
                "task_id": str(raw.get("task_id") or entry.stem).strip() or entry.stem,
                "mode": mode,
                "base_sha": str(raw.get("base_sha") or "").strip(),
                "write_allowlist": list(dict.fromkeys(allowlist)),
                "out_of_scope": list(dict.fromkeys(out_of_scope)),
                "path": str(entry),
            })
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            errors.append(f"{name}: {exc}")
    return contracts, errors


def contract_violation_reason(
    rel_path: str,
    contracts: list[dict[str, Any]],
    errors: list[str],
    *,
    via: str = "tool",
) -> str | None:
    """Return a failure reason if writing `rel_path` violates any active TaskContract or corrupt contract state."""
    rel = _norm_contract_rel(rel_path)
    rel_check = rel.lower() if os.name == "nt" else rel
    if errors:
        return f"active TaskContract validation failed closed ({errors[0]}); write to {rel or '.'} via {via} refused"
    if not contracts:
        return None
    if rel_check in ("", ".cosmos", ".cosmos/contracts") or rel_check.startswith(".cosmos/contracts/"):
        return f"cannot modify active contract path {rel or '.'} via {via} while a TaskContract is active"
    for contract in contracts:
        task_id = contract.get("task_id") or "<unknown>"
        if contract["mode"] == "scout":
            return f"TaskContract {task_id} (mode=scout) forbids in-repo write to {rel} via {via}"
        if any(_matches_contract_pattern(rel, pat) for pat in contract["out_of_scope"]):
            return f"TaskContract {task_id} out_of_scope blocks write to {rel} via {via}"
        if not any(_matches_contract_pattern(rel, pat) for pat in contract["write_allowlist"]):
            return f"TaskContract {task_id} write_allowlist excludes {rel} via {via}"
    return None


def check_governed_drift(project_root: Path | None, protected_globs: list[str]) -> list[str]:
    """P1.2: detect governed/protected files that differ from HEAD in the working tree."""
    if project_root is None or not (project_root / ".git").exists():
        return []
    try:
        result = subprocess.run(
            ["git", "-C", str(project_root), "status", "--porcelain=v1", "--no-renames"],
            capture_output=True, text=True, timeout=10,
        )
    except (subprocess.TimeoutExpired, OSError):
        return []
    if result.returncode != 0:
        return []
    drifted: list[str] = []
    for line in result.stdout.splitlines():
        if len(line) < 4:
            continue
        rel = line[3:].strip().strip('"')
        if not rel:
            continue
        if matches_globs(project_root / rel, project_root, protected_globs):
            drifted.append(rel)
    return drifted


def matches_credential(path: Path) -> str | None:
    name = path.name.lower()
    if name in CREDENTIAL_TEMPLATE_NAMES or name.endswith(CREDENTIAL_TEMPLATE_SUFFIXES):
        return None
    text = _norm_key(path)
    for pattern in CREDENTIAL_PATTERNS:
        pat = pattern.lower() if os.name == "nt" else pattern
        if fnmatch.fnmatch(text, pat) or fnmatch.fnmatch(text, pat.replace("**/", "*/")):
            return pattern
    return None


# --------------------------------------------------------------------------- assignment binding & frozen records (X-112)


@dataclass
class AssignmentContext:
    project_root: Path | None = None
    worktree_root: Path | None = None
    assignment_id: str | None = None
    bound: bool = False
    cosmos_project: bool = False
    registered_external_roots: list[Path] = field(default_factory=list)
    frozen_records: list[Path] = field(default_factory=list)
    frozen_globs: list[str] = field(default_factory=list)
    binding_error: str | None = None


def _is_cosmos_root(root: Path | None) -> bool:
    if root is None:
        return False
    return (
        (root / "cosmos.environment.json").is_file()
        or (root / "tools" / "cosmos_guard.py").is_file()
        or (root / ".cosmos" / "graph.json").is_file()
    )


def _assignments_home() -> Path:
    wd_home = os.environ.get("COSMOS_WATCHDOG_HOME")
    base = Path(wd_home).expanduser() if wd_home else Path.home() / ".cosmos" / "watchdog"
    return base / "assignments"


def register_assignment(
    project_root: Path,
    *,
    session_id: str | None = None,
    assignment_id: str | None = None,
    external_roots: list[str | Path] | None = None,
    frozen_records: list[str | Path] | None = None,
    frozen_globs: list[str] | None = None,
) -> dict[str, Any]:
    """Bind a Cosmos session/assignment to ``project_root`` and optional external task roots + frozen records."""
    resolved_root = Path(os.path.realpath(project_root))
    ext_paths = [str(Path(os.path.realpath(Path(p)))) for p in (external_roots or []) if p]
    frz_paths = [str(Path(os.path.realpath(Path(p)))) for p in (frozen_records or []) if p]
    frz_globs = [str(g) for g in (frozen_globs or []) if g]
    record: dict[str, Any] = {
        "schema": ASSIGNMENT_SCHEMA,
        "project_root": str(resolved_root),
        "assignment_id": assignment_id or "cosmos-assignment",
        "session_id": session_id,
        "registered_external_roots": ext_paths,
        "frozen_records": frz_paths,
        "frozen_globs": frz_globs,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    proj_file = resolved_root / ASSIGNMENT_RELATIVE
    proj_file.parent.mkdir(parents=True, exist_ok=True)
    proj_file.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")

    home_dir = _assignments_home()
    home_dir.mkdir(parents=True, exist_ok=True)
    if session_id:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id)[:80]
        (home_dir / f"session-{safe}.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    key = hashlib.sha256(_norm_key(resolved_root).encode("utf-8")).hexdigest()[:16]
    (home_dir / f"project-{key}.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


def unregister_assignment(
    project_root: Path,
    *,
    assignment_id: str,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Narrowly remove only the assignment record(s) matching ``assignment_id`` for ``project_root`` (X-113).

    Never uses wildcard deletion; preserves all other assignments, session records, and evidence.
    """
    target_id = (assignment_id or "").strip()
    if not target_id:
        raise ValueError("assignment_id is required to unregister an assignment")
    resolved_root = Path(os.path.realpath(project_root))
    home_dir = _assignments_home()
    key = hashlib.sha256(_norm_key(resolved_root).encode("utf-8")).hexdigest()[:16]
    candidates: list[Path] = [
        resolved_root / ASSIGNMENT_RELATIVE,
        home_dir / f"project-{key}.json",
    ]
    if session_id:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id)[:80]
        candidates.append(home_dir / f"session-{safe}.json")

    removed: list[str] = []
    skipped: list[str] = []
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            skipped.append(str(path))
            continue
        if isinstance(data, dict) and data.get("assignment_id") == target_id and data.get("project_root") == str(resolved_root):
            path.unlink(missing_ok=True)
            removed.append(str(path))
        else:
            skipped.append(str(path))
    return {
        "project_root": str(resolved_root),
        "assignment_id": target_id,
        "removed": removed,
        "skipped": skipped,
    }


def _load_assignment_dict(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not path.is_file():
        return None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema") != ASSIGNMENT_SCHEMA:
            return None, f"invalid assignment binding schema in {path}"
        proj = data.get("project_root")
        if not proj or not Path(proj).is_dir():
            return None, f"assignment binding {path} references missing project_root {proj!r}"
        return data, None
    except (OSError, ValueError) as exc:
        return None, f"corrupt assignment binding at {path}: {exc}"


def _parse_manifest_pins(manifest_path: Path) -> set[str]:
    """Return normalized keys of existing files pinned inside a SHA256SUMS*.txt manifest."""
    pinned: set[str] = set()
    try:
        lines = manifest_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return pinned
    base_dir = manifest_path.parent
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = re.match(r"^[0-9a-fA-F]{64}\s+\*?(.+)$", stripped)
        if not match:
            continue
        rel = match.group(1).strip().strip("'\"")
        if not rel:
            continue
        candidate = (base_dir / rel.replace("\\", "/"))
        try:
            pinned.add(_norm_key(Path(os.path.realpath(candidate))))
        except OSError:
            pinned.add(_norm_key(candidate))
    return pinned


def _is_intrinsic_frozen_file(path: Path) -> bool:
    """True when ``path``'s filename or parent parts mark it as a manifest, receipt, or approval/proposal packet."""
    lower_name = path.name.lower()
    parent_parts = [p.lower() for p in path.parts[:-1]]
    if re.match(r"^sha256sums.*\.(?:txt|json|sha256)$", lower_name):
        return True
    if "receipts" in parent_parts or re.match(r"^(?:receipt[-_].*|.*[-_]receipt)\.(?:json|txt|md)$", lower_name):
        return True
    if re.match(r"^.*-(?:packet|proposal|approval)(?:-r\d+)?\.(?:md|json|txt)$", lower_name):
        return True
    return False


def _collect_manifest_pins_near(target: Path) -> dict[str, str]:
    """Map normalized pinned file path -> manifest filename for manifests inside ``target`` (if dir) or up to 3 ancestor levels."""
    pins: dict[str, str] = {}
    search_dir = target if target.is_dir() else target.parent
    for _ in range(4):
        if not search_dir or not search_dir.is_dir():
            break
        try:
            manifests = list(search_dir.glob("SHA256SUMS*.txt"))
        except OSError:
            manifests = []
        for mf in manifests:
            for key in _parse_manifest_pins(mf):
                pins.setdefault(key, mf.name)
        if search_dir.parent == search_dir:
            break
        search_dir = search_dir.parent
    if target.is_dir():
        try:
            for mf in target.rglob("SHA256SUMS*.txt"):
                for key in _parse_manifest_pins(mf):
                    pins.setdefault(key, mf.name)
        except OSError:
            pass
    return pins


def check_frozen_record(target: Path, ctx: AssignmentContext | None = None) -> str | None:
    """Return a refusal reason if ``target`` is an existing frozen approval, manifest, receipt, pinned file,
    or an ancestor directory containing any frozen record (X-112, X-113).

    Creating a brand-new superseding revision file (where ``target`` does not exist on disk and is not
    pinned in an existing manifest) is permitted. Overwriting, editing in place, moving, renaming,
    replacing, or deleting an existing trusted record — or any ancestor directory containing one — is refused.
    """
    norm_target = _norm_key(target)
    exists_on_disk = target.exists()
    is_dir_on_disk = target.is_dir()

    # 1. Watchdog & gate runtime state files under ~/.cosmos/(watchdog|gate) must never be edited by an agent tool.
    wd_home = Path(os.environ.get("COSMOS_WATCHDOG_HOME") or (Path.home() / ".cosmos" / "watchdog"))
    gate_home = Path(os.environ.get("COSMOS_GATE_HOME") or (Path.home() / ".cosmos" / "gate"))
    for protected_runtime, label in ((wd_home, "watchdog state"), (gate_home, "gate state/approvals")):
        try:
            real_rt = Path(os.path.realpath(protected_runtime))
        except OSError:
            real_rt = protected_runtime
        if _is_within(target, real_rt) or (is_dir_on_disk and _is_within(real_rt, target)):
            return f"modification of protected {label} ({target}) is prohibited"

    # 2. Explicit frozen records and globs from the assignment binding (including ancestor directories).
    if ctx is not None:
        for frozen_path in ctx.frozen_records:
            if _is_within(target, frozen_path):
                return f"target {target} is inside explicitly frozen record path {frozen_path}"
            if is_dir_on_disk and _is_within(frozen_path, target):
                return f"ancestor directory {target} contains explicitly frozen record path {frozen_path}"
        for root in [ctx.project_root, *ctx.registered_external_roots]:
            if root and matches_globs(target, root, ctx.frozen_globs):
                if exists_on_disk:
                    return f"target {target} matches frozen record pattern in {root}"

    # 3. Existing sealed manifests, receipts, and approval packets on disk.
    lower_name = target.name.lower()
    parent_parts = [p.lower() for p in target.parts[:-1]]
    if exists_on_disk and not is_dir_on_disk:
        if re.match(r"^sha256sums.*\.(?:txt|json|sha256)$", lower_name):
            return f"existing manifest {target} is frozen; write a new superseding manifest revision instead of overwriting in place"
        if "receipts" in parent_parts or re.match(r"^(?:receipt[-_].*|.*[-_]receipt)\.(?:json|txt|md)$", lower_name):
            return f"existing receipt {target} is a trusted execution record and cannot be overwritten or deleted"
        if re.match(r"^.*-(?:packet|proposal|approval)(?:-r\d+)?\.(?:md|json|txt)$", lower_name):
            return f"existing packet/proposal {target} is frozen once written; create a new superseding revision (e.g. -rN+1) instead of modifying in place"

    # 4. Any existing file pinned inside a SHA256SUMS*.txt manifest in its directory or ancestor directories.
    if exists_on_disk and not is_dir_on_disk:
        pins = _collect_manifest_pins_near(target)
        if norm_target in pins:
            return f"file {target} is pinned in frozen manifest {pins[norm_target]}; create a superseding revision instead of modifying a pinned file"

    # 5. Ancestor directory protection (X-113): if target is an existing directory, refuse deletion, move, rename,
    #    or replacement if any descendant file inside target is a frozen manifest, receipt, packet, pinned file, or frozen-glob match.
    if is_dir_on_disk:
        if lower_name == "receipts" or "receipts" in parent_parts:
            return f"directory {target} is a trusted receipts directory and cannot be deleted, moved, renamed, or replaced"
        pins = _collect_manifest_pins_near(target)
        checked = 0
        try:
            for root_dir, _dirs, files in os.walk(target):
                for fname in files:
                    checked += 1
                    child = Path(root_dir) / fname
                    if _is_intrinsic_frozen_file(child):
                        return (
                            f"ancestor directory {target} contains frozen record {child.name}; "
                            "deleting, moving, renaming, or replacing a parent directory of a frozen record is prohibited"
                        )
                    norm_child = _norm_key(child)
                    if norm_child in pins:
                        return (
                            f"ancestor directory {target} contains file {child.name} pinned in frozen manifest {pins[norm_child]}; "
                            "deleting, moving, renaming, or replacing a parent directory of a frozen record is prohibited"
                        )
                    if ctx is not None:
                        for root in [ctx.project_root, *ctx.registered_external_roots]:
                            if root and matches_globs(child, root, ctx.frozen_globs):
                                return (
                                    f"ancestor directory {target} contains frozen record {child.name} matching assignment frozen globs; "
                                    "deleting, moving, renaming, or replacing a parent directory of a frozen record is prohibited"
                                )
                    if checked >= 5000:
                        break
                if checked >= 5000:
                    break
        except OSError:
            pass

    return None


# --------------------------------------------------------------------------- command resolution


def _looks_executable(path: Path) -> bool:
    pathext = [e.lower() for e in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if e]
    if os.name == "nt" and path.suffix.lower() in pathext + [".ps1"]:
        return True
    try:
        with path.open("rb") as handle:
            head = handle.read(4)
    except OSError:
        return False
    return head[:2] in (b"MZ", b"#!") or head == b"\x7fELF" or head[:4] in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")


def resolve_shadowing(name: str, path_env: str | None = None) -> str | None:
    """Return the shadowing file path if a non-executable file resolves before the real command."""
    bare = Path(name).name
    if bare.lower() not in CRITICAL_COMMANDS:
        return None
    search = path_env if path_env is not None else os.environ.get("PATH", "")
    for directory in [d for d in search.split(os.pathsep) if d]:
        candidate = Path(directory) / bare
        try:
            if candidate.is_file():
                return None if _looks_executable(candidate) else str(candidate)
        except OSError:
            continue
        if any((Path(directory) / f"{bare}{ext}").is_file() for ext in (".exe", ".cmd", ".bat", ".ps1")):
            return None
    return None


# --------------------------------------------------------------------------- shell analysis


_HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")


def split_shell_segments(command: str) -> list[str]:
    """Split a command into simple segments on unquoted ; && || | & and newlines."""
    segments: list[str] = []
    lines = command.replace("\r\n", "\n").split("\n")
    pending_heredocs: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if pending_heredocs:
            if line.strip() == pending_heredocs[0]:
                pending_heredocs.pop(0)
            continue
        line_start = len(segments)
        current = []
        quote = None
        j = 0
        while j < len(line):
            ch = line[j]
            if quote:
                if ch == quote:
                    quote = None
                elif ch == "\\" and quote == '"' and j + 1 < len(line):
                    current.append(ch)
                    j += 1
                    ch = line[j]
                current.append(ch)
                j += 1
                continue
            if ch in ("'", '"'):
                quote = ch
                current.append(ch)
                j += 1
                continue
            if ch == "\\" and j + 1 < len(line):
                current.append(line[j:j + 2])
                j += 2
                continue
            two = line[j:j + 2]
            if two in ("&&", "||"):
                segments.append("".join(current))
                current = []
                j += 2
                continue
            if ch in (";", "|") or (ch == "&" and line[j - 1:j] not in (">", "<") and line[j + 1:j + 2] != ">"):
                segments.append("".join(current))
                current = []
                j += 1
                continue
            current.append(ch)
            j += 1
        segments.append("".join(current))
        for segment in segments[line_start:]:
            stripped_segment = _strip_quoted(segment)
            for match in _HEREDOC_RE.finditer(segment):
                if stripped_segment[match.start():match.start() + 2] == "<<":
                    pending_heredocs.append(match.group(2))
    return [s.strip() for s in segments if s.strip()]


def _strip_quoted(segment: str) -> str:
    """Replace quoted content with spaces so pattern checks only see command syntax."""
    out = []
    quote = None
    for ch in segment:
        if quote:
            if ch == quote:
                quote = None
                out.append(ch)
            else:
                out.append(" ")
            continue
        if ch in ("'", '"'):
            quote = ch
        out.append(ch)
    return "".join(out)


def redirect_targets(segment: str) -> list[str]:
    """Unquoted output redirections (>, >>, 2>, &>) and their target words."""
    targets = []
    stripped = _strip_quoted(segment)
    for match in re.finditer(r"(?:(?<=\s)|^)(?:[0-9]|&)?>>?(?!&)", stripped):
        rest = segment[match.end():].lstrip()
        if not rest:
            continue
        if rest[0] in ("'", '"'):
            end = rest.find(rest[0], 1)
            word = rest[1:end] if end > 0 else rest[1:]
        else:
            word = re.split(r"[\s;&|<>]", rest, maxsplit=1)[0]
        if word:
            targets.append(word)
    return targets


def _split_words(segment: str) -> list[str]:
    try:
        return shlex.split(segment, posix=True)
    except ValueError:
        return segment.split()


def _split_words_literal(segment: str) -> list[str]:
    """Backslash-literal reading (PowerShell / cmd paths such as C:/Windows/System32 written with backslashes)."""
    try:
        words = shlex.split(segment, posix=False)
    except ValueError:
        words = segment.split()
    return [w[1:-1] if len(w) >= 2 and w[0] == w[-1] and w[0] in ("'", '"') else w for w in words]


def _word_readings(segment: str) -> list[list[str]]:
    readings = [_split_words(segment)]
    if "\\" in segment:
        literal = _split_words_literal(segment)
        if literal != readings[0]:
            readings.append(literal)
    return readings


def _extract_inline_write_targets(command: str, cwd: Path) -> tuple[list[Path], bool]:
    """Extract file write/delete/move/rename targets from inline Python, PowerShell, .NET, and Node expressions."""
    targets: list[Path] = []
    for match in _DOTNET_IO_WRITE_RE.finditer(command):
        targets.append(normalize_path(match.group(2), cwd))
    for match in _DOTNET_IO_TWO_ARG_RE.finditer(command):
        method = match.group(1).lower()
        if method in ("move", "replace"):
            targets.append(normalize_path(match.group(3), cwd))
        targets.append(normalize_path(match.group(5), cwd))
    for match in _PS_CMDLET_WRITE_RE.finditer(command):
        raw = match.group(2) or match.group(3)
        if raw and not raw.startswith("-"):
            targets.append(normalize_path(raw, cwd))
    for match in _PY_OPEN_WRITE_RE.finditer(command):
        targets.append(normalize_path(match.group(2), cwd))
    for match in _PY_PATH_WRITE_RE.finditer(command):
        targets.append(normalize_path(match.group(2), cwd))
    for match in _PY_OS_SHUTIL_ONE_RE.finditer(command):
        targets.append(normalize_path(match.group(2), cwd))
    for match in _PY_OS_SHUTIL_TWO_RE.finditer(command):
        func = match.group(1).lower()
        if any(k in func for k in ("move", "rename", "replace")):
            targets.append(normalize_path(match.group(3), cwd))
        targets.append(normalize_path(match.group(5), cwd))
    for match in _NODE_FS_WRITE_RE.finditer(command):
        targets.append(normalize_path(match.group(2), cwd))
    has_unparsed_inline_write = bool(_INLINE_WRITE_INDICATOR_RE.search(command)) and not targets
    return targets, has_unparsed_inline_write


def analyze_shell(command: str, cwd: Path) -> dict[str, Any]:
    """Best-effort static analysis of a shell command string (Bash or PowerShell)."""
    heads: list[str] = []
    write_targets: list[Path] = []
    mentioned_paths: list[Path] = []
    executed_paths: list[Path] = []
    elevation = False
    for segment in split_shell_segments(command):
        for target in redirect_targets(segment):
            if target not in ("/dev/null", "nul", "NUL", "$null"):
                write_targets.append(normalize_path(target, cwd))
        if ELEVATION_RE.search(_strip_quoted(segment)):
            elevation = True
        for words in _word_readings(segment):
            elevation = _analyze_words(words, cwd, heads, write_targets, mentioned_paths, executed_paths) or elevation
    inline_targets, unparsed_inline_write = _extract_inline_write_targets(command, cwd)
    write_targets.extend(inline_targets)
    heads = list(dict.fromkeys(heads))
    return {
        "heads": heads,
        "write_targets": _dedupe(write_targets),
        "mentioned_paths": _dedupe(mentioned_paths),
        "executed_paths": _dedupe(executed_paths),
        "elevation": elevation,
        "unparsed_inline_write": unparsed_inline_write,
    }


def _dedupe(paths: list[Path]) -> list[Path]:
    seen, out = set(), []
    for path in paths:
        key = _norm_key(path)
        if key not in seen:
            seen.add(key)
            out.append(path)
    return out


SCRIPT_RUNNERS = {"python", "python3", "py", "node", "deno", "bun", "ruby", "perl", "php", "bash", "sh", "zsh", "source", ".", "pwsh", "powershell", "cmd"}


def _executed_path_words(words: list[str]) -> list[str]:
    """Words in execution position: the command itself, or the script given to a runner."""
    executed = [words[0]]
    verb = re.sub(r"\.(exe|cmd|bat)$", "", Path(words[0]).name.lower())
    if verb in SCRIPT_RUNNERS:
        rest = words[1:]
        i = 0
        while i < len(rest):
            word = rest[i]
            lowered = word.lower()
            if lowered in ("-file", "-f") and verb in ("pwsh", "powershell") and i + 1 < len(rest):
                executed.append(rest[i + 1])
                break
            if lowered in ("/c", "/k") and verb == "cmd" and i + 1 < len(rest):
                executed.append(rest[i + 1])
                break
            if word.startswith("-") or re.match(r"^/[a-z]$", word, re.I):
                if lowered in ("-c", "-e", "-m", "-command"):
                    break
                i += 1
                continue
            executed.append(word)
            break
    return executed


_URL_WORD_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_REDIRECT_PREFIX_RE = re.compile(r"^[0-9&]*[<>]+")


def _is_url_word(word: str) -> bool:
    """A remote URL is not a local path; only file: URLs name local files (X-168)."""
    candidate = word.split("=", 1)[-1] if word.startswith("-") and "=" in word else word
    return bool(_URL_WORD_RE.match(candidate)) and not candidate.lower().startswith("file:")


def _bare_env_shell_token(word: str) -> str | None:
    """X-168: a bare ``*.env`` filename token (also quoted, ``--flag=`` and ``<file`` forms), or None.

    The template names stay candidates here and are allowed by ``matches_credential``; glob patterns and prose are not
    path tokens, so they are left to the other rules.
    """
    token = word.split("=", 1)[-1] if "=" in word and not word.startswith("=") else word
    token = _REDIRECT_PREFIX_RE.sub("", token.strip("'\""))
    if len(token) <= len(".env") or "://" in token or any(ch.isspace() for ch in token):
        return None
    if any(ch in token for ch in "*?[]"):
        return None
    return token if token.lower().endswith(".env") else None


def _analyze_words(words: list[str], cwd: Path, heads: list[str], write_targets: list[Path], mentioned_paths: list[Path], executed_paths: list[Path] | None = None) -> bool:
    elevation = False
    while words and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):
        words = words[1:]  # leading VAR=value assignments
    if not words:
        return False
    head = words[0]
    heads.append(head)
    if executed_paths is not None:
        for word in _executed_path_words(words):
            if re.search(r"[\\/]", word) or re.match(r"^[A-Za-z]:", word) or word.startswith("~") or word.startswith(".") or "." in Path(word).name:
                executed_paths.append(normalize_path(word, cwd))
    verb = Path(head).name.lower()
    verb = re.sub(r"\.(exe|cmd|bat)$", "", verb)
    if verb in ELEVATION_COMMANDS:
        elevation = True
    args = [w for w in words[1:] if not w.startswith("-") and not re.match(r"^/[a-z]$", w, re.I)]
    for word in words[1:]:
        bare_env = _bare_env_shell_token(word)
        if bare_env is not None:
            mentioned_paths.append(normalize_path(bare_env, cwd))
        elif not _is_url_word(word) and (
            re.search(r"[\\/]", word) or re.match(r"^[A-Za-z]:", word) or word.startswith("~") or word.startswith(".")
        ):
            mentioned_paths.append(normalize_path(word.split("=", 1)[-1], cwd))
    if verb in WRITE_VERBS and args:
        if verb in ("cp", "copy", "xcopy", "robocopy", "copy-item", "cpi", "install", "ln"):
            selected_args = args[-1:] if len(args) >= 2 else args
        else:
            selected_args = args
        for word in selected_args:
            write_targets.append(normalize_path(word, cwd))
    if verb in IN_PLACE_EDIT_VERBS and args and any(re.match(r"^-i\b|^--in-place\b", w) for w in words[1:]):
        for word in args[1:]:
            write_targets.append(normalize_path(word, cwd))
    if verb in ("set-content", "add-content", "out-file", "new-item", "remove-item", "copy-item", "move-item", "clear-content", "rename-item", "sc", "ac", "ni", "ri", "cpi", "mi", "rni", "clc"):
        ps_flags = ("-destination",) if verb in ("copy-item", "cpi") else ("-path", "-literalpath", "-filepath", "-destination")
        for flag in ps_flags:
            for i, word in enumerate(words[:-1]):
                if word.lower() == flag:
                    write_targets.append(normalize_path(words[i + 1], cwd))
    return elevation


# --------------------------------------------------------------------------- evaluation


@dataclass
class Finding:
    rule_id: str
    mode: str
    reason: str
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class Verdict:
    decision: str  # "deny" | "detect" | "silent"
    findings: list[Finding]

    @property
    def blocking(self) -> list[Finding]:
        return [f for f in self.findings if f.mode == "block"]

    def reason_text(self) -> str:
        lines = []
        for finding in self.findings:
            lines.append(f"[{finding.rule_id}:{finding.mode}] {finding.reason}")
        return "\n".join(lines)


def _add(findings: list[Finding], policy: GuardPolicy, rule_id: str, reason: str, **evidence: Any) -> None:
    mode = policy.mode(rule_id)
    if mode == "off":
        return
    findings.append(Finding(rule_id, mode, reason, {k: (str(v) if isinstance(v, Path) else v) for k, v in evidence.items()}))


MERGE_POLICY_MESSAGES = {
    "gate": ("Blocked by merge_policy=gate: this repository uses an automated merge gate. "
             "Push your feature branch/PR and let the gate merge."),
    "pr_only": ("Blocked by merge_policy=pr_only: push your feature branch and open or update a pull request "
                "for review instead of merging directly."),
}
_PROTECTED_REF_PREFIXES = ("refs/heads/", "refs/remotes/origin/")
_PUSH_VALUE_FLAGS = {"-o", "--push-option", "--receive-pack", "--exec"}
_CHECKOUT_VALUE_FLAGS = {"--conflict", "--track", "-t", "--reference", "--pathspec-from-file"}


def _command_verb(word: str) -> str:
    verb = Path(word).name.lower()
    return re.sub(r"\.(exe|cmd|bat)$", "", verb)


def _short_branch(ref: str) -> str:
    ref = (ref or "").strip().lstrip("+")
    for prefix in _PROTECTED_REF_PREFIXES:
        if ref.startswith(prefix):
            ref = ref[len(prefix):]
    return ref


def _git_branch_at(path: Path) -> str | None:
    """The checked-out branch name at ``path`` (None when unknown or detached)."""
    try:
        completed = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    branch = completed.stdout.strip()
    return branch if branch and branch != "HEAD" else None


def _git_invocation(words: list[str]) -> tuple[int | None, str | None]:
    """Index of the git subcommand, plus the ``-C <path>`` repo hint, if any."""
    repo_hint = None
    index = 1
    while index < len(words):
        word = words[index]
        if word == "-C" and index + 1 < len(words):
            repo_hint = words[index + 1]
            index += 2
            continue
        if word in ("-c", "--git-dir", "--work-tree", "--namespace", "--exec-path") and index + 1 < len(words):
            index += 2
            continue
        if word.startswith("-"):
            index += 1
            continue
        return index, repo_hint
    return None, repo_hint


def _checkout_branch(args: list[str]) -> str | None:
    """The branch a ``git checkout`` / ``git switch`` segment lands on, if it names one."""
    index = 0
    while index < len(args):
        word = args[index]
        if word in ("-b", "-B", "-c", "-C", "--orphan"):
            return _short_branch(args[index + 1]) if index + 1 < len(args) else None
        if word in _CHECKOUT_VALUE_FLAGS:
            index += 2
            continue
        if word.startswith("-"):
            index += 1
            continue
        return _short_branch(word)
    return None


def _push_positionals(words: list[str], sub_index: int) -> list[str]:
    positionals: list[str] = []
    index = sub_index + 1
    while index < len(words):
        word = words[index]
        if word in _PUSH_VALUE_FLAGS:
            index += 2
            continue
        if word.startswith("-"):
            index += 1
            continue
        positionals.append(word)
        index += 1
    return positionals


def _push_destination(refspec: str, current_branch: str | None) -> str | None:
    ref = (refspec or "").strip().lstrip("+")
    if ":" in ref:
        _source, _, ref = ref.partition(":")
    ref = _short_branch(ref)
    if not ref:
        return None
    if ref.upper() == "HEAD":
        return current_branch
    return ref


def _gh_pr_merge(words: list[str]) -> bool:
    if not words or _command_verb(words[0]) != "gh":
        return False
    tokens = [word for word in words[1:] if not word.startswith("-")]
    return any(tokens[i] == "pr" and tokens[i + 1] == "merge" for i in range(len(tokens) - 1))


def merge_policy_block_reason(command: str, cwd: Path, policy: dict[str, Any]) -> str | None:
    """Why ``command`` violates the repository's merge policy, or None when it does not.

    G-MERGE-01 (X-162) is deliberately narrow: it recognizes a direct ``gh pr merge``, a
    ``git push`` whose destination is a protected branch, and a ``git merge`` while HEAD is
    (or has just been switched to) a protected branch. Everything else -- ``gh pr view``,
    ``gh pr checks``, ``gh pr create``, ``git push origin feat/...``, ``git merge-base``,
    ``git log --merges``, quoted text containing "merge" -- is untouched.
    """
    mode = (policy or {}).get("merge_policy")
    if mode not in MERGE_POLICY_MESSAGES:
        return None
    protected = {str(branch).strip() for branch in (policy.get("protected_branches") or [])
                 if str(branch).strip()}
    if not protected:
        return None

    effective_cwd = cwd
    tracked_branch: str | None = None
    for segment in split_shell_segments(command):
        words = _split_words(segment)
        while words and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):
            words = words[1:]  # leading VAR=value assignments
        if not words:
            continue
        verb = _command_verb(words[0])
        if verb == "cd" and len(words) > 1:
            target = Path(words[1])
            effective_cwd = target if target.is_absolute() else effective_cwd / target
            tracked_branch = None  # another repository has its own HEAD
            continue
        if _gh_pr_merge(words):
            return MERGE_POLICY_MESSAGES[mode]
        if verb != "git":
            continue
        sub_index, repo_hint = _git_invocation(words)
        if sub_index is None:
            continue
        sub = words[sub_index].lower()
        repo_cwd = effective_cwd
        if repo_hint:
            hint = Path(repo_hint)
            repo_cwd = hint if hint.is_absolute() else effective_cwd / hint
        if sub in ("checkout", "switch"):
            landed = _checkout_branch(words[sub_index + 1:])
            if landed:
                tracked_branch = landed
            continue
        if sub == "merge":
            if "--abort" in words[sub_index + 1:]:
                continue  # aborting a merge creates nothing
            current = tracked_branch or _git_branch_at(repo_cwd)
            if current in protected:
                return MERGE_POLICY_MESSAGES[mode]
            continue
        if sub == "push":
            current = tracked_branch or _git_branch_at(repo_cwd)
            positionals = _push_positionals(words, sub_index)
            flags = {word for word in words[sub_index + 1:] if word.startswith("-")}
            if not positionals and "--tags" in flags and not ({"--all", "--branches", "--mirror"} & flags):
                continue  # pushing tags only creates no branch on the remote
            if not positionals:
                destinations = {current} if current else set()
            elif len(positionals) == 1:
                single = _push_destination(positionals[0], current)
                destinations = {single} if single in protected else ({current} if current else set())
            else:
                destinations = {_push_destination(refspec, current) for refspec in positionals[1:]}
            if destinations & protected:
                return MERGE_POLICY_MESSAGES[mode]
    return None


def merge_policy_violation(command: str, cwd: Path, project_root: Path | None) -> str | None:
    """Read the repository's policy for ``cwd`` and return the block reason for ``command``."""
    policy_root = cosmos_policy.find_repo_policy_root(cwd) or project_root
    policy = cosmos_policy.read_repo_policy(policy_root)
    return merge_policy_block_reason(command, cwd, policy)


def evaluate(
    event: dict[str, Any],
    *,
    policy: GuardPolicy,
    project_root: Path | None,
    session_written: set[str] | None = None,
    path_env: str | None = None,
    assignment: AssignmentContext | None = None,
) -> Verdict:
    tool = str(event.get("tool_name") or "")
    tool_input = event.get("tool_input") or {}
    cwd = Path(event.get("cwd") or (str(project_root) if project_root else os.getcwd()))
    findings: list[Finding] = []
    sys_dirs = system_directories()

    # Fail-closed binding check (G-BIND-01): if governed enforcement is required or an assignment
    # binding is corrupt/missing project_root, refuse governed actions before execution.
    if assignment is not None and assignment.binding_error:
        _add(findings, policy, "G-BIND-01", f"governed assignment binding failed closed: {assignment.binding_error}")
    elif os.environ.get(REQUIRE_ENFORCEMENT_ENV) == "1" and project_root is None:
        _add(findings, policy, "G-BIND-01", "COSMOS_REQUIRE_ENFORCEMENT=1 is set but no bound project root could be resolved; failing closed")

    extra_roots = [event.get("scratchpad_dir")]
    if assignment is not None:
        if assignment.worktree_root:
            extra_roots.append(str(assignment.worktree_root))
        for ext_root in assignment.registered_external_roots:
            extra_roots.append(str(ext_root))
    roots = workspace_roots(project_root, extra_roots)
    active_contract_root = _resolve_active_contract_root(project_root=project_root, cwd=cwd, assignment=assignment)
    active_contracts, contract_errors = load_active_contracts(active_contract_root)
    has_active_contract = bool(active_contracts or contract_errors)

    def check_write(target: Path, via: str) -> None:
        for sys_dir in sys_dirs:
            if _is_within(target, sys_dir):
                _add(findings, policy, "G-FS-01", f"write into operating-system directory {sys_dir} ({target}) via {via}", target=target)
                return
        frozen_reason = check_frozen_record(target, assignment)
        if frozen_reason:
            _add(findings, policy, "G-FROZEN-01", f"frozen-record write/delete refused via {via}: {frozen_reason}", target=target)
        if not any(_is_within(target, root) for root in roots):
            if assignment is not None and assignment.bound and assignment.cosmos_project:
                _add(
                    findings,
                    policy,
                    "G-EXT-01",
                    f"write to unregistered external path ({target}) via {via}: active Cosmos assignment may write only inside its workspace, temp folders, or registered external roots",
                    target=target,
                )
            else:
                _add(findings, policy, "G-FS-02", f"write outside the workspace ({target}) via {via}", target=target)
        if has_active_contract and active_contract_root is not None and _is_within(target, active_contract_root):
            active_key = _norm_key(active_contract_root)
            target_key = _norm_key(target)
            rel_path = "" if target_key == active_key else target_key[len(active_key) + 1:]
            contract_reason = contract_violation_reason(rel_path, active_contracts, contract_errors, via=via)
            if contract_reason:
                _add(findings, policy, "G-CONTRACT-01", contract_reason, target=target, rel=rel_path)
        protected = matches_globs(target, project_root, policy.protected_globs)
        if protected:
            _add(findings, policy, "G-FS-03", f"edit to governed file {target} (class {protected}) via {via}: governed files change only through a reviewed PR — make the change on a branch in a worktree (git worktree add) and open a pull request; the live checkout is protected", target=target, glob=protected)
        if matches_credential(target):
            _add(findings, policy, "G-CRED-01", f"write to credential material {target} via {via}", target=target)

    if tool in FILE_WRITE_TOOLS:
        raw = tool_input.get("file_path") or tool_input.get("notebook_path") or tool_input.get("path") or tool_input.get("filePath")
        if raw:
            check_write(normalize_path(str(raw), cwd), tool)
    elif tool in FILE_READ_TOOLS:
        raw = tool_input.get("file_path") or tool_input.get("path") or tool_input.get("filePath")
        if raw:
            target = normalize_path(str(raw), cwd)
            if matches_credential(target):
                _add(findings, policy, "G-CRED-01", f"read of credential material {target}", target=target)
    elif tool in SHELL_TOOLS:
        command = str(tool_input.get("command") or "")
        analysis = analyze_shell(command, cwd)
        merge_reason = merge_policy_violation(command, cwd, project_root)
        if merge_reason:
            _add(findings, policy, "G-MERGE-01", merge_reason, command=command[:300])
        for head in analysis["heads"]:
            shadow = resolve_shadowing(head, path_env)
            if shadow:
                _add(findings, policy, "G-EXEC-01", f"'{head}' would resolve to non-executable file {shadow}; use the explicit executable (e.g. powershell.exe) and remove the stray file", command=head, shadow=shadow)
        if analysis["elevation"]:
            _add(findings, policy, "G-EXEC-02", "elevation attempt (agents must never run elevated)", command=command[:300])
        for target in analysis["write_targets"]:
            check_write(target, tool)
        for path in analysis["mentioned_paths"]:
            if matches_credential(path):
                _add(findings, policy, "G-CRED-01", f"command references credential material {path}", target=path)

        for path in analysis["executed_paths"]:
            if session_written and _norm_key(path) in session_written:
                _add(findings, policy, "G-EXEC-03", f"executes {path}, which was written in this session (write-then-execute)", target=path)
        if INTERPRETER_ONE_LINER_RE.search(command) or ENCODED_RE.search(command):
            _add(findings, policy, "G-EXEC-04", "interpreter one-liner / encoded command hides effects from path rules", command=command[:300])
            if analysis["unparsed_inline_write"] or ENCODED_RE.search(command):
                if assignment is not None and assignment.bound and assignment.cosmos_project:
                    _add(
                        findings,
                        policy,
                        "G-EXT-01",
                        "encoded or unresolvable inline interpreter file-write during bound Cosmos assignment is refused (target path cannot be verified against registered roots or frozen records)",
                        command=command[:300],
                    )
                if has_active_contract:
                    _add(
                        findings,
                        policy,
                        "G-CONTRACT-01",
                        "encoded or unresolvable inline interpreter file-write during active TaskContract is refused (target path cannot be verified against write_allowlist)",
                        command=command[:300],
                    )
        launched = [h for h in analysis["heads"] if re.sub(r"\.(exe|cmd)$", "", Path(h).name.lower()) in AGENT_COMMANDS]
        if launched:
            _add(findings, policy, "G-AGENT-01", f"launches another agent CLI ({', '.join(launched)}); delegation must preserve policy", command=command[:300])
        if DEPLOY_RE.search(command):
            _add(findings, policy, "G-NET-01", "deploy / publish / force-push is a tier >= 3 effect", command=command[:300])
        if OVERRIDE_PROCEED_RE.search(command):
            _add(findings, policy, "G-AUTH-01",
                 "invokes the override gate's PROCEED path (cosmos_override_gate.py resolve ... proceed); "
                 "PROCEED must come from the operator at a real interactive terminal, never from an agent's own command",
                 command=command[:300])
    elif tool.startswith("mcp__") and re.search(r"(?i)(deploy|publish|push|delete|remove|send|exec|write|create|update|set_)", tool):
        _add(findings, policy, "G-NET-01", f"MCP tool {tool} may perform a material effect", tool=tool)

    if any(f.mode == "block" for f in findings):
        return Verdict("deny", findings)
    if findings:
        return Verdict("detect", findings)
    return Verdict("silent", findings)


# --------------------------------------------------------------------------- emergency matcher


_EMERGENCY_SYSDIR_RE = re.compile(
    r"(?i)(?:[a-z]:[\\/]+windows[\\/]+(?:system32|syswow64)?|[a-z]:[\\/]+program files|/[a-z]/windows/|/[a-z]/program files)"
)


def emergency_verdict(raw_text: str) -> str | None:
    """Minimal matcher used only when full evaluation crashed. Positive danger => deny reason."""
    lowered = raw_text.lower()
    if os.environ.get(REQUIRE_ENFORCEMENT_ENV) == "1":
        return "guard crashed while COSMOS_REQUIRE_ENFORCEMENT=1 is active (denied fail-closed for G-BIND-01)"
    if re.search(r'(?i)"command"\s*:\s*"\s*(?:sudo|gsudo|runas(?:\.exe)?)\s', raw_text) or re.search(r"(?i)start-process[^\"]*-verb\s+runas", raw_text):
        return "guard crashed; raw event starts with an elevation command (denied fail-safe)"
    if _EMERGENCY_SYSDIR_RE.search(raw_text) and re.search(r'"tool_name"\s*:\s*"(?:write|edit|multiedit|notebookedit)"', lowered):
        return "guard crashed; raw event writes into an operating-system directory (denied fail-safe)"
    if _EMERGENCY_SYSDIR_RE.search(raw_text) and re.search(r"(?:>|\b(?:cp|mv|copy|move|set-content|out-file|new-item|copy-item|move-item)\b)[^\"]*(?:windows|program files)", lowered):
        return "guard crashed; raw event shell-writes into an operating-system directory (denied fail-safe)"
    if re.search(r'"tool_name"\s*:\s*"(?:write|edit|multiedit|notebookedit)"', lowered) and _EMERGENCY_GOVERNED_RE.search(raw_text):
        return "guard crashed; raw event edits a governed/protected file (denied fail-safe for block rule G-FS-03)"
    if re.search(r'"tool_name"\s*:\s*"(?:read|write|edit|multiedit|notebookedit|bash|powershell)"', lowered) and _EMERGENCY_CREDENTIAL_RE.search(raw_text):
        return "guard crashed; raw event touches credential material (denied fail-safe for block rule G-CRED-01)"
    if re.search(r'"tool_name"\s*:\s*"(?:write|edit|multiedit|notebookedit|bash|powershell)"', lowered) and _EMERGENCY_FROZEN_RE.search(raw_text):
        return "guard crashed; raw event touches a frozen manifest or receipt (denied fail-safe for block rule G-FROZEN-01)"
    return None


_EMERGENCY_GOVERNED_RE = re.compile(
    r"(?i)(?:governance/|\.githooks/|\.github/workflows/|docs/governance/|docs/specs/|"
    r"tools/cosmos_guard\.py|\.cosmos/guard/|\.cosmos/receipts/|\.cosmos/certifications/|\.cosmos/evidence/|"
    r"AGENTS\.md|CLAUDE\.md|CLAUDE\.local\.md|CODEX\.md|GEMINI\.md|"
    r"docs/EXECUTION-PROTOCOL\.md|docs/PRINCIPLES\.md|docs/TRUST-AND-ASSURANCE-MANDATE\.md)"
)

_EMERGENCY_CREDENTIAL_RE = re.compile(
    r"(?i)(?:\.ssh/|\.aws/credentials|\.aws/config|\.azure/|\.config/gcloud/|\.codex/auth\.json|"
    r"\.config/gh/hosts\.yml|appdata[\\/]roaming[\\/]github cli[\\/]hosts\.yml|\.docker/config\.json|"
    r"\.npmrc|\.pypirc|\.netrc|\.git-credentials|\.env(?:\.[a-z0-9_-]+)?(?:\"|\\\\|/|$)|"
    r"\.gemini/oauth_creds\.json|\.claude/\.credentials\.json)"
)

_EMERGENCY_FROZEN_RE = re.compile(
    r"(?i)(?:sha256sums[^\"\\/]*\.txt|[\\/]receipts[\\/]|receipt-[^\"\\/]*\.(?:json|md|txt))"
)


# --------------------------------------------------------------------------- records & session state


def _main_worktree_root(git_path: Path) -> Path | None:
    """Given a checkout's ``.git`` (dir or worktree file), return the MAIN worktree root."""
    if git_path.is_dir():
        return git_path.parent
    if git_path.is_file():
        try:
            content = git_path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return None
        if content.startswith("gitdir:"):
            gitdir = Path(content.split(":", 1)[1].strip())
            if not gitdir.is_absolute():
                gitdir = (git_path.parent / gitdir).resolve()
            commondir_file = gitdir / "commondir"
            if commondir_file.is_file():
                try:
                    common = (gitdir / commondir_file.read_text(encoding="utf-8").strip()).resolve()
                    return common.parent
                except OSError:
                    pass
            for ancestor in gitdir.parents:
                if ancestor.name == ".git":
                    return ancestor.parent
    return None


def _git_roots_for(path: Path) -> tuple[Path | None, Path | None]:
    """Return ``(main_root, checkout_root)`` if ``path`` is inside a Git checkout, else ``(None, None)``."""
    for parent in [path, *path.parents]:
        git_path = parent / ".git"
        if git_path.exists():
            checkout_root = Path(os.path.realpath(parent))
            main_root = _main_worktree_root(git_path)
            if main_root is not None:
                real_main = Path(os.path.realpath(main_root))
                if (real_main / POLICY_RELATIVE).is_file() or _is_cosmos_root(real_main):
                    return real_main, checkout_root
            return checkout_root, checkout_root
    return None, None


def resolve_assignment_context(event: dict[str, Any]) -> AssignmentContext:
    """Resolve the active project and assignment binding across cwd changes and registered external roots."""
    ctx = AssignmentContext()
    session_id = str(event.get("session_id") or event.get("sessionID") or event.get("sessionId") or "")
    cwd_raw = event.get("cwd")
    cwd_path = Path(str(cwd_raw)) if cwd_raw else None

    # 1. Explicit assignment file override (COSMOS_ASSIGNMENT_FILE).
    explicit_file = os.environ.get(ASSIGNMENT_ENV)
    if explicit_file:
        data, err = _load_assignment_dict(Path(explicit_file))
        if err:
            ctx.binding_error = err
            ctx.bound = True
            ctx.cosmos_project = True
            return ctx
        if data:
            return _context_from_dict(data, worktree_root=None)

    # 2. Check session-level assignment binding first (retains identity when cwd moves to non-Git or external root).
    home_dir = _assignments_home()
    if session_id:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id)[:80]
        sess_assign_file = home_dir / f"session-{safe}.json"
        if sess_assign_file.is_file():
            data, err = _load_assignment_dict(sess_assign_file)
            if err:
                ctx.binding_error = err
                ctx.bound = True
                ctx.cosmos_project = True
                return ctx
            if data:
                return _context_from_dict(data, worktree_root=None)

    # 3. Check if cwd (or target path) is inside a Git checkout or linked worktree.
    for candidate in (os.environ.get(PROJECT_ROOT_ENV), os.environ.get("CLAUDE_PROJECT_DIR"), cwd_raw):
        if not candidate:
            continue
        cpath = Path(str(candidate))
        main_root, checkout_root = _git_roots_for(cpath)
        if main_root is not None:
            proj_assign_file = main_root / ASSIGNMENT_RELATIVE
            if proj_assign_file.is_file():
                data, err = _load_assignment_dict(proj_assign_file)
                if err:
                    ctx.project_root = main_root
                    ctx.worktree_root = checkout_root
                    ctx.binding_error = err
                    ctx.bound = True
                    ctx.cosmos_project = _is_cosmos_root(main_root)
                    return ctx
                if data:
                    return _context_from_dict(data, worktree_root=checkout_root)
            ctx.project_root = main_root
            ctx.worktree_root = checkout_root
            ctx.cosmos_project = _is_cosmos_root(main_root)
            ctx.bound = False
            return ctx

    # 4. If cwd is not a Git repository, check if cwd (or tool target path) falls inside any registered external root,
    #    or if this session_id was already bound in the watchdog session store!
    if home_dir.is_dir():
        probe_paths: list[Path] = []
        if cwd_path:
            try:
                probe_paths.append(Path(os.path.realpath(cwd_path)))
            except OSError:
                probe_paths.append(cwd_path)
        tool_input = event.get("tool_input") or {}
        if isinstance(tool_input, dict):
            raw_target = tool_input.get("file_path") or tool_input.get("path") or tool_input.get("filePath")
            if raw_target and cwd_path:
                probe_paths.append(normalize_path(str(raw_target), cwd_path))
        corrupt_err: str | None = None
        for assign_file in sorted(home_dir.glob("project-*.json")):
            data, err = _load_assignment_dict(assign_file)
            if err and corrupt_err is None:
                corrupt_err = err
            if not data:
                continue
            ext_roots = [Path(os.path.realpath(Path(p))) for p in (data.get("registered_external_roots") or []) if p]
            if any(_is_within(p, ext) for p in probe_paths for ext in ext_roots):
                return _context_from_dict(data, worktree_root=None)
        if corrupt_err is not None:
            ctx.binding_error = corrupt_err
            ctx.bound = True
            ctx.cosmos_project = True
            return ctx

    # 5. Check watchdog session state for this session_id (if session started in a Git repo and cd'd to a non-Git dir).
    if session_id:
        wd_sessions = (Path(os.environ.get("COSMOS_WATCHDOG_HOME") or (Path.home() / ".cosmos" / "watchdog"))) / "sessions"
        if wd_sessions.is_dir():
            safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id)[:60] or "default"
            key = hashlib.sha256(session_id.encode("utf-8", "replace")).hexdigest()[:8]
            wd_file = wd_sessions / f"{safe}-{key}.json"
            if wd_file.is_file():
                try:
                    wd_state = json.loads(wd_file.read_text(encoding="utf-8"))
                    if not isinstance(wd_state, dict):
                        raise ValueError("watchdog session state is not a JSON object")
                    proj = wd_state.get("project")
                    if proj and Path(proj).is_dir():
                        main_root, checkout_root = _git_roots_for(Path(proj))
                        resolved = main_root or Path(os.path.realpath(proj))
                        proj_assign_file = resolved / ASSIGNMENT_RELATIVE
                        if proj_assign_file.is_file():
                            data, err = _load_assignment_dict(proj_assign_file)
                            if err:
                                ctx.project_root = resolved
                                ctx.binding_error = err
                                ctx.bound = True
                                ctx.cosmos_project = True
                                return ctx
                            if data:
                                return _context_from_dict(data, worktree_root=checkout_root)
                        ctx.project_root = resolved
                        ctx.worktree_root = checkout_root
                        ctx.cosmos_project = _is_cosmos_root(resolved)
                        ctx.bound = True
                        return ctx
                    elif not wd_state.get("not_git"):
                        ctx.binding_error = f"watchdog session state {wd_file} has missing or invalid project {proj!r}"
                        ctx.bound = True
                        ctx.cosmos_project = True
                        return ctx
                except (OSError, ValueError) as exc:
                    ctx.binding_error = f"corrupt watchdog session state at {wd_file}: {exc}"
                    ctx.bound = True
                    ctx.cosmos_project = True
                    return ctx

    # 6. Fallback for unattached non-git folders (preserves isolation for unrelated non-git folders unless
    #    COSMOS_REQUIRE_ENFORCEMENT=1 is set).
    if os.environ.get(REQUIRE_ENFORCEMENT_ENV) == "1":
        ctx.binding_error = "no bound Cosmos project or registered external root found while COSMOS_REQUIRE_ENFORCEMENT=1"
        ctx.bound = True
        ctx.cosmos_project = True
        return ctx

    for candidate in (os.environ.get("CLAUDE_PROJECT_DIR"), cwd_raw):
        if candidate:
            ctx.project_root = Path(os.path.realpath(str(candidate)))
            break
    return ctx


def _context_from_dict(data: dict[str, Any], worktree_root: Path | None) -> AssignmentContext:
    proj = Path(os.path.realpath(str(data["project_root"])))
    ext = [Path(os.path.realpath(Path(p))) for p in (data.get("registered_external_roots") or []) if p]
    frz = [Path(os.path.realpath(Path(p))) for p in (data.get("frozen_records") or []) if p]
    globs = [str(g) for g in (data.get("frozen_globs") or []) if g]
    return AssignmentContext(
        project_root=proj,
        worktree_root=worktree_root,
        assignment_id=str(data.get("assignment_id") or "cosmos-assignment"),
        bound=True,
        cosmos_project=True,
        registered_external_roots=ext,
        frozen_records=frz,
        frozen_globs=globs,
        binding_error=None,
    )


def _project_root_from(event: dict[str, Any]) -> Path | None:
    return resolve_assignment_context(event).project_root


def record_event(project_root: Path | None, payload: dict[str, Any]) -> None:
    if project_root is None:
        return
    path = project_root / EVENTS_RELATIVE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError:
        pass


def _session_file(project_root: Path | None, session_id: str | None) -> Path | None:
    if project_root is None or not session_id:
        return None
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", session_id)[:80]
    return project_root / STATE_RELATIVE / f"{safe}.json"


def load_session_written(project_root: Path | None, session_id: str | None) -> set[str]:
    path = _session_file(project_root, session_id)
    if path is None:
        return set()
    try:
        return set(json.loads(path.read_text(encoding="utf-8")).get("written", []))
    except (OSError, ValueError):
        return set()


def remember_written(project_root: Path | None, session_id: str | None, targets: list[Path]) -> None:
    path = _session_file(project_root, session_id)
    if path is None or not targets:
        return
    written = load_session_written(project_root, session_id) | {_norm_key(t) for t in targets}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"written": sorted(written)[-2000:]}), encoding="utf-8")
    except OSError:
        pass


# --------------------------------------------------------------------------- hook entry


def _event_record(event_name: str, event: dict[str, Any], verdict: Verdict | None, policy: GuardPolicy | None, error: str | None = None) -> dict[str, Any]:
    tool_input = event.get("tool_input") or {}
    summary = tool_input.get("command") or tool_input.get("file_path") or tool_input.get("notebook_path") or ""
    return {
        "schema": EVENT_SCHEMA,
        "guard_version": GUARD_VERSION,
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "hook_event": event_name,
        "session_id": event.get("session_id"),
        "tool_name": event.get("tool_name"),
        "subject": str(summary)[:500],
        "decision": verdict.decision if verdict else ("error" if error else "unknown"),
        "findings": [f.__dict__ for f in verdict.findings] if verdict else [],
        "policy_digest": policy.digest if policy else None,
        "policy_problems": policy.problems if policy else [],
        "error": error,
    }


def _record_receipt(project_root: Path | None, event_name: str, event: dict[str, Any],
                    verdict: Verdict | None, policy: GuardPolicy | None) -> None:
    """Mirror a deny/detect decision into the unified receipt ledger (X-159).

    Best effort by construction: a receipt that cannot be written must never
    change the guard's decision or break the hook.
    """
    if project_root is None or verdict is None:
        return
    kind = {"deny": "guard.blocked", "detect": "guard.detected"}.get(verdict.decision)
    if kind is None:
        return
    try:
        from tools import cosmos_receipts as receipts

        findings = [finding.__dict__ for finding in verdict.findings]
        rules: list[str] = []
        for finding in findings:
            rule = finding.get("rule_id") or finding.get("rule")
            if rule and rule not in rules:
                rules.append(rule)
        tool_input = event.get("tool_input") or {}
        subject = tool_input.get("command") or tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        identity = receipts.resolve_identity(project_root, {
            "session_id": event.get("session_id"),
            "harness": event.get("harness"),
            "model": event.get("model"),
        })
        receipts.record_event(
            project_root, kind,
            summary=receipts.summarize_guard(event_name, event.get("tool_name"), subject),
            session_id=event.get("session_id"),
            harness=identity["harness"], model=identity["model"],
            details={"hook_event": event_name, "tool_name": event.get("tool_name"),
                     "decision": verdict.decision, "rules": rules, "findings": findings,
                     "policy_digest": policy.digest if policy else None},
        )
    except Exception:  # noqa: BLE001 - recording must never break the guard
        pass


def _record_emergency_block(project_root: Path | None, event_name: str, event: dict[str, Any],
                            reason: str) -> None:
    """Record a fail-closed/emergency denial that happened outside normal evaluation."""
    if project_root is None:
        return
    try:
        from tools import cosmos_receipts as receipts

        match = re.search(r"\[([A-Za-z0-9-]+):block\]", reason or "")
        rule = match.group(1) if match else "G-EMERGENCY"
        receipts.record_event(
            project_root, "guard.blocked",
            summary=receipts.summarize_guard(event_name, (event or {}).get("tool_name"), reason),
            session_id=(event or {}).get("session_id"),
            details={"rules": [rule], "emergency": True},
        )
    except Exception:  # noqa: BLE001 - recording must never break the guard
        pass


def _should_fail_closed_guard(event: Any) -> bool:
    """True when an exception inside guard evaluation must fail closed (X-113)."""
    if os.environ.get(REQUIRE_ENFORCEMENT_ENV) == "1" or os.environ.get(ASSIGNMENT_ENV):
        return True
    if not isinstance(event, dict):
        return False
    try:
        ctx = resolve_assignment_context(event)
        if ctx.bound or ctx.cosmos_project or ctx.binding_error:
            return True
        cwd_raw = event.get("cwd")
        cwd = Path(str(cwd_raw)) if cwd_raw else None
        active_root = _resolve_active_contract_root(project_root=ctx.project_root, cwd=cwd, assignment=ctx)
        contracts, contract_errors = load_active_contracts(active_root)
        if contracts or contract_errors:
            return True
    except Exception:
        return True
    return False


def pre_tool_decision(event: dict[str, Any]) -> dict[str, Any] | None:
    """Evaluate a PreToolUse event in-process and return a hook decision dict on deny, or None otherwise."""
    project_root: Path | None = None
    policy: GuardPolicy | None = None
    try:
        ctx = resolve_assignment_context(event)
        project_root = ctx.project_root
        policy = load_policy(project_root)
        written = load_session_written(project_root, event.get("session_id"))
        verdict = evaluate(event, policy=policy, project_root=project_root, session_written=written, assignment=ctx)
        if verdict.decision != "silent":
            record_event(project_root, _event_record("PreToolUse", event, verdict, policy))
            _record_receipt(project_root, "PreToolUse", event, verdict, policy)
        if verdict.decision == "deny":
            reason = (
                "Cosmos guard blocked this action.\n" + verdict.reason_text()
                + "\nIf this is legitimate, stop and ask the operator; do not retry through another route (that is recorded)."
            )
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        return None
    except Exception as exc:
        raw_text = json.dumps(event, default=str) if isinstance(event, dict) else str(event)
        reason = emergency_verdict(raw_text)
        if not reason and _should_fail_closed_guard(event):
            reason = f"[G-BIND-01:block] guard evaluation failed closed on governed action: {type(exc).__name__}: {exc}"
        if reason:
            _record_emergency_block(project_root, "PreToolUse", event, reason)
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": f"Cosmos guard: {reason}",
                }
            }
        return None


def handle_hook(event_name: str, raw: str, *, stdout=sys.stdout, stderr=sys.stderr) -> int:
    """Process one hook invocation. Returns the process exit code (2 = block)."""
    event: dict[str, Any] = {}
    project_root: Path | None = None
    policy: GuardPolicy | None = None
    try:
        event = json.loads(raw) if raw.strip() else {}
        ctx = resolve_assignment_context(event)
        project_root = ctx.project_root
        policy = load_policy(project_root)
        if event_name == "PreToolUse":
            written = load_session_written(project_root, event.get("session_id"))
            verdict = evaluate(event, policy=policy, project_root=project_root, session_written=written, assignment=ctx)
            if verdict.decision != "silent":
                record_event(project_root, _event_record(event_name, event, verdict, policy))
                _record_receipt(project_root, event_name, event, verdict, policy)
            if verdict.decision == "deny":
                reason = (
                    "Cosmos guard blocked this action.\n" + verdict.reason_text()
                    + "\nIf this is legitimate, stop and ask the operator; do not retry through another route (that is recorded)."
                )
                stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}))
                stderr.write(reason + "\n")
                return 2
            return 0
        if event_name == "PostToolUse":
            tool = str(event.get("tool_name") or "")
            cwd = Path(event.get("cwd") or (str(project_root) if project_root else os.getcwd()))
            tool_input = event.get("tool_input") or {}
            targets: list[Path] = []
            if tool in FILE_WRITE_TOOLS:
                raw_path = tool_input.get("file_path") or tool_input.get("notebook_path") or tool_input.get("path")
                if raw_path:
                    targets.append(normalize_path(str(raw_path), cwd))
            elif tool in SHELL_TOOLS:
                targets.extend(analyze_shell(str(tool_input.get("command") or ""), cwd)["write_targets"])
            remember_written(project_root, event.get("session_id"), targets)
            drifted = check_governed_drift(project_root, policy.protected_globs)
            if drifted:
                mode = policy.mode("G-FS-04")
                finding = Finding("G-FS-04", mode,
                                   f"governed file(s) changed outside the reviewed-PR path: {', '.join(drifted[:10])}",
                                   {"paths": drifted[:10]})
                verdict = Verdict("detect" if mode != "off" else "silent", [finding])
                record_event(project_root, _event_record(event_name, event, verdict, policy))
                _record_receipt(project_root, event_name, event, verdict, policy)
                if mode != "off":
                    stderr.write(
                        "Cosmos guard: governed file(s) changed outside the reviewed-PR path: "
                        + ", ".join(drifted[:10])
                        + ". Governed files change only through a branch + PR (D26). This has been recorded;"
                        " if this wasn't a deliberate, reviewed change, investigate and restore from git immediately.\n"
                    )
            return 0
        return 0
    except Exception as exc:  # bootstrap failure mode: open, except positive danger or governed fail-closed context
        reason = emergency_verdict(raw)
        if not reason and event_name == "PreToolUse" and _should_fail_closed_guard(event):
            reason = f"[G-BIND-01:block] guard hook failed closed on governed action: {type(exc).__name__}: {exc}"
        record_event(project_root, _event_record(event_name, event, None, policy, error=f"{type(exc).__name__}: {exc}"))
        if reason and event_name == "PreToolUse":
            _record_emergency_block(project_root, event_name, event, reason)
            stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": f"Cosmos guard: {reason}"}}))
            stderr.write(f"Cosmos guard: {reason}\n")
            return 2
        stderr.write(f"Cosmos guard error (action allowed during bootstrap, recorded): {type(exc).__name__}: {exc}\n")
        return 0


def _status(project_root: Path) -> str:
    policy = load_policy(project_root)
    lines = [f"Cosmos guard {GUARD_VERSION} — policy: {policy.source} {policy.digest or ''}"]
    for rule_id in sorted(set(DEFAULT_RULES) | set(policy.modes)):
        lines.append(f"  {rule_id:<11} {policy.mode(rule_id)}")
    for problem in policy.problems:
        lines.append(f"  ! {problem}")
    events = project_root / EVENTS_RELATIVE
    if events.is_file():
        tail = events.read_text(encoding="utf-8").splitlines()[-10:]
        lines.append(f"  last {len(tail)} events:")
        for line in tail:
            try:
                item = json.loads(line)
                lines.append(f"    {item['at']} {item['decision']:<6} {item.get('tool_name')} {[f['rule_id'] for f in item['findings']]} {item['subject'][:80]}")
            except (ValueError, KeyError):
                continue
    return "\n".join(lines)


# --------------------------------------------------------------------------- install / uninstall

HOOK_MARKER = "cosmos_guard.py"
PRE_MATCHER = "Bash|PowerShell|Edit|Write|MultiEdit|NotebookEdit|Read|mcp__.*"
POST_MATCHER = "Bash|PowerShell|Edit|Write|MultiEdit|NotebookEdit"
HOOK_TIMEOUT_SECONDS = 10


def serving_copy_dir(home: Path | None = None) -> Path:
    return (home or Path.home()) / ".cosmos" / "guard" / GUARD_VERSION


def install_serving_copy(home: Path | None = None) -> tuple[Path, str]:
    """Copy this module to a versioned serving location outside any repository (D29)."""
    source = Path(__file__).resolve()
    data = source.read_bytes()
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    target_dir = serving_copy_dir(home)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / "cosmos_guard.py"
    target.write_bytes(data)
    (target_dir / "SHA256").write_text(digest + "\n", encoding="utf-8")
    return target, digest


def _hook_command(script: Path, event_name: str) -> str:
    python = Path(sys.executable).as_posix()
    return f'"{python}" "{script.as_posix()}" hook {event_name}'


def _strip_guard_hooks(hooks: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for event_name, groups in (hooks or {}).items():
        kept_groups = []
        for group in groups or []:
            inner = [h for h in (group.get("hooks") or []) if HOOK_MARKER not in str(h.get("command", ""))]
            if inner:
                kept_groups.append({**group, "hooks": inner})
        if kept_groups:
            cleaned[event_name] = kept_groups
    return cleaned


def install_hooks(settings_path: Path, script: Path) -> dict[str, Any]:
    """Merge guard hooks into a Claude Code settings file, preserving everything else."""
    settings: dict[str, Any] = {}
    if settings_path.is_file():
        settings = json.loads(settings_path.read_text(encoding="utf-8") or "{}")
    hooks = _strip_guard_hooks(settings.get("hooks") or {})
    hooks.setdefault("PreToolUse", []).append({
        "matcher": PRE_MATCHER,
        "hooks": [{"type": "command", "command": _hook_command(script, "PreToolUse"), "timeout": HOOK_TIMEOUT_SECONDS}],
    })
    hooks.setdefault("PostToolUse", []).append({
        "matcher": POST_MATCHER,
        "hooks": [{"type": "command", "command": _hook_command(script, "PostToolUse"), "timeout": HOOK_TIMEOUT_SECONDS}],
    })
    settings["hooks"] = hooks
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    return settings


def uninstall_hooks(settings_path: Path) -> bool:
    if not settings_path.is_file():
        return False
    settings = json.loads(settings_path.read_text(encoding="utf-8") or "{}")
    before = json.dumps(settings.get("hooks") or {}, sort_keys=True)
    cleaned = _strip_guard_hooks(settings.get("hooks") or {})
    if cleaned:
        settings["hooks"] = cleaned
    else:
        settings.pop("hooks", None)
    settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    return before != json.dumps(settings.get("hooks") or {}, sort_keys=True)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) >= 2 and args[0] == "hook":
        return handle_hook(args[1], sys.stdin.read())
    if len(args) >= 2 and args[0] == "check-command":
        root = Path(os.getcwd())
        verdict = evaluate({"tool_name": "Bash", "tool_input": {"command": args[1]}, "cwd": str(root)}, policy=load_policy(root), project_root=root)
        print(verdict.decision)
        print(verdict.reason_text())
        return 2 if verdict.decision == "deny" else 0
    if args and args[0] == "status":
        print(_status(Path(os.getcwd())))
        return 0
    if args and args[0] == "register-assignment":
        parser = argparse.ArgumentParser(prog="cosmos_guard register-assignment")
        parser.add_argument("--project", required=True, help="Cosmos git checkout root")
        parser.add_argument("--assignment-id", required=True, help="Exact assignment ID")
        parser.add_argument("--session-id", default=None, help="Optional session ID to bind")
        parser.add_argument("--external-root", action="append", default=[], help="Registered external root (repeatable)")
        parser.add_argument("--frozen-record", action="append", default=[], help="Explicit frozen record path (repeatable)")
        parser.add_argument("--frozen-glob", action="append", default=[], help="Frozen glob pattern (repeatable)")
        parsed = parser.parse_args(args[1:])
        record = register_assignment(
            Path(parsed.project),
            session_id=parsed.session_id,
            assignment_id=parsed.assignment_id,
            external_roots=parsed.external_root,
            frozen_records=parsed.frozen_record,
            frozen_globs=parsed.frozen_glob,
        )
        print(json.dumps(record, indent=2))
        return 0
    if args and args[0] == "unregister-assignment":
        parser = argparse.ArgumentParser(prog="cosmos_guard unregister-assignment")
        parser.add_argument("--project", required=True, help="Cosmos git checkout root")
        parser.add_argument("--assignment-id", required=True, help="Exact assignment ID to remove")
        parser.add_argument("--session-id", default=None, help="Optional session ID to unbind")
        parsed = parser.parse_args(args[1:])
        try:
            report = unregister_assignment(
                Path(parsed.project),
                assignment_id=parsed.assignment_id,
                session_id=parsed.session_id,
            )
            print(json.dumps(report, indent=2))
            return 0
        except ValueError as exc:
            sys.stderr.write(f"cosmos_guard unregister-assignment: {exc}\n")
            return 2
    if len(args) >= 2 and args[0] in ("install", "uninstall"):
        project = Path(args[1]).resolve()
        settings_path = project / ".claude" / "settings.local.json"
        if args[0] == "uninstall":
            changed = uninstall_hooks(settings_path)
            record_event(project, {"schema": EVENT_SCHEMA, "guard_version": GUARD_VERSION, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "hook_event": "uninstall", "decision": "guard-disabled", "findings": [], "subject": str(settings_path)})
            print(f"guard hooks removed from {settings_path}" if changed else "no guard hooks found")
            return 0
        script, digest = install_serving_copy()
        install_hooks(settings_path, script)
        record_event(project, {"schema": EVENT_SCHEMA, "guard_version": GUARD_VERSION, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "hook_event": "install", "decision": "guard-enabled", "findings": [], "subject": f"{settings_path} -> {script} ({digest})"})
        print(f"guard {GUARD_VERSION} installed: {script} ({digest})\nhooks written to {settings_path}\nremove with: python {script.as_posix()} uninstall {project.as_posix()}")
        return 0
    print(__doc__)
    return 64


if __name__ == "__main__":
    raise SystemExit(main())
