from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from runtime.cosmos_runtime import (
    AuthorizationBlocked,
    AuthorizationGateway,
    ObjectiveRequest,
    RuntimeConfig,
    build_services,
)
from runtime.cosmos_runtime.model import ExecutionState


ACTOR = "cosmos:actor:test"
RESOURCE = "repo:test"


class AuthorizationGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.services = build_services(RuntimeConfig(
            database_path=Path(self.tempdir.name) / "runtime.sqlite3",
            environment_ref="cosmos:test",
        ))
        self.intake = self.services.intake_objective(ObjectiveRequest(
            objective="Perform bounded work",
            requester_ref=ACTOR,
            execution_actor_ref=ACTOR,
            environment_ref="cosmos:test",
            idempotency_key="authz-test",
        ))
        episode = self.services.store.get_episode(self.intake.episode_id)
        self.services.store.transition_episode(
            episode.episode_id,
            ExecutionState.PREPARING,
            expected_state=ExecutionState.CREATED,
        )
        self.services.store.transition_episode(
            episode.episode_id,
            ExecutionState.READY,
            expected_state=ExecutionState.PREPARING,
        )
        task_ref = self.intake.task.task_ref
        self.state = {
            "policy_revision": "policy:1",
            "capabilities": [
                {
                    "capability_id": "cap:read",
                    "grantee_refs": [ACTOR],
                    "action": "repository.read",
                    "decision": "allow",
                    "resources": [RESOURCE],
                    "constraints": {},
                    "task_ref": task_ref,
                },
                {
                    "capability_id": "cap:merge",
                    "grantee_refs": [ACTOR],
                    "action": "repository.merge",
                    "decision": "approval_required",
                    "resources": [RESOURCE],
                    "constraints": {},
                    "task_ref": task_ref,
                },
                {
                    "capability_id": "cap:delete-deny",
                    "grantee_refs": [ACTOR],
                    "action": "repository.delete",
                    "decision": "deny",
                    "resources": [RESOURCE],
                    "constraints": {},
                    "task_ref": task_ref,
                },
            ],
            "approvals": [],
            "delegations": [],
        }
        self.gateway = AuthorizationGateway(self.services, lambda _: self.state)

    def tearDown(self):
        self.tempdir.cleanup()

    def test_envelope_is_durable_derived_state(self):
        envelope = self.gateway.derive_envelope(self.intake.episode_id)
        episode = self.services.store.get_episode(self.intake.episode_id)
        self.assertEqual(episode.capability_revision, envelope.envelope_digest)
        self.assertEqual(self.gateway.latest_envelope(self.intake.episode_id).envelope_digest, envelope.envelope_digest)
        self.assertIn("cap:read", envelope.source_capability_refs)

    def test_allow_is_only_executable_outcome(self):
        effect = self.gateway.new_attempt(
            episode_id=self.intake.episode_id,
            action="repository.read",
            resource_ref=RESOURCE,
        )
        authorized = self.gateway.authorize_effect(effect)
        self.assertEqual(authorized.decision.result, "allow")

        denied = self.gateway.new_attempt(
            episode_id=self.intake.episode_id,
            action="repository.delete",
            resource_ref=RESOURCE,
        )
        with self.assertRaises(AuthorizationBlocked) as caught:
            self.gateway.authorize_effect(denied)
        self.assertEqual(caught.exception.decision.result, "deny")

    def test_default_deny_is_preserved(self):
        effect = self.gateway.new_attempt(
            episode_id=self.intake.episode_id,
            action="repository.write",
            resource_ref=RESOURCE,
        )
        with self.assertRaises(AuthorizationBlocked) as caught:
            self.gateway.authorize_effect(effect)
        self.assertEqual(caught.exception.decision.reason, "no_applicable_allow")

    def test_approval_required_waits_and_can_resume_after_current_approval(self):
        effect = self.gateway.new_attempt(
            episode_id=self.intake.episode_id,
            action="repository.merge",
            resource_ref=RESOURCE,
        )
        with self.assertRaises(AuthorizationBlocked) as caught:
            self.gateway.authorize_effect(effect)
        self.assertEqual(caught.exception.decision.result, "approval_required")
        episode = self.services.store.get_episode(self.intake.episode_id)
        self.assertEqual(episode.state, ExecutionState.WAITING_FOR_APPROVAL)

        self.state["approvals"].append({
            "approval_id": "approval:merge",
            "state": "active",
            "beneficiary_actor_ref": ACTOR,
            "action": "repository.merge",
            "resources": [RESOURCE],
            "constraints": {},
            "task_ref": self.intake.task.task_ref,
        })
        envelope = self.gateway.resume_after_approval(self.intake.episode_id)
        self.assertTrue(envelope.envelope_digest)
        authorized = self.gateway.authorize_effect(
            effect,
            expected_envelope_digest=envelope.envelope_digest,
        )
        self.assertEqual(authorized.decision.result, "allow")

    def test_revocation_or_state_change_invalidates_previous_envelope(self):
        envelope = self.gateway.derive_envelope(self.intake.episode_id)
        self.state["capabilities"][0]["revoked"] = True
        effect = self.gateway.new_attempt(
            episode_id=self.intake.episode_id,
            action="repository.read",
            resource_ref=RESOURCE,
        )
        with self.assertRaises(AuthorizationBlocked) as caught:
            self.gateway.authorize_effect(
                effect,
                expected_envelope_digest=envelope.envelope_digest,
            )
        self.assertEqual(caught.exception.decision.reason, "state_changed_since_decision")

    def test_expired_capability_fails_closed(self):
        self.state["capabilities"][0]["valid_until"] = "2000-01-01T00:00:00Z"
        effect = self.gateway.new_attempt(
            episode_id=self.intake.episode_id,
            action="repository.read",
            resource_ref=RESOURCE,
        )
        with self.assertRaises(AuthorizationBlocked) as caught:
            self.gateway.authorize_effect(effect)
        self.assertEqual(caught.exception.decision.result, "deny")
        self.assertEqual(caught.exception.decision.reason, "capability_expired")

    def test_persona_and_credentials_do_not_create_authority(self):
        effect = self.gateway.new_attempt(
            episode_id=self.intake.episode_id,
            action="repository.write",
            resource_ref=RESOURCE,
            parameters={"persona": "owner/admin"},
            credential_refs=("credential:present",),
        )
        with self.assertRaises(AuthorizationBlocked) as caught:
            self.gateway.authorize_effect(effect)
        self.assertEqual(caught.exception.decision.result, "deny")

    def test_decision_evidence_is_durable(self):
        effect = self.gateway.new_attempt(
            episode_id=self.intake.episode_id,
            action="repository.read",
            resource_ref=RESOURCE,
        )
        self.gateway.authorize_effect(effect)
        events = self.services.store.list_events(self.intake.episode_id)
        decision_events = [e for e in events if e.event_type == "runtime.authorization.decision"]
        self.assertEqual(len(decision_events), 1)
        self.assertEqual(decision_events[0].payload["attempted_effect"]["effect_id"], effect.effect_id)


if __name__ == "__main__":
    unittest.main()
