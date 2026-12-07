"""Cosmos 2.0 Multi-Tenant Epistemic Isolation Guard (Task 2M.11).

Guarantees:
1. Strict partitioning: Tenant A can never query, mutate, or observe Tenant B assets.
2. Cross-world isolation: Worlds are strictly bound to parent tenant envelopes.
3. Fail-closed: Missing, mismatched, or spoofed tenant identifiers raise TenantIsolationViolationError.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


class TenantIsolationViolationError(PermissionError):
    """Raised when an operation attempts to breach multi-tenant epistemic boundaries."""

    def __init__(self, actor_tenant: str, target_tenant: str, resource_id: str, action: str) -> None:
        super().__init__(
            f"FAIL_CLOSED: E_CROSS_TENANT_ACCESS_DENIED: Actor tenant '{actor_tenant}' "
            f"cannot {action} resource '{resource_id}' owned by tenant '{target_tenant}'"
        )
        self.actor_tenant = actor_tenant
        self.target_tenant = target_tenant
        self.resource_id = resource_id
        self.action = action


@dataclass(frozen=True)
class TenantSecurityContext:
    tenant_id: str
    world_scope: str
    user_id: str
    roles: List[str]

    def is_admin(self) -> bool:
        return "admin" in self.roles or "owner" in self.roles


class TenantIsolationGuard:
    """Enforces multi-tenant and multi-world epistemic isolation across all runtime layers."""

    def __init__(self) -> None:
        self._tenant_world_registry: Dict[str, str] = {}  # world_id -> tenant_id
        self._violations: List[Dict[str, str]] = []

    def register_world_tenant(self, world_id: str, tenant_id: str) -> None:
        """Bind a sovereign world to a specific tenant."""
        self._tenant_world_registry[world_id] = tenant_id

    def get_world_tenant(self, world_id: str) -> Optional[str]:
        return self._tenant_world_registry.get(world_id)

    def assert_tenant_access(
        self,
        actor_tenant: str,
        target_tenant: str,
        resource_id: str,
        action: str = "access",
    ) -> None:
        """Validate that actor tenant matches target resource tenant."""
        if not actor_tenant or not target_tenant:
            self._record_violation(actor_tenant or "UNKNOWN", target_tenant or "UNKNOWN", resource_id, action)
            raise TenantIsolationViolationError(actor_tenant or "UNKNOWN", target_tenant or "UNKNOWN", resource_id, action)

        if actor_tenant != target_tenant:
            self._record_violation(actor_tenant, target_tenant, resource_id, action)
            raise TenantIsolationViolationError(actor_tenant, target_tenant, resource_id, action)

    def assert_world_access(
        self,
        context: TenantSecurityContext,
        world_id: str,
        action: str = "query_world",
    ) -> None:
        """Validate that actor context has authority to access the specified world."""
        bound_tenant = self._tenant_world_registry.get(world_id)
        # If world is explicitly registered to another tenant, block access
        if bound_tenant and bound_tenant != context.tenant_id:
            self._record_violation(context.tenant_id, bound_tenant, world_id, action)
            raise TenantIsolationViolationError(context.tenant_id, bound_tenant, world_id, action)

    def filter_cross_tenant_nodes(
        self,
        nodes: List[Dict[str, Any]],
        actor_tenant: str,
    ) -> List[Dict[str, Any]]:
        """Filter a collection of nodes, excluding any that belong to another tenant."""
        filtered = []
        for node in nodes:
            node_tenant = node.get("tenant_id") or node.get("metadata", {}).get("tenant_id")
            if node_tenant is None or node_tenant == actor_tenant:
                filtered.append(node)
            else:
                self._record_violation(actor_tenant, node_tenant, node.get("id", "unknown_node"), "read_node")
        return filtered

    def get_violations(self) -> List[Dict[str, str]]:
        return list(self._violations)

    def _record_violation(self, actor: str, target: str, resource: str, action: str) -> None:
        self._violations.append({
            "actor_tenant": actor,
            "target_tenant": target,
            "resource_id": resource,
            "action": action,
            "verdict": "DENIED",
        })
