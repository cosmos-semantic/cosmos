"""LC1.8 truth-drift regression guards: census, register, artifact, verify.

Proves the required adversarial matrix for ``tools.cosmos_truth_drift`` — the
census re-derives every candidate at HEAD with claim-present + evidence checks,
the register matches the qualifying census exactly, the artifact is deterministic
and independently verifiable, and no excluded candidate can silently open an
obligation. Mapping of the 24 required proofs to tests:

 1. false claim opens an obligation ............ AccountingProofs.test_01_false_claim_opens
 2. unproven claim opens nothing ............... AccountingProofs.test_02_unproven_opens_nothing
 3. duplicate claim -> one obligation ........... AccountingProofs.test_03_duplicate_one_obligation
 4. distinct claims -> distinct obligations .... AccountingProofs.test_04_distinct_stay_distinct
 5. alias reuse; similar-not-identical not reused  IdentityProofs.test_05_alias_reuse_and_boundary
 6. plan == actual ............................. ArithmeticProofs.test_06_plan_equals_actual
 7. idempotence ................................ ArithmeticProofs.test_07_idempotence
 8. exhausted generator hides nothing ........... ArithmeticProofs.test_08_exhausted_generator
 9. malformed evidence fails visible ........... FailClosedProofs.test_09_malformed_evidence
10. digest mismatch fails verify ............... FailClosedProofs.test_10_digest_mismatch
11. deterministic rerun ....................... DeterminismProofs.test_11_deterministic_rerun
12. register rows match census ................. RegisterProofs.test_12_register_matches_census
13. citation missing keeps obligation ......... RegisterProofs.test_13_ccitation_missing_keeps
14. missing source reported ................... RegisterProofs.test_14_missing_source_reported
15. no certified defect obligations ........... ScopeProofs.test_15_no_certified_defects
16. every exclusion has a reason ............... ScopeProofs.test_16_exclusion_reasons_valid
17. LC1.6 claim findings accounted 19/19 ..... CoverageProofs.test_17_lc16_accounted
18. LC1.4 overstated accounted 7/7 ........... CoverageProofs.test_18_lc14_accounted
19. Effect Broker divergence not double-counted CoverageProofs.test_19_effect_broker_once
20. missing_evidence_locations = 8 carried .. CoverageProofs.test_20_missing_evidence_carried
21. no repairs in diff ........................ IntegrityProofs.test_21_no_repairs
22. certification scope exact ................. IntegrityProofs.test_22_certification_scope
23. artifact self-verify ...................... IntegrityProofs.test_23_artifact_self_verify
24. LC1.9 not started ......................... IntegrityProofs.test_24_lc19_not_started

Adversarial cases mutate *fixture* repositories in temp dirs or doctored
census/artifact inputs only — destructive simulation never touches the real repo.
"""

from __future__ import annotations

import json
import shutil
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools import cosmos_truth_drift as TD  # noqa: E402
from tools import cosmos_obligations as O  # noqa: E402

LC18_ANCHOR = "ecc67e35f2a9414aebd5157ad6bae9ffc7f07378"


class _historical_worktree:
    """Isolated temporary detached worktree at a historical ref.

    Creates a throwaway worktree so tests can evaluate historical closure
    conditions without switching the shared working tree. Deterministic
    cleanup via git worktree remove.
    """

    def __init__(self, ref: str) -> None:
        self.ref = ref
        self._tmp: tempfile.TemporaryDirectory | None = None
        self.path: Path | None = None

    def __enter__(self) -> Path:
        self._tmp = tempfile.TemporaryDirectory(prefix="lc18-anchor-")
        base = Path(self._tmp.name)
        wt = base / "wt"
        proc = subprocess.run(
            ["git", "worktree", "add", "--detach", str(wt), self.ref],
            cwd=_REPO_ROOT, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"worktree add failed: {proc.stderr}")
        self.path = wt
        return wt

    def __exit__(self, *exc: Any) -> None:
        if self.path is not None:
            subprocess.run(
                ["git", "worktree", "remove", "--force", str(self.path)],
                cwd=_REPO_ROOT, capture_output=True)
        if self._tmp is not None:
            self._tmp.cleanup()
        self.path = None
        self._tmp = None


def _write_minimal_project(root: Path) -> None:
    """Create a minimal governance skeleton (empty ledger + no sources)."""
    gov = root / "governance" / "obligations"
    gov.mkdir(parents=True, exist_ok=True)
    (gov / "ledger.jsonl").write_text("", encoding="utf-8")
    (gov / "sources.json").write_text(json.dumps({
        "schema": "cosmos.obligation-sources/1",
        "description": "test fixture",
        "sources": [],
    }), encoding="utf-8")


class AccountingProofs(unittest.TestCase):
    """Obligation accounting: what opens, what doesn't, what stays distinct."""

    def test_01_false_claim_opens(self) -> None:
        """Every qualifying candidate has a durable OPEN obligation in the registry."""
        root = _REPO_ROOT
        reg = O.load_registry(root)
        cen = TD.census(root)
        qualifying = [e for e in cen["candidates"] if e["disposition"] == "QUALIFIES"]
        # Governed re-derivation 2026-09-28 (DEC-2026-0927-01): 3 of the 8
        # LC1.8 rows remain qualifying (L1, L4, L5 — false claim still stands at
        # HEAD); L2/L3/L6/L7/L8 are resolved (claim true at HEAD, closed in the
        # register with evidence). Their obligations remain OPEN regardless —
        # asserted independently by test_04/test_15/test_25.
        self.assertEqual(len(qualifying), 3)
        for entry in qualifying:
            ob = reg.get(entry["identity"])
            self.assertIsNotNone(ob, f"{entry['cid']}: obligation {entry['identity']} missing")
            self.assertEqual(ob.state, "OPEN", f"{entry['cid']}: not OPEN")
            self.assertIsNone(ob.closure, f"{entry['cid']}: unexpectedly closed")

    def test_02_unproven_opens_nothing(self) -> None:
        """CLAIM_NOT_LIVE_PROVABLE / UNPROVEN candidates open zero obligations."""
        root = _REPO_ROOT
        reg = O.load_registry(root)
        cen = TD.census(root)
        excluded = [e for e in cen["candidates"] if e["disposition"] == "EXCLUDED"]
        # 30 original exclusions + 5 rows closed by the 2026-09-28 governed
        # re-derivation + L9 closed by the W1.02 hardening (all
        # CLAIM_RESOLVED_AT_HEAD), recomputed not pinned.
        self.assertEqual(len(excluded), 30 + 6)
        for entry in excluded:
            if entry["reason"] == TD.R_RESOLVED:
                # A resolved row DID open an obligation at LC1.8 — it must keep
                # its real identity (still OPEN; never an excluded-cid orphan).
                self.assertTrue(entry["identity"].startswith("OBL-LAUNCH-AUDIT-"),
                                f"{entry['cid']}: resolved row lost its obligation identity")
                continue
            # No obligation id is assigned to the other excluded candidates.
            self.assertEqual(entry["identity"], "",
                             f"{entry['cid']}: excluded candidate has an identity")
        # The LAUNCH-AUDIT obligations are exactly the eight audit rows opened
        # for L2-L9 (L4/L5 still qualifying; L2/L3/L6/L7/L8/L9 resolved but
        # never deleted from the registry).
        audit_obl = [oid for oid in reg if oid.startswith("OBL-LAUNCH-AUDIT-")]
        self.assertEqual(len(audit_obl), 8,
                         f"expected 8 audit obligations, got {len(audit_obl)}")

    def test_03_duplicate_one_obligation(self) -> None:
        """CF12+CF13 (two LC1.6 findings, one claim) and AGENTS.md:56 corroboration
        collapse into exactly one obligation (L5), never a second row."""
        root = _REPO_ROOT
        reg = O.load_registry(root)
        l5 = reg.get("OBL-LAUNCH-AUDIT-L5")
        self.assertIsNotNone(l5)
        # Exactly one citation key for L5 (the register row); the duplicate
        # LC1.6 finding and the AGENTS.md corroboration are provenance, not rows.
        self.assertEqual(len(l5.citations), 1,
                         "duplicate claim must not create a second citation")
        rows = TD.register_rows(root)
        l5_rows = [r for r in rows if r["id"] == "AUDIT-L5"]
        self.assertEqual(len(l5_rows), 1)

    def test_04_distinct_stay_distinct(self) -> None:
        """L3 vs L4 (guard refusal vs scope overstatement) and L5/L6/L7 (same
        line, three distinct claims) stay distinct obligations."""
        root = _REPO_ROOT
        reg = O.load_registry(root)
        for oid in ("OBL-LAUNCH-AUDIT-L3", "OBL-LAUNCH-AUDIT-L4",
                    "OBL-LAUNCH-AUDIT-L5", "OBL-LAUNCH-AUDIT-L6", "OBL-LAUNCH-AUDIT-L7"):
            self.assertIn(oid, reg, f"{oid} missing")
            self.assertEqual(reg[oid].state, "OPEN")


class IdentityProofs(unittest.TestCase):
    """Alias reuse vs similar-but-not-identical non-reuse."""

    def test_05_alias_reuse_and_boundary(self) -> None:
        """L1 aliases onto pre-existing A6 (CITATION_ADDED, no OPENED);
        a similar-but-not-identical claim (L2 detect-mode feature) is NOT reused."""
        root = _REPO_ROOT
        reg = O.load_registry(root)
        events = O.read_events(root)
        # A6: the LC1.8 sync added a citation but did not re-open it.
        a6_opened = [e for e in events
                     if e["obligation_id"] == "OBL-PROGRAM-AUDIT-A6" and e["event"] == "OPENED"]
        a6_keys = [e for e in events
                   if e["obligation_id"] == "OBL-PROGRAM-AUDIT-A6"
                   and e["event"] == "CITATION_ADDED"
                   and TD.REGISTER_PATH in str(e.get("citation_key"))]
        self.assertEqual(len(a6_opened), 1, "A6 opened exactly once (historically)")
        self.assertEqual(len(a6_keys), 1, "L1 aliased as one CITATION_ADDED")
        # L2 is similar in theme (lifecycle/detect-mode) but a distinct claim:
        # it opened a NEW obligation rather than aliasing onto A6 or W0.5.08.
        l2 = reg.get("OBL-LAUNCH-AUDIT-L2")
        self.assertIsNotNone(l2)
        self.assertNotEqual(l2.obligation_id, "OBL-PROGRAM-AUDIT-A6")
        # The near-miss existing obligation (W0.5.08 detect-mode feature) is untouched.
        w058 = reg.get("OBL-PROGRAM-W0.5.08")
        self.assertIsNotNone(w058, "near-miss W0.5.08 must remain its own obligation")
        self.assertNotIn(TD.REGISTER_PATH, str(w058.citations.keys()))


class ArithmeticProofs(unittest.TestCase):
    """plan == actual == after; idempotence; generator discipline."""

    def test_06_plan_equals_actual(self) -> None:
        root = _REPO_ROOT
        arith = TD.ledger_arithmetic(root)
        self.assertEqual(arith["verdict"], "PASS", arith["problems"])
        self.assertEqual(arith["actual"]["total"], 15)
        self.assertEqual(arith["actual"]["by_event"], {"OPENED": 7, "CITATION_ADDED": 8})
        self.assertEqual(arith["before"]["events"] + arith["actual"]["total"],
                         arith["after"]["events"])

    def test_07_idempotence(self) -> None:
        root = _REPO_ROOT
        pending, missing = O.plan_sync(root)
        self.assertEqual(len(pending), 0, f"ledger behind sources: {len(pending)} events")
        self.assertEqual(missing, [])

    def test_08_exhausted_generator(self) -> None:
        """A generator that can only be consumed once must still yield the full
        candidate list (materialized once, never re-iterated)."""
        cands = TD.CANDIDATES
        # Simulate the hazard: a one-shot generator wrapping the candidate list.
        def one_shot():
            yield from cands
        gen = one_shot()
        first = list(gen)  # consume it
        second = list(gen)  # exhausted — must be empty
        self.assertEqual(len(first), len(cands))
        self.assertEqual(len(second), 0)
        # Census materializes once and derives everything from that snapshot.
        root = _REPO_ROOT
        result = TD.census(root, candidates=iter(cands))
        self.assertEqual(result["counts"]["candidates"], len(cands))
        # Counts recomputed by the 2026-09-28 governed re-derivation (five rows
        # resolved) plus L9 resolved by W1.02: six resolve, three qualify.
        self.assertEqual(result["counts"]["qualifying"], 3)
        self.assertEqual(result["counts"]["excluded"], 36)


class FailClosedProofs(unittest.TestCase):
    """Malformed evidence and tampered artifacts fail visibly, never silently."""

    def test_09_malformed_evidence(self) -> None:
        root = _REPO_ROOT
        # Unknown check kind.
        with self.assertRaises(TD.TruthDriftError):
            TD.run_check(root, TD.Check("no_such_kind", "whatever"))
        # Missing evidence file for a content check.
        with self.assertRaises(TD.TruthDriftError):
            TD.run_check(root, TD.Check("regex_in_file", "does/not/exist.md", pattern="x"))
        # Bad artifact JSON pointer.
        with self.assertRaises(TD.TruthDriftError):
            TD.run_check(root, TD.Check("artifact_field", TD.E_LC14,
                                          pattern="no.such.pointer", expected=1))
        # A candidate whose claim vanished from HEAD fails the census.
        phantom = TD.C("X99", "claim that no longer exists", "AGENTS.md",
                       r"this text is not in AGENTS.md at all")
        result = TD.census(root, candidates=[phantom])
        self.assertEqual(result["verdict"], "FAIL")
        self.assertTrue(any("no longer present" in f for f in result["failures"]))

    def test_10_digest_mismatch(self) -> None:
        """verify_artifact fails when any consumed-input digest is tampered."""
        root = _REPO_ROOT
        artifact = TD.build_artifact(root)
        # Tamper: flip one digest.
        rel = TD.REGISTER_PATH
        artifact["digests"][rel] = "sha256:" + "0" * 64
        result = TD.verify_artifact(root, artifact)
        self.assertEqual(result["verify_verdict"], "FAIL")
        self.assertTrue(any(rel in r for r in result["verify_reasons"]))


class DeterminismProofs(unittest.TestCase):
    """The census and artifact are byte-identical on rerun (no wall-clock)."""

    def test_11_deterministic_rerun(self) -> None:
        root = _REPO_ROOT
        c1 = json.dumps(TD.census(root), sort_keys=True)
        c2 = json.dumps(TD.census(root), sort_keys=True)
        self.assertEqual(c1, c2)
        a1 = TD.build_artifact(root)
        a2 = TD.build_artifact(root)
        self.assertEqual(a1, a2)
        self.assertNotIn("generated_at", a1)
        self.assertNotIn("generated_at", json.dumps(a1))


class RegisterProofs(unittest.TestCase):
    """Register extraction: rows match the census; removal keeps obligations."""

    def test_12_register_matches_census(self) -> None:
        root = _REPO_ROOT
        result = TD.register_check(root)
        self.assertEqual(result["verdict"], "PASS", result["problems"])
        self.assertEqual(len(result["rows"]), 9)
        cen = TD.census(root)
        qualifying = {e["cid"] for e in cen["candidates"] if e["disposition"] == "QUALIFIES"}
        resolved = {e["cid"] for e in cen["candidates"]
                    if e["disposition"] == "EXCLUDED" and e["reason"] == TD.R_RESOLVED}
        open_rows = [r for r in result["rows"] if r["state"] == O.CITE_OPEN]
        closed_rows = [r for r in result["rows"] if r["state"] == "closed"]
        # Open rows match the qualifying census exactly; closed rows match the
        # resolved census exactly (2026-09-28 governed re-derivation + L9/W1.02).
        self.assertEqual({r["id"].removeprefix("AUDIT-") for r in open_rows}, qualifying)
        self.assertEqual({r["id"].removeprefix("AUDIT-") for r in closed_rows}, resolved)
        self.assertEqual((len(open_rows), len(closed_rows)), (3, 6))
        for row in result["rows"]:
            self.assertIn(row["severity"], ("P0", "P1", "P2"))
            if row["state"] == "closed":
                # Never a silent edit: every closed row records its date.
                self.assertRegex(row["status_cell"], r"\d{4}-\d{2}-\d{2}")

    def test_13_citation_missing_keeps(self) -> None:
        """Removing a register row plans CITATION_MISSING; the obligation is
        never deleted (extraction never removes obligations)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_project(root)
            # Seed one obligation via a findings-table source.
            src_doc = root / "docs" / "ver" / "R.md"
            src_doc.parent.mkdir(parents=True)
            src_doc.write_text(
                "| ID | Finding | Status | Sev | Evidence |\n"
                "|---|---|---|---|---|\n"
                "| A1 | test claim | OPEN | P1 | evidence |\n", encoding="utf-8")
            sources = root / "governance" / "obligations" / "sources.json"
            sources.write_text(json.dumps({
                "schema": "cosmos.obligation-sources/1",
                "description": "t",
                "sources": [{"namespace": "TEST", "path": "docs/ver/R.md",
                             "extractors": ["findings-table"],
                             "authority": "t"}],
            }), encoding="utf-8")
            events, _ = O.plan_sync(root)
            self.assertEqual(len(events), 2)  # OPENED + CITATION_ADDED
            O.sync(root)
            reg = O.load_registry(root)
            self.assertIn("OBL-TEST-AUDIT-A1", reg)
            # Now remove the row.
            src_doc.write_text("| ID | Finding | Status | Sev | Evidence |\n"
                               "|---|---|---|---|---|\n", encoding="utf-8")
            events, _ = O.plan_sync(root)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["event"], "CITATION_MISSING")
            # Obligation still exists after sync.
            O.sync(root)
            reg = O.load_registry(root)
            self.assertIn("OBL-TEST-AUDIT-A1", reg)

    def test_14_missing_source_reported(self) -> None:
        """A declared source that doesn't exist is reported in missing_sources,
        never silently ignored."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_project(root)
            sources = root / "governance" / "obligations" / "sources.json"
            sources.write_text(json.dumps({
                "schema": "cosmos.obligation-sources/1",
                "description": "t",
                "sources": [{"namespace": "TEST", "path": "docs/ghost.md",
                             "extractors": ["findings-table"],
                             "authority": "t"}],
            }), encoding="utf-8")
            _, missing = O.plan_sync(root)
            self.assertEqual(missing, ["docs/ghost.md"])


class ScopeProofs(unittest.TestCase):
    """Certification scope and exclusion-reason hygiene."""

    def test_15_no_certected_defects(self) -> None:
        root = _REPO_ROOT
        reg = O.load_registry(root)
        for oid in TD.LC18_NEW_OBLIGATIONS + (TD.LC18_ALIAS_TARGET,):
            ob = reg.get(oid)
            self.assertIsNotNone(ob, f"{oid} missing")
            self.assertEqual(ob.state, "OPEN", f"{oid} must stay OPEN")
            self.assertIsNone(ob.closure)

    def test_16_exclusion_reasons_valid(self) -> None:
        root = _REPO_ROOT
        cen = TD.census(root)
        for entry in cen["candidates"]:
            if entry["disposition"] == "EXCLUDED":
                self.assertIn(entry["reason"], TD.EXCLUSION_REASONS,
                              f"{entry['cid']}: invalid reason {entry['reason']!r}")
        by_reason = cen["counts"]["by_reason"]
        # Zeroes are recorded, not hidden: every reason with 0 must still be
        # representable in the vocabulary (checked via total accounting below).
        # 36 = 30 original exclusions + 5 CLAIM_RESOLVED_AT_HEAD closures
        # (2026-09-28 governed re-derivation) + L9 resolved by W1.02.
        self.assertEqual(sum(by_reason.values()), 36)


class CoverageProofs(unittest.TestCase):
    """Every certified LC1 contradiction candidate is accounted for."""

    def test_17_lc16_accounted(self) -> None:
        root = _REPO_ROOT
        cen = TD.census(root)
        # 19 LC1.6 claim findings: 6 mapped (CF7->L1, CF9->L2, CF11->L3,
        # CF10->L4, CF12->L5, CF13->L5) + 13 individually excluded.
        # The E-prefix filter (2026-09-28 re-derivation note): L2/L3 are now
        # EXCLUDED as CLAIM_RESOLVED_AT_HEAD but are LC1.6's *mapped* rows, not
        # structural exclusions — CF9/CF11 remain mapped, so only E08-E20 count.
        lc16_excluded = [e for e in cen["candidates"]
                         if e["disposition"] == "EXCLUDED"
                         and e["cid"].startswith("E")
                         and e["provenance"] and any(p.startswith("LC1.6:CF")
                                                     for p in e["provenance"])]
        self.assertEqual(len(lc16_excluded), 13)
        mapped = {"CF7": "L1", "CF9": "L2", "CF11": "L3", "CF10": "L4",
                  "CF12": "L5", "CF13": "L5"}
        for cf, expected in mapped.items():
            entry = next((e for e in cen["candidates"] if e["cid"] == expected), None)
            self.assertIsNotNone(entry, f"{expected} missing")
            # L5 carries a combined "CF12+CF13" provenance entry.
            self.assertTrue(any(cf in p for p in entry["provenance"]),
                            f"{expected} missing provenance {cf}")
        # LC1.6 totals from the regenerated artifact agree: 16 live claim
        # findings at HEAD (2026-09-28 regen — 3 of the original 19 were
        # repaired by governed merges: EP-12 check-runner wiring, EP-18 stale
        # lifecycle comment, EP-19 post-commit refresh; the 6+13=19 accounting
        # above is the static LC1.6 corpus and is unchanged).
        result = TD.run_check(root, TD.Check(
            "artifact_field", TD.E_LC16, "census.aggregates.claim_findings_total",
            expected=16, detail="LC1.6 claim findings total (regenerated 2026-09-28)"))
        self.assertTrue(result["ok"], result)

    def test_18_lc14_accounted(self) -> None:
        root = _REPO_ROOT
        cen = TD.census(root)
        lc14 = [e for e in cen["candidates"]
                if e["disposition"] == "EXCLUDED"
                and e["provenance"] and any(p.startswith("LC1.4:CLAIM_OVERSTATED")
                                           for p in e["provenance"])]
        self.assertEqual(len(lc14), 7)
        for entry in lc14:
            self.assertTrue(entry["re_derivation"],
                            f"{entry['cid']}: LC1.4 row lacks re-derivation evidence")

    def test_19_effect_broker_once(self) -> None:
        root = _REPO_ROOT
        cen = TD.census(root)
        e21 = next(e for e in cen["candidates"] if e["cid"] == "E21")
        self.assertEqual(e21["reason"], "EVIDENCE_METHOD_DRIFT")
        self.assertTrue(all(c["ok"] for c in e21["checks"]))
        reg = O.load_registry(root)
        eb = [oid for oid in reg if "EFFECT-BROKER" in oid.upper()]
        self.assertEqual(eb, [], "Effect Broker divergence must not open an obligation")

    def test_20_missing_evidence_carried(self) -> None:
        root = _REPO_ROOT
        result = TD.run_check(root, TD.Check(
            "artifact_field", TD.E_LC16, "census.aggregates.missing_evidence_locations",
            expected=8, detail="8 missing-evidence locations (7 pre-R5 + DEC-2026-0930-01)"))
        self.assertTrue(result["ok"], result)
        artifact = TD.build_artifact(root)
        inv22 = artifact["invariants"]["INV-22"]
        self.assertEqual(inv22["status"], "PASS")
        self.assertEqual(inv22["evidence"]["carried"], 8)


class IntegrityProofs(unittest.TestCase):
    """No repairs, exact certification scope, self-verify, LC1.9 not started."""

    def test_21_no_repairs(self) -> None:
        root = _REPO_ROOT
        artifact = TD.build_artifact(root)
        inv23 = artifact["invariants"]["INV-23"]
        self.assertEqual(inv23["status"], "PASS", inv23["evidence"])
        self.assertEqual(inv23["evidence"]["changed"], [])
        # 2026-09-28 governed epoch refresh (DEC-2026-0927-01): INV-23 is
        # scoped to LC1.8's own epoch (base -> LC1.8 closure anchor) and must
        # surface — never hide — every protected path changed by later governed
        # merges (recorded verbatim against a fresh live diff).
        ev = inv23["evidence"]
        self.assertEqual(ev["epoch"]["base"], TD.BASE_COMMIT)
        self.assertEqual(ev["epoch"]["anchor"], TD.LC18_ANCHOR)
        proc = subprocess.run(
            ["git", "-C", str(root), "diff", "--name-only", TD.LC18_ANCHOR, "--",
             *TD.PROTECTED_PATHS],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=True)
        live = sorted(l for l in proc.stdout.splitlines() if l.strip())
        self.assertEqual(sorted(ev["changed_since_anchor"]), live,
                         "post-anchor protected-path changes must be recorded, not dropped")
        self.assertEqual(ev["count_since_anchor"], len(live))

    def test_22_certification_scope(self) -> None:
        """LC1.8 closure conditions evaluated at the historical LC1.8 anchor."""
        with _historical_worktree(LC18_ANCHOR) as root:
            artifact = TD.build_artifact(root)
            self.assertEqual(artifact["certification_scope"], [TD.LC18_CERTIFICATION_TARGET])
            self.assertFalse(artifact["auto_certify_used"])
            inv24 = artifact["invariants"]["INV-24"]
            self.assertEqual(inv24["status"], "PASS", inv24["evidence"])

    def test_23_artifact_self_verify(self) -> None:
        """LC1.8 artifact self-verifies PASS at the historical LC1.8 closure state."""
        # Row L9 (W1.02 tool-hang) post-dates this anchor: at the LC1.8 closure
        # state it did not exist, so the anchor-era candidate set is what gets
        # evaluated — the machinery under proof is unchanged, and L9 is proved
        # separately at HEAD (test_12 + census verdict above).
        anchor_cands = [c for c in TD.CANDIDATES if c.cid != "L9"]
        with _historical_worktree(LC18_ANCHOR) as root, \
                mock.patch.object(TD, "CANDIDATES", anchor_cands):
            artifact = TD.build_artifact(root)
            result = TD.verify_artifact(root, artifact)
            self.assertEqual(result["verify_verdict"], "PASS", result["verify_reasons"])

    def test_24_lc19_not_started_at_lc18_closure(self) -> None:
        """At LC1.8 closure, LC1.9 has no closure and no execution artifacts."""
        with _historical_worktree(LC18_ANCHOR) as root:
            artifact = TD.build_artifact(root)
            self.assertFalse(artifact["lc19_started"])
            reg = O.load_registry(root)
            lc19_ob = reg.get("OBL-LAUNCH-LC1.9")
            # The plan's work-unit obligation may exist but must be unexecuted.
            if lc19_ob is not None:
                self.assertIsNone(lc19_ob.closure, "LC1.9 must not be certified at LC1.8 closure")
            lc19_files = list((root / "docs" / "verification").glob("*lc1.9*"))
            self.assertEqual(lc19_files, [], "no LC1.9 execution artifacts may exist at LC1.8 closure")

    def test_25_current_state_coverage(self) -> None:
        """Current-state: 9 truth-drift defects OPEN, LC1.8 CERTIFIED, LC1.9 may be CERTIFIED."""
        root = _REPO_ROOT
        reg = O.load_registry(root)
        # All 9 truth-drift defect obligations remain OPEN.
        for oid in ("OBL-PROGRAM-AUDIT-A6", "OBL-LAUNCH-AUDIT-L2", "OBL-LAUNCH-AUDIT-L3",
                    "OBL-LAUNCH-AUDIT-L4", "OBL-LAUNCH-AUDIT-L5", "OBL-LAUNCH-AUDIT-L6",
                    "OBL-LAUNCH-AUDIT-L7", "OBL-LAUNCH-AUDIT-L8", "OBL-LAUNCH-AUDIT-L9"):
            ob = reg[oid]
            self.assertEqual(ob.state, "OPEN", f"{oid} must remain OPEN")
            self.assertIsNone(ob.closure, f"{oid} must not be closed")
        # LC1.8 remains CERTIFIED.
        lc18 = reg["OBL-LAUNCH-LC1.8"]
        self.assertEqual(lc18.state, "CERTIFIED")
        # LC1.9 may now legitimately be CERTIFIED (no longer requires unstarted).
        lc19 = reg.get("OBL-LAUNCH-LC1.9")
        if lc19 is not None:
            self.assertIn(lc19.state, ("OPEN", "CERTIFIED"),
                          "LC1.9 may be OPEN or CERTIFIED, not something else")


if __name__ == "__main__":
    unittest.main()
