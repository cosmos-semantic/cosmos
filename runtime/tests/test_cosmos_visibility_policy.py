"""PV-F2.2 display-policy canaries; local profile, not tenant certification."""

import copy
import ast
import json
import unittest

import jsonschema

from tools.cosmos_visibility_policy import (
    REGISTER_PATH, disclosure_metadata, safe_text, sanitize_event,
    sanitize_graph_record,
)
from tools.cosmos_narrative import describe_event, index_by_effect
from tools.cosmos_delta import query_events


CANARY = "DO-NOT-DISCLOSE-secret-identity-canary"


class VisibilityPolicyTests(unittest.TestCase):
    def event(self, event_action="claim.recorded", **scope):
        return {"effect_id": "cosmos:claim:1", "action": event_action,
                "actor": "harness:codex", "sequence": 2,
                "timestamp": "2026-09-08T12:00:00Z", "scope": scope}

    def test_payload_secrets_unknown_fields_and_raw_narrative_are_omitted(self):
        raw = self.event(claim="Reviewed claim", admitted=True,
                         evidence=[{"ref": "cosmos:evidence:1", "grade": "A",
                                    "tokens": {"value": CANARY}}],
                         messages=[{"content": CANARY}], credentials=CANARY)
        raw.update({"chain_digest": CANARY, "event_digest": CANARY,
                    "previous_chain_digest": CANARY,
                    "narrative": {"headline": CANARY}, "authorization": CANARY})
        before = copy.deepcopy(raw)
        clean = sanitize_event(raw)
        narrative = describe_event(clean, index_by_effect([clean]))
        self.assertNotIn(CANARY, json.dumps(narrative))
        self.assertTrue(clean["_disclosure"]["redacted"])
        self.assertEqual(clean["scope"]["claim"], "Reviewed claim")
        self.assertEqual(clean["scope"]["evidence"], [{"ref": "cosmos:evidence:1", "grade": "A"}])
        self.assertEqual(before, raw)

    def test_known_actions_do_not_echo_commands_chat_or_execution_output(self):
        for action in ("submitted", "approved", "denied", "completed", "failed", "chat.dispatch"):
            with self.subTest(action=action):
                raw = self.event(action, action="terminal.exec", command=CANARY,
                                 prompt=CANARY, output=CANARY, error=CANARY,
                                 content=CANARY, headers={"Authorization": CANARY},
                                 task_ref="cosmos:task:1")
                clean = sanitize_event(raw)
                self.assertNotIn(CANARY, json.dumps(describe_event(clean)))
                self.assertEqual(clean["scope"]["task_ref"], "cosmos:task:1")

    def test_unknown_action_keeps_envelope_only(self):
        clean = sanitize_event(self.event("plugin.future", claim=CANARY, task_ref=CANARY))
        self.assertEqual(clean["action"], "plugin.future")
        self.assertEqual(clean["scope"], {})
        self.assertTrue(clean["_disclosure"]["redacted"])

    def test_wrong_scalar_types_fail_closed(self):
        raw = self.event(claim={"private": CANARY}, admitted="true",
                         task_ref=[CANARY], best_class={"value": CANARY},
                         evidence=CANARY)
        raw.update(actor={"token": CANARY}, sequence=True)
        clean = sanitize_event(raw)
        self.assertNotIn(CANARY, json.dumps(clean))
        self.assertNotIn("actor", clean)
        self.assertNotIn("sequence", clean)
        self.assertEqual(clean["scope"], {})
        self.assertNotIn(CANARY, json.dumps(describe_event(clean)))
        for malformed in (None, [], CANARY, 123):
            self.assertTrue(sanitize_event(malformed)["_disclosure"]["redacted"])
            self.assertTrue(sanitize_graph_record(malformed)["_disclosure"]["redacted"])

    def test_search_and_counts_use_only_visible_fields(self):
        clean = sanitize_event(self.event(claim="Public summary", tokens=CANARY))
        self.assertEqual(query_events([clean], q=CANARY)["events"], [])
        self.assertEqual(len(query_events([clean], q="Public summary")["events"]), 1)

    def test_graph_lineage_and_provenance_survive_without_payloads(self):
        raw = {"id": "cosmos:edge:1", "schema": "cosmos.edge/1",
               "record_type": "edge", "source": "cosmos:claim:1",
               "target": "cosmos:decision:1", "relation_type": "core.governs",
               "authority": {"class": "external", "secret": CANARY},
               "provenance": [{"relation": "observed_from",
                  "source_ref": "cosmos:evidence:1",
                  "source": {"system": "filesystem", "display": "Evidence note",
                             "uri": "file:///" + CANARY}, "headers": CANARY}],
               "payload": {"prompt": CANARY}, "extensions": {"email": CANARY}}
        before = copy.deepcopy(raw)
        clean = sanitize_graph_record(raw)
        self.assertEqual(clean["target"], "cosmos:decision:1")
        self.assertEqual(clean["provenance"][0]["source_ref"], "cosmos:evidence:1")
        self.assertEqual(clean["provenance"][0]["source"]["display"], "Evidence note")
        self.assertNotIn(CANARY, json.dumps(clean))
        self.assertEqual(before, raw)

    def test_uri_credentials_and_queries_are_not_visible_provenance(self):
        refs = ["https://person:secret@example.test/proof",
                "https://example.test/proof?token=secret", "file:///Users/person/secret",
                "https://example.test/proof#secret", "https://[invalid",
                "javascript://secret"]
        for ref in refs:
            clean = sanitize_event(self.event("decision.recorded", claim_refs=[ref]))
            self.assertEqual(clean["scope"]["claim_refs"], [])
        clean = sanitize_event(self.event("decision.recorded", claim_refs=[
            "cosmos:claim:1", "docs/evidence.md", "https://example.test/proof"]))
        self.assertEqual(len(clean["scope"]["claim_refs"]), 3)

    def test_lengths_bounded_nested_lists_filtered(self):
        raw = self.event("decision.recorded", decision="A" * 3000,
                         claim_refs=["cosmos:claim:" + str(i) for i in range(50)])
        clean = sanitize_event(raw)
        self.assertEqual(len(clean["scope"]["decision"]), 1200)
        self.assertEqual(len(clean["scope"]["claim_refs"]), 32)
        self.assertTrue(clean["_disclosure"]["redacted"])
        self.assertIsNone(safe_text({"secret": CANARY}))

    def test_disclosure_metadata_never_accepts_producer_override(self):
        raw = self.event("submitted")
        raw["_disclosure"] = {"redacted": False, "profile": "enterprise-authorized"}
        self.assertEqual(sanitize_event(raw)["_disclosure"]["profile"], "local-single-owner-preview")
        first = disclosure_metadata()
        first["limitations"].clear()
        self.assertGreater(len(disclosure_metadata()["limitations"]), 0)

    def test_recognizable_credentials_suppressed_in_approved_business_text(self):
        for credential in ("Bearer opaque-session-value", "api_key=canary-value",
                           "password: canary-value", "sk-proj-abcdefghijklmnop",
                           "-----BEGIN RSA PRIVATE KEY-----"):
            with self.subTest(credential=credential[:12]):
                clean = sanitize_event(self.event(claim="Observed " + credential))
                self.assertEqual(clean["scope"]["claim"], "[redacted]")
                self.assertTrue(clean["_disclosure"]["redacted"])
                self.assertNotIn(credential, json.dumps(describe_event(clean)))

    def test_register_types_references_and_surface_coverage_are_consistent(self):
        registry = json.loads(REGISTER_PATH.read_text(encoding="utf-8"))
        schema = json.loads(REGISTER_PATH.with_name("reveal-register.schema.json").read_text(encoding="utf-8"))
        jsonschema.Draft202012Validator.check_schema(schema)
        jsonschema.validate(registry, schema)
        invalid = copy.deepcopy(registry)
        invalid["surfaces"].append({"id": "unclassified-new-surface"})
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(invalid, schema)
        self.assertEqual(set(registry), set(schema["required"]))
        types = set(schema["$defs"]["fields"]["additionalProperties"]["enum"])
        maps = [registry["envelope"], registry["scope_common"], registry["graph"],
                *registry["action_scopes"].values(), *registry["objects"].values()]
        for fields in maps:
            self.assertTrue(set(fields.values()) <= types)
        surfaces = registry["surfaces"]
        self.assertEqual(len(surfaces), len({s["id"] for s in surfaces}))
        required = set(schema["$defs"]["surface"]["required"])
        capabilities = (REGISTER_PATH.parents[2] / registry["capability_registry"]).read_text(encoding="utf-8")
        for surface in surfaces:
            self.assertEqual(set(surface), required)
            self.assertIn(surface["capability_ref"], capabilities)
            if surface["coverage"] == "pending":
                self.assertEqual(surface["serializer"], "pending")
        endpoints = {s["endpoint"] for s in surfaces}
        for route in ("/", "/api/delta", "/api/effect-log", "/api/events", "/api/stream",
                      "/api/sessions", "/api/graph/knowledge", "/api/graph/audit",
                      "/api/status", "/api/graph/records"):
            self.assertIn("GET " + route, endpoints)

    def test_console_literal_api_routes_cannot_be_added_without_reveal_entry(self):
        """Inventory guard: a new literal API branch requires classification."""
        registry = json.loads(REGISTER_PATH.read_text(encoding="utf-8"))
        endpoints = {s["endpoint"] for s in registry["surfaces"]}
        console = REGISTER_PATH.parents[2] / "tools/cosmos_control_center.py"
        tree = ast.parse(console.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Compare):
                continue
            if not isinstance(node.left, ast.Name) or node.left.id != "route":
                continue
            for operand in node.comparators:
                values = operand.elts if isinstance(operand, (ast.Tuple, ast.List, ast.Set)) else [operand]
                for value in values:
                    if isinstance(value, ast.Constant) and isinstance(value.value, str) and value.value.startswith("/api/"):
                        self.assertIn("GET " + value.value, endpoints)


if __name__ == "__main__":
    unittest.main()
