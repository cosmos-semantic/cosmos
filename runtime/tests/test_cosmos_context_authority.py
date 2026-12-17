"""Unit tests for Cosmos Context Authority (Phase DEF-1, GCCM Layer 1).

Covers the Merkle graph compiler, signed context lease lifecycle, context
delta tracking, and fail-closed capability revocation verdicts.
"""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from tools.cosmos_context_authority import (
    DRIFTED,
    EXPIRED,
    FORGED,
    GOVERNED_TIERS,
    INVALID,
    MISSING,
    TIER_0_READ,
    VALID,
    compile_merkle_tree,
    compile_workspace_tree,
    context_delta,
    file_digest,
    human_status,
    load_lease,
    mint_lease,
    next_generation,
    sha256_hex,
    verify_lease,
)

GOVERNED = ("docs/ROADMAP.md", "docs/ARCHITECTURE.md", "AGENTS.md")


class ContextAuthorityTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.write("AGENTS.md", "Cosmos agent entry point v1\n")
        self.write("docs/ROADMAP.md", "# Roadmap\nPhase DEF active\n")
        self.write("docs/ARCHITECTURE.md", "# Architecture\nGCCM\n")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, rel: str, content: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def mint(self, **kwargs):
        return mint_lease(
            self.root,
            actor_id="agent:test-actor",
            harness="unit-test-harness",
            task_id="T-1",
            task_title="Deploy governed worker",
            governed=GOVERNED,
            **kwargs,
        )


class MerkleCompilerTests(ContextAuthorityTestBase):
    def test_root_is_deterministic_and_order_independent(self) -> None:
        entries = {"a.md": file_digest(self.root / "AGENTS.md"),
                   "b.md": file_digest(self.root / "docs/ROADMAP.md")}
        tree_one = compile_merkle_tree(entries)
        tree_two = compile_merkle_tree(dict(reversed(list(entries.items()))))
        self.assertEqual(tree_one["root"], tree_two["root"])
        self.assertTrue(tree_one["root"].startswith("sha256:"))

    def test_root_is_sensitive_to_any_byte_change(self) -> None:
        tree_before = compile_workspace_tree(self.root, GOVERNED)
        self.write("docs/ROADMAP.md", "# Roadmap\nPhase DEF active (amended)\n")
        tree_after = compile_workspace_tree(self.root, GOVERNED)
        self.assertNotEqual(tree_before["root"], tree_after["root"])

    def test_odd_leaf_count_and_empty_set_are_well_defined(self) -> None:
        odd = compile_merkle_tree({"a": "d1", "b": "d2", "c": "d3"})
        self.assertTrue(odd["root"].startswith("sha256:"))
        even = compile_merkle_tree({"a": "d1", "b": "d2"})
        self.assertNotEqual(odd["root"], even["root"])
        empty = compile_merkle_tree({})
        self.assertTrue(empty["root"].startswith("sha256:"))

    def test_sha256_hex_domain_separates_string_and_bytes(self) -> None:
        self.assertEqual(sha256_hex("x"), sha256_hex(b"x"))
        self.assertNotEqual(sha256_hex("x"), sha256_hex("xx"))


class LeaseLifecycleTests(ContextAuthorityTestBase):
    def test_mint_then_verify_is_valid_with_tiers_granted(self) -> None:
        lease = self.mint()
        verdict = verify_lease(self.root, lease["lease_id"])
        self.assertEqual(verdict["status"], VALID)
        self.assertFalse(verdict["governed_capabilities_revoked"])
        self.assertTrue(verdict["capabilities"][TIER_0_READ].startswith("GRANTED"))
        for tier in GOVERNED_TIERS[:-1]:  # tier 4 denied by four-eyes policy
            self.assertIn("GRANTED", verdict["capabilities"][tier])
        self.assertIn("DENIED", verdict["capabilities"]["tier_4_production_deploy"])
        self.assertEqual(verdict["active_task"]["task_id"], "T-1")

    def test_generation_is_monotonic_per_store(self) -> None:
        first = self.mint()
        second = self.mint()
        self.assertEqual(second["generation"], first["generation"] + 1)
        self.assertEqual(next_generation(self.root), first["generation"] + 2)

    def test_missing_lease_fails_closed(self) -> None:
        verdict = verify_lease(self.root, "lease:cl-doesnotexist")
        self.assertEqual(verdict["status"], MISSING)
        self.assertTrue(verdict["governed_capabilities_revoked"])
        for tier in GOVERNED_TIERS:
            self.assertIn("REVOKED", verdict["capabilities"][tier])
        # Tier 0 read exemption survives revocation
        self.assertIn("GRANTED", verdict["capabilities"][TIER_0_READ])

    def test_load_lease_round_trip(self) -> None:
        lease = self.mint()
        loaded = load_lease(self.root, lease["lease_id"])
        self.assertEqual(loaded["lease_id"], lease["lease_id"])
        self.assertIsNone(load_lease(self.root, "lease:cl-absent"))


class FailClosedRevocationTests(ContextAuthorityTestBase):
    def test_governed_doc_edit_drifts_and_revokes_with_delta(self) -> None:
        lease = self.mint()
        self.write("docs/ARCHITECTURE.md", "# Architecture\nGCCM (contradicted)\n")
        verdict = verify_lease(self.root, lease["lease_id"])
        self.assertEqual(verdict["status"], DRIFTED)
        self.assertTrue(verdict["governed_capabilities_revoked"])
        self.assertTrue(verdict["delta"]["drifted"])
        changed_paths = [entry["path"] for entry in verdict["delta"]["changed"]]
        self.assertEqual(changed_paths, ["docs/ARCHITECTURE.md"])
        for tier in GOVERNED_TIERS:
            self.assertIn("REVOKED", verdict["capabilities"][tier])

    def test_delta_detects_added_and_removed_governed_docs(self) -> None:
        lease = self.mint()
        self.write("docs/EXTRA.md", "newly governed\n")
        governed = list(GOVERNED) + ["docs/EXTRA.md"]
        current = verify_lease(self.root, lease["lease_id"], governed=governed)
        self.assertEqual(current["status"], DRIFTED)
        self.assertEqual([e["path"] for e in current["delta"]["added"]], ["docs/EXTRA.md"])
        self.assertEqual(current["delta"]["removed"], [])

        narrowed = verify_lease(self.root, lease["lease_id"], governed=("AGENTS.md",))
        self.assertEqual(narrowed["status"], DRIFTED)
        removed = {e["path"] for e in narrowed["delta"]["removed"]}
        self.assertIn("docs/ARCHITECTURE.md", removed)
        self.assertIn("docs/ROADMAP.md", removed)

    def test_expired_lease_is_revoked(self) -> None:
        lease = self.mint(ttl_seconds=1)
        verdict = verify_lease(self.root, lease["lease_id"], now=time.time() + 30)
        self.assertEqual(verdict["status"], EXPIRED)
        self.assertTrue(verdict["governed_capabilities_revoked"])

    def test_tampered_lease_is_forged(self) -> None:
        lease = self.mint()
        # Attacker edits the stored lease payload without re-signing.
        loaded = load_lease(self.root, lease["lease_id"])
        loaded["capabilities"]["tier_4_production_deploy"] = "GRANTED"
        store = self.root / ".cosmos" / "context-leases"
        store_file = next(store.glob("lease-*.json"))
        record = json.loads(store_file.read_text(encoding="utf-8"))
        record["lease"] = loaded
        store_file.write_text(json.dumps(record), encoding="utf-8")

        verdict = verify_lease(self.root, lease["lease_id"])
        self.assertEqual(verdict["status"], FORGED)
        self.assertTrue(verdict["governed_capabilities_revoked"])

    def test_lease_forged_with_path_derived_key_is_rejected(self) -> None:
        # W1a.08 regression (audit C3): the key was sha256(domain | project path), so anyone
        # who knew the path could re-sign an escalated lease. Reproduce that attack.
        import hashlib
        from tools.cosmos_context_authority import HMAC_DOMAIN, lease_signature

        lease = self.mint()
        store_file = next((self.root / ".cosmos" / "context-leases").glob("lease-*.json"))
        record = json.loads(store_file.read_text(encoding="utf-8"))
        forged = {k: v for k, v in record["lease"].items() if k != "signature"}
        forged["capabilities"]["tier_4_production_deploy"] = "GRANTED"
        derived_key = hashlib.sha256(f"{HMAC_DOMAIN}|{self.root.resolve()}".encode("utf-8")).digest()
        forged["signature"] = lease_signature(derived_key, forged)
        record["lease"] = forged
        store_file.write_text(json.dumps(record), encoding="utf-8")

        verdict = verify_lease(self.root, lease["lease_id"])
        self.assertEqual(verdict["status"], FORGED)
        self.assertTrue(verdict["governed_capabilities_revoked"])

    def test_signing_key_is_random_persistent_and_per_project(self) -> None:
        from tools.cosmos_context_authority import KEY_FILE, ensure_signing_key

        first = ensure_signing_key(self.root)
        self.assertEqual(len(first), 32)
        self.assertEqual(ensure_signing_key(self.root), first)
        self.assertEqual((self.root / KEY_FILE).read_bytes(), first)
        with tempfile.TemporaryDirectory() as other:
            self.assertNotEqual(ensure_signing_key(Path(other)), first)

    def test_malformed_signing_key_fails_closed(self) -> None:
        from tools.cosmos_context_authority import KEY_FILE, ensure_signing_key

        key_path = self.root / KEY_FILE
        key_path.parent.mkdir(parents=True, exist_ok=True)
        key_path.write_bytes(b"short")
        with self.assertRaises(ValueError):
            ensure_signing_key(self.root)

    def test_task_binding_mismatch_is_invalid(self) -> None:
        lease = self.mint()
        verdict = verify_lease(self.root, lease["lease_id"], active_task_id="T-999")
        self.assertEqual(verdict["status"], INVALID)
        self.assertIn("Task binding mismatch", verdict["message"])
        self.assertTrue(verdict["governed_capabilities_revoked"])

    def test_unparseable_expiry_is_forged(self) -> None:
        lease = self.mint()
        store = self.root / ".cosmos" / "context-leases"
        store_file = next(store.glob("lease-*.json"))
        record = json.loads(store_file.read_text(encoding="utf-8"))
        record["lease"]["expires_at"] = "not-a-timestamp"
        store_file.write_text(json.dumps(record), encoding="utf-8")
        verdict = verify_lease(self.root, lease["lease_id"])
        self.assertEqual(verdict["status"], FORGED)


class DeltaProtocolTests(ContextAuthorityTestBase):
    def test_context_delta_token_efficient_shape(self) -> None:
        lease = self.mint()
        self.write("docs/ROADMAP.md", "# Roadmap\nPhase DEF active + delta\n")
        delta = context_delta(
            compile_workspace_tree(self.root, GOVERNED),
            {"documents": lease["context_integrity"]["document_digests"]},
        )
        self.assertTrue(delta["drifted"])
        self.assertEqual(len(delta["changed"]), 1)
        self.assertEqual(delta["changed"][0]["path"], "docs/ROADMAP.md")
        self.assertNotEqual(
            delta["changed"][0]["leased_digest"], delta["changed"][0]["current_digest"]
        )
        # Bodies never appear in the delta — only paths and digests.
        self.assertNotIn("Phase DEF active + delta", json.dumps(delta))

    def test_clean_delta_is_not_drifted(self) -> None:
        lease = self.mint()
        delta = context_delta(
            compile_workspace_tree(self.root, GOVERNED),
            {"documents": lease["context_integrity"]["document_digests"]},
        )
        self.assertFalse(delta["drifted"])
        self.assertEqual(delta["changed"], [])


class StatusReportTests(ContextAuthorityTestBase):
    def test_human_status_renders_valid_and_drifted(self) -> None:
        lease = self.mint()
        valid_report = human_status(verify_lease(self.root, lease["lease_id"]))
        self.assertIn("VALID", valid_report)
        self.assertIn("T-1", valid_report)

        self.write("AGENTS.md", "Cosmos agent entry point v2 (edited)\n")
        drifted_report = human_status(verify_lease(self.root, lease["lease_id"]))
        self.assertIn("DRIFTED", drifted_report)
        self.assertIn("[~] AGENTS.md", drifted_report)


if __name__ == "__main__":
    unittest.main()
