"""Unit tests for Cosmos Telemetry Fail-Closed Privacy & Credential Scrubber (OBS-2.2)."""
from __future__ import annotations

import unittest

from runtime.cosmos_runtime.telemetry.events import (
    TripartiteComponent,
    TripartiteEvent,
)
from runtime.cosmos_runtime.telemetry.scrubber import (
    DEFAULT_MAX_FIELD_BYTES,
    TelemetryScrubber,
    scrub_data,
    scrub_text,
)


class CosmosTelemetryScrubberTests(unittest.TestCase):
    def test_scrub_openai_canary_key(self):
        canary = "Authorization: Bearer sk-proj-abc123456789012345678901234567890"
        scrubbed, modified = scrub_text(canary)
        self.assertTrue(modified)
        self.assertNotIn("sk-proj-", scrubbed)
        self.assertIn("[REDACTED_OPENAI_KEY]", scrubbed)

    def test_scrub_anthropic_canary_key(self):
        canary = "x-api-key: sk-ant-api03-abcdefghijklmnopqrstuvwxyz123456"
        scrubbed, modified = scrub_text(canary)
        self.assertTrue(modified)
        self.assertNotIn("sk-ant-", scrubbed)
        self.assertIn("[REDACTED_ANTHROPIC_KEY]", scrubbed)

    def test_scrub_github_canary_token(self):
        canary = "ghp_1111222233334444555566667777888899990000"
        scrubbed, modified = scrub_text(canary)
        self.assertTrue(modified)
        self.assertNotIn("ghp_", scrubbed)
        self.assertIn("[REDACTED_GITHUB_TOKEN]", scrubbed)

    def test_scrub_aws_access_key(self):
        canary = "export AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE"
        scrubbed, modified = scrub_text(canary)
        self.assertTrue(modified)
        self.assertNotIn("AKIAIOSFODNN7EXAMPLE", scrubbed)
        self.assertIn("[REDACTED_AWS_KEY]", scrubbed)

    def test_scrub_jwt_bearer_token(self):
        canary = (
            "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
            "eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIn0."
            "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
        )
        scrubbed, modified = scrub_text(canary)
        self.assertTrue(modified)
        self.assertNotIn("eyJhbGci", scrubbed)
        self.assertIn("[REDACTED_JWT_TOKEN]", scrubbed)

    def test_scrub_ssh_private_key(self):
        canary = (
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "MIIEowIBAAKCAQEA0Y1+r...sample_key_material...==\n"
            "-----END RSA PRIVATE KEY-----"
        )
        scrubbed, modified = scrub_text(canary)
        self.assertTrue(modified)
        self.assertNotIn("sample_key_material", scrubbed)
        self.assertIn("[REDACTED_PRIVATE_KEY]", scrubbed)

    def test_scrub_sensitive_dict_keys(self):
        payload = {
            "api_key": "some-custom-secret-string",
            "password": "super-secret-password",
            "normal_field": "public information",
            "nested": {
                "auth_token": "token-xyz-123",
                "count": 42,
            },
        }
        scrubbed = scrub_data(payload)
        self.assertEqual(scrubbed["api_key"], "[REDACTED_SECRET]")
        self.assertEqual(scrubbed["password"], "[REDACTED_SECRET]")
        self.assertEqual(scrubbed["normal_field"], "public information")
        self.assertEqual(scrubbed["nested"]["auth_token"], "[REDACTED_SECRET]")
        self.assertEqual(scrubbed["nested"]["count"], 42)

    def test_payload_field_size_truncation(self):
        oversized = "X" * (DEFAULT_MAX_FIELD_BYTES + 500)
        scrubbed, modified = scrub_text(oversized)
        self.assertTrue(modified)
        self.assertIn("[TRUNCATED_MAX_BYTES]", scrubbed)
        self.assertLessEqual(len(scrubbed.encode("utf-8")), DEFAULT_MAX_FIELD_BYTES + 50)

    def test_scrub_tripartite_event_end_to_end(self):
        event = TripartiteEvent.create(
            component=TripartiteComponent.HARNESS,
            category="reasoning",
            action="prompt.sent",
            payload={
                "prompt": "Connect with key sk-proj-123456789012345678901234567890 please",
                "secret_key": "raw-key-value",
                "model": "claude-3-5-sonnet",
            },
            correlation={
                "session_id": "sess-test",
                "auth_token": "ghp_1111222233334444555566667777888899990000",
            },
        )
        scrubber = TelemetryScrubber()
        scrubbed_event = scrubber.scrub_event(event)

        # Confirm zero leakage in payload
        self.assertNotIn("sk-proj-", scrubbed_event.payload["prompt"])
        self.assertIn("[REDACTED_OPENAI_KEY]", scrubbed_event.payload["prompt"])
        self.assertEqual(scrubbed_event.payload["secret_key"], "[REDACTED_SECRET]")
        self.assertEqual(scrubbed_event.payload["model"], "claude-3-5-sonnet")

        # Confirm zero leakage in correlation
        self.assertEqual(scrubbed_event.correlation["session_id"], "sess-test")
        self.assertEqual(scrubbed_event.correlation["auth_token"], "[REDACTED_SECRET]")
        self.assertEqual(scrubber.events_scrubbed, 1)


if __name__ == "__main__":
    unittest.main()
