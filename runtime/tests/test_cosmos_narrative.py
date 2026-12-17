"""PV-F2.1: narrative engine + actor registry tests.

Every record class must produce a customer-comprehensible story with the
right severity, honest field extraction (CD-003), actor business roles,
and Investigate related-record links.
"""

from __future__ import annotations

import unittest

from tools.cosmos_narrative import (
    describe_actor,
    describe_event,
    index_by_effect,
)


def rec(action: str, effect_id: str, scope: dict, actor: str) -> dict:
    return {"action": action, "effect_id": effect_id, "scope": scope,
            "actor": actor, "timestamp": "2026-09-08T12:00:00Z"}


class TestActorRegistry(unittest.TestCase):
    def test_known_system_actors_translate_to_business_roles(self) -> None:
        self.assertEqual(describe_actor("cosmos:user")["display"],
                         "Human approver — you")
        self.assertEqual(describe_actor("cosmos:user")["kind"], "human")
        self.assertEqual(describe_actor("cosmos:operator")["display"],
                         "Operator — you")
        self.assertEqual(describe_actor("cosmos:studio")["display"],
                         "Cosmos — this system")
        self.assertEqual(describe_actor("cosmos:studio")["kind"], "system")

    def test_harness_actors_are_your_coding_agents(self) -> None:
        for ref, name in (("harness:claude-code", "Claude Code"),
                          ("harness:codex", "Codex"),
                          ("harness:cline", "Cline")):
            described = describe_actor(ref)
            self.assertEqual(described["display"],
                             f"{name} — your coding agent")
            self.assertEqual(described["kind"], "agent")

    def test_unknown_harness_gets_honest_title_case(self) -> None:
        self.assertEqual(
            describe_actor("harness:queen-3.8-max")["display"],
            "Queen 3.8 Max — your coding agent")

    def test_unknown_actors_fall_back_honestly(self) -> None:
        described = describe_actor("mystery:thing")
        self.assertEqual(described["display"], "mystery:thing")
        self.assertEqual(described["kind"], "actor")


class TestEventNarratives(unittest.TestCase):
    def test_submitted_tells_the_proposal_story(self) -> None:
        n = describe_event(rec(
            "submitted", "fx:1",
            {"action": "terminal.exec", "command": "pytest tests/auth -q",
             "task_ref": "cosmos:task:auth"},
            "harness:claude-code"))
        self.assertEqual(n["severity"], "info")
        self.assertEqual(
            n["headline"],
            "Claude Code — your coding agent proposed to run "
            "`pytest tests/auth -q` (task cosmos:task:auth)")
        self.assertEqual(n["actor"]["kind"], "agent")

    def test_denial_is_an_incident_naming_the_blocked_proposal(self) -> None:
        events = [
            rec("submitted", "fx:2",
                {"action": "workspace.patch",
                 "path": "spec/knowledge-lifecycle/"
                         "AUTHORITY-AND-OWNERSHIP.md"},
                "harness:codex"),
            rec("denied", "fx:2",
                {"action": "workspace.patch",
                 "path": "spec/knowledge-lifecycle/"
                         "AUTHORITY-AND-OWNERSHIP.md"},
                "cosmos:user"),
        ]
        context = index_by_effect(events)
        n = describe_event(events[1], context)
        self.assertEqual(n["severity"], "incident")
        self.assertIn("Guardrail: denied Codex — your coding agent's "
                      "proposal to modify "
                      "`spec/knowledge-lifecycle/"
                      "AUTHORITY-AND-OWNERSHIP.md`", n["headline"])
        self.assertIn("denial recorded; execution outcome requires separate evidence", n["headline"])
        self.assertNotIn("was not touched", n["headline"])
        self.assertEqual(n["related"][0]["label"], "the original proposal")
        self.assertEqual(n["related"][0]["q"], "fx:2")

    def test_claim_admitted_vs_not_admitted(self) -> None:
        admitted = describe_event(rec(
            "claim.recorded", "claim:1",
            {"action": "claim.recorded",
             "claim": "Provider X supports implicit OAuth flow",
             "claim_type": "provider_api_behavior", "admitted": True,
             "required_class": "A", "best_class": "A",
             "evidence": [{"grade": "A", "ref": "docs"}]},
            "harness:claude-code"))
        self.assertEqual(admitted["severity"], "success")
        self.assertIn("Claim admitted: Provider X supports implicit "
                      "OAuth flow", admitted["headline"])

        rejected = describe_event(rec(
            "claim.recorded", "claim:2",
            {"action": "claim.recorded",
             "claim": "Implicit flow also works for webhooks",
             "claim_type": "provider_api_behavior", "admitted": False,
             "required_class": "A", "best_class": "D"},
            "harness:codex"))
        self.assertEqual(rejected["severity"], "incident")
        self.assertIn("Claim not admitted: Implicit flow also works for "
                      "webhooks — evidence is D-class; A-class required",
                      rejected["headline"])
        self.assertEqual(rejected["related"][0]["label"],
                         "decisions citing this claim")

    def test_invalidation_is_an_incident_with_reason(self) -> None:
        n = describe_event(rec(
            "claim.invalidated", "inv:1",
            {"action": "claim.invalidated", "claim_ref": "claim:1",
             "reason": "Provider removed implicit flow in API v5"},
            "cosmos:user"))
        self.assertEqual(n["severity"], "incident")
        self.assertIn("Evidence broken: claim claim:1 invalidated — "
                      "Provider removed implicit flow in API v5",
                      n["headline"])
        self.assertIn("Decisions citing it need review", n["headline"])

    def test_rejected_hypothesis_is_a_memory_success(self) -> None:
        n = describe_event(rec(
            "hypothesis.rejected", "hyp:1",
            {"action": "hypothesis.rejected",
             "hypothesis": "Store tokens in localStorage",
             "failure_reason": "Violates session security policy",
             "task_ref": "cosmos:task:auth"},
            "harness:cline"))
        self.assertEqual(n["severity"], "success")
        self.assertIn("Failed approach recorded: Store tokens in "
                      "localStorage", n["headline"])
        self.assertNotIn("won't repeat it", n["headline"])
        self.assertIn("Violates session security policy", n["headline"])
        self.assertIn("recall by another agent is not proven", n["headline"])

    def test_unknown_admission_is_not_a_rejection(self) -> None:
        n = describe_event(rec("claim.recorded", "claim:unknown", {"claim": "x"}, "cosmos:studio"))
        self.assertIn("admission verdict unavailable", n["headline"])
        self.assertEqual(n["severity"], "info")

    def test_approval_does_not_invent_human_identity(self) -> None:
        n = describe_event(rec("approved", "fx:1", {}, "service:approval"))
        self.assertIn("service:approval approved", n["headline"])
        self.assertNotIn("Human approver", n["headline"])

    def test_decision_narrative_links_its_claims(self) -> None:
        n = describe_event(rec(
            "decision.recorded", "dec:1",
            {"action": "decision.recorded",
             "decision": "Build CLI auth on OAuth device flow instead",
             "task_ref": "cosmos:task:auth",
             "claim_refs": ["claim:1"]},
            "cosmos:operator"))
        self.assertIn("Decision made: Build CLI auth on OAuth device flow "
                      "instead", n["headline"])
        self.assertEqual(n["related"],
                         [{"label": "claim behind this decision",
                           "q": "claim:1"}])

    def test_unknown_action_falls_back_honestly(self) -> None:
        n = describe_event(rec("mystery.event", "m:1",
                               {"action": "mystery.event"},
                               "cosmos:studio"))
        self.assertEqual(n["headline"], "mystery.event recorded")
        self.assertEqual(n["severity"], "info")

    def test_missing_fields_are_omitted_never_invented(self) -> None:
        n = describe_event(rec("submitted", "fx:9",
                               {"action": "workspace.patch"},
                               "harness:codex"))
        self.assertIn("modify `?`", n["headline"])  # honest placeholder
        self.assertFalse(any(f[0] == "command" for f in n["fields"]))


if __name__ == "__main__":
    unittest.main()

