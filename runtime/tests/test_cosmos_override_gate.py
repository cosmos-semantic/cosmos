"""Unit tests for the Cosmos Operator Override Gate (100% Fidelity Doctrine)."""
from __future__ import annotations

import json
import os
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.cosmos_override_gate import (
    CHANNEL_MCP,
    CHANNEL_OPERATOR_CONSOLE,
    OperatorAuthorityRequired,
    DECISION_ALTERNATIVE,
    DECISION_DECLINE,
    DECISION_PROCEED,
    STATUS_CONFIRMED_ALTERNATIVE,
    STATUS_CONFIRMED_PROCEED,
    STATUS_DECLINED,
    STATUS_PENDING,
    query,
    raise_proposal,
    resolve,
    verify_execution_token,
    verify_ledger,
)


class OverrideGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cosmos-override-")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _propose(self, **kw):
        defaults = dict(
            root=self.root,
            action="deploy to workers.dev despite canonical domain",
            citations=["docs/TRUST-AND-ASSURANCE-MANDATE.md §2: no silent scope change"],
            alternatives=["deploy to canonical domain instead"],
            recommendation="We do not recommend proceeding",
            consequence="Production URL would leak to a provider default origin",
            actor="agent:test",
        )
        defaults.update(kw)
        return raise_proposal(**defaults)

    def test_propose_returns_red_flag_envelope(self):
        result = self._propose()
        self.assertEqual(result["status"], STATUS_PENDING)
        self.assertTrue(result["proposal_id"].startswith("ovr-"))
        envelope = result["envelope"]
        self.assertIn("RED-FLAG", envelope)
        self.assertIn("what is your final decision?", envelope.lower())
        self.assertIn(DECISION_PROCEED.upper(), envelope)
        self.assertIn(DECISION_ALTERNATIVE.upper(), envelope)
        self.assertIn(DECISION_DECLINE.upper(), envelope)
        # The numbered citation must be present.
        self.assertIn("1. docs/TRUST-AND-ASSURANCE-MANDATE.md", envelope)

    def test_propose_requires_citation_and_alternative(self):
        with self.assertRaises(ValueError):
            self._propose(citations=[])
        with self.assertRaises(ValueError):
            self._propose(alternatives=[])
        with self.assertRaises(ValueError):
            raise_proposal(self.root, action="x", citations=["c"], alternatives=[])


    def test_resolve_proceed_returns_execution_token(self):
        prop = self._propose()
        pid = prop["proposal_id"]
        resolved = resolve(self.root, pid, decision=DECISION_PROCEED, decider="operator", note="I understand, proceed",
                           channel=CHANNEL_OPERATOR_CONSOLE)
        self.assertEqual(resolved["status"], STATUS_CONFIRMED_PROCEED)
        self.assertTrue(resolved["execution_token"].startswith("tok-"))
        self.assertEqual(resolved["outcome"], "executed")
        self.assertEqual(resolved["decider"], "operator")

    def test_resolve_alternative_and_decline(self):
        prop = self._propose()
        alt = resolve(self.root, prop["proposal_id"], decision=DECISION_ALTERNATIVE)
        self.assertEqual(alt["status"], STATUS_CONFIRMED_ALTERNATIVE)
        self.assertEqual(alt["outcome"], "alternative_executed")
        self.assertNotIn("execution_token", alt)

        prop2 = self._propose(action="action-2")
        declined = resolve(self.root, prop2["proposal_id"], decision=DECISION_DECLINE, note="abort")
        self.assertEqual(declined["status"], STATUS_DECLINED)
        self.assertEqual(declined["outcome"], "not_executed")

    def test_unknown_proposal_and_double_resolve_fail_closed(self):
        with self.assertRaises(KeyError):
            resolve(self.root, "ovr-doesnotexist", decision=DECISION_PROCEED, channel=CHANNEL_OPERATOR_CONSOLE)
        prop = self._propose()
        resolve(self.root, prop["proposal_id"], decision=DECISION_PROCEED, channel=CHANNEL_OPERATOR_CONSOLE)
        with self.assertRaises(ValueError):
            resolve(self.root, prop["proposal_id"], decision=DECISION_PROCEED, channel=CHANNEL_OPERATOR_CONSOLE)
        with self.assertRaises(ValueError):
            resolve(self.root, prop["proposal_id"], decision="maybe")

    def test_ledger_is_hash_chained_and_verifies(self):
        self._propose()
        self._propose()
        prop = self._propose()
        resolve(self.root, prop["proposal_id"], decision=DECISION_PROCEED, channel=CHANNEL_OPERATOR_CONSOLE)
        integrity = verify_ledger(self.root)
        self.assertTrue(integrity["chain_valid"], integrity["errors"])
        self.assertEqual(integrity["records"], 4)

    def test_ledger_detects_tampering(self):
        self._propose()
        ledger = self.root / ".cosmos" / "evidence" / "overrides" / "override-ledger.jsonl"
        lines = ledger.read_text(encoding="utf-8").splitlines()
        rec = json.loads(lines[0])
        rec["action"] = "tampered"
        lines[0] = json.dumps(rec, sort_keys=True)
        ledger.write_text("\n".join(lines) + "\n", encoding="utf-8")
        integrity = verify_ledger(self.root)
        self.assertFalse(integrity["chain_valid"])
        self.assertTrue(any("tampered" in e or "chain" in e for e in integrity["errors"]))

    def test_query_returns_proposal_and_decision_with_integrity(self):
        prop = self._propose()
        resolve(self.root, prop["proposal_id"], decision=DECISION_DECLINE)
        result = query(self.root, prop["proposal_id"])
        self.assertEqual(result["proposal_id"], prop["proposal_id"])
        types = {r["record_type"] for r in result["records"]}
        self.assertEqual(types, {"proposal", "decision"})
        self.assertTrue(result["integrity"]["chain_valid"])

    def test_documentation_doctrine_present(self):
        """The canonical doctrine doc must exist and mention the core tenets."""
        doc = Path(__file__).resolve().parents[2] / "docs" / "governance" / "OPERATOR-OVERRIDE-AND-FIDELITY.md"
        self.assertTrue(doc.is_file(), "doctrine doc missing")
        text = doc.read_text(encoding="utf-8")
        for tenet in ("100% fidelity", "never silently", "What is your final decision", "What do you decide", "traceability"):
            self.assertIn(tenet.lower(), text.lower(), f"doctrine missing tenet: {tenet}")


class OperatorAuthorityTests(unittest.TestCase):
    """W1a.08 regression guards (audit C2: agents self-approved overrides as operator:harvey)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cosmos-authority-")
        self.root = Path(self.tmp.name)
        self.ledger = self.root / ".cosmos" / "evidence" / "overrides" / "override-ledger.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def _propose(self, action="wrangler deploy --env production"):
        return raise_proposal(self.root, action=action, citations=["docs/EXECUTION-PROTOCOL.md §9"],
                              alternatives=["deploy to staging"])["proposal_id"]

    def test_agent_reachable_channels_cannot_record_proceed(self):
        for channel in ("library", "mcp", "cli-noninteractive"):
            pid = self._propose(action=f"deploy via {channel}")
            with self.assertRaises(OperatorAuthorityRequired) as ctx:
                resolve(self.root, pid, decision=DECISION_PROCEED, decider="operator:harvey", channel=channel)
            self.assertIn("What do you decide?", str(ctx.exception))
        # Nothing was recorded, so no token exists anywhere in the ledger.
        self.assertNotIn("tok-", self.ledger.read_text(encoding="utf-8"))

    def test_unknown_channel_is_rejected(self):
        pid = self._propose()
        with self.assertRaises(ValueError):
            resolve(self.root, pid, decision=DECISION_DECLINE, channel="operator")

    def test_agent_channel_decisions_record_channel_and_unverified_decider(self):
        pid = self._propose()
        result = resolve(self.root, pid, decision=DECISION_DECLINE, decider="operator:harvey", channel=CHANNEL_MCP)
        self.assertEqual(result["decider"], "unverified")
        decision = [json.loads(l) for l in self.ledger.read_text(encoding="utf-8").splitlines()][-1]
        self.assertEqual(decision["channel"], CHANNEL_MCP)
        self.assertEqual(decision["decider_claim"], "operator:harvey")
        self.assertFalse(decision["authenticated"])
        self.assertIsNone(decision["execution_token"])

    def test_forged_proceed_record_without_console_channel_is_not_honored(self):
        # Reproduces the real 2026-09 ledger: a PROCEED written without a console channel
        # (pre-W1a.08 records, or an agent appending through the chain primitive).
        from tools.cosmos_override_gate import _append_record
        pid = self._propose()
        _append_record(self.root, {
            "record_type": "decision", "schema": "cosmos.override-gate/1", "ts": "2026-09-12T00:00:00Z",
            "proposal_id": pid, "action": "wrangler deploy --env production", "decision": "proceed",
            "status": STATUS_CONFIRMED_PROCEED, "decider": "operator:harvey", "note": "",
            "execution_token": "tok-forgedforged01", "outcome": "executed",
        })
        self.assertTrue(verify_ledger(self.root)["chain_valid"])
        verdict = verify_execution_token(self.root, "tok-forgedforged01",
                                         expected_action="wrangler deploy --env production")
        self.assertFalse(verdict["valid"])
        self.assertIn("operator console", verdict["reason"])

    def test_cli_refuses_proceed_without_interactive_terminal(self):
        pid = self._propose()
        repo = Path(__file__).resolve().parents[2]
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        completed = subprocess.run(
            [sys.executable, str(repo / "tools" / "cosmos_override_gate.py"), "resolve",
             "--root", str(self.root), pid, "proceed", "--decider", "operator:harvey"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, env=env,
        )
        self.assertEqual(completed.returncode, 3, completed.stderr)
        self.assertIn("interactive terminal", completed.stderr)
        self.assertNotIn('"decision"', self.ledger.read_text(encoding="utf-8").split(pid, 1)[1])

    def test_cli_noninteractive_decline_is_allowed_and_labelled(self):
        pid = self._propose()
        repo = Path(__file__).resolve().parents[2]
        completed = subprocess.run(
            [sys.executable, str(repo / "tools" / "cosmos_override_gate.py"), "resolve",
             "--root", str(self.root), pid, "decline"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout)["channel"], "cli-noninteractive")


class ExecutionTokenTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cosmos-token-")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _proceed_token(self, action="deploy workers.dev"):
        prop = raise_proposal(
            self.root,
            action=action,
            citations=["docs/EXECUTION-PROTOCOL.md §9"],
            alternatives=["deploy canonical"],
            recommendation="We do not recommend proceeding",
        )
        resolved = resolve(self.root, prop["proposal_id"], decision=DECISION_PROCEED, decider="operator",
                           channel=CHANNEL_OPERATOR_CONSOLE)
        return resolved["execution_token"]

    def test_valid_token_with_matching_action(self):
        token = self._proceed_token()
        verdict = verify_execution_token(self.root, token, expected_action="deploy workers.dev")
        self.assertTrue(verdict["valid"])
        self.assertEqual(verdict["action"], "deploy workers.dev")
        self.assertEqual(verdict["decider"], "operator")

    def test_missing_token_is_invalid(self):
        verdict = verify_execution_token(self.root, "", expected_action="x")
        self.assertFalse(verdict["valid"])

    def test_unknown_token_is_invalid(self):
        verdict = verify_execution_token(self.root, "tok-doesnotexist", expected_action="x")
        self.assertFalse(verdict["valid"])
        self.assertIn("not found", verdict["reason"])

    def test_action_mismatch_rejects_replay(self):
        token = self._proceed_token(action="deploy workers.dev")
        verdict = verify_execution_token(self.root, token, expected_action="rm -rf /")
        self.assertFalse(verdict["valid"])
        self.assertIn("replay rejected", verdict["reason"])

    def test_token_without_expected_action_still_valid(self):
        token = self._proceed_token()
        verdict = verify_execution_token(self.root, token)
        self.assertTrue(verdict["valid"])

    def test_tampered_ledger_rejects_token(self):
        token = self._proceed_token()
        ledger = self.root / ".cosmos" / "evidence" / "overrides" / "override-ledger.jsonl"
        lines = ledger.read_text(encoding="utf-8").splitlines()
        rec = json.loads(lines[0])
        rec["action"] = "tampered"
        lines[0] = json.dumps(rec, sort_keys=True)
        ledger.write_text("\n".join(lines) + "\n", encoding="utf-8")
        verdict = verify_execution_token(self.root, token, expected_action="deploy workers.dev")
        self.assertFalse(verdict["valid"])
        self.assertIn("integrity check failed", verdict["reason"])


if __name__ == "__main__":
    unittest.main()

