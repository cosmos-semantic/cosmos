"""Regression guards for the GCCM/governed-effect tools exposed over MCP.

Covers the reconciliation of tools/cosmos_mcp_server.py's TOOLS catalog and
dispatch() with the already-merged backing modules (context authority,
deployment reconciler, override gate, execution shim, blocker gate) so a
client connecting to any harness sees a working tool, not just a schema.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_mcp_server as server

NEW_TOOL_NAMES = {
    "cosmos_propose_effect",
    "cosmos_record_evidence",
    "cosmos_report_blocker",
    "cosmos_lease_mint",
    "cosmos_lease_verify",
    "cosmos_deploy_reconcile",
    "cosmos_topology_show",
    "cosmos_override_propose",
    "cosmos_override_resolve",
    "cosmos_override_ledger",
    "cosmos_exec",
}


class ToolCatalogTests(unittest.TestCase):
    def test_all_new_tools_are_registered_with_input_schemas(self):
        by_name = {t["name"]: t for t in server.TOOLS}
        missing = NEW_TOOL_NAMES - set(by_name)
        self.assertEqual(missing, set())
        for name in NEW_TOOL_NAMES:
            self.assertIn("inputSchema", by_name[name])
            self.assertEqual(by_name[name]["inputSchema"]["type"], "object")

    def test_dispatch_routes_every_new_tool_and_none_are_unknown(self):
        # Each of these calls is expected to fail on missing/invalid args
        # (not "unknown tool"), proving dispatch() actually routes them.
        # Everything is confined to a scratch root: several of these tools
        # default to writing under the module's _ROOT when no root is given,
        # and must never touch this actual checkout while under test.
        with tempfile.TemporaryDirectory(prefix="cosmos-mcp-dispatch-") as tmp:
            with mock.patch.object(server, "_ROOT", Path(tmp)):
                for name in NEW_TOOL_NAMES:
                    result = server.dispatch(name, {"root": tmp})
                    self.assertNotEqual(
                        result.get("error"), f"unknown tool: {name}",
                        msg=f"{name} is not routed by dispatch()",
                    )


class GovernedEffectToolTests(unittest.TestCase):
    def test_propose_effect_permits_a_safe_write(self):
        result = server.dispatch("cosmos_propose_effect", {"action": "file_write", "target": "docs/safe.md"})
        self.assertTrue(result["authorized"])
        self.assertEqual(result["verdict"], "PERMITTED")
        self.assertIn("authorization_token", result)

    def test_propose_effect_blocks_path_traversal(self):
        result = server.dispatch("cosmos_propose_effect", {"action": "file_write", "target": "../../etc/shadow"})
        self.assertFalse(result["authorized"])
        self.assertEqual(result["violation_code"], "VIOLATION_PATH_TRAVERSAL_DETECTED")

    def test_propose_effect_blocks_metadata_ssrf(self):
        result = server.dispatch(
            "cosmos_propose_effect",
            {"action": "egress_request", "target": "http://169.254.169.254/latest"},
        )
        self.assertFalse(result["authorized"])
        self.assertEqual(result["violation_code"], "VIOLATION_DNS_SSRF_DETECTED")

    def test_cosmos_act_delegates_to_propose_effect_when_action_given(self):
        via_act = server.dispatch("cosmos_act", {"action": "file_write", "target": "docs/safe.md"})
        self.assertTrue(via_act["authorized"])

    def test_cosmos_act_without_action_is_still_a_stub(self):
        # Pre-existing behavior: cosmos_act with no action still requires a
        # project graph before reaching tool_act's own stub body, so the
        # result is either the graph-missing error or the stub's own error
        # (depending on whether a graph is present in the environment) -
        # either way it must be a governed error, never a silent success.
        result = server.dispatch("cosmos_act", {})
        self.assertTrue(result.get("is_error"))

    def test_record_evidence_round_trips_and_rejects_bad_task_id(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-mcp-evidence-") as tmp:
            records_dir = Path(tmp) / "evidence" / "records"
            with mock.patch.object(server, "_ROOT", Path(tmp)):
                good = server.dispatch(
                    "cosmos_record_evidence",
                    {"task_id": "T-1", "evidence_type": "qual", "details": {"ok": True}},
                )
                self.assertTrue(good["stored"])
                self.assertIn("digest", good)

                bad = server.dispatch(
                    "cosmos_record_evidence",
                    {"task_id": "../escape", "evidence_type": "qual", "details": {}},
                )
                self.assertTrue(bad.get("is_error"))

    def test_report_blocker_records_fanout_and_review_without_typeerror(self):
        # cosmos_blocker_gate defaults its effect log to $COSMOS_STUDIO_EFFECT_LOG
        # or cwd()/.cosmos/studio/effect-log.jsonl, so this must be redirected
        # to a scratch path rather than writing into the real repo's World.
        with tempfile.TemporaryDirectory(prefix="cosmos-mcp-blocker-") as tmp:
            log_path = str(Path(tmp) / "effect-log.jsonl")
            with mock.patch.dict("os.environ", {"COSMOS_STUDIO_EFFECT_LOG": log_path}):
                result = server.dispatch(
                    "cosmos_report_blocker",
                    {
                        "task_ref": "task:def-qual",
                        "blocker_claim": "external service unreachable",
                        "decision_needed": "proceed with mock or wait?",
                        "attempted_approaches": [{"approach": "direct call", "outcome": "failed", "failure_reason": "timeout"}],
                        "subagent_fanouts": [{"subagent_ref": "sub-1", "assignment": "retry", "outcome": "failed", "result_summary": "still down"}],
                        "orchestrator_review": "confirmed unreachable across all fan-out attempts",
                    },
                )
        self.assertNotIn("BLOCKER EVALUATION ERROR", result.get("verdict", ""))


class TopologyAndLedgerReadOnlyToolTests(unittest.TestCase):
    def test_topology_show_reports_ungoverned_when_no_spec(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-mcp-topology-") as tmp:
            result = server.dispatch("cosmos_topology_show", {"root": tmp})
        self.assertFalse(result["governed"])

    def test_override_ledger_query_does_not_raise_on_empty_ledger(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-mcp-ledger-") as tmp:
            result = server.dispatch("cosmos_override_ledger", {"root": tmp})
        self.assertNotIn("error", result)

    def test_override_resolve_refuses_proceed_from_mcp_channel(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-mcp-override-") as tmp:
            proposal = server.dispatch(
                "cosmos_override_propose",
                {
                    "root": tmp,
                    "action": "deploy to non-canonical domain",
                    "citations": ["docs/governance/OPERATOR-OVERRIDE-AND-FIDELITY.md"],
                    "alternatives": ["deploy to canonical domain"],
                    "recommendation": "use canonical domain",
                    "consequence": "non-canonical deploy may be unreachable",
                },
            )
            self.assertIn("proposal_id", proposal)
            resolved = server.dispatch(
                "cosmos_override_resolve",
                {"root": tmp, "proposal_id": proposal["proposal_id"], "decision": "proceed", "decider": "someone"},
            )
        self.assertTrue(resolved.get("is_error"))
        self.assertTrue(resolved.get("operator_authority_required"))


class ToolsListMcpHandshakeTests(unittest.TestCase):
    def setUp(self):
        # The governance tools are exposed only with COSMOS_MCP_GOVERNANCE=1 (the default surface is the core five).
        patch = mock.patch.dict("os.environ", {"COSMOS_MCP_GOVERNANCE": "1"})
        patch.start()
        self.addCleanup(patch.stop)

    def test_tools_list_exposes_governed_tools_over_json_rpc(self):
        response = server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = {t["name"] for t in response["result"]["tools"]}
        self.assertTrue(NEW_TOOL_NAMES.issubset(names))

    def test_tools_call_propose_effect_over_json_rpc(self):
        response = server.handle_request({
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "cosmos_propose_effect", "arguments": {"action": "file_write", "target": "docs/safe.md"}},
        })
        self.assertFalse(response["result"]["isError"])
        payload = json.loads(response["result"]["content"][0]["text"])
        self.assertTrue(payload["authorized"])


if __name__ == "__main__":
    unittest.main()
