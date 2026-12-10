"""LC1.5 regression guards: the claims-vs-reality classification ladder.

Proves the required adversarial matrix for ``tools.cosmos_claims_matrix`` (a
read-only classification composition layer — never a second capability registry,
never a repair tool):

* complete population coverage (every launch-relevant row appears exactly once);
* no duplicate capability identities;
* no silently omitted rows (a row without certified LC1.4 evidence is flagged);
* deterministic output ordering (independent of input iteration order);
* classifications are evidence-derived;
* documentation labels cannot override observed reality;
* missing implementation cannot classify as implemented-or-higher;
* unproven connection cannot classify as connected-or-higher;
* absent governed probe evidence cannot classify as live-probed;
* absent valid assurance/certification evidence cannot classify as
  certified/assured (with a positive control proving the rule CAN fire);
* disabled and not-present states cannot be accidentally promoted;
* malformed/exhausted iterators or missing citations cannot hide negative
  evidence;
* rerunning against identical repository state produces materially identical
  results.

The ``classify`` ladder takes no claim/label parameter at all, so labels cannot
influence the outcome by construction; this file proves it structurally and
behaviourally.
"""
from __future__ import annotations

import inspect
import json
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from tools import cosmos_capability_health as H
from tools import cosmos_capability_reconciliation as cr
from tools import cosmos_claims_matrix as m


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(root), *args], check=True,
                          capture_output=True, text=True, encoding="utf-8")
    return proc.stdout.strip()


def make_repo(root: Path, rows: list[tuple[str, str, str]], *,
              files: dict[str, str] | None = None) -> Path:
    """rows = (name, backticked implementation cell, verification claim)."""
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "cosmos-test@example.invalid")
    git(root, "config", "user.name", "Cosmos LC1.5 Tests")
    git(root, "config", "commit.gpgsign", "false")
    (root / "docs").mkdir(parents=True, exist_ok=True)
    header = ("# Cosmos Capabilities\n\n"
              "| Capability | What | Implementation | Verification | Reveal |\n"
              "| --- | --- | --- | --- | --- |\n")
    body = "".join(
        f"| {name} | does a thing | {impl} | {verification} | reveal |\n"
        for (name, impl, verification) in rows
    )
    (root / "docs" / "CAPABILITIES.md").write_text(header + body, encoding="utf-8")
    for rel, content in (files or {}).items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-m", "fixture")
    return root


def lc14_record(root: Path, name: str, cell: str, *,
                probe_id: str | None = None,
                probe_result: str = "NO_LIVE_PROBE",
                section: str = "Fixture — capabilities") -> dict[str, Any]:
    """Build an LC1.4-shaped record that is *consistent with the fixture tree*
    (the same canonical functions LC1.4 itself used), so the cross-checks hold and
    only the dimension under test varies.
    """
    cites = list(H._cited_paths(cell))
    present = [p for p in cites if H._path_present(root, p)]
    integ = cr._integration_status(root, present, cr._surface_texts(root))[0]
    return {
        "name": name, "section": section,
        "implementation_status": "PRESENT" if present else "MISSING",
        "implementation_citations": cites,
        "actual_implementation_evidence": present,
        "missing_implementation_paths": [p for p in cites if p not in present],
        "integration_status": integ,
        "integration_entrypoint": "", "integration_evidence_source": "",
        "live_probe_id": probe_id, "live_probe_result": probe_result,
        "probe_evidence_detail": "injected probe result",
        "stated_verification": "", "observed_status": "", "claim_relation": "",
        "duplicate_identity": False, "unavailable_or_unprovable": [],
    }


CLI_SURFACE = "tools/cosmos.py"
IMPL = "tools/isolated_module.py"
OTHER_IMPL = "tools/other_module.py"
IMPL_SRC = "VALUE = 1\n"
SURFACE_SRC = "from tools import isolated_module  # isolated_module\n"


def full_evidence_repo(tmp: str, *, label: str = "VERIFIED") -> tuple[Path, list[dict[str, Any]]]:
    """impl present + governed surface integration confirmed + WORKING probe bound."""
    root = make_repo(Path(tmp) / "repo",
                     [("Full widget", f"`{IMPL}`", label)],
                     files={IMPL: IMPL_SRC, CLI_SURFACE: SURFACE_SRC})
    recs = [lc14_record(root, "Full widget", f"`{IMPL}`",
                        probe_id="fixture-probe", probe_result="WORKING")]
    return root, recs


class PopulationCoverageTests(unittest.TestCase):
    def test_complete_population_coverage(self):
        rows = [("Alpha cap", "`tools/a.py`", "VERIFIED"),
                ("Beta cap", "`tools/b.py`", "PARTIAL"),
                ("Gamma cap", "`tools/does_not_exist.py`", "VERIFIED")]
        with tempfile.TemporaryDirectory(prefix="lc15-pop-") as tmp:
            root = make_repo(Path(tmp) / "repo", rows,
                             files={"tools/a.py": IMPL_SRC, "tools/b.py": IMPL_SRC})
            recs = [lc14_record(root, n, c) for (n, c, _v) in rows]
            p = m.collect(root, lc14_records=recs)
            self.assertEqual(p["population"]["launch_relevant"], len(rows))
            self.assertEqual(p["counts"]["total"], len(rows))
            names = [r["capability"]["name"] for r in p["records"]]
            self.assertEqual(names, sorted({n for (n, _c, _v) in rows}),
                             "every launch-relevant capability appears exactly once")
            self.assertTrue(all(r["classification"] in m.CLASSIFICATIONS for r in p["records"]))
            self.assertEqual(sum(p["counts"][k] for k in m.CLASSIFICATIONS), len(rows))
            self.assertTrue(all(p["checks"].values()), p["checks"])

    def test_non_commissioned_rows_are_excluded_from_the_population(self):
        rows = [("Live cap", "`tools/a.py`", "VERIFIED"),
                ("Future cap", "`tools/f.py`", "FUTURE"),
                ("Pending cap", "`tools/p.py`", "PENDING")]
        with tempfile.TemporaryDirectory(prefix="lc15-excl-") as tmp:
            root = make_repo(Path(tmp) / "repo", rows, files={"tools/a.py": IMPL_SRC})
            recs = [lc14_record(root, "Live cap", "`tools/a.py`")]
            p = m.collect(root, lc14_records=recs)
            names = [r["capability"]["name"] for r in p["records"]]
            self.assertEqual(names, ["Live cap"])
            excluded = {e["name"] for e in p["population"]["excluded_not_commissioned"]}
            self.assertEqual(excluded, {"Future cap", "Pending cap"})

    def test_duplicate_identity_is_surfaced_not_overwritten(self):
        rows = [("Twin cap", "`tools/a.py`", "VERIFIED"),
                ("Twin cap", "`tools/b.py`", "VERIFIED")]
        with tempfile.TemporaryDirectory(prefix="lc15-dup-") as tmp:
            root = make_repo(Path(tmp) / "repo", rows,
                             files={"tools/a.py": IMPL_SRC, "tools/b.py": IMPL_SRC})
            recs = [lc14_record(root, "Twin cap", "`tools/a.py`"),
                    lc14_record(root, "Twin cap", "`tools/b.py`")]
            p = m.collect(root, lc14_records=recs)
            twins = [r for r in p["records"] if r["capability"]["name"] == "Twin cap"]
            self.assertEqual(len(twins), 2, "both rows must be classified, not collapsed")
            self.assertTrue(any(r["duplicate_identity"] for r in twins))
            self.assertEqual(p["population"]["duplicate_identities"], 1)
            self.assertFalse(p["checks"]["no_duplicate_identities"],
                             "the invariant must FAIL loudly on a duplicate")

    def test_no_silently_omitted_rows_when_lc14_evidence_is_missing(self):
        rows = [("Backed cap", "`tools/a.py`", "VERIFIED"),
                ("Unbacked cap", "`tools/b.py`", "PARTIAL")]
        with tempfile.TemporaryDirectory(prefix="lc15-omit-") as tmp:
            root = make_repo(Path(tmp) / "repo", rows,
                             files={"tools/a.py": IMPL_SRC, "tools/b.py": IMPL_SRC})
            # LC1.4 evidence only for the first row
            recs = [lc14_record(root, "Backed cap", "`tools/a.py`")]
            p = m.collect(root, lc14_records=recs)
            names = [r["capability"]["name"] for r in p["records"]]
            self.assertEqual(len(names), 2, "the unbacked row must still be classified")
            self.assertEqual(p["population"]["lc14_missing_records"], ["Unbacked cap"])
            unbacked = next(r for r in p["records"]
                            if r["capability"]["name"] == "Unbacked cap")
            self.assertTrue(unbacked["live_probe_evidence"]["source"].startswith("absent"),
                            "missing probe evidence must be flagged absent, never assumed working")
            self.assertTrue(p["checks"]["no_silent_omissions"], p["checks"])


class DeterminismTests(unittest.TestCase):
    def test_deterministic_output_ordering_despite_input_order(self):
        rows_fwd = [("Aardvark", "`tools/a.py`", "VERIFIED"),
                    ("Zebra", "`tools/b.py`", "VERIFIED")]
        rows_rev = list(reversed(rows_fwd))
        with tempfile.TemporaryDirectory(prefix="lc15-order-") as tmp:
            root_a = make_repo(Path(tmp) / "a", rows_fwd,
                               files={"tools/a.py": IMPL_SRC, "tools/b.py": IMPL_SRC})
            root_b = make_repo(Path(tmp) / "b", rows_rev,
                               files={"tools/a.py": IMPL_SRC, "tools/b.py": IMPL_SRC})
            recs_a = [lc14_record(root_a, n, c) for (n, c, _v) in rows_fwd]
            recs_b = [lc14_record(root_b, n, c) for (n, c, _v) in rows_rev]
            pa = m.collect(root_a, lc14_records=recs_a)
            pb = m.collect(root_b, lc14_records=recs_b)
            na = [r["capability"]["name"] for r in pa["records"]]
            nb = [r["capability"]["name"] for r in pb["records"]]
            self.assertEqual(na, nb, "output ordering must not depend on input iteration order")
            self.assertEqual(na, sorted(na))

    def test_rerun_against_identical_state_is_materially_identical(self):
        with tempfile.TemporaryDirectory(prefix="lc15-rerun-") as tmp:
            root, recs = full_evidence_repo(tmp)
            first = json.dumps(m.collect(root, lc14_records=recs),
                               sort_keys=True, ensure_ascii=False)
            second = json.dumps(m.collect(root, lc14_records=recs),
                                sort_keys=True, ensure_ascii=False)
            self.assertEqual(first, second)

    def test_real_repository_population_and_invariants_are_state_consistent(self):
        """Relative invariants on the live repository (no hard-coded counts, so
        later capability additions cannot turn this into a stale assertion)."""
        root = Path(__file__).resolve().parents[2]
        p = m.collect(root)
        launch = [r for r in H.parse_commissioned(root)
                  if r["verification"] not in ("PENDING", "FUTURE")]
        self.assertEqual(p["population"]["launch_relevant"], len(launch))
        self.assertEqual(p["counts"]["total"], len(launch))
        self.assertEqual(sum(p["counts"][k] for k in m.CLASSIFICATIONS), len(launch))
        self.assertTrue(all(p["checks"].values()),
                        {k: v for k, v in p["checks"].items() if not v})
        self.assertEqual(len(p["records"]),
                         len({r["capability"]["name"] for r in p["records"]}),
                         "real repository must carry no duplicate capability identity")


class EvidenceDerivedTests(unittest.TestCase):
    def test_classify_has_no_label_parameter(self):
        params = inspect.signature(m.classify).parameters
        for banned in ("label", "verification", "stated", "claim", "claimed"):
            self.assertNotIn(banned, params,
                             "a documentation label must not be an input to classification")

    def test_labels_cannot_override_observed_reality(self):
        with tempfile.TemporaryDirectory(prefix="lc15-label-") as tmp:
            root = make_repo(Path(tmp) / "repo",
                             [("Honest widget", f"`{IMPL}`", "PARTIAL"),
                              ("Phantom widget", "`tools/absent.py`", "VERIFIED")],
                             files={IMPL: IMPL_SRC, CLI_SURFACE: SURFACE_SRC})
            recs = [lc14_record(root, "Honest widget", f"`{IMPL}`",
                                probe_id="p-honest", probe_result="WORKING"),
                    lc14_record(root, "Phantom widget", "`tools/absent.py`",
                                probe_id="p-phantom", probe_result="WORKING")]
            p = m.collect(root, lc14_records=recs)
            by_name = {r["capability"]["name"]: r for r in p["records"]}
            honest = by_name["Honest widget"]
            phantom = by_name["Phantom widget"]
            self.assertEqual(honest["capability"]["stated_verification_claim"], "PARTIAL")
            self.assertEqual(honest["classification"], m.LIVE_PROBED,
                             "a PARTIAL label must not cap observed evidence")
            self.assertEqual(phantom["capability"]["stated_verification_claim"], "VERIFIED")
            self.assertEqual(phantom["classification"], m.SPECIFIED,
                             "a VERIFIED label must not promote missing implementation")
            self.assertNotIn(phantom["classification"],
                             (m.IMPLEMENTED, m.CONNECTED, m.LIVE_PROBED, m.CERTIFIED))

    def test_same_label_different_evidence_yields_different_classifications(self):
        with tempfile.TemporaryDirectory(prefix="lc15-derived-") as tmp:
            root = make_repo(Path(tmp) / "repo",
                             [("Real cap", f"`{IMPL}`", "VERIFIED"),
                              ("Phantom cap", "`tools/absent.py`", "VERIFIED")],
                             files={IMPL: IMPL_SRC, CLI_SURFACE: SURFACE_SRC})
            recs = [lc14_record(root, "Real cap", f"`{IMPL}`",
                                probe_id="p", probe_result="WORKING"),
                    lc14_record(root, "Phantom cap", "`tools/absent.py`")]
            p = m.collect(root, lc14_records=recs)
            by_name = {r["capability"]["name"]: r for r in p["records"]}
            self.assertEqual(by_name["Real cap"]["classification"], m.LIVE_PROBED)
            self.assertEqual(by_name["Phantom cap"]["classification"], m.SPECIFIED)
            # evidence flags differ exactly where the evidence differs
            self.assertTrue(by_name["Real cap"]["derivation"]["evidence_flags"]["impl_present"])
            self.assertFalse(by_name["Phantom cap"]["derivation"]["evidence_flags"]["impl_present"])


class LadderBoundaryTests(unittest.TestCase):
    def test_missing_implementation_never_reaches_implemented_or_higher(self):
        with tempfile.TemporaryDirectory(prefix="lc15-noimpl-") as tmp:
            root = make_repo(Path(tmp) / "repo",
                             [("Phantom cap", "`tools/absent.py`", "VERIFIED")])
            # every other dimension is maximized: probe WORKING, integration CONFIRMED
            recs = [lc14_record(root, "Phantom cap", "`tools/absent.py`",
                                probe_id="p", probe_result="WORKING")]
            recs[0]["integration_status"] = "CONFIRMED"  # adversarially injected
            p = m.collect(root, lc14_records=recs)
            rec = p["records"][0]
            self.assertEqual(rec["classification"], m.SPECIFIED)
            self.assertIn(rec["classification"], (m.NOT_PRESENT, m.SPECIFIED))
            self.assertFalse(rec["implementation_evidence"]["impl_present"])
            self.assertTrue(p["checks"]["impl_absent_never_implemented_or_higher"])

    def test_unproven_connection_never_reaches_connected_or_higher(self):
        with tempfile.TemporaryDirectory(prefix="lc15-nointeg-") as tmp:
            root = make_repo(Path(tmp) / "repo",
                             [("Isolated cap", f"`{IMPL}`", "VERIFIED")],
                             files={IMPL: IMPL_SRC})  # no surface references it
            recs = [lc14_record(root, "Isolated cap", f"`{IMPL}`",
                                probe_id="p", probe_result="WORKING")]
            p = m.collect(root, lc14_records=recs)
            rec = p["records"][0]
            self.assertNotEqual(rec["integration_evidence"]["status"], "CONFIRMED")
            self.assertEqual(rec["classification"], m.IMPLEMENTED)
            self.assertNotIn(rec["classification"],
                             (m.CONNECTED, m.LIVE_PROBED, m.CERTIFIED))
            self.assertTrue(p["checks"]["unproven_connection_never_connected_or_higher"])

    def test_absent_probe_evidence_never_reaches_live_probed(self):
        with tempfile.TemporaryDirectory(prefix="lc15-noprobe-") as tmp:
            root, _recs = full_evidence_repo(tmp)
            recs = [lc14_record(root, "Full widget", f"`{IMPL}`",
                                probe_id=None, probe_result="NO_LIVE_PROBE")]
            p = m.collect(root, lc14_records=recs)
            rec = p["records"][0]
            self.assertIsNone(rec["live_probe_evidence"]["probe_id"])
            self.assertEqual(rec["classification"], m.CONNECTED,
                             "confirmed integration without a governed probe is CONNECTED, not live")
            self.assertNotIn(rec["classification"], (m.LIVE_PROBED, m.CERTIFIED))
            self.assertTrue(p["checks"]["no_probe_never_live_probed_or_certified"])

    def test_absent_assurance_never_reaches_certified_and_positive_control_fires(self):
        with tempfile.TemporaryDirectory(prefix="lc15-noassure-") as tmp:
            root, _recs = full_evidence_repo(tmp)
            recs = [lc14_record(root, "Full widget", f"`{IMPL}`",
                                probe_id="p", probe_result="WORKING")]
            # (a) no receipt bound -> LIVE-PROBED, never CERTIFIED/ASSURED
            p = m.collect(root, lc14_records=recs)
            rec = p["records"][0]
            self.assertFalse(rec["assurance_evidence"]["has_certification_receipt"])
            self.assertEqual(rec["classification"], m.LIVE_PROBED)
            self.assertNotEqual(rec["classification"], m.CERTIFIED)
            self.assertTrue(p["checks"]["no_assurance_never_certified"])
            # (b) a durable receipt that names the capability -> CERTIFIED/ASSURED
            rdir = root / "governance" / "obligations" / "receipts"
            rdir.mkdir(parents=True, exist_ok=True)
            (rdir / "chk-fixture00000000000001.json").write_text(
                json.dumps({"receipt_id": "chk-fixture00000000000001",
                            "subject": "Full widget certified"}),
                encoding="utf-8")
            recs2 = [lc14_record(root, "Full widget", f"`{IMPL}`",
                                 probe_id="p", probe_result="WORKING")]
            p2 = m.collect(root, lc14_records=recs2)
            rec2 = p2["records"][0]
            self.assertTrue(rec2["assurance_evidence"]["has_certification_receipt"])
            self.assertEqual(rec2["classification"], m.CERTIFIED)
            self.assertTrue(p2["checks"]["certified_requires_working_probe_and_receipt"],
                            p2["checks"])

    def test_disabled_state_is_terminal_and_never_promoted(self):
        with tempfile.TemporaryDirectory(prefix="lc15-disabled-") as tmp:
            root, _recs = full_evidence_repo(tmp)
            recs = [lc14_record(root, "Full widget", f"`{IMPL}`",
                                probe_id="p", probe_result="DISABLED")]
            p = m.collect(root, lc14_records=recs)
            rec = p["records"][0]
            self.assertEqual(rec["classification"], m.DISABLED,
                             "probe DISABLED must surface as DISABLED, never ERROR/rungs")
            self.assertNotIn(rec["classification"],
                             (m.LIVE_PROBED, m.CERTIFIED, m.CONNECTED, m.IMPLEMENTED))
            self.assertTrue(p["checks"]["disabled_never_promoted"])

    def test_not_present_state_is_a_floor_and_never_promoted(self):
        with tempfile.TemporaryDirectory(prefix="lc15-notpresent-") as tmp:
            root = make_repo(Path(tmp) / "repo",
                             [("Empty claim", "", "VERIFIED")])
            recs = [lc14_record(root, "Empty claim", "",
                                probe_id="p", probe_result="WORKING")]
            recs[0]["integration_status"] = "CONFIRMED"  # adversarially injected
            p = m.collect(root, lc14_records=recs)
            rec = p["records"][0]
            self.assertEqual(rec["classification"], m.NOT_PRESENT,
                             "no implementation and no recorded specification = NOT PRESENT")
            self.assertNotIn(rec["classification"],
                             (m.IMPLEMENTED, m.CONNECTED, m.LIVE_PROBED, m.CERTIFIED,
                              m.DISABLED))
            self.assertTrue(rec["derivation"]["evidence_flags"]["label_is_not_an_input"])


class NegativeEvidenceTests(unittest.TestCase):
    def test_materialize_survives_generators_and_odd_iterators(self):
        gen = (p for p in ["a/b.py", "c/d.py"])
        self.assertEqual(m.materialize(gen), ["a/b.py", "c/d.py"])
        self.assertEqual(m.materialize(None), [])
        self.assertEqual(m.materialize("x/y.py"), ["x/y.py"])
        self.assertEqual(m.materialize({"k": 1}), [{"k": 1}])
        self.assertEqual(m.materialize(("t",)), ["t"])
        self.assertEqual(m.materialize(42), [42])

    def test_exhausted_or_missing_citations_cannot_hide_negative_evidence(self):
        with tempfile.TemporaryDirectory(prefix="lc15-neg-") as tmp:
            root = make_repo(Path(tmp) / "repo",
                             [("Absent cap", "`tools/definitely_absent.py`", "VERIFIED")])
            # a record whose evidence field is a *generator* (the LC1.4 bug class:
            # consuming it twice would silently empty the negative evidence)
            rec = lc14_record(root, "Absent cap", "`tools/definitely_absent.py`")
            rec["actual_implementation_evidence"] = (p for p in rec["actual_implementation_evidence"])
            p = m.collect(root, lc14_records=[rec])
            row = p["records"][0]
            self.assertEqual(row["implementation_evidence"]["missing_paths"],
                             ["tools/definitely_absent.py"],
                             "the missing path must survive materialization")
            self.assertFalse(row["implementation_evidence"]["impl_present"])
            self.assertIn(row["classification"], (m.NOT_PRESENT, m.SPECIFIED))
            self.assertTrue(p["checks"]["lc14_implementation_paths_match"],
                            "a one-shot iterator must not corrupt the cross-check")

    def test_missing_citations_surface_as_absent_evidence_not_as_present(self):
        with tempfile.TemporaryDirectory(prefix="lc15-nocite-") as tmp:
            root = make_repo(Path(tmp) / "repo",
                             [("Prose-only cap", "no backticked path at all", "VERIFIED")])
            recs = [lc14_record(root, "Prose-only cap", "no backticked path at all")]
            p = m.collect(root, lc14_records=recs)
            row = p["records"][0]
            self.assertEqual(row["implementation_evidence"]["citations"], [])
            self.assertFalse(row["implementation_evidence"]["impl_present"])
            self.assertIn(row["classification"], (m.NOT_PRESENT, m.SPECIFIED))


class NoForkProofTests(unittest.TestCase):
    """LC1.16 LP13: ``lc14_integration_status_reproduced`` is a NON-VACUOUS
    no-fork proof.

    Semantics (documented at the check site in cosmos_claims_matrix.collect):
    when the certified LC1.4 artifact records a tree (``reconciliation.head``),
    reproduction runs the canonical function against that HISTORICAL tree and
    must equal the stored status exactly — live tree evolution can neither
    fake nor mask a fork. Without a recorded tree the rerun must equal the
    stored status (unchanged rows) OR the current live status (genuinely
    improved rows). In BOTH variants a forked status — any third value —
    must fail the check; these tests prove that with real forks.
    """

    def test_forked_reproduction_fails_without_recorded_tree(self):
        with tempfile.TemporaryDirectory(prefix="lc15-fork-") as tmp:
            root, recs = full_evidence_repo(tmp)   # stored CONFIRMED (surface references module)
            # positive control: honest reproduction passes first
            p_ok = m.collect(root, lc14_records=recs)
            self.assertTrue(p_ok["checks"]["lc14_integration_status_reproduced"],
                            p_ok["checks"])
            self.assertEqual(p_ok["lc14_evidence"]["reproduction_tree"],
                             "live (no recorded LC1.4 head)")
            self.assertTrue(p_ok["checks"]["lc14_artifact_reused"])
            # real fork: the reproduction returns a third value that is neither
            # the stored status nor the current live status -> check MUST fail
            original = m._reproduce_lc14_status
            m._reproduce_lc14_status = lambda *a, **k: "FORKED"
            try:
                p = m.collect(root, lc14_records=recs)
            finally:
                m._reproduce_lc14_status = original
            self.assertFalse(p["checks"]["lc14_integration_status_reproduced"],
                             "a forked reproduction (third value) must fail the check: "
                             f"{p['checks']}")

    def test_historical_tree_reproduction_beats_live_tree_evolution(self):
        """The receipt failure shape, miniaturized: at LC1.4's recorded commit
        the governed surface referenced the module (CONFIRMED); the tree later
        evolved so the LIVE tree answers UNPROVEN. Reproduction must run
        against the recorded tree and reproduce the stored status exactly —
        and a forked reproduction must still fail there."""
        with tempfile.TemporaryDirectory(prefix="lc15-hist-") as tmp:
            root = make_repo(Path(tmp) / "repo",
                             [("Wired cap", f"`{IMPL}`", "VERIFIED")],
                             files={IMPL: IMPL_SRC, CLI_SURFACE: SURFACE_SRC})
            rec = lc14_record(root, "Wired cap", f"`{IMPL}`")
            self.assertEqual(rec["integration_status"], "CONFIRMED")
            head = git(root, "rev-parse", "HEAD")
            # tree evolution AFTER LC1.4: the surface no longer references the module
            (root / CLI_SURFACE).write_text("# reworked: no direct module reference\n",
                                            encoding="utf-8")
            git(root, "add", "-A")
            git(root, "commit", "-q", "-m", "surface reworked after LC1.4")
            artifact = {"reconciliation": {"records": [rec], "head": head}}
            (root / "lc14-fixture.json").write_text(json.dumps(artifact), encoding="utf-8")

            p = m.collect(root, lc14_path=Path("lc14-fixture.json"))
            row = p["records"][0]
            self.assertEqual(p["lc14_evidence"]["reproduction_tree"],
                             f"historical:{head}")
            # the live status tracked the tree evolution...
            self.assertEqual(row["integration_evidence"]["status"], "UNPROVEN")
            # ...but reproduction ran against LC1.4's recorded tree and
            # reproduced the stored status exactly (pure no-fork proof)
            self.assertEqual(row["integration_evidence"]["reproduced_with_lc14_inputs"],
                             "CONFIRMED")
            self.assertEqual(row["integration_evidence"]["lc14_status"], "CONFIRMED")
            self.assertTrue(p["checks"]["lc14_integration_status_reproduced"],
                            p["checks"])
            self.assertTrue(p["checks"]["lc14_artifact_reused"])

            # negative: a forked reproduction fails even in historical mode
            original = m._reproduce_lc14_status
            m._reproduce_lc14_status = lambda *a, **k: "FORKED"
            try:
                p2 = m.collect(root, lc14_path=Path("lc14-fixture.json"))
            finally:
                m._reproduce_lc14_status = original
            self.assertFalse(p2["checks"]["lc14_integration_status_reproduced"],
                             "a forked reproduction must fail even against the recorded tree: "
                             f"{p2['checks']}")

    def test_recorded_but_unmaterializable_head_falls_back_without_vacuousness(self):
        """A recorded head git cannot materialize must degrade to the
        documented live stored-or-live rule — never to unconditional pass."""
        with tempfile.TemporaryDirectory(prefix="lc15-badhead-") as tmp:
            root, recs = full_evidence_repo(tmp)
            artifact = {"reconciliation": {"records": recs, "head": "not-a-commit"}}
            (root / "lc14-fixture.json").write_text(json.dumps(artifact), encoding="utf-8")
            p = m.collect(root, lc14_path=Path("lc14-fixture.json"))
            self.assertEqual(p["lc14_evidence"]["reproduction_tree"],
                             "live (recorded head not-a-commit not materializable)")
            self.assertTrue(p["checks"]["lc14_integration_status_reproduced"],
                            p["checks"])
            # fork still fails under the fallback variant
            original = m._reproduce_lc14_status
            m._reproduce_lc14_status = lambda *a, **k: "FORKED"
            try:
                p2 = m.collect(root, lc14_path=Path("lc14-fixture.json"))
            finally:
                m._reproduce_lc14_status = original
            self.assertFalse(p2["checks"]["lc14_integration_status_reproduced"],
                             f"{p2['checks']}")


class EvidenceRepointTests(unittest.TestCase):
    """X-170: a declared implementation re-point is honoured exactly, never as a wildcard."""

    NAME = "Durable tamper-evident effect log"
    OLD = ["tools/cosmos_studio_app.py"]
    NEW = ["tools/cosmos_delta.py", "tools/cosmos_effect_log.py"]

    def _fixture(self, tmp: str) -> tuple[Path, dict[str, Any]]:
        cell = "; ".join(f"`{p}`" for p in self.NEW)
        root = make_repo(Path(tmp) / "repo", [(self.NAME, cell, "VERIFIED")],
                         files={p: IMPL_SRC for p in self.NEW})
        rec = lc14_record(root, self.NAME, cell)
        rec["actual_implementation_evidence"] = list(self.OLD)
        rec["implementation_citations"] = list(self.OLD)
        rec["missing_implementation_paths"] = []
        rec["integration_status"] = cr._integration_status(
            root, self.OLD, cr._surface_texts(root))[0]
        return root, rec

    def test_matching_declared_repoint_passes_the_exact_set_check(self):
        with tempfile.TemporaryDirectory(prefix="lc15-repoint-") as tmp:
            root, rec = self._fixture(tmp)
            p = m.collect(root, lc14_records=[rec])
            self.assertTrue(p["checks"]["lc14_implementation_paths_match"], p["checks"])
            repoint = p["records"][0]["implementation_evidence"]["lc14_evidence_repoint"]
            self.assertTrue(repoint["matched"])
            self.assertEqual(sorted(repoint["from"]), self.OLD)
            self.assertEqual(sorted(repoint["to"]), self.NEW)

    def test_undeclared_extra_historical_path_still_fails_the_check(self):
        with tempfile.TemporaryDirectory(prefix="lc15-repoint-negative-") as tmp:
            root, rec = self._fixture(tmp)
            rec["actual_implementation_evidence"] = self.OLD + ["tools/other_module.py"]
            rec["integration_status"] = cr._integration_status(
                root, rec["actual_implementation_evidence"], cr._surface_texts(root))[0]
            p = m.collect(root, lc14_records=[rec])
            self.assertFalse(p["checks"]["lc14_implementation_paths_match"],
                             "a re-point declaration must match the recorded set exactly")


class ProvenanceTests(unittest.TestCase):
    def test_every_row_carries_all_seven_provenance_questions(self):
        with tempfile.TemporaryDirectory(prefix="lc15-prov-") as tmp:
            root, recs = full_evidence_repo(tmp)
            p = m.collect(root, lc14_records=recs)
            row = p["records"][0]
            self.assertEqual(sorted(row.keys()), sorted([
                "capability", "duplicate_identity", "implementation_evidence",
                "integration_evidence", "live_probe_evidence", "assurance_evidence",
                "classification", "derivation", "lod_rung_cross_reference"]))
            self.assertIn("name", row["capability"])                    # Q1
            self.assertIn("present_paths", row["implementation_evidence"])   # Q2
            self.assertIn("status", row["integration_evidence"])         # Q3
            self.assertIn("result", row["live_probe_evidence"])          # Q4
            self.assertIn("has_certification_receipt", row["assurance_evidence"])  # Q5
            self.assertIn(row["classification"], m.CLASSIFICATIONS)      # Q6
            self.assertTrue(row["derivation"]["why"])                    # Q7
            self.assertIn(row["derivation"]["rule"], [r[0] for r in m.PRECEDENCE])

    def test_precedence_rules_cover_every_classification(self):
        covered = {c for _rid, c, _why in m.PRECEDENCE}
        self.assertEqual(covered, set(m.CLASSIFICATIONS))


if __name__ == "__main__":
    unittest.main()
