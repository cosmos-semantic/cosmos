"""Regression tests for P6.05: Team and enterprise administration.

Verification gate (docs/versions/COSMOS-1.6.md P6.05):
  Role-separated usability tests and authorization tests agree on every
  administrative action.

Three roles are tested:
  - admin:    full control (read + write on all resources)
  - operator: read on all resources + effect management, no config writes
  - viewer:   read-only, no audit export, no writes
"""
from __future__ import annotations

import json
import unittest

from tools.cosmos_studio_app import (
    StudioRequestHandler,
    _reset_admin_state,
    _reset_approval_state,
    admin_add_member,
    admin_export_audit,
    admin_get_budgets,
    admin_get_gateway_config,
    admin_get_policies,
    admin_get_retention,
    admin_health,
    admin_list_members,
    admin_remove_member,
    admin_set_budget,
    admin_update_gateway_config,
    admin_update_policy,
    admin_update_retention,
)


class AdminPermissionTests(unittest.TestCase):
    """Role-separated permission checks at the function level."""

    def setUp(self) -> None:
        _reset_admin_state()
        _reset_approval_state()

    # -- members.read / members.write --------------------------------------

    def test_admin_can_list_members(self):
        status, resp = admin_list_members("admin")
        self.assertEqual(status, 200)
        self.assertIn("members", resp)
        self.assertGreaterEqual(len(resp["members"]), 1)

    def test_operator_can_list_members(self):
        status, _ = admin_list_members("operator")
        self.assertEqual(status, 200)

    def test_viewer_can_list_members(self):
        status, _ = admin_list_members("viewer")
        self.assertEqual(status, 200)

    def test_admin_can_add_member(self):
        status, resp = admin_add_member("admin", "op-001", "Test Op", "operator")
        self.assertEqual(status, 200)
        self.assertEqual(resp["member"]["id"], "op-001")
        self.assertEqual(resp["member"]["role"], "operator")

    def test_operator_cannot_add_member(self):
        status, resp = admin_add_member("operator", "op-002", "Op2", "operator")
        self.assertEqual(status, 403)
        self.assertIn("lacks permission", resp["error"])

    def test_viewer_cannot_add_member(self):
        status, _ = admin_add_member("viewer", "v-001", "Viewer", "viewer")
        self.assertEqual(status, 403)

    def test_admin_can_remove_member(self):
        admin_add_member("admin", "temp-001", "Temp", "viewer")
        status, resp = admin_remove_member("admin", "temp-001")
        self.assertEqual(status, 200)
        self.assertEqual(resp["removed"]["id"], "temp-001")

    def test_operator_cannot_remove_member(self):
        admin_add_member("admin", "temp-002", "Temp2", "viewer")
        status, _ = admin_remove_member("operator", "temp-002")
        self.assertEqual(status, 403)

    def test_remove_nonexistent_member_returns_404(self):
        status, _ = admin_remove_member("admin", "no-such-id")
        self.assertEqual(status, 404)

    # -- policies.read / policies.write ------------------------------------

    def test_admin_can_get_policies(self):
        status, resp = admin_get_policies("admin")
        self.assertEqual(status, 200)
        self.assertIn("policies", resp)

    def test_viewer_can_get_policies(self):
        status, _ = admin_get_policies("viewer")
        self.assertEqual(status, 200)

    def test_admin_can_update_policy(self):
        status, resp = admin_update_policy("admin", "default_scope", "write")
        self.assertEqual(status, 200)
        self.assertEqual(resp["policies"]["default_scope"], "write")

    def test_operator_cannot_update_policy(self):
        status, _ = admin_update_policy("operator", "default_scope", "write")
        self.assertEqual(status, 403)

    def test_viewer_cannot_update_policy(self):
        status, _ = admin_update_policy("viewer", "default_scope", "write")
        self.assertEqual(status, 403)

    # -- budgets.read / budgets.write --------------------------------------

    def test_admin_can_get_budgets(self):
        status, resp = admin_get_budgets("admin")
        self.assertEqual(status, 200)
        self.assertIn("budgets", resp)

    def test_admin_can_set_budget(self):
        status, resp = admin_set_budget("admin", "daily_limit_usd", 100.0)
        self.assertEqual(status, 200)
        self.assertEqual(resp["budgets"]["daily_limit_usd"], 100.0)

    def test_operator_cannot_set_budget(self):
        status, _ = admin_set_budget("operator", "daily_limit_usd", 100.0)
        self.assertEqual(status, 403)

    def test_viewer_cannot_set_budget(self):
        status, _ = admin_set_budget("viewer", "daily_limit_usd", 100.0)
        self.assertEqual(status, 403)

    # -- gateway.read / gateway.write --------------------------------------

    def test_admin_can_get_gateway_config(self):
        status, resp = admin_get_gateway_config("admin")
        self.assertEqual(status, 200)
        self.assertIn("gateway_config", resp)

    def test_admin_can_update_gateway_config(self):
        status, resp = admin_update_gateway_config("admin", "default_route", "deepseek")
        self.assertEqual(status, 200)
        self.assertEqual(resp["gateway_config"]["default_route"], "deepseek")

    def test_operator_cannot_update_gateway_config(self):
        status, _ = admin_update_gateway_config("operator", "default_route", "deepseek")
        self.assertEqual(status, 403)

    def test_viewer_cannot_update_gateway_config(self):
        status, _ = admin_update_gateway_config("viewer", "default_route", "deepseek")
        self.assertEqual(status, 403)

    # -- retention.read / retention.write -----------------------------------

    def test_admin_can_get_retention(self):
        status, resp = admin_get_retention("admin")
        self.assertEqual(status, 200)
        self.assertIn("retention", resp)

    def test_admin_can_update_retention(self):
        status, resp = admin_update_retention("admin", "effect_log_days", 180)
        self.assertEqual(status, 200)
        self.assertEqual(resp["retention"]["effect_log_days"], 180)

    def test_operator_cannot_update_retention(self):
        status, _ = admin_update_retention("operator", "effect_log_days", 180)
        self.assertEqual(status, 403)

    def test_viewer_cannot_update_retention(self):
        status, _ = admin_update_retention("viewer", "effect_log_days", 180)
        self.assertEqual(status, 403)

    # -- audit.export -------------------------------------------------------

    def test_admin_can_export_audit(self):
        status, resp = admin_export_audit("admin")
        self.assertEqual(status, 200)
        self.assertEqual(resp["format"], "cosmos.audit-export/1")
        self.assertIn("members", resp)
        self.assertIn("policies", resp)
        self.assertIn("budgets", resp)
        self.assertIn("effect_log", resp)

    def test_operator_can_export_audit(self):
        status, _ = admin_export_audit("operator")
        self.assertEqual(status, 200)

    def test_viewer_cannot_export_audit(self):
        status, _ = admin_export_audit("viewer")
        self.assertEqual(status, 403)

    # -- health.read --------------------------------------------------------

    def test_admin_can_check_health(self):
        status, resp = admin_health("admin")
        self.assertEqual(status, 200)
        self.assertEqual(resp["status"], "healthy")
        self.assertIn("members_count", resp)
        self.assertIn("pending_approvals", resp)

    def test_viewer_can_check_health(self):
        status, _ = admin_health("viewer")
        self.assertEqual(status, 200)

    def test_unknown_role_denied_everywhere(self):
        """An unrecognised role gets 403 on every operation."""
        status, _ = admin_list_members("hacker")
        self.assertEqual(status, 403)
        status, _ = admin_add_member("hacker", "x", "y", "admin")
        self.assertEqual(status, 403)
        status, _ = admin_update_policy("hacker", "k", "v")
        self.assertEqual(status, 403)
        status, _ = admin_export_audit("hacker")
        self.assertEqual(status, 403)


    def test_add_duplicate_member_returns_409(self):
        admin_add_member("admin", "dup-001", "Dup", "viewer")
        status, _ = admin_add_member("admin", "dup-001", "Dup2", "viewer")
        self.assertEqual(status, 409)
