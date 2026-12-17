"""Tests for the single levels-of-done ladder (LOOP-3 / EXECUTION-PROTOCOL §16)."""
from __future__ import annotations

import unittest

from tools import cosmos_levels_of_done as L


class LevelsOfDoneTests(unittest.TestCase):
    def test_ladder_is_strictly_ordered(self):
        self.assertEqual(L.rank(L.PLANNED), 0)
        self.assertEqual(L.rank(L.ASSURED), len(L.LADDER) - 1)
        ranks = [L.rank(r) for r in L.LADDER]
        self.assertEqual(ranks, sorted(ranks))
        self.assertEqual(len(set(L.LADDER)), len(L.LADDER))  # no dupes

    def test_highest_picks_strongest_and_ignores_none(self):
        self.assertEqual(L.highest(L.IMPLEMENTED, L.OPERATIONAL, L.PLANNED), L.OPERATIONAL)
        self.assertEqual(L.highest(None, L.VERIFIED, None), L.VERIFIED)
        self.assertIsNone(L.highest(None, None))

    def test_cas_status_mapping(self):
        self.assertEqual(L.from_cas_status("WORKING"), L.OPERATIONAL)
        self.assertEqual(L.from_cas_status("DEGRADED"), L.INTEGRATED)
        self.assertEqual(L.from_cas_status("NOT_CONNECTED"), L.IMPLEMENTED)
        self.assertEqual(L.from_cas_status("ERROR"), L.IMPLEMENTED)
        self.assertEqual(L.from_cas_status("anything-unknown"), L.IMPLEMENTED)

    def test_obligation_state_mapping(self):
        self.assertEqual(L.from_obligation_state("CERTIFIED"), L.ASSURED)
        self.assertEqual(L.from_obligation_state("CLAIMED_UNCERTIFIED"), L.IMPLEMENTED)
        self.assertEqual(L.from_obligation_state("OPEN"), L.PLANNED)

    def test_capabilities_label_is_a_claim_capped_at_verified(self):
        self.assertEqual(L.from_capabilities_label("VERIFIED"), L.VERIFIED)
        self.assertEqual(L.from_capabilities_label("PARTIAL"), L.INTEGRATED)
        self.assertEqual(L.from_capabilities_label("FUTURE"), L.PLANNED)
        # A doc label never by itself reaches OPERATIONAL/ASSURED.
        self.assertLess(L.rank(L.from_capabilities_label("VERIFIED")), L.rank(L.OPERATIONAL))

    def test_for_capability_live_evidence_outranks_claims(self):
        # A WORKING probe (OPERATIONAL) beats a weaker doc label.
        self.assertEqual(
            L.for_capability(cas_status="WORKING", capabilities_label="PARTIAL"),
            L.OPERATIONAL,
        )

    def test_assured_requires_working_probe_and_receipt(self):
        # Receipt alone (no working probe) does not reach ASSURED.
        self.assertNotEqual(
            L.for_capability(cas_status="NOT_CONNECTED", has_certification_receipt=True),
            L.ASSURED,
        )
        # Working probe alone does not reach ASSURED.
        self.assertEqual(L.for_capability(cas_status="WORKING"), L.OPERATIONAL)
        # Both together do.
        self.assertEqual(
            L.for_capability(cas_status="WORKING", has_certification_receipt=True),
            L.ASSURED,
        )

    def test_for_capability_none_when_no_signals(self):
        self.assertIsNone(L.for_capability())


if __name__ == "__main__":
    unittest.main()
