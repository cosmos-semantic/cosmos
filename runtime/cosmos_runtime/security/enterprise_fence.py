"""Cosmos 2.0 Enterprise Epistemic IP Fence & Agent Boundary Guardrail.

Coverage:
1. Path-prefix and pattern matching over protected enterprise IP directories/files
   (orchestration logic, secrets, private architectures), for conversational/agent access checks.
2. In open-source Community core, developers retain unrestricted freedom to inspect,
   refactor, and edit their own application code (this fence never runs there).
3. Spoken commands or conversational agent actions (NexusOS, Claude Code, Codex)
   whose target path lexically matches a protected prefix/pattern are intercepted and failed-closed.

Honest limit: this is lexical path matching (normalized string prefix/substring checks), not a
"complete mathematical barrier." It does not resolve symlinks or canonicalize `..` segments beyond
literal substring matching, so a symlink inside an allowed directory that points at a protected
path, or a path whose traversal segments never spell out the protected prefix as a literal
substring, is not caught by this module alone. It is a fast, cheap first-line check, not a
filesystem-level jail; pair it with OS/process-level sandboxing for a real boundary.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


class EnterpriseIPAccessDeniedError(PermissionError):
    """Raised when an agent or conversational request attempts to access protected IP."""

    def __init__(self, target_path: str, reason: str = "Target path is inside the protected enterprise IP boundary.") -> None:
        super().__init__(f"FAIL_CLOSED: E_ENTERPRISE_IP_PROTECTED: {reason} (Target: {target_path})")
        self.target_path = target_path
        self.reason = reason


class IPBoundaryViolation:
    """Descriptor of an attempted boundary violation."""

    def __init__(self, target_path: str, caller_agent: str, rule: str, reason: str) -> None:
        self.target_path = target_path
        self.caller_agent = caller_agent
        self.rule = rule
        self.reason = reason

    def to_dict(self) -> Dict[str, str]:
        return {
            "target_path": self.target_path,
            "caller_agent": self.caller_agent,
            "rule": self.rule,
            "reason": self.reason,
            "verdict": "DENIED",
        }


class EnterpriseIPFence:
    """Epistemic isolation fence enforcing enterprise IP protection across conversational interfaces."""

    PROTECTED_DIR_PREFIXES: Tuple[str, ...] = (
        "enterprise/",
        "enterprise\\",
        ".cosmos/enterprise/",
        ".cosmos\\enterprise\\",
        "tools/enterprise/",
        "tools\\enterprise\\",
        "vault/",
        "vault\\",
        ".vault/",
        ".vault\\",
        "credentials/",
        "credentials\\",
        "docs/internal/",
        "docs\\internal\\",
        "internal/",
        "internal\\",
    )

    PROTECTED_FILE_PATTERNS: Tuple[str, ...] = (
        "lic_salt_",
        "vault_token",
        "signing_key.pem",
        "enterprise_secret",
        "private_orchestrator",
        ".env.production",
        ".env.enterprise",
    )

    def __init__(self, repo_root: Optional[Path] = None) -> None:
        self.repo_root = repo_root or Path(__file__).resolve().parent.parent.parent.parent

    def normalize_relpath(self, target_path: str | Path) -> str:
        """Normalize target path relative to workspace root."""
        p_str = str(target_path).strip()
        try:
            p = Path(p_str)
            if p.is_absolute():
                try:
                    rel = p.relative_to(self.repo_root)
                    p_str = str(rel)
                except ValueError:
                    # Outside repo root entirely
                    p_str = str(p)
        except Exception:
            pass
        return p_str.replace("\\", "/")

    def is_protected_path(self, target_path: str | Path) -> Tuple[bool, Optional[str]]:
        """Determine if a file or directory path falls within protected enterprise IP."""
        norm_path = self.normalize_relpath(target_path)
        norm_lower = norm_path.lower()

        # Check directory prefixes
        for prefix in self.PROTECTED_DIR_PREFIXES:
            clean_prefix = prefix.replace("\\", "/").lower()
            if norm_lower.startswith(clean_prefix) or f"/{clean_prefix}" in f"/{norm_lower}":
                return True, f"Path lies within protected enterprise directory '{prefix}'"

        # Check specific sensitive patterns
        for pattern in self.PROTECTED_FILE_PATTERNS:
            if pattern.lower() in norm_lower:
                return True, f"Path matches sensitive enterprise credential pattern '{pattern}'"

        return False, None

    def assert_path_accessible(
        self,
        target_path: str | Path,
        caller: str = "nexusos",
        allow_enterprise_internal: bool = False,
    ) -> None:
        """Assert that an agent or voice command can access the path, raising fail-closed if blocked."""
        if allow_enterprise_internal:
            return

        is_protected, reason = self.is_protected_path(target_path)
        if is_protected:
            raise EnterpriseIPAccessDeniedError(str(target_path), reason or "Access denied by Enterprise IP Fence")

    def filter_agent_action(
        self,
        target_path: str | Path,
        caller: str = "nexusos",
        action_type: str = "read",
    ) -> Tuple[bool, Optional[IPBoundaryViolation]]:
        """Evaluate agent action. Returns (is_allowed, violation_or_none)."""
        is_protected, reason = self.is_protected_path(target_path)
        if is_protected:
            violation = IPBoundaryViolation(
                target_path=str(target_path),
                caller_agent=caller,
                rule="IP-FENCE-001",
                reason=reason or "Protected enterprise asset",
            )
            return False, violation
        return True, None

    def validate_directive_scope(
        self,
        scope_paths: List[str],
        caller: str = "nexusos",
    ) -> Tuple[bool, List[str]]:
        """Validate all paths in a ProposedActionDirective.

        Returns (is_valid, list_of_violations).
        """
        violations: List[str] = []
        for path in scope_paths:
            is_protected, reason = self.is_protected_path(path)
            if is_protected:
                violations.append(f"{path}: {reason}")
        return len(violations) == 0, violations
