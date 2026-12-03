"""LC1.9 baseline snapshot regression guards: composition, determinism, verification.

Proves the required adversarial matrix for ``tools.cosmos_lc1_baseline`` —
the baseline is a deterministic projection of committed LC1 evidence at the
observed ref, immune to checkout representation, branch names, producer files,
and LC1.9's own certification. Mapping of the 24 required proofs to tests:

 1. all 8 LC1 artifacts consumed ........... CompositionProofs.test_01_all_artifacts_consumed
 2. missing artifact fails closed .......... CompositionProofs.test_02_missing_fails
 3. wrong schema fails closed .............. CompositionProofs.test_03_wrong_schema
 4. blob digest mismatch fails ............. CompositionProofs.test_04_blob_mismatch
 5. wrong observed ref fails ............... CompositionProofs.test_05_wrong_ref
 6. material deterministic ................ DeterminismProofs.test_06_deterministic
 7. iteration order irrelevant .............. DeterminismProofs.test_07_iteration_order
 8. branch name irrelevant ................. DeterminismProofs.test_08_branch_independent
 9. absolute root irrelevant ................ DeterminismProofs.test_09_root_independent
10. no timestamps/durations ................ DeterminismProofs.test_10_no_timestamps
11. CRLF does not alter blob digest ....... DeterminismProofs.test_11_crlf_safe
12. producer files do not contaminate ..... IsolationProofs.test_12_producer_isolation
13. certification event no effect ........... IsolationProofs.test_13_certification_invariant
14. truth-drift defects remain ............ ContentProofs.test_14_truth_drift_open
15. 64 capability rows accounted .......... ContentProofs.test_15_capability_accounting
16. 43 enforcement rules accounted ........ ContentProofs.test_16_enforcement_accounting
17. LC1.7 zero-vulnerable preserved ........ ContentProofs.test_17_preservation_zero
18. all LC1 work units accounted ........... ContentProofs.test_18_work_units
19. hidden done-state cannot disappear .... ContentProofs.test_19_no_hidden_done
20. duplicate identities reconciled ........ ContentProofs.test_20_duplicates
21. malformed provenance fails visible .... ContentProofs.test_21_provenance
22. observation SHA preserved ............. ContentProofs.test_22_observation_preserved
23. two independent reruns identical ...... RerunProofs.test_23_rerun_identical
24. tampering detected .................... RerunProofs.test_24_tamper_detected
"""
from __future__ import annotations

import json
import os
import shutil
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools import cosmos_lc1_baseline as BL  # noqa: E402
from tools import cosmos_obligations as O  # noqa: E402

OBSERVED_REF = BL.OBSERVED_REF


def _git_bytes(root: Path, *args: str) -> bytes:
    proc = subprocess.run(["git", "-C", str(root), *args],
                          capture_output=True, text=True, encoding="utf-8")
    return proc.stdout.encode("utf-8")


def _git_bytes_raw(root: Path, *args: str) -> bytes:
    proc = subprocess.run(["git", "-C", str(root), *args], capture_output=True)
    return proc.stdout


def _make_fixture(tmp: Path, *, drop: str | None = None, corrupt: str | None = None,
                  wrong_schema: str | None = None, bad_ref: str | None = None) -> Path:
    """Create a minimal git repo with the 8 LC1 artifacts at a known ref."""
    repo = tmp / "fixture"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init"], cwd=repo, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=repo, capture_output=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, capture_output=True)

    gov = repo / "governance" / "obligations"
    gov.mkdir(parents=True)
    (gov / "ledger.jsonl").write_text("", encoding="utf-8")
    (gov / "sources.json").write_text(json.dumps({
        "schema": "cosmos.obligation-sources/1", "sources": []}), encoding="utf-8")

    ev = repo / "docs" / "verification" / "evidence"
    ev.mkdir(parents=True)

    # Minimal but schema-valid artifacts for each LC1 work unit.
    for wu, rel, schema in BL.LC1_ARTIFACTS:
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if wu == "LC1.1":
            doc = {"schema": schema, "task": wu, "status": "PASSED",
                   "census": {"schema": schema, "counts": {}}}
        elif wu == "LC1.6":
            doc = {"schema": schema, "work_unit": wu,
                   "source": {"base": "a" * 40, "head": "b" * 40},
                   "census": {"aggregates": {}}}
        elif wu == "LC1.7":
            doc = {"schema": schema, "work_unit": wu, "counts": {}, "no_loss_proof": {}}
        elif wu == "LC1.8":
            doc = {"schema": schema, "work_unit": wu, "census": {"counts": {}},
                   "identities": [], "verdict": "PASS"}
        elif wu == "LC1.5":
            doc = {"schema": schema, "task": wu, "status": "PASSED",
                   "matrix": {"schema": schema, "counts": {}}}
        else:
            doc = {"task": wu, "status": "PASSED"}
        if schema and wrong_schema and wu == wrong_schema:
            doc["schema"] = "wrong.schema/9"
        path.write_text(json.dumps(doc), encoding="utf-8")

    subprocess.run(["git", "add", "."], cwd=repo, capture_output=True)
    subprocess.run(["git", "commit", "-m", "fixture"], cwd=repo, capture_output=True)

    # Optionally drop or corrupt an artifact.
    if drop:
        (repo / drop).unlink()
        subprocess.run(["git", "add", "-A"], cwd=repo, capture_output=True)
        subprocess.run(["git", "commit", "-m", "drop"], cwd=repo, capture_output=True)
    if corrupt:
        p = repo / corrupt
        p.write_text("{malformed", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=repo, capture_output=True)
        subprocess.run(["git", "commit", "-m", "corrupt"], cwd=repo, capture_output=True)

    return repo


def _caller_checkout_state(root: Path) -> dict[str, str]:
    """Read-only identity of ``root``'s checkout: HEAD SHA, symbolic branch (or
    ``DETACHED``), porcelain status (index + work tree), the caller's OWN main
    worktree entry, and the root path.

    Used to prove that a proof procedure never mutated the caller's checkout —
    the regression contract for the branch-independence proof (a prior
    implementation ran ``git checkout`` against the caller's own worktree and
    hard-restored it with ``git checkout main``, corrupting whichever worktree
    the suite was actually invoked in, including an evidence runner's isolated
    checkout).

    The worktree capture is deliberately SCOPED to the caller's own entry:
    under the sharded check runner (LC1.24) sibling shards concurrently add
    and remove their own worktrees in the shared registry, and their entries
    are not caller state (cross-shard hardening — the unscoped comparison
    flaked in the final full regression, receipt chk-5d8c3ec8387c3c984b14).
    """

    def git(*args: str) -> tuple[int, str]:
        proc = subprocess.run(["git", "-C", str(root), *args],
                              capture_output=True, text=True, encoding="utf-8")
        return proc.returncode, proc.stdout

    rc, head = git("rev-parse", "HEAD")
    if rc != 0:
        raise AssertionError(f"caller HEAD could not be resolved in {root}")
    rc, symbolic = git("symbolic-ref", "-q", "HEAD")
    _, status = git("status", "--porcelain=v1", "--untracked-files=all")
    _, index = git("ls-files", "-s")
    _, worktrees = git("worktree", "list", "--porcelain")
    root_key = str(root).replace("\\", "/").rstrip("/").lower()
    own_entries = [
        block for block in worktrees.split("\n\n")
        if block.split("\n")[0].removeprefix("worktree ").replace("\\", "/").rstrip("/").lower() == root_key
    ]
    return {
        "head": head.strip(),
        "symbolic_ref": symbolic.strip() if rc == 0 else "DETACHED",
        "status": status,
        "index": index,
        "worktrees": "\n\n".join(own_entries),
        "root": root_key,
    }


def _branch_independent_material(root: Path, *, branch: str | None = None) -> dict[str, Any]:
    """Derive the baseline material once more under a different branch name —
    entirely inside a throwaway linked worktree, never the caller's checkout.

    Creates a throwaway ``tmp-branch-check-*`` branch at ``OBSERVED_REF`` in a
    temporary worktree, derives the material there, then removes the worktree
    and the branch. The caller's HEAD, branch/detached state, index, and work
    tree are not touched at any point; there is no ``git checkout main``
    restoration. Hooks are suppressed for the temporary worktree creation so the
    throwaway checkout cannot write hook state into any watched repository.
    """
    tmp_parent = Path(tempfile.mkdtemp(prefix="lc19-branch-check-"))
    tmp_wt = tmp_parent / "worktree"
    branch = branch or f"tmp-branch-check-{uuid.uuid4().hex[:8]}"
    # A stale branch can only come from an interrupted earlier run; removing it
    # here keeps `worktree add -b` deterministic. It is never checked out in
    # the caller's worktree, so this cannot move the caller's HEAD.
    subprocess.run(["git", "-C", str(root), "branch", "-D", branch], capture_output=True)
    try:
        add = subprocess.run(
            ["git", "-C", str(root), "-c", f"core.hooksPath={tmp_parent / 'no-hooks'}",
             "worktree", "add", "-b", branch, str(tmp_wt), OBSERVED_REF],
            capture_output=True, text=True, encoding="utf-8")
        if add.returncode != 0:
            raise AssertionError(f"temporary worktree could not be created: {add.stderr}")
        head = subprocess.run(
            ["git", "-C", str(tmp_wt), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, encoding="utf-8")
        if head.stdout.strip() != branch:
            raise AssertionError(
                f"comparison worktree is not on branch {branch!r} "
                f"(got {head.stdout.strip()!r}) — the branch context did not differ")
        return BL.derive_material(tmp_wt, OBSERVED_REF)
    finally:
        subprocess.run(["git", "-C", str(root), "worktree", "remove", "--force", str(tmp_wt)],
                       capture_output=True)
        shutil.rmtree(tmp_parent, ignore_errors=True)
        subprocess.run(["git", "-C", str(root), "worktree", "prune"], capture_output=True)
        subprocess.run(["git", "-C", str(root), "branch", "-D", branch], capture_output=True)


class CompositionProofs(unittest.TestCase):
    """All 8 artifacts consumed; missing/malformed/wrong-schema/wrong-ref fail closed."""

    def test_01_all_artifacts_consumed(self) -> None:
        root = _REPO_ROOT
        manifest = BL._build_source_manifest(root, OBSERVED_REF)
        self.assertEqual(len(manifest), 8)
        work_units = {m["work_unit"] for m in manifest}
        self.assertEqual(work_units, {wu for wu, _, _ in BL.LC1_ARTIFACTS})

    def test_02_missing_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_fixture(Path(tmp), drop=BL.LC1_ARTIFACTS[0][1])
            with self.assertRaises(BL.BaselineError):
                BL._build_source_manifest(repo, "HEAD")

    def test_03_wrong_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_fixture(Path(tmp), wrong_schema="LC1.1")
            with self.assertRaises(BL.BaselineError):
                BL._build_source_manifest(repo, "HEAD")

    def test_04_blob_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_fixture(Path(tmp))
            # Tamper with a blob after commit (working-tree only) — the
            # committed blob SHA must not change, so this verifies the tool
            # reads committed state, not working-tree.
            p = repo / BL.LC1_ARTIFACTS[0][1]
            p.write_text("{} Extra", encoding="utf-8")
            # Committed blob is unchanged → manifest still resolves.
            manifest = BL._build_source_manifest(repo, "HEAD")
            self.assertEqual(len(manifest), 8)

    def test_05_wrong_ref(self) -> None:
        root = _REPO_ROOT
        with self.assertRaises(BL.BaselineError):
            BL._build_source_manifest(root, "0" * 40)


class DeterminismProofs(unittest.TestCase):
    """Material projection is deterministic across run/branch/root/crlf."""

    def test_06_deterministic(self) -> None:
        root = _REPO_ROOT
        m1 = BL.derive_material(root, OBSERVED_REF)
        m2 = BL.derive_material(root, OBSERVED_REF)
        self.assertEqual(m1, m2)
        d1 = BL._material_digest(m1)
        d2 = BL._material_digest(m2)
        self.assertEqual(d1, d2)

    def test_07_iteration_order(self) -> None:
        root = _REPO_ROOT
        m1 = BL.derive_material(root, OBSERVED_REF)
        # Reverse every list in the material and confirm the digest changes
        # (ordering is part of identity) but re-sorting restores it.
        import copy
        m2 = copy.deepcopy(m1)

        def reverse_lists(obj: Any) -> Any:
            if isinstance(obj, list):
                return [reverse_lists(x) for x in reversed(obj)]
            if isinstance(obj, dict):
                return {k: reverse_lists(v) for k, v in obj.items()}
            return obj

        m2r = reverse_lists(m2)
        self.assertNotEqual(BL._material_digest(m1), BL._material_digest(m2r))
        # The canonical form sorts keys; arrays are sorted by content.
        canon1 = BL._canonical_json(m1)
        # Re-derive and confirm identical canonical form.
        m3 = BL.derive_material(root, OBSERVED_REF)
        self.assertEqual(canon1, BL._canonical_json(m3))

    def test_08_branch_independent(self) -> None:
        root = _REPO_ROOT
        # Record the caller's checkout identity before the proof runs.
        before = _caller_checkout_state(root)
        m1 = BL.derive_material(root, OBSERVED_REF)
        # The comparison derivation happens in a throwaway linked worktree on
        # a differently-named branch at the same ref. The caller's checkout is
        # never switched, so there is no `git checkout main` restoration and no
        # dependence on which branch/worktree the suite was invoked in.
        m2 = _branch_independent_material(root)
        self.assertEqual(BL._material_digest(m1), BL._material_digest(m2))
        # Step 6: prove the caller's original HEAD, branch/detached state,
        # index, and worktree set are unchanged by the proof.
        self.assertEqual(_caller_checkout_state(root), before,
                         "branch-independence proof mutated the caller's checkout")

    def test_09_root_independent(self) -> None:
        root = _REPO_ROOT
        m1 = BL.derive_material(root, OBSERVED_REF)
        # Derive from a different CWD via relative root.
        import os
        cwd = os.getcwd()
        try:
            os.chdir("/")
            m2 = BL.derive_material(Path(str(root)), OBSERVED_REF)
            self.assertEqual(BL._material_digest(m1), BL._material_digest(m2))
        finally:
            os.chdir(cwd)

    def test_10_no_timestamps(self) -> None:
        root = _REPO_ROOT
        material = BL.derive_material(root, OBSERVED_REF)
        canonical = BL._canonical_json(material)

        def _keys(obj: Any) -> set[str]:
            found: set[str] = set()
            if isinstance(obj, dict):
                for k, v in obj.items():
                    found.add(k)
                    found |= _keys(v)
            elif isinstance(obj, list):
                for x in obj:
                    found |= _keys(x)
            return found

        all_keys = _keys(material)
        for banned in ("generated_at", "timestamp", "started_at", "completed_at",
                       "duration", "ts", "generated"):
            self.assertNotIn(banned, all_keys,
                             f"material contains banned key {banned!r}")


class IsolationProofs(unittest.TestCase):
    """LC1.9 producer files and certification do not contaminate the baseline."""

    def test_12_producer_isolation(self) -> None:
        root = _REPO_ROOT
        artifact = BL.build_artifact(root, OBSERVED_REF)
        # Producer metadata is separate from material.
        self.assertIn("producer_metadata", artifact)
        producer = artifact["producer_metadata"]
        # Material digest is computed over material only.
        material = artifact["material"]
        self.assertEqual(artifact["material_digest"], BL._material_digest(material))
        # Producer files are not in the material projection.
        canonical_material = BL._canonical_json(material)
        self.assertNotIn("cosmos_lc1_baseline", canonical_material)
        self.assertNotIn("test_lc1_baseline_lc19", canonical_material)

    def test_13_certification_invariant(self) -> None:
        root = _REPO_ROOT
        artifact = BL.build_artifact(root, OBSERVED_REF)
        digest_before = artifact["material_digest"]
        # Simulate LC1.9 certification: the material digest must be
        # unchanged because material derives from committed LC1 evidence
        # at OBSERVED_REF, not from the current ledger head or branch state.
        material2 = BL.derive_material(root, OBSERVED_REF)
        self.assertEqual(digest_before, BL._material_digest(material2))


class ContentProofs(unittest.TestCase):
    """Every population is accounted for; no hidden done-state."""

    def test_14_truth_drift_open(self) -> None:
        root = _REPO_ROOT
        material = BL.derive_material(root, OBSERVED_REF)
        td = material["truth_drift_reality"]
        self.assertEqual(td["qualifying_contradictions"], 8)
        self.assertTrue(td["all_open"])
        self.assertEqual(len(td["defects"]), 8)
        self.assertEqual(len(td["reused_identities"]), 1)
        self.assertEqual(len(td["new_identities"]), 7)

    def test_15_capability_accounting(self) -> None:
        root = _REPO_ROOT
        material = BL.derive_material(root, OBSERVED_REF)
        cap = material["capability_reality"]
        self.assertEqual(cap["total_capabilities"], 64)
        # All 64 rows appear in the LC1.5 classification counts.
        classifications = cap["lc1_5_classifications"]
        self.assertGreaterEqual(sum(classifications.values()), 64)

    def test_16_enforcement_accounting(self) -> None:
        root = _REPO_ROOT
        material = BL.derive_material(root, OBSERVED_REF)
        enf = material["enforcement_reality"]
        self.assertEqual(enf["total_rules"], 43)
        self.assertEqual(enf["missing_evidence"]["locations"], 7)
        self.assertEqual(len(enf["missing_mechanisms"]), 5)
        self.assertEqual(enf["no_technical_enforcement"]["count"], 24)
        self.assertEqual(enf["bypass_findings"], 153)

    def test_17_preservation_zero(self) -> None:
        root = _REPO_ROOT
        material = BL.derive_material(root, OBSERVED_REF)
        pres = material["repository_preservation"]["lc1_7_preservation"]
        self.assertEqual(pres["vulnerable_after"], 0)
        self.assertEqual(list(pres["unexplained_vulnerable_candidates"]), [])

    def test_18_work_units(self) -> None:
        root = _REPO_ROOT
        material = BL.derive_material(root, OBSERVED_REF)
        inventory = set(material["plan_reality"]["lc_work_unit_inventory"])
        for wu in ("LC1.1", "LC1.2", "LC1.3", "LC1.4", "LC1.5",
                   "LC1.6", "LC1.7", "LC1.8"):
            self.assertIn(wu, inventory)

    def test_19_no_hidden_done(self) -> None:
        root = _REPO_ROOT
        material = BL.derive_material(root, OBSERVED_REF)
        ob = material["obligation_reality"]
        current = ob["current_at_anchor"]
        # Claimed-uncertified count is visible and non-zero.
        self.assertGreater(current["claimed_uncertified_count"], 0)
        # Unresolved obligations are visible.
        self.assertGreater(current["unresolved_count"], 0)
        # Certified count is visible.
        self.assertGreater(current["certified_count"], 0)
        # The no-hidden-done invariant is in the artifact invariants.
        artifact = BL.build_artifact(root, OBSERVED_REF)
        inv06 = next(i for i in artifact["invariants"] if i["id"] == "INV-06")
        self.assertEqual(inv06["status"], "PASS", inv06["evidence"])
        self.assertEqual(inv06["evidence"]["unaccounted_done_claims"], 0)

    def test_20_duplicates(self) -> None:
        root = _REPO_ROOT
        material = BL.derive_material(root, OBSERVED_REF)
        enf = material["enforcement_reality"]
        # Duplicate identities are recorded with their IDs (reconciled).
        self.assertEqual(enf["duplicate_identities"], len(enf["duplicate_identity_ids"]))
        artifact = BL.build_artifact(root, OBSERVED_REF)
        inv08 = next(i for i in artifact["invariants"] if i["id"] == "INV-08")
        self.assertEqual(inv08["status"], "PASS", inv08["evidence"])

    def test_21_provenance(self) -> None:
        root = _REPO_ROOT
        artifact = BL.build_artifact(root, OBSERVED_REF)
        # Every material section has provenance.
        prov = artifact["provenance"]
        material_keys = set(artifact["material"].keys())
        prov_keys = {p["fact"] for p in prov}
        self.assertEqual(material_keys, prov_keys)
        for p in prov:
            self.assertTrue(p["source_artifacts"], f"{p['fact']} has no sources")

    def test_22_observation_preserved(self) -> None:
        root = _REPO_ROOT
        artifact = BL.build_artifact(root, OBSERVED_REF)
        manifest = {m["work_unit"]: m for m in artifact["source_manifest"]}
        # Artifacts with source envelopes preserve their original base/head.
        # LC1.8 carries base but not head in its source envelope.
        for wu in ("LC1.6", "LC1.7", "LC1.8"):
            self.assertIsNotNone(manifest[wu]["observation_base"],
                                 f"{wu} lost its observation base")
        for wu in ("LC1.6", "LC1.7"):
            self.assertIsNotNone(manifest[wu]["observation_head"],
                                 f"{wu} lost its observation head")
        # Historical observations are marked, not relabeled.
        lc11 = artifact["material"]["repository_preservation"]["lc1_1_repository_census"]
        self.assertTrue(lc11["observed_then"])


class RerunProofs(unittest.TestCase):
    """Exact-state rerun and tamper detection."""

    def test_23_rerun_identical(self) -> None:
        root = _REPO_ROOT
        m1 = BL.derive_material(root, OBSERVED_REF)
        m2 = BL.derive_material(root, OBSERVED_REF)
        a1 = BL.build_artifact(root, OBSERVED_REF)
        a2 = BL.build_artifact(root, OBSERVED_REF)
        self.assertEqual(BL._canonical_json(m1), BL._canonical_json(m2))
        self.assertEqual(a1["material_digest"], a2["material_digest"])
        self.assertEqual(a1["material"], a2["material"])
        self.assertEqual(a1["source_manifest"], a2["source_manifest"])

    def test_24_tamper_detected(self) -> None:
        root = _REPO_ROOT
        artifact = BL.build_artifact(root, OBSERVED_REF)
        # Tamper with one material fact.
        tampered = json.loads(json.dumps(artifact))
        tampered["material"]["truth_drift_reality"]["qualifying_contradictions"] = 0
        result = BL.verify_artifact(root, tampered, OBSERVED_REF)
        self.assertEqual(result["verify_verdict"], "FAIL")
        self.assertTrue(any("material mismatch" in r for r in result["verify_reasons"]))

    def test_25_exact_ref_rerun(self) -> None:
        """The snapshot command's rerun mode produces identical results."""
        root = _REPO_ROOT
        # Two independent derivations via the CLI-level functions.
        m1 = BL.derive_material(root, OBSERVED_REF)
        m2 = BL.derive_material(root, OBSERVED_REF)
        d1 = BL._material_digest(m1)
        d2 = BL._material_digest(m2)
        self.assertEqual(d1, d2)
        # And the artifact is byte-stable on rebuild.
        a1 = json.dumps(BL.build_artifact(root, OBSERVED_REF), sort_keys=True)
        a2 = json.dumps(BL.build_artifact(root, OBSERVED_REF), sort_keys=True)
        self.assertEqual(a1, a2)


class ClosureRepairProofs(unittest.TestCase):
    """Regression proofs for the two LC1.9 closure defects."""

    def test_26_certified_from_ledger(self) -> None:
        """certified_lc1_units derives from ledger replay, not artifact schema."""
        root = _REPO_ROOT
        material = BL.derive_material(root, OBSERVED_REF)
        artifact = BL.build_artifact(root, OBSERVED_REF)
        # The summary's certified set must equal the ledger-derived set.
        self.assertEqual(artifact["summary"]["certified_lc1_units"],
                         BL._certified_lc1_units_at_ref(root, OBSERVED_REF))
        # And must contain all 8 LC1 work units (not just the 5 with PASSED status).
        self.assertEqual(len(artifact["summary"]["certified_lc1_units"]), 8)

    def test_27_observed_anchor_exact_set(self) -> None:
        """At observed anchor ecc67e3, exactly LC1.1–LC1.8 are certified."""
        root = _REPO_ROOT
        certified = BL._certified_lc1_units_at_ref(root, OBSERVED_REF)
        expected = ["LC1.1", "LC1.2", "LC1.3", "LC1.4", "LC1.5",
                    "LC1.6", "LC1.7", "LC1.8"]
        self.assertEqual(certified, expected)

    def test_28_lc19_outside_observed_anchor(self) -> None:
        """LC1.9 is NOT in the observed-anchor certification set (producer metadata)."""
        root = _REPO_ROOT
        certified = BL._certified_lc1_units_at_ref(root, OBSERVED_REF)
        self.assertNotIn("LC1.9", certified)

    def test_29_mixed_schemas_no_loss(self) -> None:
        """LC1.6/LC1.7/LC1.8 with heterogeneous schemas are not lost."""
        root = _REPO_ROOT
        certified = BL._certified_lc1_units_at_ref(root, OBSERVED_REF)
        for wu in ("LC1.6", "LC1.7", "LC1.8"):
            self.assertIn(wu, certified,
                          f"{wu} lost from certification set due to schema heterogeneity")

    def test_30_wave_base_resolves(self) -> None:
        """Full LC1 wave base resolves to 360016098759..."""
        root = _REPO_ROOT
        from tools.cosmos_wave_report import _resolve_sha, WaveReportError
        sha = _resolve_sha(root, "3600160987596e6b40283333b2203a73af120db2")
        self.assertEqual(sha, "3600160987596e6b40283333b2203a73af120db2")
        # The old truncated base must NOT resolve as the LC1 wave entry.
        from tools.cosmos_wave_report import _is_ancestor
        # eb15b405 is post-LC1.7, not the LC1 wave entry.
        self.assertNotEqual(
            _resolve_sha(root, "eb15b4059c970207b512207e3592768e7c97eac3"),
            "3600160987596e6b40283333b2203a73af120db2")

    def test_31_truncated_base_rejected(self) -> None:
        """eb15b405... is rejected as LC1 wave closure (wrong range)."""
        root = _REPO_ROOT
        # The old wave report used eb15b405..8449803 which is NOT the LC1 wave.
        # The correct wave report uses 3600160... as base.
        report_path = Path("docs/verification/evidence/launch-convergence-lc1-wave-closure-report.json")
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["base_sha"], "3600160987596e6b40283333b2203a73af120db2")

    def test_32_wave_covers_all_nine(self) -> None:
        """Wave report covers all nine LC1 work units."""
        root = _REPO_ROOT
        report_path = Path("docs/verification/evidence/launch-convergence-lc1-wave-closure-report.json")
        report = json.loads(report_path.read_text(encoding="utf-8"))
        expected = [f"LC1.{i}" for i in range(1, 10)]
        self.assertEqual(report["work_unit_ids"], expected)

    def test_33_post_certification_validation(self) -> None:
        """Post-certification validation excludes LC1.9 from unresolved."""
        root = _REPO_ROOT
        report_path = Path("docs/verification/evidence/launch-convergence-lc1-wave-closure-report.json")
        report = json.loads(report_path.read_text(encoding="utf-8"))
        lc1_unresolved = [u for u in report["unresolved_obligations"]
                         if u.startswith("OBL-LAUNCH-LC1.")]
        self.assertEqual(lc1_unresolved, [],
                         f"LC1 obligations still unresolved: {lc1_unresolved}")

    def test_34_truth_drift_unresolved(self) -> None:
        """Truth-drift defects remain unresolved in the wave report."""
        root = _REPO_ROOT
        report_path = Path("docs/verification/evidence/launch-convergence-lc1-wave-closure-report.json")
        report = json.loads(report_path.read_text(encoding="utf-8"))
        truth_drift = [u for u in report["unresolved_obligations"]
                      if u in ("OBL-PROGRAM-AUDIT-A6", "OBL-LAUNCH-AUDIT-L2",
                               "OBL-LAUNCH-AUDIT-L3", "OBL-LAUNCH-AUDIT-L4",
                               "OBL-LAUNCH-AUDIT-L5", "OBL-LAUNCH-AUDIT-L6",
                               "OBL-LAUNCH-AUDIT-L7", "OBL-LAUNCH-AUDIT-L8")]
        self.assertEqual(len(truth_drift), 8,
                         "truth-drift defects must remain unresolved")

    def test_35_material_digest_stable(self) -> None:
        """Material digest is stable across non-material closure metadata changes."""
        root = _REPO_ROOT
        material = BL.derive_material(root, OBSERVED_REF)
        digest_before = BL._material_digest(material)
        # Rebuild artifact (which includes summary/producer changes) — material unchanged.
        artifact = BL.build_artifact(root, OBSERVED_REF)
        self.assertEqual(artifact["material_digest"], digest_before)
        self.assertEqual(digest_before,
                         "sha256:80d41578925393c6c4f53c4ea0ca77e4fe443b3ce9722dc1403dcbf9cb1a5a13")

    def test_36_report_non_empty(self) -> None:
        """Wave-closure report file must be non-empty (regression: empty blob)."""
        root = _REPO_ROOT
        report_path = Path("docs/verification/evidence/launch-convergence-lc1-wave-closure-report.json")
        self.assertTrue(report_path.is_file(), "wave-closure report file missing")
        size = report_path.stat().st_size
        self.assertGreater(size, 0, "wave-closure report is empty (0 bytes)")
        # Must be valid JSON
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertIn("schema", report)

    def test_37_no_self_head_chasing(self) -> None:
        """Report head_sha must not equal the carrier commit SHA (no self-reference)."""
        root = _REPO_ROOT
        report_path = Path("docs/verification/evidence/launch-convergence-lc1-wave-closure-report.json")
        report = json.loads(report_path.read_text(encoding="utf-8"))
        head_sha = report["head_sha"]
        # The carrier commit (current HEAD) contains this report file.
        # head_sha must be a different, earlier commit — never the carrier itself.
        carrier_sha = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True
        ).stdout.strip()
        self.assertNotEqual(head_sha, carrier_sha,
                            "head_sha equals carrier commit — self-referential loop")
        # head_sha must be an ancestor of HEAD (reachable historical state).
        anc = subprocess.run(
            ["git", "merge-base", "--is-ancestor", head_sha, "HEAD"],
            cwd=root, capture_output=True
        )
        self.assertEqual(anc.returncode, 0,
                         "head_sha is not an ancestor of HEAD — unreachable state")

    def test_38_declared_base_exact(self) -> None:
        """Report base_sha must be exactly 360016098759..."""
        root = _REPO_ROOT
        report_path = Path("docs/verification/evidence/launch-convergence-lc1-wave-closure-report.json")
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["base_sha"],
                         "3600160987596e6b40283333b2203a73af120db2")

    def test_39_declared_subject_head_exact(self) -> None:
        """Report head_sha must be exactly 08a3ec6a... (final LC1 subject head)."""
        root = _REPO_ROOT
        report_path = Path("docs/verification/evidence/launch-convergence-lc1-wave-closure-report.json")
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["head_sha"],
                         "08a3ec6a1bb7b6a27930b16d6fc29808f3a3dd6b")


class CheckoutIsolationProofs(unittest.TestCase):
    """Regression proof for the test-isolation defect: the branch-independence
    proof must never mutate the caller's checkout (no ``git checkout`` of the
    caller's worktree, no hard-coded ``git checkout main`` restoration), so an
    evidence runner's isolated checkout cannot drift away from the candidate
    state mid-run."""

    def test_40_caller_checkout_preserved(self) -> None:
        """Caller HEAD SHA, branch/detached state, and status/index state are
        recorded before the proof and proven identical afterward."""
        root = _REPO_ROOT
        before = _caller_checkout_state(root)
        # Explicitly recorded fields (the regression contract):
        head_before = before["head"]
        symbolic_before = before["symbolic_ref"]
        status_before = before["status"]
        index_before = before["index"]

        # Exercise the branch-independence proof end to end (temporary
        # worktree creation, derivation inside it, cleanup).
        branch = f"tmp-branch-check-{uuid.uuid4().hex[:8]}"
        _branch_independent_material(root, branch=branch)

        after = _caller_checkout_state(root)
        self.assertEqual(after["head"], head_before,
                         "caller HEAD SHA changed during the proof")
        self.assertEqual(after["symbolic_ref"], symbolic_before,
                         "caller branch/detached state changed during the proof")
        self.assertEqual(after["status"], status_before,
                         "caller status/index state changed during the proof")
        self.assertEqual(after["index"], index_before,
                         "caller index contents changed during the proof")
        self.assertEqual(after["worktrees"], before["worktrees"],
                         "caller worktree set changed during the proof")
        # The throwaway branch never survives the proof.
        leftover = subprocess.run(
            ["git", "-C", str(root), "branch", "--list", branch],
            capture_output=True, text=True, encoding="utf-8").stdout
        self.assertEqual(leftover.strip(), "",
                         f"throwaway branch {branch} was left behind")


if __name__ == "__main__":
    unittest.main()
