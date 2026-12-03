"""Hierarchical scope type used by the governance gates (ContextSufficiencyGate).

Extracted from the snapshot's ``retrieval/scopes.py`` (PR #261 triage,
2026-09-18): that module's ``Scope``/``ScopeLevel`` types are a clean,
self-contained hierarchical-containment check with no defects found. The
same file's ``ScopeFilter`` class was excluded as defective (admits
candidates missing scope metadata) and its ``ScopeResolver``/retrieval
plumbing is fully superseded by ``tools/cosmos_retrieval/`` (PR #273) — this
module intentionally brings in only the sound, independent type governance
needs, not the retrieval stack it lived alongside.
"""
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, List, Optional


class ScopeLevel(Enum):
    """Hierarchical scope levels from broadest to narrowest."""
    ORGANIZATION = "organization"
    TEAM = "team"
    PROJECT = "project"
    REPOSITORY = "repository"
    SANDBOX = "sandbox"
    TASK = "task"
    USER = "user"  # Cross-cutting scope


@dataclass(frozen=True)
class Scope:
    """Immutable scope definition with hierarchical boundaries.

    Attributes:
        organization_id: Top-level organizational boundary
        team_id: Team within organization (optional)
        project_id: Project within team (optional)
        repository_id: Repository within project (optional)
        sandbox_id: Execution sandbox within repository (optional)
        task_id: Specific task within sandbox (optional)
        user_id: User identity (cross-cutting)
        permission_scope: Additional permission constraints
    """
    organization_id: Optional[str] = None
    team_id: Optional[str] = None
    project_id: Optional[str] = None
    repository_id: Optional[str] = None
    sandbox_id: Optional[str] = None
    task_id: Optional[str] = None
    user_id: Optional[str] = None
    permission_scope: Optional[str] = None

    def __post_init__(self):
        """Validate scope hierarchy integrity."""
        if self.team_id and not self.organization_id:
            raise ValueError("team_id requires organization_id")
        if self.sandbox_id and not self.repository_id:
            raise ValueError("sandbox_id requires repository_id")
        if self.task_id and not self.sandbox_id:
            raise ValueError("task_id requires sandbox_id")

    @property
    def level(self) -> ScopeLevel:
        """Determine the most specific scope level."""
        if self.task_id:
            return ScopeLevel.TASK
        if self.sandbox_id:
            return ScopeLevel.SANDBOX
        if self.repository_id:
            return ScopeLevel.REPOSITORY
        if self.project_id:
            return ScopeLevel.PROJECT
        if self.team_id:
            return ScopeLevel.TEAM
        if self.organization_id:
            return ScopeLevel.ORGANIZATION
        return ScopeLevel.USER

    @property
    def hierarchy_path(self) -> List[str]:
        """Return the scope hierarchy as a list of IDs."""
        path = []
        if self.organization_id:
            path.append(f"org:{self.organization_id}")
        if self.team_id:
            path.append(f"team:{self.team_id}")
        if self.project_id:
            path.append(f"proj:{self.project_id}")
        if self.repository_id:
            path.append(f"repo:{self.repository_id}")
        if self.sandbox_id:
            path.append(f"sandbox:{self.sandbox_id}")
        if self.task_id:
            path.append(f"task:{self.task_id}")
        return path

    def contains(self, other: 'Scope') -> bool:
        """Check if this scope contains another scope.

        Returns True if 'other' is within the boundaries of 'self'.
        A broader scope contains a narrower scope, but not vice versa.
        """
        # self must have a subset of other's scope fields, all matching
        if self.organization_id is not None:
            if self.organization_id != other.organization_id:
                return False
        if self.team_id is not None:
            if self.team_id != other.team_id:
                return False
        if self.project_id is not None:
            if self.project_id != other.project_id:
                return False
        if self.repository_id is not None:
            if self.repository_id != other.repository_id:
                return False
        if self.sandbox_id is not None:
            if self.sandbox_id != other.sandbox_id:
                return False
        if self.task_id is not None:
            if self.task_id != other.task_id:
                return False
        if self.user_id is not None:
            if self.user_id != other.user_id:
                return False
        if self.permission_scope is not None:
            if self.permission_scope != other.permission_scope:
                return False
        return True

    def to_dict(self) -> Dict[str, Any]:
        """Convert scope to dictionary for serialization."""
        return {
            'organization_id': self.organization_id,
            'team_id': self.team_id,
            'project_id': self.project_id,
            'repository_id': self.repository_id,
            'sandbox_id': self.sandbox_id,
            'task_id': self.task_id,
            'user_id': self.user_id,
            'permission_scope': self.permission_scope,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'Scope':
        """Create scope from dictionary."""
        return cls(**{k: v for k, v in data.items() if v is not None})

    def __str__(self) -> str:
        """Human-readable scope representation."""
        if not self.hierarchy_path:
            return "Scope(user_only)"
        return f"Scope({'/'.join(self.hierarchy_path)})"
